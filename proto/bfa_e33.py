"""Offline BFA pipeline for Expedition 33 voice lines: Audio2Face-3D V3 (folded) + Performance Audio2Emotion.

Per line:
  1. 16 kHz mono PCM (ffmpeg).
  2. Performance Audio2Emotion -> BFA's sentiment track (port of live_core.cc AnalyzeSentiment / EmotionTrack): six
     classes every 0.5 s, softmax, anger/disgust/fear/joy/sadness onto the network's emotion channels, zero-phase
     smoothed, 30 fps.
  3. Folded V3 network (BFA's models/v3/network_fp16.onnx) at 60 fps with that emotion; skin output -> Claire/Mark
     skin vertex deltas through BFA's A2FDirect3.bin (proj + PCA basis over the moving vertices).
  4. ARKit-52 weights: box-constrained least squares against NVIDIA's bs_skin_<identity>.npz, with the regulariser
     kinds and active/symmetry sets of bs_skin_config_<identity>.json.
  5. MetaHuman CTRL curves through the game's mh_arkit_mapping_pose (dumped by the BFARecon UE4SS mod), if present.
  6. The line's Expedition 33 expression (E_Expressions_Metahuman) from the sentiment.

  python bfa_e33.py <wav or dir> <out dir> [--glob '*.wav'] [--limit N] [--plot N] [--mapping mh_arkit_mapping_pose.json]
"""
import argparse
import json
import os
import pathlib
import struct
import subprocess
import sys
import time

import numpy as np
import onnxruntime as ort

HERE = pathlib.Path(__file__).resolve().parent
A2F = pathlib.Path(os.environ.get("A2F", HERE.parent / "deps/bfa-skyrim"))
SDK = HERE.parent / "downloads/a2f3-v3.0"
SR, FPS3, FPS = 16000, 60, 30

# ---------------------------------------------------------------- audio

def load_pcm(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"],
                         check=True, capture_output=True).stdout
    return np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0

# ---------------------------------------------------------------- emotion (Performance Audio2Emotion)

VOICE_WINDOW, MELS = 60000, 48
A2E_CLASSES = ("anger", "disgust", "fear", "joy", "neutral", "sadness")
A2E_TO_CHANNEL = (1, 3, 4, 6, -1, 9)  # live_core.cc: onto anger, disgust, fear, joy, (none), sadness
CHANNELS = ("amazement", "anger", "cheekiness", "disgust", "fear", "grief", "joy", "outofbreath", "pain", "sadness")


class Frontend:
    """numpy port of emotion_student.Frontend: 48 HTK log-mels, 512-pt FFT, 25 ms Hann, 20 ms hop, RMS-normalised."""

    def __init__(self):
        hz = np.linspace(0, 8000, 257)
        edges = 700 * (10 ** (np.linspace(0, 2595 * np.log10(1 + 8000 / 700), MELS + 2) / 2595) - 1)
        self.bank = np.maximum(0, np.minimum(
            (hz[None] - edges[:-2, None]) / (edges[1:-1] - edges[:-2])[:, None],
            (edges[2:, None] - hz[None]) / (edges[2:] - edges[1:-1])[:, None])).astype(np.float64)
        w = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(400) / 400)  # torch.hann_window(400), periodic
        self.window = np.zeros(512)
        self.window[56:456] = w  # torch.stft centres a short window inside n_fft

    def __call__(self, pcm):
        x = pcm.astype(np.float64)
        x = x - x.mean()
        x = x / np.sqrt(np.square(x).mean() + 1e-7)
        x = np.pad(x, 256)  # center=True, constant
        n = 1 + (len(x) - 512) // 320
        idx = np.arange(512)[None] + 320 * np.arange(n)[:, None]
        spec = np.abs(np.fft.rfft(x[idx] * self.window, axis=1)) ** 2  # (n, 257)
        return np.log(self.bank @ spec.T + 1e-6).astype(np.float32)  # (48, n)


def zero_phase(e, a, passes):
    e = e.copy()
    for _ in range(2 * passes):
        for i in range(1, len(e)):
            e[i] = a * e[i - 1] + (1 - a) * e[i]
        e = e[::-1].copy()
    return e


def sentiment_track(sess, frontend, pcm):
    """(frames at 30 fps, 10 channels) and the raw per-reading class probabilities.

    frontend None = the Full Audio2Emotion v2.2 network, which takes the raw window (ort_net.cc OrtEmotionNet: no
    normalisation); otherwise the Performance student on the frontend's log-mels."""
    n = len(pcm)
    frames = (n * FPS + SR - 1) // SR
    stride = FPS // 2
    count = (frames - 1) // stride + 2
    last = max(0, n - VOICE_WINDOW)
    readings = np.zeros((10, count))
    probs_all = []
    heard, p = -1, None
    for i in range(count):
        start = int(np.clip(i * stride * SR // FPS - VOICE_WINDOW // 2, 0, last))
        if start != heard:
            heard = start
            x = np.zeros(VOICE_WINDOW, np.float32)
            m = min(VOICE_WINDOW, n - start)
            x[:m] = pcm[start:start + m]
            feed = {"input_values": x[None]} if frontend is None else {"mel": frontend(x)[None]}
            logits = sess.run(None, feed)[0][0].astype(np.float64)
            e = np.exp(logits - logits.max())
            p = e / e.sum()
        probs_all.append(p)
        for c, ch in enumerate(A2E_TO_CHANNEL):
            if ch >= 0:
                readings[ch, i] = p[c]
    track = np.zeros((frames, 10), np.float32)
    for c in range(10):
        r = zero_phase(readings[c], 0.5, 1)
        t = np.arange(frames)
        i, a = t // stride, (t % stride) / stride
        track[:, c] = (1 - a) * r[i] + a * r[i + 1]
    return track, np.array(probs_all)


def emotion_input(sentiment, game=None, multiplier=1.0, cap=1.0):
    """live_core.cc EmotionTrack with gain 1, no swell: game + sentiment * multiplier, capped."""
    g = np.zeros(10) if game is None else np.asarray(game, np.float64)
    return np.clip(g[None] + sentiment * multiplier, 0, cap).astype(np.float32)

# ---------------------------------------------------------------- V3 (folded) -> Claire/Mark skin deltas

WIN, PAD, STRIDE = 16000, 16000, 8000
LEFT, CENTER, SKIP = 15, 30, 45
N_SKIN = N_TONGUE = 512
N_OUT = 1043


def read_direct3(path):
    """BFA's A2FDirect3.bin v9 (tools/mark_export3.py): per face the skin at silence, PCA basis over moving vertices,
    projection from the folded network's skin output, and its silence output."""
    b = memoryview(pathlib.Path(path).read_bytes())
    o = 0

    def take(fmt, count=1):
        nonlocal o
        size = struct.calcsize("<" + fmt) * count
        if count == 1 and len(fmt) == 1:
            v = struct.unpack_from("<" + fmt, b, o)[0]
        else:
            v = np.frombuffer(b[o:o + size], dtype=np.dtype("<" + fmt)).copy()
        o += size
        return v

    assert bytes(b[0:4]) == b"A2FD"
    o = 4
    version, faces, n_skin, n_tongue, n_out = (take("I") for _ in range(5))
    assert version == 9 and n_skin == N_SKIN and n_out == N_OUT, (version, n_skin, n_out)
    out = []
    for _ in range(faces):
        f = {}
        nv = take("I")
        f["verts"] = take("f", nv * 3).reshape(nv, 3)
        f["jaw"] = take("e", nv).astype(np.float32)
        f["landmarks"] = take("f", 24).reshape(8, 3)
        k, nm = take("I"), take("I")
        f["midx"] = take("I", nm).astype(np.int64)
        f["basis"] = take("e", nm * k * 3).astype(np.float32).reshape(nm, k, 3)
        f["proj"] = take("f", k * n_skin).reshape(k, n_skin)
        f["rest"] = take("f", n_out)
        f["jaw_points"] = take("f", 15).reshape(5, 3)
        f["jaw_strength"] = take("f")
        nt = take("I")
        f["tongue_verts"] = take("f", nt * 3).reshape(nt, 3)
        f["tongue_centre"] = take("f", 3)
        f["tongue_basis"] = take("e", nt * 30).astype(np.float32).reshape(nt, 10, 3)
        f["tongue_proj"] = take("f", 10 * n_tongue).reshape(10, n_tongue)
        out.append(f)
    assert o == len(b), f"A2FDirect3.bin: parsed {o} of {len(b)} bytes"
    return out


def v3_outputs(sess, pcm, identity, emotion30):
    """Folded network over the clip: (frames at 60 fps, 1043) = skin latent, tongue latent, jaw/eyes."""
    frames = -(-len(pcm) * FPS3 // SR)
    ident = np.eye(3, dtype=np.float32)[identity:identity + 1]
    lat = np.zeros((2, 2, 1, 256), np.float32)
    out = np.zeros((frames, N_OUT), np.float32)
    for i in range((SKIP - 1 + frames) // CENTER + 1):
        f0 = CENTER * i - SKIP
        emo = np.zeros((1, CENTER, 10), np.float32)
        idx = np.clip(np.arange(f0, f0 + CENTER), 0, frames - 1)
        emo[0] = emotion30[np.minimum(idx // 2, len(emotion30) - 1)]
        w = np.zeros(WIN, np.float32)
        a = STRIDE * i - PAD
        lo, hi = max(a, 0), min(a + WIN, len(pcm))
        if hi > lo:
            w[lo - a:hi - a] = pcm[lo:hi]
        s, t, ge, lat = sess.run(None, {"window": w[None], "identity": ident, "emotion": emo, "input_latents": lat})
        for j in range(CENTER):
            if 0 <= f0 + j < frames:
                out[f0 + j] = np.concatenate([s[0, j], t[0, j], ge[0, j]])
    return out


def skin_deltas(face, y):
    """(frames, moving vertices, 3) skin motion, Skyrim axes, SDK units."""
    coeff = (y[:, :N_SKIN] - face["rest"][None, :N_SKIN]) @ face["proj"].T  # (frames, k)
    return np.einsum("fk,mkc->fmc", coeff, face["basis"])

# ---------------------------------------------------------------- ARKit solve

class ArkitSolver:
    def __init__(self, bs_npz, cfg_json, face, symmetry_scale=0.01, frontal=True):
        z = np.load(bs_npz)
        names = [n.decode() for n in z["poseNames"]]
        assert names[0] == "neutral", names[0]
        self.names = names[1:]
        neutral = z["neutral"].astype(np.float64)
        shapes = np.stack([z[n].astype(np.float64) for n in self.names])  # (52, nv, 3)
        # NVIDIA stores each pose as a delta from 'neutral' (pose magnitude ~0.01-0.2 vs neutral ~1e2): check, don't guess.
        scale = np.abs(neutral).mean()
        per_pose = np.abs(shapes).mean(axis=(1, 2))
        assert per_pose.max() < 0.05 * scale, f"bs_skin poses look absolute ({per_pose.max():.3g} vs neutral {scale:.3g})"
        # The A2F Direct faces are in Skyrim axes: find the signed axis permutation from the SDK's.
        self.axes = best_axes(neutral, face["verts"].astype(np.float64))
        shapes = shapes[:, :, self.axes[0]] * self.axes[1]
        cfg = json.load(open(cfg_json))["blendshape_params"]
        self.active = np.array(cfg["bsSolveActivePoses"], bool)
        sym = np.array(cfg["bsSolveSymmetryPoses"])
        # Solve on the moving vertices, restricted to the SDK's frontal mask.
        moving = face["midx"]
        keep = np.isin(moving, z["frontalMask"]) if frontal else np.ones(len(moving), bool)
        self.keep = keep
        rows = moving[keep]
        B = shapes[:, rows, :].reshape(52, -1).T  # (3 n, 52)
        self.B = B[:, self.active]
        na = self.B.shape[1]
        G = self.B.T @ self.B
        e = np.diag(G).copy()  # each pose's own energy: penalties are relative to it, so small poses (brows) survive
        L = np.zeros((na, na))
        act_sym = sym[self.active]
        for g in set(act_sym[act_sym >= 0]):
            idx = np.flatnonzero(act_sym == g)
            for a in idx:
                for c in idx:
                    if a != c:
                        m = np.sqrt(e[a] * e[c])
                        L[a, a] += m
                        L[a, c] -= m
        self.lt = cfg["strengthTemporalSmoothing"] * e
        self.l1 = cfg["strengthL1regularization"] * e
        self.H = 2 * (G + np.diag(cfg["strengthL2regularization"] * e) + cfg["strengthSymmetry"] * symmetry_scale * L
                      + np.diag(self.lt))
        self.step = 1.0 / np.linalg.eigvalsh(self.H).max()
        self.G = G
        # Coefficient space: the solve vertices' motion is coeff @ P, so B^T D and |D|^2 come from small matrices.
        P = face["basis"][keep].astype(np.float64).transpose(1, 0, 2).reshape(face["basis"].shape[1], -1)  # (k, 3n)
        self.PB = P @ self.B
        self.PP = P @ P.T
        # Jaw first. Left to the joint solve, jaw opening is explained by mouthLowerDown/mouthUpperUp (+ mouthClose),
        # which the game shows as lips pulled off the teeth on a shut jaw. jawOpen is instead read off the chin (the
        # vertices jawOpen moves most and mouthLowerDown hardly), then the other poses fit what is left.
        self.ji = self.names.index("jawOpen")
        mj = np.linalg.norm(shapes[self.ji][moving], axis=1)
        ml = np.linalg.norm(shapes[self.names.index("mouthLowerDownLeft")][moving], axis=1)
        chin = (mj > 0.5 * mj.max()) & (ml < 0.07 * ml.max())
        dj = shapes[self.ji][moving][chin]
        self.jaw_dir = np.einsum("mkc,mc->k", face["basis"][chin].astype(np.float64), dj) / (dj * dj).sum()
        self.jc = int(np.flatnonzero(np.flatnonzero(self.active) == self.ji)[0])
        self.hi = np.ones(na)
        self.hi[self.jc] = 0.0  # jawOpen is fixed before the FISTA solve

    def jaw(self, coeff):
        """jawOpen per frame from the chin's motion."""
        return np.clip(coeff @ self.jaw_dir, 0, 1)

    def solve_coeff(self, coeff, iters=300):
        """Skin PCA coefficients (frames, k) -> weights (frames, 52), relative residual per frame."""
        return self.solve_coeff_many([coeff], iters)[0]

    def solve_coeff_many(self, coeffs, iters=300):
        """solve_coeff for several lines at once: the same per-frame recurrence on an (L, poses) matrix (lines of
        similar length together; finished lines are masked). -> [(weights (frames, 52), residual (frames,))]."""
        L, na = len(coeffs), self.B.shape[1]
        lens = np.array([len(c) for c in coeffs])
        F = int(lens.max())
        BtD = np.zeros((L, F, na))
        dn2 = np.zeros((L, F))
        J = np.zeros((L, F))
        for i, c in enumerate(coeffs):
            BtD[i, :lens[i]] = c @ self.PB
            dn2[i, :lens[i]] = np.einsum("fk,kl,fl->f", c, self.PP, c)
            J[i, :lens[i]] = self.jaw(c)
        rest = BtD - J[..., None] * self.G[self.jc]  # what the other poses fit
        HT = self.H.T
        w = np.zeros((L, na))
        W = np.zeros((L, F, na))
        for t in range(F):
            live = lens > t
            c = 2 * rest[:, t] + 2 * self.lt * w - self.l1
            x, y_, tk = w.copy(), w.copy(), 1.0
            for _ in range(iters):  # FISTA, box [0, 1] (jawOpen held at 0 here)
                xn = np.clip(y_ - self.step * (y_ @ HT - c), 0, self.hi)
                tn = (1 + np.sqrt(1 + 4 * tk * tk)) / 2
                y_ = xn + (tk - 1) / tn * (xn - x)
                x, tk = xn, tn
            w = np.where(live[:, None], x, w)
            W[:, t] = w
        W[..., self.jc] = J
        out = []
        for i in range(L):
            f = lens[i]
            wi, b, d = W[i, :f], BtD[i, :f], dn2[i, :f]
            r2 = np.einsum("fa,ab,fb->f", wi, self.G, wi) - 2 * np.einsum("fa,fa->f", wi, b) + d
            res = np.where(d > 1e-18, np.sqrt(np.maximum(r2, 0) / np.maximum(d, 1e-18)), 0.0)
            full = np.zeros((f, 52))
            full[:, self.active] = wi
            out.append((full, res))
        return out


def best_axes(sdk, sky):
    """(permutation, signs) with sky ~ sdk[:, perm] * signs (after centring)."""
    import itertools
    a = sdk - sdk.mean(0)
    b = sky - sky.mean(0)
    best = None
    for perm in itertools.permutations(range(3)):
        for signs in itertools.product((1, -1), repeat=3):
            e = np.abs(a[:, perm] * np.array(signs) - b).mean()
            if best is None or e < best[0]:
                best = (e, list(perm), np.array(signs, float))
    return best[1], best[2]

# ---------------------------------------------------------------- MetaHuman + Expedition 33

E33_EXPRESSIONS = ["Neutral", "Amusement", "Anger", "Anxiety", "Aversion", "Concern", "Dejection", "Disdain", "Disgust",
                   "Fear", "Grief", "Indignation", "Joy", "Laughter", "Melancholy", "Rage", "Revulsion", "Satisfaction",
                   "Sterness", "Terror", "Concer", "Slight Shock", "Watching", "Sad", "Eyes Closed", "Confuse", "Crying",
                   "Determination", "Eyes Open", "EyebrowsUp", "EyebrowsDown"]
# Sentiment channel -> E_Expressions_Metahuman value.
CHANNEL_TO_E33 = {1: 2, 3: 8, 4: 9, 6: 12, 9: 23}


def line_expression(sentiment, threshold=0.3):
    """The line's expression: the strongest sentiment channel's mean, if it clears the threshold; else Neutral."""
    mean = sentiment.mean(0)
    ch = max(CHANNEL_TO_E33, key=lambda c: mean[c])
    if mean[ch] < threshold:
        return {"value": 0, "name": "Neutral", "strength": 0.2, "from": None}
    v = CHANNEL_TO_E33[ch]
    return {"value": v, "name": E33_EXPRESSIONS[v], "strength": round(float(min(1.0, mean[ch])), 3), "from": CHANNELS[ch]}


# The game's mh_arkit_mapping_pose has no MouthClose pose (its Pose_4..17 are copies of TongueOut). ARKit's mouthClose
# means "lips together while the jaw is open", which MetaHuman's lips-together controls express; capped at jawOpen.
MOUTH_CLOSE_CURVES = [f"CTRL_expressions_mouthLipsTogether{s}" for s in ("UL", "UR", "DL", "DR")]


def load_mapping(path):
    """The game's ARKit pose asset (BFARecon dump), cut to the CTRL_expressions_* curves RigLogic reads."""
    if not path or not os.path.exists(path):
        return None
    m = json.load(open(path))
    vals = np.array(m["values"], np.float64)  # (poses, curves)
    if str(m.get("additive")).lower() != "true":
        base = int(float(m.get("base_pose_index", -1)))
        if 0 <= base < len(vals):
            vals = vals - vals[base][None]  # full poses -> change from the base pose, as the additive form stores it
    keep = [i for i, c in enumerate(m["curves"]) if c.startswith("CTRL_expressions_")]
    poses = [p.lower() for p in m["poses"]]
    return {"poses": poses, "curves": [m["curves"][i] for i in keep], "values": vals[:, keep], "raw": m}


def to_metahuman(mapping, arkit_names, w):
    """CTRL curve values = sum over ARKit poses of weight * that pose's curve values (additive pose asset blend)."""
    M = np.zeros((len(arkit_names), mapping["values"].shape[1]))
    missing = []
    for i, n in enumerate(arkit_names):
        if n.lower() in mapping["poses"]:
            M[i] = mapping["values"][mapping["poses"].index(n.lower())]
        elif n != "mouthClose":
            missing.append(n)
    ctrl = w @ M
    if "mouthClose" in arkit_names and "jawOpen" in arkit_names and "mouthclose" not in mapping["poses"]:
        close = np.minimum(w[:, arkit_names.index("mouthClose")], w[:, arkit_names.index("jawOpen")])
        for c in MOUTH_CLOSE_CURVES:
            if c in mapping["curves"]:
                ctrl[:, mapping["curves"].index(c)] += close
    return np.clip(ctrl, -1.0, 1.0), missing

# ---------------------------------------------------------------- driver

FEMALE = {"Sophie", "Maelle", "Eloise", "Estelle", "Tiffanie", "Emma", "Marie", "Sciel", "Lune", "Lucie", "Colette",
          "Ophelie", "Clea", "Aline", "Alicia", "Veronica", "Zoe", "Esquie_F"}


def speaker_of(name):
    return name.rsplit("_", 1)[-1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--glob", default="*.wav")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--plot", type=int, default=4, help="plots for the first N lines")
    ap.add_argument("--mapping", default="")
    ap.add_argument("--threads", type=int, default=8)
    ap.add_argument("--emotion", choices=("full", "performance"), default="full",
                    help="Audio2Emotion: full v2.2 network (models/a2e) or BFA's Performance student")
    a = ap.parse_args()

    so = ort.SessionOptions()
    so.intra_op_num_threads = a.threads
    so.log_severity_level = 3
    a2e_path = A2F / ("models/a2e/network_fp16.onnx" if a.emotion == "full" else "dist/emotion_performance.onnx")
    a2e = ort.InferenceSession(str(a2e_path), so, providers=["CPUExecutionProvider"])
    v3 = ort.InferenceSession(str(A2F / "models/v3/network_fp16.onnx"), so, providers=["CPUExecutionProvider"])
    frontend = Frontend() if a.emotion == "performance" else None
    faces = read_direct3(A2F / "dist/A2FDirect3.bin")  # [Claire (female), Mark (male)]
    solvers = [ArkitSolver(SDK / f"bs_skin_{n}.npz", SDK / f"bs_skin_config_{n}.json", f)
               for n, f in zip(("Claire", "Mark"), faces)]
    for n, s in zip(("Claire", "Mark"), solvers):
        print(f"{n}: axes {s.axes[0]} signs {s.axes[1].tolist()}, {int(s.active.sum())} active ARKit poses, "
              f"{int(s.keep.sum())} solve vertices", file=sys.stderr)
    mapping = load_mapping(a.mapping)
    names = solvers[0].names

    src = pathlib.Path(a.src)
    files = [src] if src.is_file() else sorted(src.rglob(a.glob))
    if a.limit:
        files = files[:a.limit]
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    summary = []
    for k, path in enumerate(files):
        t0 = time.time()
        pcm = load_pcm(path)
        spk = speaker_of(path.stem)
        female = spk in FEMALE
        face_i, identity = (0, 0) if female else (1, 2)  # A2FDirect3 face, network identity (0 Claire, 2 Mark)
        sentiment, probs = sentiment_track(a2e, frontend, pcm)
        emotion = emotion_input(sentiment)
        y = v3_outputs(v3, pcm, identity, emotion)
        f = faces[face_i]
        w, res = solvers[face_i].solve_coeff((y[:, :N_SKIN] - f["rest"][None, :N_SKIN]) @ f["proj"].T)
        expr = line_expression(sentiment)
        rec = {
            "line": path.stem, "speaker": spk, "face": "Claire" if female else "Mark",
            "seconds": round(len(pcm) / SR, 3), "fps": FPS3, "frames": len(w),
            "arkit_names": names, "arkit": np.round(w, 4).tolist(),
            "solve_residual": {"median": round(float(np.median(res)), 4), "p95": round(float(np.percentile(res, 95)), 4)},
            "emotion_fps": FPS, "emotion_channels": list(CHANNELS), "emotion": np.round(emotion, 4).tolist(),
            "a2e_model": a.emotion, "a2e_classes": list(A2E_CLASSES), "a2e_mean": np.round(probs.mean(0), 4).tolist(),
            "e33_expression": expr,
        }
        if mapping:
            ctrl, missing = to_metahuman(mapping, names, w)
            rec["metahuman_curves"] = mapping["curves"]
            rec["metahuman"] = np.round(ctrl, 4).tolist()
            rec["arkit_without_mapping"] = missing
        (out / f"{path.stem}.json").write_text(json.dumps(rec))
        jaw = w[:, names.index("jawOpen")]
        line = (f"{path.stem:40s} {rec['face']:6s} {rec['seconds']:5.2f}s  jawOpen max {jaw.max():.2f}  "
                f"residual {rec['solve_residual']['median']:.2f}  a2e {A2E_CLASSES[int(np.argmax(probs.mean(0)))]}"
                f"({probs.mean(0).max():.2f}) -> {expr['name']} {expr['strength']}  [{time.time() - t0:.1f}s]")
        print(line, flush=True)
        summary.append(rec | {"arkit": None, "emotion": None, "metahuman": None})
        if k < a.plot:
            plot(out / f"{path.stem}.png", pcm, w, names, emotion, rec)
    (out / "summary.json").write_text(json.dumps(summary, indent=1))


def plot(path, pcm, w, names, emotion, rec):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(3, 1, figsize=(12, 8), sharex=True)
    t = np.arange(len(pcm)) / SR
    ax[0].plot(t, pcm, lw=0.3, color="0.4")
    ax[0].set_title(f"{rec['line']}  ({rec['face']}, {rec['seconds']} s)")
    ax[0].set_ylabel("audio")
    tf = np.arange(len(w)) / FPS3
    for n in ("jawOpen", "mouthClose", "mouthFunnel", "mouthPucker", "mouthSmileLeft", "mouthStretchLeft",
              "mouthRollLower", "mouthPressLeft"):
        ax[1].plot(tf, w[:, names.index(n)], lw=1.2, label=n)
    ax[1].set_ylabel("ARKit (mouth)")
    ax[1].legend(ncol=4, fontsize=8, loc="upper right")
    for n in ("browInnerUp", "browDownLeft", "browOuterUpLeft", "eyeSquintLeft", "eyeBlinkLeft", "cheekSquintLeft",
              "noseSneerLeft"):
        ax[2].plot(tf, w[:, names.index(n)], lw=1.2, label=n)
    te = np.arange(len(emotion)) / FPS
    for c in (1, 3, 4, 6, 9):
        ax[2].plot(te, emotion[:, c], lw=1, ls="--", label=f"emotion:{CHANNELS[c]}")
    ax[2].set_ylabel("ARKit (upper) / emotion")
    ax[2].set_xlabel("seconds")
    ax[2].legend(ncol=4, fontsize=8, loc="upper right")
    fig.tight_layout()
    fig.savefig(path, dpi=90)
    plt.close(fig)


if __name__ == "__main__":
    main()
