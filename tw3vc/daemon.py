"""Voice daemon core (P1.5): push-to-talk text -> grammar -> commander -> bridge -> radio reply.

Threads: the recogniser calls on_result() on its worker thread; everything else runs in tick(), called about every
100 ms from the main loop. tick() polls the bridge (liveness), rebuilds the grammar when the set of callsigns in
roster.txt changes, and handles recognised phrases one at a time (a bridge send waits for its ACK, at most ~3 s).

Replies (tw3vc.replies): nothing for an empty recognition (an accidental tap); "Say again" for words that are not a
complete command; otherwise the reply for the command's result. "radio off" is confirmed by voice before muting.
"""
import queue
import time

import contextlib
import os

from tw3vc import grammar
from tw3vc.bridge import game_focused
from tw3vc.commander import Commander
from tw3vc.replies import reply, fixed_chunks, speak_cs


SHIFT, CTRL = (0x10, 0x2A), (0x11, 0x1D)        # (virtual key, scan code)
DRY_INPUT = bool(os.environ.get("EVC_DRY_INPUT"))   # dry runs: no real key presses or mouse clicks


@contextlib.contextmanager
def hold_key(key, on=True):
    """Hold a modifier key down (Windows keybd_event) for the duration; always released. player 2026-12-10: in
    game, Shift+click adds a card to the selection, Ctrl+click removes it, Ctrl+<n> makes the group."""
    user32 = None
    if on and not DRY_INPUT and game_focused():         # C2: never into another program
        try:
            import ctypes
            user32 = ctypes.windll.user32
            user32.keybd_event(key[0], key[1], 0, 0)
            time.sleep(0.05)
        except Exception:
            user32 = None
    try:
        yield
    finally:
        if user32 is not None:
            user32.keybd_event(key[0], key[1], 2, 0)      # KEYEVENTF_KEYUP


MOVE_VERBS = ("attack", "moveto", "advance", "fallback")    # orders whose pace follows the game's run/walk setting


def right_click():
    """One right mouse click where the pointer is (Windows mouse_event): the game's own "move here" order for the
    selected units. Backup for "move to location" when the mod cannot read the pointer's ground position."""
    if DRY_INPUT:
        return True
    if not game_focused():                      # C2: never click into another program
        return False
    try:
        import ctypes
        u = ctypes.windll.user32
        u.mouse_event(0x0008, 0, 0, 0, 0)       # MOUSEEVENTF_RIGHTDOWN
        time.sleep(0.03)
        u.mouse_event(0x0010, 0, 0, 0, 0)       # MOUSEEVENTF_RIGHTUP
        return True
    except Exception:
        return False


def is_compound(unit):
    """Subjects that stand for several units (resolved in Daemon.members)."""
    u = unit or ""
    return u.startswith(("Group_", "All")) or u == "Active" or "+" in u


class Daemon:
    def __init__(self, bridge, voice, radio, commander=None, log=print):
        self.bridge, self.voice, self.radio, self.log = bridge, voice, radio, log
        self.commander = commander or Commander()
        self.q = queue.Queue()
        self.table = {}
        self.roster_key = None
        self.state = None
        self.phase = None
        self.handled = 0
        self.roster = None
        self.opts = dict(getattr(bridge, "opts", None) or {})
        self.shortcut_misses = {}               # (session, shortcut) -> times the game selected nothing
        self.shortcut_bad = {}                  # (session, shortcut) -> True when the game ignored it
        self.ptt = None                         # the talk-key hook (tools/tw3vc.py), follows the "Talk key" setting
        self.save_opts = None                   # settings.save_opts in the real program
        self.ptt_q = queue.Queue()
        self.rebuild(None)

    # recogniser worker thread: queue only
    def on_result(self, text, info):
        self.q.put((text, dict(info or {}), time.perf_counter()))

    # push-to-talk hook thread: queue only
    def ptt_event(self, down):
        self.ptt_q.put(bool(down))

    def enabled(self):
        return self.opts.get("enabled", "1") == "1"

    def apply_opts(self):
        """The player's settings (MCT page) arrive with each heartbeat."""
        new = dict(getattr(self.bridge, "opts", None) or {})
        if new != self.opts:
            self.log("OPTS %s" % " ".join("%s=%s" % kv for kv in sorted(new.items())))
            self.opts = new
            if self.radio is not None and hasattr(self.radio, "set_voice"):
                self.radio.set_voice(new.get("voice", "race"))
            if self.ptt is not None:
                self.ptt.set_key(new.get("talk_key", "caps"))
            if self.save_opts is not None:
                self.save_opts(new)

    def ptt_tick(self):
        """Badges set to "While talking" follow the talk key: tell the mod when it goes down and up."""
        while True:
            try:
                down = self.ptt_q.get_nowait()
            except queue.Empty:
                return
            talk = "talk" in (self.opts.get("friendly_badges"), self.opts.get("enemy_badges"))
            if talk and self.enabled() and self.state == "ready":
                self.bridge.send("ptt", None, "on" if down else "off", timeout=1.0)

    def rebuild(self, roster):
        phrases, self.table = grammar.build(roster)
        self.voice.set_phrases(phrases)
        cs = []
        if roster:
            cs = [u["cs"] for u in roster.get("friendly", []) + roster.get("hostile", [])]
            if self.radio is not None:
                self.radio.set_subculture(roster.get("subculture", "unknown"))
        if self.radio is not None:
            self.radio.prewarm([speak_cs(c) for c in cs] + (fixed_chunks() if roster is None else []))
        self.log("GRAMMAR phrases=%d callsigns=%d" % (len(phrases), len(cs)))

    def tick(self):
        state = self.bridge.poll()
        if state != self.state:
            self.log("STATE %s -> %s" % (self.state, state))
            if state in ("ended", "none") and self.roster_key is not None:
                self.roster_key, self.phase = None, None
                self.rebuild(None)
            self.state = state
        self.apply_opts()
        self.ptt_tick()
        if state in ("ready", "busy"):
            r = self.bridge.roster()
            if r:
                self.phase = r.get("phase")
                self.roster = r
                key = (tuple(u["cs"] for u in r["friendly"] if u.get("state") != "dead"),
                       tuple(u["cs"] for u in r["hostile"]), r.get("subculture"))
                if key != self.roster_key:
                    self.roster_key = key
                    self.rebuild(r)
        while True:
            try:
                text, info, t_q = self.q.get_nowait()
            except queue.Empty:
                break
            self.handle(text, info, t_q)

    def handle(self, text, info, t_q=None):
        t0 = time.perf_counter()
        self.handled += 1
        if not self.enabled():                  # switched off in the settings: ignore speech, say nothing
            self.log("VOICE heard=[%s] action=disabled" % text)
            return
        if not text:
            self.log("VOICE heard=[] action=none held_s=%.2f" % info.get("held_s", 0))
            return
        cmd = grammar.parse(text, self.table)
        if cmd is None:
            chunks = reply(None, "unrecognised")
            self.say(chunks, ok=False)
            self.log("VOICE heard=[%s] action=unrecognised reply=[%s]" % (text, " | ".join(chunks)))
            return
        action, c = self.commander.handle(cmd)
        result = None
        chunks = []
        if action == "send" and (c.get("target") or "").startswith("Group_"):
            c2, fail = self.resolve_target(c)
            if fail:
                action, (result, chunks) = "failed", fail
            else:
                c = c2
        if action == "failed":
            pass
        elif action == "send" and c["verb"] == "moveto" and c.get("target") == "cursor" and c.get("unit"):
            result, chunks = self.move_to_cursor(c)
        elif action == "send" and c["verb"] == "reman" and c.get("unit"):
            result, chunks = self.reman(c)
        elif action == "send" and c["verb"] == "makegroup":
            result, chunks = self.make_group(c)
        elif action == "send" and c["verb"] == "ungroup":
            result, chunks = self.ungroup(c)
        elif action == "send" and c["verb"] == "deselect":
            result, chunks = self.deselect_units(c)
        elif action == "send" and c["verb"] == "select" and c.get("target") == "add":
            result, _ = self.select_units(c["unit"], keep=True)
            chunks = reply(dict(c, target=None), result)
        elif action == "send" and c["verb"] in ("select", "focus") and c.get("unit"):
            result, chunks = self.select_or_focus(c)
        elif action == "send" and is_compound(c.get("unit")):
            result, chunks = self.compound_order(c)
        elif action == "send":
            follow = False
            if c["verb"] in MOVE_VERBS and c.get("unit"):
                self.select_units(c["unit"])      # selected with its order; the mod reads its run/walk setting
                follow = self.opts.get("camera_follow") == "on"     # setting "Camera follows orders"
            result = self.bridge.send(c["verb"], c.get("unit"), c.get("target"), follow=follow) if follow else \
                self.bridge.send(c["verb"], c.get("unit"), c.get("target"))
            chunks = reply(c, result)
        elif action in ("armed", "cancelled"):
            chunks = reply(c, action)
        elif action == "local" and c["verb"] == "radio":
            chunks = reply(c, "local")
            if c["target"] == "off":
                self.say(chunks, force=True)       # confirm before muting
                if self.radio is not None:
                    self.radio.set_enabled(False)
                chunks = []
            elif self.radio is not None:
                self.radio.set_enabled(True)
        ok = (result.get("status") == "ok") if isinstance(result, dict) else action in ("local", "armed", "cancelled")
        self.say(chunks, ok=ok)
        ms = int((time.perf_counter() - t0) * 1000)
        res = "%s/%s" % (result.get("status"), result.get("reason")) if isinstance(result, dict) else "-"
        self.log("VOICE heard=[%s] verb=%s unit=%s target=%s action=%s result=%s reply=[%s] handle_ms=%d asr_ms=%s" % (
            text, c["verb"] if c else None, c.get("unit") if c else None, c.get("target") if c else None, action,
            res, " | ".join(chunks), ms, info.get("latency_ms", "-")))

    def members(self, unit):
        """Compound subject -> (member callsigns, None) or (None, (result, reply chunks)) when it cannot be resolved.
        Parts are joined with "+" and resolved in order, duplicates dropped:
        Group_<n>: select control group n in game (mod verb group, P1.4) and take the selected cards from the ACK.
        Active: the cards selected in game now (mod verb selected). All / All_<Type>: from the roster.
        Anything else: that unit."""
        ms = []
        for part in unit.split("+"):
            if part.startswith("Group_"):
                n = part.split("_", 1)[1]
                sel = self.bridge.send("group", None, n)
                if sel.get("status") != "ok":
                    return None, (sel, reply(dict(verb="group", unit=None, target=n), sel))
                found = sel.get("sel_after", "")
            elif part == "Active":
                sel = self.bridge.send("selected")
                if sel.get("status") != "ok":
                    return None, (sel, reply(dict(verb="x", unit="Active"), sel))
                found = sel.get("sel", "")
            elif part == "All" or part.startswith("All_"):
                want = part[4:] if part != "All" else None
                found = ",".join(u["cs"] for u in (self.roster or {}).get("friendly", [])
                                 if u.get("state") != "dead" and (want is None or u["cs"].split("_")[0] == want))
            else:
                found = part
            for m in found.split(","):
                if m and not m.startswith(("uid", "Hostile_")) and m not in ms:
                    ms.append(m)
        if not ms:
            r = dict(status="rejected", reason="no_members")
            return None, (r, reply(dict(verb="x", unit=unit), r))
        return ms, None

    def select_or_focus(self, c):
        """"select <who> [camera]" and "<who> camera" (player 2026-12-10). One unit: click its card (mod verb
        select). One group: select it (mod verb group). Several units: the game can only take one card click, so the
        reply asks for one unit or a group. Camera: focus on the unit, or the first member of a group."""
        unit = c["unit"]
        if c["verb"] == "focus":
            # player 2026-12-10: "<who> camera" also selects the card(s), for quick access to abilities
            if unit == "Active":
                sel = self.current_selection()
                if not sel or not sel[0]:
                    return dict(status="rejected", reason="no_members"), reply(c, dict(status="rejected",
                                                                                       reason="no_members"))
                r = self.bridge.send("focus", None, sel[0])
                return r, reply(dict(verb="focus", unit=None, target=sel[0]), r)
            c = dict(c, verb="select", target="camera")
        if unit.startswith("Group_") and "+" not in unit:
            n = unit.split("_", 1)[1]
            r = self.bridge.send("group", None, n)
            first = (r.get("sel_after") or "").split(",")[0]
            if r.get("status") != "ok":
                return r, reply(dict(verb="group", unit=None, target=n), r)
        elif unit == "Active":
            r, first = dict(status="ok", reason="selected"), ""
        else:
            r, first = self.select_units(unit)
            if r.get("status") != "ok":
                if c.get("target") == "camera" and not is_compound(unit):   # card not clickable: camera anyway
                    f = self.bridge.send("focus", None, unit)
                    return f, reply(dict(verb="focus", unit=None, target=unit), f)
                return r, reply(c, r)
        if c.get("target") == "camera" and first and not first.startswith("uid"):
            self.bridge.send("focus", None, first)
        return r, reply(c, r)

    def current_selection(self):
        r = self.bridge.send("selected")
        return (r.get("sel") or "").split(",") if r.get("status") == "ok" else []

    def select_units(self, unit, keep=False):
        """Select one or more units in game as by hand (player 2026-12-10; battle 7: Shift+click selects a RANGE
        of cards, Ctrl+click toggles ONE card). Click the first card, then Ctrl+click each other unit not yet selected
        (keep=True: Ctrl+click all, keeping what is selected). Engine Select (mod target=add) only as a fallback.
        Returns (result of the last step, first member)."""
        ms, fail = self.members(unit) if is_compound(unit) else ([unit], None)
        if ms is None:
            return fail[0], ""
        r, start, sel = dict(status="ok"), 0, []
        quick = None
        if not keep and len(ms) >= 2 and (unit == "All" or unit.startswith("All_")):
            quick = self.select_by_range(unit, ms)      # whole army or a unit type: Shift range, as by hand
        if quick is None and not keep:
            quick = self.select_by_shortcut(unit, ms)
        if quick is not None:
            return quick, ms[0]
        if keep:
            sel = self.current_selection()
            r["sel_after"] = ",".join(sel)
        else:
            r, start = self.bridge.send("select", ms[0]), 1
            sel = (r.get("sel_after") or "").split(",")
        todo = [m for m in ms[start:] if m not in sel] if r.get("status") == "ok" else []
        if todo:
            with hold_key(CTRL):                    # one burst of Ctrl+clicks (the mod runs them in one tick)
                rs = self.bridge.send_batch([("select", m, None) for m in todo])
            r = rs[-1]
            now = (r.get("sel_after") or "").split(",")
            for m in todo:
                if m not in now:
                    r = self.bridge.send("select", m, "add")
        self.log("SELECT unit=%s members=%s result=%s/%s sel_after=%s" % (unit, ",".join(ms), r.get("status"),
                 r.get("reason"), r.get("sel_after")))
        return r, ms[0]

    SHORTCUTS = {"All": "all", "All_Artillery": "artillery", "All_Cavalry": "cavalry", "All_Ranged": "ranged"}

    def select_by_range(self, unit, ms):
        """"all units" as a player does it (player 2026-12-10, "shift all"): click the first card, Shift+click the
        last card; the game selects every card in between. Extra or missing cards (a card order that differs from
        the roster) are fixed with Ctrl+clicks. None when that does not give exactly these units."""
        if len(ms) < 2:
            return None
        # player 2026-12-10 ("select all infantry" / cavalry / archers the same way): any group, using the card order
        # (= roster order, battle 13:41). The range runs from the group's first card to its last; other units' cards
        # inside it are Ctrl+clicked off. Used when that is fewer clicks than one per card.
        order = [u["cs"] for u in (self.roster or {}).get("friendly", []) if u.get("state") != "dead"]
        idx = [order.index(m) for m in ms if m in order]
        if len(idx) == len(ms):
            first, last = order[min(idx)], order[max(idx)]
            between = [c for c in order[min(idx):max(idx) + 1] if c not in ms]
            if 2 + len(between) > len(ms):
                return None                     # clicking each card is no more clicks
            ms = [first] + [m for m in ms if m not in (first, last)] + [last]
        r = self.bridge.send("select", ms[0])
        if r.get("status") != "ok":
            return None
        with hold_key(SHIFT):
            r = self.bridge.send("select", ms[-1])
        sel = (r.get("sel_after") or "").split(",") if r.get("status") == "ok" else []
        if len(set(sel) & set(ms)) < 2:          # the Shift+click did not add a range: let the other ways do it
            self.log("SELECT_RANGE unit=%s ok=False sel=%s" % (unit, ",".join(sel)))
            return None
        fix = [s for s in sel if s and s not in ms] + [m for m in ms if m not in sel]
        if fix:
            with hold_key(CTRL):
                for m in fix:
                    r = self.bridge.send("select", m)
            sel = (r.get("sel_after") or "").split(",") if r.get("status") == "ok" else []
        ok = set(sel) == set(ms)
        self.log("SELECT_RANGE unit=%s ok=%s fixed=%s sel=%s" % (unit, ok, ",".join(fix), ",".join(sel)))
        return dict(status="ok", reason="selected", sel_after=",".join(sel)) if ok else None

    def select_by_shortcut(self, unit, ms):
        """"all units" (and all artillery / cavalry / ranged) in one go with the game's own select-all shortcut, as a
        player presses it (player 2026-12-10: not card by card). Kept only if the game selected exactly these units;
        otherwise None and the cards are clicked. A shortcut that does not work is not tried again this session."""
        target = self.SHORTCUTS.get(unit)
        key = (self.bridge.sid if hasattr(self.bridge, "sid") else None, target)
        if target is None or self.shortcut_bad.get(key):
            return None
        # battle 2026-12-10 13:21: select_all did nothing while one unit / group was already selected, so the
        # game's "deselect all" shortcut clears the selection first
        # battle 13:24: deselect + select sent back to back came out empty (the game applies shortcuts a frame
        # later), so the two are spaced, and a miss is retried once before the card clicks
        sel, ok = [], False
        for attempt in range(2):
            self.bridge.send("selectall", None, "none")
            time.sleep(0.25)
            r = self.bridge.send("selectall", None, target)
            if r.get("status") != "ok":
                self.shortcut_bad[key] = True
                return None
            for _ in range(4):                      # let the game apply the selection (up to ~0.6 s)
                time.sleep(0.15)
                sel = self.current_selection()
                ok = set(sel) == set(ms)
                if ok or set(ms) <= set(sel):
                    break
            if ok or set(ms) <= set(sel):
                break
        if not ok and sel and set(ms) <= set(sel):  # the game's group is wider (cavalry: mounted lord, horse
            with hold_key(CTRL):                    # archers): Ctrl+click the extra cards off
                for m in [s for s in sel if s not in ms]:
                    self.bridge.send("select", m)
            sel = self.current_selection()
            ok = set(sel) == set(ms)
        self.log("SELECT_SHORTCUT unit=%s target=%s ok=%s sel=%s" % (unit, target, ok, ",".join(sel)))
        if not ok:
            if not sel:
                self.shortcut_misses[key] = self.shortcut_misses.get(key, 0) + 1
                if self.shortcut_misses[key] >= 3:  # keeps doing nothing: stop trying it this session
                    self.shortcut_bad[key] = True
            return None
        return dict(status="ok", reason="selected", sel_after=",".join(sel))

    def deselect_units(self, c):
        """"deselect / remove <who>": Ctrl+click each card that is selected now (Ctrl+click toggles)."""
        ms, fail = self.members(c["unit"]) if is_compound(c["unit"]) else ([c["unit"]], None)
        if ms is None:
            return fail
        sel = self.current_selection()
        todo = [m for m in ms if m in sel]
        r = dict(status="ok", sel_after=",".join(sel))
        with hold_key(CTRL, bool(todo)):
            for m in todo:
                r = self.bridge.send("select", m)
        left = (r.get("sel_after") or "").split(",")
        still = [m for m in ms if m in left]
        self.log("DESELECT unit=%s members=%s sel_after=%s still=%s" % (c["unit"], ",".join(ms), r.get("sel_after"),
                 ",".join(still)))
        if still:
            r = dict(status="rejected", reason="deselect_failed")
        return r, reply(c, r)

    def ungroup(self, c):
        """"remove <who> from group <n>" (battle 9), as by hand: select group n, Ctrl+click <who> off, Ctrl+<n> again."""
        n = c["target"]
        r = self.bridge.send("group", None, n)
        if r.get("status") != "ok":
            return r, reply(dict(verb="group", unit=None, target=n), r)
        r, _ = self.deselect_units(dict(c, verb="deselect"))
        if r.get("status") != "ok":
            return r, reply(dict(c, verb="deselect"), r)
        r = self.bridge.send("makegroup", None, n)
        return r, reply(dict(verb="makegroup", unit=None, target=n), r)

    def make_group(self, c):
        """"[<who>] create group <n>" (player 2026-12-10): select <who> if given, then the engine's CreateGroup on
        control group n from the current selection (mod verb makegroup, a probe)."""
        if c.get("unit"):
            r, _ = self.select_units(c["unit"])
            if r.get("status") != "ok":
                return r, reply(c, r)
        r = self.bridge.send("makegroup", None, c["target"])
        return r, reply(dict(c, unit=None), r)

    def resolve_target(self, c):
        """A target "Group_<n>" (move to / camera) becomes the first unit of that group (selects the group in game)."""
        t = c.get("target") or ""
        if not t.startswith("Group_"):
            return c, None
        ms, fail = self.members(t)
        if ms is None:
            return None, fail
        return dict(c, target=ms[0]), None

    def select_subject(self, unit):
        """Make the subject the game's selection (player 2026-12-10: ordered units are selected together, as by
        hand). Group n: select the group; Active: already selected; else click/Ctrl+click the cards."""
        if unit == "Active":
            return dict(status="ok", reason="selected")
        if unit.startswith("Group_") and "+" not in unit:
            return self.bridge.send("group", None, unit.split("_", 1)[1])
        r, _ = self.select_units(unit)
        return r

    def move_to_cursor(self, c):
        """"<who> move to location" (player 2026-12-10): to the ground under the mouse pointer, no click needed.
        First the mod reads the pointer (CursorContextContext probe); if it cannot, select <who> and right-click once
        where the pointer is, as by hand."""
        unit = c["unit"]
        if is_compound(unit):
            r, chunks = self.compound_order(c)
        else:
            s, _ = self.select_units(unit)          # selected with its order; the mod reads its run/walk setting
            r = self.bridge.send("moveto", unit, "cursor")
            chunks = reply(c, r)
        if r.get("reason") != "no_cursor_ground":
            return r, chunks
        if is_compound(unit):
            s = self.select_subject(unit)
        if s.get("status") != "ok" and s.get("reason") in ("group_not_created", "no_group", "no_members"):
            return s, reply(c, s)
        ok = right_click()
        self.log("MOVE_CURSOR unit=%s mod=no_cursor_ground right_click=%s" % (unit, ok))
        r = dict(status="ok" if ok else "rejected", reason="ordered" if ok else "click_failed")
        return r, reply(c, r)

    def reman(self, c):
        """player 2026-12-10: re-manning a gun is left to him ("trying to reman it is unworkable at this point"):
        no game action, just say so."""
        r = dict(status="rejected", reason="manual_input")
        self.log("REMAN unit=%s manual input required" % c.get("unit"))
        return r, reply(c, r)

    def compound_order(self, c):
        """Order to several units (player 2026-12-10, EndWar-style addressing): resolve the members, order each
        one (bridge.send_batch). One reply: "<subject> engaging ..." if any member obeyed, else the first refusal."""
        if c["verb"] in ("toggle", "drop"):        # one press of the game's button for the whole selection
            r = self.select_subject(c["unit"])
            if r.get("status") != "ok" and r.get("reason") in ("group_not_created", "no_group", "no_members"):
                return r, reply(c, r)
            # a card that did not join the selection does not stop the order: the mod presses the button for
            # whatever is selected (and refuses if nothing is)
            r = self.bridge.send("selbutton", None, c.get("target") or "drop")
            self.log("SELBUTTON unit=%s target=%s result=%s/%s state=%s sel=%s" % (c["unit"], c.get("target"),
                     r.get("status"), r.get("reason"), r.get("state"), r.get("sel")))
            return r, reply(c, r)
        ms, fail = self.members(c["unit"])
        if ms is None:
            return fail
        u = c["unit"]
        if u != "Active" and not (u.startswith("Group_") and "+" not in u):   # members() already selected a group
            self.select_subject(u)                # selected together with the order (cards light up)
        results = self.bridge.send_batch([(c["verb"], m, c.get("target")) for m in ms])
        oks = [m for m, r in zip(ms, results) if r.get("status") == "ok"]
        self.log("COMPOUND unit=%s members=%s ok=%s results=%s" % (c["unit"], ",".join(ms), ",".join(oks),
                 ",".join("%s/%s" % (r.get("status"), r.get("reason")) for r in results)))
        result = dict(status="ok", reason="ordered") if oks else results[0]
        if oks and c["verb"] == "toggle":          # report the state of the first member that toggled
            result = next(r for r in results if r.get("status") == "ok")
        return result, reply(c, result)

    def say(self, chunks, force=False, ok=None):
        """Confirm an order as the settings say: spoken reply, chime/buzz, or silent."""
        if self.radio is None:
            return
        mode = self.opts.get("confirm", "voice")
        if force or mode == "voice":
            if chunks:
                self.radio.say(chunks, force=force)
        elif mode == "tones" and ok is not None and getattr(self.radio, "enabled", True):
            self.radio.beep("ok" if ok else "bad")
