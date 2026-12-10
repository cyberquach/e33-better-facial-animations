"""Experimental bake: lines whose emotion mixes the LLM's script-aware reading (overtone_run.py) with Audio2Emotion's.

For every line the LLM directed (English runs, and --fr-runs for the French script's own reading), the line's emotion track (10 Audio2Face channels at 30 fps) is rebuilt as a
mix of the two (settings: mix.json, one preset per run), Audio2Face-3D V3 runs again on the audio with that track,
and the face is solved to ARKit again, as emotion_variants.py does for its variants. Mouth closure (lips.py's lip_gap
and upper_lip) is read again from the new skin; the tongue, jaw/eye outputs and gaze beats stay as baked. Every other
line is the bake unchanged (hard links).

  source ../../venv-gpu/bin/gpu-env
  ../../venv-gpu/bin/python llm_variant.py ../../bake ../../bake-llm-<preset> ../../llm/run_intro --preset balanced --gpu
  ../../venv-gpu/bin/python ../pack.py --bake ../../bake-llm-<preset> --out ../../variants/llm-<preset> --lang en

THE MIX, per frame t and channel c (A = Audio2Emotion's track as baked, L = the LLM's):
  L(t)    each phrase's weights over the time the LLM's phrase is spoken: the words are laid over the voiced parts
          of the line (beats.json's phrases) by length, a boundary that lands within snap_to_pauses seconds of a
          pause moves into it, and phrases blend over phrase_blend_seconds. After the speech the face moves to the
          LLM's "after" expression (use_after). Every LLM weight is times llm_gain[c].
  A'(t)   A times audio_gain[c], and times (1 - damp) on the channels the LLM said the audio over-reads.
  share   the audio's share of the line: (1 - llm_weight), moved toward the LLM's own audio_trust for the line by
          follow_trust (0 = ignore the per-line trust, 1 = use it alone).
  out     blend "additive":  intensity x (audio_weight x A' + llm_scale x L)
          blend "average":   intensity x ((1 - share) x L + share x A')
          blend "motion":    intensity x (L + audio_motion x (A' - mean of A' over the speech))
          (additive keeps Audio2Emotion at full strength and lays the LLM on top: llm_scale lifts the LLM's soft
          prompt scale, where 0.3 is "clearly visible", to Audio2Emotion's, whose top channel is ~0.85; average
          shrinks both and mutes the face. Presets without "blend" read audio_motion_only: true = motion.)
  ceiling "llm" (additive): a frame whose strongest channel is over the strongest weight the LLM gave anywhere in the
          line shrinks as a whole to it. Audio2Emotion then shifts the face toward the voice and lifts the line's
          quieter moments, and no line gets stronger than the LLM alone would have made it.
  clipped to 0..cap: each channel cut off at the cap, or with cap_keeps_shape a frame whose strongest channel is over
  the cap scaled down as a whole, so several strong channels do not all end at the same level. cap_channel
  gives a channel a lower cap of its own. A line the LLM is less than min_confidence sure of keeps A as baked.
"""
import os

for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "1")

import argparse  # noqa: E402
import concurrent.futures as cf  # noqa: E402
import glob  # noqa: E402
import json  # noqa: E402
import multiprocessing as mp  # noqa: E402
import pathlib  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402

import numpy as np  # noqa: E402
from scipy.ndimage import gaussian_filter1d  # noqa: E402

PIPE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PIPE))
import bake  # noqa: E402
import bfa_e33 as B  # noqa: E402
import emotion_variants as EV  # noqa: E402
import lips  # noqa: E402

CH = B.CHANNELS
FPS = 30


def vec(d, gain=None):
    gain = gain or {}
    return np.array([float(d.get(c, 0)) * float(gain.get(c, 1.0)) for c in CH], np.float32)


def voiced_spans(beats, speech_end):
    """[(start, end)] of the line's spoken phrases, from beats.json (kind, resume, phrase_end)."""
    spans = sorted({(round(b[2], 3), round(b[3], 3)) for b in beats if b[3] > b[2]})
    merged = []
    for s, e in spans:
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged or [(0.0, speech_end)]


def phrase_times(phrases, spans, snap):
    """Start/end seconds of each LLM phrase: its share of the line's letters, laid over the voiced time."""
    sizes = np.array([max(len(p.get("text", "").strip()), 1) for p in phrases], np.float64)
    total_voiced = sum(e - s for s, e in spans)
    cuts = np.cumsum(sizes)[:-1] / sizes.sum() * total_voiced

    def at(v):  # voiced seconds -> line seconds
        for s, e in spans:
            if v <= e - s:
                return s + v
            v -= e - s
        return spans[-1][1]
    times = [at(v) for v in cuts]
    gaps = [(spans[i][1], spans[i + 1][0]) for i in range(len(spans) - 1)]
    for k, t in enumerate(times):  # a boundary near a pause goes into the pause
        best = min(gaps, key=lambda g: min(abs(t - g[0]), abs(t - g[1])), default=None)
        if best and min(abs(t - best[0]), abs(t - best[1])) <= snap:
            times[k] = 0.5 * (best[0] + best[1])
    edges = [spans[0][0]] + times + [spans[-1][1]]
    return list(zip(edges[:-1], edges[1:]))


def llm_track(line, frames, beats, speech_end, s):
    phrases = [p for p in (line.get("phrases") or []) if p.get("text", "").strip()] or [{"text": "x",
                                                                                         "overtone": line["overtone"]}]
    spans = voiced_spans(beats, speech_end)
    base = vec(line.get("overtone", {}), s["llm_gain"])
    track = np.repeat(base[None], frames, 0)
    for (t0, t1), p in zip(phrase_times(phrases, spans, s["snap_to_pauses"]), phrases):
        w = vec(p.get("overtone") or line.get("overtone", {}), s["llm_gain"])
        track[int(t0 * FPS):int(np.ceil(t1 * FPS))] = w
    first, last = int(spans[0][0] * FPS), int(np.ceil(spans[-1][1] * FPS))
    first_w = track[min(first, frames - 1)].copy()
    track[:first] = first_w
    after = line.get("after") if s["use_after"] else None
    track[last:] = vec(after, s["llm_gain"]) if after else track[max(last - 1, 0)]
    sigma = s["phrase_blend_seconds"] * FPS / 2
    return gaussian_filter1d(track, sigma, axis=0, mode="nearest") if sigma > 0 else track, (first, last)


def mix(line, audio, beats, speech_end, s):
    frames = len(audio)
    L, (first, last) = llm_track(line, frames, beats, speech_end, s)
    A = audio * vec({c: 1 for c in CH}, s["audio_gain"])[None]
    damp = [CH.index(c) for c in line.get("damp") or [] if c in CH]
    A[:, damp] *= 1 - s["damp"]
    A[:, [CH.index(c) for c in line.get("damp_hard") or [] if c in CH]] *= 1 - s.get("damp_hard", 0.75)  # strengthen.py
    blend = s.get("blend") or ("motion" if s.get("audio_motion_only") else "average")
    if blend == "additive":
        out = s.get("audio_weight", 1.0) * A + s.get("llm_scale", 1.0) * L
        if s.get("ceiling") == "llm":  # the voice moves the face within the line, not above what the LLM gave it
            top = s.get("llm_scale", 1.0) * float(L.max())
            out *= np.minimum(1, top / np.maximum(out.max(1, keepdims=True), 1e-6))
    elif blend == "motion":
        mean = A[first:max(last, first + 1)].mean(0, keepdims=True)
        out = L + s.get("audio_motion", 0.5) * (A - mean)
    else:
        share = (1 - s["llm_weight"]) * (1 - s["follow_trust"]) + float(line.get("audio_trust", 0.5)) * s["follow_trust"]
        out = (1 - share) * L + share * A
    return capped(np.maximum(out * s["intensity"], 0), s)


def capped(out, s):
    if s.get("cap_keeps_shape"):  # a frame over the cap shrinks as a whole: its channels keep their proportions
        out *= np.minimum(1, s["cap"] / np.maximum(out.max(1, keepdims=True), 1e-6))
    most = np.array([min(s["cap"], s.get("cap_channel", {}).get(c, s["cap"])) for c in CH], np.float32)
    return np.minimum(out, most).astype(np.float32)


# ---------------------------------------------------------------- workers

def _init(wav_root, tail, gpu):
    EV._init(wav_root, tail, 1.0, 0.15, gpu)
    lips._init()


def _group(face_i, jobs):
    """jobs: (src npz, wav, out npz, line, beats, settings) of one face -> [(src, error or None, stats)]."""
    loaded, results = [], []
    for src, wav, out, line, beats, s in jobs:
        try:
            z = dict(np.load(src))
            meta = json.loads(str(z["meta"]))
            audio = z["emotion"].astype(np.float32)
            emo = mix(line, audio, beats, meta.get("speech_seconds", meta["seconds"]), s) if line else capped(audio, s)
            coeff = EV.coeff_for(B.load_pcm(wav), emo, face_i)
            loaded.append((src, z, meta, coeff, emo, out, audio, line))
        except Exception as e:  # noqa: BLE001
            results.append((str(src), f"{type(e).__name__}: {e}", None))
    if not loaded:
        return results
    solved = bake._W["solvers"][face_i].solve_coeff_many([x[3] for x in loaded])
    for k, (src, z, meta, coeff, emo, out, audio, line) in enumerate(loaded):
        try:
            frames = len(z["arkit"])
            arkit = EV.fit(solved[k][0].astype(np.float32), frames)
            coeff = EV.fit(coeff.astype(np.float32), frames)
            lp = coeff.astype(np.float64) @ lips._L[meta["face"]].T
            meta["variant"] = "llm" if line else "capped"
            z.update(arkit=arkit.astype(np.float16), coeff=coeff, emotion=emo.astype(np.float16),
                     meta=np.array(json.dumps(meta)), **{n: v.astype(np.float16) for n, v in zip(lips.ARRAYS, lp.T)})
            z["emotion_audio"] = audio.astype(np.float16)
            out.parent.mkdir(parents=True, exist_ok=True)
            if out.exists() or out.is_symlink():
                out.unlink()  # a hard link to the bake: never write through it
            tmp = out.parent / (out.name + ".tmp.npz")
            np.savez_compressed(tmp, **z)
            tmp.replace(out)
            results.append((str(src), None, (audio.mean(0), emo.mean(0))))
        except Exception as e:  # noqa: BLE001
            results.append((str(src), f"{type(e).__name__}: {e}", None))
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("bake", type=pathlib.Path)
    ap.add_argument("out", type=pathlib.Path)
    ap.add_argument("runs", type=pathlib.Path, nargs="+", help="overtone_run.py output folders")
    ap.add_argument("--preset", default="balanced")
    ap.add_argument("--settings", type=pathlib.Path, default=pathlib.Path(__file__).with_name("mix.json"))
    ap.add_argument("--wav", type=pathlib.Path, default=PIPE / "wav-all")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--group", type=int, default=16)
    ap.add_argument("--tail", type=float, default=1.0)
    ap.add_argument("--gpu", action="store_true")
    ap.add_argument("--files", default="", help="regex: bake only the LLM's lines whose file path matches")
    ap.add_argument("--over", type=pathlib.Path,
                    help="a finished LLM bake: its lines are kept, and only the lines of the runs given here are "
                         "baked again (from <bake>, as always)")
    ap.add_argument("--cap-rest", action="store_true",
                    help="the preset's cap also for the lines with no LLM reading (or too unsure a one): those whose "
                         "Audio2Emotion track goes over it are baked again with it capped")
    ap.add_argument("--fr-runs", type=pathlib.Path, nargs="*", default=[],
                    help="the LLM's runs on the French script (overtone_run.py --lines lines_fr.json ...), for fr-FR")
    a = ap.parse_args()
    t_start = time.time()
    s = json.loads(a.settings.read_text())["presets"][a.preset]

    # the LLM's lines, by baked file
    lines, beats = {}, {}  # per language: the French lines have the reading of the French script
    for lang, runs in (("en", a.runs), ("fr-FR", a.fr_runs)):
        lines[lang] = {}
        for run in runs:
            for f in glob.glob(str(run / "*" / "*.json")):
                d = json.loads(pathlib.Path(f).read_text())
                files = d["_meta"]["files"]
                for ln in d["lines"]:
                    for rel in files.get(ln.get("id"), []):
                        if re.search(a.files, rel):
                            lines[lang][rel] = ln
        beats[lang] = json.loads((a.bake / lang / "beats.json").read_text()) if lines[lang] else {}

    # the rest of the bake, linked
    for lang in ("en", "fr-FR"):
        src_root, out_root = a.bake / lang, a.out / lang
        kept_root = a.over / lang if a.over else src_root
        for src in kept_root.rglob("*.npz"):
            rel = str(src.relative_to(kept_root))[:-4]
            dst = out_root / (rel + ".npz")
            if dst.exists() or rel in lines[lang]:
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.link(src, dst)
        for name in ("beats.json", "manifest.json"):
            if (src_root / name).exists():
                shutil.copy2(src_root / name, out_root / name)
    shutil.copy2(a.bake / "faces.json", a.out / "faces.json")
    (a.out / "mix.json").write_text(json.dumps({"preset": a.preset, **s}, indent=1))

    by_face, skipped = {0: [], 1: []}, 0
    for lang, rel, ln in ((lang, rel, ln) for lang in lines for rel, ln in lines[lang].items()):
        src = a.bake / lang / (rel + ".npz")
        out = a.out / lang / (rel + ".npz")
        if not src.exists():
            continue
        if out.exists() and out.stat().st_ino != src.stat().st_ino:
            continue  # done in an earlier run
        if float(ln.get("confidence", 1)) < s["min_confidence"]:
            skipped += 1
            if not out.exists():
                out.parent.mkdir(parents=True, exist_ok=True)
                kept = a.over / lang / (rel + ".npz") if a.over else src
                os.link(kept if kept.exists() else src, out)
            continue
        face = json.loads(str(np.load(src)["meta"]))["face"]
        by_face[EV.FACES.index(face)].append((src, a.wav / lang / (rel + ".wav"), out, ln,
                                              beats[lang].get(rel.lower(), []), s))
    if a.cap_rest:
        directed, over = {job[2] for jobs in by_face.values() for job in jobs}, 0
        for lang in lines:
            for src in (a.bake / lang).rglob("*.npz"):
                rel = str(src.relative_to(a.bake / lang))[:-4]
                out = a.out / lang / (rel + ".npz")
                if out in directed or not out.exists() or out.stat().st_ino != src.stat().st_ino:
                    continue
                with np.load(src) as z:
                    audio = z["emotion"].astype(np.float32)
                    if np.abs(capped(audio, s) - audio).max(initial=0) <= 1e-3:
                        continue
                    face = json.loads(str(z["meta"]))["face"]
                by_face[EV.FACES.index(face)].append((src, a.wav / lang / (rel + ".wav"), out, None, [], s))
                over += 1
        print(f"{over} lines without the LLM go over the cap of {s['cap']}", flush=True)
    n = sum(map(len, by_face.values()))
    print(f"{n} lines to bake with preset {a.preset}, {skipped} below min_confidence kept as baked "
          f"[{time.time() - t_start:.0f}s]", flush=True)

    done, errors, means = 0, [], []
    with cf.ProcessPoolExecutor(a.jobs, mp_context=mp.get_context("spawn"), initializer=_init,
                                initargs=(str(a.wav), a.tail, a.gpu)) as pool:
        futs = []
        for face_i, jobs in by_face.items():
            jobs.sort(key=lambda j: j[0].stat().st_size)
            futs += [pool.submit(_group, face_i, jobs[i:i + a.group]) for i in range(0, len(jobs), a.group)]
        last = 0.0
        for f in cf.as_completed(futs):
            for src, err, stats in f.result():
                done += 1
                if err:
                    errors.append((src, err))
                else:
                    means.append(stats)
            if time.time() - last > 20:
                last = time.time()
                print(f"{done}/{n} [{last - t_start:.0f}s]", flush=True)
    for src, err in errors[:20]:
        print(f"error {src}: {err}", file=sys.stderr)
    bake.rebuild_manifests(a.out, ["en", "fr-FR"])
    if means:
        aud, new = np.mean([m[0] for m in means], 0), np.mean([m[1] for m in means], 0)
        print("mean emotion over the baked lines (audio as shipped -> mixed):")
        for c, x, y in zip(CH, aud, new):
            print(f"  {c:12s} {x:.3f} -> {y:.3f}")
    print(f"{done - len(errors)} lines baked, {len(errors)} errors [{time.time() - t_start:.0f}s]")


if __name__ == "__main__":
    main()
