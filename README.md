![Better Facial Animations](docs/banner.png)

# Better Facial Animations - Expedition 33

Facial animation for the in-world dialogue of *Clair Obscur: Expedition 33*.

In conversations outside cutscenes the game opens and closes a speaker's mouth with the loudness of the voice, over
a looping "talking" animation. This mod replaces that with animation made from the voice line itself: every English
and French dialogue line (14,059 of them) was run through NVIDIA Audio2Face-3D ahead of time, and the result is
played on the speaker's MetaHuman face when the line starts. Nothing is computed while you play.

- The whole face follows the voice: jaw, lips, tongue, cheeks, brows.
- In dialogue, the emotion on a face also follows what is being said: a language model read the game's script
  line by line, the English script for the English voices and the French script for the French ones, and its
  reading is mixed with the emotion heard in the voice (`pipeline/llm/`).
- After a line the mouth shuts and the face keeps the line's emotion for a moment, the mouth too: a smile stays
  a smile, with the lips together.
- Eye contact: the speaker and the player's character look at each other, and a speaker's eyes leave the listener
  now and then, as people's do. A look the game's writers gave a line (down, to a side) is kept, and nobody
  looks into the camera.
- Blinking, head and body movement stay the game's own. Cutscenes are untouched.
- A line the mod has no data for, or a face it does not recognise, plays exactly as in the unmodded game.

Installing, the settings, known limits and troubleshooting are in the README that ships with the mod:
[player/BetterFacialAnimations/README.md](player/BetterFacialAnimations/README.md). It needs
[UE4SS](https://github.com/UE4SS-RE/RE-UE4SS) 4.0.0.

## How it works

```
offline   game voice audio -> Audio2Face-3D + Audio2Emotion -> ARKit weights per line -> data/<lang>.bfa
in game   a voice line starts -> its speaker's face is found -> the line's curves are written over the face's own
```

The offline half (`pipeline/`) bakes every voice line once and packs the result into one file per language. The
in-game half (`player/`) is a UE4SS C++ mod: it notices a voice line starting, looks the line up in the pack, and
rewrites the expression curves of the speaker's MetaHuman face on their way through the face's animation blueprint.
It works on engine internals, so before touching anything it checks that they look the way they did in the game
build it was made for; if they do not, it turns itself off and says so in the log. How the game drives faces, and
what was tried on the way here, is in [RECON.md](RECON.md).

This repository holds source and notes only. No voice audio, bake or packed animation data, no NVIDIA model and no
downloaded tool is in it.

## Layout

| Path | What |
| --- | --- |
| `player/src/` | The mod. `main.cpp` is the only file that touches the engine; the headers beside it are engine-free and tested natively: `pack.hpp` (data reader), `timeline.hpp` (a line over time), `curves.hpp` (what is done to a face's curves), `gaze_director.hpp` and `gaze.hpp` (eye contact), `config.hpp` (settings). |
| `player/BetterFacialAnimations/` | The mod folder as it ships: config, README, licence. `dlls/` and `data/` are build output. |
| `pipeline/` | The offline bake: game audio -> Audio2Face-3D + Audio2Emotion -> ARKit weights -> `data/<lang>.bfa` (`pack.py`, whose docstring describes the file format). |
| `tests/` | `pytest tests`. |
| `build.sh` | Everything in one go: the DLL, the face data, the tests, the zips. |
| `player/build.sh`, `player/release.py` | The steps of that: build the DLL on Linux; make the zips. |
| `play.sh`, `variant.sh` | Start the game with the mod on or off; switch the installed face data between bakes. |
| `RECON.md`, `recon/`, `tools/` | How the game drives faces, what was tried, and the UE4SS Lua script used to find out. A dated notebook: its paths are those of the time. |

## Tests

```bash
pip install numpy pytest
pytest tests
```

Needs `clang++` (or `g++`). From a fresh clone the tests make up a small bake, pack it with `pipeline/pack.py`, and
check the pack and the player's engine-free C++ on it, built with the address and undefined-behaviour sanitizers:
the pack against the bake, the reader against the bake and against damaged packs, the timeline, the curve rewrite,
eye contact and the config reader. With a real bake in `bake/` and its packs in
`player/BetterFacialAnimations/data/`, the same tests also run on those.

Not tested, because it only exists inside the game: finding a face and hooking its animation node, and who looks at
whom in a conversation (`main.cpp`). That part is checked by playing.

## Building

```bash
./build.sh
```

builds the DLL, packs the face data from the bake in `bake/` (or `BAKE`; 4.3 is
`BAKE=bake-llm-authored-voice33-level CLOSURES_FROM=bake ./build.sh`, the bake `pipeline/llm/` makes) (or keeps the packs that are there when there is no
bake), runs the tests and writes the two zips a player installs to `build/`: the mod alone, and the mod with
UE4SS 4.0.0. It ends by saying how to install one from nothing. It refuses to make the zips while the tests fail or
the config is not the release config. The version is `ModVersion` in `player/src/main.cpp`.

The DLL is compiled with `clang-cl` and linked with Microsoft's `link.exe` under Wine. That needs `clang-cl`,
`llvm-dlltool`, `objdump`, `wine64`, `unzip`, and these (or wherever the variables at the top of `player/build.sh`
point):

| What | Revision | Where |
| --- | --- | --- |
| RE-UE4SS, with its `deps/first` submodules | tag `v4.0.0` (`Unreal` at `6f8683ff`, `patternsleuth` at `1d90b02c`) | `deps/RE-UE4SS` |
| {fmt} | `11.2.0` | `deps/third/fmt` |
| Dear ImGui | `v1.92.1` | `deps/third/imgui` |
| ImGuiColorTextEdit (UE4SS-RE's fork) | `v1.2.0` | `deps/third/ImGuiColorTextEdit` |
| MSVC and the Windows SDK (`VC/Tools/MSVC/<version>`, `Windows Kits/10`) | built with MSVC `14.51.36231`, SDK `10.0.26100.0` | `deps/msvc` |
| The UE4SS release, `UE4SS_v4.0.0.zip` from its [releases page](https://github.com/UE4SS-RE/RE-UE4SS/releases/tag/v4.0.0) | `v4.0.0` | `downloads/ue4ss/` |

Only headers of the first four are used. The mod links against the `UE4SS.dll` in that release zip, the one the
all-in-one zip ships; set `UE4SS_DLL` to link against another.

## Baking

The bake needs the game's voice audio, NVIDIA's Audio2Face-3D v3.0 SDK and models (`downloads/`, `models/`) and
the solver from Better Facial Animations for Skyrim (`deps/bfa-skyrim`, or `A2F=`). The steps and their order are
in `RECON.md`; each script's docstring says how to run it.

## Licence

GNU GPL, version 3 or later: [LICENSE](LICENSE). What the mod builds on, and those licences, are in
[NOTICE.txt](player/BetterFacialAnimations/NOTICE.txt).

- [UE4SS](https://github.com/UE4SS-RE/RE-UE4SS) by the RE-UE4SS team loads the mod into the game.
- NVIDIA [Audio2Face-3D](https://huggingface.co/nvidia/Audio2Face-3D-v3.0) and
  [Audio2Emotion](https://huggingface.co/nvidia/Audio2Emotion-v2.2) made the animation data.
