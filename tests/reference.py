"""What a pack should hold, worked out from the bake another way than the packer and the player do: a reader written
from the format description alone, and the curves, beats, speech length and tongue computed straight from the bake
with the game's pose asset and the tongue mapping. Only the packer's tuning (soft cap, squint, gains, and how the lips
are brought to where Audio2Face has them; where the rig leaves the lips is worked out here again) is shared.
"""
import json
import multiprocessing
import os
import pathlib
import struct

import numpy as np

import tongue_map
from pack import (ARKIT, CLOSURE, EASE_STEPS, JAW_SHARE, LIFT_ROOM, LIFTING, LIP_RIG, LIP_ROWS, PARTING, PLACES, SMILE, TOUCH,
                  balanced, curve_gain)

MAPPING = pathlib.Path(__file__).resolve().parents[1] / "recon/mapping/mh_arkit_mapping_pose.json"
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


def expected_beats(bake):
    """{line key: beats} of a language's bake, in time order; empty when the bake has no beats.json."""
    path = bake / "beats.json"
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


def expected_tongue(npz_path, tongue_mapping):
    """Whether the bake has a moving tongue for the line."""
    with np.load(npz_path) as baked:
        tongue = tongue_map.values(baked, tongue_mapping)
    return tongue is not None and bool((np.round(np.clip(tongue, 0, 1) * 255) / 255).max() > STILL)


def turn(x, y, z):
    """Degrees about x, then y, then z, as a matrix."""
    (cx, cy, cz), (sx, sy, sz) = np.cos(np.radians([x, y, z])), np.sin(np.radians([x, y, z]))
    about_x = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    about_y = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    about_z = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    return about_z @ about_y @ about_x


class Rig:
    """The game face's lips by its rig (pipeline/lip_rig.npz, described in lip_rig.py), one frame at a time: the
    edges of the upper and of the lower lip at each of PLACES."""

    def __init__(self, face):
        with np.load(LIP_RIG) as file:
            self.rig = {name[len(face) + 1:]: file[name] for name in file.files if name.startswith(face + "_")}
        self.controls = [str(control) for control in self.rig["controls"]]
        self.rest = self.lip_joints({})
        open_jaw = self.lip_joints({"CTRL_expressions_jawOpen": 1.0})
        self.parted = (open_jaw[1][0] - self.rest[1][0]) - (open_jaw[0][0] - self.rest[0][0])  # in the middle
        self.up = np.zeros(3)  # against the axis the jaw mostly drops along
        self.up[np.abs(self.parted).argmax()] = -np.sign(self.parted[np.abs(self.parted).argmax()])

    def lip_joints(self, curves):
        """The upper and the lower lip's edge at every place, (places, 3) each, for {curve: value}."""
        rig = self.rig
        values = np.array([float(curves.get(control, 0.0)) for control in self.controls])
        products = np.ones(int(rig["psd_count"]))
        np.multiply.at(products, rig["psd"][:, 0].astype(int), values[rig["psd"][:, 1].astype(int)] * rig["psd"][:, 2])
        offsets = rig["joints"].astype(np.float64) @ np.concatenate([values, np.clip(products, 0.0, 1.0)])
        lips = []
        for chains in (rig["upper"], rig["lower"]):
            places = []
            for chain in chains:
                place, frame = np.zeros(3), np.eye(3)
                for joint in chain[chain >= 0]:
                    moved = offsets[joint * 9:joint * 9 + 6]
                    place = place + frame @ (rig["translate"][joint] + moved[:3])
                    frame = frame @ rig["orient"][joint] @ turn(*moved[3:])
                places.append(place)
            lips.append(np.array(places))
        return lips

    def lips(self, curves):
        """Per place the opening between the lips and how far the upper one has risen (straight up), both in units
        of what a full jawOpen parts the middle of the lips by."""
        upper, lower = (moved - rest for moved, rest in zip(self.lip_joints(curves), self.rest))
        length = np.linalg.norm(self.parted)
        return (lower - upper) @ self.parted / length ** 2, upper @ self.up / length

    def gap(self, curves):
        return self.lips(curves)[0]

    def lift(self, curves):
        return self.lips(curves)[1]


class Poses:
    """ARKit weights -> {curve: value}, by the game's pose asset with pack.py's gains; mouthClose drives the four
    lips-together curves."""

    def __init__(self):
        asset = json.loads(MAPPING.read_text())
        rows = {pose.lower(): row for pose, row in zip(asset["poses"], asset["values"])}
        self.moved = {pose: {curve: weight * curve_gain(curve) for curve, weight in zip(asset["curves"], rows.get(pose.lower(), []))
                             if weight and curve.startswith("CTRL_expressions_")} for pose in ARKIT}
        self.moved["mouthClose"] = {f"CTRL_expressions_mouthLipsTogether{side}": 1.0 for side in ("UL", "UR", "DL", "DR")}

    def curves(self, weights):
        out = {}
        for pose, weight in zip(ARKIT, weights):
            for curve, by in self.moved[pose].items():
                out[curve] = out.get(curve, 0.0) + weight * by
        return out


def model_lips(baked, face, first=None):
    """Audio2Face's own lips in a bake file, per frame and place: (lip_gap, rise of the upper lip or None), or None
    for a bake older than lips.py. From the skin coefficients by lips.py's rows where the file has them, else the
    middle's lip_gap and upper_lip (which counts downwards) at every place. first: the line's file in the first
    bake (pack.py --closures-from): where its lips touched its lip_gap counts if smaller, fading out by CLOSURE."""
    if "lip_gap" not in baked.files:
        return None
    frames = len(baked["arkit"])
    if "coeff" in baked.files and len(baked["coeff"]) == frames and LIP_ROWS.exists():
        with np.load(LIP_ROWS) as rows:
            read = np.einsum("fk,prk->fpr", baked["coeff"].astype(np.float64), rows[face].astype(np.float64))
        gap, lift = read[:, :, 0], read[:, :, 1]
    else:
        gap = np.tile(baked["lip_gap"].astype(np.float64)[:, None], len(PLACES))
        lift = -np.tile(baked["upper_lip"].astype(np.float64)[:, None], len(PLACES)) if "upper_lip" in baked.files else None
    if first is not None and "lip_gap" in first.files and len(first["arkit"]) == frames:
        before = model_lips(first, face)[0]
        shut = 1.0 - np.clip((before[:, :1] - TOUCH[face][0]) / CLOSURE, 0.0, 1.0)
        gap = np.minimum(gap, gap + (before - gap) * shut)
    return gap, lift


def lip_limits(model, face):
    """What the pack holds the game face's lips to, per frame and place: the largest opening (Audio2Face's past
    where its lips touch; away from the middle the middle's if that is larger) and the highest the upper lip may
    be (Audio2Face's highest place, at least its rest, and LIFT_ROOM; None when the bake does not say)."""
    gap, lift = model
    opening = np.maximum(gap - TOUCH[face], 0.0)
    opening = np.maximum(opening, opening[:, :1])
    highest = None if lift is None else np.tile((np.maximum(lift.max(axis=1), 0.0) + LIFT_ROOM)[:, None], len(PLACES))
    return opening, highest


def expected_weights(weights, model, face, lifted=False):
    """The balanced ARKit weights with the lips seen to (pack.py, "Lips where Audio2Face has them"). model:
    model_lips(). The LIFTING poses and then the smile give way until the upper lip is no higher than Audio2Face's;
    mouthClose takes back as much of the jaw's parting of the middle of the lips as brings them to Audio2Face's
    opening; the PARTING poses give way for what is left, at every place. Without a model (a bake older than
    lips.py), mouthClose is the solve's, limited to jawOpen. lifted: stop after the upper lip (mouthClose at 0)."""
    weights = weights.copy()
    close = ARKIT.index("mouthClose")
    if model is None:
        weights[:, close] = np.minimum(weights[:, close], weights[:, ARKIT.index("jawOpen")])
        return weights
    # Frame by frame in Python, and each frame on its own: the frames are shared out over the cores.
    gap, lift = model
    parts = [slice(at, at + FRAMES_AT_ONCE) for at in range(0, len(weights), FRAMES_AT_ONCE)]
    done = in_parallel(_expected_frames, [(weights[part], gap[part], None if lift is None else lift[part], face, lifted) for part in parts])
    return np.concatenate(done) if done else weights


def _expected_frames(weights, gap, lift, face, lifted):
    close = ARKIT.index("mouthClose")
    rig, poses = Rig(face), Poses()
    lifting, smile, parting = ([ARKIT.index(pose) for pose in names] for names in (LIFTING, SMILE, PARTING))
    openings, highest = lip_limits((gap, lift), face)

    def give_way(frame, columns, measure, most):
        """The largest share of the poses, to 1/256, that leaves the measure at `most` or under at every place, or
        as near as the poses can bring it."""
        def measured(share):
            tried = frame.copy()
            tried[columns] *= share
            return measure(poses.curves(tried))
        if (measured(1.0) <= most).all():
            return
        most = np.maximum(most, measured(0.0))
        share = 0.0
        for step in range(1, EASE_STEPS + 1):
            if (measured(share + 0.5 ** step) <= most).all():
                share += 0.5 ** step
        frame[columns] *= share

    for number, frame in enumerate(weights):
        frame[close] = 0.0
        if highest is not None:
            give_way(frame, lifting, rig.lift, highest[number])
            give_way(frame, smile, rig.lift, highest[number])
        if lifted:
            continue
        opening = openings[number]
        loose = rig.gap(poses.curves(frame))[0]
        frame[close] = 1.0
        together = rig.gap(poses.curves(frame))[0]
        frame[close] = 0.0
        if loose > opening[0]:  # the least of it, to 1/256, that brings the middle there; all of it if none does
            least = 1.0
            for step in range(1, EASE_STEPS + 1):
                frame[close] = least - 0.5 ** step
                if rig.gap(poses.curves(frame))[0] <= opening[0]:
                    least -= 0.5 ** step
            frame[close] = least * min(max((loose - together) / JAW_SHARE, 0.0), 1.0)  # fading out over a shut jaw
        give_way(frame, parting, rig.gap, opening)
    return weights


WORKERS = min(os.cpu_count() or 1, 16)
FRAMES_AT_ONCE = 24
_curves = {}  # expected_curves() results: the tests ask for the same lines more than once


def in_parallel(function, jobs):
    """[function(*job) for job in jobs], on several cores: these checks go frame by frame in Python."""
    if len(jobs) < 2 or WORKERS < 2 or multiprocessing.current_process().daemon:
        return [function(*job) for job in jobs]
    with multiprocessing.get_context("fork").Pool(min(WORKERS, len(jobs))) as pool:
        return pool.starmap(function, jobs, chunksize=1)


def lips_of(rows, face, curves=None):
    """Rig(face).lips() of each row, as (gaps, lifts): a row is ARKit weights, or with `curves` the values of those
    curves. On several cores."""
    parts = [rows[at:at + 4 * FRAMES_AT_ONCE] for at in range(0, len(rows), 4 * FRAMES_AT_ONCE)]
    done = [each for part in in_parallel(_lips_of, [(part, face, curves) for part in parts]) for each in part]
    return [np.array(part) for part in zip(*done)]


def _lips_of(rows, face, curves):
    rig, poses = Rig(face), Poses()
    return [rig.lips(poses.curves(row) if curves is None else dict(zip(curves, row))) for row in rows]


def _curves_key(npz_path, curves, first_path):
    return str(npz_path), tuple(curves), None if first_path is None else str(first_path)


def expected_curves(npz_path, curves, tongue_mapping, first_path=None):
    """Curve values straight from the bake: ARKit weights through the game's pose asset, with pack.py's gains."""
    key = _curves_key(npz_path, curves, first_path)
    if key not in _curves:
        _curves[key] = _expected_curves(npz_path, curves, tongue_mapping, first_path)
    return _curves[key]


def _expected_curves(npz_path, curves, tongue_mapping, first_path=None):
    asset = json.loads(MAPPING.read_text())
    rows = {pose.lower(): np.asarray(row) for pose, row in zip(asset["poses"], asset["values"])}
    columns = [asset["curves"].index(curve) for curve in curves]
    gains = np.array([curve_gain(curve) for curve in curves])
    with np.load(npz_path) as baked:
        face = json.loads(str(baked["meta"]))["face"]
        weights = balanced(baked["arkit"].astype(np.float64), face)
        tongue = tongue_map.values(baked, tongue_mapping)
        if first_path is None:
            model = model_lips(baked, face)
        else:
            with np.load(first_path) as first:
                model = model_lips(baked, face, first)
    weights = expected_weights(weights, model, face)
    values = np.zeros((len(weights), len(curves)))
    for i, curve in enumerate(tongue_map.CURVES if tongue is not None else []):
        if curve in curves:
            values[:, curves.index(curve)] += np.clip(tongue[:, i], 0, 1)
    for i, pose in enumerate(ARKIT):
        if pose.lower() in rows:
            values += np.outer(weights[:, i], rows[pose.lower()][columns] * gains)
    close = weights[:, ARKIT.index("mouthClose")]
    for i, curve in enumerate(curves):
        if "mouthLipsTogether" in curve:
            values[:, i] += close
    return values

