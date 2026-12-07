-- BFARecon v2: logs how Expedition 33 drives a speaking face (UE4SS.log, lines start with [BFARecon]).
local function log(fmt, ...) print(string.format("[BFARecon] " .. fmt .. "\n", ...)) end
local function try(what, f, ...)
  local ok, r = pcall(f, ...)
  if not ok then log("  (%s failed: %s)", what, tostring(r)) return nil end
  return r
end
local function full(o) local ok, r = pcall(function() return (o and o:IsValid()) and o:GetFullName() or "nil" end) return ok and r or "?" end
local function short(o)
  local ok, r = pcall(function()
    if not (o and o:IsValid()) then return "nil" end
    return o:GetClass():GetFName():ToString() .. "/" .. o:GetFName():ToString()
  end)
  return ok and r or "?"
end

-- Any UE value to text.
local function text(v)
  local t = type(v)
  if t ~= "userdata" then return tostring(v) end
  local ok, s = pcall(function() return v:ToString() end)
  if ok and type(s) == "string" then return '"' .. s .. '"' end
  ok, s = pcall(function() return v:IsValid() and full(v) or "invalid" end)
  if ok then return s end
  return "<" .. tostring(v) .. ">"
end

-- Enum value -> friendly name, through the engine (display names are FText, not entry names).
local enums = {}
local function enumMap(path)
  if enums[path] then return enums[path] end
  local e = StaticFindObject(path)
  local lib = StaticFindObject("/Script/Engine.Default__KismetNodeHelperLibrary")
  if not (e and e:IsValid() and lib and lib:IsValid()) then return nil end
  local m, parts = {}, {}
  for i = 0, 40 do
    local ok, n = pcall(function() return lib:GetEnumeratorUserFriendlyName(e, i):ToString() end)
    if not ok or n == nil or n == "" then break end
    m[i] = n
    parts[#parts + 1] = i .. "=" .. n
  end
  enums[path] = m
  log("enum %s: %s", path:match("[^.]+$"), table.concat(parts, ", "))
  return m
end
local EXPR = "/Game/Animations/Facial/Metahuman_Common/Expressions/E_Expressions_Metahuman.E_Expressions_Metahuman"
local NPCEXPR = "/Game/Animations/Facial/E_FacialExpressionsNPC.E_FacialExpressionsNPC"

-- Parameter names/types of a hooked UFunction.
local paramNames = {}
local function describeParams(fnPath)
  local f = StaticFindObject(fnPath)
  if not (f and f:IsValid()) then log("  no UFunction object for %s", fnPath) return end
  local names, parts = {}, {}
  try("ForEachProperty " .. fnPath, function()
    f:ForEachProperty(function(p)
      local n = p:GetFName():ToString()
      local c = p:GetClass():GetFName():ToString()
      names[#names + 1] = n
      parts[#parts + 1] = n .. ":" .. c
    end)
  end)
  paramNames[fnPath] = names
  log("  params %s(%s)", fnPath:match("[^:]+$"), table.concat(parts, ", "))
end

-- The speaker's skeletal meshes and what animates them, once per actor.
local seen = {}
local function describe(owner, why)
  if not (owner and owner:IsValid()) then return end
  local key = owner:GetFullName()
  if seen[key] then return end
  seen[key] = true
  log("SPEAKER %s (%s)", short(owner), why)
  local all = try("FindAllOf SkeletalMeshComponent", FindAllOf, "SkeletalMeshComponent") or {}
  local addr = owner:GetAddress()
  local n = 0
  for _, c in ipairs(all) do
    local mine = false
    pcall(function() mine = c:GetOwner():GetAddress() == addr end)
    if mine then
      n = n + 1
      local mesh = try("GetSkeletalMeshAsset", function() return full(c:GetSkeletalMeshAsset()) end) or "?"
      local anim = try("GetAnimInstance", function() return c:GetAnimInstance() end)
      local post = try("GetPostProcessInstance", function() return c:GetPostProcessInstance() end)
      local lead = try("LeaderPoseComponent", function() return short(c.LeaderPoseComponent:Get()) end) or "?"
      log("   mesh %s | asset %s | anim %s | postprocess %s | leader %s", c:GetFName():ToString(), mesh,
          anim and anim:IsValid() and full(anim:GetClass()) or "none",
          post and post:IsValid() and full(post:GetClass()) or "none", lead)
    end
  end
  log("   %d skeletal mesh components", n)
end

-- One dialogue line struct, field by field (first few lines only).
local lineDumps = 0
local function dumpLine(s)
  if lineDumps >= 4 then return end
  lineDumps = lineDumps + 1
  local st = StaticFindObject("/Game/Gameplay/DialogueSystem/FRichDialogueLine.FRichDialogueLine")
  if not (st and st:IsValid()) then log("  FRichDialogueLine struct not found") return end
  log("LINE %d:", lineDumps)
  try("FRichDialogueLine fields", function()
    st:ForEachProperty(function(p)
      local n = p:GetFName():ToString()
      local ok, v = pcall(function() return s[n] end)
      log("   %s:%s = %s", n, p:GetClass():GetFName():ToString(), ok and text(v) or "?")
    end)
  end)
end

local function args(fnPath, list)
  local names, out = paramNames[fnPath] or {}, {}
  for i, p in ipairs(list) do
    local ok, v = pcall(function() return p:get() end)
    out[#out + 1] = (names[i] or ("#" .. i)) .. "=" .. (ok and text(v) or "?")
  end
  return out, names
end

local env = {}
local function hook(fnPath, onCall)
  local ok, err = pcall(RegisterHook, fnPath, function(ctx, ...)
    local self = ctx:get()
    onCall(fnPath:match("[^:]+$"), self, {...})
  end)
  log("hook %s %s", fnPath:match("[^.]+$"), ok and "ok" or ("FAILED " .. tostring(err)))
  if ok then describeParams(fnPath) end
end

local NPC = "/Game/Characters/NPCs/Animations/BP_NPCAnimationComponent.BP_NPCAnimationComponent_C"
local DLG = "/Game/Gameplay/DialogueSystem/BP_DialogueSystemComponent.BP_DialogueSystemComponent_C"
local hooked = {}

local function onNpc(fn, self, list)
  local owner = nil pcall(function() owner = self:GetOwner() end)
  local key = short(owner)
  if fn == "UpdateEnvelopeVolume" then
    env[key] = (env[key] or 0) + 1
    if env[key] % 20 ~= 1 then return end
  elseif fn == "SetIsTalking" then env[key] = 0 end
  local out = args(NPC .. ":" .. fn, list)
  if fn == "SetFacialExpression" then
    local m = enumMap(EXPR) or {}
    local m2 = enumMap(NPCEXPR) or {}
    local raw = {} for _, p in ipairs(list) do local ok, v = pcall(function() return p:get() end) raw[#raw + 1] = ok and v or nil end
    out[#out + 1] = string.format("[as Metahuman: %s | as NPC: %s]", tostring(m[raw[1]]), tostring(m2[raw[1]]))
  end
  log("NPC.%s %s %s", fn, key, table.concat(out, " "))
  describe(owner, "NPC." .. fn)
end
local function onDlg(fn, self, list)
  local out = args(DLG .. ":" .. fn, list)
  log("Dialogue.%s %s", fn, table.concat(out, " "))
  if fn == "UpdateSpeakerTalkingAnimation" then
    local ok, s = pcall(function() return list[1]:get() end)
    if ok then dumpLine(s) end
  end
end

NotifyOnNewObject(NPC, function()
  if hooked.npc then return end hooked.npc = true
  for _, fn in ipairs({"SetIsTalking", "SetFacialExpression", "UpdateEnvelopeVolume", "UpdateCustomIdleAndSendToABP"}) do
    hook(NPC .. ":" .. fn, onNpc)
  end
end)
NotifyOnNewObject(DLG, function()
  if hooked.dlg then return end hooked.dlg = true
  for _, fn in ipairs({"UpdateSpeakerTalkingAnimation", "SetCurrentSpeakStopTalking"}) do
    hook(DLG .. ":" .. fn, onDlg)
  end
end)

pcall(RegisterHook, "/Script/Engine.AudioComponent:Play", function(ctx)
  local c = ctx:get()
  local s = "?" pcall(function() s = full(c.Sound) end)
  if not s:find("VO_") then return end
  local owner = nil pcall(function() owner = c:GetOwner() end)
  local dur = "?" pcall(function() dur = string.format("%.2fs", c.Sound.Duration) end)
  log("VO %s (%s) on %s", s:match("[^.]+$"), dur, short(owner))
  describe(owner, "VO play")
end)
-- One-off: write the game's ARKit -> MetaHuman pose asset to mh_arkit_mapping_pose.json (pose names, curve names,
-- per-pose curve values). Runs on load / hot reload (Ctrl+R).
local function dumpArkitPose()
  local pkg = "/Game/MetaHumans/Common/Common/Mocap/mh_arkit_mapping_pose"
  local path = pkg .. ".mh_arkit_mapping_pose"
  local function ok(o) return o and o:IsValid() end
  local p = StaticFindObject("/Script/Engine.PoseAsset'" .. path .. "'")
  if not ok(p) then p = StaticFindObject(path) end
  log("pose dump: StaticFindObject -> %s", ok(p) and "found" or "nil")
  for _, name in ipairs({path, pkg}) do
    if not ok(p) then
      p = try("LoadAsset " .. name, LoadAsset, name)
      log("pose dump: LoadAsset(%s) -> %s", name, ok(p) and full(p) or tostring(p))
    end
  end
  if not ok(p) then
    local lib = StaticFindObject("/Script/Engine.Default__KismetSystemLibrary")
    if ok(lib) then
      p = try("LoadAsset_Blocking", function()
        local soft = {AssetPath = {PackageName = FName(pkg), AssetName = FName("mh_arkit_mapping_pose")}, SubPathString = ""}
        return lib:LoadAsset_Blocking(soft)
      end)
      log("pose dump: LoadAsset_Blocking -> %s", ok(p) and full(p) or tostring(p))
    end
  end
  if not ok(p) then
    local all = try("FindAllOf PoseAsset", FindAllOf, "PoseAsset") or {}
    local names = {}
    for _, a in ipairs(all) do
      local n = full(a)
      names[#names + 1] = n
      if n:find("mh_arkit_mapping_pose", 1, true) then p = a end
    end
    log("pose dump: %d PoseAssets loaded: %s", #names, table.concat(names, " ; "):sub(1, 1500))
  end
  if not ok(p) then log("pose dump: asset not found") return end
  local c = p.PoseContainer
  local poses, curves, rows = {}, {}, {}
  try("PoseFNames", function() c.PoseFNames:ForEach(function(_, e) poses[#poses + 1] = e:get():ToString() end) end)
  try("Curves", function() c.Curves:ForEach(function(_, e) curves[#curves + 1] = e:get().CurveName:ToString() end) end)
  try("Poses", function()
    c.Poses:ForEach(function(_, e)
      local vals = {}
      e:get().CurveData:ForEach(function(_, v) vals[#vals + 1] = string.format("%.6g", v:get()) end)
      rows[#rows + 1] = "[" .. table.concat(vals, ",") .. "]"
    end)
  end)
  local function q(t) local o = {} for i, s in ipairs(t) do o[i] = '"' .. s:gsub('"', '\\"') .. '"' end return "[" .. table.concat(o, ",") .. "]" end
  local additive, base = "?", "?"
  pcall(function() additive = tostring(p.bAdditivePose) end)
  pcall(function() base = tostring(p.BasePoseIndex) end)
  local out = "ue4ss/Mods/BFARecon/mh_arkit_mapping_pose.json"
  local f = io.open(out, "w")
  if not f then out = "mh_arkit_mapping_pose.json" f = io.open(out, "w") end
  if not f then log("pose dump: cannot write file") return end
  f:write('{"asset":"' .. full(p) .. '","additive":"' .. additive .. '","base_pose_index":"' .. base .. '",\n')
  f:write('"poses":' .. q(poses) .. ',\n"curves":' .. q(curves) .. ',\n"values":[\n' .. table.concat(rows, ",\n") .. ']}\n')
  f:close()
  log("pose dump: %d poses x %d curves (%d rows) additive=%s base=%s -> %s", #poses, #curves, #rows, additive, base, out)
end
ExecuteInGameThread(function() try("pose dump", dumpArkitPose) end)

log("loaded v3")
