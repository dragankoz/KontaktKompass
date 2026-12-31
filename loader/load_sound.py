r"""Load any Kontakt sound into the open Live set, on a new MIDI track, without the screen.

  python -B load_sound.py "<full path of an .nki or .nksn, as in kontakt.db>" [--route auto|preset|scripted]

preset   : a readable sound becomes a .vstpreset that Live loads (make_preset.py)
scripted : the standalone Kontakt 8 opens the sound itself and saves a multi (settings only, still protected); the multi is
           Kontakt's default for a moment while Live creates a new Kontakt 8; then the original default is put back.
Needs Developer Options in the standalone Kontakt. Never saves the set, plays, or writes into a library folder.
"""
import hashlib, json, msvcrt, os, shutil, sqlite3, subprocess, sys, time

LAB = ""
RUN = LAB + r"\run"
KROOT = ""
EXE = KROOT + r"\Kontakt 8\x64\Kontakt 8.exe"
DEFAULT = KROOT + r"\UserData\Kontakt 8\default\kontakt_def.nkm"
SETTINGS = KROOT + r"\UserData\Settings.cfg"
ORIGINAL, PENDING, LOCK = RUN + r"\original_default.nkm", RUN + r"\swap_pending.json", RUN + r"\lock"
KONTAKT_URI = "query:Plugins#VST3:Native%20Instruments:Kontakt%208"
INDEX = ""
sys.path[:0] = [LAB, ""]
from livebridge_mcp import BridgeClient, BridgeError, load_config
from parents import parent_of
from make_preset import Unsupported, find, load, parse_item, preset_for

T0 = time.time()


class Stop(Exception):
    pass


def say(*a):
    print("%5.1f s " % (time.time() - T0), *a, flush=True)


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def write(p, data):
    """replace a file in one step; retry while another program has it open"""
    tmp = p + ".kompass_tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    for i in range(50):
        try:
            return os.replace(tmp, p)
        except PermissionError:
            time.sleep(0.1)
    os.remove(tmp)
    raise Stop("can't write " + p)


def restore():
    """put the original default back if a swap is pending; checked by checksum"""
    if not os.path.exists(PENDING):
        return False
    want = json.load(open(PENDING))
    if sha(ORIGINAL) != want["original"]:
        raise Stop("the backup of the default multi is damaged: " + ORIGINAL)
    now = sha(DEFAULT) if os.path.exists(DEFAULT) else None
    if now not in (want["original"], want["swapped"], None):  # someone saved a new default meanwhile: theirs wins
        os.remove(PENDING)
        say("the default multi was changed by someone else during the swap; left as it is")
        return True
    if now != want["original"]:
        write(DEFAULT, open(ORIGINAL, "rb").read())
    if sha(DEFAULT) != want["original"]:
        raise Stop("the default multi could not be restored; the original is " + ORIGINAL)
    os.remove(PENDING)
    return True


def flags(path):
    """the 'encrypted' flags in the headers of a file (instruments inside a multi included); [] if unknown"""
    raw = load(path)
    if raw[12:16] != b"hsin":
        return []
    out = []

    def walk(it):
        for f in it.frames:
            if f[0] == 116 and len(f[2]) == 5:
                out.append(f[2][4] == 1)
            if f[0] == 115 and len(f[2]) > 25 and f[2][4] == 0:
                walk(parse_item(f[2], 5)[0])
        for c in it.children:
            walk(c[3])
    walk(parse_item(raw)[0])
    return out


def protection(src, got):
    """(may be used, note) from the header flags of the source and of the saved multi"""
    marked = bool(got) and all(got)
    if any(src):
        return marked, "marked as protected, like its source" if marked else "the source is protected but the saved multi isn't marked so"
    if src:
        return True, "source isn't protected"
    return True, "the source's protection can't be read (older format); the multi is %smarked as protected and is deleted after loading" % ("" if marked else "not ")


def idle(live):
    r = live.request("record.status", {}, 10)
    if r["is_playing"] or r["record_mode"] or r["session_record"] or r.get("is_counting_in"):
        raise Stop("Live is playing or recording")
    if live.request("system.dialog", {}, 10).get("open"):
        raise Stop("a message is open in Live")


def audio_runs(live):
    """Live's processor meter stands still when its audio engine has stopped"""
    seen = set()
    for _ in range(12):
        seen.add(live.request("lom.get", {"path": "app", "prop": "average_process_usage"}, 10))
        if len(seen) > 2:
            return True
        time.sleep(0.25)
    return False


def free_gb():
    import ctypes

    class M(ctypes.Structure):
        _fields_ = [("n", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [(x, ctypes.c_ulonglong) for x in "abcdefg"]
    m = M(); m.n = ctypes.sizeof(m)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.b / 2 ** 30


def lua(s):
    return "[====[" + s + "]====]"


def export(nki, snap, multi):
    """the standalone Kontakt loads the sound and saves a multi; only the process started here is closed"""
    if "\nDeveloperFeatures=dw:1" not in open(SETTINGS, encoding="utf-8", errors="replace").read():
        raise Stop("Developer Options is off in the standalone Kontakt")
    log, script = RUN + r"\log.txt", RUN + r"\job.lua"
    for p in (log, multi):
        if os.path.exists(p):
            os.remove(p)
    body = """local log = io.open(%s, "w")
local function say(...) log:write(table.concat({...}, " "), "\\n"); log:flush() end
local ok, err = pcall(function()
  local i = Kontakt.load_instrument(%s)
  say("instrument", tostring(i), Kontakt.get_instrument_name(i))
""" % (lua(log), lua(nki))
    if snap:
        body += "  Kontakt.load_snapshot(i, %s)\n  say(\"snapshot loaded\")\n" % lua(snap)
    body += """  Kontakt.save_multi(%s, { mode = "patch", absolute_paths = true })
end)
say("finished", tostring(ok), tostring(err)); log:close()
""" % lua(multi)
    open(script, "w", encoding="utf-8", newline="\n").write(body)
    si = subprocess.STARTUPINFO()
    si.dwFlags, si.wShowWindow = subprocess.STARTF_USESHOWWINDOW, 7  # minimised, without taking the focus
    p = subprocess.Popen([EXE, script], cwd=os.path.dirname(EXE), startupinfo=si)
    text = ""
    try:
        end = time.time() + 120
        while time.time() < end and p.poll() is None:
            text = open(log, encoding="utf-8", errors="replace").read() if os.path.exists(log) else ""
            if "\nfinished " in "\n" + text:
                break
            time.sleep(0.1)
        else:
            raise Stop("the standalone Kontakt didn't finish in 2 minutes; it may be showing a message" if p.poll() is None else "the standalone Kontakt closed early")
        for line in text.strip().splitlines():
            say("   Kontakt:", line)
        if "finished true" not in text or not os.path.exists(multi):
            raise Stop("Kontakt couldn't load or save it: " + text.strip().splitlines()[-1])
    finally:
        if p.poll() is None:
            subprocess.run(["taskkill", "/PID", str(p.pid)], capture_output=True)  # asks the window to close
            try:
                p.wait(8)
            except subprocess.TimeoutExpired:
                p.kill(); p.wait(5)
        os.remove(script)
    say("standalone closed")


def names(live, track):
    r = live.request("plugins.parameters", {"track": track, "device": 0, "scope": "all", "limit": 40}, 60)
    return [x["name"] for x in r["parameters"]]


def load_device(live, uri, track):
    r = live.request("browser.load", {"uri": uri, "track": track}, 120)
    d = r.get("inserted") or []
    if len(d) != 1 or d[0]["name"] != "Kontakt 8":
        raise Stop("Live didn't insert a Kontakt 8: " + json.dumps(d)[:200])


def by_preset(live, path, title):
    out, code, _ = preset_for(path)
    say("preset:", os.path.basename(out))
    r = live.request("browser.search", {"query": code, "root": "user_library", "refresh": True, "max_seconds": 40}, 60)
    hits = [x for x in r["results"] if x["name"] == os.path.basename(out)]
    if len(hits) != 1:
        raise Stop("Live's browser doesn't show the preset yet")
    idle(live)
    track = live.request("tracks.create", {"type": "midi", "name": title}, 15)["index"]
    load_device(live, hits[0]["uri"], track)
    return track


def by_script(live, path, nki, title):
    multi = RUN + r"\sound.nkm"
    src = flags(nki)
    try:
        export(nki, path if path != nki else None, multi)
        got = flags(multi)
        verdict, note = protection(src, got)
        if not verdict:
            raise Stop(note + "; deleted")
        say("saved multi: %.1f MB, %s" % (os.path.getsize(multi) / 1e6, note))
        idle(live)
        track = live.request("tracks.create", {"type": "midi", "name": title}, 15)["index"]
        say("track added")
        data = open(multi, "rb").read()
        shutil.copyfile(DEFAULT, ORIGINAL)
        with open(PENDING, "w") as f:
            json.dump({"original": sha(ORIGINAL), "swapped": hashlib.sha256(data).hexdigest()}, f)
            f.flush(); os.fsync(f.fileno())
        t = time.time()
        try:
            write(DEFAULT, data)
            load_device(live, KONTAKT_URI, track)
            say("Live has created the Kontakt")
            while time.time() - t < 3 and all(x.startswith("#") for x in names(live, track)):
                time.sleep(0.2)
        finally:
            restore()
            say("default multi swapped for %.1f s, original restored and checked" % (time.time() - t))
        return track
    finally:
        if os.path.exists(multi):
            os.remove(multi)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    a = sys.argv[1:]
    route = "auto"
    if "--route" in a:
        i = a.index("--route"); route = a[i + 1]; del a[i:i + 2]
    if len(a) != 1 or route not in ("auto", "preset", "scripted"):
        sys.exit(__doc__)
    os.makedirs(RUN, exist_ok=True)
    lock = open(LOCK, "a+")
    lock.seek(0)
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        raise Stop("another run is still going")
    if restore():
        say("a swap from an interrupted run was put right first")
    db = sqlite3.connect(INDEX, uri=True)
    row = db.execute("select path,type,name from sounds where type in('nki','nksn') and path=? collate nocase", (os.path.abspath(a[0]),)).fetchone()
    db.close()
    if not row:
        raise Stop("not an .nki or .nksn in the index")
    path, kind, name = row
    parent = parent_of(path) if kind == "nksn" else None
    if kind == "nksn" and not parent:
        raise Stop("the snapshot's instrument isn't known, so it can't be loaded")
    nki = parent if kind == "nksn" else path
    for p in {path, nki}:
        if not os.path.exists(p):
            raise Stop("not on disk: " + p)
    if free_gb() < 4:
        raise Stop("less than 4 GB of memory free")
    live = BridgeClient.from_config(load_config())
    idle(live)
    title, track = os.path.splitext(name)[0], None
    audio = audio_runs(live)
    if not audio:
        say("note: Live's audio engine isn't running, so nothing will be heard and loading takes about 20 s longer")
    if route != "scripted":
        try:
            track = by_preset(live, path, title); used = "preset"
        except Unsupported as e:
            if route == "preset":
                raise Stop(str(e))
            say("no preset route:", e)
    if track is None:
        track = by_script(live, path, nki, title); used = "scripted"
    n = names(live, track)
    if live.request("system.dialog", {}, 10).get("open"):
        raise Stop("loaded, but Live shows a message")
    if audio and not audio_runs(live):
        raise Stop("loaded, but Live's audio engine stopped during the run")
    say("OK route=%s track=%d '%s'" % (used, track, title))
    say("controls:", ", ".join(x for x in n[:12]) if not all(x.startswith("#") for x in n) else "this instrument gives no control names, so check it by ear")


if __name__ == "__main__":
    try:
        main()
    except (Stop, BridgeError, Unsupported, OSError, ValueError) as e:
        say("STOPPED:", e)
        sys.exit(1)
