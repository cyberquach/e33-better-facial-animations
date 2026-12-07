-- Checks the shipped packs through the shipped reader against values recomputed from the bake (expected.py).
--   lua5.4 test_pack.lua <mod folder> <expected file>
local mod, expected_path = arg[1], arg[2]
package.path = mod .. "/Scripts/?.lua;" .. package.path
local Pack = require("pack")

local packs = { en = assert(Pack.open(mod .. "/data/en.bfa")), ["fr-FR"] = assert(Pack.open(mod .. "/data/fr-FR.bfa")) }

-- Value of a thinned curve at a time, as the game evaluates it: linear between keys, held outside them.
local function sample(keys, time)
    if time <= keys[1] then return keys[2] end
    for k = 3, #keys, 2 do
        if time <= keys[k] then
            local t0, v0, t1, v1 = keys[k - 2], keys[k - 1], keys[k], keys[k + 1]
            return v0 + (v1 - v0) * (time - t0) / (t1 - t0)
        end
    end
    return keys[#keys]
end

local keys_checked, lines_checked, values_checked, worst = 0, 0, 0, 0
local tolerance, line, by_name, pack
local pending = {}  -- curve rows of the current line, checked once the tolerance at the end of the file is known

for row in io.lines(expected_path) do
    local kind, rest = row:match("^(%S+) (.*)$")
    if kind == "key" then
        local language, key = rest:match("^(%S+) (.*)$")
        assert(packs[language].lines[key], "missing from pack: " .. language .. " " .. key)
        keys_checked = keys_checked + 1
    elseif kind == "line" then
        local language, key, frames, expression, strength = rest:match("^(%S+) (%S+) (%d+) (%d+) (%S+)$")
        pack = packs[language]
        line = assert(pack:line(key))
        assert(math.abs(line.seconds - frames / pack.fps) < 1e-9, key .. ": duration")
        assert(line.expression == tonumber(expression), key .. ": expression")
        assert(math.abs(line.expression_strength - tonumber(strength)) < 0.003, key .. ": expression strength")
        by_name = {}
        for _, curve in ipairs(line.curves) do by_name[curve.name] = curve.keys end
        lines_checked = lines_checked + 1
    elseif kind == "curve" then
        pending[#pending + 1] = { keys = by_name, fps = pack.fps, row = rest }
    elseif kind == "tolerance" then
        tolerance = tonumber(rest)
    end
end

for _, item in ipairs(pending) do
    local name, numbers = item.row:match("^(%S+) (.*)$")
    local keys, frame = item.keys[name], 0
    for number in numbers:gmatch("%S+") do
        local got = keys and sample(keys, frame / item.fps) or 0  -- a curve left out of a line is at rest
        local off = math.abs(got - tonumber(number))
        worst = math.max(worst, off)
        assert(off <= tolerance, string.format("%s frame %d: %.4f, expected %s", name, frame, got, number))
        frame = frame + 1
        values_checked = values_checked + 1
    end
end

assert(keys_checked == packs.en.line_count + packs["fr-FR"].line_count, "pack has lines the bake does not")
print(string.format("ok: %d keys present, %d lines and %d curve values within %.4f (worst %.4f)",
                    keys_checked, lines_checked, values_checked, tolerance, worst))
