-- events.jsonl: one JSON object per line, in plain ASCII, never more than two files of 1 MB.
-- push() only queues text in memory; flush() writes it, and is called off the game thread.
local events = {}

events.LIMIT = 1024 * 1024
local QUEUE = 500

local function quote(text)
    text = text:sub(1, 300)
    local out = {}
    local function add(code)
        if code == 34 then out[#out + 1] = '\\"'
        elseif code == 92 then out[#out + 1] = "\\\\"
        elseif code >= 32 and code < 127 then out[#out + 1] = string.char(code)
        elseif code < 0x10000 then out[#out + 1] = string.format("\\u%04x", code)
        else
            code = code - 0x10000
            out[#out + 1] = string.format("\\u%04x\\u%04x", 0xD800 + (code >> 10), 0xDC00 + (code & 0x3FF))
        end
    end
    if utf8.len(text) then
        for _, code in utf8.codes(text) do add(code) end
    else
        for i = 1, #text do
            local byte = text:byte(i)
            add(byte < 127 and byte or 63) -- not UTF-8: show '?'
        end
    end
    return '"' .. table.concat(out) .. '"'
end

local function value(item)
    if type(item) == "number" then
        if item ~= item or item == math.huge or item == -math.huge then return "null" end
        if math.type(item) == "integer" then return string.format("%d", item) end
        return (string.format("%.3f", item):gsub("0+$", ""):gsub("%.$", ""))
    end
    if type(item) == "boolean" then return tostring(item) end
    return quote(tostring(item))
end

function events.new(folder)
    local log = {
        path = folder .. "/events.jsonl",
        old = folder .. "/events.old.jsonl",
        queue = {},
        dropped = 0,
        booted = os.clock(),
    }

    local function line(name, mod, fields)
        local parts = {
            '"t":' .. string.format("%d", os.time()),
            '"up":' .. string.format("%.3f", os.clock() - log.booted),
            '"ev":' .. quote(name),
        }
        if mod then parts[#parts + 1] = '"mod":' .. quote(mod) end
        local keys = {}
        for key in pairs(fields or {}) do keys[#keys + 1] = key end
        table.sort(keys)
        for _, key in ipairs(keys) do parts[#parts + 1] = quote(key) .. ":" .. value(fields[key]) end
        return "{" .. table.concat(parts, ",") .. "}\n"
    end

    function log.push(name, mod, fields)
        if #log.queue >= QUEUE then
            log.dropped = log.dropped + 1
            return
        end
        log.queue[#log.queue + 1] = { name = name, text = line(name, mod, fields) }
    end

    local function open()
        local file = io.open(log.path, "ab")
        if not file then return nil end
        return file, file:seek("end")
    end

    function log.flush()
        if #log.queue == 0 then return end
        local queue = log.queue
        log.queue = {}
        if log.dropped > 0 then
            queue[#queue + 1] = { text = line("setting", nil, { name = "events", why = log.dropped .. " events dropped" }) }
            log.dropped = 0
        end
        local file, size = open()
        if not file then return end -- the folder cannot be written; the events are lost, not kept
        for _, item in ipairs(queue) do
            if size + #item.text > events.LIMIT then
                file:close()
                os.remove(log.old)
                if not os.rename(log.path, log.old) then
                    -- Someone holds the file open. Start it again rather than let it grow.
                    local empty = io.open(log.path, "wb")
                    if empty then empty:close() end
                end
                file, size = open()
                if not file then return end
            end
            file:write(item.text)
            size = size + #item.text
            if item.name == "module" or item.name == "start" then print("[PalkitRuntime] " .. item.text) end
        end
        file:close()
    end

    return log
end

return events
