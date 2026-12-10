# Script-aware emotion (experimental)

Audio2Emotion hears only the voice. It reads quiet or dry delivery as sadness or fear and has no cheekiness,
amazement or grief at all. Here an LLM (Qwen4-35B-A3B on a llama.cpp server) reads the whole game script and gives
every voiced dialogue line an emotional overtone in Audio2Face's ten channels, with a phrase-by-phrase reading,
the expression held after the line, how far to trust the audio and which audio channels to damp. A bake variant then
mixes that with Audio2Emotion's track and runs Audio2Face-3D again.

Game-derived data (the extracted text, the script, the LLM's answers) goes in `../../llm/`, which git ignores
locally (`.git/info/exclude`).

## Steps

```bash
# 1. The game's text and script (once per game update)
python3 -I pak_locres.py "<game>/Sandfall/Content/Paks/pakchunk0-Windows.pak" Localization/Game/en-US/Game.locres \
    ../../tools/retoc/retoc_cli-x86_64-unknown-linux-gnu/liboo2corelinux64.so.9 ../../llm/en-US.json
python3 -I build_script.py ../../llm/en-US.json ../../llm/script2.txt
python3 -I map_lines.py ../../bake/en ../../llm/en-US.json ../../llm/lines.json
# French has its own text, script and line map, and the LLM reads it in French (system_v2_fr.txt):
#   pak_locres.py ... Localization/Game/fr-FR/Game.locres ... ../../llm/fr-FR.json
#   build_script.py ../../llm/fr-FR.json ../../llm/script_fr.txt
#   map_lines.py ../../bake/fr-FR ../../llm/fr-FR.json ../../llm/lines_fr.json
#   overtone_run.py --out ../../llm/run_fr --bake ../../bake/fr-FR --lines ../../llm/lines_fr.json \
#       --locres ../../llm/fr-FR.json --script ../../llm/script_fr.txt --system system_v2_fr.txt
# and step 3 takes it as llm_variant.py ... --fr-runs ../../llm/run_fr, then pack.py without --lang.

# 2. The LLM's reading (resumable; the server needs --slot-save-path)
python3 -I overtone_run.py --out ../../llm/run_intro --effort low --files '/VO_[A-Z]+_1_[01]_'

# 3. Bake and pack a variant (preset from mix.json), then switch to it
source ../../venv-gpu/bin/gpu-env
../../venv-gpu/bin/python llm_variant.py ../../bake ../../bake-llm-balanced ../../llm/run_intro --preset balanced --gpu
python3 ../pack.py --bake ../../bake-llm-balanced --out ../../variants/llm-balanced --lang en --closures-from ../../bake   # the system python, as build.sh: the venv's older numpy packs 2640 lines differently
cp ../../player/BetterFacialAnimations/data/fr-FR.bfa ../../variants/llm-balanced/
../../variant.sh llm-balanced
```

`--closures-from` keeps the lip closures of the first bake: with more emotion than Audio2Emotion gives, Audio2Face
leaves its own lips apart on some m, b and p (see "Lips where Audio2Face has them" in pack.py).

## The game's own direction

The animators gave about 1,700 lines an expression, a strength and sometimes a look (see RECON.md, "The animators'
own expressions"). `authored.py` reads them from the cooked dialogue blueprints, and the LLM gets them with each line
as `"game"`; `system_v3.txt` (`system_v3_fr.txt`) tells it to work out what the animators were going for, to make
their pose the top of its overtone, to go well above their numbers (they kept poses weak because the game's mouth
animation could not carry a strong face) and to add its own detail under it.

```bash
../../tools/retoc/retoc_cli-x86_64-unknown-linux-gnu/retoc to-legacy --no-shaders --no-script-objects \
    -f /Narrative/ "<game>/Sandfall/Content/Paks" <folder>          # about 40 MB
python3 -I authored.py <folder> ../../llm/authored.json
python3 -I overtone_run.py --provider deepseek --out ../../llm/run_ds_authored --system system_v3.txt \
    --authored ../../llm/authored.json --authored-only              # French: as above, with system_v3_fr.txt
python3 -I strengthen.py ../../llm/run_ds_authored ../../llm/run_ds_authored_clear --authored ../../llm/authored.json
source ../../venv-gpu/bin/gpu-env                                   # French: the same, on run_ds_authored_fr
../../venv-gpu/bin/python llm_variant.py ../../bake ../../bake-llm-authored-clear ../../llm/run_ds_authored_clear \
    --fr-runs ../../llm/run_ds_authored_clear_fr --over ../../bake-llm-balanced-cap85 --preset authored --gpu
python3 ../pack.py --bake ../../bake-llm-authored-clear --out ../../variants/llm-authored-clear --closures-from ../../bake
```

This is the 4.1 release's face data. `strengthen.py` asks no LLM: with the animators' pose on top and its own
reading under it, the LLM often wrote a smile and a sorrow at nearly the same strength, and the two cancel on the
face (the first try, `llm-authored`, looked muted). On the posed lines it holds the channels of the other kind than
the strongest (smiling: joy, cheekiness; dark: the rest but amazement) to a third of it and names them in
`damp_hard`, so only a quarter of Audio2Emotion's track stays on them. Its `--mean 0.70` also makes those lines
stronger (`llm-authored70`): too strong in the game.

`--over` keeps every line of a finished LLM bake and bakes only the given runs' lines again. Preset `authored` is
`balanced-cap85` with `cap_keeps_shape`: these answers have several strong channels on a line, and cutting each off
at the cap would level them.

### 4.3: the LLM alone in those conversations, and lower caps

In game the 4.2 faces were too strong: Audio2Emotion's track was added to an LLM reading that had already been shown
that track and the animators' pose, so most lines ended at the cap. For 4.3:

```bash
python3 -I strengthen.py ../../llm/run_ds_authored ../../llm/run_ds_authored_med50 --authored ../../llm/authored.json --median 0.5
O=../../bake-llm-authored-med50-cap77                                # French: the same, on run_ds_authored_fr
../../venv-gpu/bin/python llm_variant.py ../../bake $O ../../llm/run_ds_authored_med50 \
    --fr-runs ../../llm/run_ds_authored_med50_fr --preset authored-cap77 --gpu
../../venv-gpu/bin/python llm_variant.py ../../bake $O ../../llm/run_ds_flash --fr-runs ../../llm/run_ds_flash_fr \
    --preset balanced-cap77 --cap-rest --gpu
../../venv-gpu/bin/python llm_variant.py ../../bake ../../bake-llm-authored-only ../../llm/run_ds_authored_med50 \
    --fr-runs ../../llm/run_ds_authored_med50_fr --over $O --preset authored-only --gpu
```

- `strengthen.py --median 0.5` scales the posed lines so that the median of their strongest channel is 0.5.
- The `-cap77` presets hold every channel at 0.77 and amazement at 0.7 (`cap_channel`: a fully shocked face looked
  comical). `--cap-rest` bakes again, capped, the lines no LLM directed whose Audio2Emotion track goes over the cap
  (battle lines reached 0.98).
- Preset `authored-only` is the LLM's weights as they are, with no Audio2Emotion added and no scale, for the
  conversations directed with the animators' poses. The other conversations keep the additive mix.

### A second reading of one speaker (after 4.3, not in a release)

Verso's 772 camp and relationship lines were read again, line by line, by a stronger model with the script, the
animators' pose, Audio2Emotion's track and his pitch and loudness in front of it; 471 were corrected. Audio2Emotion
hears his low, gritty voice as sadness on three lines in four, so `prosody.py` adds what still tells his deliveries
apart: pitch and loudness per half second against his own usual level.

```bash
../../venv-gpu/bin/python -I prosody.py ../../llm/lines.json ../wav-all/en ../../llm/prosody_en.json --speaker Verso
python3 -I review.py sheet ../../llm/run_ds_authored_med50 ../../llm/review/sheets --speaker Verso \
    --tables ST_DS_Camp 'ST_DS_Rd*' --prosody ../../llm/prosody_en.json --lines ../../llm/lines.json
# ... the reader writes ../../llm/review/corrections/<table>.json from the sheets ...
python3 -I review.py apply ../../llm/run_ds_authored_med50 ../../llm/run_ds_authored_review_free ../../llm/review/corrections/*.json
python3 -I review.py apply ../../llm/run_ds_authored_med50_fr ../../llm/run_ds_authored_review_free_fr \
    ../../llm/review/corrections/*.json --other-language
../../venv-gpu/bin/python llm_variant.py ../../bake ../../bake-llm-authored-review-free ../../llm/run_ds_authored_review_free \
    --fr-runs ../../llm/run_ds_authored_review_free_fr --over ../../bake-llm-authored-only --preset authored-only \
    --gpu --files '_Verso(_|$)'
```

- What the review changed most: stern and concerned poses that had become anger near 0.5 on gentle or playful lines,
  amazement on plain questions and teases, smirks too strong for a low and flat delivery, and smile and sorrow at
  like strength.
- `llm-authored-review-free` has the corrections as written. `llm-authored-review` is the same with
  `apply --pose-floor 1`, which keeps the animators' pose on the face in proportion to the strength they set (it
  raised a channel on 280 of the 471 lines). The animators chose from a short list of fixed poses, so a reasoned
  departure from one is not a fault; the floor is there to compare in game.
- llm_variant.py keeps the lines its output folder already has: bake a changed run into a new folder.

The same reading was then done for the prologue in Lumière, the landing after it and Gustave's camp conversations,
every speaker in them (working files in `llm/review/intro_gustave/`): 176 lines corrected in the conversations the
animators posed, and 116 in the unposed ones, which keep the additive mix (so those corrections also name the
channels Audio2Emotion mishears, as `damp_hard`). `llm-authored-review2` is `llm-authored-review-free` plus these:

```bash
L=../../llm; D=$L/review/intro_gustave
python3 -I review.py apply $L/run_ds_authored_review_free $L/run_ds_authored_review2 $D/corrections/authored.json
python3 -I review.py apply $L/run_ds_flash $L/run_ds_flash_review2 $D/corrections/flash.json   # then $D/damp.py; French with --other-language
../../venv-gpu/bin/python llm_variant.py ../../bake ../../bake-llm-review2-additive $L/run_ds_flash_review2 --fr-runs $L/run_ds_flash_review2_fr \
    --over ../../bake-llm-authored-review-free --preset balanced-cap77 --gpu --files "$(cat $D/flash_files.re)"
../../venv-gpu/bin/python llm_variant.py ../../bake ../../bake-llm-authored-review2 $L/run_ds_authored_review2 --fr-runs $L/run_ds_authored_review2_fr \
    --over ../../bake-llm-review2-additive --preset authored-only --gpu --files "$(cat $D/authored_files.re)"
```

### A light layer of the voice back on top (llm-authored-voice15)

The LLM alone misses what is only in the voice. Preset `authored-voice15` is `authored-only` with 15% of
Audio2Emotion's track added (less on the channels a line damps), for every speaker of the posed conversations but
Verso, whose low voice Audio2Emotion hears as sadness throughout:

```bash
../../venv-gpu/bin/python llm_variant.py ../../bake ../../bake-llm-authored-voice15 $L/run_ds_authored_review2 --fr-runs $L/run_ds_authored_review2_fr \
    --over ../../bake-llm-authored-review2 --preset authored-voice15 --gpu --files '^(?!.*_Verso(_|$))'
```

Over the 1,467 English lines it changes, it adds 0.04 of sadness and 0.02 of fear on average and little else
(most voices read as sadness most of the time), the mean strongest channel goes from 0.46 to 0.50, and a smile-led
line gets 0.03 of a dark channel on average, 0.15 at most.

### More of the voice, held to the authored level (llm-authored-voice33-level)

`authored-voice33` is the same with 33% of Audio2Emotion's track. Added plainly it makes the lines stronger rather
than closer to the voice: over the 637 companion lines of the relationship scenes the mean strongest channel goes
from 0.50 (LLM alone) to 0.54 at 15% and 0.57 at 33%, and 45% of the lines end above the strongest weight the LLM
gave them. `authored-voice33-level` adds `"ceiling": "llm"`: a frame over the line's strongest authored weight
shrinks as a whole to it. The voice then shifts the mix (the lead channel differs from the LLM's on 8% of frames,
13% in the level 6 and 7 scenes) and lifts quiet moments, and the strength stays that of the LLM alone (0.51).
Bake it like voice15, with `--preset authored-voice33-level` into its own folder.

## Speed

The system message (instructions, the ~100k-token script, the answer format) is identical for every request.
Qwen4 is a hybrid recurrent model, so llama-server cannot roll its cache back to a shared prefix; plain prompt
caching re-read the whole script for every conversation (about 2.5 minutes each). `overtone_run.py` processes it
once, saves the slot to a file (3.1 GB) and restores it before each conversation (about 2 s), so a conversation
costs only its own tokens. At `--effort low` that is about 250 written tokens and 5 seconds per line.

## The mix (mix.json)

See `llm_variant.py`'s docstring for the formula. Per preset:

| setting | what it does |
| --- | --- |
| `blend` | `additive` (balanced): the audio at `audio_weight` plus the LLM times `llm_scale`; `average`: a weighted average, which mutes both; `motion`: see `audio_motion` |
| `audio_weight`, `llm_scale` | additive only. The LLM's prompt scale is soft (0.3 = clearly visible) while Audio2Emotion's top channel sits near 0.85, so `llm_scale` 2 puts them on one scale |
| `llm_weight` | average only: 0 = Audio2Emotion only (as shipped), 1 = the LLM only |
| `follow_trust` | average only: how far each line's own `audio_trust` (from the LLM) replaces `llm_weight`: 0 ignores it, 1 uses it alone |
| `damp` | how much of the audio channels the LLM flags as misread is removed (0 to 1) |
| `damp_hard` | the same for the channels `strengthen.py` names in a line's `damp_hard` (default 0.75) |
| `audio_motion` | blend `motion`: instead of mixing levels, the LLM sets the level and the audio only adds its rise and fall around its own average, scaled by `audio_motion` |
| `intensity` | multiplies the final mix |
| `llm_gain`, `audio_gain` | per-channel multipliers on either side, e.g. `{"cheekiness": 1.5}` |
| `min_confidence` | lines the LLM is less sure of keep the shipped bake |
| `phrase_blend_seconds` | crossfade between the LLM's phrases |
| `snap_to_pauses` | seconds: a phrase boundary this close to a pause in the voice moves into the pause |
| `use_after` | after the speech, the face moves to the LLM's "after" expression (the mod holds it briefly) |
| `cap` | ceiling for every channel |
| `cap_keeps_shape` | a frame whose strongest channel is over the cap is scaled down as a whole, instead of each channel being cut off at it |
