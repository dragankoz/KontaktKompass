"""Chunk tree of the Kontakt patch data (frame 109)."""
import os
import struct
import sys

from nicontainer import *
from inner import chunks, find, packed


def patch(d):
    p = find(parse_item(d)[0], 109)[0][1][2]
    a, b_, c, size, zero = struct.unpack_from("<IIIII", p)
    return p[:20], p[20:20 + size], p[20 + size:]


def structured(b, o, s):
    """u8 1, u16 version, u32 n private, u32 n public, u32 n children"""
    if s < 15 or b[o] != 1:
        return None
    ver, n = struct.unpack_from("<HI", b, o + 1)
    p = o + 7
    if p + n + 4 > o + s:
        return None
    priv = (p, n)
    p += n
    n, = struct.unpack_from("<I", b, p)
    p += 4
    if p + n + 4 > o + s:
        return None
    pub = (p, n)
    p += n
    n, = struct.unpack_from("<I", b, p)
    p += 4
    if p + n != o + s:
        return None
    kids = chunks(b, p, p + n)
    return None if kids is None else (ver, priv, pub, kids)


def show(b, lst, depth=0, maxdepth=4):
    for i, o, s in lst:
        st = structured(b, o, s)
        if st:
            print("%sid %#04x at %d size %d  v%#x private %d public %d children %d" % ("  " * depth, i, o, s, st[0], st[1][1], st[2][1], len(st[3])))
            if depth < 2:
                print("  " * depth + "    private", b[st[1][0]:st[1][0] + min(st[1][1], 120)].hex())
                print("  " * depth + "    public ", b[st[2][0]:st[2][0] + min(st[2][1], 300)].hex())
            if depth < maxdepth:
                show(b, st[3][:12], depth + 1, maxdepth)
        else:
            print("%sid %#04x at %d size %d  raw %s" % ("  " * depth, i, o, s, b[o:o + min(s, 90)].hex()))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    for p in sys.argv[1:]:
        print("=====", os.path.basename(p))
        head, body, rest = patch(packed(load(p)))
        print("head", head.hex(), "body", len(body), "rest", len(rest), rest[:80].hex())
        c = chunks(body, 0, len(body))
        if c is None:
            print("no clean chunk list")
        else:
            show(body, c)
        c2 = chunks(rest, 0, len(rest))
        if rest and c2:
            print("rest:")
            show(rest, c2)
