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
-- Three numbers from the header of each tried program. A build must match its size and all three.
engine.GAME_HEADERS = {
    ["PalServer-Win64-Shipping-Cmd.exe"] = { time_stamp = 1797317760, image_size = 154845184, checksum = 148916851 },
    ["PalServer-Win64-Shipping.exe"] = { time_stamp = 1797317760, image_size = 154849280, checksum = 148888181 },
}
-- Looked for only so that their size can be reported. No build of these has been tried.
engine.OTHER_PROGRAMS = { "Palworld-Win64-Shipping.exe" }

-- The header numbers of an open Windows program, or nil. palkit/modules.py reads the same ones.
local function header_of(file)
    file:seek("set", 0)
    local start = file:read(64)
    if not start or #start < 64 or start:sub(1, 2) ~= "MZ" then return nil end
    file:seek("set", (string.unpack("<I4", start, 61)))
    local head = file:read(92)
    if not head or #head < 92 or head:sub(1, 4) ~= "PE\0\0" then return nil end
    local magic = head:sub(25, 26)
    if magic ~= "\11\1" and magic ~= "\11\2" then return nil end
    return {
        time_stamp = (string.unpack("<I4", head, 9)),
        image_size = (string.unpack("<I4", head, 81)),
        checksum = (string.unpack("<I4", head, 89)),
    }
end

-- Size and header numbers of a file, or nil when there is none.
local function program_at(path)
    local file = io.open(path, "rb")
    if not file then return nil end
    local size = file:seek("end")
    local ok, header = pcall(header_of, file)
    file:close()
    return size, ok and header or nil
end

local function tested(name, size, header)
    local want = engine.GAME_HEADERS[name]
    return engine.GAME_FILES[name] == size and want ~= nil and header ~= nil
        and header.time_stamp == want.time_stamp and header.image_size == want.image_size
        and header.checksum == want.checksum
end

-- Looks for the game program above the mod's folder; the nearest folder that has one decides.
-- Returns name, size, whether every program found there is a tested one, and the header numbers
-- of the program named (the first untested one, else the first).
function engine.game_file(folder)
    local names = {}
    for name in pairs(engine.GAME_FILES) do names[#names + 1] = name end
    table.sort(names)
    for _, name in ipairs(engine.OTHER_PROGRAMS) do names[#names + 1] = name end
    local here = folder
    for _ = 1, 8 do
        here = here .. "/.."
        local first, first_size, first_header, known = nil, nil, nil, true
        for _, name in ipairs(names) do
            local size, header = program_at(here .. "/" .. name)
            if not size then size, header = program_at(here .. "/Pal/Binaries/Win64/" .. name) end
            if size then
                local good = tested(name, size, header)
                if not first or (known and not good) then first, first_size, first_header = name, size, header end
                known = known and good
            end
        end
        if first then return first, first_size, known, first_header end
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

local NOT_DEFAULTS = 0x10 -- leave out the class default objects (the templates of a class)

local instance, searched_at
-- The game instance lives as long as the program and is made early, so a search for that exact
-- class ends soon (1.6 ms in a server with 600,000 objects; FindFirstOf took 87 ms there).
-- A failed search walks every object, so it is not repeated for 10 seconds.
function engine.instance()
    if engine.valid(instance) then return instance end
    if searched_at and os.clock() - searched_at < 10 then return nil end
    searched_at = os.clock()
    local found = FindObjects(1, "BP_PalGameInstance_C", nil, 0, NOT_DEFAULTS, true)
    instance = found and found[1]
    if not engine.valid(instance) then
        found = FindObjects(1, "GameInstance", nil, 0, NOT_DEFAULTS, false)
        instance = found and found[1]
    end
    return engine.valid(instance) and instance or nil
end

-- Every object of a class or of a class made from it. This walks every object in the game once, so
-- it is the one slow call here: 45 to 55 ms with 600,000 objects (FindAllOf took 100 to 185 ms).
-- UE4SS 3.0.1 offers no list of the objects of one class that does not crash (GetAllActorsOfClass
-- takes the server down), so call this rarely.
function engine.objects(class)
    return FindObjects(0, class, nil, 0, NOT_DEFAULTS, false) or {}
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
