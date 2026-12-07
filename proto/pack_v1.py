"""Mouth-only pack (format BFA1) for the Lua player in dist/BetterFacialAnimations. Superseded by pack.py; delete with it.

Pack the baked facial animation (bake/<lang>/**/*.npz) into the files the Lua player reads.

  python pack_v1.py [--bake ../bake] [--out ../dist/BetterFacialAnimations/data] [--lang en fr-FR] [--jobs N]

What it does, per voice line:
  1. ARKit-52 weights (60 fps) -> MetaHuman CTRL_expressions_* curves through the game's own ARKit pose asset
     (recon/mapping/mh_arkit_mapping_pose.json; a weighted sum of pose rows). ARKit's mouthClose has no row in that
     asset and becomes mouthLipsTogether{UL,UR,DL,DR} at min(mouthClose, jawOpen).
  2. Keeps only the curves the game's "Mouth" animation slot lets through (jaw, mouth, tongue: the keys of
     DA_CurveBlend_Facial_Cine_Main). The player plays the line on that slot, so anything else would be discarded.
  3. Drops curves that never move, quantises to 8 bits and thins each curve to the keys a linear interpolation
     needs (error <= TOLERANCE), which is what the game's curve evaluation does between keys.

File format (<lang>.bfa, little endian), read by Scripts/pack.lua:
  header   "BFA1", u16 frames per second, u16 curve count, u32 line count, u32 size of the index in bytes
  curves   curve count x (u8 length, name)
  index    line count x (u16 length, line key, u32 offset into data, u32 size), sorted by key
  data     per line: u16 frames, u8 expression, u8 expression strength (0-255), u8 curve count, then per curve
           u8 curve number, u16 key count, key count x (u16 frame, u8 value (0-255 = 0.0-1.0))
A line key is the SoundWave's path under Content, lower case (Unreal paths ignore case).
"""
import argparse
import json
import multiprocessing
import pathlib
import re
import struct

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
MAPPING = ROOT / "recon/mapping/mh_arkit_mapping_pose.json"
ARKIT_NAMES = ROOT / "downloads/a2f3-v3.0/bs_skin_Claire.npz"
MOUTH_SLOT_PROFILE = (ROOT / "recon/legacy/Sandfall/Content/Animations/Facial/CurvesProfiles/BlendProfiles"
                      / "DA_CurveBlend_Facial_Cine_Main.uasset")
# The profile also lists these two right-brow curves (and not the left ones): driving them would skew the brows.
NOT_MOUTH = {"CTRL_expressions_browDownR", "CTRL_expressions_browLateralR"}
MOUTH_CLOSE = [f"CTRL_expressions_mouthLipsTogether{side}" for side in ("UL", "UR", "DL", "DR")]

FPS = 60  # the bake's ARKit frame rate; key times are stored in these frames
TOLERANCE = 0.012  # largest error (curve units, 0-1) thinning may add; about three 8-bit steps
STILL = 0.02  # a curve that never exceeds this is left out of the line


def mouth_slot_curves():
    """Curve names in the game's mouth blend profile, read from the name table of the cooked asset."""
    names = set(re.findall(rb"CTRL_expressions_\w+", MOUTH_SLOT_PROFILE.read_bytes()))
    return {name.decode() for name in names} - NOT_MOUTH


def load_mapping():
    """(curve names, matrix [52 ARKit poses x curves], ARKit pose names) limited to the mouth slot's curves."""
    asset = json.loads(MAPPING.read_text())
    assert str(asset["additive"]).lower() == "true", "pose rows are expected to be offsets from the base pose"
    arkit = [name.decode() for name in np.load(ARKIT_NAMES)["poseNames"]][1:]  # the first entry is 'neutral'
    pose_row = {pose.lower(): row for pose, row in zip(asset["poses"], asset["values"])}
    allowed = mouth_slot_curves()
    columns = [i for i, curve in enumerate(asset["curves"]) if curve in allowed]
    matrix = np.zeros((len(arkit), len(columns)))
    for i, pose in enumerate(arkit):
        if pose.lower() in pose_row:
            matrix[i] = np.asarray(pose_row[pose.lower()])[columns]
    curves = [asset["curves"][i] for i in columns]
    used = np.abs(matrix).sum(0) > 0
    used |= np.isin(curves, MOUTH_CLOSE)
    return [c for c, u in zip(curves, used) if u], matrix[:, used], arkit


def to_curves(arkit_weights, matrix, curves, arkit):
    """ARKit weights [frames x 52] -> curve values [frames x curves] in 0..1."""
    values = arkit_weights.astype(np.float64) @ matrix
    close = np.minimum(arkit_weights[:, arkit.index("mouthClose")], arkit_weights[:, arkit.index("jawOpen")])
    for name in MOUTH_CLOSE:
        values[:, curves.index(name)] += close
    return np.clip(values, 0.0, 1.0)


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


def pack_line(npz_path):
    """One line's data block."""
    curves, matrix, arkit = MAPPING_TABLES
    with np.load(npz_path) as baked:
        weights = baked["arkit"].astype(np.float32)
        expression = json.loads(str(baked["meta"]))["expression"]
    values = np.round(to_curves(weights, matrix, curves, arkit) * 255) / 255
    moving = [i for i in range(len(curves)) if values[:, i].max() > STILL]
    block = [struct.pack("<HBBB", len(values), expression["value"], round(expression["strength"] * 255), len(moving))]
    for i in moving:
        frames = thin(values[:, i])
        block.append(struct.pack("<BH", i, len(frames)))
        block += [struct.pack("<HB", frame, round(values[frame, i] * 255)) for frame in frames]
    return b"".join(block)


def pack_language(bake_dir, out_path, jobs):
    manifest = json.loads((bake_dir / "manifest.json").read_text())
    keys = sorted(manifest, key=str.lower)
    with multiprocessing.Pool(jobs) as pool:
        blocks = pool.map(pack_line, [bake_dir / f"{key}.npz" for key in keys], chunksize=64)
    curves = MAPPING_TABLES[0]
    names = b"".join(struct.pack("<B", len(c)) + c.encode() for c in curves)
    index, offset = [], 0
    for key, block in zip(keys, blocks):
        name = key.lower().encode()
        index.append(struct.pack("<H", len(name)) + name + struct.pack("<II", offset, len(block)))
        offset += len(block)
    index = b"".join(index)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "wb") as out:
        out.write(b"BFA1" + struct.pack("<HHII", FPS, len(curves), len(keys), len(index)))
        out.write(names + index)
        out.writelines(blocks)
    seconds = sum(line["seconds"] for line in manifest.values())
    print(f"{out_path.name}: {len(keys)} lines, {seconds / 3600:.1f} h, {len(curves)} curves, "
          f"{out_path.stat().st_size / 1e6:.1f} MB ({offset / seconds:.0f} bytes per second of speech)")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--bake", type=pathlib.Path, default=ROOT / "bake")
    parser.add_argument("--out", type=pathlib.Path, default=ROOT / "dist/BetterFacialAnimations/data")
    parser.add_argument("--lang", nargs="+", default=["en", "fr-FR"])
    parser.add_argument("--jobs", type=int, default=None)
    args = parser.parse_args()
    for lang in args.lang:
        pack_language(args.bake / lang, args.out / f"{lang}.bfa", args.jobs)


MAPPING_TABLES = load_mapping()  # at import, so worker processes have it too

if __name__ == "__main__":
    main()
