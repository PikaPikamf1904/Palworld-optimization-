-- Runs the pure decision files of PalkitRuntime on made-up (synthetic) movement and situations.
-- Nothing here comes from the game.
-- Usage: lua traces.lua <Scripts folder of the mod> <trace.lua>
local scripts, trace = arg[1], arg[2]
local stream_policy = dofile(scripts .. "/stream-policy.lua")
local gc_policy = dofile(scripts .. "/gc-policy.lua")

local T = { policy = { stream = stream_policy, gc = gc_policy } }

function T.result(label, value) print("RESULT " .. label .. " " .. tostring(value)) end

-- A stream-pacing run. Positions are in cm, speeds in m/s along the player's heading.
function T.stream(options)
    local run = {
        state = stream_policy.new(), now = 0, world = 1, players = {}, levels = 84,
        game = { actor = 5, priority = 15 },
        opts = { actor = 3, priority = 5, burst_actor = 5, burst_priority = 15, jump_meters = 150,
                 burst_seconds = 20, fast_speed = 14, load_levels = 20, always = false },
        changes = {}, jumps = {}, modes = {}, actor = 5, priority = 15,
    }
    for key, value in pairs(options or {}) do run.opts[key] = value end

    function run.player(key)
        local player = { key = key, pawn = key * 100, x = 0, y = 0, z = 0, speed = 0, heading = 0 }
        run.players[#run.players + 1] = player
        return player
    end

    -- One look at the game, `dt` seconds after the previous one.
    function run.step(dt)
        run.now = run.now + dt
        local list = {}
        for i, p in ipairs(run.players) do
            p.x = p.x + math.cos(p.heading) * p.speed * dt * 100
            p.y = p.y + math.sin(p.heading) * p.speed * dt * 100
            local at = nil
            if not p.unseen then at = { p.x, p.y, p.z } end
            list[i] = { key = p.key, pawn = p.pawn, at = at }
        end
        local out = stream_policy.step(run.state, { now = run.now, world = run.world, players = list,
                                                    levels = run.levels, game = run.game }, run.opts)
        for _, metres in ipairs(out.jumps) do run.jumps[#run.jumps + 1] = metres end
        local actor, priority = out.actor or run.game.actor, out.priority or run.game.priority
        if actor ~= run.actor or priority ~= run.priority then
            run.changes[#run.changes + 1] = { at = run.now, actor = actor, priority = priority }
            run.actor, run.priority = actor, priority
        end
        if run.modes[#run.modes] ~= out.mode then run.modes[#run.modes + 1] = out.mode end
        run.out = out
        return out
    end

    function run.go(seconds, dt)
        dt = dt or 1
        local ends = run.now + seconds
        while run.now < ends - 1e-9 do run.step(dt) end
        return run.out
    end

    -- "mode actor priority" now.
    function run.show() return string.format("%s %g %g", run.out.mode, run.actor, run.priority) end

    function run.history()
        local parts = {}
        for i, c in ipairs(run.changes) do parts[i] = string.format("%g/%g", c.actor, c.priority) end
        return table.concat(parts, " ")
    end

    -- The shortest time between two changes that raised or lowered the budgets.
    function run.closest()
        local least = math.huge
        for i = 2, #run.changes do least = math.min(least, run.changes[i].at - run.changes[i - 1].at) end
        return least
    end

    return run
end

-- A gc-pacing run.
function T.gc(options)
    local run = {
        state = gc_policy.new(), now = 0, unix = 1700000000, world = 1, players = 1, levels = 84, game = 30,
        opts = { busy = 60, calm_seconds = 120, load_levels = 20, always = false },
        current = 30, changes = {},
    }
    for key, value in pairs(options or {}) do run.opts[key] = value end

    function run.step(dt)
        run.now, run.unix = run.now + dt, run.unix + dt
        local seconds, state, why = gc_policy.step(run.state, {
            now = run.now, unix = run.unix, world = run.world, players = run.players, levels = run.levels,
            game = run.game, pressure = run.pressure, pressure_at = run.pressure_at,
        }, run.opts)
        if seconds ~= run.current then
            run.changes[#run.changes + 1] = { at = run.now, seconds = seconds }
            run.current = seconds
        end
        run.name, run.why = state, why
    end

    function run.go(seconds, dt)
        dt = dt or 5
        local ends = run.now + seconds
        while run.now < ends - 1e-9 do run.step(dt) end
    end

    -- Memory measured right now.
    function run.measured(state) run.pressure, run.pressure_at = state, run.unix end

    function run.show() return string.format("%s %g", run.name, run.current) end

    function run.history()
        local parts = {}
        for i, c in ipairs(run.changes) do parts[i] = string.format("%g", c.seconds) end
        return table.concat(parts, " ")
    end

    return run
end

_G.T = T
dofile(trace)
