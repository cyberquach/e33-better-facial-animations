-- Better Facial Animations - Expedition 33
--
-- When a voice line starts, plays that line's pre-baked mouth animation on the speaker's MetaHuman face in place
-- of the game's volume-driven lip flap. See README.md.

local config = {
    enabled = true,
    strength = 1.0,      -- scales the mouth animation; 1.0 = as baked
    expression = 0.5,    -- lines the game left on "Neutral" get the emotion heard in the voice, at this share of
                         -- its measured strength; 0 leaves the game's expressions alone
    debug = false,       -- log every voice line and what was done with it to UE4SS.log
}

if not config.enabled then return end

local Pack = require("pack")

-- How a talking face is built in this game (Face_AnimBP_HumanNPC): the mouth comes from an animation slot named
-- "Mouth", and only that slot's jaw, mouth and tongue curves are blended into the face; blinking, eye direction and
-- the expression come from elsewhere in the graph. Playing an animation on that slot therefore replaces exactly the
-- vanilla mouth and leaves everything else alone. The animation is a montage built on the neutral face (the same
-- pose the vanilla mouth starts from) that carries the line's baked curves.
local FACE_ANIM_CLASS = "Face_AnimBP_HumanNPC_C"
local MOUTH_SLOT = "Mouth"
local NEUTRAL_FACE = "/Game/Animations/Facial/Metahuman_Common/Expression_Neutral_NoAdditive.Expression_Neutral_NoAdditive"
local NPC_ANIMATION = "/Game/Characters/NPCs/Animations/BP_NPCAnimationComponent.BP_NPCAnimationComponent_C"
local BLEND_IN, BLEND_OUT = 0.1, 0.2  -- seconds
local NEUTRAL_EXPRESSION = 0          -- E_Expressions_Metahuman: Neutral

local function log(format, ...)
    print(string.format("[BetterFacialAnimations] " .. format .. "\n", ...))
end

local function debug_log(...)
    if config.debug then log(...) end
end

local function valid(object)
    return object ~= nil and object:IsValid()
end

-- Baked data, one pack per voice language, opened the first time a line in that language plays.
local data_folder = debug.getinfo(1, "S").source:match("^@?(.*)[/\\][^/\\]+[/\\][^/\\]+$") .. "/data/"
local packs = {}

local function pack_for(language)
    if packs[language] == nil then
        local path = data_folder .. language .. ".bfa"
        packs[language] = Pack.open(path) or false
        if packs[language] then
            log("%s: %d lines", path, packs[language].line_count)
        else
            log("no animation data for voice language '%s' (%s)", language, path)
        end
    end
    return packs[language] or nil
end

-- "SoundWave /Game/L10N/fr-FR/Audio/.../VO_X.VO_X" -> "fr-FR", "audio/.../vo_x". English sits directly under /Game/.
local function language_and_key(sound_full_name)
    local path = sound_full_name:match("^%S+ /Game/(.+)%.[^./]+$")
    if not path then return nil end
    local language, localized = path:match("^L10N/([^/]+)/(.+)$")
    return language or "en", (localized or path):lower()
end

-- The line's curves in Unreal's text form for FRawCurveTracks, which lets the engine build the curve objects itself.
local function curves_as_text(line)
    local curves = {}
    for c, curve in ipairs(line.curves) do
        local keys = {}
        for k = 1, #curve.keys, 2 do
            local value = math.min(curve.keys[k + 1] * config.strength, 1.0)
            keys[#keys + 1] = string.format("(Time=%.4f,Value=%.4f)", curve.keys[k], value)
        end
        curves[c] = string.format('(CurveName="%s",FloatCurve=(Keys=(%s)))', curve.name, table.concat(keys, ","))
    end
    return "(FloatCurves=(" .. table.concat(curves, ",") .. "))"
end

-- The speaker's face animation instance, if it is the kind this mod knows how to drive.
local function face_animation(speaker)
    local face = speaker.Face
    if not valid(face) then return nil, "no Face component" end
    local animation = face:GetAnimInstance()
    if not valid(animation) then return nil, "Face has no animation instance" end
    local class = animation:GetClass():GetFName():ToString()
    if class ~= FACE_ANIM_CLASS then return nil, "unsupported face animation " .. class end
    return animation
end

-- Lines being played, by speaker address: { animation, montage, line, talking, ends }.
local playing = {}

-- The speaker's line, while it lasts. A line normally leaves through stop(); the end time covers speakers the
-- dialogue system never marks as done.
local function line_playing(speaker)
    local entry = valid(speaker) and playing[speaker:GetAddress()]
    if entry and os.clock() > entry.ends then
        playing[speaker:GetAddress()] = nil
        return nil
    end
    return entry or nil
end

local function stop(speaker)
    local entry = playing[speaker:GetAddress()]
    if not entry then return end
    playing[speaker:GetAddress()] = nil
    if valid(entry.animation) and valid(entry.montage) then
        entry.animation:Montage_Stop(BLEND_OUT, entry.montage)
    end
end

local function play(speaker, line, key)
    local animation, problem = face_animation(speaker)
    if not animation then
        debug_log("%s: vanilla (%s)", key, problem)
        return
    end
    local neutral = StaticFindObject(NEUTRAL_FACE)
    if not valid(neutral) then
        log("%s: vanilla (neutral face animation not found)", key)
        return
    end

    local neutral_seconds = neutral:GetPlayLength()
    if neutral_seconds <= 0 then
        log("%s: vanilla (neutral face animation has no length)", key)
        return
    end

    stop(speaker)
    -- The neutral animation is short; loop it to cover the line. The montage then ends with the line by itself.
    local loops = math.ceil((line.seconds + BLEND_OUT) / neutral_seconds)
    local montage = animation:PlaySlotAnimationAsDynamicMontage(neutral, FName(MOUTH_SLOT), BLEND_IN, BLEND_OUT, 1.0,
                                                               loops, -1.0, 0.0)
    if not valid(montage) then
        log("%s: vanilla (the game refused the mouth montage)", key)
        return
    end
    local curves = montage:Reflection():GetProperty("RawCurveData")
    curves:ImportText(curves_as_text(line), curves:ContainerPtrToValuePtr(montage), 0, montage)

    playing[speaker:GetAddress()] = { animation = animation, montage = montage, line = line, talking = false,
                                      ends = os.clock() + line.seconds + 1.0 }
    debug_log("%s: playing %.2f s, %d curves, %d loops, on %s", key, line.seconds, #line.curves, loops,
              speaker:GetFName():ToString())
end

local function on_sound_play(component)
    local sound = component.Sound
    if not valid(sound) then return end
    local language, key = language_and_key(sound:GetFullName())
    if not key or not key:find("/vo_[^/]*$") then return end

    local pack = pack_for(language)
    local line = pack and pack:line(key)
    if not line then
        debug_log("%s: vanilla (not baked for '%s')", key, language)
        return
    end
    local speaker = component:GetOwner()
    if not valid(speaker) then
        debug_log("%s: vanilla (sound has no owning actor)", key)
        return
    end
    play(speaker, line, key)
end

-- The dialogue system marks the speaker as talking right after starting the sound and clears the mark when the line
-- ends or the player skips it; the second is when a montage that is still running has to go.
local function on_talking_changed(npc_animation, talking)
    local speaker = npc_animation:GetOwner()
    local entry = line_playing(speaker)
    if not entry then return end
    if talking then
        entry.talking = true
    elseif entry.talking then
        debug_log("line ended on %s", speaker:GetFName():ToString())
        stop(speaker)
    end
end

-- The game sets each line's expression just after the line starts, almost always to Neutral. Runs after the game's
-- own call and repeats it with the baked expression; lines the writers gave an expression keep theirs.
local applying_expression = false
local function on_expression_set(npc_animation, expression, eyes_look)
    if applying_expression or expression ~= NEUTRAL_EXPRESSION then return end
    local speaker = npc_animation:GetOwner()
    local entry = line_playing(speaker)
    if not entry or entry.line.expression == NEUTRAL_EXPRESSION then return end
    local strength = entry.line.expression_strength * config.expression
    applying_expression = true  -- the call below comes back through this hook
    local ok, problem = pcall(npc_animation.SetFacialExpression, npc_animation, entry.line.expression, strength,
                              eyes_look)
    applying_expression = false
    if not ok then error(problem, 0) end
    debug_log("expression %d at %.2f on %s", entry.line.expression, strength, speaker:GetFName():ToString())
end

-- A failure in one line must not take the mod (or the line) down with it: report it and leave the line vanilla.
local function guarded(what, action)
    return function(...)
        local ok, problem = pcall(action, ...)
        if not ok then log("%s failed: %s", what, tostring(problem)) end
    end
end

RegisterHook("/Script/Engine.AudioComponent:Play", guarded("voice line", function(context)
    on_sound_play(context:get())
end))

-- The dialogue component is a Blueprint class: its functions can only be hooked once the class is loaded.
NotifyOnNewObject(NPC_ANIMATION, function()
    RegisterHook(NPC_ANIMATION .. ":SetIsTalking", guarded("talking change", function(context, talking)
        on_talking_changed(context:get(), talking:get())
    end))
    if config.expression > 0 then
        RegisterHook(NPC_ANIMATION .. ":SetFacialExpression", guarded("expression", function(context, expression, _, eyes)
            on_expression_set(context:get(), expression:get(), eyes:get())
        end))
    end
    return true  -- once is enough
end)

log("loaded (strength %.2f, expression %.2f)", config.strength, config.expression)
