#!/usr/bin/env python3
"""Make the Nexus release zips of Better Facial Animations - Expedition 33.

Laid out like ClairObscurFix's releases: the zip extracts into the game folder (the one with `Sandfall` in it), with
an empty EXTRACT_TO_GAME_FOLDER marker at the top, so a manual install and Vortex both put the mod where UE4SS finds it:

  EXTRACT_TO_GAME_FOLDER
  Sandfall/Binaries/Win64/ue4ss/Mods/BetterFacialAnimations/
      enabled.txt  config.ini  README.md  NOTICE.txt  LICENSE.txt
      dlls/main.dll
      data/en.bfa  data/fr-FR.bfa

Two zips, the same mod in both:
  - mod only, for players who already have UE4SS 4.0.0 (it would not touch their UE4SS settings or mods.txt)
  - all-in-one, with UE4SS 4.0.0 as released (MIT licence, its LICENSE included) under Sandfall/Binaries/Win64/:
    dwmapi.dll and the ue4ss folder, unmodified. The UE4SS release zip is read from downloads/ue4ss/ and checked
    against the sha256 GitHub publishes for it.

  python3 player/release.py [--out release] [--allow-stale] [--ue4ss downloads/ue4ss/UE4SS_v4.0.0.zip]

Builds nothing: run build.sh and pipeline/pack.py first (../build.sh does all three in order). Refuses to package a DLL older than its sources, a config with
the tuning switches on, packs of another format, a missing file, or anything while the tests (tests/, on the packs
being packaged) fail. The zip is reproducible: same inputs, same bytes.
-> release/BetterFacialAnimations_v<ModVersion>.zip, release/BetterFacialAnimations_v<ModVersion>_with_UE4SS.zip,
   each with its .sha256
"""
import argparse
import hashlib
import pathlib
import re
import struct
import subprocess
import sys
import time
import zipfile

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
MOD = HERE / "BetterFacialAnimations"
NAME = "BetterFacialAnimations"
GAME_PATH = f"Sandfall/Binaries/Win64/ue4ss/Mods/{NAME}"
MARKER = "EXTRACT_TO_GAME_FOLDER"
FILES = ["enabled.txt", "config.ini", "README.md", "NOTICE.txt", "LICENSE.txt",
         "dlls/main.dll", "data/en.bfa", "data/fr-FR.bfa"]
# What a player gets out of the box: the switches only meant for tuning stay off.
RELEASE_CONFIG = {"enabled": "true", "strength": "1.0", "gaze": "true", "gaze_calibrate": "false", "debug": "false"}
PACK_MAGIC = b"BFA4"
# UE4SS as included in the all-in-one zip: the release the mod is built against, as published on GitHub
# (https://github.com/UE4SS-RE/RE-UE4SS/releases/tag/v4.0.0, asset UE4SS_v4.0.0.zip).
UE4SS_ZIP = ROOT / "downloads/ue4ss/UE4SS_v4.0.0.zip"
UE4SS_SHA256 = "251ad0d1381a241750e036f5918cbf2b5d7ec58ebc608cb2dd09d459d0c81e45"
UE4SS_PATH = "Sandfall/Binaries/Win64"  # where its dwmapi.dll and ue4ss folder go: next to the game's exe


def fail(message):
    sys.exit(f"release: {message}")


def version():
    match = re.search(r'ModVersion\s*=\s*STR\("([^"]+)"\)', (HERE / "src/main.cpp").read_text())
    if not match:
        fail("no ModVersion in src/main.cpp")
    return match.group(1)


def check_config():
    values = {}
    for line in (MOD / "config.ini").read_text().splitlines():
        line = line.split(";", 1)[0].strip()
        if "=" in line:
            key, value = (part.strip() for part in line.split("=", 1))
            values[key] = value
    wrong = {k: values.get(k) for k, v in RELEASE_CONFIG.items() if values.get(k) != v}
    if wrong:
        fail(f"config.ini is not the release config: {wrong}, expected {RELEASE_CONFIG}")


def check_dll(allow_stale):
    dll = MOD / "dlls/main.dll"
    data = dll.read_bytes()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[:2] != b"MZ" or data[pe:pe + 4] != b"PE\0\0" or struct.unpack_from("<H", data, pe + 4)[0] != 0x8664:
        fail(f"{dll} is not a 64-bit Windows DLL")
    if b"UE4SS.dll" not in data:
        fail(f"{dll} does not import UE4SS.dll")
    sources = [p for p in (HERE / "src").rglob("*") if p.is_file()] + [HERE / "build.sh"]
    newer = [p.relative_to(HERE) for p in sources if p.stat().st_mtime > dll.stat().st_mtime]
    if newer and not allow_stale:
        fail(f"dlls/main.dll is older than {', '.join(map(str, newer))}: run build.sh (or pass --allow-stale)")


def check_packs():
    for lang in ("en", "fr-FR"):
        with open(MOD / f"data/{lang}.bfa", "rb") as f:
            if f.read(4) != PACK_MAGIC:
                fail(f"data/{lang}.bfa is not a {PACK_MAGIC.decode()} pack: run pipeline/pack.py")


def check_tests(bake, closures_from):
    of = (["--bake", str(bake)] if bake else []) + (["--closures-from", str(closures_from)] if closures_from else [])
    if subprocess.run([sys.executable, "-m", "pytest", "-q", str(ROOT / "tests"), "--packs", str(MOD / "data"), *of]).returncode:
        fail("the tests fail")


def ue4ss_files(path):
    """[(path in the game folder, bytes)] of the UE4SS release zip, unchanged, after checking it is that release."""
    if not path.is_file():
        fail(f"no {path}: download UE4SS_v4.0.0.zip from https://github.com/UE4SS-RE/RE-UE4SS/releases/tag/v4.0.0")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != UE4SS_SHA256:
        fail(f"{path} is not the UE4SS 4.0.0 release (sha256 {digest}, expected {UE4SS_SHA256})")
    with zipfile.ZipFile(path) as z:
        files = [(f"{UE4SS_PATH}/{i.filename}", z.read(i)) for i in z.infolist() if not i.is_dir()]
    names = {name for name, _ in files}
    for needed in ("dwmapi.dll", "ue4ss/UE4SS.dll", "ue4ss/LICENSE"):
        if f"{UE4SS_PATH}/{needed}" not in names:
            fail(f"{path} has no {needed}")
    return files


def write_zip(zip_path, files, stamp):
    """A zip of [(name, bytes)] that extracts into the game folder: the marker, every folder, then the files in the
    order given. Every entry gets the time `stamp`, so the same files always give the same zip."""
    date = time.gmtime(stamp)[:6]

    def entry(name, directory=False):
        info = zipfile.ZipInfo(name + ("/" if directory else ""), date)
        info.create_system = 0  # FAT, like Windows-made zips: no Unix permissions for extractors to apply
        info.external_attr = 0x10 if directory else 0x20
        info.compress_type = zipfile.ZIP_STORED if directory else zipfile.ZIP_DEFLATED
        return info

    names = [name for name, _ in files]
    if len(set(names)) != len(names):
        fail(f"{zip_path.name}: a file is in it twice")
    dirs = sorted({"/".join(name.split("/")[:i]) for name in names for i in range(1, name.count("/") + 1)})
    tmp = zip_path.with_suffix(".zip.tmp")
    with zipfile.ZipFile(tmp, "w", compresslevel=9) as z:
        z.writestr(entry(MARKER), b"")
        for d in dirs:
            z.writestr(entry(d, directory=True), b"")
        for name, data in files:
            z.writestr(entry(name), data)
    tmp.replace(zip_path)

    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    (zip_path.parent / (zip_path.name + ".sha256")).write_text(f"{digest}  {zip_path.name}\n")
    with zipfile.ZipFile(zip_path) as z:
        if z.testzip() is not None:
            fail(f"{zip_path} failed its own CRC check")
    print(f"{zip_path}  {zip_path.stat().st_size / 1e6:.1f} MB, {len(files)} files\nsha256 {digest}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=pathlib.Path, default=ROOT / "release")
    ap.add_argument("--allow-stale", action="store_true", help="package a DLL older than its sources")
    ap.add_argument("--bake", type=pathlib.Path, help="the bake the packs were made from, if not bake/ (for the tests)")
    ap.add_argument("--closures-from", type=pathlib.Path, help="the first bake, if the packs were made with pack.py --closures-from")
    ap.add_argument("--ue4ss", type=pathlib.Path, default=UE4SS_ZIP, help="the UE4SS 4.0.0 release zip")
    a = ap.parse_args()

    missing = [f for f in FILES if not (MOD / f).is_file()]
    if missing:
        fail(f"missing in {MOD}: {', '.join(missing)}")
    check_config()
    check_dll(a.allow_stale)
    check_packs()
    check_tests(a.bake, a.closures_from)

    ver = version()
    a.out.mkdir(parents=True, exist_ok=True)
    mod = [(f"{GAME_PATH}/{f}", (MOD / f).read_bytes()) for f in FILES]
    stamp = max((MOD / f).stat().st_mtime for f in FILES)
    for name, data in mod:
        print(f"  {len(data):>10,}  {name}")
    write_zip(a.out / f"{NAME}_v{ver}.zip", mod, stamp)
    ue4ss = ue4ss_files(a.ue4ss)
    print(f"  + UE4SS 4.0.0: {len(ue4ss)} files under {UE4SS_PATH}/, as released")
    write_zip(a.out / f"{NAME}_v{ver}_with_UE4SS.zip", ue4ss + mod, stamp)


if __name__ == "__main__":
    main()
