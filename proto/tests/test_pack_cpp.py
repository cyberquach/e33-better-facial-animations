"""Check the player's C++ pack reader (dist/next/src/pack.hpp) against the bake.

  python test_pack_cpp.py [pack folder] [lines per language] [bake folder] [tongue map] [languages]

Builds pack_dump.cpp for this machine, runs it on a spread of lines and compares every curve value it prints with
curves computed straight from the bake (the same reference test_pack.py uses).
"""
import json
import pathlib
import subprocess
import sys
import tempfile

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_pack  # noqa: E402

ROOT = HERE.parents[1]
SOURCE = ROOT / "dist/next/src"


def main():
    folder = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist/next/BetterFacialAnimations/data"
    per_language = int(sys.argv[2]) if len(sys.argv) > 2 else 20
    with tempfile.TemporaryDirectory() as build:
        tool = pathlib.Path(build) / "pack_dump"
        subprocess.run(["clang++", "-std=c++20", "-O1", "-Wall", "-Wextra", f"-I{SOURCE}", str(HERE / "pack_dump.cpp"),
                        "-o", str(tool)], check=True)
        worst, lines, beat_count = 0.0, 0, 0
        for lang in test_pack.LANGUAGES:
            keys = sorted(json.loads((test_pack.BAKE / lang / "manifest.json").read_text()))
            beats = test_pack.expected_beats(lang)
            chosen = keys[:: max(1, len(keys) // per_language)]
            out = subprocess.run([str(tool), str(folder / f"{lang}.bfa"), *[key.lower() for key in chosen]],
                                 check=True, capture_output=True, text=True).stdout.splitlines()
            assert out[0].split()[1] == str(len(keys)), out[0]
            assert out[-1] == "ok", out[-1]
            curves = [row.split()[1] for row in out if row.startswith("curve ")]
            at = 1 + len(curves)
            for key in chosen:
                _, name, frames, speech, tongue, count = out[at].split()
                got_beats = [[float(x) for x in row.split()] for row in out[at + 1:at + 1 + int(count)]]
                assert test_pack.same_beats(got_beats, beats.get(key.lower(), [])), key
                beat_count += int(count)
                at += int(count)
                assert int(tongue) == test_pack.expected_tongue(test_pack.BAKE / lang / f"{key}.npz"), key
                assert name == key.lower()
                assert int(speech) == test_pack.expected_speech_frames(test_pack.BAKE / lang / f"{key}.npz"), key
                got = np.array([row.split() for row in out[at + 1:at + 1 + int(frames)]], dtype=float)
                want = test_pack.expected_curves(test_pack.BAKE / lang / f"{key}.npz", curves)
                assert got.shape == want.shape, (key, got.shape, want.shape)
                worst = max(worst, float(np.abs(got - want).max()))
                at += 1 + int(frames)
                lines += 1
    assert worst <= test_pack.ALLOWED, f"worst curve error {worst:.4f} > {test_pack.ALLOWED}"
    print(f"ok: {lines} lines read by pack.hpp within {test_pack.ALLOWED} of the bake (worst {worst:.4f}), {beat_count} beats")


if __name__ == "__main__":
    main()
