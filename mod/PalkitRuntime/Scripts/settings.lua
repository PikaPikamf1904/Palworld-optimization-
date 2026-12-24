-- Reads settings.txt: one name=value per line, '#' starts a comment. Anything wrong is
-- reported and ignored; a bad value turns that one module off.
local settings = {}

settings.FORMAT = 1
settings.LIMIT = 16 * 1024
local MAX_PROBLEMS = 32

local function plain(text)
    return (text:sub(1, 64):gsub("[^\32-\126]", "?"))
end

-- modules: id -> { option name -> { type, default, min, max, choices } }
-- Returns { on = {id=true}, options = {id={name=value}}, problems = { {name=, why=} } }.
function settings.parse(text, modules)
    local result = { on = {}, options = {}, problems = {} }
    for id, options in pairs(modules) do
        result.options[id] = {}
        for name, rule in pairs(options) do result.options[id][name] = rule.default end
    end
    local function problem(name, why)
        if #result.problems < MAX_PROBLEMS then
            result.problems[#result.problems + 1] = { name = plain(name), why = why }
        end
    end
    if text == nil then return result end
    if #text > settings.LIMIT then
        problem("settings.txt", "the file is too large; everything is off")
        return result
    end

    local entries, seen = {}, {}
    for line in (text:gsub("^\239\187\191", "") .. "\n"):gmatch("([^\n]*)\n") do
        line = line:gsub("#.*", ""):match("^%s*(.-)%s*$")
        if line ~= "" then
            local name, value = line:match("^([^=]-)%s*=%s*(.*)$")
            if not name or name == "" then
                problem(line, "not a name=value line")
            elseif seen[name] then
                problem(name, "repeated; only the first line counts")
            else
                seen[name] = value
                entries[#entries + 1] = { name, value }
            end
        end
    end
    if seen.format ~= tostring(settings.FORMAT) then
        problem("format", "format=" .. settings.FORMAT .. " is missing or different; everything is off")
        return result
    end

    local wanted, bad = {}, {}
    for _, entry in ipairs(entries) do
        local name, value = entry[1], entry[2]
        local id, option = name:match("^([^.]+)%.(.+)$")
        if name == "format" then
            -- checked above
        elseif modules[name] then
            if value == "on" then
                wanted[name] = true
            elseif value ~= "off" then
                bad[name] = true
                problem(name, "must be on or off; the module is off")
            end
        elseif id and modules[id] and modules[id][option] then
            local rule = modules[id][option]
            if rule.type == "number" then
                local number = value:match("^%-?%d+%.?%d*$") and tonumber(value)
                if number and number >= rule.min and number <= rule.max then
                    result.options[id][option] = number
                else
                    bad[id] = true
                    problem(name, "must be a number from " .. rule.min .. " to " .. rule.max .. "; the module is off")
                end
            else
                local allowed = false
                for _, choice in ipairs(rule.choices) do allowed = allowed or choice == value end
                if allowed then
                    result.options[id][option] = value
                else
                    bad[id] = true
                    problem(name, "must be one of " .. table.concat(rule.choices, ", ") .. "; the module is off")
                end
            end
        else
            problem(name, "unknown name")
        end
    end
    for id in pairs(wanted) do
        if not bad[id] then result.on[id] = true end
    end
    return result
end

-- A short text that changes when one module's options change.
function settings.signature(options)
    local names, parts = {}, {}
    for name in pairs(options) do names[#names + 1] = name end
    table.sort(names)
    for _, name in ipairs(names) do parts[#parts + 1] = name .. "=" .. tostring(options[name]) end
    return table.concat(parts, ";")
end

return settings
