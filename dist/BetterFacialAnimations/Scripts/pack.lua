-- Reader for the baked animation packs in ../data (<language>.bfa), little endian:
--   header  "BFA1", u16 frames per second, u16 curve count, u32 line count, u32 size of the index in bytes
--   curves  curve count x (u8 length, name)
--   index   line count x (u16 length, line key, u32 offset into data, u32 size)
--   data    per line: u16 frames, u8 expression, u8 expression strength (0-255), u8 curve count, then per curve
--           u8 curve number, u16 key count, key count x (u16 frame, u8 value (0-255 = 0.0-1.0))
-- A line key is the voice SoundWave's path under Content, lower case. Curves are stored as sparse keys; the game
-- interpolates linearly between them.

local Pack = {}
Pack.__index = Pack

-- Opens a pack and reads its index. The file stays open: line blocks are read on demand.
function Pack.open(path)
    local file = io.open(path, "rb")
    if not file then return nil end
    local head = file:read(16)
    if not head or #head < 16 or head:sub(1, 4) ~= "BFA1" then
        file:close()
        return nil
    end
    local fps, curve_count, line_count, index_size = string.unpack("<I2I2I4I4", head, 5)

    local self = setmetatable({ file = file, fps = fps, curves = {}, lines = {}, line_count = line_count }, Pack)
    for i = 1, curve_count do
        self.curves[i] = file:read(file:read(1):byte())
    end
    local index, at = file:read(index_size), 1
    for _ = 1, line_count do
        local key, offset, size
        key, offset, size, at = string.unpack("<s2I4I4", index, at)
        self.lines[key] = { offset = offset, size = size }
    end
    self.data_start = file:seek()
    return self
end

-- Returns one line, or nil when it was not baked:
--   { seconds, expression, expression_strength, curves = { { name, keys = { time, value, time, value, ... } } } }
-- with times in seconds from the start of the voice line and values in 0..1.
function Pack:line(key)
    local entry = self.lines[key]
    if not entry then return nil end
    self.file:seek("set", self.data_start + entry.offset)
    local block = self.file:read(entry.size)

    local frames, expression, strength, curve_count, at = string.unpack("<I2BBB", block)
    local line = {
        seconds = frames / self.fps,
        expression = expression,
        expression_strength = strength / 255,
        curves = {},
    }
    for c = 1, curve_count do
        local curve_number, key_count
        curve_number, key_count, at = string.unpack("<BI2", block, at)
        local keys = {}
        for k = 1, key_count do
            local frame, value
            frame, value, at = string.unpack("<I2B", block, at)
            keys[2 * k - 1] = frame / self.fps
            keys[2 * k] = value / 255
        end
        line.curves[c] = { name = self.curves[curve_number + 1], keys = keys }
    end
    return line
end

return Pack
