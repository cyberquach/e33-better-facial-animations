"""Compare two .bfa packs: their channel/curve tables and every line's data.

  python3 -I bfa_diff.py A.bfa B.bfa [REGEX]    # with REGEX: how many differing lines match it, and which do not
"""
import re
import struct
import sys


def read(path):
    b = open(path, "rb").read()
    assert b[:4] == b"BFA4", path
    _fps, nch, ncu, _nl, isz = struct.unpack_from("<HHHII", b, 4)
    o = 18
    names = []
    for _ in range(nch + ncu):
        n = b[o]
        names.append(b[o + 1:o + 1 + n].decode())
        o += 1 + n
    t0 = o
    for _ in range(nch):
        o += 1 + b[o] * 6
    table = b[t0:o]
    end, index = o + isz, {}
    while o < end:
        n, = struct.unpack_from("<H", b, o)
        key = b[o + 2:o + 2 + n].decode()
        off, size = struct.unpack_from("<II", b, o + 2 + n)
        index[key] = b[end + off:end + off + size]
        o += 2 + n + 8
    return names, table, index


(na, ta, la), (nb, tb, lb) = read(sys.argv[1]), read(sys.argv[2])
print("channels and curves same:", na == nb, "| table same:", ta == tb)
diff = sorted(k for k in set(la) | set(lb) if la.get(k) != lb.get(k))
print(f"lines {len(la)} vs {len(lb)}; differing {len(diff)}")
if len(sys.argv) > 3:
    rx = re.compile(sys.argv[3])
    outside = [k for k in diff if not rx.search(k)]
    print(f"  matching {sys.argv[3]!r}: {len(diff) - len(outside)}; not matching: {len(outside)} {outside[:3]}")
