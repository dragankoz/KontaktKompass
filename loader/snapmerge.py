"""Snapshot (.nksn) + its readable parent instrument (.nki) -> one instrument chunk and file table.
Anything that is not fully understood raises Unsupported or Bad; nothing is guessed."""
import math, re, struct
from make_preset import Unsupported, ch, chunks, load, parse_item, read_nki, structured, unpack, body_of, find
from fntable import read_path, read_v2, write_path
from snapparse import Bad, R, rack, snapshot, strings, slot

SUFFIX = re.compile(rb"^.{2}(.)\x04", re.S)

def snap_chunks(path):
    raw = load(path)
    if raw[12:16] != b"hsin": raise Unsupported("older snapshot format")
    root = parse_item(raw)[0]
    if any(len(f[2]) == 5 and f[2][4] == 1 for _, f in find(root, 116)): raise Unsupported("ENCRYPTED")
    b = body_of(unpack(root)[0])[2]; cs = chunks(b, 0, len(b))
    if cs is None: raise Unsupported("unknown snapshot layout")
    out = {i: b[o:o + s] for i, o, s in cs}
    if 0x4f not in out: raise Unsupported("no snapshot chunk")
    return out

def split_priv(priv):
    """group private data -> (before, rack, flag byte, playback block, last 22 bytes)"""
    for m in re.finditer(rb"\x00[\x12\x13]\x00[\x00\x01\x08]", priv):
        r = R(priv, m.start())
        try: rk = rack(r)[0]
        except (Bad, struct.error): continue
        t = priv[r.p:]
        if len(t) < 40 or t[0] > 1 or t[1] or t[2] not in (3, 4, 5, 6) or t[3] > 1: continue
        return priv[:m.start()], rk, t[:1], t[1:-22], t[-22:]
    raise Unsupported("group layout of the instrument not understood")

def values_at(b):
    """offset of the saved script values at the end of an 0x06 chunk; None = unused slot.
    u8 0, u16 version, u32 n source, 3 flag bytes, u32 n digest, u32 n title, u32 n file name (-1 = none), values"""
    r = R(b); r.take(3); n = r.u32()
    if n == 0xffffffff: return None
    r.take(n); r.take(3)
    for _ in range(3):
        n = r.u32()
        if n != 0xffffffff: r.take(n)
    q = r.p; strings(r)
    if r.p != len(b): raise Unsupported("saved script values of the instrument not found")
    return q

def others(t):
    """[(path, flag)] of the files that effect numbers refer to, and where in the table that list's count, paths and flags end"""
    ver, = struct.unpack_from("<H", t)
    if ver == 2:
        a, sm, tl = read_v2(t); base = len(t) - len(tl); p = 12 * len(sm); n, = struct.unpack_from("<I", tl, p); at = p; p += 4; k = []
        for _ in range(n): s, p = read_path(tl, p); k.append(s)
        if len(tl) - p < 2 * n: raise Unsupported("file list tail not understood")
        return list(zip(k, struct.unpack_from("<%dH" % n, tl, p))), (base + at, base + p, base + p + 2 * n)
    if ver == 3:
        n, = struct.unpack_from("<I", t, 2); p = 14; k = []
        for i in range(n): s, p = read_path(t, p); p += 28 if i < n - 1 else 20; k.append(s)
        return [(s, 1) for s in k], None
    raise Unsupported("file table version %d" % ver)

def conv_spots(rk):
    """offsets of the reverb file numbers in a rack: last u32 of the convolution effect (chunk 0x16 in an 0x25 slot)"""
    r = R(rk); r.take(1); v = r.u16(); n = r.u32() if v >= 0x13 else 8; out = []
    for _ in range(n):
        a = r.p; s = slot(r)
        if not s: continue
        if s[0] != 0x25: raise Unsupported("unknown effect slot %#x" % s[0])
        st = structured(rk, a + 7, len(s[1]))
        if st is None: raise Unsupported("effect slot not understood")
        out += [o + z - 4 for i, o, z in st[3] if i == 0x16]
    return out

def key(s): return tuple(x.lower() for k, x in s if k != 3)[-2:]

class Files:
    """turns the snapshot's reverb file numbers into the instrument's; adds a file the instrument doesn't list yet"""
    def __init__(self, src, dst):
        self.src, self.dst = src, list(dst); self.old = len(self.dst); self.missing = None
    def number(self, i):
        if i == 0xffffffff: return i
        if i >= len(self.src): raise Unsupported("reverb file number out of range")
        s, fl = self.src[i]
        if not s: raise Unsupported("reverb file has no path")
        for j, (x, _) in enumerate(self.dst):
            if key(x) == key(s): return j
        self.dst.append((s, fl)); return len(self.dst) - 1
    def rack(self, rk):
        out = bytearray(rk)
        for o in conv_spots(rk): struct.pack_into("<I", out, o, self.number(struct.unpack_from("<I", rk, o)[0]))
        return bytes(out)

def rebuild(b, st, base, kids, priv=None, pub=None):
    p, q = st[1], st[2]
    priv = b[p[0]:p[0] + p[1]] if priv is None else priv; pub = b[q[0]:q[0] + q[1]] if pub is None else pub
    return b[base:base + 3] + struct.pack("<I", len(priv)) + priv + struct.pack("<I", len(pub)) + pub + struct.pack("<I", len(kids)) + kids

def merge(prog, table, sn, home=None):
    """home(path segments) makes a snapshot's own relative path absolute, or raises Unsupported"""
    d = snapshot(sn[0x4f]); st = structured(prog, 0, len(prog))
    src = others(sn[0x4b])[0] if 0x4b in sn else []
    dst, spot = others(table); fl = Files(src, dst)
    # snapshot numbers count only its own reverb/picture list
    out = b""; racks = 0; buses = 0; scr = 0
    new_racks = [d["insert"], d["send"], d["main"]]
    for a, o, n in st[3]:
        c = prog[o:o + n]
        if a == 0x3a:
            x = new_racks[racks] if racks < 3 else None; racks += 1
            if x is not None: c = fl.rack(x)
        elif a == 0x45: c = d["buses"][buses]; buses += 1
        elif a == 0x06:
            v = d["scripts"][scr]; scr += 1; q = values_at(c)
            if q is None:
                if v != b"\0\0\0\0": raise Unsupported("script slot differs from the instrument")
            else: c = c[:q] + v
        elif a == 0x33:
            cnt, = struct.unpack_from("<I", c)
            if cnt != len(d["groups"]): raise Unsupported("snapshot has %d groups, the instrument %d" % (len(d["groups"]), cnt))
            g = c[:4]; p = 4
            for s in d["groups"]:
                r = R(c, p); r.take(3); r.take(r.u32()); r.take(r.u32()); r.take(r.u32()); e = r.p
                gs = structured(c, p, e - p); priv = c[gs[1][0]:sum(gs[1])]; pub = c[gs[2][0]:sum(gs[2])]
                be, _, _, _, suf = split_priv(priv)
                priv = be + fl.rack(s["rack"]) + s["tail"][:1] + s["post"] + suf
                nl, = struct.unpack_from("<I", pub); q = 4 + 2 * nl
                if s["tune"] < -20 or s["tune"] > 20: raise Unsupported("group tuning out of range")
                pub = (pub[:q] + struct.pack("<fff", s["vol"], s["pan"], 2 ** s["tune"]) + s["flags"][:8] + pub[q + 20:q + 32] + s["flags"][8:12] + pub[q + 36:])
                kids = b"".join(ch(i, s["mods"] if i == 0x3b else s["ext"] if i == 0x3c else c[u:u + w]) for i, u, w in gs[3])
                g += rebuild(c, gs, p, kids, priv, pub); p = e
            if p != len(c): raise Unsupported("group list of the instrument not understood")
            c = g
        out += ch(a, c)
    if racks < 2 or buses != 16 or scr != 5: raise Unsupported("instrument layout not understood")
    new = rebuild(prog, st, 0, out)
    if structured(new, 0, len(new)) is None: raise Unsupported("merged instrument not readable")
    if len(fl.dst) > fl.old:
        if spot is None: raise Unsupported("reverb file not in the instrument's list")
        add = [(home(p) if home else p, f) for p, f in fl.dst[fl.old:]]
        a, b, e = spot
        table = (table[:a] + struct.pack("<I", len(fl.dst)) + table[a + 4:b] + b"".join(write_path(p) for p, _ in add) +
                 table[b:e] + b"".join(struct.pack("<H", f) for _, f in add) + table[e:])
    return new, table
