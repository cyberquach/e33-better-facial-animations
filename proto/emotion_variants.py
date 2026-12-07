"""Two ways to keep emotion from blurring the words, baked side by side for comparison in game.

Audio2Emotion reads most of this game as sad, and sadness in Audio2Face-3D damps articulation: on 16 strong lines
the lips close on m/b/p less than half as much and round on oo/w 40% less, with the upper lip rolled in throughout.
The game itself has no per-line emotion to use instead (every dialogue line is authored Neutral 0.2).

  half   the whole line through V3 again with the emotion track at --scale (0.5): face and mouth both milder.
  split  V3 again with no emotion. The mouth and jaw take their movement from that run and only the slow part of
         what emotion does to them (stored bake minus no-emotion run, Gaussian low-pass, sigma --slow seconds): a
         held frown or pressed lips stay, the phonemes are emotion-free. Eyes, brows, cheeks, nose stay as baked.

Each run covers the line plus --tail seconds of silence with the line's (tail-extended) emotion track, which gives the
same frame count as the tail bake, so tongue, beats and everything else are reused from it unchanged.

  source ../venv-gpu/bin/gpu-env
  ../venv-gpu/bin/python emotion_variants.py ../bake ../bake-split ../bake-half [--gpu] [--jobs 10] [--limit N]

Writes bake-split/<lang>/... and bake-half/<lang>/...: the source npz with `arkit` replaced and meta "variant";
manifest.json, beats.json and faces.json copied. Then: pack.py --bake ../bake-split --out <folder>.
"""
import os

for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "1")

import argparse  # noqa: E402
import concurrent.futures as cf  # noqa: E402
import json  # noqa: E402
import multiprocessing as mp  # noqa: E402
import pathlib  # noqa: E402
import shutil  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402

import numpy as np  # noqa: E402
from scipy.ndimage import gaussian_filter1d  # noqa: E402

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import bake  # noqa: E402
import bfa_e33 as B  # noqa: E402

FACES = ("Claire", "Mark")
IDENTITY = {"Claire": 0, "Mark": 2}
_T = {}


def _init(wav_root, tail, scale, slow, gpu):
    import onnxruntime as ort
    bake._init_worker()
    so = ort.SessionOptions()
    so.intra_op_num_threads = 1
    so.inter_op_num_threads = 1
    so.log_severity_level = 3
    prov = [("CUDAExecutionProvider", {"cudnn_conv_algo_search": "HEURISTIC"}), "CPUExecutionProvider"] if gpu \
        else ["CPUExecutionProvider"]
    sess = ort.InferenceSession(str(B.A2F / "models/v3/network_fp16.onnx"), so, providers=prov)
    outs = sess.get_outputs()
    arkit = [n.decode() for n in np.load(B.SDK / "bs_skin_Claire.npz")["poseNames"]][1:]
    _T.update(sess=sess, names=[outs[0].name, outs[2].name, outs[3].name], wav=pathlib.Path(wav_root), tail=tail,
              scale=scale, slow=slow, mouth=[i for i, n in enumerate(arkit) if n.startswith(("jaw", "mouth"))])


def coeff_for(pcm, emotion, face_i):
    seg = np.concatenate([pcm, np.zeros(int(_T["tail"] * B.SR), np.float32)])
    skin, _ = bake.v3_line(_T["sess"], _T["names"], {"pcm": seg, "emotion": emotion, "identity": IDENTITY[FACES[face_i]]})
    face = bake._W["faces"][face_i]
    return (skin.astype(np.float64) - face["rest"][None, :B.N_SKIN]) @ face["proj"].T.astype(np.float64)


def fit(a, frames):
    """Rows trimmed or edge-padded to `frames` (the runs can differ from the tail bake by a frame of rounding)."""
    return a[:frames] if len(a) >= frames else np.concatenate([a, np.repeat(a[-1:], frames - len(a), axis=0)])


def _group(face_i, jobs):
    """jobs: (src npz, wav, split out, half out) of one face, similar lengths -> [(src, error or None)]."""
    loaded, results = [], []
    for src, wav, out_split, out_half in jobs:
        try:
            z = dict(np.load(src))
            emotion = z["emotion"].astype(np.float32)
            pcm = B.load_pcm(wav)
            none = coeff_for(pcm, np.zeros_like(emotion), face_i)
            half = coeff_for(pcm, emotion * _T["scale"], face_i)
            loaded.append((src, z, none, half, out_split, out_half))
        except Exception as e:
            results.append((str(src), f"{type(e).__name__}: {e}"))
    if not loaded:
        return results
    solver = bake._W["solvers"][face_i]
    solved = solver.solve_coeff_many([x[2] for x in loaded] + [x[3] for x in loaded])
    n = len(loaded)
    for k, (src, z, _, _, out_split, out_half) in enumerate(loaded):
        try:
            stored = z["arkit"].astype(np.float32)
            frames = len(stored)
            none = fit(solved[k][0].astype(np.float32), frames)
            half = fit(solved[n + k][0].astype(np.float32), frames)
            mouth = _T["mouth"]
            split = stored.copy()
            slow = gaussian_filter1d(stored[:, mouth] - none[:, mouth], _T["slow"] * B.FPS3, axis=0, mode="nearest")
            split[:, mouth] = np.clip(none[:, mouth] + slow, 0, 1)
            for out, arkit, variant in ((out_split, split, f"split (slow {_T['slow']} s)"),
                                        (out_half, half, f"half (emotion x{_T['scale']})")):
                meta = json.loads(str(z["meta"]))
                meta["variant"] = variant
                arrays = dict(z, arkit=arkit.astype(np.float16), meta=np.array(json.dumps(meta)))
                out.parent.mkdir(parents=True, exist_ok=True)
                tmp = out.parent / (out.name + ".tmp.npz")
                np.savez_compressed(tmp, **arrays)
                tmp.replace(out)
            results.append((str(src), None))
        except Exception as e:
            results.append((str(src), f"{type(e).__name__}: {e}"))
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("bake", type=pathlib.Path)
    ap.add_argument("split", type=pathlib.Path)
    ap.add_argument("half", type=pathlib.Path)
    ap.add_argument("--wav", type=pathlib.Path, default=pathlib.Path(__file__).resolve().parent / "wav-all")
    ap.add_argument("--langs", nargs="+", default=["en", "fr-FR"])
    ap.add_argument("--jobs", type=int, default=10)
    ap.add_argument("--group", type=int, default=32)
    ap.add_argument("--tail", type=float, default=1.0)
    ap.add_argument("--scale", type=float, default=0.5, help="emotion strength of the half variant")
    ap.add_argument("--slow", type=float, default=0.15, help="seconds: sigma of the low-pass on emotion's mouth pose")
    ap.add_argument("--gpu", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    t_start = time.time()

    by_face = {0: [], 1: []}
    for lang in a.langs:
        man = json.loads((a.bake / lang / "manifest.json").read_text())
        for key, meta in man.items():
            src = a.bake / lang / (key + ".npz")
            out_split, out_half = a.split / lang / (key + ".npz"), a.half / lang / (key + ".npz")
            if out_split.exists() and out_half.exists():
                continue
            by_face[FACES.index(meta["face"])].append((src, a.wav / lang / (key + ".wav"), out_split, out_half))
        for out in (a.split, a.half):
            (out / lang).mkdir(parents=True, exist_ok=True)
            for name in ("beats.json",):
                if (a.bake / lang / name).exists():
                    shutil.copy2(a.bake / lang / name, out / lang / name)
    for out in (a.split, a.half):
        if (a.bake / "faces.json").exists():
            shutil.copy2(a.bake / "faces.json", out / "faces.json")
    if a.limit:
        for f in by_face:
            by_face[f] = by_face[f][:a.limit]
    n = sum(map(len, by_face.values()))
    print(f"{n} lines [{time.time() - t_start:.0f}s]", flush=True)

    done, errors, last = 0, [], 0.0
    with cf.ProcessPoolExecutor(a.jobs, mp_context=mp.get_context("spawn"), initializer=_init,
                                initargs=(str(a.wav), a.tail, a.scale, a.slow, a.gpu)) as pool:
        futs = []
        for face_i, jobs in by_face.items():
            jobs.sort(key=lambda j: j[0].stat().st_size)  # similar lengths solve together
            futs += [pool.submit(_group, face_i, jobs[i:i + a.group]) for i in range(0, len(jobs), a.group)]
        for f in cf.as_completed(futs):
            for src, err in f.result():
                done += 1
                if err:
                    errors.append((src, err))
            if time.time() - last > 20:
                last = time.time()
                el = last - t_start
                print(f"{done}/{n} [{el:.0f}s, ~{el / max(done, 1) * (n - done) / 60:.1f} min left]", flush=True)
    for src, err in errors[:20]:
        print(f"error {src}: {err}", file=sys.stderr)
    for out in (a.split, a.half):
        bake.rebuild_manifests(out, a.langs)
    print(f"{done - len(errors)} lines, {len(errors)} errors [{time.time() - t_start:.0f}s]")


if __name__ == "__main__":
    main()
