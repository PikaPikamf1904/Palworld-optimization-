-- Garbage collection is the engine's memory tidy-up; each one stops the game thread for a
-- moment (about 70 ms on a large server world). This spaces them out only while somebody would
-- notice the stops, and returns to the game's own interval otherwise, so that tidying happens
-- while nobody is there or while a lot of the map is loading anyway. It never forces one.
--
-- Script code cannot read the game's memory use, so it cannot react to it. The guards are the
-- hard limit on the interval and the return to the game's value when many map areas appear.
local INTERVAL = "gc.TimeBetweenPurgingPendingKillObjects"

local pacing = {
    id = "gc-pacing",
    kind = "optimization",
    sides = { server = true, listen = true },
    budget = 1,
    interval = 5,
    options = {
        ["busy-interval"] = { type = "number", default = 60, min = 30, max = 120 },
        ["calm-seconds"] = { type = "number", default = 120, min = 30, max = 600 },
        ["load-levels"] = { type = "number", default = 20, min = 5, max = 1000 },
        when = { type = "choice", default = "players", choices = { "players", "always" } },
    },
}

function pacing.start(ctx)
    ctx.at("reading the collection interval")
    local shipped = ctx.original(INTERVAL)
    if shipped <= 0 then return false, "the collection interval cannot be read" end
    ctx.state = { shipped = shipped, current = shipped, calm_until = 0,
                  levels = ctx.world.Levels:GetArrayNum() }
end

function pacing.step(ctx)
    local state, opts = ctx.state, ctx.opts
    ctx.at("looking for players and new map areas")
    local players = ctx.game_state.PlayerArray:GetArrayNum()
    local levels = ctx.world.Levels:GetArrayNum()
    if levels - state.levels >= opts["load-levels"] then
        state.calm_until = ctx.now + opts["calm-seconds"]
    end
    state.levels = levels

    local want, why = state.shipped, "no players connected"
    if players > 0 or opts.when == "always" then
        if ctx.now < state.calm_until then
            why = "many map areas just loaded"
        else
            -- Never shorten what the player or the game already chose.
            want, why = math.max(opts["busy-interval"], state.shipped), "players connected"
            if players == 0 then why = "switched on for an empty world too" end
        end
    end
    if math.abs(want - state.current) > 0.001 then
        ctx.at("setting the collection interval")
        ctx.set_cvar(INTERVAL, want)
        state.current = want
        ctx.action("gc-interval", want, why)
    end
end

function pacing.stop(ctx)
    ctx.state = {} -- the runtime puts the interval back
end

return pacing
