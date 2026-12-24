-- A small stand-in for UE4SS 3.0.1 and the game, for tests/test_runtime_mod.py.
-- Usage: lua fake_ue4ss.lua <Scripts folder of the mod> <scenario.lua>
-- It fails the way the real one does: using a destroyed object raises something that is not a
-- text, a missing property is an invalid object, and a reference to a destroyed object reads as
-- invalid.
local scripts, scenario = arg[1], arg[2]

local now = 1000.0
os.clock = function() return now end
os.time = function() return 1700000000 + math.floor(now) end

local game = {
    side = "server", players = {}, begun = true, frames_per_second = 60,
    cvars = {
        ["gc.TimeBetweenPurgingPendingKillObjects"] = 30.0,
        ["s.LevelStreamingActorsUpdateTimeLimit"] = 5.0,
        ["s.PriorityAsyncLoadingExtraTime"] = 15.0,
        ["s.AsyncLoadingTimeLimit"] = 5.0,
        ["wp.Runtime.MaxLoadingStreamingCells"] = 4.0,
    },
    ignored = {}, -- console variables that refuse to change
    commands = {}, walks = 0, turns = 0, objects = {},
}

local thrown = setmetatable({}, { __call = function() end }) -- UE4SS errors are often not texts
local function broken() error(thrown) end

local invalid = setmetatable({}, { __index = function(_, key)
    if key == "IsValid" then return function() return false end end
    broken()
end })

local address = 4096
local function object(fields)
    address = address + 16
    fields.address, fields.alive = address, true
    return setmetatable({}, { __index = function(_, key)
        if key == "fields" then return fields end
        -- Even IsValid: the mod must not ask an object from an earlier turn that may be gone.
        if not fields.alive then broken() end
        if key == "IsValid" then return function() return true end end
        if key == "GetAddress" then return function() return fields.address end end
        local found = fields[key]
        if found == nil then return invalid end
        -- The engine clears a reference to an object that was destroyed.
        if type(found) == "table" and getmetatable(found) and found.fields and not found.fields.alive then
            return invalid
        end
        return found
    end })
end

local function array(count)
    return object({ GetArrayNum = function() return type(count) == "function" and count() or count end })
end

local function name(text) return { ToString = function() return text end } end

local world, state
local function new_world()
    local born, levels = now, 84
    world = object({ born = born })
    world.fields.levels = levels
    world.fields.Levels = array(function() return world.fields.levels end)
    world.fields.StreamingLevels = array(83)
    state = object({
        HasBegunPlay = function() return game.begun end,
        PlayerArray = array(function() return #game.players end),
        GetServerFrameTime = function() return 16.7 end,
        BaseCampCount = -1, ServerBaseCampMonsterCount = -1, ServerWildMonsterCount = -1,
    })
end

local system = object({
    IsDedicatedServer = function() return game.side == "server" end,
    IsServer = function() return game.side ~= "client" end,
    GetFrameCount = function() return math.floor((now - 1000) * game.frames_per_second) end,
    GetConsoleVariableFloatValue = function(_, key) return game.cvars[key] or 0.0 end,
    ExecuteConsoleCommand = function(_, context, command)
        assert(context:IsValid())
        game.commands[#game.commands + 1] = command
        local key, value = command:match("^(%S+) (%S+)$")
        if game.cvars[key] and not game.ignored[key] then game.cvars[key] = tonumber(value) + 0.0 end
    end,
})

local statics = object({
    GetGameState = function() return state or invalid end,
    GetRealTimeSeconds = function(_, of) return now - of.fields.born end,
    GetWorldDeltaSeconds = function() return 1 / game.frames_per_second end,
    GetNumPlayerControllers = function() return #game.players end,
    GetPlayerController = function(_, _, i) return game.players[i + 1] and game.players[i + 1].controller or invalid end,
})

local instance = object({ GetWorld = function()
    if game.asked_at then game.started_after, game.asked_at = now - game.asked_at, nil end
    return world or invalid
end })

-- A player: player.at = {x, y, z} in cm can be changed by the scenario.
function game.player(x)
    local player = { at = { x or 0, 0, 0 } }
    local pawn = object({ K2_GetActorLocation = function()
        return { X = player.at[1], Y = player.at[2], Z = player.at[3] }
    end })
    player.controller = object({ K2_GetPawn = function() return pawn end })
    game.players[#game.players + 1] = player
    return player
end

local function add(class, item)
    local list = game.objects[class] or {}
    list[#list + 1] = item
    game.objects[class] = list
end

-- Streaming sources: kind "FarMountain" on a Pal Box is the one far-sources may touch. The source
-- is a named property of its owner, and a Pal Box is listed under its class.
function game.source(kind, owner_class, options)
    options = options or {}
    local owner = object({})
    local source = object({})
    local fields = source.fields
    fields.on = true
    owner.fields["WorldPartitionStreamingSource_" .. kind] = source
    if owner_class:find("PalBox", 1, true) then add("PalBuildObjectBaseCampPoint", owner) end
    fields.IsStreamingSourceEnabled = function() return fields.on end
    fields.DisableStreamingSource = function()
        if options.cannot_disable then broken() end
        fields.on = false
    end
    fields.EnableStreamingSource = function()
        if options.cannot_enable then broken() end
        fields.on = true
    end
    add("WorldPartitionStreamingSourceComponent", source)
    return source, owner
end

function game.thing(fields) return object(fields) end

local queue, loop = {}, nil
function StaticFindObject(path)
    if game.find_returns_nil then return nil end
    if game.find_returns_invalid then return invalid end
    if path == "/Script/Engine.Default__KismetSystemLibrary" then return system end
    if path == "/Script/Engine.Default__GameplayStatics" then return statics end
    return invalid
end
function FindFirstOf() error("FindFirstOf walks every object: use engine.lua") end
function FindAllOf() error("FindAllOf walks every object: use engine.objects") end
-- Every call here counts as one walk over the game's objects.
function FindObjects(count, class, object_name, required, banned, exact)
    assert(object_name == nil and required == 0 and banned == 0x10, "class default objects must be left out")
    game.walks = game.walks + 1
    local live = {}
    if class == "BP_PalGameInstance_C" and exact then live[1] = instance end
    for _, item in ipairs(game.objects[class] or {}) do
        if item.fields.alive and (count == 0 or #live < count) then live[#live + 1] = item end
    end
    return live
end
-- Two loops at once would mean two threads in the mod's Lua memory.
function LoopAsync(_, fn)
    if loop then io.stderr:write("CRASH: a second async loop was started\n") os.exit(3) end
    loop = fn
end
function game.looping() return loop ~= nil end
-- game.overlap: the worst case of UE4SS 3.0.1, a turn that runs before the async side has left.
-- While a turn runs there must be no async loop, except in the worst case below.
function ExecuteInGameThread(fn)
    game.asked_at = now
    if not game.overlap then queue[#queue + 1] = fn return end
    local plain, ending = os.clock, loop
    os.clock = function() now = now + 0.001 return now end
    game.turns = game.turns + 1
    loop = nil -- the callback that is asking has not returned yet, but it is about to
    fn()
    os.clock = plain
    game.restarted = loop -- the turn's new loop outlives the old callback's "true"
end
function RegisterHook() error("the runtime must not register hooks") end
RegisterKeyBind, NotifyOnNewObject, RegisterLoadMapPreHook = RegisterHook, RegisterHook, RegisterHook
local shared = {}
ModRef = {
    -- UE4SS deletes the old value as the new value's type: a change of type crashes the game.
    SetSharedVariable = function(_, key, value)
        if shared[key] ~= nil and value ~= nil and math.type(shared[key]) ~= math.type(value)
            or shared[key] ~= nil and value ~= nil and type(shared[key]) ~= type(value) then
            io.stderr:write("CRASH: shared variable " .. key .. " changed type\n")
            os.exit(3)
        end
        shared[key] = value
    end,
    GetSharedVariable = function(_, key) return shared[key] end,
}

-- Controls for scenarios ---------------------------------------------------------------
local folder = scripts:match("^(.*)/[Ss]cripts$")

function game.settings(text)
    local file = assert(io.open(folder .. "/settings.txt", "wb"))
    file:write(text)
    file:close()
end

function game.no_settings() os.remove(folder .. "/settings.txt") end

function game.start()
    new_world()
    dofile(scripts .. "/main.lua")
end

-- One beat: the async loop, then the game thread runs what was asked (unless stalled).
function game.beat()
    now = now + 0.5
    if loop then
        local running = loop
        if running() then
            if game.restarted then loop, game.restarted = game.restarted, nil
            else loop = nil end
        end
    end
    if not game.stalled then
        while #queue > 0 do
            game.turns = game.turns + 1
            if loop then io.stderr:write("CRASH: an async loop is alive during a turn\n") os.exit(3) end
            table.remove(queue, 1)()
        end
    end
end

function game.run(seconds)
    for _ = 1, math.floor(seconds * 2 + 0.5) do game.beat() end
end

function game.queued() return #queue end
function game.world() return world end
function game.pass(seconds) now = now + seconds end

-- Travel to another map: everything from the old world is destroyed.
function game.travel(loading_seconds)
    world.fields.alive, state.fields.alive = false, false
    for _, list in pairs(game.objects) do
        for _, item in ipairs(list) do item.fields.alive = false end
    end
    game.objects = {}
    world, state = nil, nil
    game.run(loading_seconds or 5)
    new_world()
end

function game.result(label, value) print("RESULT " .. label .. " " .. tostring(value)) end

function game.on_states()
    local text = ""
    for _, source in ipairs(game.objects.WorldPartitionStreamingSourceComponent or {}) do
        text = text .. (source.fields.alive and (source.fields.on and "1" or "0") or "x")
    end
    return text
end

_G.game = game
dofile(scenario)
