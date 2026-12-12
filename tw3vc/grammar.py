"""Voice grammar v2 (2026-12-10): building blocks for the recogniser + a parser that assembles the command.

Why blocks: Vosk's grammar lets listed phrases follow one another, so the recogniser is given the pieces (who, order,
target, connectors) instead of every whole sentence, and parse() checks the sentence. This keeps the grammar small
for any army and lets every synonym work everywhere (player 2026-12-10: "don't exclude words that can mean the
same thing. Make it user friendly").

Sentence shapes (no commas are spoken):
  <who> [plus|and <who>]... <order>
  <order>   halt | stop | hold | hold position | abort | cease                    -> halt
            advance | forward | move forward | push forward                     -> advance
            fall back | pull back | back up | move back                         -> fall back
            withdraw | retreat   (executes at once, no confirm; player 2026-12-10)  -> withdraw
            attack | engage | charge  <enemy>
            move to | go to  <anyone>
            melee mode [on] | melee | ranged mode | ranged | melee mode off
            hold fire | cease fire  /  fire at will | open fire | weapons free
            skirmish [mode] on | skirmish [mode] off
            land | touch down  /  take off | lift off | fly
            drop guns | drop the guns | abandon guns | drop artillery
            toggle <x> (flip skirmish/fire/melee/flying by clicking the game's button); "toggle" before any order
            camera | focus   (after the unit: "i two camera")
  camera | focus | look at | show me  <anyone>
  select <who> [camera]                       (one unit or one group; with camera the view jumps there too)
  [select] group <n> | control group <n> | task group <n>                        -> select control group n
  hostile tags off|on | enemy tags off|on | tags off|on;  radio off|on;  confirm|yes|affirmative;  cancel|no|negative
<who>     ["unit"] a friendly callsign ("infantry three") or its card badge ("i three", "l"); group/control group/task group <n>;
          calling all units | all units | everyone | everybody; [calling] all <infantry|cavalry|chariots|monsters|
          flyers|fliers|artillery|heroes>; active units | selected units | selection | active group
          "i one and two" / "group one and two": a bare number after plus/and keeps the type of the unit before
<enemy>   hostile/enemy <type> <n>, enemy <badge>, or just <type> <n> / <badge> (after an attack word only enemies count)
<anyone>  a friendly callsign or badge; an enemy with hostile/enemy; a bare enemy name if no friendly unit has it
Several subjects become one compound unit "A+B" (members resolved by tw3vc.daemon).
"""
import re

ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
        "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]

# spoken -> (bridge verb, target)
ORDERS = {
    "halt": ("halt", None), "stop": ("halt", None), "hold": ("halt", None), "hold position": ("halt", None),
    "abort": ("halt", None), "cease": ("halt", None),
    "advance": ("advance", None), "forward": ("advance", None), "move forward": ("advance", None),
    "push forward": ("advance", None),
    "fall back": ("fallback", None), "pull back": ("fallback", None), "back up": ("fallback", None),
    "move back": ("fallback", None),
    "withdraw": ("withdraw", None), "retreat": ("withdraw", None),
    "melee mode": ("melee", "on"), "melee mode on": ("melee", "on"), "melee": ("melee", "on"),
    "ranged mode": ("melee", "off"), "ranged": ("melee", "off"), "melee mode off": ("melee", "off"),
    "hold fire": ("fire", "hold"), "cease fire": ("fire", "hold"),
    "fire at will": ("fire", "free"), "open fire": ("fire", "free"), "weapons free": ("fire", "free"),
    "skirmish mode on": ("skirmish", "on"), "skirmish on": ("skirmish", "on"),
    "skirmish mode off": ("skirmish", "off"), "skirmish off": ("skirmish", "off"),
    "land": ("fly", "land"), "touch down": ("fly", "land"),
    "take off": ("fly", "takeoff"), "lift off": ("fly", "takeoff"), "fly": ("fly", "takeoff"),
    "drop guns": ("drop", None), "drop the guns": ("drop", None), "abandon guns": ("drop", None),
    "drop artillery": ("drop", None), "abandon artillery": ("drop", None),
    # flip without saying on/off: the mod clicks the game's own button (battle 3: "i four toggle skirmish mode")
    "skirmish": ("toggle", "skirmish"), "skirmish mode": ("toggle", "skirmish"),
    "fire mode": ("toggle", "fire"), "flying": ("toggle", "fly"),
    # battle 6: "i three activate guard mode", "c one toggle unit speed" - the game's guard and run/walk buttons
    # player 2026-12-10: "i one move to location" = to the ground under the mouse pointer
    "move to location": ("moveto", "cursor"), "move here": ("moveto", "cursor"), "go here": ("moveto", "cursor"),
    "move there": ("moveto", "cursor"), "go there": ("moveto", "cursor"), "move to cursor": ("moveto", "cursor"),
    "move to position": ("moveto", "cursor"), "move to pointer": ("moveto", "cursor"),
    "move to my mouse": ("moveto", "cursor"), "move to mouse": ("moveto", "cursor"), "go to location": ("moveto", "cursor"),
    "move to that location": ("moveto", "cursor"), "move to this location": ("moveto", "cursor"),
    "move to that position": ("moveto", "cursor"), "go to that location": ("moveto", "cursor"),
    "move to the location": ("moveto", "cursor"), "move to marker": ("moveto", "cursor"),
    # battle 9 "all units engage": an attack word alone = the closest enemy
    "engage": ("attack", "nearest"), "attack": ("attack", "nearest"), "charge": ("attack", "nearest"),
    "guard mode": ("toggle", "guard"), "guard": ("toggle", "guard"), "activate guard mode": ("toggle", "guard"),
    "deactivate guard mode": ("toggle", "guard"), "guard mode on": ("toggle", "guard"),
    "guard mode off": ("toggle", "guard"), "turn on guard mode": ("toggle", "guard"),
    "turn off guard mode": ("toggle", "guard"), "hold the line": ("toggle", "guard"),
    "disable guard mode": ("toggle", "guard"), "d select guard mode": ("toggle", "guard"),   # battle 16
    "run speed": ("toggle", "speed"), "toggle run speed": ("toggle", "speed"), "walk speed": ("toggle", "speed"),
    "toggle walk speed": ("toggle", "speed"), "toggle run": ("toggle", "speed"), "toggle walk": ("toggle", "speed"),
    "unit speed": ("toggle", "speed"), "speed": ("toggle", "speed"), "change speed": ("toggle", "speed"),
    "move speed": ("toggle", "speed"), "run": ("toggle", "speed"), "walk": ("toggle", "speed"),
    "run mode": ("toggle", "speed"), "walk mode": ("toggle", "speed"), "change pace": ("toggle", "speed"),
    # battle 4: "a one man artillery" - put the crew back on the guns (mod verb reman: probe)
    # battle 5: "a one stop fire", "all artillery move to melee mode", "a two drop"
    "stop fire": ("fire", "hold"), "stop firing": ("fire", "hold"), "hold your fire": ("fire", "hold"),
    "cease firing": ("fire", "hold"), "start firing": ("fire", "free"),
    "move to melee mode": ("melee", "on"), "go to melee mode": ("melee", "on"), "switch to melee": ("melee", "on"),
    "move to ranged mode": ("melee", "off"), "go to ranged mode": ("melee", "off"), "switch to ranged": ("melee", "off"),
    "drop": ("drop", None),
    # battle 10: "drop weapons", "a one return to guns", "a one select weapons" (heard for collect/pick up)
    "drop weapons": ("drop", None), "drop your weapons": ("drop", None), "abandon weapons": ("drop", None),
    "return to guns": ("reman", None), "return to the guns": ("reman", None), "back to the guns": ("reman", None),
    "pick up weapons": ("reman", None), "collect weapons": ("reman", None), "select weapons": ("reman", None),
    "grab weapons": ("reman", None), "crew the guns": ("reman", None), "pick up guns": ("reman", None),
    "man weapons": ("reman", None), "man the weapons": ("reman", None), "man your weapons": ("reman", None),
    "man the guns": ("reman", None), "man guns": ("reman", None), "man artillery": ("reman", None),
    "man the artillery": ("reman", None), "man your artillery": ("reman", None), "remount guns": ("reman", None),
    # battle 4: "all units retreat confirm" - withdraw at once, no second step
    "retreat confirm": ("withdraw", "now"), "withdraw confirm": ("withdraw", "now"),
    "confirm retreat": ("withdraw", "now"), "confirm withdraw": ("withdraw", "now"),
}
# battle 4: "i three turn off skirmish" - turn on/off X, X on/off
for _w, _v in (("skirmish", "skirmish"), ("skirmish mode", "skirmish"), ("fire at will", "fire"), ("melee", "melee"),
               ("melee mode", "melee")):
    for _s, _t in (("on", "on"), ("off", "off")):
        _verb, _arg = {"skirmish": ("skirmish", _t), "melee": ("melee", _t),
                       "fire": ("fire", "free" if _t == "on" else "hold")}[_v]
        ORDERS["turn %s %s" % (_s, _w)] = (_verb, _arg)
        ORDERS["turn %s %s" % (_w, _s)] = (_verb, _arg)
        ORDERS.setdefault("%s %s" % (_w, _s), (_verb, _arg))
# "toggle" in front of any order is accepted; "toggle X" without on/off flips it
for _k, _v in list(ORDERS.items()):
    ORDERS["toggle " + _k] = _v
ORDERS.update({"toggle melee": ("toggle", "melee"), "toggle melee mode": ("toggle", "melee"),
               "toggle fire at will": ("toggle", "fire"), "toggle fire": ("toggle", "fire"),
               "toggle fly": ("toggle", "fly"), "toggle flying": ("toggle", "fly")})
FILLER = ["unit", "units"]            # battle 3: "unit a two drop guns" (EndWar habit)
SELECT_WORDS = ["select"]
ADD_WORDS = ["add", "also select", "shift select", "select also"]           # add to what is selected (Shift+click)
DESELECT_WORDS = ["deselect", "unselect", "remove", "ctrl click", "control click", "the select", "d select"]   # drop from selection
ATTACK_WORDS = ["attack", "engage", "charge", "fire at", "fire on", "shoot", "shoot at", "target"]
MOVE_WORDS = ["move to", "go to", "return to", "head to", "go back to", "regroup on", "regroup at"]
CAMERA_WORDS = ["camera", "camera on", "focus", "focus on", "look at", "show me"]
CONNECT = ["plus", "and"]
GROUP_WORDS = ["group", "control group", "task group", "select group", "control"]
MAKE_GROUP_WORDS = ["create group", "make group", "form group", "create control group", "make control group",
                    "form control group", "make a group", "make a control group", "set group", "assign group",
                    "assign to group", "add to group"]
ALL_WORDS = ["calling all units", "all units", "all unit", "everyone", "everybody"]
ACTIVE_WORDS = ["active units", "selected units", "selection", "active group", "units", "the units"]
TYPE_PLURALS = {"infantry": "Infantry", "cavalry": "Cavalry", "chariots": "Chariot", "monsters": "Monster",
                "flyers": "Flyer", "fliers": "Flyer",
                # player 2026-12-10 (authorised): "select flying unit"
                "flying unit": "Flyer", "flying units": "Flyer", "flying": "Flyer", "flyer units": "Flyer", "artillery": "Artillery", "heroes": "Hero",
                # player 2026-12-10: bows, crossbows, guns, javelins, horse archers = Ranged (badge R)
                "ranged": "Ranged", "ranged units": "Ranged", "missile units": "Ranged", "missiles": "Ranged",
                "archers": "Ranged", "shooters": "Ranged", "missile troops": "Ranged"}
GLOBALS = {
    "hostile tags off": ("tags", "off"), "hostile tags on": ("tags", "on"), "enemy tags off": ("tags", "off"),
    "enemy tags on": ("tags", "on"), "tags off": ("tags", "off"), "tags on": ("tags", "on"),
    "radio off": ("radio", "off"), "radio on": ("radio", "on"),
    "confirm": ("confirm", None), "yes": ("confirm", None), "affirmative": ("confirm", None),
    "confirm confirm": ("confirm", None), "confirmed": ("confirm", None), "confirm withdraw": ("confirm", None),
    "confirm retreat": ("confirm", None), "withdraw confirm": ("confirm", None), "retreat confirm": ("confirm", None),
    "cancel": ("cancel", None), "no": ("cancel", None), "negative": ("cancel", None),
}
# player 2026-12-10 (authorised new commands): battle time controls, "game pause / normal speed / fast forward /
# slow motion", as the speed buttons by the minimap (pause, play, slow_mo = half, fwd = forward, ffwd = fast forward)
SPEED_WORDS = {      # player's wording 2026-12-10: Game Pause / Half Speed / Normal Speed or Play / Forward / Fast Forward
    "pause": ["game pause", "pause game", "pause the game", "game paused", "pause"],
    "normal": ["game normal speed", "game play", "normal speed", "game normal", "play game", "game resume",
               "resume game", "resume", "unpause", "game unpause"],
    "slow": ["game half speed", "half speed", "game slow motion", "slow motion", "game slow mo", "game slow"],
    "fast": ["game forward", "forward game", "game speed up"],
    "faster": ["game fast forward", "fast forward", "game fast", "game fast speed", "game fastest", "game max speed"],
}
for _speed, _phrases in SPEED_WORDS.items():
    for _p in _phrases:
        GLOBALS[_p] = ("speed", _speed)
ENEMY_WORDS = ["hostile", "enemy"]
# player 2026-12-10: "i one engage closest enemy" - the mod picks the nearest visible enemy for each unit
NEAREST_WORDS = ["closest enemy", "nearest enemy", "closest hostile", "nearest hostile", "the closest enemy",
                 "the nearest enemy", "closest target", "nearest target", "closest", "nearest", "the enemy", "enemy",
                 # battle 15 "all units attack closest unit", "attack enemy units"
                 "closest unit", "closest units", "nearest unit", "nearest units", "closest enemy unit",
                 "nearest enemy unit", "closest enemy units", "enemy unit", "enemy units", "the closest unit"]
# badge letters, as on the cards and flags (tw3vc_main.lua SHORT), spoken letter by letter
BADGE = {"Lord": "l", "Hero": "h", "Infantry": "i", "Cavalry": "c", "Chariot": "c h", "Monster": "m", "Flyer": "f",
         "Artillery": "a", "Ranged": "r", "Unit": "u"}


def number_words(n):
    """1..99 -> 'one' .. 'ninety nine'."""
    if not 1 <= n <= 99:
        raise ValueError("callsign numbers are 1-99: %r" % n)
    if n < 20:
        return ONES[n]
    t, o = divmod(n, 10)
    return TENS[t] + ("" if o == 0 else " " + ONES[o])


NUMBERS = {number_words(n): n for n in range(1, 100)}


def callsign_words(cs):
    """'Infantry_2' -> 'infantry two'; 'Lord' -> 'lord'; 'Hostile_Infantry_2' -> 'hostile infantry two'."""
    out = []
    for part in cs.split("_"):
        out.append(number_words(int(part)) if part.isdigit() else part.lower())
    return " ".join(out)


def badge_words(cs):
    """Spoken badge: 'Infantry_3' -> 'i three', 'Lord' -> 'l', 'Hostile_Chariot_1' -> 'c h one'; None if no badge."""
    parts = cs.split("_")
    if parts[0] == "Hostile":
        parts = parts[1:]
    if not parts or parts[0] not in BADGE:
        return None
    return " ".join([BADGE[parts[0]]] + [number_words(int(p)) for p in parts[1:] if p.isdigit()])


def plain_forms(cs):
    """Name and badge without any hostile/enemy word: 'Hostile_Infantry_2' -> ['infantry two', 'i two']."""
    w = callsign_words(cs)
    if w.startswith("hostile "):
        w = w[len("hostile "):]
    b = badge_words(cs)
    out = [w] + ([b] if b and b != w else [])
    if w.startswith("ranged "):                   # "missile two" / "archer two" also name Ranged_2
        out += ["missile" + w[6:], "archer" + w[6:]]
    return out


class Parser:
    """Holds the phrase -> meaning maps for one roster and parses recognised text."""

    def __init__(self, friendly, hostile):
        self.friendly, self.hostile = friendly, hostile
        self.subjects = {}                       # spoken -> unit id
        for cs in friendly:
            for f in plain_forms(cs):
                self.subjects[f] = cs
        if friendly:
            for n in range(1, 10):
                for g in GROUP_WORDS:
                    self.subjects["%s %s" % (g, number_words(n))] = "Group_%d" % n
            for w in ALL_WORDS:
                self.subjects[w] = "All"
            for w, typ in TYPE_PLURALS.items():
                self.subjects["all " + w] = "All_" + typ
                self.subjects["calling all " + w] = "All_" + typ
                # battle 8 "infantry units attack c two": the type alone, or with "units", = all of that type
                self.subjects.setdefault(w + " units", "All_" + typ)
                self.subjects.setdefault(w, "All_" + typ)
                self.subjects.setdefault("all %s units" % w, "All_" + typ)
            # battle 8: "on" heard for "one" after group words ("create group on", "group on attack ...")
            for g in GROUP_WORDS:
                self.subjects["%s on" % g] = "Group_1"
            if "Lord" in friendly:
                self.subjects["l one"] = "Lord"                  # battle 8 "l one camera"
                self.subjects["lord one"] = "Lord"               # battle 16 "lord one camera"
            for w in ACTIVE_WORDS:
                self.subjects[w] = "Active"
        self.friendly_names = {}                 # spoken -> friendly callsign (targets)
        for cs in friendly:
            for f in plain_forms(cs):
                self.friendly_names[f] = cs
        self.enemy_bare = {}                     # 'infantry two' / 'i two' -> hostile callsign
        self.enemy_named = {}                    # 'hostile infantry two' / 'enemy i two' -> hostile callsign
        for cs in hostile:
            for f in plain_forms(cs):
                self.enemy_bare[f] = cs
                for e in ENEMY_WORDS:
                    self.enemy_named["%s %s" % (e, f)] = cs

    def phrases(self):
        """The building blocks handed to the recogniser."""
        out = set(ORDERS) | set(ATTACK_WORDS) | set(MOVE_WORDS) | set(CAMERA_WORDS) | set(CONNECT) | set(GLOBALS)
        out |= set(NEAREST_WORDS)
        out |= set(FILLER) | set(SELECT_WORDS) | set(ADD_WORDS) | set(DESELECT_WORDS) | {number_words(n) for n in range(1, 21)}
        out |= {"%s %s" % (g, number_words(n)) for g in MAKE_GROUP_WORDS for n in range(1, 10)}
        out |= {"%s on" % g for g in MAKE_GROUP_WORDS}
        out |= set(self.subjects) | set(self.friendly_names) | set(self.enemy_bare) | set(self.enemy_named)
        out |= {"%s %s" % (g, number_words(n)) for g in GROUP_WORDS for n in range(1, 10)}
        return sorted(out)

    def enemy(self, words):
        if words in NEAREST_WORDS:
            return "nearest"
        return self.enemy_named.get(words) or self.enemy_bare.get(words)

    def anyone(self, words):
        """Move/camera target: named enemy, then friendly, then a bare enemy name nobody friendly has, then a control
        group ("group three move to group one", battle 5; resolved by tw3vc.daemon to the group's first unit)."""
        t = self.enemy_named.get(words) or self.friendly_names.get(words) or self.enemy_bare.get(words)
        if t is None and self.subjects.get(words, "").startswith("Group_"):
            t = self.subjects[words]
        return t

    def parse(self, text):
        words = " ".join((text or "").lower().split())
        if not words:
            return None
        words = (" %s " % words).replace(" mode to ", " move to ").strip()     # battle 15: "lord mode to location"
        if words in GLOBALS:
            verb, target = GLOBALS[words]
            return dict(verb=verb, unit=None, target=target)
        for g in GROUP_WORDS:                               # "group two" alone: select it
            for n in range(1, 10):
                if words == "%s %s" % (g, number_words(n)):
                    return dict(verb="group", unit=None, target=str(n))
        for c in sorted(CAMERA_WORDS, key=len, reverse=True):
            if words.startswith(c + " "):
                rest = words[len(c) + 1:]
                units = self._subjects(rest.split()) if self.friendly else None
                if units and not self.enemy_named.get(rest):      # battle 9 "camera i one": select it too
                    return dict(verb="focus", unit=units, target=None)
                t = self.anyone(rest)
                if t:
                    return dict(verb="focus", unit=None, target=t)
        toks = words.split()
        for vw, vb in (("drop", "drop"), ("abandon", "drop"), ("man", "reman"), ("remount", "reman")):
            if words.startswith(vw + " "):          # battle 13 "drop artillery": order word first, then who
                units = self._subjects(words[len(vw) + 1:].split()) if self.friendly else None
                if units:
                    return dict(verb=vb, unit=units, target=None)
        # battle 9 "m one remove form control group one" ("form" heard for "from" only when "remove" is said:
        # "m one form control group one" creates the group)
        m = re.match(r"^(?:remove |take )?(.+?) (?:remove )?(from|form|out of) (.+)$", words)
        if m and m.group(2) == "form" and "remove" not in words.split():
            m = None
        if m and self.subjects.get(m.group(3), "").startswith("Group_"):
            units = self._subjects(m.group(1).split())
            if units:
                return dict(verb="ungroup", unit=units, target=self.subjects[m.group(3)].split("_")[1])
        for g in MAKE_GROUP_WORDS:              # "[<who>] create group <n>" / "create group <n> <who>" (battle 5)
            for n, nw in [(k, number_words(k)) for k in range(1, 10)] + [(1, "on")]:   # battle 8: "on" for "one"
                tail = "%s %s" % (g, nw)
                if words == tail:
                    return dict(verb="makegroup", unit=None, target=str(n))
                if words.endswith(" " + tail):
                    units = self._subjects(words[:-len(tail) - 1].split())
                    return dict(verb="makegroup", unit=units, target=str(n)) if units else None
                if words.startswith(tail + " "):
                    units = self._subjects(words[len(tail) + 1:].split())
                    return dict(verb="makegroup", unit=units, target=str(n)) if units else None
        for w, verb, tgt in [(w, "select", "add") for w in ADD_WORDS] + [(w, "deselect", None) for w in DESELECT_WORDS]:
            if words.startswith(w + " "):
                units = self._subjects(words[len(w) + 1:].split())
                if units:
                    return dict(verb=verb, unit=units, target=tgt)
        if toks[0] in SELECT_WORDS and len(toks) > 1:
            cam = None
            if toks[-1] in ("camera", "focus"):
                cam, toks = "camera", toks[:-1]
            units = self._subjects(toks[1:])
            return dict(verb="select", unit=units, target=cam) if units else None
        cmd = self._order(toks)
        if cmd is None and self.friendly:       # battle 6 "toggle guard mode": no unit named = the selected units
            rest = self._rest(toks)
            if rest is not None and rest[0] not in ("focus",):
                return dict(verb=rest[0], unit="Active", target=rest[1])
        if cmd is None:                         # battle 5 "all infantry group one": units then a group = make group
            units = self._subjects(toks)
            parts = units.split("+") if units else []
            if len(parts) >= 2 and parts[-1].startswith("Group_"):
                return dict(verb="makegroup", unit="+".join(parts[:-1]), target=parts[-1].split("_")[1])
        return cmd

    def _subjects(self, toks):
        """A complete subject list (nothing after it) -> unit id string, or None."""
        r = self._order(toks + ["halt"])
        return r["unit"] if r and r["verb"] == "halt" else None

    @staticmethod
    def _number(toks, i):
        """Longest number word sequence at i -> (n, end) or None."""
        for j in (i + 2, i + 1):
            n = NUMBERS.get(" ".join(toks[i:j])) if j <= len(toks) else None
            if n:
                return n, j
        return None

    def _subject_at(self, toks, i, prev):
        """Subjects starting at i, longest first: (end, unit) candidates. A leading "unit" is skipped. A bare number
        after plus/and keeps the type of the previous subject ("i one and two" -> Infantry_2, "group one and two")."""
        out = []
        starts = [i + 1, i] if i < len(toks) and toks[i] in FILLER else [i]
        for s0 in starts:
            for j in range(len(toks), s0, -1):
                s = " ".join(toks[s0:j])
                if s in self.subjects:
                    out.append((j, self.subjects[s]))
        if prev and "_" in prev and "+" not in prev:
            num = self._number(toks, i)
            if num:
                cand = prev.rsplit("_", 1)[0] + "_" + str(num[0])
                if cand in self.subjects.values():
                    out.append((num[1], cand))
        return out

    def _order(self, toks, prev=None):
        """<who> [plus|and <who>]... <order>; a subject is matched longest first where the rest still fits.
        prev: the subject just before (a juxtaposed bare number keeps its type: "infantry one two")."""
        units = []
        i = 0
        while True:
            hit = None
            for j, unit in self._subject_at(toks, i, units[-1] if units else prev):
                more = j < len(toks) and toks[j] in CONNECT
                # battle 4 "f one a one attack ...": another subject may follow without plus/and
                # battle 15 "infantry one infantry two lord move to location": any number of them
                nxt = not more and j < len(toks) and self._rest(toks[j:]) is None and self._order(toks[j:], unit) is not None
                if more or nxt or self._rest(toks[j:]) is not None:
                    hit = (j, unit)
                    break
            if hit is None:
                return None
            i, unit = hit
            if unit not in units:
                units.append(unit)
            if i < len(toks) and toks[i] in CONNECT:
                i += 1
                continue
            if self._rest(toks[i:]) is None:              # juxtaposed subject: keep reading subjects
                continue
            verb, target = self._rest(toks[i:])
            return dict(verb=verb, unit="+".join(units), target=target)

    def _rest(self, toks):
        s = " ".join(toks)
        if s in ORDERS:
            return ORDERS[s]
        if s in CAMERA_WORDS:                       # "i two camera": focus on that unit
            return ("focus", None)
        for a in ATTACK_WORDS:                      # every match tried: "shoot" and "shoot at" both
            if s.startswith(a + " "):
                t = self.enemy(s[len(a) + 1:])
                if t:
                    return ("attack", t)
        for m in MOVE_WORDS:
            if s.startswith(m + " "):
                t = self.anyone(s[len(m) + 1:])
                if t:
                    return ("moveto", t)
        return None


def build(roster):
    """roster: bridge roster dict (friendly/hostile lists of {'cs', 'state', ...}) or None.
    Returns (phrases, parser): building blocks for the recogniser and the Parser for parse()."""
    friendly = [u["cs"] for u in (roster or {}).get("friendly", []) if u.get("state") != "dead"]
    hostile = [u["cs"] for u in (roster or {}).get("hostile", [])]
    p = Parser(friendly, hostile)
    return p.phrases(), p


def parse(text, parser):
    """Recogniser text -> command dict {'verb', 'unit', 'target'}, or None if it is not a complete command.
    unit may be compound ('Group_2', 'All', 'All_Infantry', 'Active', 'Infantry_3+Group_2')."""
    cmd = parser.parse(text)
    if cmd is None and text:
        # battle 16: "chariot one add to attack a one" / "m to" / "and to" = "and two" (not "add to group")
        fixed = re.sub(r"\b(?:add|and|m) to\b(?! (?:control |task )?group)", "and two", text.lower())
        toks = fixed.split()
        # battle 16: a stray filler first word ("at artillery one ...", "a lord attack lord"); "eight two attack f one"
        # = "a two". Only filler words: "hostile lord halt" must not become "lord halt".
        lead = " ".join(toks[1:]) if toks[:1] and toks[0] in ("a", "at", "the", "uh", "um", "and") else ""
        # races battle: "halt units" = halt the selected units; a stray last word ("units go here man")
        tail = " ".join(toks[:-1]) if len(toks) > 1 and toks[-1] in ("units", "man", "now", "please") else ""
        for cand in [fixed, lead, tail, " ".join(["a"] + toks[1:]) if toks[:1] == ["eight"] else ""]:
            if cand and cand != text.lower():
                cmd = parser.parse(cand)
                if cmd:
                    break
    if cmd and cmd.get("unit") and cmd["verb"] == "moveto" and cmd["unit"] == cmd["target"]:
        return None
    return cmd
