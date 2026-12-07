"""Check the player's gaze (dist/next/src/gaze_director.hpp, gaze.hpp): builds gaze_test.cpp for this machine and
runs it.

  python test_gaze.py
"""
import pathlib
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def main():
    with tempfile.TemporaryDirectory() as build:
        tool = pathlib.Path(build) / "gaze_test"
        subprocess.run(["clang++", "-std=c++20", "-O1", "-Wall", "-Wextra", f"-I{ROOT / 'dist/next/src'}",
                        str(HERE / "gaze_test.cpp"), "-o", str(tool)], check=True)
        out = subprocess.run([str(tool)], capture_output=True, text=True)
    print(out.stdout.strip())
    sys.exit(out.returncode)


if __name__ == "__main__":
    main()
