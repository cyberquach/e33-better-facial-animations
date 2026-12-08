"""Extract one file from a UE5 .pak (v11, unencrypted index) and dump a .locres as JSON.

  python3 -I pak_locres.py <pak> <path-suffix> <oodle.so> <out.json>
"""
import ctypes
import io
import json
import struct
import sys
import zlib

PAK, WANT, OODLE, OUT = sys.argv[1:5]


def rd(f, fmt):
    return struct.unpack("<" + fmt, f.read(struct.calcsize("<" + fmt)))


def fstr(f):
    (n,) = rd(f, "i")
    if n == 0:
        return ""
    if n < 0:
        return f.read(-n * 2).decode("utf-16-le")[:-1]
    return f.read(n).decode("latin-1")[:-1]


data = open(PAK, "rb")
data.seek(0, 2)
end = data.tell()
FOOTER = 16 + 1 + 4 + 4 + 8 + 8 + 20 + 5 * 32
data.seek(end - FOOTER)
data.read(17)
magic, ver, idx_off, idx_size = rd(data, "IiQQ")
assert magic == 0x5A6F12E1, hex(magic)
data.read(20)
methods = [data.read(32).split(b"\0")[0].decode() for _ in range(5)]
print("pak version", ver, "methods", methods, file=sys.stderr)

data.seek(idx_off)
idx = io.BytesIO(data.read(idx_size))
mount = fstr(idx)
(num,) = rd(idx, "i")
rd(idx, "Q")
(has_ph,) = rd(idx, "i")
if has_ph:
    rd(idx, "qq")
    idx.read(20)
(has_fd,) = rd(idx, "i")
assert has_fd
fd_off, fd_size = rd(idx, "qq")
idx.read(20)
(enc_size,) = rd(idx, "i")
encoded = idx.read(enc_size)

data.seek(fd_off)
fd = io.BytesIO(data.read(fd_size))
(ndirs,) = rd(fd, "i")
loc = None
for _ in range(ndirs):
    d = fstr(fd)
    (nf,) = rd(fd, "i")
    for _ in range(nf):
        name = fstr(fd)
        (e,) = rd(fd, "i")
        if (mount + d + name).endswith(WANT):
            loc = e
            print("found", mount + d + name, file=sys.stderr)
assert loc is not None and loc >= 0, "not found"

e = io.BytesIO(encoded)
e.seek(loc)
(v,) = rd(e, "I")
if (v & 0x3F) == 0x3F:
    rd(e, "I")
(offset,) = rd(e, "I" if v & (1 << 31) else "Q")

# The full FPakEntry header sits in front of the data.
data.seek(offset)
o, size, usize, cm = rd(data, "qqqI")
data.read(20)
blocks = []
if cm:
    (n,) = rd(data, "i")
    blocks = [rd(data, "qq") for _ in range(n)]
flags, bsize = rd(data, "BI")
hdr = data.tell() - offset
print("size", size, "usize", usize, "method", cm and methods[cm - 1], "blocks", len(blocks), file=sys.stderr)

if not cm:
    raw = data.read(usize)
else:
    meth = methods[cm - 1]
    oo = ctypes.CDLL(OODLE) if meth.lower().startswith("oodle") else None
    if oo:
        oo.OodleLZ_Decompress.restype = ctypes.c_ssize_t
    out = bytearray()
    for i, (s, t) in enumerate(blocks):
        data.seek(offset + s)
        comp = data.read(t - s)
        want = min(bsize, usize - len(out))
        if oo:
            buf = ctypes.create_string_buffer(want)
            got = oo.OodleLZ_Decompress(comp, len(comp), buf, want, 1, 0, 0, None, 0, None, None, None, 0, 3)
            assert got == want, (got, want)
            out += buf.raw
        else:
            out += zlib.decompress(comp)
    raw = bytes(out)

# .locres
f = io.BytesIO(raw)
assert f.read(16) == bytes.fromhex("0E147475674A03FC4A15909DC3377F1B")
(lv,) = rd(f, "B")
(soff,) = rd(f, "q")
if lv >= 2:
    rd(f, "I")
(nns,) = rd(f, "I")
keys = []
for _ in range(nns):
    if lv >= 2:
        rd(f, "I")
    ns = fstr(f)
    (nk,) = rd(f, "I")
    for _ in range(nk):
        if lv >= 2:
            rd(f, "I")
        k = fstr(f)
        _h, si = rd(f, "Ii")
        keys.append((ns, k, si))
f.seek(soff)
(ns_,) = rd(f, "i")
strings = []
for _ in range(ns_):
    strings.append(fstr(f))
    if lv >= 2:
        rd(f, "i")
res = {}
for ns, k, si in keys:
    res.setdefault(ns, {})[k] = strings[si]
json.dump(res, open(OUT, "w"), ensure_ascii=False, indent=0)
print("locres v", lv, "namespaces", len(res), "keys", len(keys), file=sys.stderr)
