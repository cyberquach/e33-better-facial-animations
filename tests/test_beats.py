"""beats.py's FindGazeBeats port against the original C++ (Better Facial Animations for Skyrim), on real lines.

  BEATS_HARNESS=<harness binary> pytest tests/test_beats.py

The harness is that mod's gaze_director.cc with beats_harness.cc as its main: it reads float32 pcm and emotion files
and prints the beats. With that mod's source in deps/bfa-skyrim:
  clang++ -std=c++20 -O1 -I deps/bfa-skyrim/include tests/beats_harness.cc deps/bfa-skyrim/src/animation/gaze_director.cc -o harness
Every line must give the same beats: same count and kinds, times within 1 ms, moods within 1e-3. Skipped without
the harness, the bake or the game's voice audio.
"""
import json
import os
import pathlib
import random
import subprocess

import numpy as np
import pytest

import beats
from conftest import ROOT

LINES = 60


def test_beats_match_the_original(tmp_path):
    harness = os.environ.get("BEATS_HARNESS")
    audio = ROOT / "pipeline/wav-all/en"
    if not harness or not (ROOT / "bake/en/manifest.json").exists() or not audio.exists():
        pytest.skip("needs BEATS_HARNESS, bake/en and pipeline/wav-all/en")
    import bfa_e33 as B  # needs the Audio2Face environment; only here
    keys = sorted(json.loads((ROOT / "bake/en/manifest.json").read_text()))
    random.Random(7).shuffle(keys)
    worst, total = 0.0, 0
    for key in keys[:LINES]:
        with np.load(ROOT / "bake/en" / f"{key}.npz") as z:
            emotion = z["emotion"].astype(np.float32)
        pcm = B.load_pcm(audio / f"{key}.wav").astype(np.float32)
        pcm_f, emo_f = tmp_path / "p.f32", tmp_path / "e.f32"
        pcm.tofile(pcm_f)
        emotion.tofile(emo_f)
        want = [list(map(float, row.split())) for row in
                subprocess.run([harness, str(pcm_f), str(emo_f)], capture_output=True, text=True, check=True).stdout.splitlines()]
        got = beats.find_beats(pcm, emotion)
        assert len(got) == len(want), f"{key}: {len(got)} beats, C++ has {len(want)}"
        for (t, k, r, e, m), w in zip(got, want):
            assert k == int(w[1]), f"{key}: kind {k} vs {w[1]}"
            diff = max(abs(t - w[0]), abs(r - w[2]), abs(e - w[3]))
            assert diff < 1e-3, f"{key}: times {t, r, e} vs {w[:4]}"
            mdiff = float(np.abs(np.asarray(m) - np.asarray(w[4:])).max())
            assert mdiff < 1e-3, f"{key}: moods differ by {mdiff}"
            worst = max(worst, diff, mdiff)
        total += len(got)
    assert total, "no beats found on any line"
