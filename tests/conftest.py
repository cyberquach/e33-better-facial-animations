"""What the tests share: the data they run on, and how the player's C++ is built for this machine.

  pytest tests                                   # from a fresh clone: a small made-up bake, packed by pipeline/pack.py
  pytest tests --bake bake-split --packs variants/split [--languages en] [--tongue-map file]   # another real bake

Tests that take `packed` run twice: on the made-up bake, and on the real one (bake/ and the packs the player ships
with, or the folders given) when that is there; it never is in a fresh clone, since it derives from the game's files.
"""
import dataclasses
import json
import pathlib
import shutil
import subprocess
import sys

import numpy as np
import pytest

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
SOURCE = ROOT / "player/src"
sys.path.insert(0, str(ROOT / "pipeline"))
import pack as packer  # noqa: E402
import tongue_map  # noqa: E402


def pytest_addoption(parser):
    parser.addoption("--bake", type=pathlib.Path, default=ROOT / "bake", help="the real bake to check packs against")
    parser.addoption("--packs", type=pathlib.Path, default=ROOT / "player/BetterFacialAnimations/data", help="the packs made from it")
    parser.addoption("--closures-from", type=pathlib.Path, help="the first bake, when the packs were made with pack.py --closures-from")
    parser.addoption("--languages", default="en,fr-FR")
    parser.addoption("--tongue-map", type=pathlib.Path, default=tongue_map.FIT, help="the tongue fit the packs were made with")


@dataclasses.dataclass
class Packed:
    """A bake and the packs made from it."""
    bake: pathlib.Path
    packs: pathlib.Path
    languages: list
    tongue_mapping: dict
    made_up: bool
    first: pathlib.Path = None  # the first bake, for packs made with pack.py --closures-from

    def first_of(self, npz):
        """The file of the same line in the first bake, if this line was baked again."""
        if self.first is None:
            return None
        path = self.first / npz.resolve().relative_to(self.bake.resolve())
        return path if path.exists() and not path.samefile(npz) else None


@pytest.fixture(scope="session")
def native(tmp_path_factory):
    """native(name) builds tests/<name>.cpp against the player's headers, once, and returns the program. Built with
    the address and undefined-behaviour sanitizers: a test also fails on any bad read, overflow or leak."""
    compiler = shutil.which("clang++") or shutil.which("g++")
    folder = tmp_path_factory.mktemp("native")
    built = {}

    def build(name):
        if not compiler:
            pytest.skip("no C++ compiler (clang++ or g++)")
        if name not in built:
            built[name] = folder / name
            subprocess.run([compiler, "-std=c++20", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined",
                            "-fno-sanitize-recover=undefined", f"-I{SOURCE}", str(HERE / f"{name}.cpp"), "-o", str(built[name])], check=True)
        return built[name]

    return build


def run(program, *arguments):
    """The program's output; the test fails with that output if the program does."""
    done = subprocess.run([str(program), *map(str, arguments)], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


# The made-up bake's lines: name, seconds of speech, seconds of tail (None: baked without one), face, tongue, beats.
ENGLISH_LINES = [
    ("Audio/WAV/VO/Journals/VO_JO_Made_Up_01", 1.6, 0.6, "Claire", True, 3),
    ("Audio/WAV/VO/Journals/VO_JO_Made_Up_02", 1.4, 0.6, "Mark", False, 1),
    ("Audio/WAV/VO/Camp/VO_Camp_Short_01", 0.7, 0.6, "Mark", True, 0),
    ("Audio/WAV/VO/Camp/VO_Camp_NoTail_01", 1.2, None, "Claire", True, 2),
    ("Audio/WAV/VO/Camp/VO_Camp_Still_01", 0.5, 0.5, "Claire", False, 0),
]
# The same lines in a second voice language, as the game has them: most at another length, one at the same, some not
# voiced in it at all, and one that only it has. tests/language_test.cpp knows these lengths.
FRENCH_LINES = [
    ("Audio/WAV/VO/Journals/VO_JO_Made_Up_01", 2.3, 0.6, "Claire", True, 3),
    ("Audio/WAV/VO/Journals/VO_JO_Made_Up_02", 1.4, 0.6, "Mark", False, 1),
    ("Audio/WAV/VO/Camp/VO_Camp_NoTail_01", 1.9, 0.6, "Claire", True, 2),
    ("Audio/WAV/VO/Camp/VO_Camp_French_Only_01", 0.9, 0.6, "Mark", False, 0),
]


def write_made_up_bake(folder, mapping, lines=ENGLISH_LINES):
    """A bake of a few lines as bake.py, tails.py, tongue.py, lips.py and beats.py leave one: per line an .npz with
    the ARKit weights, the tongue arrays (not on every line), the lips' arrays (not on every line) and a meta, plus
    manifest.json and beats.json. The lines differ in what the packer and the player treat differently: face,
    length, tail or none, tongue or none, lips read or not, beats or none, a still line, weights outside 0-1 and
    above the mouth's soft cap."""
    random = np.random.default_rng(33)
    column = packer.ARKIT.index
    manifest, beats = {}, {}
    for name, speech, tail, face, tongue, beat_count in lines:
        frames = round((speech + (tail or 0)) * packer.FPS)
        seconds = np.arange(frames) / packer.FPS
        speaking = (seconds < speech)[:, None]
        arkit = np.zeros((frames, len(packer.ARKIT)))
        if "Still" not in name:
            # The mouth moves with the speech and settles in the tail; brows and cheeks keep the line's emotion.
            mouth = [i for i, pose in enumerate(packer.ARKIT) if pose.startswith(("jaw", "mouth"))]
            wobble = np.abs(np.sin(seconds[:, None] * random.uniform(4, 11, len(mouth)) + random.uniform(0, 3, len(mouth))))
            arkit[:, mouth] = wobble * random.uniform(0.1, 1.2, len(mouth)) * np.where(speaking, 1, 0.1)
            arkit[:, [column("mouthUpperUpLeft"), column("mouthUpperUpRight")]] += 0.6 * speaking
            arkit[:, column("browInnerUp")] = 0.5 + 0.3 * np.sin(seconds)
            arkit[:, column("cheekSquintLeft")] = 0.4
            arkit[:, [column("eyeSquintLeft"), column("eyeSquintRight")]] = [0.6, 0.1]
            arkit[:, column("eyeBlinkLeft")] = -0.2  # the solver can leave weights outside 0-1
        meta = {"seconds": round(frames / packer.FPS, 4), "face": face}
        if tail is not None:
            meta["speech_seconds"] = speech
        arrays = {"arkit": arkit.astype(np.float16), "meta": json.dumps(meta)}
        if "Made_Up" in name:
            # Audio2Face's lips come together and part every third of a second, each time to a different least gap:
            # pressed, a hair apart, 2 mm apart and well apart; at their widest they are further apart than the
            # weights leave the game's.
            beat = seconds * 9
            least = np.array([-0.03, 0.06, 0.125, 0.2])[(beat // np.pi).astype(int) % 4]
            arrays["lip_gap"] = (least + 1.5 * np.maximum(np.sin(beat) ** 2 - 0.15, 0)).astype(np.float16)
            # its upper lip comes down as they meet and rises as they part (upper_lip counts downwards)
            arrays["upper_lip"] = (0.1 * np.cos(beat) ** 2 - 0.3 * np.sin(beat) ** 2).astype(np.float16)
        if tongue:
            fit = mapping[face]
            reach = 3 * max(fit["scale"])
            arrays["tongue_jaw"] = np.zeros((frames, len(fit["beta"]) - 1), np.float32)
            arrays["tongue"] = (np.asarray(fit["beta"])[-1] + reach * np.sin(seconds[:, None] * [5, 7, 9]) * speaking).astype(np.float32)
        path = folder / f"{name}.npz"
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez(path, **arrays)
        manifest[name] = meta
        if beat_count:
            times = np.linspace(0.1, speech * 0.8, beat_count)
            beats[name.lower()] = [[round(float(time), 2), min(i, 2), round(float(time) + 0.3 * (i > 0), 2), round(float(time) + 0.5, 2),
                                    *np.round(random.dirichlet(np.ones(7)), 3).tolist()] for i, time in enumerate(times)]
    (folder / "manifest.json").write_text(json.dumps(manifest))
    (folder / "beats.json").write_text(json.dumps(beats))


@pytest.fixture(scope="session")
def made_up(tmp_path_factory):
    folder = tmp_path_factory.mktemp("made-up")
    mapping = tongue_map.load()
    write_made_up_bake(folder / "bake/en", mapping)
    write_made_up_bake(folder / "bake/fr-FR", mapping, FRENCH_LINES)
    subprocess.run([sys.executable, str(ROOT / "pipeline/pack.py"), "--bake", str(folder / "bake"), "--out", str(folder / "packs"),
                    "--lang", "en", "fr-FR", "--jobs", "1"], check=True, capture_output=True)
    return Packed(folder / "bake", folder / "packs", ["en", "fr-FR"], mapping, True)


@pytest.fixture(scope="session", params=["made-up bake", "real bake"])
def packed(request):
    if request.param == "made-up bake":
        return request.getfixturevalue("made_up")
    option = request.config.getoption
    languages = option("--languages").split(",")
    missing = [str(path) for lang in languages for path in (option("--bake") / lang / "manifest.json", option("--packs") / f"{lang}.bfa")
               if not path.exists()]
    if missing:
        pytest.skip(f"no real bake here: {', '.join(missing)} missing")
    return Packed(option("--bake"), option("--packs"), languages, tongue_map.load(option("--tongue-map")), False, option("--closures-from"))
