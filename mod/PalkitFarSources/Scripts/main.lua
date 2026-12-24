-- PalkitFarSources: EXPERIMENTAL prototype for a Windows DEDICATED SERVER. Off by default.
-- Every base's Pal Box asks the server to keep distant-scenery map cells loaded.
-- This switches that one request off, using the engine's own DisableStreamingSource().
-- Nothing is saved: a restart without this mod is the original game.
-- To switch it off while running, create a file named off.txt next to enabled.txt.
-- What a player sees near a base with this on has NOT been checked.

local TAG = "[palkit-farsources] "
-- v1.1.1.106792. The version text itself cannot be used: UE4SS 3.0.1 hands back garbage for it.
local TESTED_FILES = {
    ["PalServer-Win64-Shipping-Cmd.exe"] = 148882944,
    ["PalServer-Win64-Shipping.exe"] = 148886016,
}
local CHECK_MS = 10000
-- Finding the components walks every object in the game, which can itself cause a stutter. So it
-- is done only a few times while the world loads (30 s, 1, 2 and 5 minutes), then not again.
local SCAN_AT = { [3] = true, [6] = true, [12] = true, [30] = true }

local folder = debug.getinfo(1, "S").source:match("^@(.*)[\\/][Ss]cripts[\\/]") or "."
local changed = {} -- components this mod switched off, and no others
local state = "waiting" -- waiting, on, off, refused

local function log(text) print(TAG .. text .. "\n") end

local function wanted_off()
    local file = io.open(folder .. "/off.txt", "r")
    if file then file:close() end
    return file ~= nil
end

-- True if every server program found has the size of the tested one. UE4SS keeps Mods next to it, or one folder deeper.
local function tested_build()
    local found = 0
    for name, size in pairs(TESTED_FILES) do
        for _, up in ipairs({ "/../../", "/../../../" }) do
            local file = io.open(folder .. up .. name, "rb")
            if file then
                found = found + 1
                local same = file:seek("end") == size
                file:close()
                if not same then return false end
            end
        end
    end
    return found > 0
end

local function compatible(world)
    local system = StaticFindObject("/Script/Engine.Default__KismetSystemLibrary")
    if not (system and system:IsValid()) then return false, "engine objects not found" end
    if not system:IsDedicatedServer(world) then return false, "this is not a dedicated server" end
    if not tested_build() then return false, "untested game version" end
    return true, "v1.1.1.106792"
end

local function far_source(component)
    if not component:IsValid() then return false end
    if not component:GetFName():ToString():find("FarMountain", 1, true) then return false end
    local owner = component:GetOuter()
    return owner:IsValid() and owner:GetClass():GetFName():ToString():find("PalBox", 1, true) ~= nil
end

local function switch_off()
    local count = 0
    for _, component in ipairs(FindAllOf("WorldPartitionStreamingSourceComponent") or {}) do
        if far_source(component) and component:IsStreamingSourceEnabled() then
            changed[#changed + 1] = component -- remembered first, so an error cannot leave it off
            component:DisableStreamingSource()
            count = count + 1
        end
    end
    return count
end

local function restore()
    local count = 0
    for _, component in ipairs(changed) do
        -- One component that fails must not stop the others from being switched back on.
        local ok = pcall(function()
            if component:IsValid() then
                component:EnableStreamingSource()
                count = count + 1
            end
        end)
        if not ok then log("one source could not be restored; restart the server without this mod") end
    end
    changed = {}
    return count
end

local ticks, scan_now = 0, false

local function apply_on_game_thread()
    local world = FindFirstOf("World")
    if not (world and world:IsValid()) then return end
    if state == "waiting" then
        local ok, detail = compatible(world)
        if not ok then
            state = "refused"
            log("not active: " .. detail)
            return
        end
        state = wanted_off() and "off" or "on"
        log("compatible with " .. detail)
        if state == "off" then log("off.txt is present: nothing changed") end
    end
    if wanted_off() then
        if state == "on" then
            log("switched off: restored " .. restore() .. " source(s)")
            state = "off"
        end
        return
    end
    if state == "off" or scan_now then
        state, scan_now = "on", false
        local count = switch_off()
        log("disabled " .. count .. " distant-scenery source(s); " .. #changed .. " in total")
    end
end

local function safe_apply()
    local ok, problem = pcall(apply_on_game_thread)
    if not ok then
        state = "refused"
        log("error, giving up: " .. tostring(problem))
        pcall(restore)
    end
end

LoopAsync(CHECK_MS, function()
    ticks = ticks + 1
    if SCAN_AT[ticks] then scan_now = true end
    -- The file check runs off the game thread; the game thread is only used when there is work.
    local off = wanted_off()
    if state == "waiting" or (state == "on" and (off or scan_now)) or (state == "off" and not off) then
        ExecuteInGameThread(safe_apply)
    end
    return state == "refused"
end)
log("loaded; first check in " .. CHECK_MS // 1000 .. " s")
