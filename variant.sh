#!/usr/bin/env bash
# Switch the installed mod between versions of the face data, to compare them in game.
#
#   ./variant.sh release   the face data of the current release build (player/BetterFacialAnimations/data)
#   ./variant.sh baked     the full emotion as baked (an earlier release pack)
#   ./variant.sh split     mouth moves as with no emotion, plus emotion's slow, held mouth pose; rest of face as baked
#   ./variant.sh half      the whole face from Audio2Face with the emotion at half strength
#   ./variant.sh llm-<preset>  experimental: emotion mixed from an LLM's reading of the script (pipeline/llm/)
#   ./variant.sh           say which is installed
#
# Copies variants/<name>/{en,fr-FR}.bfa into the installed mod's data folder (made by pipeline/pack.py from
# bake/, bake-split/, bake-half/; see pipeline/emotion_variants.py). The game reads them when it starts.
# Set E33_GAME to the game folder if it is not found in your Steam libraries.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
names=(release baked split half)
for dir in "$here"/variants/llm-*/; do
    [ -d "$dir" ] && names+=("$(basename "$dir")")
done

. "$here/game.sh"
installed_mod
data="$mod/data"

installed() {
    local name
    for name in "${names[@]}"; do
        cmp -s "$here/variants/$name/en.bfa" "$data/en.bfa" && cmp -s "$here/variants/$name/fr-FR.bfa" "$data/fr-FR.bfa" \
            && { echo "$name"; return; }
    done
    echo "none of the variants (some other data)"
}

case "${1:-}" in
    "") echo "installed face data: $(installed)"; exit ;;
    release|baked|split|half|llm-*) ;;
    *) sed -n '4,9s/^# \?//p' "$0" >&2; exit 2 ;;
esac
if pgrep -f 'SandFall-Win64-Shipping' > /dev/null; then
    echo "The game is running: quit it first (the mod reads its data when the game starts)." >&2
    exit 1
fi
for lang in en fr-FR; do
    [ -f "$here/variants/$1/$lang.bfa" ] || { echo "no variants/$1/$lang.bfa: pack it first" >&2; exit 1; }
    cp "$here/variants/$1/$lang.bfa" "$data/$lang.bfa"
done
echo "installed face data: $(installed)"
