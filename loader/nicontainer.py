"""Minimal parser/writer for Native Instruments' container format (hsin/DSIN), standard library only.
Item: u64 size, u32 1, 'hsin', u64 flags, 16-byte uuid, data frames, u32 version, u32 child count, children.
Frame: u64 size, 'DSIN', u32 type, u32 version, inner frame (all but the base type 1), payload.
"""
import struct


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


def show(it, depth=0):
    for f in it.frames:
        p = f[2]
        print("  " * depth + "frame %s type %d v%d payload %d  %s" % (f[3], f[0], f[1], len(p), p[:56].hex()))
        if f[0] == 115 and f[3] == b"DSIN" and p[4] == 0:
            sub, e = parse_item(p, 5)
            print("  " * depth + "   embedded item, leftover", len(p) - e)
            show(sub, depth + 2)
        txt = "".join(chr(c) if 32 <= c < 127 else "" for c in p[:400])
        if len(txt) > 6 and len(p) < 3000:
            print("  " * depth + "      " + txt[:200])
    for idx, t, typ, c in it.children:
        print("  " * depth + "  child", idx, t, typ)
        show(c, depth + 2)


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    for p in sys.argv[1:]:
        b = load(p)
        it, end = parse_item(b)
        print("=====", p, "parsed", end, "of", len(b), "roundtrip", build_item(it) == b[:end], "extra", len(b) - end)
        show(it)
