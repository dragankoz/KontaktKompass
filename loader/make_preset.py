"""Make a Kontakt 8 .vstpreset from an unencrypted .nki. Reads the .nki, never writes near it.

The user's own saved preset is the shell (an empty-ish multi with one instrument); its instrument data and
file-name table are replaced by those of the .nki, with the table's relative paths made absolute.
Encrypted or unknown formats raise Unsupported: they are not decoded or worked around.
"""
import hashlib
import os
import re
import shutil
import sqlite3
import struct
import sys
import time

from nicontainer import build_item, load, lz_pack, lz_unpack, parse_item, preset_state
from inner import chunks, find
from ktree import structured
from fntable import read_path, text, write_path

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = ""


class Unsupported(Exception):
    pass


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


def ch(i, data):
    return struct.pack("<HI", i, len(data)) + data


def with_children(b, st, start, kids):
    """structured object rebuilt with new children bytes"""
    priv, pub = b[st[1][0]:sum(st[1])], b[st[2][0]:sum(st[2])]
    return (b[start:start + 3] + struct.pack("<I", len(priv)) + priv + struct.pack("<I", len(pub)) + pub +
            struct.pack("<I", len(kids)) + kids)


def read_old(raw):
    """Kontakt 4.2 to 5.0 file (header version 0x110): plain FastLZ with an instrument and the older file list, no container"""
    if raw[:4] != b"\x12\x90\xa8\x7f" or raw[8:10] != b"\x10\x01":
        raise Unsupported("older Kontakt file format")
    z, = struct.unpack_from("<I", raw, 4)
    size, = struct.unpack_from("<I", raw, 186)
    try:
        d, used = lz_unpack(raw[222:222 + z], size)
    except (ValueError, IndexError):
        raise Unsupported("older Kontakt file format, data not readable")
    cs = chunks(d, 0, len(d)) if len(d) == size and used == z else None
    if cs is None or [c[0] for c in cs] != [0x28, 0x3d]:
        raise Unsupported("older Kontakt file format, unknown layout")
    prog, t = (d[o:o + n] for _, o, n in cs)
    # list: u32 n, container files; u32 n, samples; u64 time each; u32 n, other files; u32 flag each
    p, parts = 0, []
    for k in range(3):
        n, = struct.unpack_from("<I", t, p)
        p, a = p + 4, p + 4
        for _ in range(n):
            segs, p = read_path(t, p)
            if k == 1 and any(x == 8 for x, _ in segs):
                raise Unsupported("older file list with samples in a container")
        parts.append((n, t[a:p]))
        if k == 1:
            times = t[p:p + 8 * n]
            p += 8 * n
    flags = struct.unpack_from("<%dI" % n, t, p)
    if p + 4 * n != len(t) or len(parts[0][1]) == 0 and parts[0][0] or parts[0][0] > 1:
        raise Unsupported("older file list not understood")
    first = parts[0][1] or struct.pack("<I", 0)
    table = (struct.pack("<HI", 2, 2) + first + struct.pack("<I", 0) + struct.pack("<I", parts[1][0]) + parts[1][1] + times +
             bytes(4 * parts[1][0]) + struct.pack("<I", n) + parts[2][1] + struct.pack("<%dH" % n, *flags))
    if structured(prog, 0, len(prog)) is None:
        raise Unsupported("instrument chunk not readable")
    return prog, table


def read_nki(path):
    raw = load(path)
    if raw[12:16] != b"hsin":
        return read_old(raw)
    d, _ = unpack(parse_item(raw)[0])
    body = body_of(d)[2]
    cs = chunks(body, 0, len(body))
    if cs is None:
        raise Unsupported("unknown patch layout")
    prog = [c for c in cs if c[0] == 0x28]
    tab = [c for c in cs if c[0] == 0x4b]
    if len(prog) != 1 or len(tab) != 1:
        raise Unsupported("chunks " + ",".join(hex(c[0]) for c in cs))
    program = body[prog[0][1]:prog[0][1] + prog[0][2]]
    if structured(program, 0, len(program)) is None:
        raise Unsupported("instrument chunk not readable")
    return program, body[tab[0][1]:tab[0][1] + tab[0][2]]


def folder_of(nki):
    drive, rest = os.path.splitdrive(os.path.dirname(os.path.abspath(nki)))
    return [(1, drive[0])] + [(2, x) for x in rest.split("\\") if x]


def make(nki, template=TEMPLATE, snap=None):
    """snap: a snapshot of this instrument; its settings are put into the instrument first"""
    program, table = read_nki(nki)
    if snap:
        import snaptool
        program, table = snaptool.merged(snap, nki, program, table)
    table, paths = fix_table(table, folder_of(nki))

    raw = open(template, "rb").read()
    root = parse_item(preset_state(raw)[b"Comp"])[0]
    outer = next(f for f in root.children[0][3].frames if f[0] == 115)
    emb = parse_item(outer[2], 5)[0]
    d, comp = unpack(emb)
    item, f109, body = body_of(d)
    new = b""
    for i, o, s in chunks(body, 0, len(body)):
        data = body[o:o + s]
        if i == 0x4b:
            data = table
        elif i == 0x03:
            bank, kids = structured(body, o, s), b""
            for i2, o2, s2 in bank[3]:
                c = body[o2:o2 + s2]
                if i2 == 0x37:  # u32 slot mask, u32, chunk 0x29 (slot box) holding chunk 0x36 (u32, instrument)
                    st = structured(c, 14, s2 - 14)
                    k = b"".join(ch(a, c[p:p + 4] + program if a == 0x36 else c[p:p + n]) for a, p, n in st[3])
                    c = c[:8] + ch(0x29, with_children(c, st, 14, k))
                kids += ch(i2, c)
            data = with_children(body, bank, o, kids)
        new += ch(i, data)
    p = f109[2]
    f109[2] = p[:12] + struct.pack("<I", len(new)) + p[16:20] + new + p[20 + len(body):]
    d = build_item(item)
    z = lz_pack(d)
    comp[2] = comp[2][:5] + struct.pack("<II", len(d), len(z)) + z
    outer[2] = outer[2][:5] + build_item(emb)
    state = build_item(root)

    info = preset_state(raw)[b"Info"]
    off = 48 + len(state) + len(info)
    out = raw[:40] + struct.pack("<q", off) + state + info + b"List" + struct.pack("<I", 3)
    for k, o, s in ((b"Comp", 48, len(state)), (b"Cont", 48 + len(state), 0), (b"Info", 48 + len(state), len(info))):
        out += struct.pack("<4sqq", k, o, s)
    check(out, program, table)
    return out, paths


def check(preset, program, table):
    """re-read the finished file from scratch"""
    root = parse_item(preset_state(preset)[b"Comp"])[0]
    body = body_of(unpack(root)[0])[2]
    cs = {c[0]: c for c in chunks(body, 0, len(body))}
    assert body[cs[0x4b][1]:cs[0x4b][1] + cs[0x4b][2]] == table
    bank = structured(body, cs[3][1], cs[3][2])
    o, s = next((o, s) for i, o, s in bank[3] if i == 0x37)
    st = structured(body, o + 14, s - 14)
    o, s = next((o, s) for i, o, s in st[3] if i == 0x36)
    assert body[o + 4:o + s] == program


ROOTS = ()
OUT = ""
INDEX = ""
_dirs = {}


def on_disk(p):
    """does the file exist (samples may have been compressed to .ncw since); folder listings are cached"""
    d, n = os.path.split(p)
    if d not in _dirs:
        try:
            _dirs[d] = {x.lower() for x in os.listdir("\\\\?\\" + d)}
        except OSError:
            _dirs[d] = set()
    n = n.lower()
    stem = os.path.splitext(n)[0]
    return n in _dirs[d] or any(stem + e in _dirs[d] for e in (".ncw", ".wav", ".aif", ".aiff"))


def file_of(segs):
    """the file (or the container holding it) that a path needs"""
    p = segs[0][1] + ":\\"
    for k, t in segs[1:]:
        p = os.path.join(p, t)
        if k == 8:
            break
    return os.path.normpath(p)


def missing(paths):
    """(files not on disk, files outside the library folders, which are not looked at)"""
    need = {file_of(s) for s in paths if len(s) > 1 and s[0][0] != 6 and s[-1][0] in (4, 8)}  # folder-only entries are not samples
    outside = sorted(p for p in need if not (p.lower() + "\\").startswith(ROOTS))
    out = set(outside)
    return sorted(p for p in need if p not in out and not on_disk(p)), outside


def convertible(nki):
    """(status, reason, details); status "ok" means make() should work and every sample file is there"""
    d = {}
    try:
        raw = load(nki)
    except OSError as e:
        return "unreadable_file", "the file can't be opened: %s" % e.strerror, d
    try:
        old = raw[12:16] != b"hsin"
        try:
            root = None if old else parse_item(raw)[0]
        except (ValueError, struct.error):
            return "unknown_layout", "unknown container layout", d
        flags = [] if old else [f[2] for _, f in find(root, 116)]
        if any(len(x) == 5 and x[4] == 1 for x in flags):  # the file's own "encrypted" flag
            return "protected", "marked as encrypted in the file's header", d
        try:
            table = read_nki(nki)[1]
        except Unsupported as e:
            return "older_format" if old else "unknown_layout", str(e), d
        d["table"] = struct.unpack_from("<H", table)[0]
        folder = os.path.splitdrive(os.path.dirname(os.path.abspath(nki)))
        folder = [(1, folder[0][0])] + [(2, x) for x in folder[1].split("\\") if x]
        try:
            paths = fix_table(table, folder)[1]
        except (Unsupported, ValueError, struct.error, IndexError) as e:
            return "unknown_file_list", "file list not understood: %s" % e, d
        gone, outside = missing(paths)
        d.update(files=len(paths), missing=len(gone), outside=len(outside), example=(gone + outside + [None])[0])
        if gone or outside:
            return "missing_samples", "%d of %d files not in the library folders, e.g. %s" % (
                len(gone) + len(outside), len(paths), d["example"]), d
        return "ok", "", d
    except (ValueError, struct.error, IndexError, KeyError, UnicodeDecodeError, StopIteration) as e:
        return "unknown_layout", "%s: %s" % (type(e).__name__, e), d


def preset_for(sound):
    """(preset path, search text, reused); raises Unsupported with the reason"""
    db = sqlite3.connect("file:%s?mode=ro" % INDEX.replace("\\", "/"), uri=True)
    row = db.execute("select path, library, name, type from sounds where type in ('nki','nksn') and path=? collate nocase",
                     (os.path.abspath(sound),)).fetchone()
    db.close()
    if not row:
        raise Unsupported("not an .nki or .nksn in the index")
    path, library, name, kind = row
    snap = kind == "nksn"
    parent = None
    if snap:
        from parents import parent_of
        parent = parent_of(path)
    if snap and not parent:
        raise Unsupported("the snapshot's instrument isn't in the index")
    nki = parent if snap else path
    for p in {path, nki}:
        if not os.path.exists(p):
            raise Unsupported("no longer on disk: " + p)
    status, why, _ = convertible(nki)  # also on reuse: samples may have moved
    if status != "ok":
        raise Unsupported(("its instrument: " if snap else "") + why)
    # the code is unique to this file and version, so equal names in other libraries never collide
    key = "2"  # version of this tool's output
    for p in ([path, nki] if snap else [path]):
        st = os.stat(p)
        key += "|%s|%d|%d" % (p.lower(), st.st_size, st.st_mtime_ns)
    code = "KG" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]
    label = os.path.splitext(name)[0] + (" - " + os.path.splitext(os.path.basename(nki))[0] if snap else "")
    title = re.sub(r'[<>:"/\\|?*%#\x00-\x1f]', " ", "%s - %s" % (label, library))
    out = os.path.join(OUT, "%s %s.vstpreset" % (" ".join(title.split())[:110].strip(), code))
    if os.path.exists(out):
        return out, code, True
    data, _ = make(nki, snap=path if snap else None)
    os.makedirs(OUT, exist_ok=True)
    tmp = os.path.join(HERE, code + ".tmp")
    open(tmp, "wb").write(data)
    shutil.move(tmp, out)
    return out, code, False


if __name__ == "__main__":
    from make_preset import Unsupported, preset_for  # one copy of the module, shared with snaptool
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) != 2:
        sys.exit('usage: python -B make_preset.py "<full path of an .nki or .nksn in the index>"')
    t = time.time()
    try:
        out, code, reused = preset_for(sys.argv[1])
    except (Unsupported, ValueError, struct.error, IndexError, AssertionError, OSError) as e:
        print("CAN'T:", e or type(e).__name__)
        sys.exit(1)
    print("OK (%s, %.1f s)" % ("already there" if reused else "made", time.time() - t))
    print("preset:", out)
    print("search:", code)
