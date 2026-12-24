-- Module lifecycle, scheduling, undo and error handling.
--
-- Two threads, one Lua memory. UE4SS runs LoopAsync callbacks on its own thread and
-- ExecuteInGameThread callbacks on the game thread, and nothing stops the two from running
-- Lua at the same moment. So the two sides play strict ping-pong:
--   async side: reads settings.txt, writes events and, when there is work, asks for one turn
--               on the game thread and ENDS its loop. No async callback of this mod exists
--               while the turn runs.
--   game side:  does everything that touches the game, and as its last act starts the loop again.
-- Two more guards: a turn first waits until the async side has left (in 3.0.1 it often starts
-- before that), and automatic garbage collection is off in this mod's own Lua memory (not the
-- game's), so that memory is only collected at moments chosen here.
-- No other callback is registered: no hooks, no key binds, nothing runs every frame.

local core = {}

core.RUNTIME = "0.2.0"
core.MODULES = { "profiler", "far-sources", "gc-pacing", "stream-pacing", "live-settings" }

local POLL_MS = 500
local WAIT_SECONDS = 0.02 -- the longest a turn waits for the async side to leave
local SETTINGS_SECONDS = 10
local WORLD_SECONDS = 5 -- how often to check that the world is still the same one
local REFUSED_SECONDS = 30 -- the same, when all that is left is a module that was refused
local SETTLE_SECONDS = 30 -- a new world must run this long before any module starts
local COST_SECONDS = 60
local CORE_ERRORS = 5
local SHARED = "PalkitRuntime.original." -- survives a UE4SS mod reload
-- UE4SS frees the old value of a shared variable as if it had the NEW value's type. Storing a
-- text over a number (or the other way round) damages the game's memory and can crash it. So
-- these variables only ever hold numbers with decimals, and this one means "nothing stored".
local NOTHING = -1e300

function core.boot(boot)
    local load, folder = boot.load, boot.folder
    local engine = load("engine")
    local settings = load("settings")
    local log = load("events").new(folder)

    local modules, rules, costs = {}, {}, {}
    local config, config_text = settings.parse(nil, {}), false
    local reported = "" -- the problems of settings.txt that were already written down
    local settings_at, dirty = 0, false
    collectgarbage("stop")
    local released, in_turn, asked_at = true, false, 0
    local start_loop -- set below
    local started, gave_up, core_errors = false, false, 0
    local booted, next_world_check, next_cost = os.clock(), 0, os.clock() + COST_SECONDS
    local world_id, world_age, look = nil, 0, nil
    local delays = { n = 0, sum = 0, max = 0 }
    local game_file, game_size, known_game, game_header = engine.game_file(folder)
    local loaded = {} -- the pure decision files, read once

    -- reason: nil, or one of the words of REASONS in palkit/modules.py
    local function module_event(id, state, why, reason)
        log.push("module", id, { state = state, why = why, reason = reason })
    end

    local function account(id, seconds)
        local cost = costs[id]
        if not cost then
            cost = { total = 0, calls = 0, max = 0 }
            costs[id] = cost
        end
        cost.total, cost.calls = cost.total + seconds, cost.calls + 1
        if seconds > cost.max then cost.max = seconds end
    end

    -- os.clock() is wall time on Windows, in steps of about 1 ms: single calls often read 0,
    -- but the total over many calls is meaningful.
    local function report_cost(id)
        local cost = costs[id]
        if not cost or cost.calls == 0 then return end
        log.push("cost", id, { ms_total = cost.total * 1000, calls = cost.calls, ms_max = cost.max * 1000 })
        costs[id] = nil
    end

    for _, id in ipairs(core.MODULES) do
        local ok, def = pcall(load, "modules/" .. id)
        if ok and type(def) == "table" and def.id == id then
            modules[#modules + 1] = { def = def, state = "off", errors = 0, next_due = 0 }
            rules[id] = def.options
        else
            module_event(id, "failed", "the module file could not be loaded: " .. tostring(def), "file")
        end
    end

    -- An error from UE4SS itself is often not a text, so say what was being done.
    local function describe(problem, crumb)
        if type(problem) ~= "string" then problem = "a call into the game failed (UE4SS gave no message)" end
        if crumb then problem = "while " .. crumb .. ": " .. problem end
        return problem
    end

    local function shared_get(name)
        local ok, value = pcall(function() return ModRef:GetSharedVariable(SHARED .. name) end)
        return ok and type(value) == "number" and value > NOTHING and value or nil
    end

    local function shared_set(name, value)
        pcall(function() ModRef:SetSharedVariable(SHARED .. name, (value or NOTHING) + 0.0) end)
    end

    -- Every console variable a module changes goes through here, so that it can be put back.
    local function set_cvar(m, name, value)
        if m.originals[name] == nil then
            local before = shared_get(name) or engine.cvar(name)
            m.originals[name] = before
            m.order[#m.order + 1] = name
            shared_set(name, before)
        end
        if math.abs(engine.cvar(name) - value) <= 0.001 then return false end
        engine.set_cvar(name, value)
        return true
    end

    local function put_back(m)
        local left = {}
        for i = #m.order, 1, -1 do
            local name = m.order[i]
            local ok = pcall(function()
                if math.abs(engine.cvar(name) - m.originals[name]) > 0.001 then
                    engine.set_cvar(name, m.originals[name])
                end
            end)
            if ok then
                shared_set(name, nil)
            else
                left[#left + 1] = name
            end
        end
        m.originals, m.order = {}, {}
        if #left > 0 then return "could not put back " .. table.concat(left, ", ") .. "; restart the game" end
    end

    local function context(m)
        local ctx = { id = m.def.id, state = {}, engine = engine }
        ctx.load = function(name)
            loaded[name] = loaded[name] or load(name)
            return loaded[name]
        end
        ctx.opts = config.options[m.def.id]
        ctx.limited = not known_game
        ctx.at = function(crumb) ctx.crumb = crumb end
        ctx.emit = function(name, fields) log.push(name, m.def.id, fields) end
        ctx.action = function(what, count, why) log.push("action", m.def.id, { what = what, count = count, why = why }) end
        ctx.set_cvar = function(name, value) return set_cvar(m, name, value) end
        ctx.original = function(name) return m.originals[name] or shared_get(name) or engine.cvar(name) end
        ctx.take_delays = function()
            local n, sum, max = delays.n, delays.sum, delays.max
            delays = { n = 0, sum = 0, max = 0 }
            return n, sum, max
        end
        return ctx
    end

    -- Runs one function of a module: timed, and an error stays inside that module.
    local function call(m, fn)
        local ctx = m.ctx
        ctx.now, ctx.crumb = os.clock(), nil
        if look then
            ctx.world, ctx.world_id, ctx.game_state = look.world, look.id, look.state
            ctx.side, ctx.age = look.side, look.age
        end
        local ok, a, b = pcall(fn, ctx)
        account(m.def.id, os.clock() - ctx.now)
        ctx.world, ctx.game_state = nil, nil -- never keep these across turns
        if not ok then a = describe(a, ctx.crumb) end
        return ok, a, b
    end

    -- Runs the module's own undo, then puts back its console variables. Returns what went wrong.
    local function undo(m)
        local ok, problem = call(m, m.def.stop)
        local left = put_back(m)
        report_cost(m.def.id)
        if not ok then return left and (problem .. "; " .. left) or problem end
        return left
    end

    local function fail(m, why, reason)
        local problem = undo(m)
        m.state = "failed" -- stays failed until the game is restarted
        module_event(m.def.id, "failed", why, reason)
        if problem then module_event(m.def.id, "failed", "could not undo everything: " .. problem, reason) end
    end

    local function stop(m, why)
        local problem = undo(m)
        if not problem then
            m.state = "off"
            module_event(m.def.id, "off", why)
        else
            m.state = "failed"
            module_event(m.def.id, "failed", "could not undo everything: " .. problem, "error")
        end
    end

    -- Why this module may not run here: a sentence and its reason word, or nothing.
    local function refusal(def)
        if not def.sides[look.side] then
            if look.side == "unknown" then return "cannot tell what kind of game this is", "side" end
            return "not made for this kind of game (" .. look.side .. ")", "side"
        end
        if def.kind == "profiler" or known_game then return end
        if game_file == "" then return "untested game version: the game program was not found", "file" end
        local size = engine.GAME_FILES[game_file]
        if not size then
            return "not tested enough: changes have only been tried on the Windows dedicated server, not with "
                .. game_file .. " (" .. game_size .. " bytes)", "untested"
        end
        if size ~= game_size then
            return "untested game version: " .. game_file .. " is " .. game_size .. " bytes", "version"
        end
        return "untested game version: " .. game_file .. " has the tested size but not the tested header", "version"
    end

    -- Said once: a module with live options is tried again whenever an option changes.
    local function refuse(m, why, reason)
        m.state = "refused"
        if m.refused_why ~= why then module_event(m.def.id, "refused", why, reason) end
        m.refused_why = why
    end

    local function start(m)
        m.signature = settings.signature(config.options[m.def.id])
        local why, word = refusal(m.def)
        if why then
            refuse(m, why, word)
            return
        end
        m.originals, m.order, m.errors = {}, {}, 0
        m.ctx = context(m)
        local ok, result, reason = call(m, m.def.start)
        if not ok then
            fail(m, "start: " .. result, "start")
        elseif result == false then
            undo(m)
            refuse(m, reason, "start")
        else
            m.state, m.next_due, m.refused_why = "on", os.clock(), nil
            module_event(m.def.id, "on", "started")
        end
    end

    local function apply()
        dirty = false
        for _, m in ipairs(modules) do
            local id = m.def.id
            local want = config.on[id] == true
            local changed = want and m.signature ~= settings.signature(config.options[id])
            if m.state == "on" and changed and m.def.live_options then
                -- Not restarted: the next step sees the new values.
                m.signature, m.ctx.opts, m.next_due = settings.signature(config.options[id]), config.options[id], 0
            elseif m.state == "on" and (not want or changed) then
                stop(m, want and "options changed" or "switched off in settings.txt")
            elseif m.state == "refused" and (not want or changed) then
                m.state = "off"
            end
            if not want then m.refused_why = nil end
            if want and m.state == "off" then start(m) end
        end
    end

    local function step_modules(now)
        for _, m in ipairs(modules) do
            if m.state == "on" and now >= m.next_due then
                local ok, problem = call(m, m.def.step)
                local interval = m.def.interval
                if type(interval) == "function" then
                    local fine, answer = call(m, interval)
                    if fine then interval = answer elseif ok then ok, problem = false, answer end
                end
                if type(interval) ~= "number" then -- Also a module without one: its fault, not the core's.
                    if ok then ok, problem = false, "no interval" end
                    interval = 5
                end
                m.next_due = now + interval
                if not ok then
                    m.errors = m.errors + 1
                    if m.errors >= (m.def.budget or 1) then
                        fail(m, problem, "error")
                    else
                        module_event(m.def.id, "on", "error " .. m.errors .. " of " .. m.def.budget .. ": " .. problem)
                    end
                end
            end
        end
    end

    -- Loading, or no world at all: put settings back now. A module that changed objects in
    -- a world (holds_world) waits, because only a world in sight tells whether they still exist.
    local function world_lost()
        for _, m in ipairs(modules) do
            if m.state == "on" and not m.def.holds_world then stop(m, "the world is loading") end
        end
    end

    -- Another world: the objects of the old one are gone, so none of them may be touched.
    local function world_changed()
        for _, m in ipairs(modules) do
            if m.state == "on" then
                m.ctx.gone = true
                stop(m, "the world changed")
            end
            if m.state == "refused" then m.state = "off" end
        end
        log.push("world", nil, { state = "changed" })
    end

    local function watch_world()
        local began = os.clock()
        local seen = engine.look()
        account("core", os.clock() - began)
        look = seen
        if not seen then
            if world_id then world_lost() end
            return
        end
        -- A new world can sit where the old one was, but its clock starts again.
        if world_id and (seen.id ~= world_id or seen.age < world_age - 1) then world_changed() end
        world_id, world_age = seen.id, seen.age
    end

    local function run_turn()
        local now = os.clock()
        local waited = now - asked_at
        delays.n, delays.sum = delays.n + 1, delays.sum + waited
        if waited > delays.max then delays.max = waited end

        dirty = false
        watch_world()
        next_world_check = now + WORLD_SECONDS
        if not started and (look or now - booted > 120) then
            started = true
            log.push("start", nil, {
                runtime = core.RUNTIME,
                format = settings.FORMAT,
                side = look and look.side or "unknown",
                game_file = game_file,
                game_size = game_size,
                game_time_stamp = game_header and game_header.time_stamp,
                game_image_size = game_header and game_header.image_size,
                game_checksum = game_header and game_header.checksum,
                known_game = known_game,
            })
        end
        if look and look.age >= SETTLE_SECONDS then
            apply()
            step_modules(now)
        else
            -- Loading. A module that was switched off can still be stopped.
            for _, m in ipairs(modules) do
                if m.state == "on" and not config.on[m.def.id] and (look or not m.def.holds_world) then
                    stop(m, "switched off in settings.txt")
                end
            end
        end
        look = nil
    end

    local function core_error(problem)
        core_errors = core_errors + 1
        look = nil
        module_event("core", "failed", describe(problem))
        if core_errors >= CORE_ERRORS then
            -- Something basic is wrong: undo everything and stay away from the game.
            gave_up = true
            for _, m in ipairs(modules) do
                if m.state == "on" then stop(m, "the runtime gave up after repeated errors") end
            end
            module_event("core", "off", "stopped after " .. CORE_ERRORS .. " errors")
        end
    end

    local function turn()
        if in_turn then return end
        in_turn = true
        local began = os.clock()
        while not released and os.clock() - began < WAIT_SECONDS do end
        local ok, problem = pcall(run_turn)
        if ok then core_errors = 0 else pcall(core_error, problem) end
        -- Objects from this turn are freed here, on the game thread.
        pcall(collectgarbage, "collect")
        in_turn = false
        start_loop() -- last, and reached whatever went wrong above: without it the mod is silent
    end

    local function read_settings(now)
        settings_at = now
        local text = nil
        local file = io.open(folder .. "/settings.txt", "rb")
        if file then
            text = file:read(settings.LIMIT + 1) or ""
            file:close()
        end
        if text == config_text then return end
        config_text = text
        config = settings.parse(text, rules)
        local parts = {}
        for i, problem in ipairs(config.problems) do parts[i] = problem.name .. "\0" .. problem.why end
        local problems = table.concat(parts, "\0")
        if problems ~= reported then
            reported = problems
            for _, problem in ipairs(config.problems) do log.push("setting", nil, problem) end
        end
        dirty = true
    end

    local function report_costs(now)
        next_cost = now + COST_SECONDS
        for _, m in ipairs(modules) do report_cost(m.def.id) end
        report_cost("core")
    end

    -- Is there anything for the game thread to do?
    local function due(now)
        if not started then return now >= next_world_check end
        local waiting, refused = false, false
        for _, m in ipairs(modules) do
            local want = config.on[m.def.id]
            if m.state == "on" then
                if dirty or now >= m.next_due then return true end
                if m.next_due < math.huge then waiting = true end
            elseif want and m.state ~= "failed" then
                if dirty then return true end
                if m.state == "refused" then refused = true else waiting = true end
            end
        end
        dirty = false
        if waiting then return now >= next_world_check end
        return refused and now >= next_world_check - WORLD_SECONDS + REFUSED_SECONDS
    end

    -- One beat of the async loop. Returns true to end the loop, which it does only after it
    -- has asked for a turn on the game thread.
    local function poll()
        local now = os.clock()
        if now - settings_at >= SETTINGS_SECONDS then
            collectgarbage("collect")
            read_settings(now)
        end
        if now >= next_cost then report_costs(now) end
        log.flush()
        if gave_up or not due(now) then return false end
        released, asked_at = false, os.clock()
        local queued = pcall(ExecuteInGameThread, turn)
        released = true -- nothing after this line may allocate memory
        return queued
    end

    local function beat()
        local ok, ended = pcall(poll)
        if ok then return ended end
        print("[PalkitRuntime] " .. tostring(ended) .. "\n")
        return false
    end

    start_loop = function() LoopAsync(POLL_MS, beat) end

    read_settings(booted)
    start_loop()

    -- UE4SS 3.0.1 has no "unloading" callback. If it closes this Lua state, this still runs.
    PalkitRuntimeSentinel = setmetatable({}, { __gc = function()
        log.push("stop")
        pcall(log.flush)
    end })
    print("[PalkitRuntime] " .. core.RUNTIME .. " loaded; settings.txt and events.jsonl are in " .. folder .. "\n")
end

return core
