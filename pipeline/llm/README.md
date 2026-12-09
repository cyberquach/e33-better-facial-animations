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
| `audio_motion` | blend `motion`: instead of mixing levels, the LLM sets the level and the audio only adds its rise and fall around its own average, scaled by `audio_motion` |
| `intensity` | multiplies the final mix |
| `llm_gain`, `audio_gain` | per-channel multipliers on either side, e.g. `{"cheekiness": 1.5}` |
| `min_confidence` | lines the LLM is less sure of keep the shipped bake |
| `phrase_blend_seconds` | crossfade between the LLM's phrases |
| `snap_to_pauses` | seconds: a phrase boundary this close to a pause in the voice moves into the pause |
| `use_after` | after the speech, the face moves to the LLM's "after" expression (the mod holds it briefly) |
| `cap` | ceiling for every channel |
