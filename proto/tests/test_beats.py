"""beats.py's FindGazeBeats port against the original C++ (Better Facial Animations), on real lines.

  python test_beats.py <harness binary> [lines]

The harness is gaze_director.cc built with a main that reads float32 pcm and emotion files and prints the beats
(see the build line in RECON.md). Every line must give the same beats: same count and kinds, times within 1 ms,
moods within 1e-3.
"""
import json
import pathlib
import random
import subprocess
import sys
import tempfile

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE.parent))
import beats  # noqa: E402
import bfa_e33 as B  # noqa: E402


def main():
    harness = sys.argv[1]
    count = int(sys.argv[2]) if len(sys.argv) > 2 else 60
    keys = sorted(json.loads((ROOT / "bake/en/manifest.json").read_text()))
    random.Random(7).shuffle(keys)
    worst, total = 0.0, 0
    with tempfile.TemporaryDirectory() as tmp:
        for key in keys[:count]:
            with np.load(ROOT / "bake/en" / f"{key}.npz") as z:
                emotion = z["emotion"].astype(np.float32)
            pcm = B.load_pcm(ROOT / "proto/wav-all/en" / f"{key}.wav").astype(np.float32)
            pcm_f, emo_f = pathlib.Path(tmp, "p.f32"), pathlib.Path(tmp, "e.f32")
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
    print(f"ok: {count} lines, {total} beats identical to the C++ (worst difference {worst:.2g})")


if __name__ == "__main__":
    main()
