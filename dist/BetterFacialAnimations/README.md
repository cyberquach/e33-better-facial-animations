# Better Facial Animations - Expedition 33

Lip-sync for the in-world dialogue of *Clair Obscur: Expedition 33*.

In conversations outside cutscenes the game opens and closes a speaker's mouth with the loudness of the voice. This
mod replaces that with mouth animation made from the voice line itself: every English and French dialogue line
(14,059 of them) was run through NVIDIA Audio2Face-3D ahead of time, and the result is played on the speaker's
MetaHuman face when the line starts. Nothing is computed while you play, so there is no performance cost.

- Jaw, lips and tongue follow the words. Blinking, eye direction and head movement stay the game's own.
- Lines the game leaves on a neutral face get the emotion heard in the voice, through the game's own expressions.
- Cutscenes are untouched: they already have motion-captured faces.
- A line the mod has no data for, or a face it does not recognise, plays exactly as in the unmodded game.

## Requirements

- Clair Obscur: Expedition 33 (made for build `ProjectW-release-CL-68322`).
- [UE4SS](https://github.com/UE4SS-RE/RE-UE4SS/releases) 4.0.0.

## Install

1. Install UE4SS if you do not have it: extract its zip into `Expedition 33/Sandfall/Binaries/Win64/`, so that
   `dwmapi.dll` and the `ue4ss` folder sit next to `SandFall-Win64-Shipping.exe`.
2. Extract this mod's `BetterFacialAnimations` folder into `Expedition 33/Sandfall/Binaries/Win64/ue4ss/Mods/`.

You should end up with `.../ue4ss/Mods/BetterFacialAnimations/Scripts/main.lua`. No other file needs editing.

**Linux / Steam Deck (Proton):** also set the game's Steam launch options to
`WINEDLLOVERRIDES="dwmapi=n,b" %command%` so that Proton loads UE4SS. If you already have overrides there, add
`dwmapi=n,b` to them, separated by a semicolon.

## Settings

The top of `Scripts/main.lua` has four settings; edit them with any text editor.

| Setting      | Default | Meaning                                                                               |
|--------------|---------|---------------------------------------------------------------------------------------|
| `enabled`    | `true`  | `false` turns the mod off without removing it.                                        |
| `strength`   | `1.0`   | How far the mouth moves. Lower is subtler, higher is more pronounced.                 |
| `expression` | `0.5`   | How strongly the voice's emotion shows on lines the game left neutral. `0` = off.     |
| `debug`      | `false` | Writes what the mod did with every voice line to `ue4ss/UE4SS.log`.                   |

## Uninstall

Delete the `BetterFacialAnimations` folder from `ue4ss/Mods/`. The mod changes no game files and no saves.

## Known limits

- English and French voices only (the game's two voiced languages).
- Only faces that use the game's standard dialogue face setup are driven: townspeople and the party in exploration
  dialogue. Other speakers (battle lines, some creatures) keep the vanilla behaviour.
- Only the mouth area is animated from the voice. The game's face setup takes brows and cheeks from its own
  expression system, which is why emotion is applied through that instead.
- The emotion is what the voice sounds like to a model, per line. It can be wrong; set `expression = 0` if you
  prefer the game's neutral faces.
- Voice lines added by a game update after this release have no data and stay vanilla until the mod is updated.
  Mods that replace voice lines keep working, but the mouth still follows the original recording.

## Troubleshooting

Set `debug = true`, play a conversation, and look in `ue4ss/UE4SS.log` for lines starting with
`[BetterFacialAnimations]`. A line that says `loaded` means UE4SS started the mod; each voice line then reports
`playing ...` or `vanilla (reason)`.

## Credits

See `NOTICE.txt`.
