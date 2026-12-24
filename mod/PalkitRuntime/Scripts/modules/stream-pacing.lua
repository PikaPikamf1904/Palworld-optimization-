-- Map loading gets less time per frame in normal play, more while somebody travels fast, and the
-- most for a while after a jump (teleport, fast travel, respawn) or a burst of loading.
-- The decision is in stream-policy.lua; this file only reads the game and sets the two values.
-- It reads positions and never touches movement, collision or the world.
-- No effect on a player's game has been measured.
local ACTORS = "s.LevelStreamingActorsUpdateTimeLimit"
local PRIORITY = "s.PriorityAsyncLoadingExtraTime"
local MAX_PLAYERS = 64

local pacing = {
    id = "stream-pacing",
    kind = "optimization",
    sides = { client = true, listen = true, server = true },
    budget = 1,
    interval = 1,
    live_options = true,
    options = {
        ["actor-ms"] = { type = "number", default = 3, min = 1, max = 15 },
        ["priority-ms"] = { type = "number", default = 5, min = 1, max = 40 },
        ["burst-actor-ms"] = { type = "number", default = 5, min = 1, max = 20 },
        ["burst-priority-ms"] = { type = "number", default = 15, min = 1, max = 60 },
        ["jump-meters"] = { type = "number", default = 150, min = 30, max = 5000 },
        ["burst-seconds"] = { type = "number", default = 20, min = 5, max = 120 },
        ["fast-speed"] = { type = "number", default = 14, min = 5, max = 100 },
        ["load-levels"] = { type = "number", default = 20, min = 5, max = 1000 },
        when = { type = "choice", default = "players", choices = { "players", "always" } },
    },
}

function pacing.start(ctx)
    ctx.at("reading the streaming budgets")
    local actors, priority = ctx.original(ACTORS), ctx.original(PRIORITY)
    if actors <= 0 or priority <= 0 then return false, "the streaming budgets cannot be read" end
    local policy = ctx.load("stream-policy")
    ctx.state = { policy = policy, memory = policy.new(), game = { actor = actors, priority = priority },
                  actors = actors, priority = priority }
end

-- Each player: the controller's address, and the address and position (cm) of its character.
local function players(ctx)
    local statics, found = ctx.engine.statics(), {}
    local count = math.min(statics:GetNumPlayerControllers(ctx.world), MAX_PLAYERS)
    for i = 0, count - 1 do
        local controller = statics:GetPlayerController(ctx.world, i)
        if ctx.engine.valid(controller) then
            local player = { key = controller:GetAddress() }
            local pawn = controller:K2_GetPawn()
            if ctx.engine.valid(pawn) then
                local at = pawn:K2_GetActorLocation()
                player.pawn, player.at = pawn:GetAddress(), { at.X, at.Y, at.Z }
            end
            found[#found + 1] = player
        end
    end
    return found
end

function pacing.step(ctx)
    local state, opts = ctx.state, ctx.opts
    ctx.at("reading player positions")
    local input = { now = ctx.now, world = ctx.world_id, players = players(ctx), game = state.game,
                    levels = ctx.world.Levels:GetArrayNum() }
    local out = state.policy.step(state.memory, input, {
        actor = opts["actor-ms"], priority = opts["priority-ms"],
        burst_actor = opts["burst-actor-ms"], burst_priority = opts["burst-priority-ms"],
        jump_meters = opts["jump-meters"], burst_seconds = opts["burst-seconds"],
        fast_speed = opts["fast-speed"], load_levels = opts["load-levels"], always = opts.when == "always",
    })
    for _, metres in ipairs(out.jumps) do
        ctx.action("teleport-seen", metres, "a player moved this many metres at once")
    end

    local actors, priority = out.actor or state.game.actor, out.priority or state.game.priority
    if math.abs(actors - state.actors) > 0.001 or math.abs(priority - state.priority) > 0.001 then
        ctx.at("setting the streaming budgets")
        ctx.set_cvar(ACTORS, actors)
        ctx.set_cvar(PRIORITY, priority)
        state.actors, state.priority = actors, priority
        ctx.emit("action", { what = "stream-budget", count = #input.players, why = out.mode,
                             reason_text = out.why, speed_m_s = out.speed,
                             actor_ms = actors, priority_ms = priority })
    end
end

function pacing.stop(ctx)
    ctx.state = {} -- the runtime puts the budgets back
end

return pacing
