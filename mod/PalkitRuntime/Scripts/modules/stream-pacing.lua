-- Gives map loading less time per frame while playing normally, and the usual (or more) time
-- for a short while after a player is moved very far at once (teleport, fast travel, respawn),
-- so that the burst of loading stays short. No effect on a player's game has been measured.
local ACTORS = "s.LevelStreamingActorsUpdateTimeLimit"
local PRIORITY = "s.PriorityAsyncLoadingExtraTime"
local MAX_PLAYERS = 64

local pacing = {
    id = "stream-pacing",
    kind = "optimization",
    sides = { client = true, listen = true, server = true },
    budget = 1,
    interval = 1,
    options = {
        ["actor-ms"] = { type = "number", default = 3, min = 1, max = 15 },
        ["priority-ms"] = { type = "number", default = 5, min = 1, max = 40 },
        ["burst-actor-ms"] = { type = "number", default = 5, min = 1, max = 20 },
        ["burst-priority-ms"] = { type = "number", default = 15, min = 1, max = 60 },
        ["jump-meters"] = { type = "number", default = 150, min = 30, max = 5000 },
        ["burst-seconds"] = { type = "number", default = 20, min = 5, max = 120 },
        when = { type = "choice", default = "players", choices = { "players", "always" } },
    },
}

function pacing.start(ctx)
    ctx.at("reading the streaming budgets")
    local actors, priority = ctx.original(ACTORS), ctx.original(PRIORITY)
    if actors <= 0 or priority <= 0 then return false, "the streaming budgets cannot be read" end
    ctx.state = { places = {}, burst_until = 0, mode = "game", game = { actors, priority } }
end

-- Where each player is now: player controller address -> position (in cm).
local function places(ctx)
    local statics, now = ctx.engine.statics(), {}
    local count = math.min(statics:GetNumPlayerControllers(ctx.world), MAX_PLAYERS)
    for i = 0, count - 1 do
        local controller = statics:GetPlayerController(ctx.world, i)
        if ctx.engine.valid(controller) then
            local pawn = controller:K2_GetPawn()
            if ctx.engine.valid(pawn) then
                local at = pawn:K2_GetActorLocation()
                now[controller:GetAddress()] = { at.X, at.Y, at.Z, ctx.now }
            end
        end
    end
    return now
end

function pacing.step(ctx)
    local state, opts = ctx.state, ctx.opts
    ctx.at("reading player positions")
    local now, players = places(ctx), 0
    local limit = opts["jump-meters"] * 100
    for key, at in pairs(now) do
        players = players + 1
        local was = state.places[key]
        if was then
            local dx, dy, dz = at[1] - was[1], at[2] - was[2], at[3] - was[3]
            local moved = math.sqrt(dx * dx + dy * dy + dz * dz)
            -- Also faster than that many metres a second, so a late turn is not a teleport.
            if moved >= limit and moved >= limit * (at[4] - was[4]) then
                state.burst_until = ctx.now + opts["burst-seconds"]
                ctx.action("teleport-seen", math.floor(moved / 100), "a player moved this many metres at once")
            end
        end
    end
    state.places = now

    local mode, want = "game", state.game
    if players > 0 or opts.when == "always" then
        if ctx.now < state.burst_until then
            mode, want = "burst", { opts["burst-actor-ms"], opts["burst-priority-ms"] }
        else
            mode, want = "normal", { opts["actor-ms"], opts["priority-ms"] }
        end
    end
    if mode ~= state.mode then
        ctx.at("setting the streaming budgets")
        ctx.set_cvar(ACTORS, want[1])
        ctx.set_cvar(PRIORITY, want[2])
        state.mode = mode
        ctx.emit("action", { what = "stream-budget", count = players, why = mode,
                             actor_ms = want[1], priority_ms = want[2] })
    end
end

function pacing.stop(ctx)
    ctx.state = {} -- the runtime puts the budgets back
end

return pacing
