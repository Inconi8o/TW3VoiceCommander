-- tw3vc.lua - TW3VoiceCommander settings page for the Mod Configuration Tool (MCT).
-- MCT loads every file in script/mct/settings/ and calls it in the frontend, campaign and battle.
-- Calls are those of MCT's own settings file (script/mct/settings/mct.lua) and its option objects:
-- register_mod, set_title/set_author/set_description, add_new_option(key, "checkbox"|"dropdown"),
-- set_text, set_tooltip_text, set_default_value, set_is_global, add_dropdown_value(key, text, tooltip).
-- The battle script reads the values with get_finalized_setting() (tw3vc_main.lua, read_opts) and passes them to
-- the voice program. Without MCT the battle script uses the same defaults.

if type(get_mct) ~= "function" then
    return
end
local mct = get_mct()
if not mct then
    return
end

local mod = mct:register_mod("tw3vc")
mod:set_title("TW3VoiceCommander")
mod:set_author("TW3VC")
mod:set_description("Voice orders for your battles. Hold the talk key (Caps Lock unless you change it), say an order, release. "
    .. "Needs the TW3VC voice program running on your PC.")

local function checkbox(key, text, tip, default)
    local o = mod:add_new_option(key, "checkbox")
    o:set_text(text)
    o:set_tooltip_text(tip)
    o:set_default_value(default)
    o:set_is_global(true)
    return o
end

local function dropdown(key, text, tip, values)
    local o = mod:add_new_option(key, "dropdown")
    o:set_text(text)
    o:set_tooltip_text(tip)
    for _, v in ipairs(values) do
        o:add_dropdown_value(v[1], v[2], v[3] or "")
    end
    o:set_default_value(values[1][1])          -- the first value is the default
    o:set_is_global(true)
    return o
end

checkbox("enabled", "Voice commands on",
    "Turn TW3VoiceCommander on or off. When off, spoken orders are ignored and no badges are shown.", true)

dropdown("confirm", "Order confirmations",
    "How an order is confirmed when you release the talk key.", {
        { "voice", "Spoken reply", "A short spoken reply, e.g. \"Infantry one, engaging\"." },
        { "tones", "Chime / buzz", "A soft chime when an order is accepted, a soft buzz when it is not." },
        { "silent", "Silent", "No confirmation sound." },
    })

dropdown("voice", "Reply voice",
    "The voice of spoken replies.", {
        { "race", "Matches your race", "Changes with the army you play." },
        { "human", "Human" }, { "dwarf", "Dwarf" }, { "elf", "Elf" }, { "orc", "Greenskin" },
        { "undead", "Undead" }, { "chaos", "Chaos" }, { "skaven", "Skaven" }, { "lizardmen", "Lizardmen" },
    })

local BADGE_MODES = {
    { "always", "Always", "Shown all battle." },
    { "talk", "While talking", "Shown only while you hold the talk key." },
    { "off", "Off", "Never shown." },
}
dropdown("friendly_badges", "Your unit badges",
    "The short callsigns (L, I1, CH2...) on your unit cards.", BADGE_MODES)
dropdown("enemy_badges", "Enemy unit badges",
    "The red callsigns in the banners of visible enemy units.", BADGE_MODES)

dropdown("talk_key", "Talk key",
    "Hold this to talk. The game never sees this key or button while TW3VC runs.", {
        { "caps", "Caps Lock" },
        { "ralt", "Right Alt" },
        { "backquote", "` ~ key", "The key left of 1." },
        { "mouse4", "Mouse button 4", "Side button, usually \"back\"." },
        { "mouse5", "Mouse button 5", "Side button, usually \"forward\"." },
    })

dropdown("camera_follow", "Camera follows orders",
    "Move the camera to a unit when you give it a move or attack order. \"Camera\" commands always move it.", {
        { "off", "Off" },
        { "on", "On" },
    })

dropdown("camera_distance", "Camera distance",
    "How close the camera comes when it moves to a unit.", {
        { "close", "Close" },
        { "medium", "Medium" },
        { "far", "Keep my distance", "Same distance as your camera now." },
    })
