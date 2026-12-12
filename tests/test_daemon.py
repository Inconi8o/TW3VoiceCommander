"""Offline checks for tw3vc.daemon (run: python -I tests/test_daemon.py). Fake bridge, recogniser and radio."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import tw3vc.daemon as daemon_mod  # noqa: E402
from tw3vc.daemon import Daemon  # noqa: E402


class FakeVoice:
    phrases = []

    def set_phrases(self, p):
        self.phrases = list(p)


class FakeRadio:
    def __init__(self):
        self.said, self.enabled, self.preset_sub, self.warm = [], True, None, []

    def say(self, chunks, force=False):
        if self.enabled or force:
            self.said.append(list(chunks))

    def set_enabled(self, on):
        self.enabled = on

    def set_subculture(self, s):
        self.preset_sub = s

    def prewarm(self, texts):
        self.warm += texts


class FakeBridge:
    def __init__(self):
        self.state, self.sent, self.ros = "none", [], None
        self.answers = {}

    def poll(self):
        return self.state

    def roster(self):
        return self.ros

    def send(self, verb, unit=None, target=None, timeout=None, follow=False):
        self.sent.append((verb, unit, target))
        self.follow = follow
        return self.answers.get(verb, dict(status="ok", reason="ordered"))

    def send_batch(self, cmds):
        cmds = list(cmds)
        if not (cmds and cmds[0][0] == "select"):   # selection bursts are not the order batch
            self.batch = cmds
        self.sent += cmds
        return [self.answers.get((v, u)) or self.answers.get(v, dict(status="ok", reason="ordered")) for v, u, t in cmds]


def roster(friendly, hostile, phase="Deployed"):
    return dict(seq="1", phase=phase, friendly=[dict(cs=c, cls="x", state="ok") for c in friendly],
                hostile=[dict(cs=c, cls="x", state="ok") for c in hostile], subculture="wh_main_sc_grn_greenskins")


def main():
    b, v, r, logs = FakeBridge(), FakeVoice(), FakeRadio(), []
    d = Daemon(b, v, r, log=logs.append)
    assert "group one" in v.phrases and "infantry one" not in v.phrases
    assert "Group nine" in r.warm                         # fixed chunks prewarmed at start

    # no battle yet: unit commands are not in the grammar
    d.on_result("infantry one halt", {})
    d.tick()
    assert r.said[-1] == ["Say again"] and b.sent == []

    # battle starts: grammar rebuilt from the roster, faction voice picked, callsigns prewarmed
    b.state, b.ros = "ready", roster(["Lord", "Infantry_1", "Artillery_1"], ["Hostile_Cavalry_2"])
    d.tick()
    assert "hostile cavalry two" in v.phrases and "infantry one" in v.phrases
    assert r.preset_sub == "wh_main_sc_grn_greenskins" and "Hostile cavalry two" in r.warm
    n = len(v.phrases)
    d.tick()                                              # same roster: no rebuild
    assert len([l for l in logs if l.startswith("GRAMMAR")]) == 2

    assert "enemy c two" in v.phrases and "i one" in v.phrases and "plus" in v.phrases
    d.on_result("infantry one attack hostile cavalry two", dict(latency_ms=160))
    d.tick()
    assert b.sent[-1] == ("attack", "Infantry_1", "Hostile_Cavalry_2")
    assert r.said[-1] == ["Infantry one", "engaging", "Hostile cavalry two"]

    d.on_result("", dict(held_s=0.1))                     # accidental tap: silent
    k = len(r.said)
    d.tick()
    assert len(r.said) == k

    d.on_result("group two", {})
    d.tick()
    assert b.sent[-1] == ("group", None, "2") and len(r.said) == k     # selection: the cards answer, no voice

    b.answers["group"] = dict(status="rejected", reason="group_not_created")
    d.on_result("group three", {})
    d.tick()
    assert r.said[-1] == ["Group three", "is empty"]

    # group order: select group 2 in game, then order each selected unit
    b.answers["group"] = dict(status="ok", reason="selected", sel_after="Infantry_1,Artillery_1,uid77")
    d.on_result("group two attack enemy c two", {})
    d.tick()
    assert b.sent[-3] == ("group", None, "2")
    assert b.batch == [("attack", "Infantry_1", "Hostile_Cavalry_2"), ("attack", "Artillery_1", "Hostile_Cavalry_2")]
    assert r.said[-1] == ["Group two", "engaging", "Hostile cavalry two"]
    b.answers[("skirmish", "Infantry_1")] = b.answers[("skirmish", "Artillery_1")] = dict(status="rejected",
                                                                                         reason="cannot_skirmish")
    d.on_result("group two skirmish mode on", {})
    d.tick()
    assert r.said[-1] == ["Group two", "cannot skirmish"]
    b.answers[("skirmish", "Infantry_1")] = dict(status="ok", reason="ordered")
    d.on_result("group two skirmish on", {})
    d.tick()
    assert r.said[-1] == ["Group two", "skirmish mode on"]
    b.answers["group"] = dict(status="rejected", reason="group_not_created")
    d.on_result("group four halt", {})
    d.tick()
    assert r.said[-1] == ["Group four", "is empty"]
    del b.answers["group"]

    # move to location: the mod reads the pointer; if it cannot, select + one right-click where the pointer is
    clicks = []
    daemon_mod.right_click = lambda: clicks.append(1) or True
    b.answers["moveto"] = dict(status="ok", reason="ordered")
    d.on_result("i one move to location", {})
    d.tick()
    assert b.sent[-1] == ("moveto", "Infantry_1", "cursor") and clicks == [] and r.said[-1] == ["Infantry one", "moving to position"]
    b.answers["moveto"] = dict(status="rejected", reason="no_cursor_ground")
    d.on_result("i one move to location", {})
    d.tick()
    assert b.sent[-2:] == [("select", "Infantry_1", None), ("moveto", "Infantry_1", "cursor")] and clicks == [1] and r.said[-1] == ["Infantry one", "moving to position"]
    del b.answers["moveto"]
    clicks.clear()
    d.on_result("a one man the guns", {})                # re-man: spoken only, nothing sent to the game
    d.tick()
    assert clicks == [] and b.sent[-1] == ("moveto", "Infantry_1", "cursor") and r.said[-1] == ["manual unit input required"]
    # several units + a button order: select them all, then ONE press of the button (player 2026-12-10)
    b.answers["selbutton"] = dict(status="ok", reason="ordered", state="on")
    d.on_result("all units guard mode", {})
    d.tick()
    assert b.sent[-1] == ("selbutton", None, "guard") and ("select", "Lord", None) in b.sent[-7:]
    assert r.said[-1] == ["All units", "guard mode on"]
    d.on_result("group two drop guns", {})
    d.tick()
    assert b.sent[-2:] == [("group", None, "2"), ("selbutton", None, "drop")]
    del b.answers["selbutton"]

    # calling all / pairs / active units
    d.on_result("calling all units halt", {})
    d.tick()
    assert b.batch == [("halt", "Lord", None), ("halt", "Infantry_1", None), ("halt", "Artillery_1", None)]
    assert r.said[-1] == ["All units", "holding position"]
    d.on_result("calling all artillery hold fire", {})
    d.tick()
    assert b.batch == [("fire", "Artillery_1", "hold")] and r.said[-1] == ["All artillery", "holding fire"]
    d.on_result("i one plus a one attack i two", {})
    d.tick()
    assert r.said[-1] == ["Say again"]                    # Hostile_Infantry_2 is not in the roster
    d.on_result("i one plus a one attack c two", {})
    d.tick()
    assert b.batch == [("attack", "Infantry_1", "Hostile_Cavalry_2"), ("attack", "Artillery_1", "Hostile_Cavalry_2")]
    assert r.said[-1] == ["Infantry one plus artillery one", "engaging", "Hostile cavalry two"]
    b.answers["selected"] = dict(status="ok", reason="selected", sel="Lord,Artillery_1")
    d.on_result("active units advance", {})
    d.tick()
    assert b.sent[-3] == ("selected", None, None) and b.batch == [("advance", "Lord", None), ("advance", "Artillery_1", None)]
    b.answers["selected"] = dict(status="rejected", reason="no_members")
    d.on_result("active units advance", {})
    d.tick()
    assert r.said[-1] == ["No units selected"]
    d.on_result("lord abort", {})
    d.tick()
    assert b.sent[-1] == ("halt", "Lord", None)

    # select / camera after the unit / toggle
    d.on_result("select i one camera", {})
    d.tick()
    assert b.sent[-2:] == [("select", "Infantry_1", None), ("focus", None, "Infantry_1")]
    d.on_result("select i one and a one", {})
    d.tick()
    # first card clicked, the next Ctrl+clicked (battle 7: Shift selects a range); the engine Select (add) only if the click did not add it
    assert b.sent[-3:] == [("select", "Infantry_1", None), ("select", "Artillery_1", None), ("select", "Artillery_1", "add")]
    b.answers["select"] = dict(status="ok", reason="selected", sel_after="Infantry_1,Artillery_1")
    d.on_result("i one and a one create group three", {})
    d.tick()
    assert b.sent[-2:] == [("select", "Infantry_1", None), ("makegroup", None, "3")]   # A1 already selected: no click
    # deselect: Ctrl+click only the cards selected now
    b.answers["selected"] = dict(status="ok", reason="selected", sel="Infantry_1,Artillery_1")
    d.on_result("deselect a one", {})
    d.tick()
    assert b.sent[-1] == ("select", "Artillery_1", None) and r.said[-1] == ["Artillery one", "unable to comply"]
    b.answers["select"] = dict(status="ok", reason="selected", sel_after="Infantry_1")
    n_said = len(r.said)
    d.on_result("remove a one", {})
    d.tick()
    assert len(r.said) == n_said or r.said[-1] == []                    # removed: silent, like select
    n_sent = len(b.sent)
    d.on_result("remove i two", {})                                     # not selected: no click (it would toggle on)
    d.tick()
    assert [s for s in b.sent[n_sent:] if s[0] == "select"] == []
    b.answers["selected"] = dict(status="ok", reason="selected", sel="Infantry_1")
    d.on_result("add a one", {})
    d.tick()
    assert b.sent[-2:] == [("select", "Artillery_1", None), ("select", "Artillery_1", "add")]
    d.on_result("add i one", {})                                        # already selected: no click
    d.tick()
    assert b.sent[-1] == ("selected", None, None)
    del b.answers["selected"]
    del b.answers["select"]
    b.answers["makegroup"] = dict(status="ok", reason="group_created")
    d.on_result("create group four", {})
    d.tick()
    assert b.sent[-1] == ("makegroup", None, "4") and r.said[-1] == ["Group four", "formed"]
    d.on_result("all units retreat confirm", {})
    d.tick()
    assert b.batch[0] == ("withdraw", "Lord", None) and r.said[-1] == ["All units", "withdrawing"]
    d.on_result("a one camera", {})
    d.tick()
    assert b.sent[-1] == ("focus", None, "Artillery_1")
    b.answers["toggle"] = dict(status="ok", reason="ordered", state="off")
    d.on_result("i one toggle skirmish mode", {})
    d.tick()
    assert b.sent[-1] == ("toggle", "Infantry_1", "skirmish") and r.said[-1] == ["Infantry one", "skirmish mode off"]
    d.on_result("lord abort", {})
    d.tick()

    # withdraw / retreat executes at once (player 2026-12-10)
    d.on_result("infantry one withdraw", {})
    d.tick()
    assert b.sent[-1] == ("withdraw", "Infantry_1", None) and r.said[-1] == ["Infantry one", "withdrawing"]
    d.on_result("i one retreat", {})
    d.tick()
    assert b.sent[-1] == ("withdraw", "Infantry_1", None)

    # radio off confirms itself, then mutes; radio on unmutes and confirms
    d.on_result("radio off", {})
    d.tick()
    assert r.said[-1] == ["Radio off"] and r.enabled is False
    d.on_result("lord halt", {})
    d.tick()
    assert b.sent[-1] == ("halt", "Lord", None) and r.said[-1] == ["Radio off"]
    d.on_result("radio on", {})
    d.tick()
    assert r.enabled is True and r.said[-1] == ["Radio on"]

    # a unit dies: dropped from the grammar
    b.ros = roster(["Lord", "Artillery_1"], ["Hostile_Cavalry_2"])
    d.tick()
    assert "infantry one" not in v.phrases and len(v.phrases) < n

    # session ends: back to the no-battle grammar
    b.state = "ended"
    d.tick()
    assert "lord" not in v.phrases and "group one" in v.phrases
    b.state = "ready"
    d.tick()
    assert "lord" in v.phrases

    # settings (MCT page, via the heartbeat): chime/buzz, fixed voice, talk-key badges, off switch
    beeps, voices = [], []
    r.beep = lambda kind: beeps.append(kind)
    r.set_voice = lambda choice: voices.append(choice)
    b.opts = dict(enabled="1", confirm="tones", voice="lizardmen", friendly_badges="talk", enemy_badges="always")
    d.tick()
    assert voices[-1] == "lizardmen"
    k = len(r.said)
    d.on_result("lord halt", {})
    d.tick()
    assert beeps[-1] == "ok" and len(r.said) == k                    # chime instead of a spoken reply
    d.on_result("lord dance", {})
    d.tick()
    assert beeps[-1] == "bad"
    d.ptt_event(True)
    d.ptt_event(False)
    d.tick()
    assert b.sent[-2:] == [("ptt", None, "on"), ("ptt", None, "off")]
    b.opts = dict(b.opts, confirm="silent", friendly_badges="always")
    d.tick()
    n_beeps, n_sent = len(beeps), len(b.sent)
    d.ptt_event(True)
    d.on_result("lord halt", {})
    d.tick()
    assert len(beeps) == n_beeps and len(r.said) == k and b.sent[-1] == ("halt", "Lord", None)
    assert ("ptt", None, "on") not in b.sent[n_sent:]                # no badge is in talk mode now
    b.opts = dict(b.opts, enabled="0")
    d.tick()
    n_sent = len(b.sent)
    d.on_result("lord halt", {})
    d.tick()
    assert len(b.sent) == n_sent                                     # switched off: nothing sent
    b.opts = dict(b.opts, enabled="1", camera_follow="on")          # camera follows a single unit's order
    d.tick()
    d.on_result("lord attack enemy c two", {})
    d.tick()
    assert b.sent[-1] == ("attack", "Lord", "Hostile_Cavalry_2") and b.follow is True

    # "all units": the game's select-all shortcut in one go when it selects exactly the army; else card clicks
    b.answers["selected"] = dict(status="ok", reason="selected", sel="Lord,Artillery_1")
    n = len(b.sent)
    d.on_result("all units halt", {})
    d.tick()
    # (the Shift range is tried first; the fake game gives no range, so the shortcut follows, no card Ctrl+clicks)
    assert ("selectall", None, "all") in b.sent[n:] and len([s for s in b.sent[n:] if s[0] == "select"]) == 2, \
        b.sent[n:]
    b.answers["selected"] = dict(status="ok", reason="selected", sel="Lord")
    n = len(b.sent)
    d.on_result("all units halt", {})
    d.tick()
    assert [s for s in b.sent[n:] if s[0] == "select"], b.sent[n:]          # mismatch: cards clicked instead
    del b.answers["selected"]

    # "all units" the player's way: first card, Shift+click the last card (range), nothing else
    b.answers["select"] = dict(status="ok", reason="selected", sel_after="Lord,Artillery_1")
    n = len(b.sent)
    d.on_result("all units halt", {})
    d.tick()
    sel = [s for s in b.sent[n:] if s[0] in ("select", "selectall")]
    assert sel == [("select", "Lord", None), ("select", "Artillery_1", None)], b.sent[n:]
    del b.answers["select"]
    print("test_daemon OK")


if __name__ == "__main__":
    main()
