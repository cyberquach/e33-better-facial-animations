#!/usr/bin/env bash
# Builds BetterFacialAnimations/dlls/main.dll on Linux: clang-cl compiles, Microsoft's link.exe links (under Wine).
#
# Needs, besides clang-cl, llvm-dlltool, objdump and wine64:
#   UE4SS_SOURCE  RE-UE4SS v4.0.0 checked out with its deps/first submodules (headers only are used)
#   FMT, IMGUI, TEXT_EDITOR   fmt 11.2.0, Dear ImGui 1.92.1 and ImGuiColorTextEdit 1.2.0, which UE4SS's headers
#                 include (headers only are used; no ImGui code ends up in the mod)
#   MSVC          an MSVC + Windows SDK tree: VC/Tools/MSVC/<version> and "Windows Kits/10"
#   UE4SS_DLL     the UE4SS.dll the mod will run with (v4.0.0); the mod links against what it exports
# The mod must be built like UE4SS itself: release, /MD, C++23.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)

UE4SS_SOURCE=${UE4SS_SOURCE:-$root/deps/RE-UE4SS}
FMT=${FMT:-$root/deps/third/fmt}
IMGUI=${IMGUI:-$root/deps/third/imgui}
TEXT_EDITOR=${TEXT_EDITOR:-$root/deps/third/ImGuiColorTextEdit}
MSVC=${MSVC:-$root/deps/msvc}
UE4SS_DLL=${UE4SS_DLL:?set UE4SS_DLL to the path of the installed UE4SS.dll}
ZYDIS_INCLUDE=${ZYDIS_INCLUDE:-$here/src/stand-in}
BUILD=${BUILD:-$here/build}
SDK_MIXED_CASE="DriverSpecs.h SpecStrings.h"
export WINEPREFIX=${WINEPREFIX:-$BUILD/wine} WINEDEBUG=-all

vc=$(echo "$MSVC"/VC/Tools/MSVC/*)
sdk=$(echo "$MSVC/Windows Kits/10/Lib"/*)
out=$here/BetterFacialAnimations/dlls
mkdir -p "$BUILD" "$out"

# 1. An import library for UE4SS.dll, from the names it exports.
{
    echo "LIBRARY UE4SS.dll"
    echo "EXPORTS"
    objdump -p "$UE4SS_DLL" | sed -n '/ RVA$/d; s/^\s*\[ *[0-9]*\] +base\[ *[0-9]*\] *[0-9a-f]* //p'
} > "$BUILD/UE4SS.def"
"${LLVM_DLLTOOL:-$(command -v llvm-dlltool || echo /usr/lib/llvm-21/bin/llvm-dlltool)}" -m i386:x86-64 -d "$BUILD/UE4SS.def" -l "$BUILD/UE4SS.lib"

# 2. Compile. Windows SDK headers include each other in another letter case than the files have, which only
# works on Windows: give the compiler a folder of links under the names that are asked for.
if [ ! -d "$BUILD/case" ]; then
    mkdir "$BUILD/case"
    for header in "$MSVC/Windows Kits/10/Include"/*/{um,shared}/*.h; do
        name=${header##*/}
        ln -sf "$header" "$BUILD/case/${name,,}"
    done
fi
for name in $SDK_MIXED_CASE; do
    ln -sf "$BUILD/case/${name,,}" "$BUILD/case/$name"
done
# The defines are the ones UE4SS gives its own C++ mods for a shipping game.
includes=()
for folder in "$UE4SS_SOURCE"/UE4SS/include "$UE4SS_SOURCE"/UE4SS/generated_include "$UE4SS_SOURCE"/deps/first/*/include \
              "$UE4SS_SOURCE"/deps/first/Unreal/generated_include "$UE4SS_SOURCE"/deps/first/Unreal/include/Unreal \
              "$UE4SS_SOURCE"/deps/first/Unreal/include/Unreal/Core "$FMT/include" "$IMGUI" "$TEXT_EDITOR" $ZYDIS_INCLUDE "$BUILD/case"; do
    includes+=(/imsvc "$folder") # as system headers: their warnings are not ours
done
clang-cl /nologo /c /std:c++latest /clang:-std=c++23 /EHsc /MD /O2 /utf-8 /W4 /winsysroot "$MSVC" \
    -Wno-unused-command-line-argument \
    "${includes[@]}" \
    /DNDEBUG /DUNICODE /D_UNICODE /D_WIN32_WINNT=0x0A00 /DWINVER=0x0A00 /DFMT_HEADER_ONLY \
    /DUE_GAME /DUE_BUILD_SHIPPING /DPLATFORM_WINDOWS /DPLATFORM_MICROSOFT /DOVERRIDE_PLATFORM_HEADER_NAME=Windows \
    /DUBT_COMPILED_PLATFORM=Win64 /DHAS_INPUT \
    "/Fo$BUILD/main.obj" "$here/src/main.cpp"

# 3. Link.
win() { echo "Z:${1//\//\\}"; }
export WINEPATH=$(win "$vc/bin/Hostx64/x64") WINEDLLOVERRIDES="vcruntime140=n;vcruntime140_1=n"
export LIB="$(win "$vc/lib/x64");$(win "$sdk/ucrt/x64");$(win "$sdk/um/x64")"
wine64 "$vc/bin/Hostx64/x64/link.exe" /NOLOGO /DLL /OPT:REF /OPT:ICF "/OUT:$(win "$out/main.dll")" \
    "/IMPLIB:$(win "$BUILD/main.lib")" "$(win "$BUILD/main.obj")" "$(win "$BUILD/UE4SS.lib")"
ls -l "$out/main.dll"
