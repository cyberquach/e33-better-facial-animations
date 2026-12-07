"""Write what the player should read back from the packs, for test_pack.lua.

  python expected.py <out file> [lines per language]

For a spread of lines per language: the key, frame count, expression, and every mouth curve sampled at every frame,
recomputed from the bake (not from the pack). Also lists every manifest key so the test can check none is missing.
"""
import json
import pathlib
import sys

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import pack_v1 as pack  # noqa: E402


def main():
    out = open(sys.argv[1], "w")
    per_language = int(sys.argv[2]) if len(sys.argv) > 2 else 40
    curves, matrix, arkit = pack.MAPPING_TABLES
    for lang in ("en", "fr-FR"):
        bake = pack.ROOT / "bake" / lang
        keys = sorted(json.loads((bake / "manifest.json").read_text()))
        for key in keys:
            out.write(f"key {lang} {key.lower()}\n")
        for key in keys[:: max(1, len(keys) // per_language)]:
            with np.load(bake / f"{key}.npz") as baked:
                values = pack.to_curves(baked["arkit"].astype(np.float32), matrix, curves, arkit)
                expression = json.loads(str(baked["meta"]))["expression"]
            out.write(f"line {lang} {key.lower()} {len(values)} {expression['value']} {expression['strength']:.4f}\n")
            for name, column in zip(curves, values.T):
                out.write(f"curve {name} {' '.join(f'{v:.4f}' for v in column)}\n")
    out.write(f"tolerance {pack.TOLERANCE + 0.5 / 255 + pack.STILL}\n")


if __name__ == "__main__":
    main()
