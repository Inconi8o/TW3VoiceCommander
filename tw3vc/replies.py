"""Radio reply wording (P1.3). Pure functions: command + result -> list of spoken chunks.

Chunks are rendered and cached separately (tw3vc.radio), so a callsign is synthesised once per battle and reused.
An empty list means no reply (camera, group selected: the screen already answers).
"""
from tw3vc.grammar import callsign_words, number_words

# acknowledged orders: verb (+ target for toggles) -> words after the callsign
ACK = {
    "halt": "holding position",
    "advance": "advancing",
    "fallback": "falling back",
    "withdraw": "withdrawing",
    ("melee", "on"): "switching to melee",
    ("melee", "off"): "switching to ranged",
    ("fire", "hold"): "holding fire",
    ("fire", "free"): "weapons free",
    ("skirmish", "on"): "skirmish mode on",
    ("skirmish", "off"): "skirmish mode off",
    "drop": "abandoning the guns",
    "reman": "manning the guns",
    ("fly", "land"): "landing",
    ("fly", "takeoff"): "taking off",
}

# toggle (target, state after the click) -> words
TOGGLE_ACK = {
    ("skirmish", "on"): "skirmish mode on", ("skirmish", "off"): "skirmish mode off",
    ("fire", "on"): "weapons free", ("fire", "off"): "holding fire",
    ("melee", "on"): "switching to melee", ("melee", "off"): "switching to ranged",
    ("fly", "on"): "taking off", ("fly", "off"): "landing",
    ("guard", "on"): "guard mode on", ("guard", "off"): "guard mode off",
}

# rejection reason -> chunks; "U" is replaced by the unit callsign, "T" by the target callsign, "G" by "Group <n>"
SPEED_REPLY = {"pause": "Game paused", "normal": "Normal speed", "slow": "Half speed", "fast": "Forward",
               "faster": "Fast forward"}
REJECT = {
    "unit_dead": ["U", "is not responding"],
    "unknown_unit": ["U", "is not responding"],
    "unit_routing": ["U", "is routing"],
    "unit_not_deployed": ["U", "is not on the field"],
    "target_dead": ["T", "is already down"],
    "target_not_visible": ["No visual on", "T"],
    "target_not_deployed": ["No visual on", "T"],
    "unknown_target": ["No visual on", "T"],
    "same_unit": ["U", "say again"],
    "not_deployed_phase": ["Battle has not started"],
    "battle_over": ["The battle is over"],
    "makegroup_failed": ["Unable to comply"],
    "no_enemy_visible": ["U", "no enemy in sight"],
    "no_cursor_ground": ["Point at the ground"],
    "manual_input": ["manual unit input required"],
    "deselect_failed": ["U", "unable to comply"],
    "cutscene": ["Stand by"],
    "session_waiting": ["No link to the battlefield"],
    "session_ended": ["No link to the battlefield"],
    "no_ack": ["No reply from the battlefield"],
    "cannot_fly": ["U", "cannot fly"],
    "already_landed": ["U", "is already on the ground"],
    "already_flying": ["U", "is already airborne"],
    "no_drop_button": ["U", "has no guns to drop"],
    "cannot_skirmish": ["U", "cannot skirmish"],
    "no_members": ["No units selected"],
    "select_one": ["Select one unit or one group"],
    "no_button": ["U", "cannot do that"],
    "selection_changed": ["U", "say again"],
    # group <n> (P1.4 part 2): the mod selects control group n (Ctrl+<n>) through BattleRoot.GroupList
    "group_not_created": ["G", "is empty"],
    "no_group": ["G", "is empty"],
    "no_effect": ["G", "say again"],
    "bad_phase": ["Stand by"],
}


COMPOUND = {"All": "all units", "Active": "active units"}


def _words(cs):
    if cs in COMPOUND:
        return COMPOUND[cs]
    if cs.startswith("All_"):
        return "all " + {"Hero": "heroes", "Chariot": "chariots", "Monster": "monsters", "Flyer": "flyers",
                         "Ranged": "ranged units"}.get(
            cs[4:], cs[4:].lower())
    return callsign_words(cs)


def speak_cs(cs):
    """Callsign -> spoken text with a capital for the TTS ("Hostile_Cavalry_5" -> "Hostile cavalry five").
    Compound subjects: "All" -> "All units", "All_Infantry" -> "All infantry", "Active" -> "Active units",
    "Group_2" -> "Group two", "Infantry_3+Group_2" -> "Infantry three plus group two"."""
    w = " plus ".join(_words(m) for m in cs.split("+")) if cs else ""
    return w[:1].upper() + w[1:]


def group_words(n):
    """"3" -> "Group three"."""
    return "Group " + number_words(int(n)) if n and str(n).isdigit() else ""


def _fill(chunks, cmd):
    out = []
    for c in chunks:
        if c == "U":
            c = speak_cs(cmd.get("unit"))
        elif c == "T":
            c = speak_cs(cmd.get("target"))
        elif c == "G":
            c = group_words(cmd.get("target"))
        if c:
            out.append(c)
    return out


def reply(cmd, result):
    """cmd: grammar command dict; result: bridge result dict {'status','reason'} or a commander action string.

    Commander actions: "armed", "cancelled", "unrecognised"."""
    if result == "unrecognised":
        return ["Say again"]
    if result == "armed":
        return [speak_cs(cmd["unit"]), "confirm withdraw"]
    if result == "cancelled":
        return ["Withdraw cancelled"]
    verb = cmd.get("verb")
    if verb == "radio":
        return ["Radio %s" % cmd.get("target")]
    status, reason = result.get("status"), result.get("reason", "")
    if status == "ok":
        if verb == "tags":
            return ["Hostile tags %s" % cmd.get("target")]
        if verb == "speed":
            return [SPEED_REPLY.get(cmd.get("target"), "done")]
        if verb == "attack":
            t = result.get("target_cs") if isinstance(result, dict) else None
            if cmd.get("target") == "nearest":
                return [speak_cs(cmd["unit"]), "engaging", speak_cs(t) if t else "closest enemy"]
            return [speak_cs(cmd["unit"]), "engaging", speak_cs(cmd["target"])]
        if verb == "moveto":
            if cmd.get("target") == "cursor":
                return [speak_cs(cmd["unit"]), "moving to position"]
            return [speak_cs(cmd["unit"]), "moving to", speak_cs(cmd["target"])]
        if verb == "makegroup":
            return [group_words(cmd.get("target")), "formed"]
        if verb == "toggle":                 # the mod reports the state after its click
            state = result.get("state")
            words = TOGGLE_ACK.get((cmd.get("target"), state)) or \
                {"guard": "guard mode toggled", "speed": "changing pace", "skirmish": "skirmish mode toggled",
                 "fire": "fire mode toggled", "melee": "melee mode toggled"}.get(cmd.get("target"), "done")
            return [speak_cs(cmd["unit"]), words]
        words = ACK.get(verb) or ACK.get((verb, cmd.get("target")))
        return [speak_cs(cmd["unit"]), words] if words else []
    chunks = REJECT.get(reason)
    if chunks is None:
        chunks = ["U", "unable to comply"] if cmd.get("unit") else ["Unable to comply"]
    return _fill(chunks, cmd)


def fixed_chunks():
    """Every chunk that does not depend on the roster (for pre-rendering)."""
    out = set(ACK.values()) | {"engaging", "moving to", "confirm withdraw", "Withdraw cancelled", "Say again",
                               "unable to comply", "Unable to comply", "Hostile tags on", "Hostile tags off",
                               "Radio on", "Radio off", "done", "formed",
                               "guard mode toggled", "changing pace", "closest enemy",
                               "skirmish mode toggled", "fire mode toggled", "melee mode toggled",
                               "guard mode on", "guard mode off",
                               "no enemy in sight", "moving to position", "Point at the ground",
                               "has no guns to man"} | set(SPEED_REPLY.values())
    for chunks in REJECT.values():
        out |= {c for c in chunks if c not in ("U", "T", "G")}
    out |= {group_words(n) for n in range(1, 10)}
    out |= {speak_cs(c) for c in ("All", "Active", "All_Infantry", "All_Cavalry", "All_Chariot", "All_Monster",
                                  "All_Flyer", "All_Artillery", "All_Hero", "All_Ranged")}
    return sorted(out)
