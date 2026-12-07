#!/usr/bin/env bash
# Switch the installed mod between versions of the face data, to compare them in game.
#
#   ./variant.sh baked     the full emotion as baked (what v2.4 ships)
#   ./variant.sh split     mouth moves as with no emotion, plus emotion's slow, held mouth pose; rest of face as baked
#   ./variant.sh half      the whole face from Audio2Face with the emotion at half strength
#   ./variant.sh           say which is installed
#
# Copies dist/variants/<name>/{en,fr-FR}.bfa into the installed mod's data folder (made by proto/pack.py from
# bake/, bake-split/, bake-half/; see proto/emotion_variants.py). The game reads them when it starts.
# Set E33_GAME to the game folder if it is not found in your Steam libraries.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
names=(baked split half)

find_game() {
    [ -n "${E33_GAME:-}" ] && { echo "$E33_GAME"; return; }
    local vdf
    for vdf in ~/.steam/steam/steamapps/libraryfolders.vdf ~/.local/share/Steam/steamapps/libraryfolders.vdf; do
        [ -f "$vdf" ] || continue
        sed -n 's/^\s*"path"\s*"\(.*\)"$/\1/p' "$vdf" | while read -r lib; do
            [ -f "$lib/steamapps/common/Expedition 33/Expedition33_Steam.exe" ] && echo "$lib/steamapps/common/Expedition 33"
        done
    done | head -n 1
}

game=$(find_game)
[ -n "$game" ] || { echo "Expedition 33 not found; set E33_GAME to its folder" >&2; exit 1; }
data="$game/Sandfall/Binaries/Win64/ue4ss/Mods/BetterFacialAnimations/data"
[ -d "$data" ] || { echo "the mod is not installed: no $data" >&2; exit 1; }

installed() {
    local name
    for name in "${names[@]}"; do
        cmp -s "$here/dist/variants/$name/en.bfa" "$data/en.bfa" && cmp -s "$here/dist/variants/$name/fr-FR.bfa" "$data/fr-FR.bfa" \
            && { echo "$name"; return; }
    done
    echo "none of the variants (some other data)"
}

case "${1:-}" in
    "") echo "installed face data: $(installed)"; exit ;;
    baked|split|half) ;;
    *) sed -n '4,7s/^# \?//p' "$0" >&2; exit 2 ;;
esac
if pgrep -f 'SandFall-Win64-Shipping' > /dev/null; then
    echo "The game is running: quit it first (the mod reads its data when the game starts)." >&2
    exit 1
fi
for lang in en fr-FR; do
    [ -f "$here/dist/variants/$1/$lang.bfa" ] || { echo "no dist/variants/$1/$lang.bfa: pack it first" >&2; exit 1; }
    cp "$here/dist/variants/$1/$lang.bfa" "$data/$lang.bfa"
done
echo "installed face data: $(installed)"
