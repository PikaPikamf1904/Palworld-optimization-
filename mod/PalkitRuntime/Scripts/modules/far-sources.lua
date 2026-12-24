-- Dedicated server. Every base's Pal Box asks the server to keep distant-scenery map cells
-- loaded. This switches that one request off with the engine's own DisableStreamingSource(),
-- and switches the same ones on again when the module stops. Nothing is saved.
-- What a player sees near a base with this on has NOT been checked.

-- Finding the Pal Boxes walks every object in the game, which itself stops the game thread for
-- tens of milliseconds on a large world. So it is done only when the world is this old (seconds),
-- and once more when the module stops. Bases built later are picked up when the module is next
-- started.
local SCAN_AGES = { 30, 60, 120, 300 }
local BASES = "PalBuildObjectBaseCampPoint" -- the Pal Box's class, and only its
local SOURCE = "WorldPartitionStreamingSource_FarMountain" -- the Pal Box's own name for it

-- No object is kept from one turn to the next: the game can destroy one at any time, and even
-- asking an old one whether it is valid may read freed memory. Only addresses are kept, and
-- switching back on searches the live objects again.
local far = {
    id = "far-sources",
    kind = "optimization",
    sides = { server = true },
    budget = 1,
    holds_world = true, -- it changes objects of the current world
    options = {},
}

-- Each base's distant-scenery source, and how many bases could not be read.
local function sources(ctx)
    local found, unread = {}, 0
    for _, box in ipairs(ctx.engine.objects(BASES)) do
        -- One base that cannot be read must not hide the others.
        local ok = pcall(function()
            if not box:IsValid() then return end
            local component = box[SOURCE]
            if ctx.engine.valid(component) then found[#found + 1] = component end
        end)
        if not ok then unread = unread + 1 end
    end
    return found, unread
end

local function switch_off(ctx)
    local state, count = ctx.state, 0
    ctx.at("switching off distant-scenery sources")
    local began = os.clock()
    local found, unread = sources(ctx)
    for _, component in ipairs(found) do
        if component:IsStreamingSourceEnabled() then
            local address = component:GetAddress()
            if not state.changed[address] then
                state.changed[address] = true -- remembered first, so an error cannot leave it off
                state.total = state.total + 1
            end
            component:DisableStreamingSource()
            count = count + 1
        end
    end
    ctx.emit("action", { what = "sources-disabled", count = count, total = state.total,
                         unread = unread > 0 and unread or nil, scan_ms = (os.clock() - began) * 1000 })
end

local function scan_if_due(ctx)
    local state = ctx.state
    if not SCAN_AGES[state.next] or ctx.age < SCAN_AGES[state.next] then return end
    while SCAN_AGES[state.next] and ctx.age >= SCAN_AGES[state.next] do state.next = state.next + 1 end
    switch_off(ctx)
end

function far.start(ctx)
    ctx.state = { changed = {}, total = 0, next = 1 }
    scan_if_due(ctx)
end

far.step = scan_if_due

-- After the last scan there is nothing left to do, so no more turns are asked for.
function far.interval(ctx)
    if SCAN_AGES[ctx.state.next] then return 5 end
    return math.huge
end

function far.stop(ctx)
    local changed, total = ctx.state.changed or {}, ctx.state.total or 0
    ctx.state.changed, ctx.state.total = {}, 0
    if ctx.gone or total == 0 then return end -- they went with their world
    ctx.at("switching distant-scenery sources back on")
    local found, lost = sources(ctx)
    local restored = 0
    for _, component in ipairs(found) do
        -- One component that fails must not stop the others from being switched back on.
        local ok = pcall(function()
            if changed[component:GetAddress()] then
                component:EnableStreamingSource()
                restored = restored + 1
            end
        end)
        if not ok then lost = lost + 1 end
    end
    if restored > 0 then ctx.action("sources-restored", restored) end
    if lost > 0 then error(lost .. " source(s) could not be switched back on; restart the server", 0) end
end

return far
