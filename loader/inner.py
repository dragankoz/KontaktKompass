"""Unpack the patch data inside each container and list the chunk tree."""
import struct
import sys

from nicontainer import *

sys.stdout.reconfigure(encoding="utf-8")


def find(it, typ, tag=b"DSIN"):
    """all (item, frame) with that frame type, also inside uncompressed embedded items"""
    out = []
    for f in it.frames:
        if (f[3], f[0]) == (tag, typ):
            out.append((it, f))
        if (f[3], f[0]) == (b"DSIN", 115) and f[2][4] == 0:
            out += find(parse_item(f[2], 5)[0], typ, tag)
    for c in it.children:
        out += find(c[3], typ, tag)
    return out


def packed(b):
    """decompressed bytes of the compressed 115 frame"""
    for it, f in find(parse_item(b)[0], 115):
        p = f[2]
        if p[4] == 1:
            size, comp = struct.unpack_from("<II", p, 5)
            d, used = lz_unpack(p[13:13 + comp], size)
            print("compressed", comp, "->", size, "got", len(d), "used", used, "leftover", len(p) - 13 - comp)
            return d


def chunks(b, o, end):
    """Kontakt chunk list: u16 id, u32 size, data"""
    out = []
    while o + 6 <= end:
        i, s = struct.unpack_from("<HI", b, o)
        if o + 6 + s > end:
            return None
        out.append((i, o + 6, s))
        o += 6 + s
    return out if o == end else None


if __name__ == "__main__":
    import os
    for p in sys.argv[1:]:
        b = load(p)
        print("=====", os.path.basename(p))
        for it, f in find(parse_item(b)[0], 4, b"4KIN"):
            print("header", f[2].hex())
        d = packed(b)
        it, e = parse_item(d)
        print("inner parsed", e, "of", len(d), "roundtrip", build_item(it) == d[:e])
        show(it)
        for x, f in find(it, 116) + find(it, 109):
            print("116/109 payload head", f[0], f[2][:80].hex())
        name = os.path.splitext(os.path.basename(p))[0]
        open(name + ".inner.bin", "wb").write(d)
