-- tw3vc_main.lua - TW3VoiceCommander (TW3VC) battle script: the voice program's bridge into the battle (single entry script).
-- Built only from engine behaviour proven in Phase 0 (docs/phase0_results.md) and the Phase 1 rules
-- (docs/phase1_plan.md):
--  * Lua is the session authority. session_id = <counter>_<clockfrac> from session_counter.txt (never os.time()).
--    session_active.txt carries state (ready -> closed) and a heartbeat (hb_seq) every ~1 s in every state.
--  * roster.txt every ~1 s: friendly callsigns by type (Lord, Hero n, Infantry n, Cavalry n, Chariot n, Monster n,
--    Flyer n, Artillery n, Ranged n, Unit n) for units of player-controlled armies once deployed; visible hostiles typed the same way with a "Hostile_" prefix ("Hostile_Infantry_2", "Hostile_Lord")
--    assigned at first sighting. Callsigns are keyed by uid string and never reused. Allied-AI units are not listed.
--  * Commands cmd_<sid>_<id>.txt -> ack_<sid>_<id>.txt. Verbs: attack, halt, advance, fallback, moveto, focus,
--    melee, fire, skirmish, withdraw, tags, drop, fly (P1.4: select the unit card, then click the game's own order button),
--    group (P1.4 part 2: select control group n through the engine's BattleRoot.GroupList context object),
--    selected (read only: callsigns of the selected unit cards, for "active units").
--    Orders use R0 only: take_control, order, release_control in one call, on the bm-built script_unit.
--    Gates: Deployed phase, no cutscene, player-controlled army, unit alive/deployed/not routing; attack targets
--    hostile, visible now, alive, deployed.
--  * Camera moves only on request: the "focus" verb, or an order packet with follow=1. Keeps the player's angle,
--    distance 0.35x (clamped 60-300 m) without compounding across consecutive follows.
--  * Multiplayer: disabled (fails closed). No string.find. No globals. No math.random.

local VERSION = "1.0"
local P = "TW3VC "
local TIMER_NAME = "tw3vc_main_tick"
local DEBUG_OBS = true          -- dev builds: log unit position in model time after each order
local MAX_PER_TICK = 4
local MAX_BYTES = 1024
local PENDING_TICKS = 5
local HB_EVERY = 5
local ROSTER_EVERY = 5
local MOVE_DIST = 50
local CAM_FACTOR = 0.35   -- player 2026-12-09: 0.75x (205 m) too far, wants >= 50% closer
local CAM_MIN, CAM_MAX = 60, 300
local CAM_BLEND = 0.5

local function log(msg)
    local ok = pcall(out, P .. msg)
    if not ok then
        pcall(print, P .. msg)
    end
end

local bad_calls = {}
local function call(obj, name, ...)
    if obj == nil then
        return nil, false
    end
    local n = select("#", ...)
    local a = { ... }
    local ok, v = pcall(function()
        return obj[name](obj, unpack(a, 1, n))
    end)
    if ok then
        return v, true
    end
    if not bad_calls[name] then
        bad_calls[name] = true
        log("CALL_FAIL method=" .. name .. " err=" .. tostring(v))
    end
    return nil, false
end

local function s(v)
    if type(v) == "number" then
        if v == math.floor(v) then
            return string.format("%d", v)
        end
        return string.format("%.1f", v)
    end
    return tostring(v)
end

local function elapsed()
    return (call(bm, "time_elapsed_ms"))
end

local function wall()
    local ok, d = pcall(os.date, "%Y-%m-%d %H:%M:%S")
    return ok and tostring(d) or "nodate"
end

-- ---------------------------------------------------------------------------
-- File I/O (every io call inside one pcall closure; rename cannot overwrite, so remove first)
-- ---------------------------------------------------------------------------
local IPC = nil
do
    local ok, base = pcall(os.getenv, "LOCALAPPDATA")
    if ok and type(base) == "string" and base ~= "" then
        IPC = base .. "\\TW3VC\\ipc\\"
    end
end

local function read_all(path)
    local ok, data = pcall(function()
        local fh = io.open(path, "rb")
        if not fh then
            return nil
        end
        local d = fh:read("*a")
        fh:close()
        return d
    end)
    if ok and type(data) == "string" then
        return data
    end
    return nil
end

local function replace_file(stem, data)
    local ok, r = pcall(function()
        local fh = io.open(stem .. ".tmp", "wb")
        if not fh then
            return false
        end
        fh:write(data)
        fh:close()
        os.remove(stem .. ".txt")
        return os.rename(stem .. ".tmp", stem .. ".txt")
    end)
    return ok and r and true or false
end

local function remove_file(path)
    local ok, r = pcall(function() return os.remove(path) end)
    return ok and r ~= nil and r ~= false
end

-- ---------------------------------------------------------------------------
-- Strict key=value packet parser (lines split byte-wise; no string.find)
-- ---------------------------------------------------------------------------
local ALLOWED = { version = true, session_id = true, cmd_id = true, verb = true, unit = true, target = true,
    follow = true }

local function parse_packet(data)
    local n = string.len(data)
    if n == 0 then
        return nil, "pending"
    end
    if n > MAX_BYTES then
        return nil, "too_large"
    end
    local lines = {}
    local start = 1
    for i = 1, n do
        local b = string.byte(data, i)
        if b == 10 then
            lines[#lines + 1] = string.sub(data, start, i - 1)
            start = i + 1
        elseif b < 32 or b > 126 then
            return nil, "bad_char"
        end
    end
    if start <= n or #lines == 0 or lines[#lines] ~= "END_PACKET" then
        return nil, "pending"
    end
    local fields = {}
    for li = 1, #lines - 1 do
        local key, value = string.match(lines[li], "^([a-z_]+)=(.*)$")
        if key == nil then
            return nil, "bad_line"
        end
        if not ALLOWED[key] then
            return nil, "unknown_key"
        end
        if fields[key] ~= nil then
            return nil, "dup_key"
        end
        if string.len(value) > 64 or string.match(value, "^[%w_%-%.]*$") == nil then
            return nil, "bad_value"
        end
        fields[key] = value
    end
    return fields, "ok"
end

-- ---------------------------------------------------------------------------
-- State
-- ---------------------------------------------------------------------------
local st = {
    opt = { enabled = true, confirm = "voice", voice = "race", friendly_badges = "always", enemy_badges = "always",
            talk_key = "caps", camera_follow = "off", camera_distance = "close" },
    ptt = false,         -- talk key held (voice program verb "ptt")
    tick = 0,
    sid = nil,
    state = "ready",
    hb = 0,
    next_id = 1,
    pending = 0,
    player_alliance_num = nil,
    player_alliance = nil,
    by_cs = {},          -- callsign -> { unit=, uid=, friendly=, class= }
    cs_by_uid = {},      -- uid string -> callsign
    type_count = {},     -- type word -> last number used
    htype_count = {},    -- hostile type word -> last number used
    tags_on = true,      -- hostile flag badges shown (voice "hostile tags off/on", player 2026-12-09)
    next_h = 1,
    roster_seq = 0,
    last_el = nil,
    still = 0,
    paused = false,
    cam_last_len = nil,  -- distance we set on the last follow (to avoid compounding the factor)
    obs = {},
    stopped = false,
    err_logged = false,
}

local function phase()
    return tostring((call(bm, "get_current_phase_name")))
end

local function xyz(vec)
    if vec == nil then
        return nil
    end
    local x, y, z = call(vec, "get_x"), call(vec, "get_y"), call(vec, "get_z")
    if type(x) ~= "number" or type(y) ~= "number" or type(z) ~= "number" then
        return nil
    end
    return { x = x, y = y, z = z }
end

local function vs(p)
    if p == nil then
        return "NA"
    end
    return s(p.x) .. "," .. s(p.y) .. "," .. s(p.z)
end

local function unit_state(unit)
    local men = call(unit, "number_of_men_alive")
    if type(men) == "number" and men <= 0 then
        return "dead"
    end
    if call(unit, "is_deployed") ~= true then
        return "off"
    end
    if call(unit, "is_routing") == true or call(unit, "is_shattered") == true then
        return "routing"
    end
    return "ok"
end

-- ---------------------------------------------------------------------------
-- Session (counter-based id; heartbeat in every state until closed)
-- ---------------------------------------------------------------------------
local function next_session_id()
    local stem = IPC .. "session_counter"
    local data = read_all(stem .. ".txt") or read_all(stem .. ".tmp")
    local prev = 0
    if data ~= nil then
        data = string.gsub(data, "\r", "")
        local n = string.match(data, "\ncounter=(%d+)\nEND_PACKET\n")
        if n == nil then
            log("SESSION_FAIL reason=counter_corrupt")
            return nil
        end
        prev = tonumber(n)
    end
    local n = prev + 1
    if not replace_file(stem, "version=1\ncounter=" .. s(n) .. "\nEND_PACKET\n") then
        log("SESSION_FAIL reason=counter_write")
        return nil
    end
    local frac = "0"
    local ok_c, c = pcall(os.clock)
    if ok_c and type(c) == "number" then
        frac = string.format("%d", math.floor(c * 1000) % 1000000)
    end
    return s(n) .. "_" .. frac
end

-- ---------------------------------------------------------------------------
-- Settings (MCT page script/mct/settings/tw3vc.lua; same defaults without MCT). Read every few seconds, so a change
-- made in MCT's panel during a battle applies; passed to the voice program in session_active (opt_*).
-- ---------------------------------------------------------------------------
local OPT_CHOICES = {
    confirm = { voice = true, tones = true, silent = true },
    voice = { race = true, human = true, dwarf = true, elf = true, orc = true, undead = true, chaos = true,
              skaven = true, lizardmen = true },
    friendly_badges = { always = true, talk = true, off = true },
    enemy_badges = { always = true, talk = true, off = true },
    talk_key = { caps = true, ralt = true, backquote = true, mouse4 = true, mouse5 = true },   -- used by the program
    camera_follow = { off = true, on = true },
    camera_distance = { close = true, medium = true, far = true },
}
local OPT_KEYS = { "enabled", "confirm", "voice", "friendly_badges", "enemy_badges", "talk_key", "camera_follow",
                   "camera_distance" }
local CAM_FACTORS = { close = 0.35, medium = 0.6, far = 1.0 }   -- share of the player's camera distance on a focus
local function read_opts()
    local o = { enabled = true, confirm = "voice", voice = "race", friendly_badges = "always", enemy_badges = "always",
                talk_key = "caps", camera_follow = "off", camera_distance = "close" }
    local found = false
    pcall(function()
        if type(get_mct) ~= "function" then
            return
        end
        local mod = get_mct():get_mod_by_key("tw3vc")
        if not mod then
            return
        end
        found = true
        for k, _ in pairs(o) do
            local opt = mod:get_option_by_key(k)
            local v = opt and opt:get_finalized_setting()
            if k == "enabled" then
                if type(v) == "boolean" then
                    o.enabled = v
                end
            elseif type(v) == "string" and OPT_CHOICES[k][v] then
                o[k] = v
            end
        end
    end)
    local parts = {}
    for _, k in ipairs(OPT_KEYS) do
        parts[#parts + 1] = k .. "=" .. tostring(o[k])
    end
    local sig = table.concat(parts, " ")
    if sig ~= st.opt_sig then
        st.opt_sig = sig
        log("OPTS mct=" .. tostring(found) .. " " .. sig)
    end
    st.opt = o
end

local function badge_shown(mode)               -- "always" | "talk" (only while the talk key is held) | "off"
    return st.opt.enabled and (mode == "always" or (mode == "talk" and st.ptt))
end

local function opt_lines()
    local out_ = {}
    for _, k in ipairs(OPT_KEYS) do
        local v = st.opt[k]
        if k == "enabled" then
            v = v and "1" or "0"
        end
        out_[#out_ + 1] = "\nopt_" .. k .. "=" .. tostring(v)
    end
    return table.concat(out_)
end

local function publish_session(state)
    st.state = state
    st.hb = st.hb + 1
    local body = "version=1\nsession_id=" .. st.sid .. "\nnext_cmd_id=1\nstate=" .. state .. "\nhb_seq=" .. s(st.hb)
        .. "\nphase=" .. phase() .. "\npaused=" .. tostring(st.paused) .. "\nwall=" .. wall()
        .. "\nelapsed_ms=" .. s(elapsed()) .. "\nmod_version=" .. VERSION
        .. opt_lines() .. "\nEND_PACKET\n"
    local ok = replace_file(IPC .. "session_active", body)
    if state ~= "ready" or st.hb == 1 or not ok then
        log("SESSION state=" .. state .. " hb=" .. s(st.hb) .. " ok=" .. tostring(ok) .. " sid=" .. st.sid)
    end
    return ok
end

-- ---------------------------------------------------------------------------
-- Callsigns and roster
-- ---------------------------------------------------------------------------
local function prefix(cls, p)
    return string.sub(cls, 1, string.len(p)) == p
end

-- Category word of a unit key (CA's convention <game>_[<dlc>_]<race>_<cat>_<name>: inf, cav, mon, art, cha, veh).
-- Battle 7: unit_class() says inf_mis for the Salamander pack and inf_mel for the Ancient Stegadon (keys ..._mon_...).
local KEY_CATS = { inf = true, cav = true, mon = true, art = true, cha = true, veh = true }
local function key_cat(unit)
    local key = tostring((call(unit, "type")))
    for part in string.gmatch(key, "[^_]+") do
        if KEY_CATS[part] then
            return part
        end
    end
    return ""
end

local function type_word(unit, cls)
    if call(unit, "is_commanding_unit") == true then
        return "Lord"
    end
    if prefix(cls, "com") then
        return "Hero"
    end
    if call(unit, "can_fly") == true then
        return "Flyer"
    end
    local kc = key_cat(unit)
    if prefix(cls, "art") or kc == "art" then
        return "Artillery"
    end
    if kc == "mon" and not prefix(cls, "chariot") then      -- monsters stay Monster even with a ranged attack
        return "Monster"
    end
    if prefix(cls, "chariot") then
        return "Chariot"
    end
    -- player 2026-12-10: bows, crossbows, guns, javelins and horse archers are Ranged (R), foot or mounted, every
    -- race. Engine classes inf_mis / cav_mis (missile infantry / missile cavalry; names in Warhammer3.exe, seen in
    -- battle logs), plus CA's own missile-unit test for other foot/horse units: unit:starting_ammo() > 5
    -- (battle_declarations.lua:127, wh_battle_advice.lua:1603). Flyers, chariots, monsters and artillery keep their type.
    local ranged = prefix(cls, "inf_mis") or prefix(cls, "cav_mis")
    if not ranged then
        local ammo = tonumber((call(unit, "starting_ammo"))) or 0
        ranged = ammo > 5
    end
    if prefix(cls, "cav") or call(unit, "is_cavalry") == true then
        return ranged and "Ranged" or "Cavalry"
    end
    if prefix(cls, "mon") or prefix(cls, "elph") then
        return "Monster"
    end
    if prefix(cls, "inf") or call(unit, "is_infantry") == true then
        return ranged and "Ranged" or "Infantry"
    end
    return "Unit"
end

local function new_friendly_cs(word)
    local n = (st.type_count[word] or 0) + 1
    st.type_count[word] = n
    if word == "Lord" and n == 1 then
        return "Lord"
    end
    return word .. "_" .. s(n)
end

local function refresh()
    local friendly, visible = {}, {}
    local hidden = 0
    local alliances = call(bm, "alliances")
    local n_all = alliances and call(alliances, "count") or 0
    for ai = 1, (n_all or 0) do
        local alliance = call(alliances, "item", ai)
        local armies = alliance and call(alliance, "armies") or nil
        local n_arm = armies and call(armies, "count") or 0
        local is_friendly = (ai == st.player_alliance_num)
        for aj = 1, (n_arm or 0) do
            local army = call(armies, "item", aj)
            local mine = is_friendly and call(army, "is_player_controlled") == true
            if (not is_friendly) or mine then
                local units = call(army, "units")
                local n_u = units and call(units, "count") or 0
                for k = 1, (n_u or 0) do
                    local unit = call(units, "item", k)
                    if unit then
                        local key = tostring((call(unit, "unique_ui_id")))
                        local cs = st.cs_by_uid[key]
                        if mine then
                            local ustate = unit_state(unit)
                            if cs == nil and ustate ~= "off" and ustate ~= "dead" then
                                local cls = tostring((call(unit, "unit_class")))
                                cs = new_friendly_cs(type_word(unit, cls))
                                st.cs_by_uid[key] = cs
                                st.by_cs[cs] = { unit = unit, uid = key, friendly = true, class = cls }
                                log("CALLSIGN cs=" .. cs .. " uid=" .. key .. " class=" .. cls .. " key="
                                    .. tostring((call(unit, "type"))) .. " ammo="
                                    .. tostring((call(unit, "starting_ammo"))) .. " el=" .. s(elapsed()))
                            end
                            if cs ~= nil and ustate ~= "dead" then
                                friendly[#friendly + 1] = cs .. ":" .. st.by_cs[cs].class .. ":" .. ustate
                            end
                        else
                            local v = call(unit, "is_visible_to_alliance", st.player_alliance)
                            if v == true and cs == nil then
                                -- player 2026-12-09: typed hostile callsigns, spoken "Hostile Infantry 2"
                                local hcls = tostring((call(unit, "unit_class")))
                                local word = type_word(unit, hcls)
                                local n = (st.htype_count[word] or 0) + 1
                                st.htype_count[word] = n
                                cs = (word == "Lord" and n == 1) and "Hostile_Lord" or ("Hostile_" .. word .. "_" .. s(n))
                                st.next_h = st.next_h + 1
                                st.cs_by_uid[key] = cs
                                st.by_cs[cs] = { unit = unit, uid = key, friendly = false,
                                    class = tostring((call(unit, "unit_class"))) }
                            end
                            if v == true and unit_state(unit) ~= "dead" then
                                visible[#visible + 1] = cs .. ":" .. st.by_cs[cs].class .. ":" .. unit_state(unit)
                            else
                                hidden = hidden + 1
                            end
                        end
                    end
                end
            end
        end
    end
    return friendly, visible, hidden
end

-- Player subculture for the reply voice (CA: bm:get_player_army():subculture_key(), lib_battle_manager.lua:1016).
local function subculture()
    if st.subculture == nil then
        local army = call(bm, "get_player_army")
        local sc = army and call(army, "subculture_key")
        st.subculture = (type(sc) == "string" and string.match(sc, "^[%w_]+$")) and sc or "unknown"
    end
    return st.subculture
end

local function write_roster()
    local friendly, visible, hidden = refresh()
    st.roster_seq = st.roster_seq + 1
    local body = "version=1\nsession_id=" .. st.sid .. "\nroster_seq=" .. s(st.roster_seq)
        .. "\nelapsed_ms=" .. s(elapsed()) .. "\nphase=" .. phase() .. "\npaused=" .. tostring(st.paused)
        .. "\nsubculture=" .. subculture()
        .. "\nfriendly=" .. table.concat(friendly, ",")
        .. "\nhostile=" .. table.concat(visible, ",")
        .. "\nhostile_hidden=" .. s(hidden) .. "\nEND_PACKET\n"
    local ok = replace_file(IPC .. "roster", body)
    if st.roster_seq == 1 or not ok then
        log("ROSTER seq=" .. s(st.roster_seq) .. " ok=" .. tostring(ok) .. " friendly=" .. s(#friendly)
            .. " hostile_visible=" .. s(#visible))
    end
end

-- ---------------------------------------------------------------------------
-- CameraAdapter
-- ---------------------------------------------------------------------------
local function camera_focus(unit)
    local cam = call(bm, "camera")
    local cp, ct = xyz((call(cam, "position"))), xyz((call(cam, "target")))
    local up = xyz((call(unit, "position")))
    if cam == nil or cp == nil or ct == nil or up == nil or type(v) ~= "function" then
        return false, "no_camera"
    end
    local ox, oy, oz = cp.x - ct.x, cp.y - ct.y, cp.z - ct.z
    local len = math.sqrt(ox * ox + oy * oy + oz * oz)
    if len < 1 then
        ox, oy, oz, len = 0, 60, -80, 100
    end
    local want
    if st.cam_last_len ~= nil and math.abs(len - st.cam_last_len) < 1 then
        want = len                        -- player has not zoomed since our last follow: do not shrink again
    else
        want = len * (CAM_FACTORS[st.opt.camera_distance] or CAM_FACTOR)
    end
    if want < CAM_MIN then
        want = CAM_MIN
    elseif want > CAM_MAX then
        want = CAM_MAX
    end
    local k = want / len
    local ok, err = pcall(function()
        cam:move_to(v(up.x + ox * k, up.y + oy * k, up.z + oz * k), v(up.x, up.y, up.z), CAM_BLEND, false, 0, false)
    end)
    if ok then
        st.cam_last_len = want
    end
    log("CAMERA ok=" .. tostring(ok) .. (ok and "" or (" err=" .. tostring(err))) .. " unit=" .. vs(up)
        .. " len=" .. s(len) .. " want=" .. s(want))
    return ok, ok and "ok" or "move_failed"
end

-- ---------------------------------------------------------------------------
-- UnitOrderAdapter (R0 only)
-- ---------------------------------------------------------------------------
local function friendly_gate(cs)
    local u = cs and st.by_cs[cs] or nil
    if u == nil then
        return nil, "unknown_unit"
    end
    if not u.friendly then
        return nil, "not_friendly"
    end
    if call(u.unit, "alliance_index") ~= st.player_alliance_num then
        return nil, "not_player_alliance"
    end
    local army = call(u.unit, "army")
    if call(army, "is_player_controlled") ~= true then
        return nil, "not_player_army"
    end
    local ustate = unit_state(u.unit)
    if ustate == "dead" then
        return nil, "unit_dead"
    elseif ustate == "off" then
        return nil, "unit_not_deployed"
    elseif ustate == "routing" then
        return nil, "unit_routing"
    end
    return u, "ok"
end

local function hostile_gate(cs)
    local t = cs and st.by_cs[cs] or nil
    if t == nil then
        return nil, "unknown_target"
    end
    if t.friendly then
        return nil, "not_hostile"
    end
    if call(t.unit, "is_visible_to_alliance", st.player_alliance) ~= true then
        return nil, "target_not_visible"
    end
    local tstate = unit_state(t.unit)
    if tstate == "dead" then
        return nil, "target_dead"
    elseif tstate == "off" then
        return nil, "target_not_deployed"
    end
    return t, "ok"
end

local function issue_r0(u, fn)
    local sunit = call(bm, "get_scriptunit_for_unit", u.unit)
    if type(sunit) ~= "table" or sunit.uc == nil then
        return false, "no_scriptunit"
    end
    local ok_take = pcall(function() sunit:take_control() end)
    local ok_ord, err = pcall(fn, sunit)
    local ok_rel = pcall(function() sunit:release_control() end)
    if not ok_ord then
        log("ORDER_ERROR err=" .. tostring(err))
        return false, "order_failed"
    end
    if not ok_take or not ok_rel then
        log("ORDER_WARN take_ok=" .. tostring(ok_take) .. " release_ok=" .. tostring(ok_rel))
    end
    return true, "ok"
end

local function obs_start(u, verb)
    if not DEBUG_OBS then
        return
    end
    local el = elapsed()
    if type(el) ~= "number" then
        return
    end
    local p = xyz((call(u.unit, "position")))
    st.obs[u.uid] = { u = u, verb = verb, el0 = el, next_el = el, x0 = p and p.x, z0 = p and p.z }
end

local function obs_tick()
    local el = elapsed()
    if type(el) ~= "number" then
        return
    end
    for uid, o in pairs(st.obs) do
        if el >= o.next_el then
            local p = xyz((call(o.u.unit, "position")))
            local moved = "NA"
            if p ~= nil and o.x0 ~= nil then
                local dx, dz = p.x - o.x0, p.z - o.z0
                moved = s(math.sqrt(dx * dx + dz * dz))
            end
            log("OBS cs=" .. tostring(st.cs_by_uid[uid]) .. " verb=" .. o.verb .. " t_model=" .. s((el - o.el0) / 1000)
                .. "s pos=" .. vs(p) .. " moved=" .. moved .. " state=" .. unit_state(o.u.unit)
                .. " paused=" .. tostring(st.paused))
            o.next_el = o.next_el + 1000
            if el - o.el0 >= 10000 then
                st.obs[uid] = nil
            end
        end
    end
end

-- ---------------------------------------------------------------------------
-- UiClickAdapter (P1.4): orders with no script route, given by clicking the game's own buttons from Lua, as CA's
-- scripts do. Proven in game 2026-12-10 (docs/phase1_results.md, P1.4 probes 1-2):
--   select: SimulateLClick + SimulateMouseOff on review_DY>{uid} (02_standard_defence/battle_main.lua:349-353);
--           the card goes active -> selected and the orders panel shows that unit's buttons on the next tick.
--   drop:   orders_parent>behaviour_parent>..>button with AbilityKeyForScript "abandon_artillery_engines";
--           one-way (the button disappears; the crew is sent back to the piece by hand).
--   fly:    orders_parent>button_toggle_flying (no ability key; state "selected*" while flying; hidden for non-flyers).
-- The addressed unit stays selected (its card was clicked). The ACK is deferred until the click is done or has
-- failed (at most UIC_TRIES ticks); no other command is handled meanwhile, so order is kept.
-- ---------------------------------------------------------------------------
local UIC_TRIES = 5
local DROP_KEY = "abandon_artillery_engines"
local FLY_ID = "button_toggle_flying"
-- "toggle <x>" (player 2026-12-10, "toggle skirmish mode"): click the game's own button, like drop/fly.
-- Keys/Ids from the P1.4 UIDUMP: behaviour_parent ability keys skirmish, fire_at_will; orders_parent>button_melee.
-- Probe: whether CurrentState "selected*" means ON for these buttons (proven for button_toggle_flying only).
local TOGGLE_BTN = { skirmish = "skirmish", fire = "fire_at_will", melee = "button_melee", fly = FLY_ID,
                     -- battle 6: guard mode and run/walk; ids from hud_battle.twui.xml orders_parent (button_guard
                     -- "Toggle guard mode", button_movespeed)
                     guard = "button_guard", speed = "button_movespeed" }
local UIC_MISSING = { drop = "no_drop_button", fly = "cannot_fly", toggle = "no_button" }

local function uic_child(c, i)
    local ok, r = pcall(function() return UIComponent(c:Find(i)) end)
    return ok and r or nil
end

-- the first visible descendant (depth <= 6) whose ability key or Id equals want
local function uic_find(root, want)
    local function walk(c, depth)
        local n = call(c, "ChildCount")
        if type(n) ~= "number" or depth > 6 then
            return nil
        end
        for i = 0, n - 1 do
            local ch = uic_child(c, i)
            if ch then
                local key = call(ch, "InterfaceFunction", "AbilityKeyForScript")
                if (key == want or call(ch, "Id") == want) and call(ch, "Visible", true) == true then
                    return ch
                end
                local hit = walk(ch, depth + 1)
                if hit then
                    return hit
                end
            end
        end
        return nil
    end
    return walk(root, 1)
end

local function selected_state(c)
    local stt = c and call(c, "CurrentState")
    return type(stt) == "string" and string.match(stt, "^selected") ~= nil
end

-- player 2026-12-10: run/walk stays what the game is set to. The game shows the selected units' setting on the
-- Move speed button (orders_parent button_movespeed; battle 10: "all units run" turned it active -> selected). The
-- voice side selects the units before an order, so: run = the button reads selected* while this unit's card is
-- selected, walk = active*. Greyed out (standing still) or not readable: the pace the voice last set, else run.
local function speed_run(u, cs)
    if type(find_uicomponent) ~= "function" then
        return false, "no_ui"
    end
    local card = find_uicomponent("battle_orders", "cards_panel", "review_DY", u.uid)
    st.pace = st.pace or {}
    if not (card and selected_state(card)) then           -- battle 14: multi-unit orders; same rule as greyed out
        return st.pace[cs] ~= false, "not_selected"
    end
    local root = find_uicomponent("battle_orders", "orders_parent")
    local btn = root and uic_find(root, "button_movespeed") or nil
    local state = btn and tostring(call(btn, "CurrentState")) or "nil"
    -- battle 13: the button read "inactive" when the order came (it read "active" a tick later in a toggle), so
    -- only selected*/active* count as a reading
    if string.match(state, "^selected") then
        st.pace[cs] = true
    elseif string.match(state, "^active") then
        st.pace[cs] = false
    else
        -- greyed out (unit standing still): last pace the voice set, else run - player: "if I click a unit
        -- and click a location it ran"
        return st.pace[cs] ~= false, state .. (st.pace[cs] == nil and "/default_run" or "/remembered")
    end
    return st.pace[cs], state
end

local function pace_note(cs_list, state)       -- after a run/walk toggle the voice gave: remember the new pace
    st.pace = st.pace or {}
    for cs in string.gmatch(cs_list or "", "[^,]+") do
        if state == "on" then
            st.pace[cs] = true
        elseif state == "off" then
            st.pace[cs] = false
        end
    end
end

local function uiclick_start(u, f)
    if type(find_uicomponent) ~= "function" then
        return false, "no_ui"
    end
    local card = find_uicomponent("battle_orders", "cards_panel", "review_DY", u.uid)
    if not card then
        return false, "no_card"
    end
    local _, ok = call(card, "SimulateLClick")
    call(card, "SimulateMouseOff")
    if ok ~= true then
        return false, "select_failed"
    end
    st.uiact = { u = u, f = f, tries = 0, tick0 = st.tick }
    return true, "deferred"
end

-- -> nil while waiting, else status, reason, extra
local function uiclick_step(a)
    a.tries = a.tries + 1
    local verb, target = a.f.verb, a.f.target
    local _, why = friendly_gate(a.f.unit)
    if why ~= "ok" then
        return "rejected", why, ""
    end
    local card = find_uicomponent("battle_orders", "cards_panel", "review_DY", a.u.uid)
    if not selected_state(card) then
        return "rejected", "selection_changed", ""
    end
    local root = find_uicomponent("battle_orders", "orders_parent")
    local want = (verb == "drop" and DROP_KEY) or (verb == "fly" and FLY_ID) or TOGGLE_BTN[target]
    local btn = root and uic_find(root, want) or nil
    if btn == nil then
        if a.tries < UIC_TRIES then
            return nil
        end
        return "rejected", UIC_MISSING[verb] or "no_button", ""
    end
    local before = call(btn, "CurrentState")
    if verb == "fly" then
        local flying = selected_state(btn)
        if target == "land" and not flying then
            return "rejected", "already_landed", ""
        elseif target == "takeoff" and flying then
            return "rejected", "already_flying", ""
        end
    end
    local _, ok = call(btn, "SimulateLClick")
    if ok ~= true then
        return "rejected", "click_failed", ""
    end
    local extra = "button_before=" .. tostring(before) .. "\nbutton_after=" .. tostring(call(btn, "CurrentState"))
    if verb == "toggle" then
        -- Battle 9 (guard): active -> selected_hover when switched ON. So selected* after the click = on; selected*
        -- before it = was on, now off; otherwise unknown (skirmish showed active -> hover).
        local after = tostring(call(btn, "CurrentState"))
        local st_now = "unknown"
        if string.match(after, "^selected") then
            st_now = "on"
        elseif type(before) == "string" and string.match(before, "^selected") then
            st_now = "off"
        end
        extra = extra .. "\nstate=" .. st_now
    end
    return "ok", "ordered", extra
end

-- ---------------------------------------------------------------------------
-- GroupAdapter (P1.4 part 2, PROBE): "group <n>" selects the player's control group n from inside the mod.
-- Source: the engine's context-object (CCO) functions, named in Warhammer3.exe next to their descriptions:
--   BattleRoot.GroupList ("Returns list of all players unit groups"); CcoBattleGroup: GroupId, IsCreated,
--   SelectGroup, CreateGroup, DestroyGroup, ToggleLock; BattleRoot.SelectionContext.UnitList (used by hud_battle).
-- Calls exactly as CA does: common.get_context_value("CcoBattleRoot", "", expr) (scripted_tour_helper_functions:300,
-- List.At(i) is 0-based) and common.call_context_command("CcoBattleRoot", "", expr) (lib_battle_manager:3470,
-- SelectionContext.DeselectAll()). Probe questions: does GroupId match the Ctrl+<n> number, does SelectGroup select
-- the group's cards, does UnitList exist on a group. The ACK waits one tick and reports the selected cards.
-- ---------------------------------------------------------------------------
local GROUP_MAX = 20
local GROUP_DUMP_EVERY = 10

local function ctx_get(expr)
    local ok, v = pcall(function()
        return common.get_context_value("CcoBattleRoot", "", expr)
    end)
    if not ok then
        if not bad_calls["ctx:" .. expr] then
            bad_calls["ctx:" .. expr] = true
            log("CTX_FAIL expr=" .. expr .. " err=" .. tostring(v))
        end
        return nil
    end
    return v
end

local function ctx_cmd(expr)
    local ok, err = pcall(function()
        common.call_context_command("CcoBattleRoot", "", expr)
    end)
    if not ok then
        log("CTX_CMD_FAIL expr=" .. expr .. " err=" .. tostring(err))
    end
    return ok
end

-- -> list of { i, id, created, units } or nil, reason
local function group_list()
    local n = ctx_get("GroupList.Size")
    if type(n) ~= "number" then
        return nil, "no_group_list"
    end
    local list = {}
    for i = 0, math.min(n, GROUP_MAX) - 1 do
        local base = "GroupList.At(" .. i .. ")"
        list[#list + 1] = { i = i, id = ctx_get(base .. ".GroupId"), created = ctx_get(base .. ".IsCreated"),
                            units = ctx_get(base .. ".UnitList.Size") }
    end
    return list, "ok"
end

local function group_desc(list)
    if list == nil then
        return "none"
    end
    local parts = {}
    for _, g in ipairs(list) do
        parts[#parts + 1] = s(g.i) .. ":" .. tostring(g.id) .. ":" .. tostring(g.created) .. ":" .. tostring(g.units)
    end
    return "n" .. s(#list) .. (#parts > 0 and ("_" .. table.concat(parts, "_")) or "")
end

-- callsigns of the selected unit cards, comma separated ("" when none)
-- PROBE (player 2026-12-10 "i one move to location" = where the mouse pointer is): the engine's battle cursor
-- context, CcoBattleRoot CursorContext ("information on what is currently under the mouse cursor"), function
-- GroundIntersectPosition ("first intersection position with ground"), HasIntersections. Names from Warhammer3.exe;
-- the return type is unknown, so several readings are tried and all are logged.
local function cursor_ground()
    -- battle 11: "CursorContext" returned nil for everything; the name CA's own UI uses is CursorContextContext
    -- (hud: BattleRoot.CursorContextContext.ToggleableSlotContext).
    local base = "CursorContextContext.GroundIntersectPosition"
    local hit = ctx_get("CursorContextContext.HasIntersections")
    local raw = ctx_get(base)
    local out
    if type(raw) == "userdata" or type(raw) == "table" then
        out = xyz(raw)
    end
    if out == nil then
        for _, sfx in ipairs({ { ".x", ".y", ".z" }, { ".X", ".Y", ".Z" }, { ".GetX", ".GetY", ".GetZ" } }) do
            local x, y, z = tonumber(ctx_get(base .. sfx[1])), tonumber(ctx_get(base .. sfx[2])),
                tonumber(ctx_get(base .. sfx[3]))
            if x ~= nil and z ~= nil then
                out = { x = x, y = y or 0, z = z }
                break
            end
        end
    end
    if out == nil and type(raw) == "string" then
        local n = {}
        for num in string.gmatch(raw, "%-?%d+%.?%d*") do
            n[#n + 1] = tonumber(num)
        end
        if #n >= 3 then
            out = { x = n[1], y = n[2], z = n[3] }
        end
    end
    log("CURSOR hit=" .. tostring(hit) .. " raw_type=" .. type(raw) .. " raw=" .. tostring(raw) .. " pos="
        .. (out and (s(out.x) .. "," .. s(out.y) .. "," .. s(out.z)) or "nil"))
    return out
end

local function selected_cards()
    local parent = find_uicomponent("battle_orders", "cards_panel", "review_DY")
    local n = parent and call(parent, "ChildCount")
    local names = {}
    if type(n) == "number" then
        for i = 0, n - 1 do
            local c = uic_child(parent, i)
            if c and selected_state(c) then
                local id = tostring(call(c, "Id"))
                names[#names + 1] = st.cs_by_uid[id] or ("uid" .. id)
            end
        end
    end
    return table.concat(names, ",")
end

local function group_start(f)
    if type(find_uicomponent) ~= "function" then
        return false, "no_ui"
    end
    local want = tonumber(f.target)
    local list, why = group_list()
    log("GROUPS on_cmd target=" .. tostring(f.target) .. " list=" .. group_desc(list) .. " why=" .. why)
    if list == nil then
        return false, why
    end
    local hit
    for _, g in ipairs(list) do
        if tonumber(g.id) == want then
            hit = g
            break
        end
    end
    if hit == nil then
        return false, "no_group"
    end
    if hit.created == false then
        return false, "group_not_created"
    end
    local before = selected_cards()
    if not ctx_cmd("GroupList.At(" .. s(hit.i) .. ").SelectGroup()") then
        return false, "select_failed"
    end
    st.uiact = { kind = "group", f = f, tries = 0, tick0 = st.tick, before = before, list = group_desc(list) }
    return true, "deferred"
end

local function group_step(a)
    a.tries = a.tries + 1
    local now = selected_cards()
    if now == "" and a.tries < UIC_TRIES then
        return nil
    end
    local extra = "sel_before=" .. a.before .. "\nsel_after=" .. now .. "\nsel_size="
        .. tostring(ctx_get("SelectionContext.UnitList.Size")) .. "\ngroups=" .. a.list
    if now == "" then
        return "rejected", "no_effect", extra
    end
    return "ok", "selected", extra
end

local function group_dump_tick()
    if st.tick % GROUP_DUMP_EVERY ~= 3 then
        return
    end
    local list, why = group_list()
    local d = group_desc(list) .. " why=" .. why
    if d ~= st.group_last then
        st.group_last = d
        log("GROUPS list=" .. d .. " sel=" .. selected_cards() .. " phase=" .. tostring(phase()) .. " el=" .. s(elapsed()))
    end
end

local function execute(f)
    local verb = f.verb
    local valid = { attack = true, halt = true, advance = true, fallback = true, moveto = true, focus = true,
                    melee = true, fire = true, withdraw = true, tags = true, drop = true, fly = true, group = true,
                    skirmish = true, selected = true, select = true, toggle = true, makegroup = true,
                    selbutton = true, ptt = true, selectall = true, speed = true }
    if not valid[verb] then
        return "rejected", "unknown_verb", ""
    end
    if verb == "ptt" then              -- the talk key went down/up: badges in "talk" mode follow it at once
        if f.target ~= "on" and f.target ~= "off" then
            return "rejected", "bad_target", ""
        end
        st.ptt = (f.target == "on")
        st.labels_now = true
        return "ok", "ptt_" .. f.target, ""
    end
    if not st.opt.enabled then         -- switched off in the MCT settings
        return "rejected", "mod_disabled", ""
    end
    if verb == "tags" then             -- display only: no unit order, allowed in any phase and in cutscenes
        if f.target ~= "on" and f.target ~= "off" then
            return "rejected", "bad_target", ""
        end
        st.tags_on = (f.target == "on")
        log("TAGS hostile=" .. f.target)
        return "ok", "tags_" .. f.target, ""
    end
    if verb == "selected" then        -- read only (player 2026-12-10 "active units"): the selected unit cards
        if type(find_uicomponent) ~= "function" then
            return "rejected", "no_ui", ""
        end
        local sel = selected_cards()
        log("SELECTED sel=" .. sel)
        if sel == "" then
            return "rejected", "no_members", ""
        end
        return "ok", "selected", "sel=" .. sel
    end
    if verb == "selectall" then
        -- PROBE (player 2026-12-10: "all units" should select in one go, not card by card): the game's own
        -- shortcuts (names in Warhammer3.exe: select_all, select_all_artillery, select_all_cavalry,
        -- select_all_ranged) through UIComponent TriggerShortcut (exe string next to StealShortcutKey; no CA script
        -- uses it, so the argument form is the probe). The voice program checks the selection afterwards.
        local name = ({ none = "deselect_all", all = "select_all", artillery = "select_all_artillery", cavalry = "select_all_cavalry",
                        ranged = "select_all_ranged" })[f.target or ""]
        if name == nil then
            return "rejected", "bad_target", ""
        end
        local ok, res = pcall(function() return core:get_ui_root():TriggerShortcut(name) end)
        log("SELECTALL target=" .. tostring(f.target) .. " shortcut=" .. name .. " ok=" .. tostring(ok)
            .. " res=" .. tostring(res))
        return ok and "ok" or "rejected", ok and "triggered" or "shortcut_failed", ""
    end
    if call(bm, "is_any_cutscene_running") == true then
        return "rejected", "cutscene", ""
    end
    if verb == "speed" then
        -- player 2026-12-10: "game pause / normal speed / slow motion / fast forward". Clicks the game's own time
        -- buttons, as by hand (hud: speed_controls > speed_buttons > pause|play|slow_mo|fwd|ffwd, from
        -- wh3_battle_prologue_values.lua:327-364). Pause toggles in game, so an already selected pause is not
        -- clicked again. Fallback: bm:modify_battle_speed (lib_battle_manager.lua:1874; 0 = pause, 1 = normal).
        local name = ({ pause = "pause", normal = "play", slow = "slow_mo", fast = "fwd", faster = "ffwd" })[f.target or ""]
        if name == nil then
            return "rejected", "bad_target", ""
        end
        local btn = type(find_uicomponent) == "function"
            and find_uicomponent("speed_controls", "speed_buttons", name) or nil
        local before = btn and tostring(call(btn, "CurrentState")) or "none"
        local how, ok = "button", false
        if btn and string.match(before, "^selected") then
            how, ok = "already", true
        elseif btn then
            local _
            _, ok = call(btn, "SimulateLClick")
            call(btn, "SimulateMouseOff")
            ok = ok == true
        end
        if not ok then
            local speed = ({ pause = 0, normal = 1, slow = 0.5, fast = 2, faster = 4 })[f.target]
            how = "modify_battle_speed"
            ok = pcall(function() bm:modify_battle_speed(speed) end)
        end
        log("SPEED target=" .. tostring(f.target) .. " button=" .. name .. " before=" .. before .. " how=" .. how
            .. " ok=" .. tostring(ok) .. " after=" .. (btn and tostring(call(btn, "CurrentState")) or "none"))
        return ok and "ok" or "rejected", ok and "speed_set" or "speed_failed", "how=" .. how
    end
    if verb == "focus" then
        local t = f.target and st.by_cs[f.target] or nil
        if t == nil then
            return "rejected", "unknown_target", ""
        end
        if not t.friendly and call(t.unit, "is_visible_to_alliance", st.player_alliance) ~= true then
            return "rejected", "target_not_visible", ""
        end
        local ok, why = camera_focus(t.unit)
        return ok and "ok" or "rejected", ok and "focused" or why, ""
    end
    if verb == "group" then            -- selection only, no unit order: deployment or battle
        if f.target == nil or string.match(f.target, "^%d$") == nil then
            return "rejected", "bad_target", ""
        end
        local ph = phase()
        if ph ~= "Deployed" and ph ~= "Deployment" and ph ~= "VictoryCountdown" then
            return "rejected", "bad_phase", ""
        end
        local ok, why = group_start(f)
        log("GROUP select target=" .. f.target .. " ok=" .. tostring(ok) .. " why=" .. why)
        return ok and "deferred" or "rejected", why, ""
    end
    if verb == "makegroup" then        -- PROBE (2026-12-10 "create group n"): CcoBattleGroup.CreateGroup on slot n
        local n = tonumber(f.target or "")
        local list = group_list()
        local hit
        for _, g in ipairs(list or {}) do
            if tonumber(g.id) == n then
                hit = g
            end
        end
        if hit == nil then
            return "rejected", "no_group", ""
        end
        local sel = selected_cards()
        if sel == "" then
            return "rejected", "no_members", ""
        end
        local base = "GroupList.At(" .. s(hit.i) .. ")"
        local ok = ctx_cmd(base .. ".CreateGroup()")
        local now = { created = ctx_get(base .. ".IsCreated"), units = ctx_get(base .. ".UnitList.Size") }
        log("MAKEGROUP n=" .. f.target .. " sel=" .. sel .. " was=" .. tostring(hit.created) .. ":" .. tostring(hit.units)
            .. " ok=" .. tostring(ok) .. " now=" .. tostring(now.created) .. ":" .. tostring(now.units))
        if not ok then
            return "rejected", "makegroup_failed", ""
        end
        return "ok", "group_created", "members=" .. sel .. "\nunits=" .. tostring(now.units)
    end
    local ph = phase()
    -- player 2026-12-10: after victory the battle goes on (VictoryCountdown: units still move and fight until
    -- "End battle" or all enemies routed/dead), so orders stay open. Only Complete ends them (and stops the mod).
    if ph ~= "Deployed" and ph ~= "VictoryCountdown" then
        return "rejected", ph == "Complete" and "battle_over" or "not_deployed_phase", ""
    end
    if verb == "selbutton" then
        -- player 2026-12-10: "all infantry guard mode" = select them all, then press the button ONCE, as by hand.
        -- The selection is made before (verb select / group); this clicks the order button for the whole selection.
        local want = (f.target == "drop" and DROP_KEY) or TOGGLE_BTN[f.target or ""]
        if want == nil then
            return "rejected", "bad_target", ""
        end
        local sel = selected_cards()
        if sel == "" then
            return "rejected", "no_members", ""
        end
        local root = type(find_uicomponent) == "function" and find_uicomponent("battle_orders", "orders_parent") or nil
        local btn = root and uic_find(root, want) or nil
        if btn == nil then
            return "rejected", "no_button", ""
        end
        local before = tostring(call(btn, "CurrentState"))
        local _, ok = call(btn, "SimulateLClick")
        call(btn, "SimulateMouseOff")
        local after = tostring(call(btn, "CurrentState"))
        local st_now = "unknown"
        if string.match(after, "^selected") then
            st_now = "on"
        elseif string.match(before, "^selected") then
            st_now = "off"
        end
        if f.target == "speed" then
            pace_note(sel, st_now)
        end
        log("SELBUTTON target=" .. f.target .. " sel=" .. sel .. " ok=" .. tostring(ok) .. " before=" .. before
            .. " after=" .. after)
        if ok ~= true then
            return "rejected", "click_failed", ""
        end
        return "ok", "ordered", "button_before=" .. before .. "\nbutton_after=" .. after .. "\nstate=" .. st_now
            .. "\nsel=" .. sel
    end
    local u, why = friendly_gate(f.unit)
    if u == nil then
        return "rejected", why, ""
    end
    if verb == "select" then           -- player 2026-12-10 "select <unit>": click its card (proven P1.4)
        local card = type(find_uicomponent) == "function"
            and find_uicomponent("battle_orders", "cards_panel", "review_DY", u.uid) or nil
        if not card then
            return "rejected", "no_card", ""
        end
        local before = selected_cards()
        local ok
        if f.target == "add" then
            -- PROBE (2026-12-10, multi-select): the engine's CcoBattleUnit has "Selects this unit to control"; by the
            -- order of names in Warhammer3.exe its name is most likely "Select". Object id as CA reads it from a unit
            -- panel (wh3_battle_prologue_values.lua:91 GetContextObjectId("CcoBattleUnit")). Does it add or replace?
            local oid = call(card, "GetContextObjectId", "CcoBattleUnit")
            -- Battle 5 (08:21): "Select" works but REPLACES the selection. Probe 2: Select(true) (add flag), then
            -- report whether the selection grew. Falls back to plain Select so the unit is at least selected.
            ok = false
            local form = "-"
            if oid ~= nil and oid ~= "" then
                for _, expr in ipairs({ "Select(true)", "Select" }) do
                    local okc = pcall(function() common.call_context_command("CcoBattleUnit", oid, expr) end)
                    local now = selected_cards()
                    log("SELECT_ADD try=" .. expr .. " ok=" .. tostring(okc) .. " sel=" .. now)
                    if okc and string.match("," .. now .. ",", "," .. f.unit .. ",") then
                        ok, form = true, expr
                        break
                    end
                end
            end
            log("SELECT_ADD cs=" .. f.unit .. " oid=" .. tostring(oid) .. " ok=" .. tostring(ok) .. " form=" .. form)
        else
            local _
            _, ok = call(card, "SimulateLClick")
            call(card, "SimulateMouseOff")
        end
        local after = selected_cards()
        log("SELECT cs=" .. f.unit .. " mode=" .. tostring(f.target) .. " ok=" .. tostring(ok) .. " before=" .. before
            .. " after=" .. after)
        return ok and "ok" or "rejected", ok and "selected" or "select_failed", "sel_before=" .. before
            .. "\nsel_after=" .. after
    end
    if verb == "toggle" then
        if TOGGLE_BTN[f.target or ""] == nil then
            return "rejected", "bad_target", ""
        end
        if f.target == "fly" and call(u.unit, "can_fly") ~= true then
            return "rejected", "cannot_fly", ""
        end
        if f.target == "skirmish" and call(u.unit, "can_use_behaviour", "skirmish") ~= true then
            return "rejected", "cannot_skirmish", ""
        end
    end
    if verb == "drop" or verb == "fly" or verb == "toggle" then -- UiClickAdapter: ACK deferred until the click
        if verb == "fly" and f.target ~= "land" and f.target ~= "takeoff" then
            return "rejected", "bad_target", ""
        end
        if verb == "fly" and call(u.unit, "can_fly") ~= true then
            return "rejected", "cannot_fly", ""
        end
        local ok, why = uiclick_start(u, f)
        log("UICLICK select cs=" .. f.unit .. " verb=" .. verb .. " target=" .. tostring(f.target) .. " ok=" .. tostring(ok)
            .. " why=" .. why)
        if not ok then
            return "rejected", why, ""
        end
        return "deferred", why, ""
    end
    local fn
    local extra = ""
    if verb == "attack" and f.target == "nearest" then
        -- player 2026-12-10 "i one engage closest enemy": the nearest hostile that passes hostile_gate (visible to
        -- the player's alliance, alive, deployed), measured unit to unit as CA does: position():distance(position())
        local best, best_cs, best_d
        local mypos = call(u.unit, "position")
        -- Battle 9: units sent at a flying enemy stood still (cannot reach it). A unit that cannot fly and has no
        -- missiles skips enemies that are in the air now (unit:is_currently_flying, as CA's battle scripts call it).
        local reach_air = call(u.unit, "can_fly") == true or (tonumber((call(u.unit, "starting_ammo"))) or 0) > 0
        for cs, t in pairs(st.by_cs) do
            if not t.friendly and hostile_gate(cs)
                    and (reach_air or call(t.unit, "is_currently_flying") ~= true) then
                local ok, d = pcall(function() return mypos:distance(t.unit:position()) end)
                if ok and type(d) == "number" and (best_d == nil or d < best_d) then
                    best, best_cs, best_d = t, cs, d
                end
            end
        end
        if best == nil then
            return "rejected", "no_enemy_visible", ""
        end
        log("NEAREST cs=" .. f.unit .. " target=" .. best_cs .. " d=" .. s(math.floor(best_d)))
        local run, sp = speed_run(u, f.unit)
        fn = function(sunit) sunit.uc:attack_unit(best.unit, true, run) end
        extra = "run=" .. tostring(run) .. ":" .. sp
        extra = "target_cs=" .. best_cs .. "\n" .. extra
    elseif verb == "attack" then
        local t, twhy = hostile_gate(f.target)
        if t == nil then
            return "rejected", twhy, ""
        end
        local run, sp = speed_run(u, f.unit)
        fn = function(sunit) sunit.uc:attack_unit(t.unit, true, run) end
        extra = "run=" .. tostring(run) .. ":" .. sp
    elseif verb == "halt" then
        fn = function(sunit) sunit.uc:halt() end
    -- player 2026-12-09. Calls as in CA's script_unit:set_melee_mode / change_behaviour_active / withdraw
    -- (lib_battle_script_unit.lua:880-902), run inside R0 like every other order.
    elseif verb == "melee" then
        if f.target ~= "on" and f.target ~= "off" then
            return "rejected", "bad_target", ""
        end
        local on = (f.target == "on")
        fn = function(sunit) sunit.uc:melee(on) end
        extra = "melee=" .. f.target
    elseif verb == "fire" then
        if f.target ~= "hold" and f.target ~= "free" then
            return "rejected", "bad_target", ""
        end
        local free = (f.target == "free")
        -- third argument should_play_vo: CA's script_unit wrapper passes true by default (lib_battle_script_unit:881)
        fn = function(sunit) sunit.uc:change_behaviour_active("fire_at_will", free, true) end
        extra = "fire_at_will=" .. tostring(free)
    elseif verb == "skirmish" then
        -- player 2026-12-10. Same call as fire at will; "skirmish" is in CA's behaviour list
        -- (lib_battle_script_unit.lua:875). Gate as CA's attack lane manager: unit:can_use_behaviour("skirmish").
        if f.target ~= "on" and f.target ~= "off" then
            return "rejected", "bad_target", ""
        end
        if call(u.unit, "can_use_behaviour", "skirmish") ~= true then
            return "rejected", "cannot_skirmish", ""
        end
        local on = (f.target == "on")
        fn = function(sunit) sunit.uc:change_behaviour_active("skirmish", on, true) end
        extra = "skirmish=" .. f.target
    elseif verb == "withdraw" then
        fn = function(sunit) sunit.uc:withdraw(true) end
    else
        local p = xyz((call(u.unit, "position")))
        local dest
        local run = false
        if verb == "moveto" and f.target == "cursor" then
            dest = cursor_ground()
            if dest == nil then
                return "rejected", "no_cursor_ground", ""
            end
            -- several selected units keep their places around the pointer (offset from the selection's centre)
            local sel, n, cx, cz, mine = selected_cards(), 0, 0, 0, false
            for cs in string.gmatch(sel, "[^,]+") do
                local q = st.by_cs[cs] and xyz((call(st.by_cs[cs].unit, "position"))) or nil
                if q then
                    n, cx, cz = n + 1, cx + q.x, cz + q.z
                end
                mine = mine or cs == f.unit
            end
            if mine and n > 1 and p ~= nil then
                dest = { x = dest.x + p.x - cx / n, y = dest.y, z = dest.z + p.z - cz / n }
            end
        elseif verb == "moveto" then
            local t = f.target and st.by_cs[f.target] or nil
            if t == nil then
                return "rejected", "unknown_target", ""
            end
            if not t.friendly and call(t.unit, "is_visible_to_alliance", st.player_alliance) ~= true then
                return "rejected", "target_not_visible", ""
            end
            if t.uid == u.uid then
                return "rejected", "same_unit", ""
            end
            dest = xyz((call(t.unit, "position")))
        else
            local b = call(u.unit, "bearing")
            if p == nil or type(b) ~= "number" then
                return "rejected", "no_position", ""
            end
            local d = (verb == "advance") and MOVE_DIST or -MOVE_DIST
            local rad = math.rad(b)
            dest = { x = p.x + d * math.sin(rad), y = p.y, z = p.z + d * math.cos(rad) }
        end
        if dest == nil or type(v) ~= "function" then
            return "rejected", "no_position", ""
        end
        local sp
        run, sp = speed_run(u, f.unit)
        extra = "dest=" .. s(dest.x) .. "," .. s(dest.z) .. " run=" .. tostring(run) .. ":" .. sp
        fn = function(sunit) sunit.uc:goto_location(v(dest.x, dest.z), run) end
    end
    local ok, owhy = issue_r0(u, fn)
    log("ORDER cs=" .. f.unit .. " verb=" .. verb .. " target=" .. tostring(f.target) .. " ok=" .. tostring(ok)
        .. " why=" .. owhy .. " " .. extra .. " paused=" .. tostring(st.paused) .. " el=" .. s(elapsed()))
    if not ok then
        return "rejected", owhy, ""
    end
    obs_start(u, verb)
    local cam = "off"
    if f.follow == "1" then             -- player 2026-12-09: camera follows only when asked, never automatically
        local cok = camera_focus(u.unit)
        cam = cok and "ok" or "failed"
    end
    return "ok", "ordered", "camera=" .. cam .. (extra ~= "" and ("\n" .. extra) or "")
end

-- ---------------------------------------------------------------------------
-- Command spool
-- ---------------------------------------------------------------------------
local function finish_cmd(id_str, path, f, status, reason, extra)
    local body = "version=1\nsession_id=" .. st.sid .. "\ncmd_id=" .. id_str .. "\nstatus=" .. status
        .. "\nreason=" .. reason .. "\nverb=" .. tostring(f and f.verb) .. "\nunit=" .. tostring(f and f.unit)
        .. "\ntarget=" .. tostring(f and f.target) .. "\npaused=" .. tostring(st.paused)
        .. (extra ~= "" and ("\n" .. extra) or "") .. "\nelapsed_ms=" .. s(elapsed()) .. "\nEND_PACKET\n"
    local ack_ok = replace_file(IPC .. "ack_" .. st.sid .. "_" .. id_str, body)
    remove_file(path)
    log("CMD id=" .. id_str .. " verb=" .. tostring(f and f.verb) .. " unit=" .. tostring(f and f.unit)
        .. " target=" .. tostring(f and f.target) .. " status=" .. status .. " reason=" .. reason
        .. " ack_ok=" .. tostring(ack_ok))
    st.next_id = st.next_id + 1
end

-- UiClickAdapter tick: finish a deferred command (click done, failed, or timed out)
local function uiclick_tick()
    local a = st.uiact
    if a == nil or st.tick == a.tick0 then     -- let the orders panel refresh for at least one tick after the select
        return
    end
    local okx, status, reason, extra = pcall(a.kind == "group" and group_step or uiclick_step, a)
    if not okx then
        log("UICLICK error=" .. tostring(status))
        status, reason, extra = "rejected", "exec_error", ""
    end
    if status == nil then
        return
    end
    st.uiact = nil
    if a.f.verb == "toggle" and a.f.target == "speed" then
        pace_note(a.f.unit, string.match(extra or "", "state=(%a+)"))
    end
    log("UICLICK result cs=" .. tostring(a.f.unit) .. " verb=" .. a.f.verb .. " target=" .. tostring(a.f.target) .. " status=" .. status
        .. " reason=" .. reason .. " tries=" .. a.tries .. " " .. string.gsub(extra, "\n", " ") .. " paused="
        .. tostring(st.paused) .. " el=" .. s(elapsed()))
    finish_cmd(a.id_str, a.path, a.f, status, reason, extra)
end

local function handle_one()
    if st.uiact ~= nil then                 -- a deferred command is waiting for its click: keep command order
        return false
    end
    local id_str = s(st.next_id)
    local path = IPC .. "cmd_" .. st.sid .. "_" .. id_str .. ".txt"
    local data = read_all(path)
    if data == nil then
        return false
    end
    local f, reason = parse_packet(data)
    if f == nil and reason == "pending" then
        st.pending = st.pending + 1
        if st.pending < PENDING_TICKS then
            return false
        end
        reason = "no_end_packet"
    end
    st.pending = 0
    local status, extra = "rejected", ""
    if f ~= nil then
        if f.version ~= "1" then
            reason = "bad_version"
        elseif f.session_id ~= st.sid then
            reason = "session_mismatch"
        elseif f.cmd_id ~= id_str then
            reason = "id_mismatch"
        else
            local okx, a, b, c = pcall(execute, f)
            if okx then
                status, reason, extra = a, b, c
            else
                reason = "exec_error"
                log("EXEC_ERROR " .. tostring(a))
            end
        end
    end
    if status == "deferred" and st.uiact ~= nil then
        st.uiact.id_str, st.uiact.path = id_str, path
        log("CMD id=" .. id_str .. " verb=" .. f.verb .. " unit=" .. tostring(f.unit) .. " deferred")
        return false
    end
    finish_cmd(id_str, path, f, status, reason, extra)
    return true
end

-- ---------------------------------------------------------------------------
-- LabelAdapter: short callsign badge on each friendly unit card and on every unit's flag tag.
-- Evidence (docs/phase1_results.md, label battles 2026-12-09):
--   card badge: review_DY>{uid}>card_image_holder>twitch_components>dy_counter, a text badge. Adopted onto
--     card_image_holder (twitch_components draws a Twitch logo) and docked top-left; [[col:yellow]] markup renders.
--   flag tag:   unit_id_holder>{uid} (48x75) is the floating tag (health/morale bars) over each unit's flag.
--     A clone of a card badge (CopyComponent, lib_topic_leader.lua:315) is adopted into it and docked top-left.
--   Resize is ignored unless SetCanResizeWidth/Height(true) first (lib_movie_overlay.lua:235).
-- Hostile tags are shown only while the hostile passes hostile_gate (visible now, alive, deployed).
-- UI components are re-found by name every second, never cached, so a destroyed tag is never touched.
-- ---------------------------------------------------------------------------
local LABELS = true
-- player 2026-12-09 (option B): type callsigns; badges show a short form, e.g. I2, C1, L.
local SHORT = { Lord = "L", Hero = "H", Infantry = "I", Cavalry = "C", Chariot = "CH",
                Monster = "M", Flyer = "F", Artillery = "A", Ranged = "R", Unit = "U" }
-- Battle 16:24: at y=16 the badge covered the ammo bar (missile units/artillery); 27 starts just below it.
local CARD_DOCK, CARD_DX, CARD_DY = 1, 3, 27
local BADGE_SIZE = 18              -- player: card badge 25% smaller (24 -> 18)
-- Hostile flag tag: placed just under the left end of the unit's health/morale bars (bar_holder), i.e. at the
-- top-left of the flag. Battle 16:24: docking at the top of unit_id_holder>{uid} floated far above the bars.
-- Battle 16:32 accepted the anchor; the player's mock-up (screenshot 16:37:35) moves the badge INTO the flag cloth,
-- top-left, smaller. Fixed first guess from his mock-up at his usual zoom: just right of the pole (bar centre),
-- FLAG_DY UI px below the bar. The cloth is 3D, so this drifts with zoom: FLAG_PROBE logs data to make it zoom-aware.
local TAG_DOCK, FLAG_DX, FLAG_DY = 1, 2, 31
local TAG_SIZE = 14
-- Zoom compensation (battle 16:42: at close range the cloth sits far below the bar). The cloth-to-bar gap grows
-- roughly as 1/distance, so add FLAG_K * (1/d - 1/FLAG_DREF) UI px, d = camera-to-unit distance in metres.
-- FLAG_DREF: distance where the fixed offset already fits (far/normal zoom). FLAG_K: first estimate from the 16:44:11
-- close-up (about 77 UI px more needed at an estimated 60 m); FLAGPROBE logs the nearest badge to refine it.
local FLAG_K, FLAG_DREF, FLAG_MAX = 0, 300, 200   -- 0 = off: battle 16:49 showed the drop overshoots (tag anchors to unit centre, not the flag bearer)
local FLAG_PROBE = false
local COL_FRIEND = "yellow"        -- proven
local COL_HOSTILE = "red"          -- probe: if it shows as literal brackets, colour markup key is wrong

local function short_cs(cs)
    cs = string.match(cs, "^Hostile_(.+)$") or cs
    local word, n = string.match(cs, "^(%a+)_(%d+)$")
    if word == nil then
        return SHORT[cs] or cs
    end
    return (SHORT[word] or word) .. n
end

local function coloured(text, col)
    return col and ("[[col:" .. col .. "]]" .. text .. "[[/col]]") or text
end

local function uic_ok()
    return type(find_uicomponent) == "function" and (type(UIComponent) == "function" or type(UIComponent) == "table")
end

local function resize(c, w, h)
    c:SetCanResizeWidth(true)
    c:SetCanResizeHeight(true)
    c:Resize(w, h)
    c:SetCanResizeWidth(false)
    c:SetCanResizeHeight(false)
end

local function set_text(c, want, plain)
    local cur = c:GetStateText()
    if cur ~= want and cur ~= plain then
        c:SetStateText(want, "tw3vc_callsign")
        return true
    end
    return false
end

local function label_cards()
    local panel = find_uicomponent("battle_orders", "cards_panel", "review_DY")
    if not panel then
        return
    end
    for cs, u in pairs(st.by_cs) do
        if u.friendly then
            local card = find_uicomponent(panel, u.uid)
            local holder = card and find_uicomponent(card, "card_image_holder") or nil
            local dc = holder and find_uicomponent(holder, "dy_counter") or nil
            if dc then
                local plain = short_cs(cs)
                if not u.card_layout then
                    u.card_layout = true
                    local okl, lerr = pcall(function()
                        local tw = find_uicomponent(holder, "twitch_components")
                        holder:Adopt(dc:Address())
                        if tw then
                            tw:SetVisible(false)
                        end
                        dc:SetDockingPoint(CARD_DOCK)
                        dc:SetDockOffset(CARD_DX, CARD_DY)
                        local okr, rerr = pcall(resize, dc, BADGE_SIZE, BADGE_SIZE)
                        log("LABEL card_layout cs=" .. cs .. " size=" .. s(dc:Width()) .. "x" .. s(dc:Height())
                            .. " resize=" .. tostring(okr) .. (okr and "" or (" err=" .. tostring(rerr))))
                    end)
                    if not okl then
                        log("LABEL card_layout cs=" .. cs .. " error=" .. tostring(lerr))
                    end
                end
                local want = badge_shown(st.opt.friendly_badges)
                if dc:Visible() ~= want then
                    dc:SetVisible(want)
                end
                if set_text(dc, coloured(plain, COL_FRIEND), plain) and not u.card_logged then
                    u.card_logged = true
                    log("LABEL card cs=" .. cs .. " text=" .. plain)
                end
                st.badge_template = st.badge_template or { panel_uid = u.uid }
            end
        end
    end
end

-- A styled card badge to clone; nil until a card has been laid out.
local function template_badge()
    local tp = st.badge_template
    if tp == nil then
        return nil
    end
    local card = find_uicomponent("battle_orders", "cards_panel", "review_DY", tp.panel_uid)
    local holder = card and find_uicomponent(card, "card_image_holder") or nil
    return holder and find_uicomponent(holder, "dy_counter") or nil
end

local function flag_extra(cp, unit)
    local up = cp and xyz(call(unit, "position")) or nil
    if up == nil then
        return 0, nil
    end
    local d = math.sqrt((up.x - cp.x) ^ 2 + (up.y - cp.y) ^ 2 + (up.z - cp.z) ^ 2)
    if d <= 1 then
        return 0, d
    end
    local extra = math.floor(FLAG_K * (1 / d - 1 / FLAG_DREF) + 0.5)
    if extra < 0 then
        extra = 0
    elseif extra > FLAG_MAX then
        extra = FLAG_MAX
    end
    return extra, d
end

local function label_tags()
    local ids = find_uicomponent("unit_id_holder")
    if not ids then
        return
    end
    local cam = call(bm, "camera")
    local cp = cam and xyz(call(cam, "position")) or nil
    local near = nil
    local tmpl = nil
    for cs, u in pairs(st.by_cs) do
        -- player 2026-12-09: no flag badges on own units (cards carry the label); hostiles only.
        if not u.friendly then
            local _, why = hostile_gate(cs)
            local show = (why == "ok") and st.tags_on and badge_shown(st.opt.enemy_badges)
            local idc = find_uicomponent(ids, u.uid)
            if idc then
                local name = "tw3vc_tag_" .. u.uid
                local tag = find_uicomponent(idc, name)
                if not tag and show and not u.tag_failed then
                    tmpl = tmpl or template_badge()
                    if tmpl then
                        local okc, cerr = pcall(function()
                            local c = UIComponent(tmpl:CopyComponent(name))
                            idc:Adopt(c:Address())
                            c:SetDockingPoint(TAG_DOCK)
                            pcall(resize, c, TAG_SIZE, TAG_SIZE)
                            tag = c
                        end)
                        if not okc then
                            u.tag_failed = true
                            log("LABEL tag cs=" .. cs .. " error=" .. tostring(cerr))
                        end
                    end
                end
                if tag then
                    -- offset from the tag root to the flag cloth's top-left; recomputed every second (cheap)
                    local bar = find_uicomponent(idc, "bar_holder")
                    if bar then
                        local ix, iy = idc:Position()
                        local bx, by = bar:Position()
                        local extra, d = flag_extra(cp, u.unit)
                        local dx = bx - ix + math.floor(bar:Width() / 2) + FLAG_DX
                        local dy = by - iy + bar:Height() + FLAG_DY + extra
                        local key = s(dx) .. "," .. s(dy)
                        if u.tag_off ~= key then
                            u.tag_off = key
                            tag:SetDockOffset(dx, dy)
                            if not st.tag_logged then
                                st.tag_logged = true
                                local tx, ty = tag:Position()
                                log("LABEL tag_layout cs=" .. cs .. " id=" .. s(ix) .. "," .. s(iy) .. " bar=" .. s(bx) .. "," .. s(by)
                                    .. " bar_h=" .. s(bar:Height()) .. " tag=" .. s(tx) .. "," .. s(ty) .. " size=" .. s(tag:Width()) .. "x" .. s(tag:Height()))
                            end
                        end
                        if show and d and (near == nil or d < near.d) then
                            near = { cs = cs, d = d, extra = extra, bx = bx, by = by, tag = tag }
                        end
                    end
                    local plain = short_cs(cs)
                    if set_text(tag, coloured(plain, COL_HOSTILE), plain) and not u.tag_logged then
                        u.tag_logged = true
                        log("LABEL tag cs=" .. cs .. " text=" .. plain)
                    end
                    if tag:Visible() ~= show then
                        tag:SetVisible(show)
                    end
                end
            end
        end
    end
    if FLAG_PROBE and near then
        st.flag_probe_n = (st.flag_probe_n or 0) + 1
        if st.flag_probe_n % 2 == 1 then
            local tx, ty = near.tag:Position()
            log("FLAGPROBE nearest=" .. near.cs .. " dist=" .. s(near.d) .. " extra=" .. s(near.extra) .. " bar=" .. s(near.bx)
                .. "," .. s(near.by) .. " tag=" .. s(tx) .. "," .. s(ty) .. " wall=" .. wall())
        end
    end
end

local function update_labels()
    local lph = phase()
    if not LABELS or not uic_ok() or (lph ~= "Deployed" and lph ~= "VictoryCountdown") then
        return
    end
    local ok, err = pcall(label_cards)
    if not ok and not st.label_card_err then
        st.label_card_err = true
        log("LABEL card_error=" .. tostring(err))
    end
    ok, err = pcall(label_tags)
    if not ok and not st.label_tag_err then
        st.label_tag_err = true
        log("LABEL tag_error=" .. tostring(err))
    end
end

-- ---------------------------------------------------------------------------
-- Timer
-- ---------------------------------------------------------------------------
local function track_pause()
    local el = elapsed()
    if st.last_el ~= nil and el == st.last_el then
        st.still = st.still + 1
    else
        st.still = 0
    end
    st.last_el = el
    local p = (st.still >= 2)
    if p ~= st.paused then
        st.paused = p
        log("PAUSE paused=" .. tostring(p) .. " el=" .. s(el))
    end
end

local function stop(why)
    if st.stopped then
        return
    end
    st.stopped = true
    local _, ok = call(bm, "remove_real_callback", TIMER_NAME)
    log("STOP why=" .. why .. " remove_ok=" .. tostring(ok) .. " ticks=" .. s(st.tick))
end

local function on_tick()
    if st.stopped then
        return
    end
    st.tick = st.tick + 1
    track_pause()
    if st.tick == 1 or st.tick % 25 == 0 then
        local before = st.opt_sig
        read_opts()
        if st.opt_sig ~= before then
            st.labels_now = true
        end
    end
    if st.sid == nil then
        if st.tick == 1 or st.tick % 25 == 0 then
            st.sid = next_session_id()
            if st.sid ~= nil then
                publish_session("ready")
            end
        end
        if st.sid == nil then
            return
        end
    end
    if st.tick % HB_EVERY == 0 then
        publish_session(st.state)
    end
    if st.tick % ROSTER_EVERY == 1 then
        write_roster()
        update_labels()
        st.labels_now = false
    end
    for _ = 1, MAX_PER_TICK do
        if not handle_one() then
            break
        end
    end
    if st.labels_now then              -- talk key or settings changed: badges follow at once
        st.labels_now = false
        update_labels()
    end
    obs_tick()
    local gok, gerr = pcall(group_dump_tick)
    if not gok then
        log("GROUPS tick_error=" .. tostring(gerr))
    end
    local uok, uerr = pcall(uiclick_tick)
    if not uok then
        log("UICLICK tick_error=" .. tostring(uerr))
    end
end

local function on_tick_safe()
    local ok, err = pcall(on_tick)
    if not ok and not st.err_logged then
        st.err_logged = true
        log("TICK_ERROR " .. tostring(err))
    end
end

local function main()
    log("LOAD version=" .. VERSION .. " ipc=" .. tostring(IPC ~= nil) .. " wall=" .. wall())
    if IPC == nil then
        return
    end
    local mp, ok = call(bm, "is_multiplayer")
    if not ok or mp ~= false then
        log("GUARD multiplayer disabled=true mp=" .. tostring(mp))
        return
    end
    st.player_alliance_num = call(bm, "get_player_alliance_num")
    st.player_alliance = call(bm, "get_player_alliance")
    if st.player_alliance == nil or type(st.player_alliance_num) ~= "number" then
        log("FAIL reason=no_player_alliance")
        return
    end
    log("BATTLE from_campaign=" .. tostring((call(bm, "is_from_campaign"))) .. " siege="
        .. tostring((call(bm, "is_siege_battle"))) .. " type=" .. tostring((call(bm, "battle_type")))
        .. " player_alliance=" .. s(st.player_alliance_num))
    local f_phase = bm.register_phase_change_callback
    if type(f_phase) == "function" then
        pcall(f_phase, bm, "Deployed", function()
            log("PHASE Deployed")
        end)
        pcall(f_phase, bm, "Complete", function()
            log("PHASE Complete")
            if st.sid ~= nil then
                pcall(publish_session, "closed")
            end
            pcall(stop, "Complete")
        end)
    end
    local _, rok = call(bm, "repeat_real_callback", on_tick_safe, 200, TIMER_NAME)
    log("REGISTER ok=" .. tostring(rok) .. " player_alliance=" .. s(st.player_alliance_num))
end

if bm == nil then
    log("NO_BM")
else
    local ok, err = pcall(main)
    if not ok then
        log("MAIN_ERROR " .. tostring(err))
    end
end
