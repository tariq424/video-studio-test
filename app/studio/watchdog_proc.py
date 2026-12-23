"""Harness rule 4 (Tariq 2026-12-22): start scripts/job_watchdog.py as its own process, once (pid file), at server boot.
Its own process, so it still flips orphaned "running" jobs when the server itself has died."""
import os
import subprocess
import sys
from pathlib import Path


def alive(pid_file):
    try: pid = int(Path(pid_file).read_text(encoding="utf-8").strip())
    except (OSError, ValueError): return False
    try:
        import psutil
        p = psutil.Process(pid)
        return p.is_running() and any("job_watchdog.py" in str(x) for x in p.cmdline())
    except Exception:
        return False


def ensure(root, log=print):
    root = Path(root); pid = root / "job_watchdog.pid"
    if alive(pid): return False
    flags = 0
    if os.name == "nt": flags = subprocess.CREATE_NO_WINDOW | getattr(subprocess, "DETACHED_PROCESS", 0) | subprocess.CREATE_NEW_PROCESS_GROUP
    out = open(root / "job_watchdog.log", "a", encoding="utf-8")
    p = subprocess.Popen([sys.executable, str(root / "scripts" / "job_watchdog.py")], cwd=str(root), stdout=out, stderr=out,
                         stdin=subprocess.DEVNULL, creationflags=flags, close_fds=True)
    log(f"Job watchdog started (pid {p.pid}, polls every 60 s; log job_watchdog.log)")
    return True
