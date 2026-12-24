-- Module lifecycle, scheduling, undo and error handling.
--
-- Two threads, one Lua memory. UE4SS runs LoopAsync callbacks on its own thread and
-- ExecuteInGameThread callbacks on the game thread, and nothing stops the two from running
-- Lua at the same moment. So they take turns:
--   async thread: reads settings.txt, writes events, asks for one game-thread turn
--   game thread:  everything that touches the game
-- While a turn is pending the async side does nothing, and it skips one more beat after it.
-- No other callback is registered: no hooks, no key binds, nothing runs every frame.

local core = {}

core.RUNTIME = "0.1.0"
core.MODULES = { "profiler", "far-sources", "gc-pacing", "stream-pacing" }

local POLL_MS = 500
local SETTINGS_SECONDS = 10
local WORLD_SECONDS = 5 -- how often to check that the world is still the same one
local SETTLE_SECONDS = 30 -- a new world must run this long before any module starts
local COST_SECONDS = 60
local CORE_ERRORS = 5
local SHARED = "PalkitRuntime.original." -- survives a UE4SS mod reload

function core.boot(boot)
    local load, folder = boot.load, boot.folder
    local engine = load("engine")
    local settings = load("settings")
    local log = load("events").new(folder)

    local modules, rules, costs = {}, {}, {}
    local config, config_text = settings.parse(nil, {}), false
    local settings_at, dirty = 0, false
    local busy, cooling, in_turn, asked_at = false, false, false, 0
    local started, gave_up, core_errors = false, false, 0
    local booted, next_world_check, next_cost = os.clock(), 0, os.clock() + COST_SECONDS
    local world_id, world_age, look = nil, 0, nil
    local delays = { n = 0, sum = 0, max = 0 }
    local game_file, game_size, known_game = engine.game_file(folder)

    local function module_event(id, state, why)
        log.push("module", id, { state = state, why = why })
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
            module_event(id, "failed", "the module file could not be loaded: " .. tostring(def))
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
        return ok and type(value) == "number" and value or nil
    end

    local function shared_set(name, value)
        pcall(function() ModRef:SetSharedVariable(SHARED .. name, value or "") end)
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
            ctx.world, ctx.game_state, ctx.side, ctx.age = look.world, look.state, look.side, look.age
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

    local function fail(m, why)
        local problem = undo(m)
        m.state = "failed" -- stays failed until the game is restarted
        module_event(m.def.id, "failed", why)
        if problem then module_event(m.def.id, "failed", "could not undo everything: " .. problem) end
    end

    local function stop(m, why)
        local problem = undo(m)
        if not problem then
            m.state = "off"
            module_event(m.def.id, "off", why)
        else
            m.state = "failed"
            module_event(m.def.id, "failed", "could not undo everything: " .. problem)
        end
    end

    local function refusal(def)
        if not def.sides[look.side] then
            if look.side == "unknown" then return "cannot tell what kind of game this is" end
            return "not made for this kind of game (" .. look.side .. ")"
        end
        if def.kind ~= "profiler" and not known_game then
            if game_file == "" then return "untested game version: the game program was not found" end
            return "untested game version: " .. game_file .. " is " .. game_size .. " bytes"
        end
    end

    local function start(m)
        m.signature = settings.signature(config.options[m.def.id])
        local why = refusal(m.def)
        if why then
            m.state = "refused"
            module_event(m.def.id, "refused", why)
            return
        end
        m.originals, m.order, m.errors = {}, {}, 0
        m.ctx = context(m)
        local ok, result, reason = call(m, m.def.start)
        if not ok then
            fail(m, "start: " .. result)
        elseif result == false then
            undo(m)
            m.state = "refused"
            module_event(m.def.id, "refused", reason)
        else
            m.state, m.next_due = "on", os.clock()
            module_event(m.def.id, "on", "started")
        end
    end

    local function apply()
        dirty = false
        for _, m in ipairs(modules) do
            local id = m.def.id
            local want = config.on[id] == true
            local changed = want and m.signature ~= settings.signature(config.options[id])
            if m.state == "on" and (not want or changed) then
                stop(m, want and "options changed" or "switched off in settings.txt")
            elseif m.state == "refused" and (not want or changed) then
                m.state = "off"
            end
            if want and m.state == "off" then start(m) end
        end
    end

    local function step_modules(now)
        for _, m in ipairs(modules) do
            if m.state == "on" and now >= m.next_due then
                local ok, problem = call(m, m.def.step)
                local interval = m.def.interval
                if type(interval) == "function" then interval = interval(m.ctx) end
                m.next_due = now + interval
                if not ok then
                    m.errors = m.errors + 1
                    if m.errors >= (m.def.budget or 1) then
                        fail(m, problem)
                    else
                        module_event(m.def.id, "on", "error " .. m.errors .. " of " .. m.def.budget .. ": " .. problem)
                    end
                end
            end
        end
    end

    -- Objects from an earlier world must never be touched again, so every module starts over.
    local function world_gone()
        for _, m in ipairs(modules) do
            if m.state == "on" then stop(m, "the world changed") end
            if m.state == "refused" then m.state = "off" end
        end
        log.push("world", nil, { state = "changed" })
    end

    local function watch_world()
        local began = os.clock()
        local now_look = engine.look()
        account("core", os.clock() - began)
        local now_id = now_look and now_look.id
        -- A new world can sit where the old one was, but its clock starts again.
        if world_id and (now_id ~= world_id or now_look.age < world_age - 1) then
            look = now_look
            world_gone()
        end
        world_id, world_age, look = now_id, now_look and now_look.age or 0, now_look
    end

    local function run_turn()
        local now = os.clock()
        local waited = now - asked_at
        delays.n, delays.sum = delays.n + 1, delays.sum + waited
        if waited > delays.max then delays.max = waited end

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
                known_game = known_game,
            })
        end
        if look and look.age >= SETTLE_SECONDS then
            apply()
            step_modules(now)
        else
            -- Loading. Modules that are switched off can still be stopped.
            for _, m in ipairs(modules) do
                if m.state == "on" and not config.on[m.def.id] then stop(m, "switched off in settings.txt") end
            end
        end
        if now >= next_cost then
            next_cost = now + COST_SECONDS
            for _, m in ipairs(modules) do report_cost(m.def.id) end
            report_cost("core")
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
        local ok, problem = pcall(run_turn)
        if ok then core_errors = 0 else pcall(core_error, problem) end
        in_turn, cooling = false, true
        busy = false -- last: this hands the Lua memory back to the async thread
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
        for _, problem in ipairs(config.problems) do log.push("setting", nil, problem) end
        dirty = true
    end

    -- Is there anything for the game thread to do?
    local function due(now)
        if not started then return now >= next_world_check end
        local waiting = false
        for _, m in ipairs(modules) do
            local want = config.on[m.def.id]
            if m.state == "on" then
                if now >= m.next_due or dirty then return true end
                waiting = true
            elseif want and m.state ~= "failed" then
                if dirty then return true end
                waiting = true
            end
        end
        dirty = false
        return waiting and now >= next_world_check
    end

    local function poll()
        if busy then return end
        if cooling then
            cooling = false
            return
        end
        log.flush()
        local now = os.clock()
        if now - settings_at >= SETTINGS_SECONDS then read_settings(now) end
        if not gave_up and due(now) then
            busy, asked_at = true, now
            if not pcall(ExecuteInGameThread, turn) then busy = false end
        end
    end

    read_settings(booted)
    LoopAsync(POLL_MS, function()
        local ok, problem = pcall(poll)
        if not ok then print("[PalkitRuntime] " .. tostring(problem) .. "\n") end
        return false
    end)

    -- UE4SS 3.0.1 has no "unloading" callback. If it closes this Lua state, this still runs.
    PalkitRuntimeSentinel = setmetatable({}, { __gc = function()
        log.push("stop")
        pcall(log.flush)
    end })
    print("[PalkitRuntime] " .. core.RUNTIME .. " loaded; settings.txt and events.jsonl are in " .. folder .. "\n")
end

return core
