"""Listens to preview recordings with SampleCompass's CLAP model; started by 'KontaktKompass listen'.

    python listen.py --index kontakt-kompass.db --out kontakt-previews.db --analyzer SampleCompass/analyzer [--limit N]

Writes one vector (512 half floats, length 1) per preview. Finished ones are skipped, so it can be stopped at any time.
The recordings are only read.
"""
import argparse, os, sqlite3, sys, time
from concurrent.futures import ThreadPoolExecutor

p = argparse.ArgumentParser()
for a in ("index", "out", "analyzer"):
    p.add_argument("--" + a, required=True)
p.add_argument("--limit", type=int)
o = p.parse_args()
sys.path.insert(0, o.analyzer)

import numpy as np
import soundfile, soxr

SR, SECONDS, BATCH = 48000, 10, 32  # CLAP hears at most 10 s
PROBE = "a warm detuned analog pad"  # lets the search check that it uses the same model


def load(path):
    """The loudest 10 s, mono, 48 kHz; None if it can't be read or is silent."""
    try:
        x, sr = soundfile.read(path, dtype="float32", always_2d=True)
        x, n = x.mean(axis=1), SECONDS * sr
        if len(x) > n:
            step = max(1, sr // 4)
            total = np.concatenate([[0.0], np.cumsum(np.square(x, dtype=np.float64))])
            starts = np.arange(0, len(x) - n + 1, step)
            at = int(starts[np.argmax(total[starts + n] - total[starts])])
            x = x[at:at + n]
        if len(x) < sr // 100 or not np.isfinite(x).all() or np.abs(x).max() < 1e-5:
            return None, "silent or empty"
        return (x if sr == SR else soxr.resample(x, sr, SR)).astype(np.float32), None
    except Exception as e:
        return None, str(e) or type(e).__name__


def main():
    index = sqlite3.connect(f"file:{o.index.replace('%', '%25').replace('#', '%23').replace('?', '%3f')}?mode=ro", uri=True)
    previews = [r[0] for r in index.execute("select distinct preview from sounds where preview is not null order by preview")]
    index.close()
    out = sqlite3.connect(o.out, timeout=60)
    out.executescript("""create table if not exists vectors(preview text primary key, size integer, modified integer, vector blob, error text);
                         create table if not exists info(key text primary key, value text);""")
    done = {r[0]: r[1:] for r in out.execute("select preview, size, modified from vectors")}
    todo, offline = [], 0
    for f in previews:
        try:
            s = os.stat(f)
        except OSError:  # its drive is offline: keep what is known
            offline += 1
            continue
        if done.get(f) != (s.st_size, int(s.st_mtime)):
            todo.append((f, s.st_size, int(s.st_mtime)))
    print(f"{len(previews)} previews, {len(todo)} to listen to" + (f", {offline} not available" if offline else ""), flush=True)
    todo = todo[:o.limit]
    if not todo:
        return
    import torch
    from sa.ml.clap import Clap, MODEL_ID
    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"Loading {MODEL_ID} ({'graphics card' if device == 'cuda' else 'processor'})", flush=True)
    clap = Clap(device)
    probe = clap._text([PROBE])
    probe = (probe.detach() if hasattr(probe, "detach") else probe).cpu().numpy()[0].astype(np.float16).tobytes()
    old = out.execute("select value from info where key = 'probe'").fetchone()
    if old and np.dot(np.frombuffer(old[0], np.float16).astype(np.float32), np.frombuffer(probe, np.float16).astype(np.float32)) < 0.999:
        sys.exit(f"{o.out} was made with another model: delete it to start again")
    out.executemany("insert or replace into info values(?, ?)", [("probe", probe), ("probe_text", PROBE), ("model", MODEL_ID)])
    out.commit()

    start, bad, n = time.time(), 0, 0
    batches = [todo[i:i + BATCH] for i in range(0, len(todo), BATCH)]
    with ThreadPoolExecutor(8) as pool:
        ahead = [pool.submit(lambda b: [load(f) for f, _, _ in b], b) for b in batches[:8]]
        for i, batch in enumerate(batches):
            clips = ahead.pop(0).result()
            if i + 8 < len(batches):
                ahead.append(pool.submit(lambda b: [load(f) for f, _, _ in b], batches[i + 8]))
            good = [k for k, (c, _) in enumerate(clips) if c is not None]
            vectors = dict(zip(good, clap.embed([clips[k][0] for k in good]))) if good else {}
            rows = []
            for k, (f, size, modified) in enumerate(batch):
                v, error = vectors.get(k), clips[k][1]
                if v is not None and not np.isfinite(v).all():
                    v, error = None, "the model gave no result"
                if v is None:
                    bad += 1
                    if bad <= 10:
                        print(f"  skipped {f}: {error}", flush=True)
                rows.append((f, size, modified, None if v is None else v.astype(np.float16).tobytes(), error))
            out.executemany("insert or replace into vectors values(?, ?, ?, ?, ?)", rows)
            out.commit()
            n += len(batch)
            if i % 30 == 29 or n == len(todo):
                left = (time.time() - start) / n * (len(todo) - n)
                print(f"  {n} of {len(todo)}" + (f", about {left / 60:.0f} min left" if left > 90 else ""), flush=True)
    print(f"Done in {(time.time() - start) / 60:.1f} min: {n - bad} heard, {bad} could not be used", flush=True)


main()
