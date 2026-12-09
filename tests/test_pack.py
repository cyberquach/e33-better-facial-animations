"""The packs: what pipeline/pack.py writes against the bake it was given, and the player's reader and timeline
(player/src/pack.hpp, timeline.hpp) on those packs. See conftest.py for the data.
"""
import json

import numpy as np

import reference
from conftest import packer, run

PER_LANGUAGE = 40  # lines checked per language, spread over the bake


def spread(keys, count=PER_LANGUAGE):
    return keys[:: max(1, len(keys) // count)]


def keys_of(packed, lang):
    return sorted(json.loads((packed.bake / lang / "manifest.json").read_text()))


def test_pack_holds_the_bake(packed):
    """Every line of the bake is in the pack. For a spread of lines, the curves the player would compute (channels
    interpolated between keys, then the pack's table) match curves computed straight from the bake, the beats and
    the speech length are the bake's, and the line has tongue channels exactly when the bake has a moving tongue."""
    worst, with_tongue, without_tongue, beat_count = 0.0, 0, 0, 0
    for lang in packed.languages:
        pack = reference.Pack(packed.packs / f"{lang}.bfa")
        keys = keys_of(packed, lang)
        beats = reference.expected_beats(packed.bake / lang)
        missing = [key for key in keys if key.lower() not in pack.index]
        assert not missing, f"{lang}: {len(missing)} lines missing, first {missing[0]}"
        assert len(pack.index) == len(keys)
        for key in spread(keys):
            npz = packed.bake / lang / f"{key}.npz"
            got, speech, tongue, got_beats = pack.curves_of(key.lower())
            assert reference.same_beats(got_beats, beats.get(key.lower(), [])), key
            assert tongue == reference.expected_tongue(npz, packed.tongue_mapping), key
            assert speech == reference.expected_speech_frames(npz), key
            want = reference.expected_curves(npz, pack.curves, packed.tongue_mapping, packed.first_of(npz))
            assert got.shape == want.shape, key
            worst = max(worst, float(np.abs(got - want).max()))
            with_tongue += tongue
            without_tongue += not tongue
            beat_count += len(got_beats)
    assert worst <= reference.ALLOWED, f"worst curve error {worst:.4f}"
    if packed.made_up:  # the made-up bake is there to have every kind of line
        assert with_tongue and without_tongue and beat_count


def test_lips_follow(packed):
    """The pack leaves the lips of the game's faces where Audio2Face's own are, on both faces, by the face's rig, at
    the edges of the lips at five places across the mouth. The upper lip is no higher than Audio2Face's highest
    place, or as near that as the lifting poses and the smile can bring it. The opening between the lips is no
    larger than Audio2Face's (lip_gap past where its lips touch) wherever the weights alone would leave them
    further apart, or as near it as the lips-together controls and the parting poses can bring them, and shut
    where Audio2Face's touch; they are brought no nearer than it takes. Where the weights leave them no further
    apart, the lips-together controls are off. Nothing switches: from frame to frame the opening changes no
    faster than Audio2Face's or the weights' own. (The game's pose asset has no pose that brings the lips
    together.)"""
    allowed = 0.03  # of a full jawOpen's parting, about 1 mm: 8-bit steps and thinning over the channels that move the lips
    brought, shut, off, lowered, faces = 0, 0, 0, 0, set()
    poses = reference.Poses()
    close = packer.ARKIT.index("mouthClose")
    columns = lambda names: [packer.ARKIT.index(pose) for pose in names]
    for lang in packed.languages:
        pack = reference.Pack(packed.packs / f"{lang}.bfa")
        together = [i for i, curve in enumerate(pack.curves) if "mouthLipsTogether" in curve]
        assert len(together) == 4
        for key in spread(keys_of(packed, lang), 6):
            first_path = packed.first_of(packed.bake / lang / f"{key}.npz")
            with np.load(packed.bake / lang / f"{key}.npz") as baked:
                if "lip_gap" not in baked.files:
                    continue
                face = json.loads(str(baked["meta"]))["face"]
                if first_path is None:
                    model = reference.model_lips(baked, face)
                else:
                    with np.load(first_path) as first:
                        model = reference.model_lips(baked, face, first)
                weights = packer.balanced(baked["arkit"].astype(np.float64), face)
            opening, highest = reference.lip_limits(model, face)
            rig = reference.Rig(face)
            measured = lambda rows: [np.array(part) for part in zip(*[rig.lips(poses.curves(frame)) for frame in rows])]
            got = pack.curves_of(key.lower())[0]
            gap, lift = (np.array(part) for part in zip(*[rig.lips(dict(zip(pack.curves, frame))) for frame in got]))

            weights[:, close] = 0.0
            raised = measured(weights)[1]  # by the solve's weights alone
            lowest = weights.copy()
            lowest[:, columns(packer.LIFTING + packer.SMILE)] = 0.0
            lowest = measured(lowest)[1]  # the lowest the pack can bring the upper lip
            weights = reference.expected_weights(weights, model, face, lifted=True)  # with the upper lip seen to
            if highest is not None:
                # What comes after (the lips-together controls, the parting poses) brings the lip lower, but for
                # mouthStretch and mouthPucker, which hold it down where other poses lift it and may be taken away
                # (in speech they never are by enough to show: no frame of 31,000 measured went over).
                held = [weights.copy() for _ in range(3)]
                for rows, names in zip(held, (("mouthStretchLeft", "mouthStretchRight"), ("mouthPucker",),
                                              ("mouthStretchLeft", "mouthStretchRight", "mouthPucker"))):
                    rows[:, columns(names)] = 0.0
                room = np.max([measured(rows)[1] for rows in held], axis=0)
                assert (lift <= np.maximum(np.maximum(highest, lowest), room) + allowed).all(), key
                lowered += int((raised > highest + allowed).any(axis=1).sum())

            loose = measured(weights)[0]
            # the nearest the pack can bring them: the lips-together controls as far on as the middle of the lips
            # asks, and none of the parting poses
            weights[:, close] = reference.expected_weights(weights, model, face)[:, close]
            weights[:, columns(packer.PARTING)] = 0.0
            least = measured(weights)[0]
            wide = (loose > opening + allowed).any(axis=1)
            assert (gap <= np.maximum(opening, np.maximum(least, 0.0)) + allowed)[wide].all(), key
            assert (gap <= np.maximum(opening, loose) + allowed).all(), key
            assert ((gap - opening).max(axis=1) >= -2 * allowed)[loose[:, 0] > opening[:, 0] + allowed].all(), key  # and no nearer
            assert (got[(loose <= opening - allowed).all(axis=1)][:, together] <= reference.ALLOWED).all(), key
            assert np.abs(np.diff(gap[:, 0])).max() <= max(np.abs(np.diff(opening[:, 0])).max(), np.abs(np.diff(loose[:, 0])).max()) + allowed, key
            brought += int(wide.sum())
            shut += int((wide & (opening[:, 0] == 0) & (gap <= allowed).all(axis=1)).sum())
            off += int((loose <= opening - allowed).all(axis=1).sum())
            faces.add(face)
    if packed.made_up or faces:
        assert brought and shut and off and lowered and faces == {"Claire", "Mark"}


def test_player_reads_the_pack(packed, native):
    """The player's reader gives, for a spread of lines, the bake's curves, beats, speech length and tongue."""
    worst = 0.0
    for lang in packed.languages:
        keys = keys_of(packed, lang)
        beats = reference.expected_beats(packed.bake / lang)
        chosen = spread(keys, PER_LANGUAGE // 2)
        out = run(native("pack_dump"), packed.packs / f"{lang}.bfa", *[key.lower() for key in chosen]).splitlines()
        assert out[0].split()[1] == str(len(keys)), out[0]
        assert out[-1] == "ok", out[-1]
        curves = [row.split()[1] for row in out if row.startswith("curve ")]
        at = 1 + len(curves)
        for key in chosen:
            npz = packed.bake / lang / f"{key}.npz"
            _, name, frames, speech, tongue, count = out[at].split()
            got_beats = [[float(x) for x in row.split()] for row in out[at + 1:at + 1 + int(count)]]
            at += 1 + int(count)
            assert name == key.lower()
            assert reference.same_beats(got_beats, beats.get(key.lower(), [])), key
            assert int(tongue) == reference.expected_tongue(npz, packed.tongue_mapping), key
            assert int(speech) == reference.expected_speech_frames(npz), key
            got = np.array([row.split() for row in out[at:at + int(frames)]], dtype=float)
            want = reference.expected_curves(npz, curves, packed.tongue_mapping, packed.first_of(npz))
            assert got.shape == want.shape, (key, got.shape, want.shape)
            worst = max(worst, float(np.abs(got - want).max()))
            at += int(frames)
    assert worst <= reference.ALLOWED, f"worst curve error {worst:.4f}"


def test_timeline(packed, native):
    """A face over time (blend in, tail, linger, skip, crossfade, mouth to rest, lip cap, tongue), on the two lines
    with the most data."""
    lang = packed.languages[0]
    pack = reference.Pack(packed.packs / f"{lang}.bfa")
    longest = sorted(pack.index, key=lambda key: pack.index[key][1])[-2:]
    assert run(native("timeline_test"), packed.packs / f"{lang}.bfa", *longest).strip() == "ok"


def test_damaged_packs_are_refused(made_up, native):
    """Cut short or with any one byte changed, a pack is refused or read safely; and which sounds are voice lines."""
    keys = [key.lower() for key in keys_of(made_up, "en")]
    assert run(native("pack_test"), made_up.packs / "en.bfa", *keys).startswith("ok")


def test_voice_language(made_up, native):
    """Which language's line a sound is: the one the game's voices are in, the English one where a line is not voiced
    in it, and the one the sound is as long as when it was loaded before the voice language changed (pack.hpp)."""
    assert run(native("language_test"), made_up.packs).strip() == "ok"
