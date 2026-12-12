"""Offline checks for tw3vc.replies (run: python -I tests/test_replies.py)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tw3vc.replies import reply, fixed_chunks  # noqa: E402

OK = dict(status="ok", reason="ordered")


def main():
    assert reply(dict(verb="attack", unit="Infantry_2", target="Hostile_Cavalry_5"), OK) == \
        ["Infantry two", "engaging", "Hostile cavalry five"]
    assert reply(dict(verb="moveto", unit="Lord", target="Infantry_12"), OK) == ["Lord", "moving to", "Infantry twelve"]
    assert reply(dict(verb="halt", unit="Lord"), OK) == ["Lord", "holding position"]
    assert reply(dict(verb="fallback", unit="Flyer_1"), OK) == ["Flyer one", "falling back"]
    assert reply(dict(verb="melee", unit="Infantry_3", target="on"), OK) == ["Infantry three", "switching to melee"]
    assert reply(dict(verb="melee", unit="Infantry_3", target="off"), OK) == ["Infantry three", "switching to ranged"]
    assert reply(dict(verb="drop", unit="Artillery_1", target=None), OK) == ["Artillery one", "abandoning the guns"]
    assert reply(dict(verb="fly", unit="Flyer_2", target="land"), OK) == ["Flyer two", "landing"]
    assert reply(dict(verb="fly", unit="Lord", target="takeoff"), OK) == ["Lord", "taking off"]
    assert reply(dict(verb="fly", unit="Infantry_1", target="land"), dict(status="rejected", reason="cannot_fly")) == [
        "Infantry one", "cannot fly"]
    assert reply(dict(verb="fly", unit="Flyer_1", target="land"), dict(status="rejected", reason="already_landed")) == [
        "Flyer one", "is already on the ground"]
    assert reply(dict(verb="drop", unit="Artillery_2", target=None), dict(status="rejected", reason="no_drop_button")) == [
        "Artillery two", "has no guns to drop"]
    assert reply(dict(verb="fire", unit="Infantry_3", target="hold"), OK) == ["Infantry three", "holding fire"]
    assert reply(dict(verb="fire", unit="Infantry_3", target="free"), OK) == ["Infantry three", "weapons free"]
    assert reply(dict(verb="skirmish", unit="Cavalry_2", target="on"), OK) == ["Cavalry two", "skirmish mode on"]
    assert reply(dict(verb="skirmish", unit="Cavalry_2", target="off"), OK) == ["Cavalry two", "skirmish mode off"]
    assert reply(dict(verb="skirmish", unit="Lord", target="on"), dict(status="rejected", reason="cannot_skirmish")) == \
        ["Lord", "cannot skirmish"]
    assert reply(dict(verb="withdraw", unit="Infantry_4"), OK) == ["Infantry four", "withdrawing"]
    assert reply(dict(verb="withdraw", unit="Infantry_4"), "armed") == ["Infantry four", "confirm withdraw"]
    assert reply(dict(verb="cancel"), "cancelled") == ["Withdraw cancelled"]
    assert reply(None, "unrecognised") == ["Say again"]
    assert reply(dict(verb="radio", unit=None, target="off"), "local") == ["Radio off"]
    assert reply(dict(verb="tags", unit=None, target="off"), dict(status="ok", reason="tags_off")) == ["Hostile tags off"]
    assert reply(dict(verb="focus", unit=None, target="Lord"), dict(status="ok", reason="focused")) == []
    assert reply(dict(verb="attack", unit="Lord", target="Hostile_Lord"),
                 dict(status="rejected", reason="target_not_visible")) == ["No visual on", "Hostile lord"]
    assert reply(dict(verb="halt", unit="Infantry_1"), dict(status="rejected", reason="unit_dead")) == \
        ["Infantry one", "is not responding"]
    assert reply(dict(verb="halt", unit="Lord"), dict(status="held", reason="session_waiting")) == \
        ["No link to the battlefield"]
    assert reply(dict(verb="halt", unit="Lord"), dict(status="rejected", reason="new_thing")) == \
        ["Lord", "unable to comply"]
    assert reply(dict(verb="group", unit=None, target="1"), dict(status="ok", reason="selected")) == []
    assert reply(dict(verb="group", unit=None, target="3"), dict(status="rejected", reason="group_not_created")) == \
        ["Group three", "is empty"]
    assert reply(dict(verb="group", unit=None, target="2"), dict(status="rejected", reason="no_effect")) == \
        ["Group two", "say again"]
    assert reply(dict(verb="group", unit=None, target="2"), dict(status="rejected", reason="bad_phase")) == ["Stand by"]
    assert reply(dict(verb="halt", unit="All"), OK) == ["All units", "holding position"]
    assert reply(dict(verb="attack", unit="All_Infantry", target="Hostile_Lord"), OK) == ["All infantry", "engaging", "Hostile lord"]
    assert reply(dict(verb="fly", unit="All_Flyer", target="land"), OK) == ["All flyers", "landing"]
    assert reply(dict(verb="halt", unit="Infantry_3+Infantry_4"), OK) == ["Infantry three plus infantry four", "holding position"]
    assert reply(dict(verb="halt", unit="Active"), OK) == ["Active units", "holding position"]
    assert reply(dict(verb="x", unit="Active"), dict(status="rejected", reason="no_members")) == ["No units selected"]
    assert "All heroes" in fixed_chunks() and "No units selected" in fixed_chunks()
    assert "Group nine" in fixed_chunks() and "G" not in fixed_chunks()
    assert "engaging" in fixed_chunks() and "U" not in fixed_chunks()
    print("test_replies OK")


if __name__ == "__main__":
    main()
