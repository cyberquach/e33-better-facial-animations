"""Pack the baked facial animation (bake/<lang>/**/*.npz) into the files the in-game player reads.

  python pack.py [--bake ../bake] [--out ../player/BetterFacialAnimations/data] [--lang en fr-FR] [--jobs N]
                 [--tongue-map tongue_map.json]

The pack holds the whole face as the bake has it: ARKit-52 weights per voice line, plus one table that turns them
into the MetaHuman CTRL_expressions_* curves the game's faces read. A line's frames cover the speech and, after it,
a short tail in which the face settles into the pose the player then holds; the pack says where the speech ends. The player applies the table every frame, so
the stored values stay 0..1 (ARKit weights) while the curves it produces are free to be negative or above 1.

  1. Channels are the ARKit poses that move anywhere in the bake (eye look, jaw and mouth sideways and tongue
     never do). The game's pose asset has no row for mouthClose, "lips together while the jaw is open"; here it
     drives mouthLipsTogether{UL,UR,DL,DR}, by as much as it takes to bring the lips of the game's faces as near
     each other as Audio2Face's own are (see "Lips where Audio2Face has them"). A line baked without lip_gap
     (lips.py) keeps the solve's mouthClose, limited to jawOpen.
  2. The table is the game's own ARKit pose asset (recon/mapping/mh_arkit_mapping_pose.json): per channel, the
     CTRL curves it moves and by how much, times the curve's curve_gain(). A curve's value is the sum over
     channels of weight x channel value.
  3. The tongue is not part of ARKit's poses. Lines baked with tongue motion (tongue_map.py) get one more channel
     per tongue curve, named "tongue:<curve>", that drives that curve alone. A line without tongue channels
     tells the player to leave the tongue to the game.
  4. Per line, channels that never move are left out, values are quantised to 8 bits and each channel is thinned
     to the keys a linear interpolation needs (error <= TOLERANCE).
  5. A line's beats (bake/<lang>/beats.json, written by beats.py) are the moments the speaker's eyes may leave the
     listener: the line's start, the pauses between phrases and large changes of emotion, each with the emotion of
     the words that follow. A language without that file is packed without beats.

File format (<lang>.bfa, little endian):
  header    "BFA4", u16 frames per second, u16 channel count, u16 curve count, u32 line count,
            u32 size of the index in bytes
  channels  channel count x (u8 length, ARKit pose name)
  curves    curve count x (u8 length, curve name)
  table     channel count x (u8 entries, entries x (u16 curve number, f32 weight))
  index     line count x (u16 length, line key, u32 offset into data, u32 size), sorted by key
  data      per line: u16 frames, u16 frames of speech (the rest is the tail), u8 channel count, then per channel
            u8 channel number, u16 key count, key count x (u16 frame, u8 value (0-255 = 0.0-1.0));
            then u8 beat count and per beat u16 time, u16 time the words resume, u16 time they next stop (all in
            1/100 s from the line's start), u8 kind (0 start, 1 pause, 2 turn) and 7 x u8 moods (0-255 = 0.0-1.0:
            neutral, angry, happy, sad, afraid, surprised, disgusted)
A line key is the SoundWave's path under Content, lower case (Unreal paths ignore case).
"""
import os

for _threads in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_threads, "1")  # the lines are packed in parallel: threads inside each only get in the way

import argparse  # noqa: E402
import json  # noqa: E402
import multiprocessing  # noqa: E402
import pathlib  # noqa: E402
import struct  # noqa: E402
import sys  # noqa: E402

import numpy as np  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import tongue_map  # noqa: E402

ROOT = HERE.parent
MAPPING = ROOT / "recon/mapping/mh_arkit_mapping_pose.json"
# The bake's 52 ARKit poses, in its column order: Audio2Face-3D's (poseNames of its bs_skin_*.npz, less 'neutral').
ARKIT = """eyeBlinkLeft eyeLookDownLeft eyeLookInLeft eyeLookOutLeft eyeLookUpLeft eyeSquintLeft eyeWideLeft eyeBlinkRight
eyeLookDownRight eyeLookInRight eyeLookOutRight eyeLookUpRight eyeSquintRight eyeWideRight jawForward jawLeft jawRight
jawOpen mouthClose mouthFunnel mouthPucker mouthLeft mouthRight mouthSmileLeft mouthSmileRight mouthFrownLeft
mouthFrownRight mouthDimpleLeft mouthDimpleRight mouthStretchLeft mouthStretchRight mouthRollLower mouthRollUpper
mouthShrugLower mouthShrugUpper mouthPressLeft mouthPressRight mouthLowerDownLeft mouthLowerDownRight
mouthUpperUpLeft mouthUpperUpRight browDownLeft browDownRight browInnerUp browOuterUpLeft browOuterUpRight cheekPuff
cheekSquintLeft cheekSquintRight noseSneerLeft noseSneerRight tongueOut""".split()
CURVE_PREFIX = "CTRL_expressions_"  # the pose asset also lists morph target curves; RigLogic makes those itself
MOUTH_CLOSE = [CURVE_PREFIX + f"mouthLipsTogether{side}" for side in ("UL", "UR", "DL", "DR")]

FPS = 60  # the bake's ARKit frame rate; key times are stored in these frames
TOLERANCE = 0.012  # largest error (ARKit weight, 0-1) thinning may add; about three 8-bit steps
STILL = 0.02  # a channel that never exceeds this is left out of the line
BEAT_TICKS = 100  # beat times are stored in these parts of a second
MAX_BEATS = 255
# Every curve that moves the upper lip drives the game's face at UPPER_LIP_GAIN, the rest of the face at 1.0. That
# covers its raise and roll (most of it on the male face), purse, funnel, press and the like, and jawChinRaiseU*,
# which mouthShrugUpper drives and which pushes the upper lip up as the lower lip rises. The lips-together curves
# are left whole so the lips still meet on m/b/p. At full movement the upper lip can read as exaggerated; damped
# (0.25, 0.40) it read as stiff, which was worse. The player's upper_lip_max setting now holds the extremes.
UPPER_LIP_GAIN = 1.0


def curve_gain(curve):
    """How strongly the pack drives this CTRL curve (1.0 = as the game's pose asset has it)."""
    name = curve[len(CURVE_PREFIX):] if curve.startswith(CURVE_PREFIX) else curve
    if name.startswith("mouthLipsTogether"):
        return 1.0
    upper = name.startswith(("mouthUpperLip", "jawChinRaiseU")) or (name.startswith("mouth") and name[-2:] in ("UL", "UR"))
    return UPPER_LIP_GAIN if upper else 1.0


# The mouth's extremes read as too much: jaw* and mouth* weights pass unchanged up to CAP_KNEE,
# then bend smoothly (same slope at the knee) towards CAP, which they never pass. About 1.6% of mouth samples are
# above the knee, so ordinary speech is untouched.
CAP_KNEE, CAP = 0.45, 0.67


# Lips where Audio2Face has them. Audio2Face-3D animates NVIDIA's own heads; the ARKit weights are a fit to those, and
# on the game's MetaHuman faces the same weights leave the lips a few millimetres further apart: where Audio2Face's
# lips are 1 to 2 mm apart, the game's were 3 to 4 (the jaw parts a MetaHuman's lips more, and only
# mouthLipsTogether* brings them back together over an open jaw; the ARKit solve never asks for it, because on
# NVIDIA's heads the pose hardly moves the lips). On m, b and p that is an open mouth. So the lips are not left to
# the weights: every frame, the opening between the game face's lips is worked out from its own rig (lip_rig.py)
# and brought down to the opening between Audio2Face's (lips.py's lip_gap), both in units of what a full jawOpen
# parts the lips by:
#
#   1. mouthClose, here the channel that drives mouthLipsTogether{UL,UR,DL,DR}, takes back as much of the jaw's
#      parting as it takes: none where the lips are no further apart than Audio2Face's, all of it where
#      Audio2Face's touch.
#   2. What is left then comes from poses that part the lips of a MetaHuman and not NVIDIA's (EASED); those are
#      scaled down by as much as it takes. mouthShrugUpper lifts a MetaHuman's upper lip 2 mm off the lower one;
#      the solve gives Mark's m/b/p 0.18 of mouthUpperUp against 0.7 of mouthRollUpper, which cancel on NVIDIA's
#      shapes and not here.
#
# Nothing switches: both steps are continuous in the lip opening, so the game's lips move as Audio2Face's do, frame
# for frame, and are shut exactly when and as long as its are. Lips that Audio2Face leaves less far apart than the
# weights do are left alone (the mouth's soft cap is one reason they would be).
#
#   TOUCH       the lip_gap at which the head's lips part, seen in its mesh: they lie pressed at rest, and Claire's
#               still touch at 0.05. The opening to follow is lip_gap beyond that.
#   JAW_SHARE   mouthClose is worked out against at least this much parting by the jaw (0.3 mm), so that it fades
#               out over a shut jaw, where it closes nothing, rather than flicker.
#
# Measured on 290 lines: the game's lips are further apart than Audio2Face's by 0.03 mm on average (2.5 mm on the
# Claire face and 0.9 mm on Mark following the solve alone), and at the start of words in m, b and p (faster-whisper
# word times) they come within half a millimetre on 85% of Claire's and 92% of Mark's, which is Audio2Face's own 86%
# and 92%; following the solve it was 12% and 49%. The rest are closures Audio2Face itself stops about a millimetre
# short. An earlier version (2.8) shut the lips outright whenever Audio2Face's were near, and finished such
# closures; the lips then moved up to 15 mm in a frame where Audio2Face's move 5, which showed as a snap.
TOUCH = {"Claire": 0.05, "Mark": 0.01}
JAW_SHARE = 0.01
EASE_STEPS = 8  # halvings in step 2: to 1/256 of a pose's weight, the pack's own step
EASED = ("mouthLowerDownLeft", "mouthLowerDownRight", "mouthUpperUpLeft", "mouthUpperUpRight", "mouthFunnel",
         "mouthShrugUpper")
LIP_RIG = HERE / "lip_rig.npz"

TONGUE = "tongue:"  # prefix of the tongue channels' names
# The tongue moves by tongue channels alone, which is how the player tells a line with tongue motion from one
# without. (The pose asset has a stray -0.005 of tongueRollDown on noseSneerLeft; the bake never uses ARKit's tongueOut.)
TONGUE_CURVES = CURVE_PREFIX + "tongue"


def channel_names():
    """Every channel a line can have, in load_line's column order: the ARKit poses, then the tongue curves."""
    return ARKIT + [TONGUE + curve for curve in tongue_map.CURVES]


def load_table(channels):
    """(curve names, {channel: [(curve number, weight)]}) from the game's pose asset, for these ARKit poses."""
    asset = json.loads(MAPPING.read_text())
    assert str(asset["additive"]).lower() == "true", "pose rows are expected to be offsets from the base pose"
    pose_row = {pose.lower(): row for pose, row in zip(asset["poses"], asset["values"])}
    moved = {}
    for channel in channels:
        if channel.startswith(TONGUE):
            moved[channel] = {channel[len(TONGUE):]: 1.0}
            continue
        row = pose_row.get(channel.lower(), [])
        moved[channel] = {curve: weight * curve_gain(curve) for curve, weight in zip(asset["curves"], row)
                          if curve.startswith(CURVE_PREFIX) and weight != 0.0 and not curve.startswith(TONGUE_CURVES)}
    if "mouthClose" in channels:
        moved["mouthClose"] = {curve: 1.0 for curve in MOUTH_CLOSE}
    curves = sorted({curve for weights in moved.values() for curve in weights})
    number = {curve: i for i, curve in enumerate(curves)}
    return curves, {channel: [(number[c], w) for c, w in weights.items()] for channel, weights in moved.items()}


def soft_cap(x):
    """Identity up to CAP_KNEE, then CAP_KNEE + (CAP - CAP_KNEE) * tanh(excess / (CAP - CAP_KNEE))."""
    room = CAP - CAP_KNEE
    return np.where(x > CAP_KNEE, CAP_KNEE + room * np.tanh((x - CAP_KNEE) / room), x)


def capped(weights):
    """ARKit weights [frames x 52] with the jaw and mouth channels soft-capped."""
    out = np.array(weights, dtype=np.float64 if weights.dtype == np.float64 else np.float32)
    out[:, CAPPED_COLUMNS] = soft_cap(out[:, CAPPED_COLUMNS])
    return out


def balanced(weights, face):
    """capped() weights, with Claire's eye squint made even (see SQUINT_COLUMNS)."""
    out = capped(weights)
    if face == "Claire":
        out[:, SQUINT_COLUMNS] = out[:, SQUINT_COLUMNS].mean(axis=1, keepdims=True)
    return out


def rotations(degrees):
    """(..., 3) degrees about x, y, z, applied in that order -> (..., 3, 3) for column vectors."""
    radians = np.radians(degrees)
    (cx, cy, cz), (sx, sy, sz) = np.moveaxis(np.cos(radians), -1, 0), np.moveaxis(np.sin(radians), -1, 0)
    return np.stack([np.stack([cy * cz, sx * sy * cz - cx * sz, cx * sy * cz + sx * sz], -1),
                     np.stack([cy * sz, sx * sy * sz + cx * cz, cx * sy * sz - sx * cz], -1),
                     np.stack([-sy, sx * cy, cx * cy], -1)], -2)


class Lips:
    """Where ARKit weights leave the lips of the game's faces: the opening between the middle of the upper and of
    the lower lip, by the face's rig (lip_rig.py), in units of what a full jawOpen parts them by."""

    def __init__(self, face):
        with np.load(LIP_RIG) as file:
            rig = {name[len(face) + 1:]: file[name] for name in file.files if name.startswith(face + "_")}
        column = {str(curve): i for i, curve in enumerate(rig.pop("controls"))}
        self.rig = rig = {name: values.astype(np.float64) for name, values in rig.items()}
        curves, table = load_table(ARKIT)
        self.curves = np.zeros((len(ARKIT), len(column)))  # ARKit weights -> the rig's controls
        for i, pose in enumerate(ARKIT):
            for curve, weight in table[pose]:
                if curves[curve] in column:
                    self.curves[i, column[curves[curve]]] = weight
        # Correctives as one product: per corrective its controls and their weights, padded with a control that is
        # always 1. One that needs a control no ARKit pose drives is always 0 and is left out.
        driven = np.append(np.abs(self.curves).max(axis=0) > 0, True)
        terms = [[] for _ in range(int(rig["psd_count"]))]
        for number, control, weight in rig["psd"]:
            terms[int(number)].append((int(control), weight))
        self.live = [i for i, term in enumerate(terms) if all(driven[control] for control, _ in term)]
        most = max(len(terms[i]) for i in self.live)
        self.psd_controls = np.array([[c for c, _ in terms[i]] + [len(column)] * (most - len(terms[i])) for i in self.live])
        self.psd_weights = np.array([[w for _, w in terms[i]] + [1.0] * (most - len(terms[i])) for i in self.live])
        self.offsets = np.hstack([rig["joints"][:, :len(column)], rig["joints"][:, len(column):][:, self.live]]).T
        self.chains = [rig[name].astype(int) for name in ("upper", "lower")]
        self.rest = self.joints(np.zeros((1, len(ARKIT))))
        open_jaw = np.zeros((1, len(ARKIT)))
        open_jaw[0, JAW_OPEN_COLUMN] = 1.0
        parted = np.subtract(*[moved - rest for moved, rest in zip(self.joints(open_jaw), self.rest)][::-1])[0]
        self.full = np.linalg.norm(parted)
        self.apart = parted / self.full  # the way the lower lip leaves the upper

    def joints(self, weights):
        """The upper and the lower lip joint's place per frame, (frames, 3) each, in centimetres."""
        rig = self.rig
        controls = np.hstack([weights @ self.curves, np.ones((len(weights), 1))])
        psd = np.clip((controls[:, self.psd_controls] * self.psd_weights).prod(axis=2), 0.0, 1.0)
        offsets = (np.hstack([controls[:, :-1], psd]) @ self.offsets).reshape(len(controls), len(self.rig["translate"]), 9)
        places = []
        for chain in self.chains:
            place, turn = None, None
            for joint in chain:
                step = rig["translate"][joint] + offsets[:, joint, :3]
                turned = rig["orient"][joint] @ rotations(offsets[:, joint, 3:6])
                if place is None:
                    place, turn = step, turned
                else:
                    place, turn = place + np.einsum("nij,nj->ni", turn, step), turn @ turned
            places.append(place)
        return places

    def gap(self, weights):
        upper, lower = (moved - rest for moved, rest in zip(self.joints(weights), self.rest))
        return (lower - upper) @ self.apart / self.full


def lips(face):
    if face not in LIPS:
        LIPS[face] = Lips(face)
    return LIPS[face]


def lips_followed(weights, lip_gap, face):
    """ARKit weights [frames x 52] that leave the game face's lips no further apart than Audio2Face's are (see
    "Lips where Audio2Face has them"). mouthClose becomes the lips-together channel."""
    rig = lips(face)
    weights = np.array(weights, np.float64)
    opening = np.maximum(np.asarray(lip_gap, np.float64) - TOUCH[face], 0.0)
    weights[:, MOUTH_CLOSE_COLUMN] = 1.0
    together = rig.gap(weights)
    weights[:, MOUTH_CLOSE_COLUMN] = 0.0
    loose = rig.gap(weights)
    weights[:, MOUTH_CLOSE_COLUMN] = np.clip((loose - opening) / np.maximum(loose - together, JAW_SHARE), 0.0, 1.0)
    wide = np.flatnonzero(rig.gap(weights) > opening)  # the jaw's share is taken back and the lips are still too far apart
    low, high = np.zeros(len(wide)), np.ones(len(wide))
    for _ in range(EASE_STEPS):  # the eased poses work on each other: halve the range rather than draw a line
        middle = (low + high) / 2
        eased = weights[wide]
        eased[:, EASED_COLUMNS] *= middle[:, None]
        near = rig.gap(eased) <= opening[wide]
        low, high = np.where(near, middle, low), np.where(near, high, middle)
    weights[np.ix_(wide, EASED_COLUMNS)] *= low[:, None]
    return weights


def tuned(baked):
    """A bake file's ARKit weights as the pack has them: balanced(), then lips_followed()."""
    face = json.loads(str(baked["meta"]))["face"]
    weights = balanced(baked["arkit"].astype(np.float32), face)
    if "lip_gap" in baked.files:
        return lips_followed(weights, baked["lip_gap"], face).astype(np.float32)
    # baked before lips.py: what the solve gave for mouthClose, which is close to nothing
    weights[:, MOUTH_CLOSE_COLUMN] = np.minimum(weights[:, MOUTH_CLOSE_COLUMN], weights[:, JAW_OPEN_COLUMN])
    return weights


def load_line(npz_path):
    """A line's values [frames x channel_names()], 8-bit steps, and its frames of speech.

    The tuned() ARKit weights, then the tongue curves (zero when the line has none).
    """
    with np.load(npz_path) as baked:
        meta = json.loads(str(baked["meta"]))
        weights = tuned(baked)
        tongue = tongue_map.values(baked, TONGUE_MAPPING)
    if tongue is None:
        tongue = np.zeros((len(weights), len(tongue_map.CURVES)), np.float32)
    assert len(tongue) == len(weights), f"{npz_path}: {len(tongue)} tongue frames for {len(weights)} face frames"
    weights = np.hstack([weights, tongue])
    speech = round(meta["speech_seconds"] * FPS) if "speech_seconds" in meta else len(weights)  # no tail baked
    return np.round(np.clip(weights, 0.0, 1.0) * 255) / 255, min(speech, len(weights))


def moving_columns(npz_path):
    values, _ = load_line(npz_path)
    return values.max(0) > STILL


def thin(values):
    """Frames to keep so that linear interpolation between them stays within TOLERANCE (Douglas-Peucker)."""
    keep = {0, len(values) - 1}
    spans = [(0, len(values) - 1)]
    while spans:
        first, last = spans.pop()
        if last - first < 2:
            continue
        inside = np.arange(first + 1, last)
        line = values[first] + (values[last] - values[first]) * (inside - first) / (last - first)
        error = np.abs(values[inside] - line)
        worst = int(error.argmax())
        if error[worst] > TOLERANCE:
            middle = first + 1 + worst
            keep.add(middle)
            spans += [(first, middle), (middle, last)]
    return sorted(keep)


def beat_bytes(beats):
    """A line's beats as stored; each is [time, kind, resume, phrase end, 7 moods], times in seconds."""
    beats = sorted(beats)[:MAX_BEATS]
    ticks = lambda seconds: min(round(seconds * BEAT_TICKS), 0xFFFF)
    return struct.pack("<B", len(beats)) + b"".join(
        struct.pack("<HHHB7B", ticks(time), ticks(resume), ticks(phrase_end), int(kind),
                    *(round(min(max(mood, 0.0), 1.0) * 255) for mood in moods))
        for time, kind, resume, phrase_end, *moods in beats)


def pack_line(job):
    """One line's data block. columns: load_line's columns that are channels of this pack, in channel order."""
    npz_path, columns, beats = job
    values, speech = load_line(npz_path)
    values = values[:, columns]
    moving = [i for i in range(len(columns)) if values[:, i].max() > STILL]
    block = [struct.pack("<HHB", len(values), speech, len(moving))]
    for i in moving:
        frames = thin(values[:, i])
        block.append(struct.pack("<BH", i, len(frames)))
        block += [struct.pack("<HB", frame, round(values[frame, i] * 255)) for frame in frames]
    return b"".join(block) + beat_bytes(beats)


def short_names(names):
    return b"".join(struct.pack("<B", len(name)) + name.encode() for name in names)


def use_tongue_mapping(mapping):
    """In the main process and in every worker: a worker does not get it by itself unless it is forked, and since
    Python 3.14 it is not."""
    global TONGUE_MAPPING
    TONGUE_MAPPING = mapping


def pack_language(bake_dir, out_path, jobs):
    manifest = json.loads((bake_dir / "manifest.json").read_text())
    keys = sorted(manifest, key=str.lower)
    paths = [bake_dir / f"{key}.npz" for key in keys]
    names = channel_names()
    beats_path = bake_dir / "beats.json"
    beats = json.loads(beats_path.read_text()) if beats_path.exists() else {}
    with multiprocessing.Pool(jobs, initializer=use_tongue_mapping, initargs=(TONGUE_MAPPING,)) as pool:
        moving_per_line = np.array(pool.map(moving_columns, paths, chunksize=64))
        moving = moving_per_line.any(axis=0)
        columns = [i for i in range(len(names)) if moving[i]]
        blocks = pool.map(pack_line, [(path, columns, beats.get(key.lower(), [])) for path, key in zip(paths, keys)], chunksize=64)
    channels = [names[i] for i in columns]
    with_tongue = int(moving_per_line[:, len(ARKIT):].any(axis=1).sum())
    curves, table = load_table(channels)
    table_bytes = b"".join(
        struct.pack("<B", len(table[channel])) + b"".join(struct.pack("<Hf", c, w) for c, w in table[channel])
        for channel in channels)
    index, offset = [], 0
    for key, block in zip(keys, blocks):
        name = key.lower().encode()
        index.append(struct.pack("<H", len(name)) + name + struct.pack("<II", offset, len(block)))
        offset += len(block)
    index = b"".join(index)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "wb") as out:
        out.write(b"BFA4" + struct.pack("<HHHII", FPS, len(channels), len(curves), len(keys), len(index)))
        out.write(short_names(channels) + short_names(curves) + table_bytes + index)
        out.writelines(blocks)
    seconds = sum(line.get("speech_seconds", line["seconds"]) for line in manifest.values())
    with_beats = sum(key.lower() in beats for key in keys)
    print(f"{out_path.name}: {len(keys)} lines ({with_tongue} with tongue, {with_beats} with beats), {seconds / 3600:.1f} h, {len(channels)} channels -> "
          f"{len(curves)} curves, {out_path.stat().st_size / 1e6:.1f} MB "
          f"({offset / seconds:.0f} bytes per second of speech)")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--bake", type=pathlib.Path, default=ROOT / "bake")
    parser.add_argument("--out", type=pathlib.Path, default=ROOT / "player/BetterFacialAnimations/data")
    parser.add_argument("--lang", nargs="+", default=["en", "fr-FR"])
    parser.add_argument("--jobs", type=int, default=None)
    parser.add_argument("--tongue-map", type=pathlib.Path, default=tongue_map.FIT)
    args = parser.parse_args()
    use_tongue_mapping(tongue_map.load(args.tongue_map))
    if TONGUE_MAPPING is None:
        print(f"no tongue mapping ({args.tongue_map}): every line gets the game's tongue")
    for lang in args.lang:
        pack_language(args.bake / lang, args.out / f"{lang}.bfa", args.jobs)


TONGUE_MAPPING = None  # see use_tongue_mapping()
MOUTH_CLOSE_COLUMN = ARKIT.index("mouthClose")
JAW_OPEN_COLUMN = ARKIT.index("jawOpen")
EASED_COLUMNS = [ARKIT.index(name) for name in EASED]
LIPS = {}  # face -> Lips, made when first needed (in every worker)
CAPPED_COLUMNS = [i for i, name in enumerate(ARKIT) if name.startswith(("jaw", "mouth"))]
# One eyelid stuck half shut: on the Claire face (every female speaker) the bake's eyeSquintLeft
# averages 0.30 against eyeSquintRight 0.06, and reaches 1.0 alone on strong lines; Mark's are even. Claire's squint
# poses are small, so a slight asymmetry of her skin round the left eye is solved as a large left squint. Re-solving
# with a symmetry penalty on that pair alone gives L 0.19 / R 0.18 with the same residual and no other pose moving
# more than 0.02 (mouth 0.001), i.e. the mean of the two: that is what Claire's lines get.
SQUINT_COLUMNS = [ARKIT.index("eyeSquintLeft"), ARKIT.index("eyeSquintRight")]

if __name__ == "__main__":
    main()
