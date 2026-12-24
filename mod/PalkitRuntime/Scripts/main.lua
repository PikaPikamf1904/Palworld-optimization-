-- PalkitRuntime: starting point. Every module is off until settings.txt turns it on.
local source = debug.getinfo(1, "S").source
local scripts = source:match("^@(.*)[\\/]") or "."
local function load(name) return dofile(scripts .. "/" .. name .. ".lua") end

local ok, problem = pcall(function()
    load("core").boot({
        load = load,
        folder = scripts:match("^(.*)[\\/][Ss]cripts$") or (scripts .. "/.."),
    })
end)
if not ok then print("[PalkitRuntime] did not start: " .. tostring(problem) .. "\n") end
