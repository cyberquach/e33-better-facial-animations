"""Expedition 33 voice lines (cooked SoundWave, BINKA) -> 16-bit WAV.

The cooked asset splits a UE Bink Audio stream: the 0x1c-byte 'UEBA' header sits in the .uexp, the audio (with
'SEEK' chunks) in the .ubulk. Rejoined, they form a .ueba file vgmstream decodes.

  python3 -I vo_decode.py <legacy dir with .uasset/.uexp/.ubulk> <out dir> [--glob 'VO_DS_1_1_*'] [--vgmstream PATH]
"""
import argparse
import concurrent.futures
import pathlib
import struct
import subprocess
import sys

HEADER = 0x1C


def adpcm_wav(uexp: pathlib.Path, data: bytes):
    """ADPCM SoundWaves: a RIFF/WAVE header (MS ADPCM) in the .uexp, its 'data' payload in the .ubulk (sizes match)."""
    at = data.find(b"RIFF")
    if at < 0 or data[at + 8:at + 12] != b"WAVE":
        return None
    d = data.find(b"data", at)
    if d < 0:
        return None
    size = struct.unpack_from("<I", data, d + 4)[0]
    bulk = uexp.with_suffix(".ubulk")
    payload = bulk.read_bytes() if bulk.exists() else data[d + 8:d + 8 + size]
    if len(payload) != size:
        raise ValueError(f"ADPCM data is {len(payload)} bytes, header says {size}")
    return data[at:d + 8] + payload


def ueba_bytes(uexp: pathlib.Path) -> bytes:
    data = uexp.read_bytes()
    at = data.find(b"ABEU")
    if at < 0:
        raise ValueError("no UEBA header")
    head = data[at:at + HEADER]
    version, channels = head[4], head[5]
    rate, samples = struct.unpack_from("<iI", head, 8)
    flags = struct.unpack_from("<H", head, 0x12)[0]
    if version != 1 or flags != 1:
        raise ValueError(f"unexpected UEBA version {version} flags {flags}")
    bulk = uexp.with_suffix(".ubulk")
    if not bulk.exists():
        raise ValueError("audio is not in a .ubulk (inline data not handled)")
    return head + bulk.read_bytes(), channels, rate, samples


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--glob", default="VO_*")
    ap.add_argument("--vgmstream", default=str(pathlib.Path(__file__).resolve().parent.parent / "tools/vgmstream/vgmstream-cli"))
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    def one(uexp):
        lang = "en" if "/L10N/" not in str(uexp) else uexp.parts[uexp.parts.index("L10N") + 1]
        # Keyed by the asset's path under Content (file names repeat across folders).
        rel = uexp.relative_to(src).parent
        rel = pathlib.Path(*rel.parts[rel.parts.index("Content") + 1:]) if "Content" in rel.parts else rel
        if "L10N" in rel.parts:
            rel = pathlib.Path(*rel.parts[2:])
        d = out / lang / rel
        d.mkdir(parents=True, exist_ok=True)
        wav = d / (uexp.stem + ".wav")
        if wav.exists() and wav.stat().st_size > 44:
            return True, None
        try:
            raw = uexp.read_bytes()
            if b"ABEU" not in raw:
                blob = adpcm_wav(uexp, raw)
                if blob is None:
                    return False, f"skip {uexp.name}: neither BINKA nor a WAV"
                ch, align = struct.unpack_from("<H", blob, 22)[0], struct.unpack_from("<H", blob, 32)[0]
                if ch == 1:
                    wav.write_bytes(blob)
                else:
                    # Unreal writes stereo ADPCM as alternating per-channel mono blocks (not MS interleaving):
                    # split them into mono streams, decode each, merge to 16-bit PCM.
                    d = blob.find(b"data", 12)
                    head, body = blob[:d], blob[d + 8:]
                    nblk = len(body) // align
                    mono = bytearray(head)
                    struct.pack_into("<H", mono, 22, 1)
                    rate = struct.unpack_from("<I", mono, 24)[0]
                    spb = struct.unpack_from("<H", mono, 38)[0]
                    struct.pack_into("<I", mono, 28, rate * align // spb)
                    parts = []
                    for c in range(ch):
                        data = b"".join(body[(k * ch + c) * align:(k * ch + c + 1) * align] for k in range(nblk // ch))
                        m = bytearray(mono) + b"data" + struct.pack("<I", len(data)) + data
                        struct.pack_into("<I", m, 4, len(m) - 8)
                        f = wav.with_suffix(f".ch{c}.wav")
                        f.write_bytes(m)
                        parts.append(f)
                    cmd = ["ffmpeg", "-v", "error", "-y"]
                    for f in parts:
                        cmd += ["-i", str(f)]
                    cmd += ["-filter_complex", f"amerge=inputs={ch}", "-c:a", "pcm_s16le", str(wav)]
                    r = subprocess.run(cmd, capture_output=True, text=True)
                    for f in parts:
                        f.unlink()
                    if r.returncode:
                        return False, f"fail {uexp.name}: {r.stderr.strip()}"
                return True, None if a.quiet else f"{lang}/{rel}/{wav.name}  ADPCM {ch}ch"
            blob, ch, rate, samples = ueba_bytes(uexp)
        except ValueError as e:
            return False, f"skip {uexp.name}: {e}"
        ueba = d / (uexp.stem + ".ueba")
        ueba.write_bytes(blob)
        r = subprocess.run([a.vgmstream, "-o", str(wav), str(ueba)], capture_output=True, text=True)
        ueba.unlink()
        if r.returncode or not wav.exists():
            return False, f"fail {uexp.name}: {r.stderr.strip() or r.stdout.strip()}"
        return True, None if a.quiet else f"{lang}/{wav.name}  {ch}ch {rate} Hz {samples / rate:.2f}s"

    ok = bad = 0
    src = pathlib.Path(a.src)
    files = sorted(src.rglob(a.glob + ".uexp"))
    with concurrent.futures.ThreadPoolExecutor(a.jobs) as ex:
        for good, msg in ex.map(one, files):
            ok += good
            bad += not good
            if msg:
                print(msg, file=sys.stdout if good else sys.stderr)
    print(f"decoded {ok}, failed {bad}", file=sys.stderr)


if __name__ == "__main__":
    main()
