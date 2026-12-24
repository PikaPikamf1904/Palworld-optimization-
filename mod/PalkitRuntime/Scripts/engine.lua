-- The only file that knows how to reach the game. Rules:
--   * call these from the game thread only (except game_file, which only reads files);
--   * never keep an object after the turn that found it, except the two that live as long as
--     the program: the engine's function libraries and the game instance;
--   * never call a function that returns text. UE4SS 3.0.1 hands back garbage for some of
--     them, and reading it can crash the game.
local engine = {}

-- Program file name -> size in bytes of the builds this was tried with. Keep in step with modules.json.
engine.GAME_FILES = {
    ["PalServer-Win64-Shipping-Cmd.exe"] = 148882944,
    ["PalServer-Win64-Shipping.exe"] = 148886016,
}
-- Looked for only so that their size can be reported. No build of these has been tried.
engine.OTHER_PROGRAMS = { "Palworld-Win64-Shipping.exe" }

local function size_of(path)
    local file = io.open(path, "rb")
    if not file then return nil end
    local size = file:seek("end")
    file:close()
    return size
end

-- Looks for the game program above the mod's folder; the nearest folder that has one decides.
-- Returns its name, its size and whether every program found there is a tested one.
function engine.game_file(folder)
    local names = {}
    for name in pairs(engine.GAME_FILES) do names[#names + 1] = name end
    table.sort(names)
    for _, name in ipairs(engine.OTHER_PROGRAMS) do names[#names + 1] = name end
    local here = folder
    for _ = 1, 8 do
        here = here .. "/.."
        local first, first_size, known = nil, nil, true
        for _, name in ipairs(names) do
            local size = size_of(here .. "/" .. name) or size_of(here .. "/Pal/Binaries/Win64/" .. name)
            if size then
                if not first or engine.GAME_FILES[name] ~= size then first, first_size = name, size end
                if engine.GAME_FILES[name] ~= size then known = false end
            end
        end
        if first then return first, first_size, known end
    end
    return "", 0, false
end

function engine.valid(object)
    if object == nil then return false end
    local ok, result = pcall(function() return object:IsValid() end)
    return ok and result == true
end

local found = {} -- path -> default object of a function library; these are never destroyed

local function library(path)
    local object = found[path]
    if not engine.valid(object) then
        object = StaticFindObject(path)
        if not engine.valid(object) then error("the game has no " .. path, 0) end
        found[path] = object
    end
    return object
end

function engine.system() return library("/Script/Engine.Default__KismetSystemLibrary") end
function engine.statics() return library("/Script/Engine.Default__GameplayStatics") end

local instance, searched_at
-- The game instance lives as long as the program. Looking for it walks every object, so a
-- failed search is not repeated for 10 seconds.
function engine.instance()
    if engine.valid(instance) then return instance end
    if searched_at and os.clock() - searched_at < 10 then return nil end
    searched_at = os.clock()
    instance = FindFirstOf("PalGameInstance")
    if not engine.valid(instance) then instance = FindFirstOf("GameInstance") end
    return engine.valid(instance) and instance or nil
end

-- What is running now, or nil while there is no world that has begun play (loading).
function engine.look()
    local game = engine.instance()
    if not game then return nil end
    local world = game:GetWorld()
    if not engine.valid(world) then return nil end
    local statics = engine.statics()
    local state = statics:GetGameState(world)
    if not engine.valid(state) or not state:HasBegunPlay() then return nil end
    local ok, side = pcall(function()
        local system = engine.system()
        if system:IsDedicatedServer(world) then return "server" end
        return system:IsServer(world) and "listen" or "client"
    end)
    return {
        world = world,
        state = state,
        id = tostring(world:GetAddress()),
        side = ok and side or "unknown",
        age = statics:GetRealTimeSeconds(world), -- seconds this world has been running
    }
end

-- 0 also means "there is no such variable".
function engine.cvar(name)
    return engine.system():GetConsoleVariableFloatValue(name)
end

-- Sets a console variable and reads it back. Raises if the game did not take the value.
function engine.set_cvar(name, value)
    local game = engine.instance()
    if not game then error("no game instance to send " .. name .. " to", 0) end
    local text = string.format("%.4f", value):gsub("0+$", ""):gsub("%.$", "")
    engine.system():ExecuteConsoleCommand(game, name .. " " .. text, nil)
    if math.abs(engine.cvar(name) - value) > 0.001 then
        error("the game did not accept " .. name .. " " .. text, 0)
    end
end

return engine
