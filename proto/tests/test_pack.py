"""Check the packs pack.py wrote against the bake, with a reader written from the format description alone.

  python test_pack.py [pack folder] [lines per language] [bake folder] [tongue map] [languages]

Every manifest key must be in the index. For a spread of lines, the curves the player would compute (channels
interpolated between keys, then the pack's table) must match curves computed straight from the bake with the
game's pose asset and the tongue mapping, and the line must have tongue channels exactly when the bake has a moving
tongue for it.
"""
import json
import pathlib
import struct
import sys

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[2]
MAPPING = ROOT / "recon/mapping/mh_arkit_mapping_pose.json"
ARKIT_NAMES = ROOT / "downloads/a2f3-v3.0/bs_skin_Claire.npz"
BAKE = pathlib.Path(sys.argv[3]) if len(sys.argv) > 3 else ROOT / "bake"
sys.path.insert(0, str(ROOT / "proto"))
import tongue_map  # noqa: E402

TONGUE_MAPPING = tongue_map.load(sys.argv[4] if len(sys.argv) > 4 else tongue_map.FIT)
LANGUAGES = sys.argv[5].split(",") if len(sys.argv) > 5 else ["en", "fr-FR"]
STILL = 0.02  # pack.py leaves out channels that never exceed this
ALLOWED = 0.05  # curve units: 8-bit steps, thinning and channels dropped as still, summed over a curve's channels


class Pack:
    def __init__(self, path):
        self.bytes = data = path.read_bytes()
        magic, self.fps, channels, curves, lines, index_size = struct.unpack_from("<4sHHHII", data)
        assert magic == b"BFA4"
        at = 18

        def names(count):
            nonlocal at
            out = []
            for _ in range(count):
                out.append(data[at + 1:at + 1 + data[at]].decode())
                at += 1 + data[at]
            return out

        self.channels, self.curves = names(channels), names(curves)
        self.table = np.zeros((channels, curves))
        for channel in range(channels):
            entries = data[at]
            for curve, weight in struct.iter_unpack("<Hf", data[at + 1:at + 1 + 6 * entries]):
                self.table[channel, curve] = weight
            at += 1 + 6 * entries
        self.index, end = {}, at + index_size
        while at < end:
            size, = struct.unpack_from("<H", data, at)
            key = data[at + 2:at + 2 + size].decode()
            self.index[key] = struct.unpack_from("<II", data, at + 2 + size)
            at += 2 + size + 8
        assert len(self.index) == lines
        self.data = end

    def curves_of(self, key):
        """The line's curve values [frames x curves], as the player computes them, its frames of speech, whether
        it has tongue channels, and its beats as beats.json has them."""
        at = self.data + self.index[key][0]
        frames, speech, count = struct.unpack_from("<HHB", self.bytes, at)
        at += 5
        channels = np.zeros((frames, len(self.channels)))
        tongue = False
        for _ in range(count):
            channel, keys = struct.unpack_from("<BH", self.bytes, at)
            tongue = tongue or self.channels[channel].startswith("tongue:")
            pairs = np.frombuffer(self.bytes, dtype=[("frame", "<u2"), ("value", "u1")], count=keys, offset=at + 3)
            channels[:, channel] = np.interp(np.arange(frames), pairs["frame"], pairs["value"] / 255)
            at += 3 + 3 * keys
        beats = []
        for i in range(self.bytes[at]):
            time, resume, phrase_end, kind, *moods = struct.unpack_from("<HHHB7B", self.bytes, at + 1 + 14 * i)
            beats.append([time / 100, kind, resume / 100, phrase_end / 100] + [mood / 255 for mood in moods])
        at += 1 + 14 * len(beats)
        assert at == self.data + sum(self.index[key])
        return channels @ self.table, speech, tongue, beats


def expected_beats(lang):
    """{line key: beats} of a language, in time order; empty when the bake has no beats.json."""
    path = BAKE / lang / "beats.json"
    return {key: sorted(beats) for key, beats in json.loads(path.read_text()).items()} if path.exists() else {}


def same_beats(got, want):
    """Whether beats read from a pack are the bake's, within what the pack's units allow."""
    return len(got) == len(want) and all(
        a[1] == b[1] and np.allclose([a[0], a[2], a[3]], [b[0], b[2], b[3]], atol=0.0051) and np.allclose(a[4:], b[4:], atol=0.003)
        for a, b in zip(got, want))


def expected_speech_frames(npz_path):
    """A line's frames of speech from the bake: all of them when the bake has no tail."""
    with np.load(npz_path) as baked:
        meta, frames = json.loads(str(baked["meta"])), len(baked["arkit"])
    return min(round(meta["speech_seconds"] * 60), frames) if "speech_seconds" in meta else frames


def expected_tongue(npz_path):
    """Whether the bake has a moving tongue for the line."""
    with np.load(npz_path) as baked:
        tongue = tongue_map.values(baked, TONGUE_MAPPING)
    return tongue is not None and bool((np.round(np.clip(tongue, 0, 1) * 255) / 255).max() > STILL)


def expected_curves(npz_path, curves):
    """Curve values straight from the bake: ARKit weights through the game's pose asset, with pack.py's gains."""
    from pack import balanced, curve_gain
    asset = json.loads(MAPPING.read_text())
    arkit = [name.decode() for name in np.load(ARKIT_NAMES)["poseNames"]][1:]
    rows = {pose.lower(): np.asarray(row) for pose, row in zip(asset["poses"], asset["values"])}
    columns = [asset["curves"].index(curve) for curve in curves]
    gains = np.array([curve_gain(curve) for curve in curves])
    with np.load(npz_path) as baked:
        weights = balanced(baked["arkit"].astype(np.float64), json.loads(str(baked["meta"]))["face"])
        tongue = tongue_map.values(baked, TONGUE_MAPPING)
    values = np.zeros((len(weights), len(curves)))
    for i, curve in enumerate(tongue_map.CURVES if tongue is not None else []):
        if curve in curves:
            values[:, curves.index(curve)] += np.clip(tongue[:, i], 0, 1)
    for i, pose in enumerate(arkit):
        if pose.lower() in rows:
            values += np.outer(weights[:, i], rows[pose.lower()][columns] * gains)
    close = np.minimum(weights[:, arkit.index("mouthClose")], weights[:, arkit.index("jawOpen")])
    for i, curve in enumerate(curves):
        if "mouthLipsTogether" in curve:
            values[:, i] += close
    return values


def main():
    folder = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist/next/BetterFacialAnimations/data"
    per_language = int(sys.argv[2]) if len(sys.argv) > 2 else 40
    worst, lines, lowest, highest, with_tongue, beat_count = 0.0, 0, 0.0, 0.0, 0, 0
    for lang in LANGUAGES:
        pack = Pack(folder / f"{lang}.bfa")
        keys = sorted(json.loads((BAKE / lang / "manifest.json").read_text()))
        beats = expected_beats(lang)
        missing = [key for key in keys if key.lower() not in pack.index]
        assert not missing, f"{lang}: {len(missing)} lines missing, first {missing[0]}"
        for key in keys[:: max(1, len(keys) // per_language)]:
            got, speech, tongue, got_beats = pack.curves_of(key.lower())
            assert same_beats(got_beats, beats.get(key.lower(), [])), key
            beat_count += len(got_beats)
            assert tongue == expected_tongue(BAKE / lang / f"{key}.npz"), key
            with_tongue += tongue
            want = expected_curves(BAKE / lang / f"{key}.npz", pack.curves)
            assert got.shape == want.shape, key
            assert speech == expected_speech_frames(BAKE / lang / f"{key}.npz"), key
            worst = max(worst, float(np.abs(got - want).max()))
            lowest, highest = min(lowest, float(got.min())), max(highest, float(got.max()))
            lines += 1
        print(f"{lang}: {len(keys)} keys present, {len(pack.channels)} channels, {len(pack.curves)} curves")
    assert worst <= ALLOWED, f"worst curve error {worst:.4f} > {ALLOWED}"
    print(f"ok: {lines} lines within {ALLOWED} (worst {worst:.4f}), {with_tongue} with tongue, {beat_count} beats; "
          f"curve values span {lowest:.3f} to {highest:.3f}")


if __name__ == "__main__":
    main()
