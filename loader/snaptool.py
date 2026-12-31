"""Snapshots: put a readable .nksn's settings into its readable instrument. Nothing is written.
A reverb file the snapshot brings along must exist: on disk, in Kontakt's own content, or by exact name (case ignored)
in the directory of the library's own resource file. Otherwise the snapshot is refused."""
import functools, mmap, os, struct
from fntable import text
from make_preset import Unsupported, absolute, folder_of, file_of
from snapmerge import merge, snap_chunks


@functools.lru_cache(4)
def _names(nkr):
    with open(nkr, "rb") as f:
        return bytes(mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)).lower()


@functools.lru_cache(None)
def _nkrs(nki):
    d = os.path.dirname(nki)
    for _ in range(3):
        out = [os.path.join(d, f) for f in os.listdir(d) if f.lower().endswith(".nkr")]
        if out or len(d.split("\\")) <= 4:
            return out
        d = os.path.dirname(d)
    return []


def locate(s, snap, nki):
    if s[0][0] == 6:
        return s
    for base in (snap, nki):
        try:
            a = s if s[0][0] == 1 else absolute(s, folder_of(base))
        except Unsupported:
            continue
        if not any(k == 8 for k, _ in a) and os.path.exists(file_of(a)):
            return a
    nm = s[-1][1]
    if [x.lower() for _, x in s[-3:-1]] == ["resources", "ir_samples"]:
        for q in _nkrs(nki):
            loose = os.path.join(os.path.dirname(q), "Resources", "ir_samples", nm)
            if os.path.exists(loose):
                return folder_of(loose) + [(4, nm)]
            if b"\x02\0" + (nm.lower() + "\0").encode("utf-16le") in _names(q):
                return folder_of(q) + [(8, os.path.basename(q)), (2, "Resources"), (2, "ir_samples"), (4, nm)]
    raise Unsupported("the snapshot's reverb file isn't in the library: " + nm)


def merged(snap, nki, program, table):
    try:
        return merge(program, table, snap_chunks(snap), lambda s: locate(s, snap, nki))
    except Unsupported:
        raise
    except Exception as e:  # any layout surprise means: refuse
        raise Unsupported("snapshot not understood: %s" % e)
