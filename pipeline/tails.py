"""Give every baked line a tail: the face settling after the voice stops.

The bake ends with the audio, mid-expression. Here Audio2Face-3D runs on the line's last seconds followed by silence,
with the line's last emotion held, so the mouth closes the way the network closes it and the face comes to rest in
that emotion (the player then holds it: "linger"). The tail is spliced onto the stored skin coefficients over the
overlap, and the whole line is solved to ARKit again.

  venv-gpu/bin/python tails.py ../bake ../bake-tail [--jobs 16] [--tail 1.0] [--context 1.5] [--only REGEX] [--limit N]

Per line, as bake.py writes it, plus meta "speech_seconds" (the audio) and "seconds" (audio + tail).
CPU by default (one thread per worker), so it can run beside the game at low priority; --gpu when the game is closed.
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

ALIGN = 1600  # samples: 6 frames at 60 fps, 3 emotion frames at 30 fps
FACES = ("Claire", "Mark")
IDENTITY = {"Claire": 0, "Mark": 2}  # the network's identity index for each face

_T = {}


def _init(wav_root, tail, context, gpu=False):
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
    _T.update(sess=sess, names=[outs[0].name, outs[2].name, outs[3].name], wav_root=pathlib.Path(wav_root),
              tail=tail, context=context)


def with_tail(z, wav, face_i, face_name):
    """Stored arrays + V3 over (last `context` s of audio + `tail` s of silence) -> extended coeff, jaw_eyes, emotion."""
    pcm = B.load_pcm(wav)
    coeff, jaw_eyes, e30 = z["coeff"].astype(np.float64), z["jaw_eyes"].astype(np.float32), z["emotion"].astype(np.float32)
    F = len(coeff)
    assert F == -(-len(pcm) * B.FPS3 // B.SR), f"{wav.name}: {len(pcm)} samples but {F} baked frames"
    s0 = max(0, len(pcm) - int(_T["context"] * B.SR)) // ALIGN * ALIGN
    f0, e0 = s0 * B.FPS3 // B.SR, s0 * B.FPS // B.SR
    seg = np.concatenate([pcm[s0:], np.zeros(int(_T["tail"] * B.SR), np.float32)])
    frames = -(-len(seg) * B.FPS3 // B.SR)
    emo = e30[e0:]
    emo = np.concatenate([emo, np.repeat(emo[-1:], frames // 2 + 2 - len(emo), axis=0)])  # last emotion held
    skin, ge = bake.v3_line(_T["sess"], _T["names"], {"pcm": seg, "emotion": emo, "identity": IDENTITY[face_name]})
    face = bake._W["faces"][face_i]
    new = (skin.astype(np.float64) - face["rest"][None, :B.N_SKIN]) @ face["proj"].T.astype(np.float64)
    # Over the overlap, move from the stored line (full context) to the tail run (cold start at s0) along a
    # smoothstep in its second half, so the splice has neither a jump nor the tail run's cold start.
    n = F - f0
    t = np.clip(np.linspace(-1, 1, n), 0, 1)[:, None]
    k = t * t * (3 - 2 * t)
    coeff_full = np.concatenate([coeff[:f0], coeff[f0:] * (1 - k) + new[:n] * k, new[n:]])
    jaw_full = np.concatenate([jaw_eyes[:f0], jaw_eyes[f0:] * (1 - k) + ge[:n] * k, ge[n:]])
    tail_e = (len(coeff_full) + 1) // 2 - len(e30)
    emo_full = np.concatenate([e30, np.repeat(e30[-1:], max(tail_e, 0), axis=0)])
    splice = float(np.abs(coeff[f0:] - new[:n])[-max(1, n // 4):].mean() / (np.abs(coeff).mean() + 1e-9))
    return coeff_full, jaw_full, emo_full, len(pcm) / B.SR, splice


def _group(face_i, jobs):
    """jobs: (src npz, wav, out npz) of one face -> [(out path, error or None, splice difference)]."""
    items, results = [], []
    for src, wav, out in jobs:
        try:
            z = np.load(src)
            meta = json.loads(str(z["meta"]))
            coeff, jaw, emo, speech, splice = with_tail(z, wav, face_i, FACES[face_i])
            meta["speech_seconds"] = round(speech, 4)
            meta["seconds"] = round(len(coeff) / B.FPS3, 4)
            meta["tail_splice"] = round(splice, 4)
            items.append({"path": out, "coeff": coeff, "jaw_eyes": jaw, "emotion": emo, "probs": z["a2e"],
                          "meta": meta})
        except Exception as e:
            results.append((str(out), f"{type(e).__name__}: {e}", None))
    if items:
        for path, err in bake._solve_group(face_i, items):
            results.append((path, err, None))
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("bake", type=pathlib.Path)
    ap.add_argument("out", type=pathlib.Path)
    ap.add_argument("--wav", type=pathlib.Path, default=pathlib.Path(__file__).resolve().parent / "wav-all")
    ap.add_argument("--langs", nargs="+", default=["en", "fr-FR"])
    ap.add_argument("--jobs", type=int, default=16)
    ap.add_argument("--group", type=int, default=32)
    ap.add_argument("--tail", type=float, default=1.0, help="seconds of silence after the speech")
    ap.add_argument("--context", type=float, default=1.5, help="seconds of speech the tail run starts from")
    ap.add_argument("--gpu", action="store_true", help="V3 on CUDA (source venv-gpu/bin/gpu-env first)")
    ap.add_argument("--only", default="")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    t_start = time.time()

    by_face = {0: [], 1: []}
    for lang in a.langs:
        for src in sorted((a.bake / lang).rglob("*.npz")):
            rel = src.relative_to(a.bake / lang)
            key = str(rel)[:-4]
            if a.only and not re.search(a.only, key):
                continue
            out = a.out / lang / rel
            if out.exists():
                continue
            face = json.loads(str(np.load(src)["meta"]))["face"]
            by_face[FACES.index(face)].append((src, a.wav / lang / (key + ".wav"), out))
    if a.limit:
        for f in by_face:
            by_face[f] = by_face[f][:a.limit]
    n = sum(map(len, by_face.values()))
    print(f"{n} lines to give tails [{time.time() - t_start:.0f}s]", flush=True)
    if (a.bake / "faces.json").exists():
        a.out.mkdir(parents=True, exist_ok=True)
        (a.out / "faces.json").write_text((a.bake / "faces.json").read_text())

    done, errors, last = 0, [], 0.0
    ctx = mp.get_context("spawn")
    with cf.ProcessPoolExecutor(a.jobs, mp_context=ctx, initializer=_init,
                                initargs=(str(a.wav), a.tail, a.context, a.gpu)) as pool:
        futs = []
        for face_i, jobs in by_face.items():
            jobs.sort(key=lambda j: j[0].stat().st_size)  # similar lengths solve together
            futs += [pool.submit(_group, face_i, jobs[i:i + a.group]) for i in range(0, len(jobs), a.group)]
        for f in cf.as_completed(futs):
            for path, err, _ in f.result():
                done += 1
                if err:
                    errors.append((path, err))
            if time.time() - last > 15:
                last = time.time()
                el = last - t_start
                print(f"{done}/{n} [{el:.0f}s, ~{el / max(done, 1) * (n - done) / 60:.1f} min left]", flush=True)
    for path, err in errors:
        print(f"error {path}: {err}", file=sys.stderr)
    bake.rebuild_manifests(a.out, a.langs)
    print(f"tails for {done - len(errors)} lines, {len(errors)} errors [{time.time() - t_start:.0f}s]")


if __name__ == "__main__":
    main()
