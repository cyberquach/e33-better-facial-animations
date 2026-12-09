# Expedition 33 facial animation recon (for a BFA port)

> A dated notebook, kept as written. Since then the repository was rearranged: `proto/` is now `pipeline/`,
> `proto/tests/` is `tests/` (run with `pytest tests`; the separate `test_*.py` scripts named below were merged into
> `test_pack.py` and `test_player.py`), and `dist/next/` is `player/`. The first, Lua player
> (`dist/BetterFacialAnimations/`, `proto/pack_v1.py` and its Lua tests) was removed; it is in the git history.
> `README.md` describes the layout as it is now.

Game build: Sandfall `ProjectW-release-CL-68322`, UE 5.4 IoStore (TOC `OnDemandMetaData`, header `NoExportInfo`), Oodle, not encrypted.
Tools: `tools/retoc` (v0.1.5, sha256 verified), `tools/ue4ss` (v4.0.0). Asset list: `recon/paths.txt`; legacy conversions: `recon/legacy/`.

## How a speaking face is driven (static, from asset name maps)

- **In-world dialogue** (`Gameplay/DialogueSystem/BP_Dialogue`, `BP_DialogueSystemComponent`): an `EnvelopeFollowerListener`
  (`Test/EnvelopeFollowerPreset_Lipsync`, via `Test/SEPC_VoiceSyncPresetChain`) on the voice `AudioComponent` ->
  `OnEnvelopeFollowerUpdate` -> `SetEnvelopeValue`; per tick `UpdateEnvelopeVolume`; per line `SetFacialExpression`
  (`E_Expressions_Metahuman` + strength) and `SetIsTalking`. Stored on `BP_NPCAnimationComponent`
  (`EnvelopeVolume`, `IsTalking`, `FacialExpression`, `FacialExpressionStrength`), sent on by `UpdateCustomIdleAndSendToABP`.
- **NPC faces**: `MetaHumans/Common/Face/Face_AnimBP_HumanNPC` - `A_MH_RandomMovement_Dialogue_Talking` loop while talking,
  mouth open from `EnvelopeVolume` (x3), 30 `Expression_*` poses. No phonemes.
- **Cine/party face ABP**: `Animations/Facial/ABP/ABP_Facial_Cine_Main` (+ per-character subclasses) - talking loop
  `test5_Talking/Test_FacialIphone1_Talking`, additive `Expression_MouthOpen_V2` (`OpenMouth`, `Fishmouth`,
  `LipSyncCurveBlendProfile`), two emotion layers `Expression_1/2_Pose/_Strength`, a Control Rig (`CR_Face_Cine_Rotation`).
- `Face_AnimBP_Companion` / `_HumanNPC_Simple`: copy pose from body + idle sequence/slot only.
- **Cutscenes** (`Cinematics/**`): per-shot facial mocap. Out of scope.
- **OVRLipSync**: plugin and DLL shipped, but no asset references it. Unused.

## MetaHuman route

- Template `Face_AnimBP` has `LiveLinkPose` -> `mh_arkit_mapping_pose` -> `RigLogic`; the game ships
  `MetaHumans/Common/Common/Mocap/mh_arkit_mapping_pose` + `mh_arkit_mapping_anim`. So ARKit-52 curves (what A2F-3D's
  blendshape solve emits) map onto these faces with the game's own asset.
- Emotion target: `E_Expressions_Metahuman` (Amusement, Anger, Anxiety, ..., Joy, Laughter, Melancholy, Rage, ...).
  Audio2Emotion's classes map onto it; the per-line authored expression is the "vanilla emotion input".

## Runtime, run 1 (2026-12-06, Lumière prologue; log in `recon/UE4SS-run1.log`)

- UE4SS v4.0.0 loads with `WINEDLLOVERRIDES="dxgi=n,b;dwmapi=n,b"`, finds UE 5.4 and every core symbol except
  ConsoleManagerSingleton (two candidates; irrelevant to us). Runs alongside ReShade + the DLSS 5 add-on.
- Every voiced line is an `AudioComponent:Play` of a `SoundWave` under `/Game/Audio/WAV/VO/Dialog_Sequences/<area>/VO_DS_*`,
  on the speaking actor (NPCs: `BP_JRPG_NPC_Dialog_NPC_*`; party: `BP_jRPG_Character_World_C`). Hook point for the whole line.
- Per line on `BP_NPCAnimationComponent_C` (for NPCs and party alike): `SetIsTalking(false)`, `SetIsTalking(true)`,
  `SetFacialExpression(0, 0.2, 0)`, then `UpdateEnvelopeVolume(0..~0.23)` each tick, then `SetIsTalking(false)` and
  `SetFacialExpression(0, 0.75, 0)` after it. `BP_DialogueSystemComponent_C:UpdateSpeakerTalkingAnimation(FRichDialogueLine)` per line.
- The other DialogueSystemComponent functions named in its asset (`UpdateEnvelopeVolume`, `SetFacialExpression`, ...) are
  not UFunctions of that class (they live on the NPC component).

## Runtime, run 2 (BFARecon v2; log in `recon/UE4SS-run2.log`)

- **Face mesh**: component `Face` on the speaking actor. NPCs (e.g. Lumière `NPC_Lumiere_Face_Zoe`, `_Maxime`) and Sophie
  (`MetaHumans/sophie/Face/sophie_FaceMesh`, on `BP_jRPG_Character_World_C`) all run **`Face_AnimBP_HumanNPC`** as the anim
  instance, with post-process **`Face_PostProcess_AnimBP_NPC`** (NPCs) or **`Face_PostProcess_AnimBP_MainChar`** (Sophie).
  Both post-process ABPs contain **`RigLogic`** (MainChar adds bone limits/copy/modify): RigLogic reads the `CTRL_expressions_*`
  curves the main face ABP outputs. => Inject face curves into the main face instance's output; RigLogic does the rest.
- **Signatures**: `BP_NPCAnimationComponent_C:SetFacialExpression(FacialExpression: byte E_Expressions_Metahuman,
  FacialExpressionStrength: double, EyesLook: byte)`, `SetIsTalking(IsTalking: bool)`, `UpdateEnvelopeVolume(SoundWaveVolume: double)`,
  `UpdateCustomIdleAndSendToABP(CustomIdle: struct)`; `BP_DialogueSystemComponent_C:UpdateSpeakerTalkingAnimation(DialogueLine: FRichDialogueLine)`.
- **FRichDialogueLine**: `LineText` (FText, the subtitle), `Sound` (the `VO_*` SoundWave), `CameraType` (byte),
  `AnimationParameters` (`S_Dialogue_AnimationParameters`), `CustomOptions` (`S_Dialogue_CustomOptions`). Text + audio per line.
- **E_Expressions_Metahuman** (runtime display names): 0 Neutral, 1 Amusement, 2 Anger, 3 Anxiety, 4 Aversion, 5 Concern,
  6 Dejection, 7 Disdain, 8 Disgust, 9 Fear, 10 Grief, 11 Indignation, 12 Joy, 13 Laughter, 14 Melancholy, 15 Rage,
  16 Revulsion, 17 Satisfaction, 18 Sterness, 19 Terror, 20 Concer(n, duplicate), 21 Slight Shock, 22 Watching, 23 Sad,
  24 Eyes Closed, 25 Confuse, 26 Crying, 27 Determination, 28 Eyes Open, 29 EyebrowsUp, 30 EyebrowsDown.
  `E_FacialExpressionsNPC`: 0 Normal, 1 Happy, 2 Sad, 3 Surprised, 4 Disgusted, 5 Melancholic, 6 Angry, 7 Shy.
- Prologue lines all set Neutral at 0.2 while speaking and 0.75 after. Line durations seen 0.56-5.68 s.

## Design consequences

- Trigger: `AudioComponent:Play` with a `VO_*` SoundWave (or `UpdateSpeakerTalkingAnimation`, which also has the text). Decode the
  whole wave up front (BFA's model), run A2F v3 + Audio2Emotion Full.
- Output: A2F ARKit-52 weights -> `CTRL_expressions_*` through the table in the game's `mh_arkit_mapping_pose` (extract offline; a
  linear map) -> written as curves on the `Face` component's main anim instance -> RigLogic in the post-process ABP.
- Mute vanilla while a line plays: zero the envelope (`UpdateEnvelopeVolume`) / talking loop, as BFA fades Skyrim's.
- Emotion: Audio2Emotion -> `E_Expressions_Metahuman` (+ strength) through `SetFacialExpression`, blended with the authored value.

## Still open

- Camp / party-member conversations (`Face_AnimBP_Companion`?) and battle barks: not reached yet.
- How to write curves into `Face_AnimBP_HumanNPC` from a UE4SS C++ mod (hook point inside the anim update).

## Offline prototype (`proto/`, 2026-12-06): Audio2Face v3 + Audio2Emotion on the game's voice lines

Run with `python` (onnxruntime, numpy, scipy, matplotlib).

1. **Voice**: `vo_decode.py recon/legacy/... proto/wav` rejoins the BINKA header (`.uexp`, 'ABEU' + 0x1c bytes) with the
   `.ubulk` stream and decodes with vgmstream: 479 Lumière prologue lines each in `wav/en` and `wav/fr-FR`, 48 kHz mono.
2. **Sentiment** (`bfa_e33.py`): the lines are baked offline, so the default is the **Full** Audio2Emotion v2.2 network
   (`models/a2e/network_fp16.onnx`, 641 MB, raw 60000-sample window as `input_values`, no normalisation, as BFA's
   `OrtEmotionNet`). `--emotion performance` uses BFA's student (`dist/emotion_performance.onnx`) behind a numpy port of
   BFA's mel frontend (matches BFA's fixtures: features 0.0043, logits 0.00027). Both run BFA's `AnalyzeSentiment`
   schedule (reading every 0.5 s, ZeroPhase(0.5, 1), 30 fps) -> A2F emotion channels.
3. **Face**: V3 folded network (`models/v3/network_fp16.onnx`, 60 fps, 0.5 s windows) with that emotion track; female
   speakers use Claire, male Mark. Skin = `A2FDirect3.bin` projection/basis (17114 moving vertices).
4. **ARKit-52**: box-constrained solve (FISTA, [0,1]) against NVIDIA's `bs_skin_<face>.npz` with its `bs_skin_config`
   (L1 0.1, L2 0.1, temporal 0.15 Claire / 0.05 Mark, symmetry, 39 active poses; no cancel pairs, unit multipliers,
   zero offsets), penalties scaled per pose, fit on the frontal mask (4262 vertices). Poses are stored as deltas from
   'neutral' (checked: pose |mean| <= 0.21 vs neutral 50).
5. **Emotion -> game**: the line's strongest mean sentiment (>= 0.3) -> `E_Expressions_Metahuman` + strength
   (anger 2, disgust 8, fear 9, joy 12, sadness 23); else Neutral 0.2 (the game's own default).
6. **MetaHuman curves**: `remap.py recon/mapping/mh_arkit_mapping_pose.json <out>` adds `CTRL_expressions_*` tracks
   from the game's own ARKit pose asset. BFARecon v3 dumps it on Ctrl+R (`LoadAsset` needs the full object path;
   the package path returns nil). The asset is additive, base pose 0 (`Default`, all zero): 66 poses x 1172 curves.
   - 51 ARKit poses map to 1-4 CTRL curves each (e.g. JawOpen -> jawOpen 1.0; MouthPucker -> lipsPurse x4 +
     funnel x4 0.75 + lipsTowards 0.41). The other 898 curves (`head_lod0_*` morphs, `head_wm*`/`head_cm*` wrinkle and
     colour maps) are what RigLogic derives from the CTRL curves itself, so only the 274 CTRL curves are kept.
   - **No MouthClose pose** (`Pose_4`..`Pose_17` are leftover copies of TongueOut). Mapped here to
     `mouthLipsTogether{UL,UR,DL,DR}` at min(mouthClose, jawOpen), ARKit's "lips together while the jaw is open".
   - Weighted sum, clipped to [-1, 1]. Samples: 40-51 active curves per line; lip roll-in and lower-lip depress
     reach 0.9-1.0, brows 0.4-0.55 on the sad lines.

Output per line: `<line>.json` (ARKit at 60 fps, emotion at 30 fps, A2E means, chosen expression, solve residual),
`summary.json`, optional plots. About 1-4 s per line on CPU.

Checks on the five sample lines (`out-sample/`):
- Mouth shapes follow the voice; `jawOpen` tracks V3's own jaw prediction (correlation 0.86-0.94 on three lines; 0.45-0.62 on the two where the jaw
  barely moves, `jawOpen` max 0.03-0.06).
  Peaks of 0.1-0.2 match a jaw drop of about 1.2 units against 3 for a full ARKit `jawOpen` (ordinary speech).
- Upper face carries the emotion: sad lines hold `browInnerUp` around 0.2-0.45 (0.01 with no emotion input).
- Relative solve residual 0.31-0.48 (median): 52 ARKit shapes cannot hold all of A2F's skin detail.
- Emotion, line mean (Full vs Performance): Cyril sadness 0.93 vs 0.72; Sophie sadness 0.96 vs 0.94; Estelle's
  5.7 s line neutral 0.49 / sadness 0.42 vs sadness 0.79; "Oh, you don't have to." fear 0.97 vs 0.86; "But I will."
  joy 0.93 vs 0.61. Same class on 4 of 5, Full more decided. Joy shows as eye/cheek squint 0.5-0.67 and a late smile.
  Strong readings may want BFA's sentiment multiplier below 1 in game.

## Full bake (`proto/bake.py`, GPU, 2026-12-06)

Baking beats shipping the models: ~50 MB of curves vs ~870 MB of networks (V3 197 MB + Full A2E 641 MB + runtime),
full-model quality, no GPU cost in game (DLSS 5 already takes ~14 ms). Cost: lines added later need a re-bake.

- **Voice assets**: `retoc to-legacy --filter VO_` -> 19,112 assets (12,128 en, 6,984 fr-FR; no other voiced
  language) in 1 s. `vo_decode.py --jobs 22` decodes two formats: BINKA (header in `.uexp` + `.ubulk`) and ADPCM
  (RIFF/WAVE header in `.uexp`, `data` payload = the whole `.ubulk`; Unreal writes **stereo** ADPCM as alternating
  512-byte mono blocks per channel, not MS interleaving, so stereo files are split, decoded per channel, merged).
  1,187 English `SoundWave`s under `Audio/MetaSound/` (enemy/NPC SFX, party grunts) hold no audio data: skipped.
  Output keyed by asset path under Content (31 file names repeat across folders).
- **Scope**: everything but `Cinematics/` (per-shot facial mocap already): 8,979 en + 5,080 fr-FR = 14,059 lines,
  11.2 h of audio.
- **Face per speaker** (`bake.py --faces` -> `bake/faces.json`, one global pass): group = final name token (dialogue
  convention), else a character named anywhere (`VO_CHAR_Verso_Attack_03` -> Verso), else the line family. Party and
  prologue cast fixed by name; other groups by median voice pitch (>= 160 Hz -> Claire, else Mark).
  927 groups; Claire 8,160 lines, Mark 5,899.
- **GPU** (onnxruntime-gpu 1.32 / CUDA 13.2 / cuDNN 9.24 in `venv-gpu`; run `./run-bake.sh`):
  - Full A2E batches freely and saturates the 4070 at batch 8: 154 windows/s (batch 128 runs out of memory: the
    feature extractor's fp32 layer-norm chain on [B,512,12000]). 40,032 unique windows (79% of lines need one).
  - V3's export fixes batch 1 (constant-folded shapes in ~60 Reshapes; the unfolded `network.onnx` needed for a
    batched re-fold is not on disk). One V3 step = 614 small CUDA launches, CPU-bound on its thread (3.7 ms):
    threads with their own sessions scale on a free CPU (273 / 523 / 578 steps/s at 1 / 6 / 12 threads).
  - Running A2E and V3 at the same time gains nothing (one stalls the other); separate processes neither (no MPS).
- **Solve**: `ArkitSolver.solve_coeff` works in the 48-dim skin coefficient space (same result as the vertex solve,
  max |diff| 7e-8, 3.7x faster); `solve_coeff_many` runs the per-frame FISTA for a group of similar-length lines as
  one matrix recurrence (max |diff| 1e-14, 11x faster at 32 lines).
- **Pipeline** (`bake.py`, after an independent review): (1) ffmpeg loads in 12 threads feed A2E batches as windows
  arrive; (2) V3 on 8 sessions from threads; (3) groups of 64 lines to 6 solver processes with single-threaded BLAS
  (multi-threaded BLAS in 20 workers had starved the V3 threads to ~1 core), bounded in flight. Per-line error
  capture; the manifest is rebuilt from the per-line `meta` stored in each npz (`--manifest`), so interrupted runs
  and resumes lose nothing.
- **Output**: `bake/<lang>/<asset path>.npz`: arkit (frames, 52) f16 at 60 fps, coeff (frames, 48) f32 (re-solve
  on CPU without the GPU), jaw_eyes (frames, 19) f16, emotion (frames, 10) f16 at 30 fps, a2e readings, meta JSON;
  `bake/<lang>/manifest.json`; `bake/faces.json`.
- **Result**: first bake 866 s with the GPU half idle (`bake-v1/`, kept); staged pipeline **465 s, GPU 97% mean**
  (>= 90% for 97% of the run), 14,059 lines, 0 errors, 645 MB. Same line set; 500-line sample vs the first bake:
  ARKit max |diff| 0.0033 (fp16), emotion identical, all expression labels equal. Residual median 0.40 (en) /
  0.38 (fr); jawOpen max median 0.10-0.11.
- **Emotion is raw, by decision**: Full A2E reads this game's dialogue as mostly sad (en dialogue top class: sadness
  64%, fear 20%, anger 7%, disgust 4%, joy 4%, neutral 1%; mean neutral prob 0.03). Not a preprocessing artefact
  (per-window zero-mean/unit-variance input gives identical readings: the network normalises internally). The user
  kept it uncalibrated: "This game is literally sad most of the time". In-game strength stays BFA's multiplier.

## Player (`dist/BetterFacialAnimations/`, 2026-12-06): how the baked curves reach the face

Graph of `Face_AnimBP_HumanNPC`, read from the cooked class and CDO (104 nodes; a pose link's ID is the node's place
in the class property list, first node = 0):

- Root <- LayeredBoneBlend(base: CopyPoseFromMesh; blend from `FACIAL_C_FacialRoot`: the face chain, curves Override).
- Face chain, upstream to downstream:
  1. state machine: `Expression_Neutral_NoAdditive` + additive `RandomDialogueAnim_Face_2` / `_Forced_Face_6`
     (the envelope-driven flap) -> **Slot `Mouth`**
  2. Sandfall `AnimNode_CurveBlend`(A: upper-face state machine with `EyesLookAt`, B: the Mouth slot, profile
     `DA_CurveBlend_Facial_Cine_Main` = 113 jaw/mouth/tongue curves at weight 1, plus `browDownR`/`browLateralR`)
  3. + additive blink state machine -> cached `BeforeRandomMovements` -> (+ additive talking/idle random movement)
     -> **Slot `DefaultSlot`** -> cached `BeforeExpression`
  4. + additive expression state machine (`Expression_*`), jawOpen kept from before it (`DA_CurveBlend_JawOpenOnly`)
     -> cached `BeforeMicroMovement` -> (+ eye movement, `FacialVariation_NoMouth_V2`) -> the layered blend.
- No Modify Curve, pose-asset, LiveLink or Curve Source node in this ABP or the post-process ABPs (the MetaHuman
  template `Face_AnimBP` has LiveLink + `mh_arkit_mapping_pose`, but no speaker uses it). No AudioCurveSource
  anywhere, so SoundWave-embedded curves have nothing to read them: a pure asset swap is not possible without
  recooking the ABP (needs a UE 5.4 editor and a stand-in for Sandfall's `AnimNode_CurveBlend`).
- **Route used**: `UAnimInstance::PlaySlotAnimationAsDynamicMontage(Expression_Neutral_NoAdditive, "Mouth", ...)` on
  the face's anim instance, then the line's curves written into the montage's `RawCurveData.FloatCurves` with
  `FProperty::ImportText` (the engine builds the `FFloatCurve`/`FRichCurveKey` objects). Slot nodes add a montage's
  own curves to the slot pose, and montages keep raw curves in cooked builds. Replaces exactly the vanilla mouth;
  blink, look-at, expressions and micro-movement are downstream or beside it and stay.
- Upper-face curves cannot pass the Mouth slot's profile. They would need an additive montage on `DefaultSlot`
  (a non-additive one there replaces blink and look-at); not done. The line's emotion goes through
  `SetFacialExpression` instead.
- All of this is reflection only, so the player is UE4SS Lua (`XProperty:ImportText` / `ContainerPtrToValuePtr`).
  RE-UE4SS v4.0.0 is cloned in `deps/RE-UE4SS` for reference; its UEPseudo submodule was not fetched (SSH key
  refused by the agent), so nothing C++ was built.
- Pack: `proto/pack.py` -> `data/<lang>.bfa`, 42 mouth curves, 8-bit, thinned keys: 16.2 MB en + 12.7 MB fr-FR.
  Tests: `proto/tests/` (`expected.py` + `test_pack.lua`, `test_player.lua`).

## Full-face player, C++ (design, 2026-12-06; nothing built yet)

In-game result of the Lua mouth-only player: lines play and end, but "mouths too open", and the user wants the whole
baked face with no vanilla on top. Sophie fell back: `BP_jRPG_Character_World_C` has no `Face` property (find the
face by component instead: the skeletal mesh whose post-process instance has `AnimGraphNode_RigLogic`).

**What vanilla still adds below the `Mouth` slot** (node numbers = class property index - 4):
- 75 `ApplyAdditive_3`: random movement state machine (103): `A_MH_RandomMovement_Dialogue_Talking` while talking
  (97 curves, 76 jaw/mouth, includes `jawOpen`), `A_MH_RandomMovement_Dialogue` otherwise. Constant alpha; picked by
  `BlendListByBool` 76 on `Is in Dialogue`. Applied to the mouth-slot output, so it adds to our mouth.
- 83 `ApplyAdditive_2`: the `Expression_*` pose at `ExpressionStrength` (e.g. `Expression_Sad`: 47 curves, 14 mouth);
  only `jawOpen` is restored afterwards (95 `CurveBlend`, `DA_CurveBlend_JawOpenOnly`).
- 69/71: `Animation_EyeMovement` (8 eye-look curves) and `FacialVariation_NoMouth_V2` (32 curves; despite the name it
  has lip press/tighten/depress/raise), behind `BlendListByBool_1` 67 on `Is in Dialogue`.
- 14: blink (`Facial_Blinking`: eyeBlink L/R, eyeWiden L/R) at `BlinkStrength`.
- Upper-face state machine 94 (input A of the mouth `CurveBlend_1` 66): look-at pose, `Facial_Eyebrows_AllUp` and
  `RandomDialogueAnim_Forced_Face_6`, both scaled by `EnvelopeVolume`; its mouth curves are masked by the profile.
- Replaced by the slot (not active): 8/10, `RandomDialogueAnim_Face_2` + `_Forced_Face_6` at `EnvelopeVolume`.
`EnvelopeVolume` feeds four additive alphas (8, 10, 89, 92), `ExpressionStrength` one (83), `BlinkStrength` one (14).
- Our own data also opens the lips: over 400 lines ARKit `mouthLowerDown` averages 0.28 (p99 0.95, 0.21 on the first
  frame) while `jawOpen` averages 0.017 (p99 0.2). That is the bake's ARKit solve, not the player.

**Override point, verified in `SandFall-Win64-Shipping.exe`** (struct registration -> `TCppStructOps::Construct` at
`0x1433b1f20` -> vtable `0x14756de58`): the post-process instance's `AnimGraphNode_LinkedInputPose`
(`FAnimNode_LinkedInputPose`, 0xb8 bytes) is where the main face instance's result is handed to RigLogic.
- vtable slot 3 = `Evaluate_AnyThread(FPoseContext&)` (`0x1433a88d0`; it calls the linked node through `[vtable+0x18]`).
- `+0x10 Name, +0x18 Graph, +0x20 InputPose` (reflected), `+0x30 CachedInputPose`, **`+0x48 CachedInputCurve`**,
  `+0x68 CachedAttributes`, `+0xb0 InputProxy` (null for a post-process instance: the cached copies are used).
- `FBlendedHeapCurve`: `+0 elements, +8 count, +0xc capacity, +0x10 bSorted`; 16-byte elements
  (`FName`, `float`, flags). Heap allocated (`FMemory`), so entries can be appended; clear `bSorted` after appending.
- Plan: per speaking face, swap that node's vtable pointer for a copy whose slot 3 edits `CachedInputCurve` and then
  calls the original. Every `CTRL_expressions_*` curve = lerp(vanilla, ours, blend), ours = 0 when the bake does not
  drive it; `eyeLook*` left alone (look-at, eye darts); `eyeBlink*` = max(vanilla, ours) (the bake has no blinks:
  eyeBlink max 0.38). No montage, no slot, no change to game state. Depends on UE 5.4 layouts only, found through
  reflection; check the reflected offsets (0x10/0x18/0x20) and the struct size before hooking.

**Pack** (`proto/pack.py`, format BFA2, `dist/next/BetterFacialAnimations/data/`): ARKit channels + the pose-asset
table, applied at run time. en 16.0 MB, fr-FR 12.3 MB, 39 channels -> 75 curves; curve values span -0.004..1.455
(no clipping). `proto/tests/test_pack.py`. The mouth-only packer for the Lua player is `proto/pack_v1.py`.

**Build**: on disk are clang-cl 21, llvm-dlltool/llvm-ml/llvm-rc (`/usr/lib/llvm-21/bin`), MSVC 14.51 + SDK
(`deps/msvc`, `cl`/`link` run under wine64), cmake 4.2, ninja, xmake, rust 1.91 with the
windows-msvc target. No `lld-link`, no msvc-wine wrapper scripts, no wine binfmt. The installed `UE4SS.dll` exports
its whole API (4,511 names; `llvm-dlltool` makes an import library from it), but not fmt.

### Jaw-first ARKit solve (2026-12-06)

The joint solve explained jaw opening with `mouthLowerDown`/`mouthUpperUp` (+ `mouthClose`, which the game's
mapping cannot show): over 300 lines `jawOpen` mean 0.044 while `mouthLowerDown` averaged 0.36 (p99 1.0), i.e. lips
pulled off the teeth on a shut jaw in game. The skin output does open the jaw: projecting the chin vertices (jawOpen
moves them, mouthLowerDown hardly) onto the jawOpen pose gives ~0.18 mean, correlated -0.90 with V3's jaw keypoints.
`ArkitSolver` now reads jawOpen off the chin first and solves the other poses on the rest. Same 300 lines: jawOpen
0.20 (p99 0.60), mouthLowerDown 0.10 (p99 0.54), mouthClose 0.014, upper face unchanged, median residual 0.360 -> 0.329.
Silence with zero emotion solves to all zeros, so the resting brow/squint/lip values in the bake are the emotion.
`bake.py ... bake-jaw --resolve bake` re-solves from the stored coeff (CPU, ~minutes); Now `bake/` (the joint-solve bake is kept as `bake-v2-joint/`).

### Full-face player, C++: built (2026-12-06; not yet run in the game)

- Source `dist/next/src/{main.cpp,pack.hpp}`, build `dist/next/build.sh` (needs `UE4SS_DLL=<installed UE4SS.dll>`),
  output `dist/next/BetterFacialAnimations/dlls/main.dll` + `config.ini` (enabled, strength, debug). Pure C++, no Lua.
- Build: clang-cl (C++23; `/std:c++latest` alone trips a C++26 enum rule in UEPseudo) with `/winsysroot`, link with
  MSVC link.exe under wine64 against an import lib made from UE4SS.dll's export table (objdump + llvm-dlltool).
  fmt is used header-only. The Windows SDK headers need a folder of lower-case links on Linux (build.sh makes it).
- UE4SS's headers include `<Zydis/Zydis.h>` for a struct mods never use; `src/stand-in/Zydis/Zydis.h` declares the
  two type names instead of fetching Zydis (v4.1.1 + zycore-c; `ZYDIS_INCLUDE` switches to the real headers).
- Triggers: pre-hooks on `AudioComponent:Play` (start) and `:Stop`/`:FadeOut`/`:StopDelayed` (end before the
  line's length); the line clock is wall time from Play. Face: the owner's skeletal mesh whose
  `PostProcessAnimInstance` has `AnimGraphNode_RigLogic`; hook = per-node pointer to a copy of the node's virtual
  table with slot 3 (Evaluate_AnyThread) replaced, which rewrites `CachedInputCurve` before the engine's own code.
- Tests: `proto/tests/test_pack_cpp.py` builds `pack_dump.cpp` natively and checks `pack.hpp` against the bake.

### Tail and linger in the player (2026-12-06)

- Pack format BFA3: each line stores its total frames and its frames of speech (`speech_seconds` from the bake's
  meta; all frames when the bake has no tail). `dist/next/.../data/*.bfa` are BFA3 packs of the tail-less `bake/`
  until the tail bake is final: rerun `proto/pack.py` then.
- `dist/next/src/timeline.hpp` (engine-free): play speech + tail, hold the last frame for `linger` (config.ini,
  default 5.0 s), blend out over 1.0 s; a Stop before the end of the speech (minus 0.1 s) eases to the last frame
  over 0.25 s; a new line on a face still showing one crossfades over 0.1 s. `proto/tests/test_timeline.py`.

### Tongue in pack and player (2026-12-06)

- `pack.py`: lines with tongue data (`tongue_map.values()`) get channels `tongue:<curve>` (weight 1 on that curve);
  ARKit channels no longer touch `CTRL_expressions_tongue*` (the pose asset had a stray -0.005 tongueRollDown on
  noseSneerLeft), so "the line has a tongue channel" is exactly "the line was baked with a moving tongue".
  No format bump. `--tongue-map` picks the fit; without one every line gets the game's tongue.
- Player: `Timeline::tongue` (0 = the game's tongue, 1 = ours) follows the line on the face and moves over the
  0.1 s crossfade when the next line differs; tongue curves use weight x tongue (driven ones blend, others fade).

### Tails + tongue bake (2026-12-06)

- `proto/tails.py` (CPU or `--gpu`): each line gets 1.0 s of V3 on silence after the speech with the last emotion held,
  spliced over the last 1.5 s (smoothstep, second half). Meta `speech_seconds` (audio) and `seconds` (with tail).
  GPU and CPU tails agree within 0.0007.
- `proto/tongue.py` (`--gpu`): V3 again on speech + the same tail, storing `tongue` (tip up, tip forward, body up),
  `tongue_jaw` and `tongue_coeff`. Frame counts equal the tail bake's. 14,059 lines, 9 min on the GPU.
- `proto/tongue_map.py`: per face, the jaw's linear part is removed (it explains 11-60% depending on feature/face),
  zeroed at silence, scaled so the 99th percentile hits TARGET; -> tongueTipUp/Down, tongueUp/Down, tongueOut/In.
  Fit in `proto/tongue_map.json`.
- `bake/` = tails + tongue (jaw-first solve). Earlier bakes: `bake-v3-notail/`, `bake-v2-joint/`.
- Packs: en 27.9 MB, fr-FR 19.9 MB; all lines with tongue. Upper-lip curves at pack.py UPPER_LIP_GAIN: 0.25, then 0.40 (v2.2), 1.0 since v2.3 (2026-12-07).

### Gaze beats (2026-12-06)

`proto/beats.py` ports BFA's FindGazeBeats/GazeMoodsOf (`deps/bfa-skyrim/src/animation/gaze_director.cc`): the start of
speech, pauses between phrases (>= 0.35 s, phrases >= 1 s apart) and big emotion turns, each with the moods that
follow. It writes `bake/<lang>/beats.json` ({lower-case line key: [[time, kind 0/1/2, resume, phrase_end, 7 moods]]}),
from the speech part of each line's emotion. en: 12,300 beats (8,978 starts, 3,238 pauses, 84 turns); fr-FR 7,871.
Checked against the C++ on 200 lines (`proto/tests/test_beats.py`; harness `proto/tests/beats_harness.cc`, built with
`clang++ -std=c++20 -O1 -I deps/bfa-skyrim/include beats_harness.cc deps/bfa-skyrim/src/animation/gaze_director.cc -o harness`):
identical, worst difference 5e-05.

### Eye contact in pack and player (2026-12-06)

- Pack is `BFA4`: each line ends with its beats from `bake/<lang>/beats.json` (u8 count; u16 time, resume, phrase end
  in 1/100 s; u8 kind; 7 x u8 moods). No beats.json = no beats. `pack.hpp` reads them into `Line::beats`.
- `dist/next/src/gaze_director.hpp`: BFA's GazeDirector, numbers unchanged; no head turn, no object looks, no camera.
  `gaze.hpp`: head frame from the two eye bones (left-right) and the head bone's most-upright axis, per-eye yaw/pitch
  to the aim point, 30 deg/unit sideways and 25 up/down into `CTRL_expressions_eyeLook{Left,Right,Up,Down}{L,R}`;
  off beyond 50 deg sideways / 35 vertical.
- `main.cpp`: UE4SS engine-tick pre-callback (game thread; `on_update` is not). Gazers = faces that spoke + the player
  pawn (`GameplayStatics.GetPlayerPawn`); bones `FACIAL_L_Eye`, `FACIAL_R_Eye`, `head` via `GetSocketTransform`
  (checked with `DoesSocketExist`). Speaker looks at the last speaker within 20 s of their speech, else the pawn;
  they look back. Weight in 0.3 s, out 0.5 s, 10 s after the last speech. V3's own eye micro-motion
  (`jaw_eyes[:, 15:19]`) is not in the pack.
- Config: `gaze`, `gaze_hold` (0-2), `gaze_calibrate` (sweeps the 8 curves, 3 s each, logs the eye's turn in degrees).
- Tests: `proto/tests/test_gaze.py` (director and angle-to-curve, native); pack tests check beats.
- Not yet seen in game: bone names, the 30/25 constants, whether the game moves the eyes after RigLogic.

### v2.4: one eyelid half shut, self-gaze, and what emotion does to the lips (2026-12-07)

- **Squint**: on Claire (all female speakers) the bake's eyeSquintLeft averages 0.30 vs eyeSquintRight 0.06 (L > R on
  100% of lines, up to 1.0 alone; 922 en lines end, and so linger, with L - R > 0.3). Mark is even (1.04). Claire's
  squint poses are small (norm 3 vs blink 12) and the solve's symmetry runs at 0.01 x the SDK's, so a slight left-eye
  skin asymmetry becomes a left squint. A symmetry penalty on that pair alone (x10): L 0.19 / R 0.18, residual
  0.3654 -> 0.3661, other poses <= 0.02 (mouth 0.001) = the mean of the two. `pack.py balanced()` takes the mean
  for Claire. Every other L/R pair, both faces, is within +-20%.
- **Self-gaze**: gazers were keyed by face node; a face rebuilt by the game got a second entry for the same actor,
  which then was "the last speaker" for itself (log: Thomas looks at Thomas). One entry per actor now, and a speaker
  never picks its own actor.
- **The game's per-line expression**: every `S_Dialogue_AnimationParameters` literal in the cooked dialogue blueprints
  (bytecode `2f <struct> d8000000 24 00 24 <expr> 37 <strength> 24 00`) is Neutral 0.2: 9,933 lines in 1,268
  blueprints, none other. ~~There is no authored emotion to feed A2F.~~ Wrong (2026-12-09): a literal is only a line
  left at the defaults. Lines the animators touched are built by a "Make S_Dialogue_AnimationParameters" node, cooked
  as one assignment per changed member: see "The animators' own expressions" below.
- **Emotion vs articulation** (16 strong lines, mostly sadness 0.95, V3 with the baked emotion vs zero emotion):
  movement (std) of mouthClose 0.057 -> 0.024 with emotion, mouthFunnel 0.079 -> 0.048, jawOpen 0.113 -> 0.098,
  mouthLowerDown -25%; mean mouthRollUpper 0.09 -> 0.30 (upper lip rolled in throughout; timing corr 0.63).
  Sadness costs m/b/p closures and oo/w rounding. Not changed yet.

### v2.5-2.6: mouth at rest after the speech; measured eye turn (2026-12-07)

- v2.5 (`timeline.hpp`): from the end of the speech (or a skip) the jaw, mouth and tongue curves go to 0 over
  `mouth_rest` (config, 0.3 s); eyes, brows, cheeks, nose play the tail and linger. Tails held mouths open in
  shocked or grimacing poses.
- v2.6 (`gaze.hpp`): `gaze_calibrate` on Raphael (both eyes; Cyril's left matches within 0.5 deg, linear): a curve
  at 1 turns the eye 42.2 deg outward, 37.4 inward, 30.0 up, 39.7 down. The guesses (30 sideways, 25 up/down, both
  eyes) over-turned the eyes 13-41% sideways, unequally per eye, and 59% down. `eye_curves` now per eye and direction.
  (A calibration left on in config.ini drives the first speaker's eye curves one eye at a time for 24 s: wonky eyes.)

### v2.7: upper lip lift capped; dialogue trace (2026-12-07)

- Teeth bared on some lines: `mouthUpperLipRaiseL/R` (driven by mouthUpperUp alone) peaks per line at 0.22 median,
  0.34 at the 90th percentile, 0.62 at the 99th, 0.67 at most (the pack's mouth cap). The player now soft-caps it
  (`timeline.hpp` `lip_capped`) at `upper_lip_max` (config, 0.45 = a third off): unchanged below 0.65 of the cap,
  tanh bend above. In the player, so all variants share it and nothing is repacked.
- Baked data seemed to stop auto-advance. The first trace (UE4SS pre/post hooks on the dialogue blueprint's
  functions) crashed the script VM after `CurrentSpeakerStopTalking`. Replaced by a ProcessEvent post callback that
  patches nothing (debug only). With it, baked conversations advanced normally.
- `proto/emotion_variants.py` + `variant.sh`: the split / half emotion variants (see v2.4) and switching between them.

### v2.8: lips that meet on m, b and p (2026-12-07)

- In game: Lune's lips do not connect on P and M (seen on other women too).
- Audio2Face does close them. Lip gap = opening between the lower and upper lip at the middle of the mouth, read off
  the skin coefficients, in units of a full jawOpen. At the start of words in m/b/p (faster-whisper word times, 290
  lines; least gap within 0.1 s): Mark -0.03 median with jawOpen 0.000; Claire 0.02 median (0.05 at the 75th
  percentile) with jawOpen 0.08 (0.16 at the 90th). Other words: 0.16 / 0.09, f/v 0.12 / 0.07.
- So Mark shuts the jaw and presses; Claire brings the lips together over an open jaw. The solve fits that with
  mouthPress / mouthRollUpper / mouthShrugLower (NVIDIA's mouthClose pose moves the lips by 0.06 / -0.02 of a jawOpen:
  useless, 0.000 in the whole bake), which on a MetaHuman close nothing: the jaw held every female speaker's lips
  apart. Over an open jaw only `mouthLipsTogether*` closes a MetaHuman's lips (morphs `MlipsTogether_Jopen_*`: the
  control times jawOpen), and the old `min(mouthClose, jawOpen)` would have under-driven it even with a mouthClose.
- Audio2Face also stops closures short. In its own mesh Claire's lips still touch at a lip gap of 0.05 and are
  1-4 mm apart (0.07-0.15) on a fifth of her m/b/p: a clear dip that turns back before the lips meet, or a mouth
  held 2-3 mm open through a pause that the word then starts from.
- And the solve parts lips that are shut: Mark's m/b/p get 0.18 of mouthUpperUp against 0.7 of mouthRollUpper,
  which cancel on Audio2Face's shapes and not on a MetaHuman. Counting that, the lips were shut on 7% of Claire's
  m/b/p and 26% of Mark's (jaw holds no gap and mouthUpperLipRaise / mouthLowerLipDepress under 0.05).
- `pipeline/lips.py` adds `lip_gap` and `upper_lip` (how far the upper lip has come down) to every line (8 s for the
  bake). v2.8's `pack.py` shut the lips outright (mouthClose channel -> `mouthLipsTogether*` full on, mouthUpperUp /
  mouthLowerDown / mouthFunnel off) while Audio2Face's were within 0.6 mm of touching, and at the bottom of a dip
  to within 2.5-3.5 mm that the upper lip came down for. On paper: shut on 99% of Claire's m/b/p and 97% of Mark's.
- In game it showed as a snap, and was dropped (v2.9 below). The numbers say why: the lips moved up to 15 mm in a
  frame (99.9th percentile 10 mm) where Audio2Face's move 5.5 (3.9), and they were still 1.6 mm further apart than
  Audio2Face's on average, since nothing but the closures was touched.
- Not changed: how wide the women open. Claire's jawOpen is 0.13-0.15 at the median against Mark's 0.07; Sciel is the
  widest speaker (99th percentile 0.57 against 0.48-0.51 for Lune, Maelle, Verso, Gustave; 3.7% of her frames above
  the soft cap's knee against 1.6-2.1%).

### v2.9: the lips where Audio2Face has them (2026-12-07)

- The question asked of v2.8: why not have the face follow the model's geometry? Because Audio2Face-3D's output is
  the skin of NVIDIA's heads (Claire, Mark), not MetaHuman controls; the 52 ARKit weights are a fit to NVIDIA's
  shapes, and the game's pose asset turns them into controls for a different face. Where the two faces disagree,
  the lips end up somewhere else. To follow the geometry, the packer has to know what the controls do to the
  game's face.
- That is in the game: every `<name>_FaceMesh` carries its MetaHuman DNA (in the .uexp, "DNA" + version 2.1 at
  offset 99, behaviour only: geometry is stripped, and a second, empty 2.3 file follows). 269 raw controls, 545
  correctives (products of controls), 870 joints, 124 joint groups. `pipeline/lip_rig.py` reads it and keeps what
  moves the two joints in the middle of the lips (11 joints with their parents, 145 controls, 424 correctives):
  `pipeline/lip_rig.npz`, 38 kB, Lune's rig for Claire and Verso's for Mark. Checked: jawOpen 0.3 parts the lip
  joints by 0.9 cm, and mouthLipsTogether 1.0 takes exactly that back (upper lip down 0.38, lower up 0.50); on a
  shut jaw it does nothing. Sciel's, Gustave's and Renoir's rigs put fitted lips within 0.2 mm of Lune's / Verso's.
- Lip opening of the game's face by that rig against Audio2Face's own (same measure, units of a full jawOpen:
  2.99 cm on Lune, 3.35 on Verso), correlation 0.94 following the solve alone, but offset where it matters: at a
  lip_gap of 0.02-0.05 (0.6-1.5 mm from rest) Lune's lips are 3.4 mm apart, at 0.05-0.10 4 mm.
- `pack.py` ("Lips where Audio2Face has them", `lips_followed`): per frame, mouthClose (-> `mouthLipsTogether*`)
  takes back as much of the jaw's parting as brings the game's lips to Audio2Face's opening (lip_gap past where the
  head's own lips part: 0.05 on Claire, 0.01 on Mark); what is left comes from poses that part a MetaHuman's lips
  and not NVIDIA's, and those give way by as much as it takes: mouthUpperUp, mouthLowerDown, mouthFunnel and
  mouthShrugUpper (-> jawChinRaiseU*, which alone lifts the upper lip 2 mm off the lower: it held the lips apart
  on a tenth of all frames after step one). Lips nearer than Audio2Face's are left alone. No thresholds, no
  look-ahead: the opening is Audio2Face's, frame for frame.
- Result in the pack (290 English lines, the game's lip opening by the rig against Audio2Face's): further apart by
  0.03 mm on average on both faces (v2.7: 2.46 mm Claire, 0.84 Mark; v2.8: 1.62, 0.56), 99th percentile 0.2 / 0.4 mm.
  Fastest lip movement in a frame 5.5 / 5.6 mm, Audio2Face's own (v2.8: 14.6 / 10.6). Near the start of words in
  m/b/p the lips come within 0.5 mm on 85% of Claire's and 92% of Mark's (Audio2Face 86% / 92%; v2.7 12% / 49%), and
  f/v and w are as open as Audio2Face has them (Claire f/v within 0.5 mm: 15%, Audio2Face 15%, v2.8 29%).
- pack.py was pinning nothing and took minutes with the fit in: 24 workers each ran BLAS on 24 threads. One thread
  per worker and the correctives as one product: 0.06 s a line, the two languages in about a minute.
- Tests: `tests/reference.py` works out the lip joints again, a frame at a time, from the same file;
  `test_lips_follow` checks the opening the pack's curves make against Audio2Face's on both faces.
- Limits: joints only. The DNA's blend shape channels (782, LOD 0 only) refine the lips and are not evaluated, and
  the opening is read at the middle of the mouth. Closures Audio2Face stops short stay short (about 1 in 7 of
  Claire's m/b/p ends 0.5-1 mm apart).

### The game's own look for a line goes before eye contact (2026-12-07)

- **Where a look is authored**: each dialogue line's `AnimationParameters` (`S_Dialogue_AnimationParameters`) has
  `EyesLookAtDirection` (`E_Facial_LookAt`), beside `HeadDirection`, `EnableLookAt`, `FacialExpression(+Strength)` and
  `AnimationFacialOverride`. It is the third argument of `BP_NPCAnimationComponent_C:SetFacialExpression` (`EyesLook`;
  0 on every prologue line of run 2), kept there and on `BP_FacialAnimationComponent_C`, and copied into the face
  ABP's own `EyesLook` (a ByteProperty on `Face_AnimBP_HumanNPC` and `Face_AnimBP_DifferentBody_GAME`; none on
  `_Companion`, `_HumanNPC_Simple` or the template `Face_AnimBP`), which picks the upper-face `EyesLookAt` pose.
- **`E_Facial_LookAt`** (values from the cooked enum's name table, display names from its map): 0 Invalid (none),
  1 Up, 2 Down, 3 Right, 4 Left, 5 UpRight, 6 UpLeft, 7 BottomRight, 8 BottomLeft, 9 EyesLookAround.
- **Player**: once a frame, per gazer, `mesh.AnimScriptInstance` -> `EyesLook` (both found by reflection, cached).
  Non-zero: that face's eye-contact weight goes to 0 in `GAZE_YIELD` (0.2 s) and stays there; back in `GAZE_IN` once
  the game resets it (`SetFacialExpression(0, 0.75, 0)` after the line). Others still look at that face. With
  `debug`, the log names each face's ABP class and each look ("looks down, as the game has it for this line").
- Not used: `ABP_Facial_Cine_Main` has no `EyesLook` but `EyesLookAt_Horizontal/_Vertical/_Alpha` and, with both
  post-process ABPs, `EyesUp_Dev`/`EyesDown_Dev`/`EyeLeft_Dev`/`EyeRight_Dev` (floats). Their defaults are not
  readable from the cooked class (unversioned properties) and no face seen speaking a baked line runs that ABP; the
  debug line with the ABP class will show if one does. `AnimationFacialOverride` (a whole authored face animation
  for a line) is not looked at either.
- Played in game by the user on 2026-12-07 and released as it is (v3.0). No log of a line with `EyesLook` other
  than 0 was kept.

### Eyes off the camera (2026-12-07)

- `gaze_director.hpp` now has the Skyrim director's camera part, numbers unchanged: a look away keeps 20 degrees
  clear of the camera's direction and goes to the target's other side (a zone with no clear place: the side zone;
  none there either: no look away); a camera cut onto a resting look sends the eyes back to the target; with the
  camera within 8 degrees of the target's head the eyes rest on the head's other side, 8 degrees from the lens
  (camera at the head itself: 8 below). A camera behind the looker (90 degrees or more to a side) is ignored.
- Camera position, once a frame on the main thread: `GameplayStatics.GetPlayerCameraManager(any gazer's actor, 0)`
  -> `PlayerCameraManager:GetCameraLocation` (the view shown, whichever camera actor it comes from). Return
  properties checked (pointer at 0x10; 24 bytes at 0); if not as expected, one log line and gaze as before.
- With `debug`: the camera's position once, and a line whenever a face's eyes move beside / come back onto the
  head they look at because of the camera.
- Played in game by the user on 2026-12-07 and released as it is (v3.0). Not covered: a look the game itself
  authors (`EyesLook`) may still face the camera.

### Voice language (2026-12-07)

- **Bug**: with the game's voices set to French the faces kept the English lines. The player took the language
  from the sound's path, expecting `/Game/L10N/fr-FR/Audio/...`; but the game loads the file under `L10N/fr-FR`
  in place of the English one and the SoundWave keeps the English path, so every line was looked up in `en.bfa`
  (the log of that game: `en.bfa` opened, `fr-FR.bfa` never).
- **Where the language is**: the game keeps voices in an engine "asset group" of their own (`SandFall.hpp`:
  `USF_LocalizationGISubsystem::GetAudioAssetGroupName`, `ChangeAssetGroupCultureSettings`; settings widget
  `AudioLanguage`). The player asks `KismetInternationalizationLibrary:GetCurrentAssetGroupCulture(group)` at each
  line (an FString at 0x8 after the FName, checked); without the group's name the engine answers with the game's
  language. Packs are then looked in as the game looks for the file: `fr-FR`, `fr`, `en`.
- **Changed in the middle of a game**: SoundWaves already loaded stay in the old language. The SoundWave's
  `Duration` is the audio's length: on 409 en and 424 fr-FR cooked assets it is within 2 ms of the bake's
  `speech_seconds` for all but 12, worst 21 ms. So a line whose length in the voices' language is more than
  `SAME_LENGTH` (0.05 s) off the sound's, while another pack's is within it, is taken from that pack. Of the 5,050
  lines in both packs 1,483 are within 0.05 s of each other (808 the same to the millisecond: breaths, efforts);
  for those the culture alone decides.
- With `debug` each `playing` line names its language, and a line taken by its length says so. Without: one line,
  `the game's voices are in 'fr-FR'`, at the first voice line and whenever it changes.
- Tests: `tests/language_test.cpp` on a made-up bake in two languages. Played in game by the user on 2026-12-07,
  voices in French, and released as v3.0.1.

### The animators' own expressions (2026-12-09)

- **Where**: 188 dialogue blueprints under `Narrative/` (camp talks, relationship scenes, some level dialogues)
  build their lines from `K2Node_MakeStruct_S_Dialogue_AnimationParameters`. Cooked: `EX_Let` on
  `EX_StructMemberContext` for each member the animator changed (`FacialExpression` byte, `FacialExpressionStrength`
  double, `EyesLookAtDirection`, `HeadDirection`, `AnimationIdle`, the `Animation*Override` soft paths); untouched
  members keep the struct's defaults (Neutral, 0.2). The line's `FRichDialogueLine` node names the parameters node
  and the string-table key. `pipeline/llm/authored.py` reads it: 1,683 lines with an expression other than Neutral
  or a look, 1,544 of them baked voice lines, in 144 conversations. Strengths: mostly 0.2 to 0.6; 1.0 on 9 lines.
- **`E_Expressions_Metahuman` values** (from the cooked enum's names array and display map): 0 Neutral, 1 Amusement,
  2 Anger, 3 Anxiety, 4 Aversion, 5 Concern, 6 Dejection, 7 Disdain, 8 Disgust, 9 Fear, 10 Grief, 11 Indignation,
  12 Joy, 13 Laughter, 14 Melancholy, 15 Rage, 16 Revulsion, 17 Satisfaction, 18 Sterness, 19 Terror, 20 Concer,
  21 Slight Shock, 22 Watching, 23 Sad, 24 Eyes Closed, 25 Confuse, 26 Crying, 27 Determination, 28 Eyes Open,
  29 EyebrowsUp, 30 EyebrowsDown.
- **Sciel's last relationship scene** (`BP_Dialogue_ScielCamp_Quest_7`, RdSc7Suicide): Concern 1.0 with eyes
  down-left on "I tried to drown myself" and the swim (the hard brow that reads as anger at herself), Satisfaction
  0.4 on "was in a bad place", Slight Shock 0.8 then Amusement 0.65 on a silent line at the end. The first LLM pass,
  without this, read the ending as fear and grief.
- **Used in two places**: the LLM gets it with each line (`overtone_run.py --authored`, `system_v3.txt`), and the
  player lets a face go back to the game's own as soon as the game gives it an expression after its line has
  finished speaking (`Timeline::give_way`; read once a frame from `FacialExpression` on the actor's
  `*AnimationComponent`, which `SetFacialExpression` writes). The player part has not been run in the game yet.
- Not looked at: the 271 lines with `AnimationFacialOverride` (a whole face animation for the line).
