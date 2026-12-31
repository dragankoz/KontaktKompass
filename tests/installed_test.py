"""Tests an installed copy's window, connection to Claude and, on Windows, loading into Live with stand-ins for Kontakt and LiveBridge.

    python tests/installed_test.py PROGRAM CLAUDE_FOLDER [FAKE_KONTAKT]

Used by .github/workflows/installers.yml; it changes the settings in CLAUDE_FOLDER and the program's own index. FAKE_KONTAKT is
tests/fake_kontakt.cs, compiled as "Kontakt 8.exe".
"""
import json, os, subprocess, sys, tempfile
from pathlib import Path

program, claude = os.path.abspath(sys.argv[1]), Path(sys.argv[2])
mac = sys.platform == "darwin"
data = Path.home() / "Library/Application Support/KontaktKompass" if mac else Path(os.environ["LOCALAPPDATA"]) / "KontaktKompass"
tmp = Path(tempfile.mkdtemp(prefix="Kömpass test ")).resolve()


def guide(*answers):
    p = subprocess.run([program], input="\n".join(map(str, answers)) + "\n", capture_output=True, encoding="utf-8", timeout=300)
    print(p.stdout, p.stderr)
    assert p.returncode == 0 and "That didn't work" not in p.stdout, p.returncode
    return p.stdout


def put(path, content=b""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


one, two = tmp / "My Sounds", tmp / "More Sounds"
old = b"\x12\x90\xa8\x7f" + bytes(300)                          # like an instrument from before Kontakt 5
piano = put(one / "Test Keys" / "Félt Piano.nki", old)
put(one / "Test Keys" / "Snapshots" / "Dark Night.nksn", old)
put(two / "Test Pads" / "Warm Pad.nki", old)

# The first start: a wrong folder, two right ones (the first as Terminal writes a dragged folder), then connect the Claude app.
claude.mkdir(parents=True, exist_ok=True)
config = claude / "claude_desktop_config.json"
config.write_text('{"theme":"dark","mcpServers":{"other":{"command":"x"}}}', encoding="utf-8")
drag = str(one).replace(" ", "\\ ") + " " if mac else f'"{one}"'
out = guide("/Users" if mac else "C:\\Windows", drag, one / "Test Keys", two, "", "y", 0)
assert "much more than Kontakt libraries" in out and "overlaps" in out and "3 sounds in 2 libraries" in out, out
assert "{" not in out, "a text was not filled in"
c = json.loads(config.read_text(encoding="utf-8"))
assert c["theme"] == "dark" and c["mcpServers"]["other"]["command"] == "x", "other settings were lost"
assert c["mcpServers"]["kontakt-library"] == {"command": program, "args": ["serve"]}, c
assert (data / "kontakt-kompass.db").exists()

# Later: remove a folder, refresh.
out = guide(3, 2, 1, 0)
assert "1 libraries (0 files read" in out, out


class Server:
    def __init__(self):
        self.p = subprocess.Popen([program, "serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.n = 0
        self.info = self.ask("initialize", protocolVersion="2025-06-18", capabilities={}, clientInfo={"name": "test", "version": "1"})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.tools = {t["name"] for t in self.ask("tools/list")["tools"]}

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

    def __call__(self, tool, **args):
        r = self.ask("tools/call", name=tool, arguments=args)
        return bool(r.get("isError")), r["content"][0]["text"]

    def close(self):
        self.p.stdin.close()
        self.p.wait(20)


s = Server()
failed, text = s("search_sounds", text="felt piano")
assert not failed and json.loads(text)["results"][0]["file"] == str(piano), text
assert "load_sound" not in s.tools and "can't load anything" in s.info["instructions"]
s.close()

if len(sys.argv) > 3:
    # A LiveBridge that notes what Kontakt's default multi is when the plug-in is made.
    bridge, seen, default = tmp / "live bridge", tmp / "seen.nkm", data.parent / "Native Instruments" / "Kontakt 8" / "default" / "kontakt_def.nkm"
    put(bridge / "mcp_server" / "livebridge_mcp" / "__init__.py", f"""
import shutil, itertools
count = itertools.count()
def load_config(): return None
class BridgeClient:
    @classmethod
    def from_config(cls, c): return cls()
    def request(self, cmd, args, timeout):
        if cmd == "record.status": return dict(is_playing=False, record_mode=False, session_record=False)
        if cmd == "system.dialog": return dict(open=False)
        if cmd == "lom.get": return next(count)
        if cmd == "tracks.create": return dict(index=1)
        if cmd == "browser.load":
            shutil.copyfile({str(default)!r}, {str(seen)!r})
            return dict(inserted=[dict(name="Kontakt 8")])
        if cmd == "plugins.parameters": return dict(parameters=[dict(name="Attack")])
        raise AssertionError(cmd)
""".encode())
    put(default, b"the user's own default")
    out = guide(6, "y", bridge, sys.argv[3], 0)                   # Kontakt isn't in the usual place, so it asks for it
    assert "MISSING  Kontakt 8" in out and out.count("ok       Ableton Live answers") == 2 and "Live (experimental): on" in out, out
    s = Server()
    assert "load_sound" in s.tools and "load_sound" in s.info["instructions"]
    failed, text = s("load_sound", file=str(piano))
    print(text)
    assert not failed and "OK route=scripted" in text, text
    assert seen.read_bytes() == b"multi of " + str(piano).encode("utf-8"), seen.read_bytes()
    assert default.read_bytes() == b"the user's own default" and not (data / "loader" / "swap_pending.json").exists()
    failed, text = s("load_sound", file="nothing")
    assert failed and "no such sound" in text, text
    s.close()
print("all checks passed")
