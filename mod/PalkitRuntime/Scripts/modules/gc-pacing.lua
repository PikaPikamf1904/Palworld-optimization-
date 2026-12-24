-- Garbage collection is the engine's memory tidy-up; each one stops the game thread for a
-- moment (about 70 ms on a large server world). This spaces them out only while somebody would
-- notice the stops and memory is not short, and returns to the game's own interval otherwise.
-- It never forces one. The decision is in gc-policy.lua.
--
-- Script code cannot read the game's memory use. palkit can, and tells this module through the
-- pressure option, with the time it measured it. Without palkit the guards are the hard limit on
-- the interval and the return to the game's value when many map areas appear.
local INTERVAL = "gc.TimeBetweenPurgingPendingKillObjects"

local pacing = {
    id = "gc-pacing",
    kind = "optimization",
    sides = { server = true, listen = true },
    budget = 1,
    interval = 5,
    live_options = true,
    options = {
        ["busy-interval"] = { type = "number", default = 60, min = 30, max = 120 },
        ["calm-seconds"] = { type = "number", default = 120, min = 30, max = 600 },
        ["load-levels"] = { type = "number", default = 20, min = 5, max = 1000 },
        pressure = { type = "choice", choices = { "normal", "elevated", "high", "critical", "unknown" } },
        ["pressure-at"] = { type = "number", min = 0, max = 100000000000 },
        when = { type = "choice", default = "players", choices = { "players", "always" } },
    },
}

function pacing.start(ctx)
    ctx.at("reading the collection interval")
    local shipped = ctx.original(INTERVAL)
    if shipped <= 0 then return false, "the collection interval cannot be read" end
    local policy = ctx.load("gc-policy")
    ctx.state = { policy = policy, memory = policy.new(), shipped = shipped, current = shipped }
end

function pacing.step(ctx)
    local state, opts = ctx.state, ctx.opts
    ctx.at("looking for players and new map areas")
    local seconds, name, why = state.policy.step(state.memory, {
        now = ctx.now, unix = os.time(), world = ctx.world_id, game = state.shipped,
        players = ctx.game_state.PlayerArray:GetArrayNum(), levels = ctx.world.Levels:GetArrayNum(),
        pressure = opts.pressure, pressure_at = opts["pressure-at"],
    }, {
        busy = opts["busy-interval"], calm_seconds = opts["calm-seconds"], load_levels = opts["load-levels"],
        always = opts.when == "always",
    })
    if math.abs(seconds - state.current) > 0.001 then
        ctx.at("setting the collection interval")
        ctx.set_cvar(INTERVAL, seconds)
        state.current = seconds
        ctx.emit("action", { what = "gc-interval", count = seconds, why = why, state = name })
    end
end

function pacing.stop(ctx)
    ctx.state = {} -- the runtime puts the interval back
end

return pacing
