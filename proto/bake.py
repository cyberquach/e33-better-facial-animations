"""GPU bake of every Expedition 33 voice line (bfa_e33.py's pipeline, staged for throughput).

  . venv-gpu/bin/gpu-env
  venv-gpu/bin/python bake.py wav-all bake --faces      # once: face per speaker group -> bake/faces.json
  venv-gpu/bin/python bake.py wav-all bake              # bake (resumes: lines with an .npz are skipped)
  venv-gpu/bin/python bake.py wav-all bake --manifest   # rebuild bake/<lang>/manifest.json from the .npz files
  venv-gpu/bin/python bake.py wav-all bake2 --resolve bake  # CPU: re-solve ARKit from bake's stored coeff into bake2

Per line -> bake/<lang>/<asset path>.npz:
  arkit (frames, 52) f16 at 60 fps; coeff (frames, 48) f32 skin PCA coefficients (re-solve without the GPU);
  jaw_eyes (frames, 19) f16 (V3's jaw + eye output); emotion (frames, 10) f16 at 30 fps; a2e (readings, 6) f16;
  meta: JSON (face, speaker group, pitch, A2E means, E33 expression, solve residual).
The manifest is rebuilt from the .npz metas at the end, so an interrupted run loses nothing.
Cutscenes are skipped (per-shot facial mocap already).

Stages (review 2026-12-06: overlapping A2E with V3 gains nothing on one GPU; V3 is CPU-bound on its launching
thread, so the solvers must not starve it):
  1. ffmpeg loads in threads, feeding Full Audio2Emotion batches on the main thread as windows arrive.
  2. V3 (its export fixes batch 1) on several sessions from threads, one CUDA stream each.
  3. ARKit solves in a small process pool (BLAS single-threaded), lines of similar length solved together.
"""
import os

for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "1")  # solver workers (spawned) inherit this; multi-threaded BLAS starved V3

import argparse  # noqa: E402
import concurrent.futures as cf  # noqa: E402
import json  # noqa: E402
import multiprocessing as mp  # noqa: E402
import pathlib  # noqa: E402
import queue  # noqa: E402
import re  # noqa: E402
import sys  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from collections import defaultdict  # noqa: E402

import numpy as np  # noqa: E402

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import bfa_e33 as B  # noqa: E402

# Characters fixed by name (the party and the prologue cast); everyone else by voice pitch.
KNOWN = {"Gustave": "M", "Verso": "M", "Monoco": "M", "Esquie": "M", "Noco": "M", "Cyril": "M",
         "Maelle": "F", "Lune": "F", "Sciel": "F", "Sophie": "F", "Emma": "F", "Estelle": "F"}
F0_FEMALE = 160.0
TRAIL = re.compile(r"^(\d+|ALT\d+|p\d+|V\d+|Cue)$")
MIN_SAMPLES = 160  # 10 ms: shorter lines are skipped (no frames to animate)


def npz_path(out, lang, rel):
    return out / lang / (str(rel) + ".npz")  # not with_suffix: asset names may contain dots


# ---------------------------------------------------------------- faces (CPU pass)

def f0_median(pcm):
    """Median F0 (Hz) over voiced 40 ms frames, normalised autocorrelation, 70-400 Hz; nan if unvoiced."""
    n, hop = 640, 160
    if len(pcm) < n:
        return float("nan")
    idx = np.arange(n)[None] + hop * np.arange(1 + (len(pcm) - n) // hop)[:, None]
    fr = pcm[idx].astype(np.float64)
    fr -= fr.mean(1, keepdims=True)
    e = np.square(fr).sum(1)
    fr = fr[e > max(1e-4 * n, 0.05 * np.percentile(e, 95))]
    if not len(fr):
        return float("nan")
    spec = np.fft.rfft(fr, 2 * n, axis=1)
    ac = np.fft.irfft(np.abs(spec) ** 2, axis=1)[:, :n]
    ac /= ac[:, :1] + 1e-12
    lo, hi = B.SR // 400, B.SR // 70
    lag = lo + np.argmax(ac[:, lo:hi], axis=1)
    voiced = ac[np.arange(len(ac)), lag] > 0.5
    return float(np.median(B.SR / lag[voiced])) if voiced.sum() >= 3 else float("nan")


def group_of(stem, speakers):
    """Speaker group: the final name token (dialogue convention, e.g. VO_DS_1_1_Cyril_28_Sophie -> Sophie), else a
    character named anywhere (VO_CHAR_Verso_Attack_03 -> Verso), else the line family (trailing numbers dropped)."""
    toks = stem.split("_")
    while len(toks) > 2 and TRAIL.match(toks[-1]):
        toks.pop()
    last = re.sub(r"^Exp\d+", "", toks[-1])
    if last in speakers:
        return last
    for t in toks[1:]:
        if t in speakers:
            return t
    return "_".join(toks)


def assign_faces(items, out, t_start):
    def load_f0(it):
        lang, rel, path = it
        pcm = B.load_pcm(path)
        return lang, rel, len(pcm), f0_median(pcm)

    with cf.ThreadPoolExecutor(20) as ex:
        loaded = list(ex.map(load_f0, items))
    print(f"loaded {len(loaded)} lines, {sum(x[2] for x in loaded) / B.SR / 3600:.2f} h of audio "
          f"[{time.time() - t_start:.0f}s]", flush=True)
    finals = defaultdict(int)
    for _, rel, _ in items:
        t = rel.name.split("_")[-1]
        if t.isalpha():
            finals[re.sub(r"^Exp\d+", "", t)] += 1
    speakers = {s for s, c in finals.items() if c >= 3 and s[0].isupper()} | set(KNOWN)
    groups = defaultdict(list)
    for lang, rel, n, f0 in loaded:
        groups[(lang, group_of(rel.name, speakers))].append(f0)
    face_of = {}
    for g, f0s in groups.items():
        v = [x for x in f0s if np.isfinite(x)]
        med = float(np.median(v)) if v else float("nan")
        face_of[g] = (KNOWN.get(g[1]) or ("F" if np.isfinite(med) and med >= F0_FEMALE else "M"), med)
    faces = {}
    for lang, rel, n, f0 in loaded:
        g = group_of(rel.name, speakers)
        sex, med = face_of[(lang, g)]
        faces[f"{lang}/{rel}"] = {"sex": sex, "group": g, "f0": round(f0, 1) if np.isfinite(f0) else None,
                                  "group_f0": round(med, 1) if np.isfinite(med) else None,
                                  "seconds": round(n / B.SR, 3)}
    out.mkdir(parents=True, exist_ok=True)
    (out / "faces.json").write_text(json.dumps(faces, indent=0, sort_keys=True))
    n_f = sum(v["sex"] == "F" for v in faces.values())
    print(f"faces: {len(faces)} lines, {len(face_of)} groups; Claire {n_f}, Mark {len(faces) - n_f}")


# ---------------------------------------------------------------- Audio2Emotion

def window_starts(n):
    """BFA AnalyzeSentiment: one reading per 0.5 s (+1 past the end), window kept inside the audio."""
    frames = (n * B.FPS + B.SR - 1) // B.SR
    stride = B.FPS // 2
    count = (frames - 1) // stride + 2
    last = max(0, n - B.VOICE_WINDOW)
    return [int(np.clip(i * stride * B.SR // B.FPS - B.VOICE_WINDOW // 2, 0, last)) for i in range(count)]


def sentiment_from_probs(n, probs):
    """bfa_e33.sentiment_track's smoothing/interpolation from precomputed readings."""
    frames = (n * B.FPS + B.SR - 1) // B.SR
    stride = B.FPS // 2
    readings = np.zeros((10, len(probs)))
    for c, ch in enumerate(B.A2E_TO_CHANNEL):
        if ch >= 0:
            readings[ch] = probs[:, c]
    track = np.zeros((frames, 10), np.float32)
    t = np.arange(frames)
    i, a = t // stride, (t % stride) / stride
    for c in range(10):
        r = B.zero_phase(readings[c], 0.5, 1)
        track[:, c] = (1 - a) * r[i] + a * r[i + 1]
    return track


class EmotionBatcher:
    """Collects A2E windows from lines as they load; runs full batches (fixed shape) on the GPU."""

    def __init__(self, sess, batch):
        self.sess, self.batch = sess, batch
        self.pending = []  # (line, start)
        self.x = np.zeros((batch, B.VOICE_WINDOW), np.float32)
        self.seconds = 0.0
        self.windows = 0

    def add(self, ln):
        ln["starts"] = window_starts(len(ln["pcm"]))
        ln["readings"] = {}
        for s in sorted(set(ln["starts"])):
            self.pending.append((ln, s))
        while len(self.pending) >= self.batch:
            self._run(self.pending[:self.batch])
            del self.pending[:self.batch]

    def flush(self):
        while self.pending:
            self._run(self.pending[:self.batch])
            del self.pending[:self.batch]

    def _run(self, jobs):
        t = time.time()
        self.x[:] = 0
        for j, (ln, s) in enumerate(jobs):
            pcm = ln["pcm"]
            m = min(B.VOICE_WINDOW, len(pcm) - s)
            self.x[j, :m] = pcm[s:s + m]
        logits = self.sess.run(None, {"input_values": self.x})[0][:len(jobs)].astype(np.float64)
        e = np.exp(logits - logits.max(1, keepdims=True))
        p = e / e.sum(1, keepdims=True)
        for j, (ln, s) in enumerate(jobs):
            ln["readings"][s] = p[j]
        self.seconds += time.time() - t
        self.windows += len(jobs)


# ---------------------------------------------------------------- V3

def v3_line(sess, names, ln):
    """bfa_e33.v3_outputs for one line -> skin (frames at 60 fps, 512), jaw/eyes (frames, 19)."""
    pcm, e30 = ln["pcm"], ln["emotion"]
    frames = -(-len(pcm) * B.FPS3 // B.SR)
    steps = (B.SKIP - 1 + frames) // B.CENTER + 1
    ident = np.zeros((1, 3), np.float32)
    ident[0, ln["identity"]] = 1
    lat = np.zeros((2, 2, 1, 256), np.float32)
    skin = np.zeros((frames, B.N_SKIN), np.float32)
    jaw_eyes = np.zeros((frames, 19), np.float32)
    w = np.zeros((1, B.WIN), np.float32)
    emo = np.zeros((1, B.CENTER, 10), np.float32)
    for i in range(steps):
        f0 = B.CENTER * i - B.SKIP
        a = B.STRIDE * i - B.PAD
        idx = np.clip(np.arange(f0, f0 + B.CENTER), 0, frames - 1)
        emo[0] = e30[np.minimum(idx // 2, len(e30) - 1)]
        w[:] = 0
        lo, hi = max(a, 0), min(a + B.WIN, len(pcm))
        if hi > lo:
            w[0, lo - a:hi - a] = pcm[lo:hi]
        s, ge, lat = sess.run(names, {"window": w, "identity": ident, "emotion": emo, "input_latents": lat})
        t0, t1 = max(f0, 0), min(f0 + B.CENTER, frames)
        if t1 > t0:
            skin[t0:t1] = s[0, t0 - f0:t1 - f0]
            jaw_eyes[t0:t1] = ge[0, t0 - f0:t1 - f0]
    return skin, jaw_eyes


# ---------------------------------------------------------------- ARKit solve + write (process pool)

_W = {}


def _init_worker():
    faces = B.read_direct3(B.A2F / "dist/A2FDirect3.bin")
    _W["faces"] = faces
    _W["solvers"] = [B.ArkitSolver(B.SDK / f"bs_skin_{n}.npz", B.SDK / f"bs_skin_config_{n}.json", f)
                     for n, f in zip(("Claire", "Mark"), faces)]


def _write(path, w, res, item):
    meta = dict(item["meta"])
    meta["residual"] = [round(float(np.median(res)), 4), round(float(np.percentile(res, 95)), 4)]
    meta["jawOpen_max"] = round(float(w[:, 17].max()), 3)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / (path.name + ".tmp.npz")
    np.savez_compressed(tmp, arkit=w.astype(np.float16), coeff=item["coeff"].astype(np.float32),
                        jaw_eyes=item["jaw_eyes"].astype(np.float16), emotion=item["emotion"].astype(np.float16),
                        a2e=item["probs"].astype(np.float16), meta=np.array(json.dumps(meta)))
    tmp.replace(path)


def _solve_group(face_i, items):
    """items: dicts (path, skin, jaw_eyes, emotion, probs, meta) of one face. -> [(path, error or None)]."""
    face = _W["faces"][face_i]
    proj = face["proj"].T.astype(np.float64)
    rest = face["rest"][None, :B.N_SKIN].astype(np.float64)
    for it in items:
        if "skin" in it:
            it["coeff"] = (it.pop("skin").astype(np.float64) - rest) @ proj
    results = []
    try:
        solved = _W["solvers"][face_i].solve_coeff_many([it["coeff"] for it in items])
    except Exception:  # fall back line by line so one bad line cannot sink the group
        solved = None
    for k, it in enumerate(items):
        try:
            w, res = solved[k] if solved is not None else _W["solvers"][face_i].solve_coeff(it["coeff"])
            _write(it["path"], w, res, it)
            results.append((str(it["path"]), None))
        except Exception as e:
            results.append((str(it["path"]), f"{type(e).__name__}: {e}"))
    return results


def resolve(old, out, items, a, t_start):
    """New ARKit weights from an earlier bake's stored skin coefficients (after a solver change; no GPU)."""
    if (old / "faces.json").exists():
        out.mkdir(parents=True, exist_ok=True)
        (out / "faces.json").write_text((old / "faces.json").read_text())
    by_face = defaultdict(list)
    for lang, rel, _ in items:
        src = npz_path(old, lang, rel)
        if src.exists() and not npz_path(out, lang, rel).exists():
            by_face[json.loads(str(np.load(src)["meta"]))["face"]].append(src)
    n = sum(map(len, by_face.values()))
    print(f"re-solving {n} lines from {old} [{time.time() - t_start:.0f}s]", flush=True)

    def group_items(paths):
        group = []
        for src in paths:
            z = np.load(src)
            group.append({"path": out / src.relative_to(old), "coeff": z["coeff"],
                          "jaw_eyes": z["jaw_eyes"], "emotion": z["emotion"], "probs": z["a2e"],
                          "meta": json.loads(str(z["meta"]))})
        return group

    errors, done = [], 0
    with cf.ProcessPoolExecutor(a.solvers, mp_context=mp.get_context("spawn"), initializer=_init_worker) as pool:
        futs = []
        for face, paths in by_face.items():
            face_i = ("Claire", "Mark").index(face)
            paths.sort(key=lambda q: q.stat().st_size)  # similar lengths together
            for i in range(0, len(paths), a.solve_group):
                futs.append(pool.submit(_solve_group, face_i, group_items(paths[i:i + a.solve_group])))
        for f in cf.as_completed(futs):
            for path, err in f.result():
                done += 1
                if err:
                    errors.append((path, err))
            print(f"{done}/{n} [{time.time() - t_start:.0f}s]", flush=True)
    for path, err in errors:
        print(f"error {path}: {err}", file=sys.stderr)
    rebuild_manifests(out, a.langs)
    print(f"re-solved {done - len(errors)}, {len(errors)} errors [{time.time() - t_start:.0f}s]")


# ---------------------------------------------------------------- manifest

def rebuild_manifests(out, langs):
    for lang in langs:
        m = {}
        for p in sorted((out / lang).rglob("*.npz")):
            if p.name.endswith(".tmp.npz"):
                continue
            try:
                m[str(p.relative_to(out / lang))[:-4]] = json.loads(str(np.load(p)["meta"]))
            except Exception as e:
                print(f"manifest: cannot read {p}: {e}", file=sys.stderr)
        (out / lang).mkdir(parents=True, exist_ok=True)
        (out / lang / "manifest.json").write_text(json.dumps(m, indent=0, sort_keys=True))
        print(f"{lang}: {len(m)} lines in manifest.json")


# ---------------------------------------------------------------- driver

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--langs", nargs="+", default=["en", "fr-FR"])
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--only", default="", help="regex on the asset path")
    ap.add_argument("--faces", action="store_true", help="assign faces for all lines (CPU) and exit")
    ap.add_argument("--manifest", action="store_true", help="rebuild the manifests from the .npz files and exit")
    ap.add_argument("--loaders", type=int, default=12)
    ap.add_argument("--a2e-batch", type=int, default=8)
    ap.add_argument("--v3-threads", type=int, default=8)
    ap.add_argument("--v3-model", default=str(B.A2F / "models/v3/network_fp16.onnx"))
    ap.add_argument("--solvers", type=int, default=6, help="solver processes (leave cores for the V3 threads)")
    ap.add_argument("--solve-group", type=int, default=64, help="lines solved together")
    ap.add_argument("--cpu", action="store_true", help="CPU execution provider (for checking)")
    ap.add_argument("--resolve", default="", help="bake dir: re-solve ARKit from its stored coeff (CPU only) and exit")
    a = ap.parse_args()
    t_start = time.time()
    src, out = pathlib.Path(a.src), pathlib.Path(a.out)

    items = []
    for lang in a.langs:
        for p in sorted((src / lang).rglob("*.wav")):
            rel = p.relative_to(src / lang)
            rel = rel.parent / rel.name[:-4]
            if "Cinematics" in rel.parts or (a.only and not re.search(a.only, str(rel))):
                continue
            items.append((lang, rel, p))
    if a.limit:
        items = items[:a.limit]
    if a.faces:
        assign_faces(items, out, t_start)
        return
    if a.manifest:
        rebuild_manifests(out, a.langs)
        return
    if a.resolve:
        resolve(pathlib.Path(a.resolve), out, items, a, t_start)
        return

    import onnxruntime as ort
    faces = json.loads((out / "faces.json").read_text())
    todo = [it for it in items if not npz_path(out, it[0], it[1]).exists()]
    print(f"{len(items)} lines, {len(items) - len(todo)} already baked, {len(todo)} to do", flush=True)

    so = ort.SessionOptions()
    so.log_severity_level = 3
    prov = ["CPUExecutionProvider"] if a.cpu else [("CUDAExecutionProvider", {"cudnn_conv_algo_search": "HEURISTIC"}),
                                                    "CPUExecutionProvider"]
    a2e = ort.InferenceSession(str(B.A2F / "models/a2e/network_fp16.onnx"), so, providers=prov)
    print(f"A2E on {a2e.get_providers()[0]} [{time.time() - t_start:.0f}s]", flush=True)

    # Stage 1: load (threads) -> Audio2Emotion batches as windows arrive.
    def load(it):
        lang, rel, path = it
        return lang, rel, B.load_pcm(path)

    batcher = EmotionBatcher(a2e, a.a2e_batch)
    lines, skipped = [], []
    with cf.ThreadPoolExecutor(a.loaders) as ex:
        futs = [ex.submit(load, it) for it in todo]
        for k, fut in enumerate(cf.as_completed(futs)):
            lang, rel, pcm = fut.result()
            if len(pcm) < MIN_SAMPLES:
                skipped.append(f"{lang}/{rel}")
                continue
            fc = faces[f"{lang}/{rel}"]
            ln = {"lang": lang, "rel": rel, "pcm": pcm, "face": 0 if fc["sex"] == "F" else 1,
                  "identity": 0 if fc["sex"] == "F" else 2, "fc": fc}
            batcher.add(ln)
            lines.append(ln)
            if (k + 1) % 2000 == 0:
                print(f"  loaded {k + 1}/{len(todo)}, {batcher.windows} A2E windows [{time.time() - t_start:.0f}s]",
                      flush=True)
    batcher.flush()
    del a2e
    t_stage1 = time.time() - t_start
    print(f"stage 1: {len(lines)} lines, {batcher.windows} A2E windows ({batcher.windows / max(batcher.seconds, 1e-9):.0f}"
          f"/s, {batcher.seconds:.0f}s on the GPU) [{t_stage1:.0f}s]; skipped {len(skipped)} empty", flush=True)

    for ln in lines:
        readings = ln.pop("readings")
        ln["probs"] = np.array([readings[s] for s in ln.pop("starts")])
        sent = sentiment_from_probs(len(ln["pcm"]), ln["probs"])
        ln["emotion"] = B.emotion_input(sent)
        fc = ln["fc"]
        ln["meta"] = {"seconds": round(len(ln["pcm"]) / B.SR, 3), "face": "Claire" if ln["face"] == 0 else "Mark",
                      "group": fc["group"], "f0": fc["f0"], "group_f0": fc["group_f0"],
                      "a2e_mean": np.round(ln["probs"].mean(0), 4).tolist(), "expression": B.line_expression(sent),
                      "a2e_model": "full"}
    lines.sort(key=lambda ln: -len(ln["pcm"]))  # longest first; neighbours have similar lengths for the solver

    # Stage 2 + 3: V3 threads -> groups of similar-length lines -> solver processes (bounded).
    pool = cf.ProcessPoolExecutor(a.solvers, mp_context=mp.get_context("spawn"), initializer=_init_worker)
    sessions = queue.Queue()
    for _ in range(a.v3_threads):
        s = ort.InferenceSession(a.v3_model, so, providers=prov)
        o = [x.name for x in s.get_outputs()]
        sessions.put((s, [o[0], o[2], o[3]]))
    slots = threading.Semaphore(2 * a.solvers)  # solve groups in flight: bounds memory
    lock = threading.Lock()
    buf = {0: [], 1: []}
    solve_futs = []
    errors = []
    t_v3 = [0.0]

    def submit(face_i, group):
        slots.acquire()
        f = pool.submit(_solve_group, face_i, group)
        f.add_done_callback(lambda _: slots.release())
        solve_futs.append(f)

    def run(ln):
        sess, names = sessions.get()
        try:
            t = time.time()
            skin, jaw_eyes = v3_line(sess, names, ln)
            with lock:
                t_v3[0] += time.time() - t
        except Exception as e:
            errors.append((f"{ln['lang']}/{ln['rel']}", f"V3 {type(e).__name__}: {e}"))
            return
        finally:
            sessions.put((sess, names))
        item = {"path": npz_path(out, ln["lang"], ln["rel"]), "skin": skin, "jaw_eyes": jaw_eyes,
                "emotion": ln["emotion"], "probs": ln["probs"], "meta": ln["meta"]}
        for k in ("pcm", "emotion", "probs"):
            ln.pop(k, None)
        group = None
        with lock:
            buf[ln["face"]].append(item)
            if len(buf[ln["face"]]) >= a.solve_group:
                group, buf[ln["face"]] = buf[ln["face"]], []
        if group:
            submit(ln["face"], group)

    with cf.ThreadPoolExecutor(a.v3_threads) as ex:
        for k, _ in enumerate(ex.map(run, lines)):
            if (k + 1) % 2000 == 0:
                print(f"  V3 {k + 1}/{len(lines)} [{time.time() - t_start:.0f}s]", flush=True)
    for face_i, group in buf.items():
        if group:
            submit(face_i, group)
    t_v3_done = time.time() - t_start
    written = 0
    for f in solve_futs:
        try:
            for path, err in f.result():
                if err:
                    errors.append((path, err))
                else:
                    written += 1
        except Exception as e:  # a dead worker: report, keep going
            errors.append(("<group>", f"{type(e).__name__}: {e}"))
    pool.shutdown()
    print(f"stage 2+3: V3 done [{t_v3_done:.0f}s] ({t_v3[0]:.0f} thread-seconds), solves done "
          f"[{time.time() - t_start:.0f}s]; written {written}, errors {len(errors)}", flush=True)
    for e in errors[:20]:
        print("  error:", *e, file=sys.stderr)
    rebuild_manifests(out, a.langs)
    print(f"done: {written} lines in {time.time() - t_start:.0f}s", flush=True)


if __name__ == "__main__":
    main()
