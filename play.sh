#!/usr/bin/env bash
# Start Expedition 33 with Better Facial Animations on or off, to compare it with the game's own faces.
#
#   ./play.sh on       mod on, then start the game
#   ./play.sh off      mod off (vanilla faces, eyes and tongue), then start the game
#   ./play.sh          say which it is now
#
# Flips `enabled` in the installed mod's config.ini, which the mod reads when the game starts, and starts the game
# through Steam (so your launch options apply). UE4SS still loads with the mod off; the mod just does nothing.
# Set E33_GAME to the game folder if it is not found in your Steam libraries.
set -euo pipefail
APP=1903340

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
config="$game/Sandfall/Binaries/Win64/ue4ss/Mods/BetterFacialAnimations/config.ini"
[ -f "$config" ] || { echo "the mod is not installed: no $config" >&2; exit 1; }

state() { sed -n 's/^\s*enabled\s*=\s*\(\S*\).*/\1/p' "$config" | head -n 1; }
case "${1:-}" in
    "") echo "Better Facial Animations is $( [ "$(state)" = true ] && echo on || echo off )"; exit ;;
    on) want=true ;;
    off) want=false ;;
    *) sed -n '4,6s/^# \?//p' "$0" >&2; exit 2 ;;
esac

if pgrep -f 'SandFall-Win64-Shipping|Expedition33_Steam' > /dev/null; then
    echo "The game is running: quit it first (the mod reads its setting when the game starts)." >&2
    exit 1
fi
sed -i "s/^\(\s*enabled\s*=\s*\)\S*/\1$want/" "$config"
[ "$(state)" = "$want" ] || { echo "could not set enabled = $want in $config" >&2; exit 1; }
echo "Better Facial Animations $1; starting the game"
setsid steam "steam://rungameid/$APP" > /dev/null 2>&1 < /dev/null &
