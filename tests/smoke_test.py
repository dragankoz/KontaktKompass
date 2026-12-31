"""Builds made-up Kontakt libraries, indexes them and searches them through the MCP server.

    python tests/smoke_test.py PROGRAM        (the built KontaktKompass, or KontaktKompass.exe)
"""
import json, os, shutil, sqlite3, struct, subprocess, sys, tempfile, zlib
from pathlib import Path

PROGRAM = os.path.abspath(sys.argv[1])
u32 = lambda *n: struct.pack(f"<{len(n)}I", *n)
text = lambda s: u32(len(s)) + s.encode("utf-16-le")
texts = lambda l: u32(len(l)) + b"".join(map(text, l))


def ni_file(author="", vendor="", tags=(), gap=0):
    """The layout described in NiFile.cs."""
    info = (b"DSIN" + u32(1, 1, 1, 1, 2, 1, 0) + text("name") + text(author) + text(vendor) + text("") + u32(0) + b"\xff" * 8
            + u32(0, 0, 0, 0, 1, 1) + texts(["Library", "Snapshots", "Folder"]) + texts(list(tags)) + u32(0, 0))
    inner = u32(1) + b"hsin" + bytes(40) + info
    block = b"DSIN" + u32(0x6C) + struct.pack("<Q", 16 + len(inner)) + inner
    body = u32(1) + b"hsin" + bytes(200 + gap) + block + b"rest" * 50
    return struct.pack("<Q", 8 + len(body)) + body


def fast_lz(data):
    """Literals, and one long and one near repeat, to test both kinds of copies."""
    out, first = b"", True
    def literals(d):
        nonlocal out, first
        for i in range(0, len(d), 32):
            part = d[i:i + 32]
            out += bytes([len(part) - 1 | (0x20 if first else 0)]) + part
            first = False
    literals(data[:40])
    at = 40
    while at < len(data):
        n = 0
        while at + n < len(data) and data[at + n] == data[at + n - 1] and n < 600: n += 1
        if n >= 9:                                                    # copy from 1 back, length with extension bytes
            rest = n - 9
            out += bytes([7 << 5]) + b"\xff" * (rest // 255) + bytes([rest % 255, 0])
            at += n
            continue
        end = at + 1
        while end < len(data) and end - at < 32 and data[end:end + 9] != data[end:end + 1] * 9: end += 1
        literals(data[at:end])
        at = end
    return out


chunk = lambda id, d: struct.pack("<HI", id, len(d)) + d
block = lambda d: u32(len(d)) + d
thing = lambda public, children=b"": b"\x01" + struct.pack("<H", 1) + block(b"private") + block(public) + block(children)


def instrument(groups, samples, version=3, old=False, encrypted=False):
    """The layout described in Inside.cs."""
    parts = lambda f: u32(4) + b"\x01" + text("D") + b"\x02" + text("Samples") + b"\x03" + b"\x04" + text(f)
    if version == 3:
        files = u32(len(samples)) + b"".join(bytes(8) + parts(f) + bytes(20) for f in samples)
    else:
        files = u32(1) + parts("res.nkr") + u32(len(samples)) + b"".join(map(parts, samples))
    program = chunk(0x28, thing(text("Program"), chunk(0x06, b"script") + chunk(0x33, u32(len(groups)) + b"".join(thing(text(g) + b"more") for g in groups))))
    if old:
        packed = fast_lz(program + chunk(0x3D, files))
        return b"\x12\x90\xa8\x7f" + u32(len(packed)) + struct.pack("<H", 0x110) + bytes(212) + packed
    stream = program + chunk(0x4B, struct.pack("<H", version) + files)
    inner = u32(1) + b"hsin" + bytes(900) + b"DSIN" + u32(0x6D, 1) + b"xx" + b"DSIN" + u32(1) + bytes(20) + u32(len(stream), 0) + stream
    inner = struct.pack("<Q", 8 + len(inner)) + inner
    packed = fast_lz(inner)
    if encrypted:
        packed = bytes(x ^ 0xA5 for x in packed)
    return ni_file() + b"DSIN" + u32(0x73) + bytes(12) + b"DSIN" + u32(1) + bytes(12) + b"\x01" + u32(len(inner), len(packed)) + packed


def put(path, data=b""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return str(path)


def run(*args, code=0):
    p = subprocess.run([PROGRAM, *map(str, args)], capture_output=True, encoding="utf-8")
    assert p.returncode == code, (args, p.returncode, p.stdout, p.stderr)
    return p.stdout + p.stderr


class Server:
    def __init__(self, db):
        self.p = subprocess.Popen([PROGRAM, "serve", "--db", str(db)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.n = 0
        self.info = self.ask("initialize", protocolVersion="2025-06-18", capabilities={}, clientInfo={"name": "test", "version": "1"})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def send(self, m):
        self.p.stdin.write(json.dumps(m).encode() + b"\n")
        self.p.stdin.flush()

    def ask(self, method, **params):
        self.n += 1
        self.send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        while True:
            m = json.loads(self.p.stdout.readline())
            if m.get("id") == self.n:
                return m["result"]

    def __call__(self, tool, fails=False, **args):
        r = self.ask("tools/call", name=tool, arguments=args)
        assert bool(r.get("isError")) == fails, r
        return r["content"][0]["text"] if fails else json.loads(r["content"][0]["text"])

    def names(self, **args):
        return [s["name"] for s in self("search_sounds", **args)["results"]]


tmp = Path(tempfile.mkdtemp(prefix="kontakt kömpass ")).resolve()
try:
    a, b, db = tmp / "one" / "kontakt", tmp / "two" / "kontakt", tmp / "kontakt-kompass.db"
    keys = a / "Test Keys"
    piano = put(keys / "Instruments" / "Quiet Piano.nki", ni_file("Ann", "Test Maker", ["Kontakt", "Piano/Keys", r"\:Piano\:Upright", r"\.Dark"]))
    snap = put(keys / "Snapshots" / "Quiet Piano" / "Night" / "Falling Leaves.nksn", ni_file("", "Naitve Instruments", ["Synth Pad", r"\.Evolving", "Sample-based"], gap=9000))
    preview = put(keys / "Snapshots" / "Quiet Piano" / "Night" / ".previews" / "Falling Leaves.nksn.ogg")
    put(keys / "test.nicnt", bytes(256) + b"<ProductHints><Product><Name>Test Keys &amp; Co</Name><RegKey>SECRET</RegKey><Company>Test Company</Company></Product></ProductHints>")
    put(a / "Old Drums" / "BigKit [120].nki", b"\x12\x90\xa8\x7f" + bytes(100))
    put(a / "Old Drums" / "Loops" / "Evil Groove Am 92bpm.nki", b"")
    put(a / "Old Drums" / "readme.txt")
    for i in range(6):
        put(b / "Pads" / f"Warm Pad {i}.nksn", ni_file(tags=["Synth Pad", r"\.Evolving"]))
    put(b / "Pads" / "Broken.nksn", ni_file(tags=["Bass"])[:430])
    put(b / "Pads" / "Set.nkm", ni_file())

    put(b / "Extra" / "Mono One.nki", ni_file(tags=["Bass", "Analog Bass", "Processed"]))
    put(b / "Extra" / "Warm Glow.nki", ni_file(tags=["Synth Pad", "Analog", "Bass"] + [f"Other {i}" for i in range(25)]))
    put(b / "Extra" / "Section Legato.nki", ni_file(tags=["Strings"]))
    put(b / "Single" / "Only.nki", ni_file(tags=["Flute"]))
    put(b / "Single" / "User" / "Loose One.nksn", ni_file())

    put(b / "Extra" / "Riff Box.nki", ni_file())
    put(b / "Extra" / "RIFF BOX Snapshots" / "01 Dry" / "Nylon One.nksn", ni_file())
    put(b / "Extra" / "Guitars" / "Arpeggio.nki", ni_file(tags=["Guitar"]))

    boom = [f"KZ - Ruined Boom {i} V {v}.ncw" for i in range(1, 9) for v in (1, 2)]
    put(b / "By Hand" / "01. Menu One.nki", instrument(["Ruined Boom 1", "Ruined Boom 2", "Group 3"], boom + ["Tiny Zap C#3.wav"]))
    put(b / "By Hand" / "02. Menu Two.nki", instrument(["Glass Shard"], ["Glass Shard 01.wav"], version=2))
    put(b / "By Hand" / "03. Menu Three.nki", instrument(["Rusty Gate"], ["Rusty Gate.aif"], old=True))
    put(b / "By Hand" / "04. Menu Four.nki", instrument(["Secret Thing"], ["Secret Thing.wav"], encrypted=True))
    put(b / "By Hand" / "Tempo Menu.nki", instrument(["Group 1"], ["QX Purple Loop 01 95bpm.wav", "QX Purple Loop 02 95BPM.wav"]))
    for i in range(10):
        put(b / "Pool" / f"Preset {i}.nki", instrument(["Lonely Bagpipe"], ["Lonely Bagpipe 1.wav"]))
    xml = b'<K2_Container><K2_Group index="0" name="Wooden Knocks"/><V name="file_ex2" value="@d007SamplesF-0012345678Knock Low 3.wav"/></K2_Container>'
    put(b / "By Hand" / "05. Menu Five.nki", b"\x12\x90\xa8\x7f" + bytes(4) + struct.pack("<H", 0x100) + bytes(160) + zlib.compress(xml))

    out = run("index", "--root", a, "--root", b, "--db", db)
    assert "36 sounds in 7 libraries (36 files read" in out, out
    assert "36 sounds" in (out := run("index", "--db", db)) and "(0 files read" in out, out

    s = Server(db)
    assert s.info["serverInfo"]["name"] == "kontakt-library"
    tools = {t["name"] for t in s.ask("tools/list")["tools"]}
    assert tools == {"search_sounds", "similar_sounds", "describe_sound", "get_sound", "list_libraries", "library_overview", "run_sql"}, tools

    r = s("search_sounds", text="a dark upright piano")
    assert r["results"][0]["file"] == piano and "no_match_for" not in r["results"][0], r
    assert r["results"][0]["maker_tags"] == "Piano/Keys, Piano: Upright, Dark" and r["results"][0]["maker"] == "Test Maker", r
    r = s("search_sounds", text="evolving pad", library="Keys")["results"]
    assert [x["name"] for x in r] == ["Falling Leaves"], r
    assert (r[0]["instrument"], r[0]["preview"], r[0]["maker"]) == (piano, preview, "Native Instruments"), r
    # One tag among many says less than one among few, and the kind of sound more than its character.
    assert s.names(text="warm analog bass")[0] == "Mono One"
    r = s("search_sounds", text="legato bowed strings")["results"][0]
    assert r["name"] == "Section Legato" and "no_match_for" not in r, r
    assert "hybrid" not in s("library_overview")["maker_tags"]
    assert s("get_sound", sound="Loose One")["instrument"].endswith("Only.nki")
    assert s("get_sound", sound="Nylon One")["instrument"].endswith("Riff Box.nki")
    r = s("search_sounds", text="ruined booms")["results"][0]                          # names inside an instrument
    assert r["name"] == "01. Menu One" and r["inside"] == "ruined boom (16)", r
    assert s("get_sound", sound="01. Menu One")["inside"] == "ruined boom (16); tiny zap", s("get_sound", sound="01. Menu One")
    assert s.names(text="glass shard") == ["02. Menu Two"] and s.names(text="rusty gate") == ["03. Menu Three"] and s.names(text="secret") == []
    assert s("get_sound", sound="05. Menu Five")["inside"] == "wooden knocks; knock low", s("get_sound", sound="05. Menu Five")
    assert "one-shot (as hit)" not in str(s("search_sounds", text="ruined boom")) and s.names(tags=["one-shot"]) == []
    assert s.names(text="purple loop 95 bpm")[0] == "Tempo Menu"
    assert s("search_sounds", text="purple loop 95 bpm")["results"][0]["inside"] == "qx purple loop 95 bpm (2)"
    assert s.names(text="lonely bagpipe") == [] and "bagpipe" in s("get_sound", sound="Preset 3")["inside_shared_by_many_instruments"]
    r = s("search_sounds", text="oboe")
    assert r["total_matches"] == 0 and r["total_loose_matches"] == 1, r
    assert s("search_sounds", text="dark tuba piano")["results"][0]["no_match_for"] == "tuba"
    assert len(s.names(text="warm pad")) == 5
    r = s.names(text="warm pad", library="pads")                                      # no limit of 3 per library when one is named
    assert len(r) == 8 and all(n.startswith("Warm Pad") for n in r[:6]), r
    r = s("search_sounds", text="sinister drum loop")["results"][0]                    # through tags guessed from the name
    assert r["name"] == "Evil Groove Am 92bpm" and "sinister (as dark)" in r["loose_match_for"], r
    assert s.names(key="8A") == s.names(key="C major", compatible_keys=True) == ["Evil Groove Am 92bpm"]
    assert s.names(bpm=120) == ["BigKit [120]"] and s.names(bpm=91) == ["Evil Groove Am 92bpm"]
    assert s.names(type="multi") == ["Set"] and s.names(has_preview=True) == ["Falling Leaves"]
    assert s.names(tags=["Synth Pad"], vendor="native") == ["Falling Leaves"]
    assert s.names(tags=["evil", "piano"]) == ["Quiet Piano"]
    assert s.names(text="100%_\"' (*) or and") is not None and s.names(text="zzzz") == []
    assert len(s.names(library="pads", limit=5, offset=5)) == 3
    s("search_sounds", fails=True, key="H")
    s("search_sounds", fails=True, limit=1000)

    s("describe_sound", fails=True, description="a pad")                              # nothing was listened to yet
    r = s("similar_sounds", sound=snap)
    assert r["compared"] == "tags", r
    r = r["results"]
    assert r[0]["name"].startswith("Warm Pad") and r[-1]["name"] == "Warm Glow" and len(r) == 5, r
    r = s("get_sound", sound=piano)
    assert r["snapshots"] == 1 and r["product"] == "Test Keys & Co" and r["company"] == "Test Company", r
    s("get_sound", fails=True, sound="nothing")
    assert s("list_libraries")["total"] == 7 and s("list_libraries", query="company")["libraries"][0]["snapshots"] == 1
    assert s("library_overview")["totals"]["sounds"] == 36
    assert s("run_sql", sql="select count(*) from sounds")["rows"] == [[36]]
    for bad in ("delete from sounds", "drop table sounds", "attach 'x.db' as x", "pragma writable_schema = 1"):
        s("run_sql", fails=True, sql=bad)
    assert b"SECRET" not in db.read_bytes()

    # Vectors as listen/listen.py writes them.
    vectors = tmp / "kontakt-previews.db"
    heard = {"Falling Leaves": [1, 0, 0], "Warm Pad 1": [0.9, 0.1, 0], "Warm Pad 2": [0, 1, 0], "Warm Pad 3": [0.5, 0.5, 0]}
    for name in list(heard)[1:]:
        put(b / "Pads" / ".previews" / f"{name}.nksn.ogg")
    run("index", "--db", db)
    with sqlite3.connect(vectors) as v:
        v.executescript("create table vectors(preview text primary key, size, modified, vector blob, error text); create table info(key text primary key, value text)")
        v.executemany("insert into vectors values(?, 0, 0, ?, null)", [(preview if n == "Falling Leaves" else str(b / "Pads" / ".previews" / f"{n}.nksn.ogg"), struct.pack("<3e", *x)) for n, x in heard.items()])
    v.close()
    r = s("similar_sounds", sound=snap)
    assert r["compared"] == "audio and tags" and r["results"][0]["name"] == "Warm Pad 1", r
    r = s("similar_sounds", sound=snap, compare="audio")
    assert r["compared"] == "audio" and [x["name"] for x in r["results"]] == ["Warm Pad 1", "Warm Pad 3", "Warm Pad 2"], r
    assert s("similar_sounds", sound=snap, compare="tags")["compared"] == "tags" and s("similar_sounds", sound=piano)["compared"] == "tags"
    s("similar_sounds", fails=True, sound=piano, compare="audio")
    assert "--clap-model" in s("describe_sound", fails=True, description="a pad")
    vectors.unlink()

    # While the server runs: one file changed, one added, one gone, and one drive offline.
    put(Path(piano), ni_file(tags=["Harpsichord"]))
    put(keys / "Instruments" / "New Flute.nki", ni_file())
    shutil.rmtree(a / "Old Drums" / "Loops")
    b.rename(tmp / "away")
    out = run("index", "--db", db, code=2)
    assert "keeping 32 earlier entries" in out and "36 sounds in 7 libraries (2 files read, 1 removed" in out, out
    assert s.names(text="flute")[0] == "New Flute" and s.names(text="harpsichord")[0] == "Quiet Piano" and len(s.names(text="warm pad", library="pads")) == 8
    (tmp / "away").rename(b)
    assert "36 sounds in 7 libraries (0 files read, 0 removed" in run("index", "--db", db)
    assert "New Flute" in run("search", "flute", "--db", db)
    run("index", "--root", tmp / "nowhere", "--db", tmp / "other.db", code=1)
    assert "overlaps" in run("index", "--root", a / "Test Keys", "--db", db, code=1) and "overlaps" in run("index", "--root", tmp / "one", "--db", db, code=1)
    assert "not in the index" in run("index", "--remove", tmp / "one", "--db", db, code=1)
    assert " sounds in 5 libraries (0 files read" in (out := run("index", "--remove", a, "--db", db)), out
    assert s.names(text="harpsichord") == [] and s("list_libraries")["total"] == 5
    assert "empty now" in run("index", "--remove", b, "--db", db) and not db.exists()
    s.p.stdin.close()
    s.p.wait(10)
    print("all checks passed")
finally:
    if "s" in globals():
        s.p.kill()
    shutil.rmtree(tmp, ignore_errors=True)
