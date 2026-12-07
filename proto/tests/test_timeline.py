"""Check the player's line timeline (dist/next/src/timeline.hpp): builds timeline_test.cpp for this machine and runs
it on the two longest lines of the English pack.

  python test_timeline.py [pack folder]
"""
import pathlib
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_pack  # noqa: E402

ROOT = HERE.parents[1]


def main():
    folder = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist/next/BetterFacialAnimations/data"
    pack = test_pack.Pack(folder / "en.bfa")
    long_lines = sorted(pack.index, key=lambda key: pack.index[key][1])[-2:]  # the two with most data
    with tempfile.TemporaryDirectory() as build:
        tool = pathlib.Path(build) / "timeline_test"
        subprocess.run(["clang++", "-std=c++20", "-O1", "-Wall", "-Wextra", f"-I{ROOT / 'dist/next/src'}",
                        str(HERE / "timeline_test.cpp"), "-o", str(tool)], check=True)
        out = subprocess.run([str(tool), str(folder / "en.bfa"), *long_lines], capture_output=True, text=True)
    print(out.stdout.strip(), "(lines:", ", ".join(key.rsplit("/", 1)[-1] for key in long_lines) + ")")
    sys.exit(out.returncode)


if __name__ == "__main__":
    main()
