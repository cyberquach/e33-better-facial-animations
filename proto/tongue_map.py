"""Audio2Face-3D tongue motion (tongue.py's arrays in a baked line) -> the game's CTRL_expressions_tongue* curves.

The game's tongue already rides on the jaw, and about half of V3's tongue motion is just following the jaw. So per face
(Claire, Mark) a linear fit of each tongue feature on V3's jaw keypoints is removed first; what remains is the tongue's
own articulation (tip lifting for t/d/l/n, body raising for k/g, tip forward for th). Then:

  tip relative to body, up / down    -> tongueTipUp / tongueTipDown
  body, up / down                    -> tongueUp / tongueDown
  tip, forward / back                -> tongueOut / tongueIn

each scaled so the 99th percentile over the bake reaches TARGET (conservative; tuned by eye in game).

  python tongue_map.py ../bake [--lines 600]    # fit -> tongue_map.json next to this file
"""
import argparse
import json
import pathlib
import random

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
FIT = HERE / "tongue_map.json"
P = "CTRL_expressions_"
CURVES = [P + "tongueTipUp", P + "tongueTipDown", P + "tongueUp", P + "tongueDown", P + "tongueOut", P + "tongueIn"]
# Value the 99th percentile of each movement reaches. The tongue is mostly hidden behind the teeth, but tongueOut
# pushes it past the lips: kept small.
TARGET = {"tongueTipUp": 0.8, "tongueTipDown": 0.4, "tongueUp": 0.5, "tongueDown": 0.3, "tongueOut": 0.2, "tongueIn": 0.3}


def _design(jaw):
    return np.c_[np.asarray(jaw, np.float64), np.ones(len(jaw))]


def _signals(z, fit):
    """Jaw-free (tip relative to body, body, tip forward) per frame, 0 at rest (silence)."""
    res = np.asarray(z["tongue"], np.float64) - _design(z["tongue_jaw"]) @ np.asarray(fit["beta"])
    return np.stack([res[:, 0] - res[:, 2], res[:, 2], res[:, 1]], 1) - np.asarray(fit.get("rest", 0.0))


def load(path=FIT):
    """The fit tongue_map.py wrote, or None if there is none yet."""
    path = pathlib.Path(path)
    return json.loads(path.read_text()) if path.exists() else None


def values(npz, mapping):
    """A line's CURVES values [frames x len(CURVES)], 0..1, or None when the line has no tongue data (or no fit)."""
    z = npz if hasattr(npz, "files") else np.load(npz)
    if mapping is None or "tongue" not in z.files:
        return None
    fit = mapping.get(json.loads(str(z["meta"]))["face"])
    if fit is None:
        return None
    s = _signals(z, fit)
    out = np.zeros((len(s), len(CURVES)))
    for k, (pos, neg) in enumerate(((0, 1), (2, 3), (4, 5))):
        out[:, pos] = np.clip(s[:, k] / fit["scale"][pos], 0, 1) * TARGET[CURVES[pos][len(P):]]
        out[:, neg] = np.clip(-s[:, k] / fit["scale"][neg], 0, 1) * TARGET[CURVES[neg][len(P):]]
    return out


def fit(bake, lines=600, seed=0):
    """Per face: the jaw fit (beta) and the 99th percentile of each jaw-free movement (scale)."""
    by_face = {}
    for lang in ("en", "fr-FR"):
        manifest = bake / lang / "manifest.json"
        if manifest.exists():
            for key, meta in json.loads(manifest.read_text()).items():
                by_face.setdefault(meta["face"], []).append(bake / lang / f"{key}.npz")
    rng = random.Random(seed)
    result = {}
    for face, paths in sorted(by_face.items()):
        rng.shuffle(paths)
        F, J, ends = [], [], []
        for p in paths:
            with np.load(p) as z:
                if "tongue" in z.files:
                    F.append(z["tongue"].astype(np.float64))
                    J.append(z["tongue_jaw"])
                    ends.append(len(F[-1]) - 1)  # the tail's last frame: silence
            if len(F) >= lines:
                break
        if not F:
            continue
        F, J = np.concatenate(F), np.concatenate(J)
        X = _design(J)
        beta = np.linalg.solve(X.T @ X + 1e-6 * np.eye(X.shape[1]), X.T @ F)
        explained = 1 - (F - X @ beta).var(0) / F.var(0)
        last = np.cumsum([e + 1 for e in ends]) - 1
        rest = np.median(_signals({"tongue": F[last], "tongue_jaw": J[last]}, {"beta": beta}), 0)
        s = _signals({"tongue": F, "tongue_jaw": J}, {"beta": beta, "rest": rest})
        scale = []
        for k in range(3):
            scale += [float(np.percentile(np.maximum(s[:, k], 0), 99)) or 1.0,
                      float(np.percentile(np.maximum(-s[:, k], 0), 99)) or 1.0]
        result[face] = {"beta": beta.tolist(), "rest": rest.tolist(), "scale": scale, "frames": len(F),
                        "jaw_explains": [round(float(e), 3) for e in explained]}
        print(f"{face}: {len(F)} frames; jaw explains {np.round(explained, 2).tolist()} of (tip up, tip fwd, body up); "
              f"99th percentiles {np.round(scale, 3).tolist()}")
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("bake", type=pathlib.Path)
    ap.add_argument("--lines", type=int, default=600)
    ap.add_argument("--out", type=pathlib.Path, default=FIT)
    a = ap.parse_args()
    a.out.write_text(json.dumps(fit(a.bake, a.lines), indent=1))
    print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
