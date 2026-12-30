"""Checks listen/listen.py with a stand-in for the model. Needs numpy, soundfile and soxr, as in SampleCompass's environment.

    python tests/listen_test.py PROGRAM
"""
import os, sqlite3, subprocess, sys, tempfile
from pathlib import Path
import numpy as np, soundfile

PROGRAM = os.path.abspath(sys.argv[1])
FAKE = '''
import numpy as np
MODEL_ID = "fake"
class T:
    def __init__(s, a): s.a = a
    def cpu(s): return s
    def numpy(s): return s.a
class Clap:
    def __init__(s, device): pass
    def _text(s, l): return T(np.ones((len(l), 4), np.float32) / 2)
    def embed(s, clips):
        assert all(c.dtype == np.float32 and len(c) <= 480000 for c in clips)
        e = np.stack([[len(c) / 480000, np.abs(c).max(), 0, 1] for c in clips]).astype(np.float32)
        return e / np.linalg.norm(e, axis=1, keepdims=True)
'''


def listen(db, *args):
    p = subprocess.run([PROGRAM, "listen", "--db", str(db), *map(str, args)], capture_output=True, encoding="utf-8")
    assert p.returncode == 0, p.stdout + p.stderr
    return p.stdout


with tempfile.TemporaryDirectory(prefix="kontakt hören ") as t:
    t = Path(t)
    (t / "analyzer/sa/ml").mkdir(parents=True)
    (t / "analyzer/sa/ml/clap.py").write_text(FAKE)
    if "torch" not in sys.modules:
        (t / "analyzer/torch.py").write_text("class cuda:\n    is_available = staticmethod(lambda: False)\n")
    lib = t / "kontakt" / "Lib #1 100%"
    (lib / ".previews").mkdir(parents=True)
    x = np.zeros(44100 * 15, np.float32)
    x[44100 * 8:44100 * 9] = 0.5 * np.sin(np.arange(44100) / 20)
    sounds = {"long": x, "short": x[44100 * 8:44100 * 9], "silent": np.zeros(44100, np.float32), "broken": None}
    for n, a in sounds.items():
        (lib / f"{n}.nksn").write_bytes(b"")
        preview = lib / ".previews" / f"{n}.nksn.ogg"
        if a is None:
            preview.write_bytes(b"no audio")
            continue
        with soundfile.SoundFile(preview, "w", 44100, 2, format="OGG") as f:   # in parts: libsndfile's stack overflows on Windows otherwise
            for i in range(0, len(a), 4096):
                f.write(np.stack([a, a], 1)[i:i + 4096])
    db = t / "kontakt-kompass.db"
    subprocess.run([PROGRAM, "index", "--root", t / "kontakt", "--db", db], check=True, capture_output=True)
    out = listen(db, "--analyzer", t / "analyzer", "--python", sys.executable, "--limit", 1)
    assert "4 to listen to" in out and "Done" in out, out
    out = listen(db)
    assert "3 to listen to" in out, out
    assert "0 to listen to" in listen(db)
    with sqlite3.connect(t / "kontakt-previews.db") as v:
        rows = {Path(p).name.split(".")[0]: (b, e) for p, b, e in v.execute("select preview, vector, error from vectors")}
    v.close()
    long, short = (np.frombuffer(rows[n][0], np.float16) for n in ("long", "short"))
    assert len(long) == 4 and long[1] > 0.2 and short[0] < 0.15, rows     # the loud second is inside the 10 s
    assert rows["silent"] == (None, "silent or empty") and rows["broken"][0] is None and rows["broken"][1], rows
print("all checks passed")
