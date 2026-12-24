-- Decides how often the engine tidies its memory (garbage collection). Pure: no engine calls and
-- no clock of its own, so it can be tried with made-up situations (tests/test_runtime_mod.py).
--
-- Measured on the Linux dedicated server with no players (docs/server-performance.md, 5a): a longer
-- interval means fewer pauses and less stopped time in total, but each pause was longer (+14 ms and
-- +48 ms at 120 s against 30 s). So the interval is only raised moderately, never set below the
-- game's own, and it returns to the game's own when memory may be short, when much of the map is
-- loading, or when nobody would notice a pause.
--
-- states: active, idle, loading, recovery, pressure, transition
local policy = {}

local DWELL = 30        -- s: after a change, a longer interval must wait this long; shorter is at once
local LOADING = 6       -- s: new map areas are counted over this long
local TRANSITION = 60   -- s of the game's own interval after another world appears
local FRESH = 120       -- s: an older memory measurement counts as unknown
local AHEAD = 60        -- s: nor may its time lie further in the future than this

function policy.new()
    return { levels = {}, calm_until = -math.huge }
end

-- normal, elevated, high, critical or unknown; nil when nothing measures memory at all.
function policy.pressure(value, measured_at, unix)
    if value == nil then return nil end
    if value == "unknown" or measured_at == nil then return "unknown" end
    local age = unix - measured_at
    if age > FRESH or age < -AHEAD then return "unknown" end
    return value
end

-- input: now (s), unix (s), world, players (count or nil), levels (count or nil), game (the game's
--        own interval), pressure, pressure_at
-- opts:  busy (s), calm_seconds, load_levels, always
-- returns seconds (the interval to have now), state, why
function policy.step(state, input, opts)
    local now = input.now
    if state.world ~= nil and (state.world ~= input.world or now < state.last) then
        state.levels, state.calm_until = {}, -math.huge
        state.transition_until = now + TRANSITION
    end
    state.world, state.last = input.world, now

    if input.levels then
        local seen = state.levels
        seen[#seen + 1] = { now, input.levels }
        while seen[1][1] < now - LOADING do table.remove(seen, 1) end
        local least = input.levels
        for _, entry in ipairs(seen) do least = math.min(least, entry[2]) end
        if input.levels - least >= opts.load_levels then
            state.levels = { { now, input.levels } }
            state.calm_until, state.calm_why = now + opts.calm_seconds, "many map areas just loaded"
        end
    end

    local pressure = policy.pressure(input.pressure, input.pressure_at, input.unix)
    if pressure == "high" or pressure == "critical" then
        state.calm_until, state.calm_why = now + opts.calm_seconds, "memory was short a moment ago"
    end

    local game = input.game
    local want, name, why = game, "idle", "no players connected"
    if state.transition_until and now < state.transition_until then
        name, why = "transition", "another world appeared"
    elseif pressure == "high" or pressure == "critical" then
        name, why = "pressure", "memory is short (" .. pressure .. ")"
    elseif pressure == "unknown" then
        name, why = "pressure", "no fresh memory measurement"
    elseif input.players == nil then
        why = "the players cannot be counted"
    elseif input.players > 0 or opts.always then
        if now < state.calm_until then
            name = state.calm_why == "many map areas just loaded" and "loading" or "recovery"
            why = state.calm_why
        else
            -- Never shorten what the player or the game already chose.
            want, name = math.max(opts.busy, game), "active"
            why = input.players > 0 and "players connected" or "switched on for an empty world too"
            if pressure == "elevated" then
                want, why = math.floor((game + want) / 2 + 0.5), why .. ", memory is getting full"
            end
        end
    end

    local current = state.current or game
    if want > current + 0.001 and state.changed_at and now - state.changed_at < DWELL then
        want = current
    end
    if math.abs(want - current) > 0.001 then state.changed_at = now end
    state.current = want
    return want, name, why
end

return policy
