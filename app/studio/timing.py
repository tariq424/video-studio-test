"""Per-job timing ledger (Dot's spec B, 2026-12-30): build/timing.jsonl, one JSON line per measured wait or hold.
The waterfall (scripts/job_waterfall.py) reads it beside log.txt, so GPU wait is told apart from real processing."""
import json
import threading
import time
from pathlib import Path

_LOCK = threading.Lock()


def path(job_dir):
    return Path(job_dir) / "build" / "timing.jsonl"


def record(job_dir, kind, desc, secs, **extra):
    row = {"t": round(time.time(), 1), "kind": kind, "desc": str(desc)[:80], "secs": float(secs),
           "thread": threading.current_thread().name, **extra}
    p = path(job_dir)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK, open(p, "a", encoding="utf-8") as f: f.write(json.dumps(row) + "\n")
    except OSError:
        pass


def hook_for(job_dir):
    return lambda kind, desc, secs: record(job_dir, kind, desc, secs)


def read(job_dir):
    out = []
    try:
        for ln in path(job_dir).read_text(encoding="utf-8").splitlines():
            try: out.append(json.loads(ln))
            except ValueError: pass
    except OSError:
        pass
    return out
