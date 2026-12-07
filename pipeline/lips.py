"""Add to every baked line what Audio2Face-3D's own lips are doing.

The ARKit solve does not say when the lips meet. On m/b/p the Mark face shuts its jaw and presses its lips, which the
game's faces follow; the Claire face (every female speaker) brings its lips together over a jaw that is still about
8% open, and the solve explains that with press and roll poses that close nothing on a MetaHuman, never with
mouthClose (NVIDIA's mouthClose pose hardly moves the lips: 0.000 in the whole bake). In game the jaw then holds the
lips apart on every m, b and p. What Audio2Face meant is in its skin, so this reads it there, from the line's stored
skin coefficients:

  lip_gap      (frames,) f16  opening between the upper and the lower lip at the middle of the mouth, in units of
                              what a full jawOpen parts them by (2.5 to 3 cm). 0 is the lips as they lie at rest
                              (together), below 0 pressed.
  upper_lip    (frames,) f16  how far the upper lip has come down from rest towards the lower, in the same units;
                              below 0 it is raised. Both lips move to shut the mouth on m/b/p; on f/v and on
                              t, d, s the upper lip stays or lifts.

pack.py brings the lips of the game's faces as near each other as lip_gap says (see "Lips where Audio2Face has them"
there); upper_lip is for looking into what the lips do.

  venv-gpu/bin/python lips.py ../bake [--langs en fr-FR] [--jobs 16] [--only REGEX] [--limit N] [--again]

Files are rewritten in place (atomically); lines that already have both are skipped unless --again. No network
is run: seconds per thousand lines.
"""
import os

for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "1")

import argparse  # noqa: E402
import concurrent.futures as cf  # noqa: E402
import json  # noqa: E402
import multiprocessing as mp  # noqa: E402
import pathlib  # noqa: E402
import re  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402

import numpy as np  # noqa: E402

FACES = ("Claire", "Mark")
BAND = 0.04   # of the face's width: how near the middle of the mouth a vertex has to be
RIDES = 0.6   # of the largest jawOpen motion: a vertex moving at least this much rides the jaw (lower lip, chin)
STAYS = 0.25  # and one moving less than this does not (upper lip, nose)
PAIRS = 6     # closest lower/upper pairs used: where the lips touch

ARRAYS = ("lip_gap", "upper_lip")

_L = {}


def lip_rows(face, bs_npz, best_axes):
    """(2, k): the rows that turn a frame's skin coefficients into its lip_gap and upper_lip.

    Lower-lip vertices ride the jaw and upper-lip vertices do not; where one of each lie against each other at rest
    is where the lips touch. The gap is how far such a pair has parted along the direction jawOpen parts it, over
    the distance a full jawOpen parts it by; the upper lip's share of that is upper_lip.
    """
    with np.load(bs_npz) as z:
        neutral = z["neutral"].astype(np.float64)
        jaw = z["jawOpen"].astype(np.float64)
    perm, signs = best_axes(neutral, face["verts"].astype(np.float64))  # the face is in Skyrim axes, the pose in the SDK's
    verts = face["verts"].astype(np.float64)
    moving = face["midx"]
    jaw = (jaw[:, perm] * signs)[moving]
    reach = np.linalg.norm(jaw, axis=1)
    across = verts[moving, 0]
    middle = np.abs(across - np.median(across)) < BAND * (across.max() - across.min())
    lower = np.flatnonzero(middle & (reach > RIDES * reach.max()))
    upper = np.flatnonzero(middle & (reach < STAYS * reach.max()))
    apart = np.linalg.norm(verts[moving[lower]][:, None] - verts[moving[upper]][None], axis=2)  # (lower, upper)
    nearest = apart.argmin(axis=1)
    closest = np.argsort(apart.min(axis=1))[:PAIRS]
    lower, upper = lower[closest], upper[nearest[closest]]
    parts = jaw[lower] - jaw[upper]                            # (pairs, 3): what a full jawOpen does to each pair
    full = np.linalg.norm(parts, axis=1)
    towards = (parts / full[:, None])[:, None, :]              # (pairs, 1, 3): the way the lower lip leaves the upper
    basis = face["basis"].astype(np.float64)                   # (moving vertices, k, 3)
    gap = (((basis[lower] - basis[upper]) * towards).sum(axis=2) / full[:, None]).mean(axis=0)
    upper_lip = ((basis[upper] * towards).sum(axis=2) / full[:, None]).mean(axis=0)
    return np.stack([gap, upper_lip])


def _init():
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import bfa_e33 as B
    faces = B.read_direct3(B.A2F / "dist/A2FDirect3.bin")  # [Claire, Mark]
    for name, face in zip(FACES, faces):
        _L[name] = lip_rows(face, B.SDK / f"bs_skin_{name}.npz", B.best_axes)


def add_lips(path):
    z = dict(np.load(path))
    meta = json.loads(str(z["meta"]))
    lips = z["coeff"].astype(np.float64) @ _L[meta["face"]].T  # (frames, 2)
    if len(lips) != len(z["arkit"]):
        raise ValueError(f"{len(lips)} frames of skin for {len(z['arkit'])} of weights")
    for name, values in zip(ARRAYS, lips.T):
        z[name] = values.astype(np.float16)
    tmp = path.parent / (path.name + ".tmp.npz")
    np.savez_compressed(tmp, **z)
    tmp.replace(path)


def _job(paths):
    results = []
    for path in paths:
        try:
            add_lips(path)
            results.append((str(path), None))
        except Exception as e:
            results.append((str(path), f"{type(e).__name__}: {e}"))
    return results


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("bake", type=pathlib.Path)
    ap.add_argument("--langs", nargs="+", default=["en", "fr-FR"])
    ap.add_argument("--jobs", type=int, default=16)
    ap.add_argument("--only", default="")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--again", action="store_true", help="also lines that already have their lips read")
    a = ap.parse_args()
    t_start = time.time()
    todo = []
    for lang in a.langs:
        for path in sorted((a.bake / lang).rglob("*.npz")):
            if path.name.endswith(".tmp.npz"):
                continue
            if a.only and not re.search(a.only, str(path.relative_to(a.bake / lang))[:-4]):
                continue
            if not a.again:
                with np.load(path) as z:
                    if all(name in z.files for name in ARRAYS):
                        continue
            todo.append(path)
    if a.limit:
        todo = todo[:a.limit]
    print(f"{len(todo)} lines to read the lips of [{time.time() - t_start:.0f}s]", flush=True)
    done, errors, last = 0, [], 0.0
    with cf.ProcessPoolExecutor(a.jobs, mp_context=mp.get_context("spawn"), initializer=_init) as pool:
        futs = [pool.submit(_job, todo[i:i + 64]) for i in range(0, len(todo), 64)]
        for f in cf.as_completed(futs):
            for path, err in f.result():
                done += 1
                if err:
                    errors.append((path, err))
            if time.time() - last > 15:
                last = time.time()
                el = last - t_start
                print(f"{done}/{len(todo)} [{el:.0f}s, ~{el / max(done, 1) * (len(todo) - done) / 60:.1f} min left]", flush=True)
    for path, err in errors:
        print(f"error {path}: {err}", file=sys.stderr)
    print(f"lips read on {done - len(errors)} lines, {len(errors)} errors [{time.time() - t_start:.0f}s]")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
