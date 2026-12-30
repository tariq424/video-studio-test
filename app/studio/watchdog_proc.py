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


def _stale(root, pid_file):
    """-> the running watchdog's psutil.Process when it started before scripts/job_watchdog.py last changed, else None.
    2026-12-30 (job 20261230_031429): a watchdog started on 12-23 survived every restart, so the 12-29 fix never loaded."""
    try:
        import psutil
        p = psutil.Process(int(Path(pid_file).read_text(encoding="utf-8").strip()))
        code = (Path(root) / "scripts" / "job_watchdog.py").stat().st_mtime
        return p if p.create_time() < code else None
    except Exception:
        return None


def ensure(root, log=print):
    root = Path(root); pid = root / "job_watchdog.pid"
    if alive(pid):
        old = _stale(root, pid)
        if old is None: return False
        try:   # our own helper, started by an earlier boot of this server: replace it so its current code runs
            old.terminate(); old.wait(timeout=10)
        except Exception:
            pass
        log(f"Job watchdog pid {old.pid if hasattr(old, 'pid') else '?'} was older than its code: replaced")
    flags = 0
    if os.name == "nt": flags = subprocess.CREATE_NO_WINDOW | getattr(subprocess, "DETACHED_PROCESS", 0) | subprocess.CREATE_NEW_PROCESS_GROUP
    out = open(root / "job_watchdog.log", "a", encoding="utf-8")
    p = subprocess.Popen([sys.executable, str(root / "scripts" / "job_watchdog.py")], cwd=str(root), stdout=out, stderr=out,
                         stdin=subprocess.DEVNULL, creationflags=flags, close_fds=True)
    log(f"Job watchdog started (pid {p.pid}, polls every 60 s; log job_watchdog.log)")
    return True
