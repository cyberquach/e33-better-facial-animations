#!/usr/bin/env bash
# Builds the mod from its sources and makes the zips a player installs:
#   1. the DLL                        player/build.sh
#   2. the face data, from the bake   pipeline/pack.py (kept as it is when there is no bake/ here)
#   3. the tests, then the zips       player/release.py
#
#   ./build.sh [folder for the zips]      default: build/
#
# BAKE: the bake to pack, if not bake/. CLOSURES_FROM: the first bake, when BAKE is some of its lines baked again
# with other emotion (pipeline/llm). 4.3 is BAKE=bake-llm-authored-voice33-level CLOSURES_FROM=bake.
#
# Needs what player/build.sh names at its top, and Python with numpy and pytest (PYTHON, default python3).
# The DLL links against UE4SS_DLL; unless that is set, it is the one in the UE4SS 4.0.0 release zip that the
# all-in-one zip is made from (downloads/ue4ss/UE4SS_v4.0.0.zip).
set -euo pipefail
root=$(cd "$(dirname "$0")" && pwd)
out=${1:-$root/build}
python=${PYTHON:-python3}
mod=$root/player/BetterFacialAnimations

if [ -z "${UE4SS_DLL:-}" ]; then
    ue4ss=$root/downloads/ue4ss/UE4SS_v4.0.0.zip
    [ -f "$ue4ss" ] || { echo "build: no $ue4ss (README.md, \"Building\", says where it is from), and UE4SS_DLL is not set" >&2; exit 1; }
    mkdir -p "$root/player/build"
    export UE4SS_DLL=$root/player/build/UE4SS.dll
    unzip -p "$ue4ss" ue4ss/UE4SS.dll > "$UE4SS_DLL"
fi

echo "== 1/3  the DLL"
"$root/player/build.sh"

echo "== 2/3  the face data"
bake=${BAKE:-$root/bake}
of=(--bake "$bake")
[ -z "${CLOSURES_FROM:-}" ] || of+=(--closures-from "$CLOSURES_FROM")
if [ -d "$bake" ]; then
    "$python" "$root/pipeline/pack.py" "${of[@]}" --out "$mod/data"
else
    echo "no $bake here: keeping the packs in $mod/data"
    of=()
fi

echo "== 3/3  the tests, then the zips"
"$python" "$root/player/release.py" --out "$out" "${of[@]}"

. "$root/game.sh"
game=$(find_game)
cat <<EOF

The zips are in $out. To install one from nothing, with the game not running:
  1. Delete "${game:-<game folder>}/Sandfall/Binaries/Win64/ue4ss/Mods/BetterFacialAnimations".
     For the zip with UE4SS in it, delete dwmapi.dll and the ue4ss folder in Sandfall/Binaries/Win64 instead.
  2. Extract the zip into "${game:-the game folder, the one with Sandfall in it}".
EOF
