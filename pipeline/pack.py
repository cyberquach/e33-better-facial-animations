"""Pack the baked facial animation (bake/<lang>/**/*.npz) into the files the in-game player reads.

  python pack.py [--bake ../bake] [--out ../player/BetterFacialAnimations/data] [--lang en fr-FR] [--jobs N]
                 [--tongue-map tongue_map.json] [--closures-from ../bake]

The pack holds the whole face as the bake has it: ARKit-52 weights per voice line, plus one table that turns them
into the MetaHuman CTRL_expressions_* curves the game's faces read. A line's frames cover the speech and, after it,
a short tail in which the face settles into the pose the player then holds; the pack says where the speech ends. The player applies the table every frame, so
the stored values stay 0..1 (ARKit weights) while the curves it produces are free to be negative or above 1.

  1. Channels are the ARKit poses that move anywhere in the bake (eye look, jaw and mouth sideways and tongue
     never do). The game's pose asset has no row for mouthClose, "lips together while the jaw is open"; here it
     drives mouthLipsTogether{UL,UR,DL,DR}, by as much as it takes to bring the lips of the game's faces as near
     each other as Audio2Face's own are, and the poses that lift the upper lip give way where it would rise
     further than Audio2Face's (see "Lips where Audio2Face has them"). A line baked without lip_gap (lips.py)
     keeps the solve's mouthClose, limited to jawOpen.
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


# Lips where Audio2Face has them. Audio2Face-3D animates NVIDIA's own heads; the ARKit weights are a fit to those,
# and the game's pose asset hands each weight to a MetaHuman control one for one. The poses are not the same shapes.
# At full weight, on the male face, mouthUpperUp lifts the edge of a MetaHuman's upper lip 10 mm and NVIDIA's 2;
# mouthShrugUpper 10 and 5; a smile, towards the corners, 12 and 5.5; mouthPress lifts it 5 where NVIDIA's hardly
# moves (and comes down on the female head). The jaw parts a MetaHuman's lips more, and only mouthLipsTogether*
# brings them back together over an open jaw; the solve never asks for it, because on NVIDIA's heads the pose hardly
# moves the lips. Left to the weights, the game's upper lip rose twice as far as Audio2Face's on the male face (4.1
# against 2.2 mm over speech, 6.0 against 3.2 in a happy line), and its lips stood apart on m, b and p.
#
# So the lips are not left to the weights. Every frame, where the game face's lips are is worked out from its own
# rig (lip_rig.py), at the edges of the lips, where they meet, at five places across the mouth; where Audio2Face's
# own are is read from the line's skin at the same places (lips.py); and the weights give way until the game's are
# no higher and no further apart. All of it is in units of what a full jawOpen parts the middle of the lips by.
#
#   1. The upper lip rises nowhere further than Audio2Face's does at its highest place (plus LIFT_ROOM). What
#      lifts a MetaHuman's lip more than NVIDIA's (LIFTING) is scaled down by as much as it takes; only when that
#      is not enough, the smile is (SMILE: mouthCornerPull is the smile itself, so it goes last).
#   2. mouthClose, here the channel that drives mouthLipsTogether{UL,UR,DL,DR}, takes back as much of the jaw's
#      parting of the middle of the lips as it takes: none where they are no further apart than Audio2Face's, all
#      of it where Audio2Face's touch.
#   3. What is left then comes from poses that part the lips of a MetaHuman and not NVIDIA's (PARTING); those are
#      scaled down by as much as it takes, at every place. Away from the middle the lips may be as far apart as
#      the middle's are, so this holds the sides at closures and leaves open vowels alone.
#
# Nothing switches: every step is continuous in where the lips are, and a step that cannot bring them all the way
# (its poses at nothing still leave them too high or too far apart) goes as far as it can do some good and no
# further. Lips that Audio2Face leaves less far apart than the weights do are left alone.
#
#   TOUCH       the lip_gap at which the head's lips part, seen in its mesh, in the middle and away from it: they
#               lie pressed at rest, and Claire's still touch at 0.05. The opening to follow is lip_gap beyond that.
#   JAW_SHARE   mouthClose fades out where it could take back less than this much (0.3 mm), over a shut jaw,
#               where it closes nothing, rather than flicker.
#               The rise is measured straight up: a smile pulls a MetaHuman's lip back as it lifts it, and it
#               bares the teeth as much.
#   LIFT_ROOM   how much further than Audio2Face's the upper lip may rise (0.6 mm): the two heads' lips are not
#               the same shape.
#
# Until 3.1 the lips were followed at their pivots (the joints 7 mm inside each lip) in the middle of the mouth
# alone, with step 2 and a shorter list for step 3. A pivot does not move when a lip rolls about it and moves more
# than the edge when the lips press, so lips the pack took for 0.7 mm apart had edges 1.6 mm apart: where
# Audio2Face's lips touched, the male face's were over a millimetre apart on 15% of frames, and on 40% in lines
# rebaked with stronger emotion (pipeline/llm). Nothing held the upper lip but the player's cap on
# mouthUpperLipRaise, which is not what lifts it most (mouthShrugUpper's jawChinRaiseU is).
#
# A line rebaked with other emotion (emotion_variants.py, llm/llm_variant.py) can lose closures the first bake had:
# fed more emotion than Audio2Emotion ever gives (its channels sum to 1 at most), Audio2Face leaves its own lips
# apart on up to a fifth of them. --closures-from names the first bake; a line that differs from its line there is
# then packed with the smaller of the two openings where the first bake's lips were shut, and with its own from
# where they were CLOSURE (3 mm) open, frame by frame.
#
# An earlier version (2.8) shut the lips outright whenever Audio2Face's were near, and finished such closures; the
# lips then moved up to 15 mm in a frame where Audio2Face's move 5, which showed as a snap.
PLACES = ("C", "L", "R", "LO", "RO")  # lip_rig.py's and lips.py's: the middle, half way to each corner, 0.7 of the way
TOUCH = {"Claire": (0.05, 0.035, 0.035, 0.035, 0.035), "Mark": (0.01, 0.0, 0.0, 0.0, 0.0)}
JAW_SHARE = 0.01
LIFT_ROOM = 0.02
CLOSURE = 0.1
EASE_STEPS = 8  # halvings when a step scales poses down: to 1/256 of a pose's weight, the pack's own step
LIFTING = ("mouthShrugUpper", "mouthUpperUpLeft", "mouthUpperUpRight", "mouthPressLeft", "mouthPressRight",
           "mouthDimpleLeft", "mouthDimpleRight")
SMILE = ("mouthSmileLeft", "mouthSmileRight")
PARTING = ("mouthLowerDownLeft", "mouthLowerDownRight", "mouthUpperUpLeft", "mouthUpperUpRight", "mouthFunnel",
           "mouthShrugUpper", "mouthStretchLeft", "mouthStretchRight", "mouthPucker", "mouthRollLower",
           "mouthRollUpper")
LIP_RIG = HERE / "lip_rig.npz"
LIP_ROWS = HERE / "lip_rows.npz"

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
    """Where ARKit weights leave the lips of the game's faces, by the face's rig (lip_rig.py): at each of PLACES
    the opening between the edges of the upper and of the lower lip and how far the upper one has risen, in units
    of what a full jawOpen parts the middle of the lips by."""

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
        self.offsets = np.ascontiguousarray(  # of a joint's nine, the six that are read: its move and its turn
            self.offsets.reshape(len(self.offsets), -1, 9)[:, :, :6].reshape(len(self.offsets), -1))
        self.chains = [[tuple(int(joint) for joint in chain if joint >= 0) for chain in rig[name]] for name in ("upper", "lower")]
        assert len(self.chains[0]) == len(PLACES), "lip_rig.npz is not of this pack.py: write it again (lip_rig.py)"
        # The chains share their beginnings: every beginning is placed once, all of one length together.
        chains = [chain for lip in self.chains for chain in lip]
        self.used = sorted({joint for chain in chains for joint in chain})  # the joints the lips hang on
        column_of = {joint: i for i, joint in enumerate(self.used)}
        self.levels, self.ends, before = [], {}, {}
        for length in range(1, max(map(len, chains)) + 1):
            starts = sorted({chain[:length] for chain in chains if len(chain) >= length})
            self.levels.append((np.array([column_of[start[-1]] for start in starts]),
                                np.array([before[start[:-1]] for start in starts]) if length > 1 else None))
            before = {start: i for i, start in enumerate(starts)}
            for chain in chains:
                if len(chain) == length:
                    self.ends[chain] = (length - 1, before[chain])  # (which length, which of that length)
        self.rest = self.joints(np.zeros((1, len(ARKIT))))
        open_jaw = np.zeros((1, len(ARKIT)))
        open_jaw[0, JAW_OPEN_COLUMN] = 1.0
        parted = np.subtract(*[moved - rest for moved, rest in zip(self.joints(open_jaw), self.rest)][::-1])[0, 0]
        self.full = np.linalg.norm(parted)
        self.apart = parted / self.full  # the way the lower lip leaves the upper, in the middle of the mouth
        self.up = np.zeros(3)  # straight up: against the axis the jaw mostly drops along
        self.up[np.abs(parted).argmax()] = -np.sign(parted[np.abs(parted).argmax()])

    def joints(self, weights):
        """The upper and the lower lip's edge per frame and place, (frames, places, 3) each, in centimetres."""
        rig = self.rig
        controls = np.hstack([weights @ self.curves, np.ones((len(weights), 1))])
        psd = np.clip((controls[:, self.psd_controls] * self.psd_weights).prod(axis=2), 0.0, 1.0)
        offsets = (np.hstack([controls[:, :-1], psd]) @ self.offsets).reshape(len(controls), len(self.rig["translate"]), 6)
        frames, used = len(controls), self.used
        steps = rig["translate"][used] + offsets[:, used, :3]
        turned = rig["orient"][used] @ rotations(offsets[:, used, 3:6])
        placed = []  # per length of chain: where its beginnings end and how they are turned there
        for joints, before in self.levels:
            if before is None:
                placed.append((steps[:, joints], turned[:, joints]))
            else:
                place, turn = placed[-1][0][:, before], placed[-1][1][:, before]
                step = np.ascontiguousarray(steps[:, joints]).reshape(-1, 3)
                moved = np.einsum("nij,nj->ni", np.ascontiguousarray(turn).reshape(-1, 3, 3), step)
                placed.append((place + moved.reshape(frames, len(joints), 3), turn @ turned[:, joints]))
        ends = [[self.ends[chain] for chain in chains] for chains in self.chains]
        return [np.stack([placed[level][0][:, i] for level, i in lip], axis=1) for lip in ends]

    def lips(self, weights):
        """(gap, lift), (frames, places) each: the opening between the lips' edges, and the upper one's rise,
        straight up."""
        upper, lower = (moved - rest for moved, rest in zip(self.joints(weights), self.rest))
        return (lower - upper) @ self.apart / self.full, upper @ self.up / self.full

    def gap(self, weights):
        return self.lips(weights)[0]

    def lift(self, weights):
        return self.lips(weights)[1]


def lips(face):
    if face not in LIPS:
        LIPS[face] = Lips(face)
    return LIPS[face]


def model_lips(baked, face):
    """Audio2Face's own lips in a bake file: (lip_gap, rise of the upper lip), (frames, places) each, as lips.py
    reads them; the rise is None where the file does not say. From the line's skin where it has that (and lips.py
    has written lip_rows.npz); else the middle's lip_gap and upper_lip stand for every place."""
    frames = len(baked["arkit"])
    if "coeff" in baked.files and len(baked["coeff"]) == frames and LIP_ROWS.exists():
        if face not in LIP_ROW:
            with np.load(LIP_ROWS) as rows:
                LIP_ROW[face] = rows[face].astype(np.float64)
        rows = LIP_ROW[face]
        assert len(rows) == len(PLACES), "lip_rows.npz is not of this pack.py: write it again (lips.py --rows)"
        read = (baked["coeff"].astype(np.float64) @ rows.reshape(-1, rows.shape[2]).T).reshape(frames, len(PLACES), 2)
        return read[:, :, 0], read[:, :, 1]
    gap = np.repeat(baked["lip_gap"].astype(np.float64)[:, None], len(PLACES), axis=1)
    lift = -np.repeat(baked["upper_lip"].astype(np.float64)[:, None], len(PLACES), axis=1) if "upper_lip" in baked.files else None
    return gap, lift


def give_way(weights, columns, measure, most):
    """Scales the poses `columns` down, frame by frame, by as much as it takes to bring measure(weights), (frames,
    places), to `most` or under at every place: the largest share of them, to 1/256, that does. Where they cannot
    bring it there, to as near as they can: what is left with them at nothing counts as reached."""
    over = np.flatnonzero((measure(weights) > most).any(axis=1))
    if not len(over):
        return
    without = weights[over]
    without[:, columns] = 0.0
    most = np.maximum(most[over], measure(without))
    low, high = np.zeros(len(over)), np.ones(len(over))
    for _ in range(EASE_STEPS):  # the poses work on each other: halve the range rather than draw a line
        middle = (low + high) / 2
        tried = weights[over]
        tried[:, columns] *= middle[:, None]
        reached = (measure(tried) <= most).all(axis=1)
        low, high = np.where(reached, middle, low), np.where(reached, high, middle)
    weights[np.ix_(over, columns)] *= low[:, None]


def lips_followed(weights, lip_gap, lift, face):
    """ARKit weights [frames x 52] that leave the game face's lips no further apart than Audio2Face's are and its
    upper lip no higher (see "Lips where Audio2Face has them"). lip_gap, lift: model_lips(); with no lift the
    upper lip is left to the weights. mouthClose becomes the lips-together channel."""
    rig = lips(face)
    weights = np.array(weights, np.float64)
    weights[:, MOUTH_CLOSE_COLUMN] = 0.0
    if lift is not None:
        most = np.repeat(np.maximum(lift.max(axis=1), 0.0)[:, None] + LIFT_ROOM, len(PLACES), axis=1)
        give_way(weights, LIFTING_COLUMNS, rig.lift, most)
        give_way(weights, SMILE_COLUMNS, rig.lift, most)
    opening = np.maximum(np.asarray(lip_gap, np.float64) - TOUCH[face], 0.0)
    opening = np.maximum(opening, opening[:, :1])  # the sides: no further apart than the middle, or than they are
    weights[:, MOUTH_CLOSE_COLUMN] = 1.0
    together = rig.gap(weights)[:, 0]
    weights[:, MOUTH_CLOSE_COLUMN] = 0.0
    loose = rig.gap(weights)[:, 0]
    wide = np.flatnonzero(loose > opening[:, 0])
    low, high = np.zeros(len(wide)), np.ones(len(wide))  # the least of it that brings the middle of the lips there
    for _ in range(EASE_STEPS):  # what it takes back is not in proportion: over an open jaw the first half does most
        middle = (low + high) / 2
        tried = weights[wide]
        tried[:, MOUTH_CLOSE_COLUMN] = middle
        near = rig.gap(tried)[:, 0] <= opening[wide, 0]
        low, high = np.where(near, low, middle), np.where(near, middle, high)
    weights[wide, MOUTH_CLOSE_COLUMN] = high * np.clip((loose - together)[wide] / JAW_SHARE, 0.0, 1.0)
    give_way(weights, PARTING_COLUMNS, rig.gap, opening)  # the jaw's share is taken back; what is still too far apart
    return weights


def tuned(baked, first=None):
    """A bake file's ARKit weights as the pack has them: balanced(), then lips_followed(). first: the same line in
    the first bake, for a line baked again (--closures-from); its lips' openings count where they are smaller."""
    face = json.loads(str(baked["meta"]))["face"]
    weights = balanced(baked["arkit"].astype(np.float32), face)
    if "lip_gap" in baked.files:
        lip_gap, lift = model_lips(baked, face)
        if first is not None and "lip_gap" in first.files and len(first["arkit"]) == len(weights):
            before = model_lips(first, face)[0]
            # all of the first bake's where its lips touched, none of it from CLOSURE of opening on: its vowels
            # are not this bake's
            near = 1.0 - np.clip((before[:, :1] - TOUCH[face][0]) / CLOSURE, 0.0, 1.0)
            lip_gap = np.minimum(lip_gap, lip_gap + (before - lip_gap) * near)
        return lips_followed(weights, lip_gap, lift, face).astype(np.float32)
    # baked before lips.py: what the solve gave for mouthClose, which is close to nothing
    weights[:, MOUTH_CLOSE_COLUMN] = np.minimum(weights[:, MOUTH_CLOSE_COLUMN], weights[:, JAW_OPEN_COLUMN])
    return weights


def first_bake_of(npz_path):
    """The file of the same line in the bake --closures-from names, if this line differs from it."""
    if CLOSURES_FROM is None:
        return None
    bake, first = CLOSURES_FROM
    path = first / npz_path.resolve().relative_to(bake)
    return path if path.exists() and not path.samefile(npz_path) else None


def load_line(npz_path):
    """A line's values [frames x channel_names()], 8-bit steps, and its frames of speech.

    The tuned() ARKit weights, then the tongue curves (zero when the line has none).
    """
    first_path = first_bake_of(npz_path)
    with np.load(npz_path) as baked:
        meta = json.loads(str(baked["meta"]))
        if first_path is None:
            weights = tuned(baked)
        else:
            with np.load(first_path) as first:
                weights = tuned(baked, first)
        tongue = tongue_map.values(baked, TONGUE_MAPPING)
    if tongue is None:
        tongue = np.zeros((len(weights), len(tongue_map.CURVES)), np.float32)
    assert len(tongue) == len(weights), f"{npz_path}: {len(tongue)} tongue frames for {len(weights)} face frames"
    weights = np.hstack([weights, tongue])
    speech = round(meta["speech_seconds"] * FPS) if "speech_seconds" in meta else len(weights)  # no tail baked
    return np.round(np.clip(weights, 0.0, 1.0) * 255) / 255, min(speech, len(weights))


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
    """One line, worked out once: (its frames, its frames of speech, [(a column of load_line's that moves in it,
    that column's keys as stored)], its beats as stored). Which columns are channels of the pack is known only
    once every line is in: line_block() numbers them then."""
    npz_path, beats = job
    values, speech = load_line(npz_path)
    curves = []
    for column in np.flatnonzero(values.max(0) > STILL):
        frames = thin(values[:, column])
        curves.append((int(column), struct.pack("<H", len(frames))
                       + b"".join(struct.pack("<HB", frame, round(values[frame, column] * 255)) for frame in frames)))
    return len(values), speech, curves, beat_bytes(beats)


def line_block(line, channel_of):
    """A line's data block. channel_of: a column of load_line's -> its number among the pack's channels."""
    frames, speech, curves, beats = line
    return struct.pack("<HHB", frames, speech, len(curves)) + b"".join(
        struct.pack("<B", channel_of[column]) + keys for column, keys in curves) + beats


def short_names(names):
    return b"".join(struct.pack("<B", len(name)) + name.encode() for name in names)


def use_tongue_mapping(mapping, closures_from=None):
    """In the main process and in every worker: a worker does not get it by itself unless it is forked, and since
    Python 3.14 it is not. closures_from: (the bake being packed, the first bake), see first_bake_of()."""
    global TONGUE_MAPPING, CLOSURES_FROM
    TONGUE_MAPPING = mapping
    CLOSURES_FROM = closures_from


def pack_language(bake_dir, out_path, jobs):
    manifest = json.loads((bake_dir / "manifest.json").read_text())
    keys = sorted(manifest, key=str.lower)
    paths = [bake_dir / f"{key}.npz" for key in keys]
    names = channel_names()
    beats_path = bake_dir / "beats.json"
    beats = json.loads(beats_path.read_text()) if beats_path.exists() else {}
    with multiprocessing.Pool(jobs, initializer=use_tongue_mapping, initargs=(TONGUE_MAPPING, CLOSURES_FROM)) as pool:
        lines = pool.map(pack_line, [(path, beats.get(key.lower(), [])) for path, key in zip(paths, keys)], chunksize=16)
    moving_per_line = np.zeros((len(lines), len(names)), bool)
    for i, (_, _, curves, _) in enumerate(lines):
        moving_per_line[i, [column for column, _ in curves]] = True
    columns = [int(i) for i in np.flatnonzero(moving_per_line.any(axis=0))]
    channel_of = {column: i for i, column in enumerate(columns)}
    blocks = [line_block(line, channel_of) for line in lines]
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
    parser.add_argument("--closures-from", type=pathlib.Path,
                        help="the first bake, when --bake is one of its lines baked again with other emotion: such a "
                             "line's lips are never further apart than they were in the first bake")
    args = parser.parse_args()
    closures_from = (args.bake.resolve(), args.closures_from.resolve()) if args.closures_from else None
    use_tongue_mapping(tongue_map.load(args.tongue_map), closures_from)
    if TONGUE_MAPPING is None:
        print(f"no tongue mapping ({args.tongue_map}): every line gets the game's tongue")
    for lang in args.lang:
        pack_language(args.bake / lang, args.out / f"{lang}.bfa", args.jobs)


TONGUE_MAPPING = None  # see use_tongue_mapping()
CLOSURES_FROM = None
MOUTH_CLOSE_COLUMN = ARKIT.index("mouthClose")
JAW_OPEN_COLUMN = ARKIT.index("jawOpen")
LIFTING_COLUMNS, SMILE_COLUMNS, PARTING_COLUMNS = ([ARKIT.index(name) for name in names] for names in (LIFTING, SMILE, PARTING))
LIPS = {}  # face -> Lips, made when first needed (in every worker)
LIP_ROW = {}  # face -> its rows of lip_rows.npz, likewise
CAPPED_COLUMNS = [i for i, name in enumerate(ARKIT) if name.startswith(("jaw", "mouth"))]
# One eyelid stuck half shut: on the Claire face (every female speaker) the bake's eyeSquintLeft
# averages 0.30 against eyeSquintRight 0.06, and reaches 1.0 alone on strong lines; Mark's are even. Claire's squint
# poses are small, so a slight asymmetry of her skin round the left eye is solved as a large left squint. Re-solving
# with a symmetry penalty on that pair alone gives L 0.19 / R 0.18 with the same residual and no other pose moving
# more than 0.02 (mouth 0.001), i.e. the mean of the two: that is what Claire's lines get.
SQUINT_COLUMNS = [ARKIT.index("eyeSquintLeft"), ARKIT.index("eyeSquintRight")]

if __name__ == "__main__":
    main()
