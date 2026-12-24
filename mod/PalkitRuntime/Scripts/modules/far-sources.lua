-- Dedicated server. Every base's Pal Box asks the server to keep distant-scenery map cells
-- loaded. This switches that one request off with the engine's own DisableStreamingSource(),
-- and switches the same ones on again when the module stops. Nothing is saved.
-- What a player sees near a base with this on has NOT been checked.

-- Finding the components walks every object in the game, which itself stops the game thread
-- for about 0.1 s on a large world. So it is done only when the world is this old (seconds).
-- Bases built later are picked up when the module is next started.
local SCAN_AGES = { 30, 60, 120, 300 }

local far = {
    id = "far-sources",
    kind = "optimization",
    sides = { server = true },
    budget = 1,
    interval = 5,
    options = {},
}

local function far_source(component)
    if not component:IsValid() then return false end
    if not component:GetFName():ToString():find("FarMountain", 1, true) then return false end
    local owner = component:GetOuter()
    return owner:IsValid() and owner:GetClass():GetFName():ToString():find("PalBox", 1, true) ~= nil
end

local function switch_off(ctx)
    local state, count = ctx.state, 0
    ctx.at("switching off distant-scenery sources")
    local began = os.clock()
    for _, component in ipairs(FindAllOf("WorldPartitionStreamingSourceComponent") or {}) do
        if far_source(component) and component:IsStreamingSourceEnabled() then
            state.changed[#state.changed + 1] = component -- remembered first, so an error cannot leave it off
            component:DisableStreamingSource()
            count = count + 1
        end
    end
    ctx.emit("action", { what = "sources-disabled", count = count, total = #state.changed,
                         scan_ms = (os.clock() - began) * 1000 })
end

local function scan_if_due(ctx)
    local state = ctx.state
    if not SCAN_AGES[state.next] or ctx.age < SCAN_AGES[state.next] then return end
    while SCAN_AGES[state.next] and ctx.age >= SCAN_AGES[state.next] do state.next = state.next + 1 end
    switch_off(ctx)
end

function far.start(ctx)
    ctx.state = { changed = {}, next = 1 }
    scan_if_due(ctx)
end

far.step = scan_if_due

function far.stop(ctx)
    local restored, lost = 0, 0
    for _, component in ipairs(ctx.state.changed or {}) do
        -- One component that fails must not stop the others from being switched back on.
        local ok = pcall(function()
            if component:IsValid() then -- gone with its world otherwise
                component:EnableStreamingSource()
                restored = restored + 1
            end
        end)
        if not ok then lost = lost + 1 end
    end
    ctx.state.changed = {}
    if restored > 0 then ctx.action("sources-restored", restored) end
    if lost > 0 then error(lost .. " source(s) could not be switched back on; restart the server", 0) end
end

return far
