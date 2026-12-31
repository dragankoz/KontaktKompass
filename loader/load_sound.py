r"""Load a Kontakt sound into the open Live set, on a new MIDI track, without the screen.

  python load_sound.py "<full path of an .nki or .nksn, as in the index>" [--route auto|preset|scripted]
  python load_sound.py --check      says what is missing, and loads nothing
  python load_sound.py --restore    puts Kontakt's default multi back after an interrupted load

All of them take --settings PATH, if settings.json is not beside this file.

preset   : a readable sound becomes a .vstpreset that Live loads (make_preset.py)
scripted : the standalone Kontakt 8 opens the sound itself and saves a multi (settings only, still protected); the multi is
           Kontakt's default for a moment while Live creates a new Kontakt 8; then the original default is put back.
README.md says what it needs. Never saves the set, plays, or writes into a library folder. Windows only.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time

import index
import settings
from make_preset import preset_for
from nicontainer import Unsupported, load, parse_item

KONTAKT_URI = "query:Plugins#VST3:Native%20Instruments:Kontakt%208"

T0 = time.time()


class Stop(Exception):
    pass


class Paths:
    """the files this uses; filled in by use()"""


def use(cfg):
    run = lambda name: os.path.join(cfg.work, name)
    Paths.kontakt, Paths.default, Paths.settings = cfg.kontakt, cfg.default_multi, cfg.kontakt_settings
    Paths.original, Paths.pending, Paths.lock = run("original_default.nkm"), run("swap_pending.json"), run("lock")
    Paths.log, Paths.script, Paths.multi = run("log.txt"), run("job.lua"), run("sound.nkm")
    os.makedirs(cfg.work, exist_ok=True)


def lock():
    """only one load at a time; held until the program ends"""
    import msvcrt
    f = open(Paths.lock, "a+")
    f.seek(0)
    try:
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        raise Stop("another run is still going")
    return f


def bridge(cfg):
    """LiveBridge's own client; it finds its address and token itself"""
    if cfg.livebridge:
        sys.path[1:1] = [os.path.join(cfg.livebridge, "mcp_server"), cfg.livebridge]
    try:
        from livebridge_mcp import BridgeClient, load_config
    except ImportError as e:
        raise Stop('LiveBridge\'s Python package was not found; set "livebridge" in settings.json (%s)' % e)
    return BridgeClient.from_config(load_config())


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
    if not os.path.exists(Paths.pending):
        return False
    want = json.load(open(Paths.pending))
    if sha(Paths.original) != want["original"]:
        raise Stop("the backup of the default multi is damaged: " + Paths.original)
    now = sha(Paths.default) if os.path.exists(Paths.default) else None
    if now not in (want["original"], want["swapped"], None):  # someone saved a new default meanwhile: theirs wins
        os.remove(Paths.pending)
        say("the default multi was changed by someone else during the swap; left as it is")
        return True
    if now != want["original"]:
        write(Paths.default, open(Paths.original, "rb").read())
    if sha(Paths.default) != want["original"]:
        raise Stop("the default multi could not be restored; the original is " + Paths.original)
    os.remove(Paths.pending)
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
    if os.path.basename(Paths.kontakt).lower() != "kontakt 8.exe":  # Kontakt 7's plug-in crashed Live when it opened such a multi
        raise Stop("this works only with Kontakt 8, not with " + Paths.kontakt)
    if not os.path.exists(Paths.kontakt):
        raise Stop('Kontakt 8 is not at %s; set "kontakt" in settings.json' % Paths.kontakt)
    if not os.path.exists(Paths.default):
        raise Stop("no default multi at %s; save one in Kontakt, or set \"default_multi\" in settings.json" % Paths.default)
    if os.path.exists(Paths.settings):  # only a portable Kontakt has this file
        with open(Paths.settings, encoding="utf-8", errors="replace") as f:
            if "\nDeveloperFeatures=dw:1" not in f.read():
                raise Stop("Developer Options is off in the standalone Kontakt")
    log, script = Paths.log, Paths.script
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
    p = subprocess.Popen([Paths.kontakt, script], cwd=os.path.dirname(Paths.kontakt), startupinfo=si)
    text = ""
    try:
        end = time.time() + 120
        while time.time() < end and p.poll() is None:
            text = open(log, encoding="utf-8", errors="replace").read() if os.path.exists(log) else ""
            if "\nfinished " in "\n" + text:
                break
            time.sleep(0.1)
        else:
            raise Stop("the standalone Kontakt didn't finish in 2 minutes; it may be showing a message, or Developer Options is off" if p.poll() is None else "the standalone Kontakt closed early")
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


def by_preset(live, sound, title, cfg):
    out, code, _ = preset_for(sound, cfg)
    say("preset:", os.path.basename(out))
    end = time.time() + 30  # Live needs a few seconds to notice a new file
    while True:
        r = live.request("browser.search", {"query": code, "root": "user_library", "refresh": True, "max_seconds": 40}, 60)
        hits = [x for x in r["results"] if x["name"] == os.path.basename(out)]
        if len(hits) == 1:
            break
        if time.time() > end:
            raise Stop("Live's browser doesn't show the preset; is \"presets\" in settings.json a folder in Live's User Library?")
        time.sleep(1)
    say("Live shows the preset")
    idle(live)
    track = live.request("tracks.create", {"type": "midi", "name": title}, 15)["index"]
    load_device(live, hits[0]["uri"], track)
    return track


def by_script(live, path, nki, title):
    multi = Paths.multi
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
        shutil.copyfile(Paths.default, Paths.original)
        with open(Paths.pending, "w") as f:
            json.dump({"original": sha(Paths.original), "swapped": hashlib.sha256(data).hexdigest()}, f)
            f.flush(); os.fsync(f.fileno())
        t = time.time()
        try:
            write(Paths.default, data)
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


def check(cfg):
    """what loading needs, one line each; True if nothing is missing"""
    good = True

    def line(ok, what, help):
        nonlocal good
        good = good and ok
        print(("  ok       " if ok else "  MISSING  ") + what + ("" if ok else ": " + help), flush=True)
    line(os.path.basename(cfg.kontakt).lower() == "kontakt 8.exe" and os.path.exists(cfg.kontakt), "Kontakt 8, standalone", "not at " + cfg.kontakt)
    line(os.path.exists(cfg.default_multi), "Kontakt's default multi", "open the standalone Kontakt 8 and save a default multi; expected at " + cfg.default_multi)
    try:
        live = bridge(cfg)
        line(True, "LiveBridge's files", "")
    except Stop as e:
        line(False, "LiveBridge's files", str(e))
        return False
    try:
        live.request("record.status", {}, 10)
        line(True, "Ableton Live answers through LiveBridge", "")
    except Exception as e:  # LiveBridge's own errors
        line(False, "Ableton Live answers through LiveBridge", "is Live open, with LiveBridge on? (%s)" % e)
    print("  can't be checked here: Developer Options and the audio driver of the standalone Kontakt 8")
    return good


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    a = sys.argv[1:]
    route, where = "auto", {}
    if "--settings" in a[:-1]:
        i = a.index("--settings"); where["path"] = a[i + 1]; del a[i:i + 2]
    if a == ["--check"]:
        sys.exit(0 if check(settings.read(**where)) else 1)
    if a == ["--restore"]:
        use(settings.read(**where))
        held = lock()
        say("the default multi was put back" if restore() else "nothing to put back")
        return held.close()
    if "--route" in a:
        i = a.index("--route"); route = a[i + 1]; del a[i:i + 2]
    if len(a) != 1 or route not in ("auto", "preset", "scripted"):
        sys.exit(__doc__)
    cfg = settings.read(**where)
    use(cfg)
    held = lock()
    if restore():
        say("a swap from an interrupted run was put right first")
    sound = index.sound(cfg.index, a[0])
    if not sound:
        raise Stop("not an .nki or .nksn in the index")
    path, nki = sound.path, sound.instrument if sound.type == "nksn" else sound.path
    if not nki:
        raise Stop("the snapshot's instrument isn't known, so it can't be loaded")
    for p in {path, nki}:
        if not os.path.exists(p):
            raise Stop("not on disk: " + p)
    if free_gb() < 4:
        raise Stop("less than 4 GB of memory free")
    live = bridge(cfg)
    idle(live)
    title, track = os.path.splitext(os.path.basename(path))[0], None
    audio = audio_runs(live)
    if not audio:
        say("note: Live's audio engine isn't running, so nothing will be heard and loading takes about 20 s longer")
    if route != "scripted":
        try:
            track = by_preset(live, sound, title, cfg); used = "preset"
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
    held.close()
    say("OK route=%s track=%d '%s'" % (used, track, title))
    say("controls:", ", ".join(x for x in n[:12]) if not all(x.startswith("#") for x in n) else "this instrument gives no control names, so check it by ear")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # LiveBridge's errors too; restore() has run by now
        say("STOPPED:", e if isinstance(e, (Stop, Unsupported)) else "%s: %s" % (type(e).__name__, e))
        sys.exit(1)
