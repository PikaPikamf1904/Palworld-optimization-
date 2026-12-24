-- Read only: measures what the engine offers to scripts. It changes nothing.
-- Not reachable from a script, so not reported: time spent per thread, per Pal or per function.
local SAMPLE_SECONDS = { low = 30, normal = 10, high = 5 }
local SCAN_SECONDS = 30 -- level high with counts on: count one kind of object this often
local CVARS = {
    { "gc_interval_s", "gc.TimeBetweenPurgingPendingKillObjects" },
    { "actor_budget_ms", "s.LevelStreamingActorsUpdateTimeLimit" },
    { "priority_extra_ms", "s.PriorityAsyncLoadingExtraTime" },
    { "async_load_ms", "s.AsyncLoadingTimeLimit" },
    { "loading_cells_max", "wp.Runtime.MaxLoadingStreamingCells" },
}
-- Numbers the game state keeps itself, so reading them costs next to nothing. It shows -1 where it
-- does not count (seen on a server with nobody connected), and such a number is left out.
local COUNTERS = {
    { "game_base_camps", "BaseCampCount" },
    { "game_base_camp_pals", "ServerBaseCampMonsterCount" },
    { "game_wild_pals", "ServerWildMonsterCount" },
    { "game_nav_invokers", "NavMeshInvokerCount" },
}
local TICK_LIST = 500 -- at most this many objects are asked for their tick interval

-- Average seconds between ticks asked of the first TICK_LIST objects, or of the part of each one
-- named by pick. 0 means every frame.
local function tick_interval(list, pick, method)
    local sum, n = 0, 0
    for i = 1, math.min(#list, TICK_LIST) do
        if list[i]:IsValid() then
            local object = list[i]
            if pick then object = object[pick] end
            if object and object:IsValid() then sum, n = sum + object[method](object), n + 1 end
        end
    end
    if n > 0 then return sum / n end
end

-- Each count walks every object in the game once, which stops the game thread for tens of
-- milliseconds on a large world. That is why counting is switched off unless asked for.
local SCANS = {
    { "streaming_sources", "WorldPartitionStreamingSourceComponent", function(list, out)
        local on = 0
        for _, source in ipairs(list) do
            if source:IsValid() and source:IsStreamingSourceEnabled() then on = on + 1 end
        end
        out.streaming_sources_on = on
    end },
    { "base_camps", "PalBaseCampModel" },
    { "work_items", "PalWorkBase" },
    { "pals", "PalMonsterCharacter", function(list, out)
        out.pal_tick_interval_s = tick_interval(list, nil, "GetActorTickInterval")
        out.pal_movement_tick_interval_s = tick_interval(list, "CharacterMovement", "GetComponentTickInterval")
    end },
    { "map_objects", "PalMapObjectModel" },
}

local profiler = {
    id = "profiler",
    kind = "profiler",
    sides = { client = true, listen = true, server = true },
    budget = 3,
    live_options = true,
    options = {
        level = { type = "choice", default = "low", choices = { "low", "normal", "high" } },
        counts = { type = "choice", default = "off", choices = { "off", "on" } },
    },
}

local function level_of(ctx)
    local level = ctx.opts.level
    if ctx.limited and level == "high" then return "normal" end -- untested build: no more than normal
    return level
end

function profiler.interval(ctx)
    local level = level_of(ctx)
    -- High asks for a turn every second, to sample the game thread's waiting time more often.
    if level == "high" then return 1 end
    return SAMPLE_SECONDS[level]
end

function profiler.start(ctx)
    ctx.state = { sample_at = ctx.now, scan_at = ctx.now + SCAN_SECONDS, scan = 0 }
    ctx.take_delays()
    if ctx.limited and ctx.opts.level == "high" then
        ctx.emit("setting", { name = "profiler.level", why = "untested game version: using normal" })
    end
end

local function scan(ctx)
    local state = ctx.state
    state.scan = state.scan % #SCANS + 1
    local key, class, extra = table.unpack(SCANS[state.scan])
    ctx.at("counting " .. class)
    local began = os.clock()
    local list = ctx.engine.objects(class)
    local out = { level = "high", ["objects_" .. key] = #list }
    if extra then extra(list, out) end
    out.scan_ms = (os.clock() - began) * 1000
    ctx.emit("sample", out)
end

local function sample(ctx, level)
    local engine, state = ctx.engine, ctx.state
    local out = { level = level, world_age_s = ctx.age }

    ctx.at("reading the frame counter")
    local frames = engine.system():GetFrameCount()
    local seconds = engine.statics():GetRealTimeSeconds(ctx.world)
    if state.frames and frames > state.frames and seconds > state.seconds then
        out.ticks = frames - state.frames
        out.window_s = seconds - state.seconds
        out.tick_ms_avg = out.window_s * 1000 / out.ticks
        out.fps_avg = out.ticks / out.window_s
    end
    state.frames, state.seconds = frames, seconds

    ctx.at("counting players")
    out.players = ctx.game_state.PlayerArray:GetArrayNum()

    -- How long this mod waited for its turns on the game thread. It includes waiting for the
    -- next tick, so a few ms is normal; a large value means the game thread was stuck (a hitch).
    local turns, sum, longest = ctx.take_delays()
    if turns > 0 then
        out.sched_turns = turns
        out.sched_delay_ms_avg = sum * 1000 / turns
        out.sched_delay_ms_max = longest * 1000
    end
    out.lua_kb = collectgarbage("count") -- this mod's own script memory, not the game's

    if level ~= "low" then
        ctx.at("reading the loaded map areas")
        out.levels_loaded = ctx.world.Levels:GetArrayNum()
        out.streaming_levels = ctx.world.StreamingLevels:GetArrayNum()
        out.last_tick_ms = engine.statics():GetWorldDeltaSeconds(ctx.world) * 1000
        ctx.at("reading console variables")
        for _, pair in ipairs(CVARS) do out[pair[1]] = engine.cvar(pair[2]) end
        if not ctx.limited then
            ctx.at("reading the game's frame time")
            out.game_frame_ms_smoothed = ctx.game_state:GetServerFrameTime()
            ctx.at("reading the game's own counts")
            for _, pair in ipairs(COUNTERS) do
                local number = ctx.game_state[pair[2]]
                if type(number) == "number" and number >= 0 then out[pair[1]] = number end
            end
        end
    end
    ctx.emit("sample", out)
end

function profiler.step(ctx)
    local level = level_of(ctx)
    local state = ctx.state
    if ctx.now >= state.sample_at then
        state.sample_at = ctx.now + SAMPLE_SECONDS[level] - 0.5
        sample(ctx, level)
    end
    if level == "high" and ctx.opts.counts == "on" and ctx.now >= state.scan_at then
        state.scan_at = ctx.now + SCAN_SECONDS
        scan(ctx)
    end
end

function profiler.stop(ctx)
    ctx.state = {}
end

return profiler
