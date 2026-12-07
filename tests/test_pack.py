"""The packs: what pipeline/pack.py writes against the bake it was given, and the player's reader and timeline
(player/src/pack.hpp, timeline.hpp) on those packs. See conftest.py for the data.
"""
import json

import numpy as np

import reference
from conftest import run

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
            want = reference.expected_curves(npz, pack.curves, packed.tongue_mapping)
            assert got.shape == want.shape, key
            worst = max(worst, float(np.abs(got - want).max()))
            with_tongue += tongue
            without_tongue += not tongue
            beat_count += len(got_beats)
    assert worst <= reference.ALLOWED, f"worst curve error {worst:.4f}"
    if packed.made_up:  # the made-up bake is there to have every kind of line
        assert with_tongue and without_tongue and beat_count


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
            want = reference.expected_curves(npz, curves, packed.tongue_mapping)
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
