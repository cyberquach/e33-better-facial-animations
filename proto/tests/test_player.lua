-- Runs the shipped main.lua against a stand-in for the UE4SS API and the game objects it touches, and checks what
-- it does for one voice line: montage on the Mouth slot, curves imported, expression applied, stop on line end.
--   lua5.4 test_player.lua <mod folder>
local mod = arg[1]
package.path = mod .. "/Scripts/?.lua;" .. package.path

local hooks, calls = {}, {}
local function object(fields)
    fields.IsValid = function() return true end
    fields.GetAddress = function(self) return self end
    return fields
end
local function named(name) return { ToString = function() return name end } end
local function param(value) return { get = function() return value end } end

function FName(name) return name end
function RegisterHook(path, callback) hooks[path:match("[^:.]+$")] = callback end
function NotifyOnNewObject(_, callback) assert(callback() == true) end
function StaticFindObject(path)
    assert(path:find("Expression_Neutral_NoAdditive", 1, true))
    return object({ GetPlayLength = function() return 1 / 30 end })
end
_G.print = (function(real) return function(text) real((text:gsub("\n$", ""))) end end)(print)

local montage = object({})
montage.Reflection = function()
    return { GetProperty = function(_, name)
        assert(name == "RawCurveData")
        return {
            ContainerPtrToValuePtr = function(_, container) assert(container == montage) return "pointer" end,
            ImportText = function(_, text, pointer, flags, owner)
                assert(pointer == "pointer" and flags == 0 and owner == montage)
                calls.text = text
            end,
        }
    end }
end
local animation = object({
    GetClass = function() return { GetFName = function() return named("Face_AnimBP_HumanNPC_C") end } end,
    PlaySlotAnimationAsDynamicMontage = function(_, _, slot, blend_in, blend_out, rate, loops, trigger, start)
        calls.play = { slot = slot, loops = loops, rate = rate }
        return montage
    end,
    Montage_Stop = function(_, blend_out, which) assert(which == montage) calls.stopped = blend_out end,
})
local speaker = object({ Face = object({ GetAnimInstance = function() return animation end }),
                         GetFName = function() return named("Speaker") end })
local npc_animation = object({ GetOwner = function() return speaker end,
                               SetFacialExpression = function(_, e, s, eyes) calls.expression = { e, s, eyes } end })
local function voice(path)
    return object({ GetOwner = function() return speaker end,
                    Sound = object({ GetFullName = function() return "SoundWave " .. path end }) })
end

-- main.lua finds its data folder from its own path, so load it the way UE4SS does: by file name.
assert(loadfile(mod .. "/Scripts/main.lua"))()

-- A sound that is not a voice line, and a voice line that was not baked: nothing happens.
hooks.Play(param(voice("/Game/Audio/SFX/Footstep_01.Footstep_01")))
hooks.Play(param(voice("/Game/Audio/WAV/VO/VO_Not_Baked.VO_Not_Baked")))
assert(not calls.play)

-- A baked French line (2.08 s in English; French has its own timing).
local name = "VO_DS_1_1_Cyril_27_Cyril"
hooks.Play(param(voice("/Game/L10N/fr-FR/Audio/WAV/VO/Dialog_Sequences/Lumiere/" .. name .. "." .. name)))
assert(calls.play and calls.play.slot == "Mouth" and calls.play.rate == 1.0)
assert(calls.play.loops > 30, "the montage must cover the whole line")
assert(calls.text:find('^%(FloatCurves=%(%(CurveName="CTRL_expressions_%w+",FloatCurve=%(Keys=%(%(Time=0.0000,Value='))
assert(calls.text:find('CurveName="CTRL_expressions_jawOpen"', 1, true))
assert(select(2, calls.text:gsub("%(", "")) == select(2, calls.text:gsub("%)", "")), "unbalanced brackets")
for value in calls.text:gmatch("Value=([%d.]+)") do assert(tonumber(value) <= 1.0) end

-- The game's own sequence for a line: not talking, talking, neutral expression; then not talking at the end.
hooks.SetIsTalking(param(npc_animation), param(false))
assert(not calls.stopped, "the reset before a line starts must not stop it")
hooks.SetIsTalking(param(npc_animation), param(true))
hooks.SetFacialExpression(param(npc_animation), param(0), param(0.2), param(0))
assert(calls.expression and calls.expression[1] ~= 0 and calls.expression[2] > 0.15 and calls.expression[3] == 0)
hooks.SetIsTalking(param(npc_animation), param(false))
assert(calls.stopped == 0.2)

-- Once the line is over the game's expression calls pass through untouched.
calls.expression = nil
hooks.SetFacialExpression(param(npc_animation), param(0), param(0.75), param(0))
assert(not calls.expression)
print(string.format("ok: %d characters of curve text, %d loops", #calls.text, calls.play.loops))
