"""Gaze beats per voice line: the moments a speaker may look away (Better Facial Animations' FindGazeBeats).

Ported from deps/bfa-skyrim/src/animation/gaze_director.cc (FindGazeBeats, GazeMoodsOf) and checked against it
(tests/test_beats.py). A beat is where speech starts, a pause between phrases, or a large turn of emotion inside a
phrase; each carries the moods of the words that follow. The player's gaze director decides from them whether and
where to look away.

  python beats.py ../bake [--wav wav-all] [--langs en fr-FR] [--jobs 12]   # -> bake/<lang>/beats.json

beats.json: {line key: [[time, kind, resume, phrase_end, neutral, angry, happy, sad, afraid, surprised, disgusted]]}
with kind 0 = start, 1 = pause, 2 = turn, and times in seconds into the line.
"""
import argparse
import concurrent.futures as cf
import json
import pathlib
import sys

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

SR, FPS = 16000, 30
HOP = SR // 50  # 20 ms level windows
HOP_SECONDS = HOP / SR
PAUSE_SECONDS = 0.35  # a silence between phrases
MIN_PHRASE_SECONDS = 1.0  # between a beat and a pause
EMOTION_BEAT_SECONDS = 1.5  # into a phrase, and from its end
EMOTION_BEAT_CHANGE = 0.9  # of 2: the moods' L1 distance
MOOD_SECONDS = 0.5  # a beat's moods: the mean over
START, PAUSE, TURN = 0, 1, 2
# Audio2Face emotion channels (bake "emotion", 30 fps).
AMAZEMENT, ANGER, CHEEKINESS, DISGUST, FEAR, GRIEF, JOY, OUT_OF_BREATH, PAIN, SADNESS = range(10)
NEUTRAL_MOODS = np.array([1, 0, 0, 0, 0, 0, 0], np.float32)


def moods_of(emotion):
    """GazeMoodsOf: one emotion frame (10) -> moods (7: neutral, angry, happy, sad, afraid, surprised, disgusted)."""
    e = np.clip(np.nan_to_num(np.asarray(emotion, np.float32), nan=0.0), 0, 1)
    m = np.zeros(7, np.float32)
    m[1] = e[ANGER]
    m[2] = max(e[JOY], e[CHEEKINESS])
    m[3] = max(e[SADNESS], e[GRIEF], np.float32(0.7) * e[PAIN])
    m[4] = e[FEAR]
    m[5] = e[AMAZEMENT]
    m[6] = e[DISGUST]
    total = m.sum(dtype=np.float32)
    if total > 1:
        m /= total
    m[0] = 1 - min(total, np.float32(1))
    return m


def find_beats(pcm, emotion):
    """FindGazeBeats: pcm (16 kHz float), emotion (frames at 30 fps, 10) -> [(time, kind, resume, phrase_end, moods)]."""
    windows = len(pcm) // HOP
    if not windows:
        return []
    x = np.nan_to_num(np.asarray(pcm[:windows * HOP], np.float64)).reshape(windows, HOP)
    level = np.sqrt((x * x).sum(1) / HOP).astype(np.float32)
    peak = float(level.max())
    if peak < 1e-4:
        return []
    threshold = max(np.float32(peak) * np.float32(0.1), np.float32(1e-4))
    frames = len(emotion)

    def moods_at(time):
        first = int(np.float32(np.float32(time) * np.float32(FPS)))  # in float, as the C++ does
        last = min(frames, first + int(MOOD_SECONDS * FPS))
        if first >= last:
            return moods_of(emotion[frames - 1]) if frames else NEUTRAL_MOODS.copy()
        mean = np.zeros(7, np.float32)
        for frame in range(first, last):
            mean += moods_of(emotion[frame]) / np.float32(last - first)
        return mean

    phrases = []
    for w in range(windows):
        if level[w] <= threshold:
            continue
        time = np.float32(w) * np.float32(HOP_SECONDS)
        if not phrases or time - phrases[-1][1] >= np.float32(PAUSE_SECONDS):
            phrases.append([time, time])
        phrases[-1][1] = time + np.float32(HOP_SECONDS)

    beats = []  # [time, kind, resume, phrase_end, moods]
    for i, (start, end) in enumerate(phrases):
        if i == 0:
            beats.append([start, START, start, end, moods_at(start)])
        elif start - beats[-1][2] >= np.float32(MIN_PHRASE_SECONDS):
            beats.append([phrases[i - 1][1], PAUSE, start, end, moods_at(start)])
        else:
            beats[-1][3] = end  # one stuttered phrase
        time = start
        while time + np.float32(EMOTION_BEAT_SECONDS) <= end:
            if time - beats[-1][2] >= np.float32(EMOTION_BEAT_SECONDS):
                moods = moods_at(time)
                if np.abs(moods - beats[-1][4]).sum(dtype=np.float32) >= np.float32(EMOTION_BEAT_CHANGE):
                    beats.append([time, TURN, time, end, moods_at(time + np.float32(MOOD_SECONDS))])
            time = np.float32(time + np.float32(HOP_SECONDS))
    return beats


def line_beats(npz_path, wav_path):
    import bfa_e33 as B  # ffmpeg loader
    with np.load(npz_path) as z:
        emotion = z["emotion"].astype(np.float32)
        meta = json.loads(str(z["meta"]))
    pcm = B.load_pcm(wav_path)
    # The tail's held emotion is not speech: beats come from the line's own frames.
    emotion = emotion[:max(1, -(-int(round(meta.get("speech_seconds", len(pcm) / SR) * FPS))))]
    return [[round(float(t), 3), int(k), round(float(r), 3), round(float(e), 3)] + [round(float(v), 3) for v in m]
            for t, k, r, e, m in find_beats(pcm, emotion)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("bake", type=pathlib.Path)
    ap.add_argument("--wav", type=pathlib.Path, default=pathlib.Path(__file__).resolve().parent / "wav-all")
    ap.add_argument("--langs", nargs="+", default=["en", "fr-FR"])
    ap.add_argument("--jobs", type=int, default=12)
    a = ap.parse_args()
    for lang in a.langs:
        keys = sorted(json.loads((a.bake / lang / "manifest.json").read_text()))
        with cf.ThreadPoolExecutor(a.jobs) as pool:
            results = list(pool.map(lambda k: line_beats(a.bake / lang / f"{k}.npz", a.wav / lang / f"{k}.wav"), keys))
        out = {k.lower(): b for k, b in zip(keys, results)}
        (a.bake / lang / "beats.json").write_text(json.dumps(out, separators=(",", ":")))
        n = sum(map(len, results))
        kinds = np.bincount([b[1] for r in results for b in r], minlength=3)
        print(f"{lang}: {len(keys)} lines, {n} beats (start {kinds[0]}, pause {kinds[1]}, turn {kinds[2]}), "
              f"{sum(1 for r in results if not r)} lines without any")


if __name__ == "__main__":
    main()
