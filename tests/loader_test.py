"""Tests the loader with made-up files, a stand-in for LiveBridge and one for Kontakt. Loads nothing.

    python tests/loader_test.py
"""
import json, os, shutil, sqlite3, struct, subprocess, sys, tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "loader"))
import fntable, index, load_sound as ls, make_preset as mp, nicontainer as nc, settings

u32 = lambda *n: struct.pack(f"<{len(n)}I", *n)


def item(frames, children=()):
    it = nc.Item()
    it.one, it.flags, it.uuid, it.cver, it.tail = 1, 0, bytes(16), 1, b""
    it.frames = [[t, 1, p, b"DSIN"] for t, p in frames] + [[1, 1, b"", b"DSIN"]]
    it.children = [[i, b"DSIN", 1, c] for i, c in enumerate(children)]
    return it


def thing(kids, private=b"private", public=b"public"):
    return b"\x01\x01\x00" + u32(len(private)) + private + u32(len(public)) + public + u32(len(kids)) + kids


def patch(body, protected=False):
    """an item with a compressed patch block, and the header flag that says whether it is protected"""
    d = nc.build_item(item([(109, bytes(12) + u32(len(body), 0) + body)]))
    z = nc.lz_pack(d)
    return item([(115, bytes(4) + b"\x01" + u32(len(d), len(z)) + z)], [item([(116, bytes(4) + bytes([protected]))])])


def nki(program, files, protected=False):
    t = struct.pack("<HI", 3, len(files)) + bytes(8) + b"".join(
        fntable.write_path(f) + bytes(28 if i < len(files) - 1 else 20) for i, f in enumerate(files))
    return nc.build_item(patch(nc.ch(0x28, program) + nc.ch(0x4B, t), protected))


def template(program):
    slot = bytes(8) + nc.ch(0x29, thing(nc.ch(0x36, u32(7) + program)))
    body = nc.ch(0x03, thing(nc.ch(0x37, slot))) + nc.ch(0x4B, struct.pack("<HI", 3, 0) + bytes(8))
    outer = item([(115, bytes(5) + nc.build_item(patch(body)))])
    state, info = nc.build_item(item([(5, b"")], [outer])), b"<info/>"
    off = 48 + len(state) + len(info)
    return (b"VST3" + bytes(36) + struct.pack("<q", off) + state + info + b"List" + u32(2)
            + struct.pack("<4sqq", b"Comp", 48, len(state)) + struct.pack("<4sqq", b"Info", 48 + len(state), len(info)))


class Live:
    """answers like LiveBridge; what Kontakt's default multi was when the plug-in was made is kept in 'opened'"""
    def __init__(self, fail=None, playing=False):
        self.fail, self.playing, self.opened, self.tracks, self.searches = fail, playing, None, 0, 0

    def request(self, cmd, args, timeout):
        if cmd == "record.status":
            return dict(is_playing=self.playing, record_mode=False, session_record=False)
        if cmd == "system.dialog":
            return dict(open=False)
        if cmd == "browser.search":                           # a new preset shows up only after a while
            self.searches += 1
            assert args["refresh"] and self.tracks == 0
            return dict(results=[dict(name="Sound KG1.vstpreset", uri="x")] if self.searches == 3 else [])
        if cmd == "tracks.create":
            self.tracks += 1
            return dict(index=self.tracks)
        if cmd == "browser.load":
            self.opened = Path(ls.Paths.default).read_bytes()
            if self.fail:
                self.fail()
            return dict(inserted=[dict(name="Kontakt 8")])
        if cmd == "plugins.parameters":
            return dict(parameters=[dict(name="Attack")])
        raise AssertionError(cmd)


def stops(f, text):
    try:
        f()
    except (ls.Stop, nc.Unsupported) as e:
        assert text in str(e), e
    else:
        raise AssertionError("did not stop: " + text)


tmp = Path(tempfile.mkdtemp(prefix="kontakt kömpass ")).resolve()
try:
    # Settings: the usual places, and a portable Kontakt.
    exe = tmp / "portable" / "Kontakt 8" / "x64" / "Kontakt 8.exe"
    s = settings.Settings({"kontakt": str(exe)}, local=str(tmp / "local"))
    assert s.default_multi == str(tmp / "local" / "Native Instruments" / "Kontakt 8" / "default" / "kontakt_def.nkm")
    default = tmp / "portable" / "UserData" / "Kontakt 8" / "default" / "kontakt_def.nkm"
    default.parent.mkdir(parents=True)
    cfg = settings.Settings({"kontakt": str(exe), "index": str(tmp / "index.db"), "presets": str(tmp / "presets"),
                             "template": str(tmp / "t.vstpreset")}, local=str(tmp / "local"))
    assert cfg.default_multi == str(default)
    try:
        settings.Settings({"kontact": "x"})
        raise AssertionError("a misspelled setting was accepted")
    except ValueError:
        pass

    # Compression, and the file table.
    for d in (b"abc", b"x" * 5000, bytes(range(256)) * 40, os.urandom(3000) * 2):
        assert nc.lz_unpack(nc.lz_pack(d), len(d))[0] == d
    folder = fntable.folder_of(r"Q:\Lib\Instruments\A.nki")
    assert folder == [(1, "Q"), (2, "Lib"), (2, "Instruments")]
    up = [(3, ""), (2, "Samples"), (4, "a.wav")]
    assert fntable.file_of(fntable.absolute(up, folder)) == r"Q:\Lib\Samples\a.wav"
    stops(lambda: fntable.absolute([(3, "")] * 4 + [(4, "a.wav")], folder), "above the drive")

    # A preset from a readable instrument; none from a protected one.
    lib = tmp / "kontakt" / "Lib"
    (lib / "Samples").mkdir(parents=True)
    (lib / "Samples" / "a.wav").touch()
    program = thing(nc.ch(0x06, b"script" * 50))
    a, p, snap = lib / "A.nki", lib / "P.nki", lib / "S.nksn"
    a.write_bytes(nki(program, [[(2, "Samples"), (4, "a.wav")]]))
    p.write_bytes(nki(program, [[(2, "Samples"), (4, "a.wav")]], protected=True))
    snap.write_bytes(b"")
    Path(cfg.template).write_bytes(template(thing(b"", b"old")))
    with sqlite3.connect(cfg.index) as db:
        db.executescript("create table libraries(id integer primary key, name text, root text); create table sounds(library_id, path, type, name, instrument)")
        db.execute("insert into libraries values(1, 'Lib: One', ?)", (str(tmp / "kontakt"),))
        db.executemany("insert into sounds values(1, ?, ?, ?, ?)", [(str(a), "nki", "A", None), (str(p), "nki", "P", None), (str(snap), "nksn", "S", str(p))])
    db.close()
    assert index.sound(cfg.index, str(snap)).instrument == str(p) and index.sound(cfg.index, str(lib / "no.nki")) is None
    assert index.roots(cfg.index) == (str(tmp / "kontakt").lower() + os.sep,)
    if os.name != "nt":      # a drive for the made-up library, where there are none
        mp.folder_of = lambda path: fntable.folder_of("Q:" + path.replace("/", "\\"))
        mp.file_of = lambda segs: fntable.file_of(segs)[2:].replace("\\", "/")
        mp.on_disk = lambda path: os.path.exists(path)
    out, paths = mp.make(str(a), cfg.template)
    assert len(paths) == 1 and paths[0][0][0] == 1 and paths[0][-1] == (4, "a.wav")
    if os.name == "nt":
        made, code, reused = mp.preset_for(index.sound(cfg.index, str(a)), cfg)
        assert not reused and Path(made).read_bytes() == out and code in made
        assert mp.preset_for(index.sound(cfg.index, str(a)), cfg)[2]
        (lib / "Samples" / "a.wav").unlink()
        mp._dirs.clear()
        stops(lambda: mp.preset_for(index.sound(cfg.index, str(a)), cfg), "not in the library folders")
    stops(lambda: mp.preset_for(index.sound(cfg.index, str(p)), cfg), "encrypted")
    stops(lambda: mp.preset_for(index.sound(cfg.index, str(snap)), cfg), "its instrument")

    # The swap of the default multi.
    ls.use(cfg)
    original, sound = b"the user's own default", nki(program, [], protected=True)
    default.write_bytes(original)
    kontakt = lambda data: lambda nki, snapshot, multi: Path(multi).write_bytes(data)
    ls.Paths.kontakt = str(tmp / "Kontakt 7.exe")
    stops(lambda: ls.export(str(p), None, ls.Paths.multi), "only with Kontakt 8")
    ls.use(cfg)
    ls.export = kontakt(sound)
    clean = lambda: default.read_bytes() == original and not os.path.exists(ls.Paths.pending) and not os.path.exists(ls.Paths.multi)
    live = Live()
    ls.by_script(live, str(p), str(p), "P")
    assert live.opened == sound and clean()

    def fail():
        raise ls.Stop("Live failed")
    stops(lambda: ls.by_script(Live(fail), str(p), str(p), "P"), "Live failed")
    assert clean()
    stops(lambda: ls.by_script(Live(playing=True), str(p), str(p), "P"), "playing")
    assert clean()
    ls.export = kontakt(nki(program, []))                     # a protected sound must stay marked as protected
    live = Live()
    stops(lambda: ls.by_script(live, str(p), str(p), "P"), "isn't marked")
    assert live.opened is None and clean()
    ls.export = kontakt(sound)
    ls.by_script(Live(lambda: default.write_bytes(b"new default")), str(p), str(p), "P")     # the user saves a new default meanwhile
    assert default.read_bytes() == b"new default" and not os.path.exists(ls.Paths.pending)

    ls.preset_for, ls.time.sleep = lambda sound, cfg: (os.path.join("x", "Sound KG1.vstpreset"), "KG1", False), lambda s: None
    live = Live()
    assert ls.by_preset(live, None, "Sound", cfg) == 1 and live.searches == 3

    # An interrupted run is put right by the next one, but never from a damaged backup.
    def interrupted():
        Path(ls.Paths.original).write_bytes(original)
        default.write_bytes(sound)
        Path(ls.Paths.pending).write_text(json.dumps({"original": ls.sha(ls.Paths.original), "swapped": ls.sha(default)}))
    interrupted()
    assert ls.restore() and clean() and not ls.restore()
    interrupted()
    Path(ls.Paths.original).write_bytes(b"damaged")
    stops(ls.restore, "damaged")
    assert default.read_bytes() == sound

    # What the installed program calls.
    interrupted()
    if os.name == "nt":
        given = tmp / "given.json"
        given.write_text(json.dumps(dict(default_multi=cfg.default_multi, work=cfg.work, kontakt=str(tmp / "Kontakt 8.exe"), livebridge=str(tmp / "nowhere"))))
        call = lambda what: subprocess.run([sys.executable, ls.__file__, "--settings", str(given), what], capture_output=True, encoding="utf-8")
        r = call("--restore")
        assert r.returncode == 0 and "was put back" in r.stdout and clean(), (r.stdout, r.stderr)
        assert "nothing to put back" in call("--restore").stdout
        r = call("--check")
        assert r.returncode == 1 and "MISSING  Kontakt 8" in r.stdout and "ok       Kontakt's default multi" in r.stdout and "MISSING  LiveBridge" in r.stdout, r.stdout + r.stderr
    print("all checks passed")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
