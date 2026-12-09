# Better Facial Animations - Expedition 33

Facial animation for the in-world dialogue of *Clair Obscur: Expedition 33*.

In conversations outside cutscenes the game opens and closes a speaker's mouth with the loudness of the voice, over
a looping "talking" animation. This mod replaces that with animation made from the voice line itself: every English
and French dialogue line (14,059 of them) was run through NVIDIA Audio2Face-3D ahead of time, and the result is
played on the speaker's MetaHuman face when the line starts. Nothing is computed while you play.

- The whole face follows the voice: jaw, lips, tongue, cheeks, brows.
- In dialogue, the emotion on a face also follows what is being said: a language model read the game's script
  line by line, the English script for the English voices and the French script for the French ones, and its
  reading is mixed with the emotion heard in the voice.
- Where the game's own animators gave a line an expression (a smile, a hard brow, a look away), that direction
  leads the face: the reading of the line starts from it, and a pose they gave a moment with no voice is shown as
  they made it.
- After a line the mouth shuts and the face keeps the line's emotion for a moment, the mouth too (a smile stays a
  smile, with the lips together), instead of going back to the game's silent "talking" loop.
- The tongue follows the words on lines that were baked with tongue motion; on the others it stays the game's own.
- Eye contact: the speaker and the player's character look at each other, and so does everyone who has just
  spoken. A speaker's eyes leave the listener now and then, as people's do: at a pause, when the emotion in the
  voice changes, more often on sad or fearful lines, and to where that emotion would send them. Some seconds after
  the last line the game's own eye direction comes back.
- Nobody looks into the camera: a look away goes to the far side of the listener from it, and when the camera sits
  right beside the listener's head the eyes rest just past it.
- Where the game's writers gave a line a look of its own (down, to a side, around), that look is kept: eye contact
  steps aside for it and comes back when the game lets go of it.
- Blinking stays the game's own. So do head and body movement.
- Cutscenes are untouched: they already have motion-captured faces.
- A line the mod has no data for, or a face it does not recognise, plays exactly as in the unmodded game.

## Requirements

- Clair Obscur: Expedition 33 (made for build `ProjectW-release-CL-68322`).
- [UE4SS](https://github.com/UE4SS-RE/RE-UE4SS) **4.0.0**, by the RE-UE4SS team (MIT licence). The mod is a C++
  mod built against that version; other UE4SS versions will most likely refuse to load it. The all-in-one download
  includes it.

## Install

There are two downloads with the same mod in them; pick one.

- **All-in-one (`..._with_UE4SS.zip`)**, if you have no UE4SS yet: it includes UE4SS 4.0.0, unmodified. Extract it
  into the game folder, `Expedition 33` (the one with the `Sandfall` folder in it). Mod managers such as Vortex do
  this for you. If you already run UE4SS for other mods, use the other download: this one would reset UE4SS's
  settings and its `Mods/mods.txt`.
- **Mod only**, if you already have UE4SS 4.0.0 (or want to install it yourself from its
  [releases page](https://github.com/UE4SS-RE/RE-UE4SS/releases/tag/v4.0.0): extract its zip into
  `Expedition 33/Sandfall/Binaries/Win64/`, so that `dwmapi.dll` and the `ue4ss` folder sit next to
  `SandFall-Win64-Shipping.exe`). Extract the mod's zip into the game folder, `Expedition 33`.

You should end up with `Expedition 33/Sandfall/Binaries/Win64/ue4ss/Mods/BetterFacialAnimations/dlls/main.dll`.
No other file needs editing.

**Linux / Steam Deck (Proton):** also set the game's Steam launch options to
`WINEDLLOVERRIDES="dwmapi=n,b" %command%` so that Proton loads UE4SS. If you already have overrides there, add
`dwmapi=n,b` to them, separated by a semicolon.

## Settings

`config.ini` in the mod's folder; edit it with any text editor. A line the mod cannot use (a mistyped name, a value
that is not a number) leaves that setting at its default and is named in `ue4ss/UE4SS.log`.

| Setting    | Default | Meaning                                                               |
|------------|---------|-----------------------------------------------------------------------|
| `enabled`  | `true`  | `false` turns the mod off without removing it.                        |
| `strength` | `1.0`   | How far the face moves. Lower is subtler, higher is more pronounced.  |
| `linger`   | `1.0`   | Seconds the face keeps a line's closing expression. `0` = no hold.    |
| `mouth_rest` | `0.3` | Seconds the mouth takes to shut after the speech; it keeps the expression, as the eyes and brows do. |
| `upper_lip_max` | `0.45` | Highest lift of the upper lip (0–1). Smaller lifts play as baked; big ones bend smoothly towards this, so no line bares the teeth. 0.67 = no extra limit. |
| `gaze`     | `true`  | Eye contact in conversations. `false` leaves the eyes to the game.    |
| `gaze_hold` | `1.0`  | 0 to 2: how firmly a speaker holds the listener's eye. `2` never looks away, `0` looks away twice as often. |
| `gaze_calibrate` | `false` | For tuning the mod: moves the first speaker's eye controls one by one and logs how far the eyes turn. |
| `debug`    | `false` | Writes what the mod did with every voice line to `ue4ss/UE4SS.log`.   |

## Uninstall

Delete the `BetterFacialAnimations` folder from `ue4ss/Mods/`. The mod changes no game files and no saves.
To remove UE4SS as well (all-in-one download, no other UE4SS mods), also delete `dwmapi.dll` and the `ue4ss`
folder from `Sandfall/Binaries/Win64/`.

## Known limits

- English and French voices only (the game's two voiced languages). The face follows the one the game's voice
  language is set to, also when that is changed in the middle of a game; `UE4SS.log` says which it is.
- Only speakers with a MetaHuman face are driven. Others keep the vanilla behaviour.
- While a line plays and lingers, the expression the game would have put on the face is replaced by the baked one.
- Pausing the game in the middle of a line does not pause the face.
- Eye contact moves the eyes only, not the head: someone standing far to the side of a face, or well above or below
  it, is not looked at. Only faces that have spoken, and the player's character, take part.
- Voice lines added by a game update after this release have no data and stay vanilla until the mod is updated.
  Mods that replace voice lines keep working, but the face still follows the original recording.
- The mod works on engine internals. Before touching anything it checks that they look the way they did in the build
  it was made for; after a game update that changes them it turns itself off and says so in `UE4SS.log`.

## Troubleshooting

Set `debug = true`, play a conversation, and look in `ue4ss/UE4SS.log` for lines starting with
`[BetterFacialAnimations]`. A line that says `loaded` means UE4SS started the mod; each voice line then reports
`playing ...` or `vanilla (reason)`.

## Source

The mod's source (a handful of C++ files), its build script and the offline bake are at
https://github.com/cyberquach/e33-better-facial-animations. It is free software under the GNU GPL, version 3 or
later (`LICENSE.txt`); see `NOTICE.txt` for the parts that come from others.

## Credits

- [UE4SS](https://github.com/UE4SS-RE/RE-UE4SS) by the RE-UE4SS team, which loads this mod into the game and is
  included in the all-in-one download under its MIT licence.
- NVIDIA Audio2Face-3D and Audio2Emotion, which made the animation data. The reading of the English and French scripts that
  the emotion is mixed with was made with DeepSeek.

Licences and the full list are in `NOTICE.txt`.
