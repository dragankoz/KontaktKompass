"""Looks sounds up in KontaktKompass's index (read-only)."""
import collections
import os
import pathlib
import sqlite3

Sound = collections.namedtuple("Sound", "path type name library instrument")


def _rows(index, sql, *args):
    if not os.path.exists(index):
        raise ValueError("no index at %s; build it first, or set \"index\" in settings.json" % index)
    db = sqlite3.connect(pathlib.Path(os.path.abspath(index)).as_uri() + "?mode=ro", uri=True, timeout=5)
    try:
        return db.execute(sql, args).fetchall()
    except sqlite3.Error as e:
        raise ValueError("can't read the index %s: %s" % (index, e))
    finally:
        db.close()


def sound(index, path):
    """the .nki or .nksn with that path, or None; instrument is set for snapshots whose instrument is known"""
    r = _rows(index, "select s.path, s.type, s.name, l.name, s.instrument from sounds s join libraries l on l.id = s.library_id "
                     "where s.path = ? collate nocase", os.path.abspath(path))
    r = [Sound(*x) for x in r if os.path.splitext(x[0])[1].lower() in (".nki", ".nksn")]
    return r[0] if r else None


def roots(index):
    """the folders that were indexed; samples elsewhere are not looked at"""
    return tuple(os.path.normpath(r).lower().rstrip("\\/") + os.sep for r, in _rows(index, "select distinct root from libraries") if r)
