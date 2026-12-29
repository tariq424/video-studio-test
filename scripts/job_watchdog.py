"""Harness rule 4 (Tariq 2026-12-22): the job watchdog - its own process, polling every 60 s.

A job whose state says "running" must show a heartbeat (its log.txt / state.json being written). The watchdog:
  - flips a "running" job that Studio answers it is NOT running (orphaned by a crash or restart) and that has had no
    heartbeat for `orphan_minutes` (default 10) to failed: "no heartbeat (watchdog)";
  - marks a stalled stage on the job Studio IS running when it has had no heartbeat for `stall_minutes` (default 30): a
    STALLED line in its log + watchdog.json (Studio's own stall guard stops it); past `hard_minutes` (default 150) with still
    no heartbeat it is flipped to failed too.
Never touches a job that is not "running". Started by the server at boot (one instance, pid file); `--once` runs one pass.

  python scripts/job_watchdog.py [--jobs DIR] [--once]"""
import argparse
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

VS = "http://127.0.0.1:42020"
POLL = 60


NOT_PROGRESS = ("STALL WARNING", "STALLED (watchdog)")   # warnings about the silence are not a sign of life (canary 2)


MEDIA = (".mp4", ".mov", ".webm", ".wav", ".mp3", ".png", ".jpg", ".ts", ".mkv")


def _newest_output(job_dir, cap=20000):
    """Newest mtime of a media file under build/ or output/ (a render or an FFmpeg join still writing). 2026-12-26 (job
    20261226_133645): the final join logged nothing for ~11 min while Studio's API did not answer; the watchdog failed the job at
    17:10:01 and the join finished at 17:11:38. -> 0.0 when there is none."""
    best, n = 0.0, 0
    for sub in ("build", "output", "short"):
        for root, dirs, files in os.walk(Path(job_dir) / sub):
            dirs[:] = [x for x in dirs if x not in ("node_modules", ".cache")]
            for f in files:
                n += 1
                if n > cap: return best
                if f.lower().endswith(MEDIA):
                    try: best = max(best, os.stat(os.path.join(root, f)).st_mtime)
                    except OSError: pass
    return best


def heartbeat(job_dir):
    """The job's last sign of life: its last real log line, or a media file it is still writing (whichever is newer)."""
    return max(_log_heartbeat(job_dir), _newest_output(job_dir))


def _log_heartbeat(job_dir):
    """Time of the job's last real log line: warnings about its silence (Studio's stall guard writes one every 20 min,
    which kept the watchdog from ever seeing 30 quiet minutes in canary 2) do not count. Falls back to the files' mtime."""
    log = Path(job_dir) / "log.txt"
    ts = [p.stat().st_mtime for p in (log, Path(job_dir) / "state.json") if p.is_file()]
    if not ts: return 0.0
    if not log.is_file(): return max(ts)
    try:
        with open(log, "rb") as fh:
            fh.seek(0, 2); fh.seek(max(0, fh.tell() - 65536)); tail = fh.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return max(ts)
    mt = log.stat().st_mtime
    for ln in reversed(tail):
        if not ln.startswith("[") or any(w in ln for w in NOT_PROGRESS): continue
        try: h, m, sec = (int(x) for x in ln[1:9].split(":"))
        except ValueError: continue
        day = time.localtime(mt)
        t = time.mktime((day.tm_year, day.tm_mon, day.tm_mday, h, m, sec, 0, 0, -1))
        if t > mt + 60: t -= 86400   # the line was written before midnight
        return t
    return max(ts)


def current_job(timeout=10):
    """-> (reachable, job id Studio is running or None)."""
    try: return True, (json.load(urllib.request.urlopen(VS + "/api/status", timeout=timeout)) or {}).get("current")
    except Exception: return False, None


def _log(job_dir, line):
    with open(Path(job_dir) / "log.txt", "a", encoding="utf-8") as fh:
        fh.write(time.strftime("[%H:%M:%S] ") + line + "\n")


def fail(job_dir, st, reason):
    st.update(status="error", error=f"Failed: {reason}"[:500], watchdog_failed=time.time())
    f = Path(job_dir) / "state.json"; tmp = f.with_suffix(".wd.tmp")
    tmp.write_text(json.dumps(st, indent=1, ensure_ascii=False), encoding="utf-8"); tmp.replace(f)
    _log(job_dir, f"FAILED (watchdog) at '{st.get('stage')}': {reason}")


def scan(jobs_dir, now=None, current=(True, None), orphan_minutes=10, stall_minutes=30, hard_minutes=150, days=3):
    """One pass. -> list of (job id, action, reason)."""
    now = now or time.time(); acts = []
    reachable, cur = current
    cut = time.strftime("%Y%m%d", time.localtime(now - days * 86400))
    for d in sorted(Path(jobs_dir).iterdir()) if Path(jobs_dir).is_dir() else []:
        if not d.is_dir() or d.name[:8] < cut: continue
        try: st = json.loads((d / "state.json").read_text(encoding="utf-8"))
        except (OSError, ValueError): continue
        if st.get("status") != "running": continue
        quiet = (now - heartbeat(d)) / 60
        # 2026-12-29 (job 20261229_013352): Studio's port froze while its job thread worked on; "not answering" is not "not
        # running", so an unreachable Studio gets the stall / hard-limit rules of a running job, never the 10-min orphan rule
        if d.name != cur and reachable:
            if quiet >= orphan_minutes:
                why = (f"no heartbeat for {quiet:.0f} min and Studio is " + ("running another job" if cur else "idle")
                       + f" (stage '{st.get('stage')}')")
                fail(d, st, why); acts.append((d.name, "failed", why))
            continue
        if quiet >= hard_minutes:
            why = f"no heartbeat for {quiet:.0f} min in '{st.get('stage')}' (watchdog hard limit {hard_minutes} min)"
            fail(d, st, why); acts.append((d.name, "failed", why))
        elif quiet >= stall_minutes:
            mark = d / "watchdog.json"
            try: prev = json.loads(mark.read_text(encoding="utf-8"))
            except (OSError, ValueError): prev = {}
            if prev.get("stage") != st.get("stage") or prev.get("heartbeat") != round(heartbeat(d)):
                why = f"STALLED (watchdog): no heartbeat for {quiet:.0f} min in '{st.get('stage')}'"
                mark.write_text(json.dumps({"stage": st.get("stage"), "heartbeat": round(heartbeat(d)), "at": now, "why": why}), encoding="utf-8")
                _log(d, why); acts.append((d.name, "stalled", why))
    return acts


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--jobs"); ap.add_argument("--once", action="store_true")
    a = ap.parse_args()
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "app"))
    from studio import config
    pid = root / "job_watchdog.pid"
    if not a.once:
        pid.write_text(str(os.getpid()), encoding="utf-8")
    while True:
        cfg = config.load()
        if cfg.get("job_watchdog_on", True):
            for jid, act, why in scan(a.jobs or cfg["jobs_dir"], current=current_job(),
                                      orphan_minutes=float(cfg.get("watchdog_orphan_minutes", 10)),
                                      stall_minutes=float(cfg.get("watchdog_stall_minutes", 30)),
                                      hard_minutes=float(cfg.get("watchdog_hard_minutes", 150))):
                print(time.strftime("%H:%M:%S"), jid, act, why, flush=True)
        if a.once: return 0
        time.sleep(POLL)


if __name__ == "__main__":
    sys.exit(main())
