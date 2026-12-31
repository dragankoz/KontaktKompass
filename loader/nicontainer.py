"""Minimal parser/writer for Native Instruments' container format (hsin/DSIN), standard library only.
Item: u64 size, u32 1, 'hsin', u64 flags, 16-byte uuid, data frames, u32 version, u32 child count, children.
Frame: u64 size, 'DSIN', u32 type, u32 version, inner frame (all but the base type 1), payload.
"""
import struct


class Unsupported(Exception):
    pass


class Item:
    def __init__(self):
        self.frames = []   # outermost first: [type, version, payload]
        self.children = []  # [index, tag, type, Item]

    @property
    def type(self):
        return self.frames[0][0]


def parse_frame(b, o, end, frames):
    size, tag, typ, ver = struct.unpack_from("<Q4sII", b, o)
    if size < 20 or o + size > end:
        raise ValueError("bad frame at %#x" % o)
    p, stop = o + 20, o + size
    slot = [typ, ver, b"", tag]
    frames.append(slot)
    if (tag, typ) != (b"DSIN", 1):
        p = parse_frame(b, p, stop, frames)
    slot[2] = bytes(b[p:stop])
    return stop


def parse_item(b, o=0):
    size, one, tag, flags = struct.unpack_from("<QI4sQ", b, o)
    if tag != b"hsin":
        raise ValueError("no hsin at %#x" % o)
    it = Item()
    it.one, it.flags, it.uuid = one, flags, bytes(b[o + 24:o + 40])
    end = o + size
    p = parse_frame(b, o + 40, end, it.frames)
    it.cver, n = struct.unpack_from("<II", b, p)
    p += 8
    for _ in range(n):
        idx, t, typ = struct.unpack_from("<I4sI", b, p)
        child, p = parse_item(b, p + 12)
        it.children.append([idx, t, typ, child])
    it.tail = bytes(b[p:end])
    return it, end


def build_frames(frames):
    typ, ver, payload, tag = frames[0]
    body = (build_frames(frames[1:]) if len(frames) > 1 else b"") + payload
    return struct.pack("<Q4sII", len(body) + 20, tag, typ, ver) + body


def build_item(it):
    body = struct.pack("<I4sQ", it.one, b"hsin", it.flags) + it.uuid + build_frames(it.frames)
    body += struct.pack("<II", it.cver, len(it.children))
    for idx, t, typ, c in it.children:
        body += struct.pack("<I4sI", idx, t, typ) + build_item(c)
    body += it.tail
    return struct.pack("<Q", len(body) + 8) + body


def lz1_unpack(d, size):
    """FastLZ level 1 (published format): one extra length byte at most, distances up to 8192."""
    out, i, first = bytearray(), 0, True
    while i < len(d) and len(out) < size:
        c = d[i] & 31 if first else d[i]
        first = False
        i += 1
        if c < 32:
            out += d[i:i + c + 1]
            i += c + 1
            continue
        n, off = (c >> 5) - 1, (c & 31) << 8
        if n == 6:
            n += d[i]
            i += 1
        ref = len(out) - (off + d[i]) - 1
        i += 1
        if ref < 0:
            raise ValueError("bad back reference at %d" % i)
        for k in range(n + 3):
            out.append(out[ref + k])
    return bytes(out), i


def lz_unpack(d, size):
    """FastLZ level 2 (the published format; the first byte carries the level)."""
    if d[0] >> 5 == 0:
        return lz1_unpack(d, size)
    if d[0] >> 5 != 1:
        raise ValueError("not FastLZ level 2: first byte %#x" % d[0])
    out, i, first = bytearray(), 0, True
    while i < len(d) and len(out) < size:
        c = d[i] & 31 if first else d[i]
        first = False
        i += 1
        if c < 32:
            out += d[i:i + c + 1]
            i += c + 1
            continue
        n, off = (c >> 5) - 1, (c & 31) << 8
        if n == 6:
            while True:
                x = d[i]
                i += 1
                n += x
                if x != 255:
                    break
        x = d[i]
        i += 1
        dist = off + x
        if x == 255 and off == 31 << 8:
            dist = (d[i] << 8) + d[i + 1] + 8191
            i += 2
        ref = len(out) - dist - 1
        if ref < 0:
            raise ValueError("bad back reference at %d" % i)
        for k in range(n + 3):
            out.append(out[ref + k])
    return bytes(out), i


def lz_pack(d):
    """Greedy FastLZ level 2 encoder, short distances only."""
    out, table, i, lit = bytearray(), {}, 0, 0

    def flush(a, z):
        while a < z:
            n = min(32, z - a)
            out.append(n - 1)
            out.extend(d[a:a + n])
            a += n
    while i < len(d):
        key = d[i:i + 3]
        ref = table.get(key) if i > 1 and len(key) == 3 else None
        table[key] = i
        if ref is not None and i - ref <= 8190:
            n = 3
            while i + n < len(d) - 2 and d[ref + n] == d[i + n]:
                n += 1
            flush(lit, i)
            off, ln = i - ref - 1, n - 2
            if ln < 7:
                out.append((ln << 5) | (off >> 8))
            else:
                out.append((7 << 5) | (off >> 8))
                ln -= 7
                while ln >= 255:
                    out.append(255)
                    ln -= 255
                out.append(ln)
            out.append(off & 255)
            for k in range(i + 1, i + n):
                table[d[k:k + 3]] = k
            i += n
            lit = i
        else:
            i += 1
    flush(lit, len(d))
    out[0] |= 32
    return bytes(out)

def preset_state(b):
    off = struct.unpack_from("<q", b, 40)[0]
    n = struct.unpack_from("<I", b, off + 4)[0]
    return {k: b[o:o + s] for k, o, s in (struct.unpack_from("<4sqq", b, off + 8 + i * 20) for i in range(n))}


def load(path):
    b = open(path, "rb").read()
    return preset_state(b)[b"Comp"] if b[:4] == b"VST3" else b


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


def ch(i, data):
    return struct.pack("<HI", i, len(data)) + data


def unpack(root):
    """decompressed patch item bytes; refuses anything but plain FastLZ"""
    hits = [f for _, f in find(root, 115) if f[2][4] == 1]
    if len(hits) != 1:
        raise Unsupported("no single compressed patch block (%d)" % len(hits))
    p = hits[0][2]
    size, comp = struct.unpack_from("<II", p, 5)
    try:
        d, used = lz_unpack(p[13:13 + comp], size)
    except (ValueError, IndexError):
        raise Unsupported("patch data is not in a compression this tool knows")
    if len(d) != size or used != comp or d[12:16] != b"hsin":
        raise Unsupported("patch data did not unpack cleanly")
    return d, hits[0]


def body_of(d):
    it = parse_item(d)[0]
    f = find(it, 109)[0][1]
    n, = struct.unpack_from("<I", f[2], 12)
    return it, f, f[2][20:20 + n]
