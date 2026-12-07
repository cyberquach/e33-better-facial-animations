# Sourced by play.sh and variant.sh: where the game is installed.

# Prints the game folder: $E33_GAME, else the first Steam library that has the game. Nothing if it is not found.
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

# Sets $mod to the installed mod's folder, or stops the script.
installed_mod() {
    local game
    game=$(find_game)
    [ -n "$game" ] || { echo "Expedition 33 not found; set E33_GAME to its folder" >&2; exit 1; }
    mod="$game/Sandfall/Binaries/Win64/ue4ss/Mods/BetterFacialAnimations"
    [ -d "$mod" ] || { echo "the mod is not installed: no $mod" >&2; exit 1; }
}
