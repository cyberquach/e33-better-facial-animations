"""What the game's faces do with their lips, as far as the packer needs it: pipeline/lip_rig.npz.

Audio2Face-3D animates NVIDIA's own heads, and the bake's ARKit weights are a fit to those. On the game's MetaHuman
faces the same weights leave the lips somewhere else: apart where Audio2Face's touch, and the upper lip higher. To
put them where Audio2Face has them, pack.py has to know where a set of CTRL_expressions_* curves leaves a
MetaHuman's lips. That is in the face's rig: every face mesh of the game
(Sandfall/Content/MetaHumans/<Name>/Face/<name>_FaceMesh) carries its MetaHuman DNA, whose behaviour part says how
the controls move the face's joints. This reads it and keeps the little that moves the edges of the lips, where they
meet, at five places across the mouth (PLACES): for each place the upper and the lower lip's edge joint, their chains
of parent joints, and for those the rest pose and the matrix from controls to joint offsets, with the correctives
("psd": products of controls, such as jawOpen x mouthLipsTogether) that feed it.

The edge joints are FACIAL_*_Lip*2: at rest an upper and a lower one lie within 0.3 mm of each other. Their parents
(FACIAL_C_LipUpper, ...) are the lips' pivots, 7 mm from the edge inside each lip; the pack was fitted on those
until 3.1, and they do not see what turns a lip about its pivot (the rolls) and overrate what moves the pivots
together (the presses): pivots 0.7 mm apart had edges 1.6 mm apart.

  tools/retoc/.../retoc to-legacy --filter /Lune_FaceMesh <game>/Sandfall/Content/Paks <folder>     (and /verso_FaceMesh)
  python lip_rig.py --claire <folder>/.../Lune_FaceMesh.uexp --mark <folder>/.../verso_FaceMesh.uexp

One face stands for each Audio2Face head (Claire: every female speaker, Mark: every male one). Measured on Sciel's,
Gustave's and Renoir's rigs, lips fitted on Lune's or Verso's land within 0.2 mm of where they do there (pivots).

The file, per head (arrays are named <head>_<name>):
  controls   (c,)        the CTRL_expressions_* curves that matter, as the pack names them
  psd        (p, 3)      corrective number (0-based, in order of first use), control number, weight: a corrective's
                         value is the product of its controls x weights, limited to 0..1
  psd_count  ()          how many correctives
  joints     (j*9, c+n)  per joint tx ty tz (cm), rx ry rz (degrees, applied x then y then z) and scale (unused),
                         as offsets from rest, from the controls followed by the correctives
  translate  (j, 3)      a joint's place at rest, in its parent
  orient     (j, 3, 3)   and its rotation there; a joint's rotation is orient x the offset's
  upper, lower  (places, n)  per place of PLACES the joints (rows of the above) from the root to the upper and to
                         the lower lip's edge; a shorter chain is filled up with -1
"""
import argparse
import pathlib
import struct

import numpy as np

OUT = pathlib.Path(__file__).resolve().parent / "lip_rig.npz"
PREFIX, RAW_PREFIX = "CTRL_expressions_", "CTRL_expressions."
# Where across the mouth the lips are followed, and the upper and the lower lip's edge joint there: the middle, half
# way to each corner and 0.7 of the way (lips.py reads Audio2Face's heads at the same places, PLACES there).
PLACES = {"C": ("FACIAL_C_LipUpper2", "FACIAL_C_LipLower2"),
          "L": ("FACIAL_L_LipUpper2", "FACIAL_L_LipLower2"), "R": ("FACIAL_R_LipUpper2", "FACIAL_R_LipLower2"),
          "LO": ("FACIAL_L_LipUpperOuter2", "FACIAL_L_LipLowerOuter2"),
          "RO": ("FACIAL_R_LipUpperOuter2", "FACIAL_R_LipLowerOuter2")}


class Reader:
    """A MetaHuman DNA file (binary, version 2.x, big endian) up to the end of its joint behaviour."""

    def __init__(self, data, at):
        self.data, self.at = data, at

    def number(self, kind):
        value = struct.unpack_from(">" + kind, self.data, self.at)[0]
        self.at += struct.calcsize(kind)
        return value

    def array(self, kind):
        count = self.number("I")
        values = np.frombuffer(self.data, np.dtype(kind).newbyteorder(">"), count, self.at)
        self.at += count * values.itemsize
        return values.astype(kind)

    def text(self):
        size = self.number("I")
        self.at += size
        return bytes(self.data[self.at - size:self.at]).decode()

    def texts(self):
        return [self.text() for _ in range(self.number("I"))]

    def lods(self):
        return self.array("u2"), [self.array("u2") for _ in range(self.number("I"))]


def read_dna(data):
    """The rig in a cooked face mesh: raw control names, joint names and parents, rest pose, correctives, and per
    joint group its inputs, outputs and matrix (highest level of detail)."""
    start = data.find(b"DNA\x00\x02")
    if start < 0:
        raise ValueError("no MetaHuman DNA (version 2) in this file")
    r = Reader(data, start + 7)
    section = {name: start + r.number("I") for name in
               ("descriptor", "definition", "behavior", "controls", "joints", "blend shapes", "animated maps", "geometry")}
    r.text()                                                  # descriptor: name, archetype, gender, age, metadata,
    r.at += 6                                                 # units, axes, levels of detail, complexity, database
    for _ in range(r.number("I")):
        r.text(), r.text()
    translation_unit, rotation_unit = r.number("H"), r.number("H")
    if (translation_unit, rotation_unit) != (0, 0):
        raise ValueError("expected a rig in centimetres and degrees")
    r.at += 10
    r.text(), r.text()
    assert r.at == section["definition"], "the descriptor is not laid out as expected"
    for _ in range(4):
        r.lods()
    _gui, raw, joints, _shapes, _maps, _meshes = (r.texts() for _ in range(6))
    r.array("u2"), r.array("u2")
    parents = r.array("u2")
    translate = np.stack([r.array("f4") for _ in range(3)], axis=1).astype(np.float64)
    rotate = np.stack([r.array("f4") for _ in range(3)], axis=1).astype(np.float64)
    assert r.at == section["controls"], "the definition is not laid out as expected"
    r.number("H")
    for kind in ("u2", "u2", "f4", "f4", "f4", "f4"):         # gui to raw controls: the pack drives the raw ones
        r.array(kind)
    psd = list(zip(r.array("u2").tolist(), r.array("u2").tolist(), r.array("f4").tolist()))
    assert r.at == section["joints"], "the controls are not laid out as expected"
    r.number("H"), r.number("H")
    groups = []
    for _ in range(r.number("I")):
        rows, inputs, outputs, values, _joints = r.array("u2"), r.array("u2"), r.array("u2"), r.array("f4"), r.array("u2")
        if len(inputs) and rows[0]:
            groups.append((inputs, outputs[:rows[0]], values.reshape(len(outputs), len(inputs))[:rows[0]].astype(np.float64)))
    assert r.at == section["blend shapes"], "the joints are not laid out as expected"
    return {"raw": raw, "joints": joints, "parents": parents, "translate": translate, "rotate": rotate, "psd": psd,
            "groups": groups}


def rotation(degrees):
    """(..., 3) degrees about x, y, z, applied in that order -> (..., 3, 3) for column vectors."""
    radians = np.radians(degrees)
    (cx, cy, cz), (sx, sy, sz) = np.moveaxis(np.cos(radians), -1, 0), np.moveaxis(np.sin(radians), -1, 0)
    return np.stack([np.stack([cy * cz, sx * sy * cz - cx * sz, cx * sy * cz + sx * sz], -1),
                     np.stack([cy * sz, sx * sy * sz + cx * cz, cx * sy * sz - sx * cz], -1),
                     np.stack([-sy, sx * cy, cx * cy], -1)], -2)


def lip_rig(dna):
    """The arrays described at the top, for one face."""
    chains = []  # upper then lower, place by place
    for name in (joint for pair in PLACES.values() for joint in pair):
        chain = [dna["joints"].index(name)]
        while dna["parents"][chain[-1]] != chain[-1]:
            chain.append(int(dna["parents"][chain[-1]]))
        chains.append(chain[::-1])
    kept = sorted({joint for chain in chains for joint in chain})
    row = {joint: i for i, joint in enumerate(kept)}
    inputs = np.zeros((len(kept) * 9, len(dna["raw"]) + len({p for p, _, _ in dna["psd"]})))
    psd_number = {p: len(dna["raw"]) + i for i, p in enumerate(dict.fromkeys(p for p, _, _ in dna["psd"]))}
    for group_inputs, outputs, values in dna["groups"]:
        columns = [psd_number.get(int(i), int(i)) for i in group_inputs]
        for output, weights in zip(outputs, values):
            if output // 9 in row:
                inputs[row[output // 9] * 9 + output % 9, columns] += weights
    moving = np.abs(inputs).max(axis=0) > 0
    psds = [p for p, column in psd_number.items() if moving[column]]
    terms = [(psds.index(p), control, weight) for p, control, weight in dna["psd"] if p in psds]
    controls = sorted(set(np.flatnonzero(moving[:len(dna["raw"])]).tolist()) | {control for _, control, _ in terms})
    for control in controls:
        if not dna["raw"][control].startswith(RAW_PREFIX):
            raise ValueError(f"the lips are moved by {dna['raw'][control]}, which the pack does not drive")
    columns = controls + [psd_number[p] for p in psds]
    return {
        "controls": np.array([PREFIX + dna["raw"][control][len(RAW_PREFIX):] for control in controls]),
        "psd": np.array([(p, controls.index(control), weight) for p, control, weight in terms], np.float32).reshape(-1, 3),
        "psd_count": np.array(len(psds)),
        "joints": inputs[:, columns].astype(np.float32),
        "translate": dna["translate"][kept].astype(np.float32),
        "orient": rotation(dna["rotate"][kept]).astype(np.float32),
        "upper": filled([[row[joint] for joint in chain] for chain in chains[0::2]]),
        "lower": filled([[row[joint] for joint in chain] for chain in chains[1::2]]),
    }


def filled(chains):
    """Chains of different lengths as one array, the shorter ones filled up with -1."""
    return np.array([chain + [-1] * (max(map(len, chains)) - len(chain)) for chain in chains])


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--claire", type=pathlib.Path, required=True, help="a female face mesh's .uexp (Lune_FaceMesh)")
    parser.add_argument("--mark", type=pathlib.Path, required=True, help="a male face mesh's .uexp (verso_FaceMesh)")
    parser.add_argument("--out", type=pathlib.Path, default=OUT)
    args = parser.parse_args()
    arrays = {}
    for head, path in (("Claire", args.claire), ("Mark", args.mark)):
        rig = lip_rig(read_dna(path.read_bytes()))
        arrays.update({f"{head}_{name}": values for name, values in rig.items()})
        print(f"{head}: {path.name}, {len(rig['controls'])} controls and {int(rig['psd_count'])} correctives move "
              f"{len(rig['translate'])} joints")
    np.savez_compressed(args.out, **arrays)
    print(f"{args.out.name}: {args.out.stat().st_size / 1e3:.0f} kB")


if __name__ == "__main__":
    main()
