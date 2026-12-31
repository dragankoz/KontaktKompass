"""File-name table (chunk 0x4b). A path is u32 count, then segments: u8 kind [, u32 length, utf-16 text].
Kinds seen: 1 drive, 2 folder, 3 one folder up, 4 file, 8 container (.nkx/.nkr used as a folder)."""
import ntpath as os_path  # the paths in these files are Windows paths
import struct

from nicontainer import Unsupported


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


def absolute(segs, folder):
    """folder: list of (kind, text) of the .nki's own folder"""
    if not segs or segs[0][0] in (1, 6):  # 6 = Kontakt's own content folder
        return segs
    base, rest = list(folder), list(segs)
    while rest and rest[0][0] == 3:
        if len(base) <= 1:
            raise Unsupported("path goes above the drive")
        base.pop()
        rest.pop(0)
    if any(k == 3 for k, _ in rest):
        raise Unsupported("unexpected path form " + text(segs))
    if any(k not in (2, 4, 8) for k, _ in rest):
        raise Unsupported("unexpected path kind " + text(segs))
    return base + rest


def fix_table(b, folder):
    """returns new table and the list of absolute paths"""
    ver, = struct.unpack_from("<H", b)
    paths = []

    def conv(p):
        segs, p = read_path(b, p)
        segs = absolute(segs, folder)
        paths.append(segs)
        return write_path(segs), p

    if ver == 2:
        out, p = bytearray(b[:2]), 2
        for _ in range(2):
            n, = struct.unpack_from("<I", b, p)
            out += b[p:p + 4]
            p += 4
            samples = n
            for _ in range(n):
                w, p = conv(p)
                out += w
        # per sample u64 time and u32 position in its container; then reverb, picture and similar files, u16 each
        n = samples
        out += b[p:p + 12 * n]
        p += 12 * n
        n, = struct.unpack_from("<I", b, p)
        out += b[p:p + 4]
        p += 4
        for _ in range(n):
            segs, p = read_path(b, p)
            out += write_path(absolute(segs, folder))
        if len(b) - p < 2 * n:
            raise Unsupported("file table ends early")
        return bytes(out + b[p:]), paths
    if ver == 3:
        n, = struct.unpack_from("<I", b, 2)
        out, p = bytearray(b[:14]), 14
        for i in range(n):
            w, p = conv(p)
            step = 28 if i < n - 1 else 20
            out += w + b[p:p + step]
            p += step
        if p != len(b):
            raise Unsupported("file table has %d unread bytes" % (len(b) - p))
        return bytes(out), paths
    raise Unsupported("file table version %d" % ver)


def folder_of(nki):
    drive, rest = os_path.splitdrive(os_path.dirname(os_path.abspath(nki)))
    return [(1, drive[0])] + [(2, x) for x in rest.split("\\") if x]


def file_of(segs):
    """the file (or the container holding it) that a path needs"""
    p = segs[0][1] + ":\\"
    for k, t in segs[1:]:
        p = os_path.join(p, t)
        if k == 8:
            break
    return os_path.normpath(p)
