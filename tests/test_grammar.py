"""Offline checks for tw3vc.grammar (run: python -I tests/test_grammar.py)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import tw3vc.grammar as g  # noqa: E402

ROSTER = {
    "friendly": [{"cs": "Lord", "state": "ok"}, {"cs": "Infantry_1", "state": "ok"}, {"cs": "Infantry_2", "state": "ok"},
                 {"cs": "Artillery_1", "state": "ok"}, {"cs": "Flyer_1", "state": "routing"},
                 {"cs": "Cavalry_12", "state": "dead"}],
    "hostile": [{"cs": "Hostile_Lord", "state": "ok"}, {"cs": "Hostile_Infantry_2", "state": "ok"},
                {"cs": "Hostile_Cavalry_21", "state": "ok"}, {"cs": "Hostile_Infantry_5", "state": "ok"}],
}


def C(verb, unit=None, target=None):
    return dict(verb=verb, unit=unit, target=target)


def main():
    assert g.number_words(1) == "one" and g.number_words(20) == "twenty" and g.number_words(99) == "ninety nine"
    assert g.number_words(17) == "seventeen" and g.number_words(40) == "forty"
    for bad in (0, 100):
        try:
            g.number_words(bad)
            raise AssertionError("accepted %d" % bad)
        except ValueError:
            pass
    assert g.callsign_words("Lord") == "lord"
    assert g.callsign_words("Hostile_Cavalry_21") == "hostile cavalry twenty one"
    assert g.badge_words("Hostile_Chariot_1") == "c h one" and g.badge_words("Lord") == "l"
    phrases, table = g.build(ROSTER)
    cases = {
        # subjects: names, badges
        "infantry two halt": C("halt", "Infantry_2"),
        "i two halt": C("halt", "Infantry_2"),
        "l halt": C("halt", "Lord"),
        "lord fall back": C("fallback", "Lord"),
        "  Infantry  One   ADVANCE ": C("advance", "Infantry_1"),
        # order synonyms
        "lord stop": C("halt", "Lord"), "lord hold": C("halt", "Lord"), "lord hold position": C("halt", "Lord"),
        "lord abort": C("halt", "Lord"), "i one forward": C("advance", "Infantry_1"),
        "i one move forward": C("advance", "Infantry_1"), "i one pull back": C("fallback", "Infantry_1"),
        "i one back up": C("fallback", "Infantry_1"),
        "infantry one withdraw": C("withdraw", "Infantry_1"), "i one retreat": C("withdraw", "Infantry_1"),
        "artillery one melee mode": C("melee", "Artillery_1", "on"), "i two melee": C("melee", "Infantry_2", "on"),
        "infantry two ranged mode": C("melee", "Infantry_2", "off"), "i two ranged": C("melee", "Infantry_2", "off"),
        "infantry two hold fire": C("fire", "Infantry_2", "hold"), "i two cease fire": C("fire", "Infantry_2", "hold"),
        "infantry two fire at will": C("fire", "Infantry_2", "free"), "i two open fire": C("fire", "Infantry_2", "free"),
        "i two weapons free": C("fire", "Infantry_2", "free"),
        "i two skirmish mode on": C("skirmish", "Infantry_2", "on"), "lord skirmish off": C("skirmish", "Lord", "off"),
        "artillery one drop guns": C("drop", "Artillery_1"), "a one abandon guns": C("drop", "Artillery_1"),
        "flyer one land": C("fly", "Flyer_1", "land"), "f one touch down": C("fly", "Flyer_1", "land"),
        "lord take off": C("fly", "Lord", "takeoff"), "f one fly": C("fly", "Flyer_1", "takeoff"),
        # attack: every enemy form, every attack word
        "artillery one attack hostile infantry two": C("attack", "Artillery_1", "Hostile_Infantry_2"),
        "i one attack enemy i two": C("attack", "Infantry_1", "Hostile_Infantry_2"),
        "i one attack enemy infantry two": C("attack", "Infantry_1", "Hostile_Infantry_2"),
        "i one attack i two": C("attack", "Infantry_1", "Hostile_Infantry_2"),
        "i one attack infantry two": C("attack", "Infantry_1", "Hostile_Infantry_2"),
        "lord engage enemy l": C("attack", "Lord", "Hostile_Lord"),
        "lord charge lord": C("attack", "Lord", "Hostile_Lord"),
        "lord attack enemy c twenty one": C("attack", "Lord", "Hostile_Cavalry_21"),
        "flyer one attack hostile cavalry twenty one": C("attack", "Flyer_1", "Hostile_Cavalry_21"),
        # move to / camera: friendly first, named enemy, bare enemy name when no friendly has it
        "infantry one move to lord": C("moveto", "Infantry_1", "Lord"),
        "i one go to i two": C("moveto", "Infantry_1", "Infantry_2"),
        "i one move to enemy i two": C("moveto", "Infantry_1", "Hostile_Infantry_2"),
        "infantry one move to hostile lord": C("moveto", "Infantry_1", "Hostile_Lord"),
        "i one move to i five": C("moveto", "Infantry_1", "Hostile_Infantry_5"),
        "camera hostile lord": C("focus", None, "Hostile_Lord"), "camera i two": C("focus", "Infantry_2"),
        "focus enemy i two": C("focus", None, "Hostile_Infantry_2"), "show me lord": C("focus", "Lord"),
        "look at i five": C("focus", None, "Hostile_Infantry_5"),
        # groups and compound subjects
        "group three": C("group", None, "3"), "control group two": C("group", None, "2"),
        "select group four": C("group", None, "4"), "task group one": C("group", None, "1"),
        "group two attack enemy i two": C("attack", "Group_2", "Hostile_Infantry_2"),
        "control group two halt": C("halt", "Group_2"), "task group one retreat": C("withdraw", "Group_1"),
        "group three move to lord": C("moveto", "Group_3", "Lord"),
        "calling all units halt": C("halt", "All"), "all units advance": C("advance", "All"),
        "everyone fall back": C("fallback", "All"),
        "calling all infantry attack enemy l": C("attack", "All_Infantry", "Hostile_Lord"),
        "all artillery hold fire": C("fire", "All_Artillery", "hold"),
        "calling all fliers land": C("fly", "All_Flyer", "land"),
        "active units attack i two": C("attack", "Active", "Hostile_Infantry_2"),
        "selected units halt": C("halt", "Active"),
        "i one plus i two attack enemy i two": C("attack", "Infantry_1+Infantry_2", "Hostile_Infantry_2"),
        "i one and i two and a one fall back": C("fallback", "Infantry_1+Infantry_2+Artillery_1"),
        "infantry one plus lord move to enemy l": C("moveto", "Infantry_1+Lord", "Hostile_Lord"),
        "i one and group two charge i two": C("attack", "Infantry_1+Group_2", "Hostile_Infantry_2"),
        "i one plus i one halt": C("halt", "Infantry_1"),
        # battle 3 (2026-12-10) phrasings
        "unit a one drop guns": C("drop", "Artillery_1"), "units a one drop artillery": C("drop", "Artillery_1"),
        "a one camera": C("focus", "Artillery_1"), "unit i two camera": C("focus", "Infantry_2"),
        "group one camera": C("focus", "Group_1"), "camera on lord": C("focus", "Lord"),
        "select a one camera": C("select", "Artillery_1", "camera"), "select i two": C("select", "Infantry_2"),
        "select group two": C("group", None, "2"), "select a one and i two": C("select", "Artillery_1+Infantry_2"),
        "group one and two attack l": C("attack", "Group_1+Group_2", "Hostile_Lord"),
        "i one and two halt": C("halt", "Infantry_1+Infantry_2"),
        "i two toggle skirmish mode": C("toggle", "Infantry_2", "skirmish"),
        "i two skirmish mode": C("toggle", "Infantry_2", "skirmish"),
        "i two toggle skirmish mode on": C("skirmish", "Infantry_2", "on"),
        "i two toggle fire": C("toggle", "Infantry_2", "fire"), "f one toggle flying": C("toggle", "Flyer_1", "fly"),
        "unit a one and unit i one attack i two": C("attack", "Artillery_1+Infantry_1", "Hostile_Infantry_2"),
        # globals
        "confirm": C("confirm"), "yes": C("confirm"), "affirmative": C("confirm"),
        "cancel": C("cancel"), "no": C("cancel"), "negative": C("cancel"),
        "hostile tags off": C("tags", None, "off"), "enemy tags on": C("tags", None, "on"),
        "radio off": C("radio", None, "off"), "radio on": C("radio", None, "on"),
    }
    for text, want in cases.items():
        got = g.parse(text, table)
        assert got == want, (text, got, want)
    for text in ("infantry one", "cavalry twelve halt", "infantry one move to infantry one", "hostile lord halt",
                 "lord attack i one", "lord attack enemy i one", "i one attack lord plus", "group ten halt", "calling all cavalry",
                 "i one plus", "plus i one halt", "i one halt halt", "camera", "",
                 None, "lord attack infantry one"):
        assert g.parse(text, table) is None, text
    assert len(phrases) == len(set(phrases)) and "enemy i two" in phrases and "plus" in phrases
    _, empty = g.build(None)
    assert g.parse("group two", empty) == C("group", None, "2") and g.parse("lord halt", empty) is None
    # closest enemy (player 2026-12-10)
    for s in ("i one engage closest enemy", "i one attack nearest enemy", "i one attack the closest enemy"):
        c = g.parse(s, table)
        assert c["verb"] == "attack" and c["target"] == "nearest" and c["unit"] == "Infantry_1", (s, c)
    c = g.parse("group two engage enemy", table)
    assert c["verb"] == "attack" and c["target"] == "nearest" and c["unit"] == "Group_2", c
    # battle 9: remove from group, bare engage
    assert g.parse("remove i one from group two", table) == C("ungroup", "Infantry_1", "2")
    assert g.parse("i one remove form control group two", table) == C("ungroup", "Infantry_1", "2")
    assert g.parse("i one form control group two", table) == C("makegroup", "Infantry_1", "2")
    assert g.parse("i one engage", table) == C("attack", "Infantry_1", "nearest")
    # battles 15-16: his phrasing as heard
    assert g.parse("i one i two lord attack closest unit", table) == C("attack", "Infantry_1+Infantry_2+Lord", "nearest")
    assert g.parse("i one i two control group one", table) == C("makegroup", "Infantry_1+Infantry_2", "1")
    assert g.parse("i one add to attack closest enemy", table) == C("attack", "Infantry_1+Infantry_2", "nearest")
    assert g.parse("i one add to group two", table) == C("makegroup", "Infantry_1", "2")
    assert g.parse("select infantry one two", table) == C("select", "Infantry_1+Infantry_2", None)
    assert g.parse("lord mode to location", table) == C("moveto", "Lord", "cursor")
    assert g.parse("at lord halt", table) == C("halt", "Lord", None)
    assert g.parse("hostile lord halt", table) is None
    print("test_grammar OK phrases=%d" % len(phrases))


if __name__ == "__main__":
    main()
