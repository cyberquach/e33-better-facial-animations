"""How a speaker says each line next to how they usually speak: pitch and loudness per half second.

    python3 -I prosody.py ../../llm/lines.json ../wav-all/en ../../llm/prosody_en.json --speaker Verso

Audio2Emotion hears some voices as one class nearly always (Verso: sadness on three lines in four), so its track says
little about them. Pitch and loudness against the speaker's own usual level still tell a raised, bright delivery from a
low, flat one. Written per line: "pitch" in semitones from the speaker's median over all their lines and "loud" in dB
from their median, one value per half second (null where nothing is voiced), and "range", the spread of pitch in the
line in semitones (10th to 90th percentile).
"""
import argparse, json, pathlib
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import soundfile

N, HOP, SR = 640, 160, 16000


def frames(path):
    """F0 in Hz (nan where unvoiced) and level in dB of every 10 ms frame: bake.py's f0_median, kept per frame."""
    pcm, sr = soundfile.read(path, dtype="float32", always_2d=True)
    pcm = pcm.mean(1)
    if sr != SR:
        pcm = np.interp(np.arange(0, len(pcm), sr / SR), np.arange(len(pcm)), pcm)
    if len(pcm) < N:
        return np.zeros(0), np.zeros(0)
    fr = pcm[np.arange(N)[None] + HOP * np.arange(1 + (len(pcm) - N) // HOP)[:, None]].astype(np.float64)
    fr -= fr.mean(1, keepdims=True)
    e = np.square(fr).sum(1)
    ac = np.fft.irfft(np.abs(np.fft.rfft(fr, 2 * N, axis=1)) ** 2, axis=1)[:, :N]
    ac /= ac[:, :1] + 1e-12
    lo, hi = SR // 400, SR // 60
    lag = lo + np.argmax(ac[:, lo:hi], axis=1)
    voiced = (ac[np.arange(len(ac)), lag] > 0.35) & (e > max(1e-4 * N, 0.02 * np.percentile(e, 95)))
    return np.where(voiced, SR / lag, np.nan), 10 * np.log10(e / N + 1e-12)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("lines", type=pathlib.Path)
    ap.add_argument("wavs", type=pathlib.Path)
    ap.add_argument("out", type=pathlib.Path)
    ap.add_argument("--speaker", required=True)
    a = ap.parse_args()
    files = [l["file"] for l in json.loads(a.lines.read_text()) if l["speaker"] == a.speaker]
    files = [f for f in files if (a.wavs / (f + ".wav")).exists()]
    with ProcessPoolExecutor() as ex:
        done = list(ex.map(frames, [a.wavs / (f + ".wav") for f in files], chunksize=8))
    f0 = np.concatenate([d[0] for d in done])
    usual_f0 = np.nanmedian(f0)
    usual_db = np.median(np.concatenate([d[1][~np.isnan(d[0])] for d in done]))
    out = {"_usual": {"speaker": a.speaker, "f0": round(float(usual_f0), 1), "lines": len(files)}}
    for f, (hz, db) in zip(files, done):
        st = 12 * np.log2(hz / usual_f0)
        pitch, loud = [], []
        for i in range(0, len(hz), 50):
            v = ~np.isnan(hz[i:i + 50])
            pitch.append(round(float(np.median(st[i:i + 50][v])), 1) if v.sum() >= 4 else None)
            loud.append(round(float(np.median(db[i:i + 50][v]) - usual_db), 1) if v.sum() >= 4 else None)
        v = st[~np.isnan(st)]
        out[f] = {"pitch": pitch, "loud": loud, "range": round(float(np.percentile(v, 90) - np.percentile(v, 10)), 1) if len(v) >= 5 else None}
    a.out.write_text(json.dumps(out))
    print(f"{len(files)} lines of {a.speaker}, usual pitch {usual_f0:.0f} Hz")
