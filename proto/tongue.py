"""Add the tongue to every baked line.

The first bake kept Audio2Face-3D's skin and jaw but not its tongue. This runs V3 again on each line's speech plus the
same silent tail tails.py baked (so frame counts match), with the line's stored emotion, and adds per frame:

  tongue        (frames, 3) f32  tongue motion in the head, A2F units: tip up, tip forward, body up
  tongue_jaw    (frames, 10) f32 V3's jaw keypoint motion from the same run (5 points x up, forward)
  tongue_coeff  (frames, 10) f32 V3's tongue PCA coefficients (to redefine the features without running V3)

tongue_map.py turns these into the game's CTRL_expressions_tongue* curves.

  venv-gpu/bin/python tongue.py ../bake-tail [--jobs 16] [--gpu] [--only REGEX] [--limit N]

Files are rewritten in place (atomically); lines that already have a tongue are skipped.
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

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import bake  # noqa: E402
import bfa_e33 as B  # noqa: E402

FACES = ("Claire", "Mark")
IDENTITY = {"Claire": 0, "Mark": 2}
EDGE = 30  # vertices averaged for the tip (most forward) and the body (highest)

_T = {}


def tongue_regions(face):
    """Vertex indices of the tongue tip (most forward, +y) and body top (highest, +z), Skyrim axes."""
    v = face["tongue_verts"]
    return np.argsort(v[:, 1])[-EDGE:], np.argsort(v[:, 2])[-EDGE:]


def _init(wav_root, tail, gpu):
    import onnxruntime as ort
    so = ort.SessionOptions()
    so.intra_op_num_threads = 1
    so.inter_op_num_threads = 1
    so.log_severity_level = 3
    prov = [("CUDAExecutionProvider", {"cudnn_conv_algo_search": "HEURISTIC"}), "CPUExecutionProvider"] if gpu \
        else ["CPUExecutionProvider"]
    sess = ort.InferenceSession(str(B.A2F / "models/v3/network_fp16.onnx"), so, providers=prov)
    outs = sess.get_outputs()
    faces = B.read_direct3(B.A2F / "dist/A2FDirect3.bin")
    _T.update(sess=sess, names=[outs[1].name, outs[2].name, outs[3].name], wav_root=pathlib.Path(wav_root),
              tail=tail, faces=faces, regions=[tongue_regions(f) for f in faces])


def tongue_of(path, wav):
    z = dict(np.load(path))
    meta = json.loads(str(z["meta"]))
    face_i = FACES.index(meta["face"])
    face = _T["faces"][face_i]
    pcm = np.concatenate([B.load_pcm(wav), np.zeros(int(_T["tail"] * B.SR), np.float32)])
    frames = -(-len(pcm) * B.FPS3 // B.SR)
    if frames != len(z["arkit"]):
        raise ValueError(f"{frames} frames with a {_T['tail']} s tail, the bake has {len(z['arkit'])}")
    out, jaw_eyes = bake.v3_line(_T["sess"], _T["names"],
                                 {"pcm": pcm, "emotion": z["emotion"].astype(np.float32), "identity": IDENTITY[meta["face"]]})
    rest = face["rest"][None, B.N_SKIN:B.N_SKIN + B.N_TONGUE]
    coeff = (out.astype(np.float64) - rest) @ face["tongue_proj"].T.astype(np.float64)  # (frames, 10)
    tip, top = _T["regions"][face_i]
    move = lambda idx: np.einsum("fk,vkc->fc", coeff, face["tongue_basis"][idx].astype(np.float64)) / len(idx)
    t, b = move(tip), move(top)
    z["tongue"] = np.stack([t[:, 2], t[:, 1], b[:, 2]], 1).astype(np.float32)
    z["tongue_jaw"] = jaw_eyes[:, :15].reshape(-1, 5, 3)[:, :, 1:].reshape(-1, 10).astype(np.float32)
    z["tongue_coeff"] = coeff.astype(np.float32)
    tmp = path.parent / (path.name + ".tmp.npz")
    np.savez_compressed(tmp, **z)
    tmp.replace(path)


def _job(paths):
    results = []
    for path, wav in paths:
        try:
            tongue_of(path, wav)
            results.append((str(path), None))
        except Exception as e:
            results.append((str(path), f"{type(e).__name__}: {e}"))
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("bake", type=pathlib.Path)
    ap.add_argument("--wav", type=pathlib.Path, default=pathlib.Path(__file__).resolve().parent / "wav-all")
    ap.add_argument("--langs", nargs="+", default=["en", "fr-FR"])
    ap.add_argument("--jobs", type=int, default=16)
    ap.add_argument("--tail", type=float, default=1.0, help="must match tails.py --tail")
    ap.add_argument("--gpu", action="store_true")
    ap.add_argument("--only", default="")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    t_start = time.time()
    todo = []
    for lang in a.langs:
        for path in sorted((a.bake / lang).rglob("*.npz")):
            if path.name.endswith(".tmp.npz"):
                continue
            key = str(path.relative_to(a.bake / lang))[:-4]
            if a.only and not re.search(a.only, key):
                continue
            with np.load(path) as z:
                if "tongue" in z.files:
                    continue
            todo.append((path, a.wav / lang / (key + ".wav")))
    if a.limit:
        todo = todo[:a.limit]
    print(f"{len(todo)} lines to give a tongue [{time.time() - t_start:.0f}s]", flush=True)
    done, errors, last = 0, [], 0.0
    with cf.ProcessPoolExecutor(a.jobs, mp_context=mp.get_context("spawn"), initializer=_init,
                                initargs=(str(a.wav), a.tail, a.gpu)) as pool:
        futs = [pool.submit(_job, todo[i:i + 16]) for i in range(0, len(todo), 16)]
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
    print(f"tongue for {done - len(errors)} lines, {len(errors)} errors [{time.time() - t_start:.0f}s]")


if __name__ == "__main__":
    main()
