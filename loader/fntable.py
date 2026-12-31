"""File-name table (chunk 0x4b). A path is u32 count, then segments: u8 kind [, u32 length, utf-16 text].
Kinds seen: 1 drive, 2 folder, 3 one folder up, 4 file, 8 container (.nkx/.nkr used as a folder)."""
import struct


def read_path(b, p):
    n, = struct.unpack_from("<I", b, p)
    if n > 64:
        raise ValueError("segment count %d at %#x" % (n, p))
    p += 4
    segs = []
    for _ in range(n):
        k = b[p]
        p += 1
        if k in (3, 6):  # 3 one folder up, 6 the content folder of Kontakt itself: no text
            segs.append((k, ""))
            continue
        if k not in (1, 2, 4, 5, 6, 7, 8, 9, 10, 0, 11):
            raise ValueError("segment kind %d at %#x" % (k, p))
        ln, = struct.unpack_from("<I", b, p)
        if ln > 1000:
            raise ValueError("segment kind %d length %d at %#x" % (k, ln, p))
        segs.append((k, b[p + 4:p + 4 + 2 * ln].decode("utf-16le")))
        p += 4 + 2 * ln
    return segs, p


def write_path(segs):
    out = struct.pack("<I", len(segs))
    for k, t in segs:
        out += bytes([k])
        if k not in (3, 6):
            e = t.encode("utf-16le")
            out += struct.pack("<I", len(e) // 2) + e
    return out


def text(segs):
    return "/".join("%d:%s" % s for s in segs)


def read_v2(b):
    ver, n = struct.unpack_from("<HI", b)
    if ver != 2:
        raise ValueError("table version %d" % ver)
    p, special, samples = 6, [], []
    for _ in range(n):
        s, p = read_path(b, p)
        special.append(s)
    n, = struct.unpack_from("<I", b, p)
    p += 4
    for _ in range(n):
        s, p = read_path(b, p)
        samples.append(s)
    return special, samples, bytes(b[p:])


def read_v3(b):
    ver, n, x, y = struct.unpack_from("<HIII", b)
    p, out = 14, []
    while p < len(b) and len(out) < n:
        s, p = read_path(b, p)
        out.append((s, bytes(b[p:p + 28])))
        p += 28
    return n, x, y, out, bytes(b[p:])
