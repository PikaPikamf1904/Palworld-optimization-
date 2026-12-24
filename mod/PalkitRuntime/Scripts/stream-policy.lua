-- Decides the two map-loading budgets from where the players are. Pure: no engine calls and no
-- clock of its own, so it can be tried with made-up movement (tests/test_runtime_mod.py).
--
-- States
--   idle        nobody is there: the game's own values
--   normal      players move slowly or stand: the smaller "normal" budgets
--   fast        a sustained high speed (mount, flight): between normal and burst, in two steps
--   recovery    after a jump (teleport, fast travel, respawn) or many map areas at once: burst,
--               then down to normal one step at a time
--   transition  another world appeared: the game's own values for a short while
--   unknown     players are there but no position can be read: the game's own values
--
-- The speed limits here and in the options are assumptions about the game, not measurements.
local policy = {}

local GAP = 5          -- two looks further apart than this (s) give no speed
local SHORTEST = 0.2   -- nor do two looks closer together than this
local WINDOW = 6       -- seconds of movement kept for the speed
local SUSTAINED = 3    -- this many intervals are needed before a speed counts
local RISE = 1         -- a faster step must be wanted this long (s)
local FALL = 5         -- and a slower one this long; one step at a time
local EASE = 0.7       -- to fall, the speed must be below this share of the limit that raised it
local JUMP_SPEED = 75  -- m/s: taken to be faster than anything travels in the game
local FORGET = 10      -- seconds without a position after which a player's movement is dropped
local EMPTY = 3        -- seconds without players before the game's own values come back
local TRANSITION = 10  -- seconds of the game's own values after another world appears
local LOADING = 5      -- new map areas are counted over this many seconds

local function finite(n) return type(n) == "number" and n == n and n > -math.huge and n < math.huge end

local function median(moves)
    local values = {}
    for i, move in ipairs(moves) do values[i] = move[2] end
    table.sort(values)
    local n = #values
    return n % 2 == 1 and values[(n + 1) // 2] or (values[n // 2] + values[n // 2 + 1]) / 2
end

function policy.new()
    return { players = {}, levels = {}, step = 0, burst_until = -math.huge }
end

local function reset(state, world)
    for key in pairs(state) do state[key] = nil end
    for key, value in pairs(policy.new()) do state[key] = value end
    state.world = world
end

-- One player's track. Returns the sustained speed in m/s or nil, and the length of a jump or nil.
local function follow(track, player, now, jump_meters)
    local at, jumped = player.at, nil
    if at and finite(at[1]) and finite(at[2]) and finite(at[3]) then
        local take = true
        if track.at then
            local dt = now - track.t
            local dx, dy, dz = at[1] - track.at[1], at[2] - track.at[2], at[3] - track.at[3]
            local moved = math.sqrt(dx * dx + dy * dy + dz * dz) / 100 -- positions are in cm
            local speed = dt > 0 and moved / dt or math.huge
            -- Far away after no position (death, loading screen), or too far too fast.
            if moved >= jump_meters and (track.missed or speed >= math.min(jump_meters, JUMP_SPEED)) then
                jumped, track.moves = moved, {}
            elseif player.pawn ~= track.pawn then
                track.moves = {} -- another character: mounting, or a new one after death
            elseif dt > GAP then
                track.moves = {} -- a late look says nothing about the speed now
            elseif dt < SHORTEST then
                take = false
            else
                track.moves[#track.moves + 1] = { now, speed }
            end
        end
        if take then track.at, track.t, track.pawn, track.missed = { at[1], at[2], at[3] }, now, player.pawn, false end
    elseif track.at then
        track.missed = true
        if now - track.t > FORGET then track.at, track.moves = nil, {} end
    end
    while track.moves[1] and track.moves[1][1] < now - WINDOW do table.remove(track.moves, 1) end
    local speed = nil
    if #track.moves >= SUSTAINED then speed = median(track.moves) end
    return speed, jumped
end

-- True when at least `many` map areas appeared within the last few seconds.
local function loading(state, count, now, many)
    if not count then return false end
    local seen = state.levels
    seen[#seen + 1] = { now, count }
    while seen[1][1] < now - LOADING do table.remove(seen, 1) end
    local least = count
    for _, entry in ipairs(seen) do least = math.min(least, entry[2]) end
    if count - least < many then return false end
    state.levels = { { now, count } }
    return true
end

-- input:  now (s), world (id), players = { {key, pawn, at = {x, y, z} or nil} }, levels (count or
--         nil), game = { actor, priority } (the game's own values)
-- opts:   actor, priority, burst_actor, burst_priority, jump_meters, burst_seconds, fast_speed,
--         load_levels, always (act also when nobody is there)
-- returns mode, why, step (0 to 2), speed, jumps (metres), and actor and priority to have now
--         (both nil: the game's own values)
function policy.step(state, input, opts)
    local now = input.now
    if state.world == nil then
        state.world = input.world
    elseif state.world ~= input.world or now < state.last then
        reset(state, input.world)
        state.transition_until = now + TRANSITION
    end
    state.last = now

    local result = { jumps = {}, speed = 0 }
    local function answer(mode, step, why)
        result.mode, result.why, result.step = mode, why, step or 0
        state.mode = mode
        if step then
            local normal_a = math.min(opts.actor, input.game.actor)
            local normal_p = math.min(opts.priority, input.game.priority)
            local burst_a, burst_p = math.max(opts.burst_actor, normal_a), math.max(opts.burst_priority, normal_p)
            result.actor = normal_a + (burst_a - normal_a) * step / 2
            result.priority = normal_p + (burst_p - normal_p) * step / 2
        end
        return result
    end

    if loading(state, input.levels, now, opts.load_levels) then
        state.burst_until, state.cause = now + opts.burst_seconds, "many map areas just loaded"
    end

    local count, known, seen = 0, false, {}
    for _, player in ipairs(input.players) do
        count = count + 1
        local track = state.players[player.key] or { moves = {} }
        seen[player.key] = track
        local speed, jumped = follow(track, player, now, opts.jump_meters)
        if jumped then
            result.jumps[#result.jumps + 1] = math.floor(jumped)
            state.burst_until, state.cause = now + opts.burst_seconds, "a player was moved far at once"
        end
        if speed and speed > result.speed then result.speed = speed end
        known = known or track.at ~= nil
    end
    state.players = seen

    if state.transition_until and now < state.transition_until then
        state.step = 0
        return answer("transition", nil, "another world appeared")
    end
    if count == 0 and not opts.always then
        state.empty_since = state.empty_since or now
        -- A moment without players changes nothing: the answer stays what it was.
        if state.mode == nil or state.mode == "idle" or now - state.empty_since >= EMPTY then
            state.step, state.burst_until, state.levels = 0, -math.huge, {}
            return answer("idle", nil, "nobody is there")
        end
    else
        state.empty_since = nil
    end
    if count > 0 and not known then
        state.step = 0
        return answer("unknown", nil, "no player position can be read")
    end

    if now < state.burst_until then
        state.step, state.rising, state.falling, state.recovering = 2, nil, nil, true
        return answer("recovery", 2, state.cause)
    end
    local fastest, limit = result.speed, opts.fast_speed
    local wanted = fastest >= 2 * limit and 2 or fastest >= limit and 1 or 0
    local relaxed = fastest >= 2 * limit * EASE and 2 or fastest >= limit * EASE and 1 or 0
    if wanted > state.step then
        state.falling = nil
        state.rising = state.rising or now
        if now - state.rising >= RISE then state.step, state.rising, state.recovering = wanted, nil, false end
    elseif relaxed < state.step then
        state.rising = nil
        state.falling = state.falling or now
        if now - state.falling >= FALL then state.step, state.falling = state.step - 1, now end
    else
        state.rising, state.falling = nil, nil
    end

    if state.step > 0 then
        if state.recovering then return answer("recovery", state.step, "settling after a burst of loading") end
        return answer("fast", state.step, "players are travelling fast")
    end
    state.recovering = false
    return answer("normal", 0, count > 0 and "normal play" or "switched on for an empty world too")
end

return policy
