"""Stall guard (owner, 2026-11-25): "If there is failure, you should proactively resolve it, instead of spinning your
wheels. ... If it cannot be fixed, then terminate the job and free up the queue. Give reason for failure and while the
next job is running, summarize possible cause in the terminated job. Later in downtime debug and ask for approval."

Every CHECK_S seconds the running job's log is read. A job is STALLED when:
  * spinning   the same failure line (slot ids, times and numbers ignored) came back >= stall_spin_count (6) times over
               >= stall_spin_minutes (20) - quick skips that repeat within seconds are not spinning
  * hung       the log has not grown for stall_quiet_minutes (90)
  * too long   one stage has run for stall_stage_hours (6)
A stalled job gets stall_report.md (the reason, the repeated failures, the last log lines - the summary for later
debugging), a STALL GUARD line in its log, and is stopped at its next safe point (Stop video, resumable); if it is still
running stall_kill_minutes (10) later it is hard-stopped. The job is marked with the reason and the queue moves on.
Off: settings stall_guard false. A stalled job is never resumed automatically: the owner decides after the debugging.
"""
import json
import re
import threading
import time
from collections import defaultdict
from pathlib import Path

CHECK_S = 60
FAIL = re.compile(r"unavailable|failed|failure|error|could not|couldn't|timed out|timeout|refused|not reachable|retrying|"
                  r"no usable|gave up|skipped", re.I)
TS = re.compile(r"^\[(\d\d):(\d\d):(\d\d)\]\s*")
# A rung that fired (or a beat recorded) is progress: the repeats before it are the ladder doing its job, not spinning
# (owner's Bait-ul-Maqdis run, 2026-11-29: 27 beats each logged the same stock miss, then fired a picture)
# 2026-12-12 (Newsroom job 20261211_211751): a route that delivered ("r15: done in 58s", "grok clip in 41s", Flow's
# "16 of 20 picture(s) back") is progress too: the Grok prebake made a picture a minute for 40 min and the guard, seeing
# no "fired" line, stopped a healthy job
PROGRESS = re.compile(r": fired: |\bPROVENANCE\b|\br\d+: done in \d+s|\bclip in \d+s\b|picture\(s\) back\b")
# A render piece that failed, had its bad clip swapped out and retried is the renderer handling it (it gives up on its own
# after its retries); different pieces failing once each is not one failure spinning (Steve Eisman job, 2026-12-01: six
# recovered pieces read as "the same failure 6 times" and the guard stopped a render that was 88% done)
# ... and a route sitting out its planned pause ("r16 skipped (paused after repeated timeouts, 54 min left)") is the
# ladder routing around it, not a failure repeating (same job: 18 such skips read as spinning)
NOT_FAIL = re.compile(r"already fired|media recovered; retry|paused after repeated timeouts|paused for an hour", re.I)
RENDERED = re.compile(r"Rendered (\d+)/\d+ frames")


def norm(line):
    """A failure line without its time, slot ids and numbers, so repeats of the same failure group together."""
    t = TS.sub("", line)
    t = re.sub(r"\bs\d+_\d+\b|\bB\d+\b|\bbeat \d+\b", "#", t)
    t = re.sub(r"\d+(\.\d+)?", "N", t)
    return " ".join(t.split())[:200]


def _secs(line, day):
    m = TS.match(line)
    return day + int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) if m else None


def spinning(lines, count=6, minutes=20):
    """-> (normalized failure, n, minutes spanned) of the worst repeat that counts as spinning, else None."""
    seen, day, last, best = defaultdict(list), 0, None, -1
    for ln in lines:
        t = _secs(ln, day)
        if t is not None and last is not None and t < last - 3600:   # past midnight
            day += 86400; t += 86400
        if t is not None:
            last = t
        if PROGRESS.search(TS.sub("", ln)):
            seen.clear(); continue
        r = RENDERED.search(ln)
        if r:   # the render's frame count climbing to a new high is progress
            if int(r[1]) > best: best = int(r[1]); seen.clear()
            continue
        if t is not None and FAIL.search(ln) and not NOT_FAIL.search(ln):
            seen[norm(ln)].append(t)
    worst = None
    for k, ts in seen.items():
        span = (max(ts) - min(ts)) / 60
        if len(ts) >= count and span >= minutes and (worst is None or len(ts) > worst[1]):
            worst = (k, len(ts), round(span))
    return worst


def check(job_dir, state, cfg, offset, stage_since, now=None, quiet_since=None):
    """-> a reason string when this running job is stalled, else None. Only this run counts: the log from `offset` (its
    size when the guard started watching), so failures from before a resume are never held against it."""
    now = now or time.time()
    log = Path(job_dir) / "log.txt"
    try:
        size_mtime = log.stat().st_mtime
        with open(log, "rb") as fh:
            fh.seek(offset); since = fh.read().decode("utf-8", errors="replace").splitlines()[-4000:]
    except OSError:
        return None
    spin = spinning(since, int(cfg.get("stall_spin_count", 6)), float(cfg.get("stall_spin_minutes", 20)))
    if spin:
        return f"spinning: the same failure came back {spin[1]} times over {spin[2]} min in '{state.get('stage')}': {spin[0][:160]}"
    quiet = (now - (quiet_since if quiet_since else size_mtime)) / 60   # the guard's own warning line is not progress
    if quiet >= float(cfg.get("stall_quiet_minutes", 90)):
        return f"hung: no log output for {quiet:.0f} min in '{state.get('stage')}'"
    if (now - stage_since) / 3600 >= float(cfg.get("stall_stage_hours", 6)):
        return f"too long: '{state.get('stage')}' has run {(now - stage_since) / 3600:.1f} h"
    return None


def report(job_dir, state, reason):
    """stall_report.md: what the guard saw, for debugging in downtime."""
    log = Path(job_dir) / "log.txt"
    try: lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError: lines = []
    groups = defaultdict(int)
    for ln in lines[-4000:]:
        if FAIL.search(ln): groups[norm(ln)] += 1
    top = sorted(groups.items(), key=lambda kv: -kv[1])[:8]
    md = [f"# Stalled: {state.get('title') or Path(job_dir).name}", "",
          f"- Job: {Path(job_dir).name}", f"- When: {time.strftime('%Y-%m-%d %H:%M:%S')}",
          f"- Stage: {state.get('stage')}", f"- Reason: {reason}", "",
          "## Most repeated failures (count, line with numbers as N)", ""]
    md += [f"- {n} x {k}" for k, n in top] or ["- none"]
    md += ["", "## Last 40 log lines", "", "```"] + lines[-40:] + ["```", "",
           "Possible cause and fix: to be debugged in downtime; the job is not resumed automatically."]
    (Path(job_dir) / "stall_report.md").write_text("\n".join(md), encoding="utf-8")


class Guard:
    def __init__(self, studio):
        self.studio = studio
        self.watch = {}     # jid -> {"offset": log size when watching began, "stage": ..., "since": time the stage was first seen}
        self.flagged = {}   # jid -> time the guard asked it to stop
        threading.Thread(target=self._loop, name="stall-guard", daemon=True).start()

    def _loop(self):
        from . import config
        while True:
            time.sleep(CHECK_S)
            try:
                self.tick(config.load())
            except Exception as e:   # the guard must never take the studio down
                print(f"stall guard: {type(e).__name__}: {str(e)[:200]}", flush=True)

    def tick(self, cfg, now=None):
        now = now or time.time()
        if not cfg.get("stall_guard", True):
            return
        jid = self.studio.current
        if not jid:
            return
        j = self.studio.job(jid); s = j.state
        if s.get("status") != "running":
            return
        w = self.watch.get(jid)
        if w is None:
            try: size = (j.dir / "log.txt").stat().st_size
            except OSError: size = 0
            w = self.watch[jid] = {"offset": size, "stage": s.get("stage"), "since": now}
        if w["stage"] != s.get("stage"):
            w.update(stage=s.get("stage"), since=now)
        if jid in self.flagged:   # asked to stop: hard stop if the safe point never came
            if now - self.flagged[jid] >= float(cfg.get("stall_kill_minutes", 10)) * 60:
                j.log("STALL GUARD: no safe point reached; hard stop")
                self.studio.stop(jid)
                self.flagged[jid] = now + 10 ** 9   # once
            return
        try: mtime = (j.dir / "log.txt").stat().st_mtime
        except OSError: mtime = now
        if mtime != w.get("warn_mtime"): w.pop("quiet_since", None)   # real output since the warning
        reason = check(j.dir, s, cfg, w["offset"], w["since"], now, quiet_since=w.get("quiet_since"))
        if not reason:
            self._warn(j, s, cfg, w, mtime, now)
            return
        report(j.dir, s, reason)
        j.log(f"STALL GUARD: {reason}. Stopping this job (stall_report.md has the details); the queue moves on.")
        j.save(stall=dict(reason=reason, at=now), error=f"Stopped by the stall guard: {reason[:300]}")
        self.flagged[jid] = now
        self.studio.cancel_job(jid)

    def _warn(self, j, s, cfg, w, mtime, now):
        """Tariq 2026-12-19 (Dec 18: a Flow batch hung 90 min with no word): after stall_warn_minutes of silence the job gets a
        STALL WARNING line, a stall_warn flag and a revisit entry - it keeps running (the hard stop stays at stall_quiet_minutes)."""
        warn = float(cfg.get("stall_warn_minutes", 20))
        start = w.get("quiet_since") or mtime
        quiet = (now - start) / 60
        if warn <= 0 or quiet < warn or w.get("warned_for") == start:
            return
        w["warned_for"] = start
        msg = f"STALL WARNING: no progress output for {quiet:.0f} min in '{s.get('stage')}' (stops at {float(cfg.get('stall_quiet_minutes', 90)):.0f} min)"
        j.log(msg)
        j.save(stall_warn=dict(reason=msg, at=now))
        try:
            from . import revisit
            revisit.plant(j.dir, stage=str(s.get("stage") or ""), failure_class="stall_warning", reason=msg)
        except Exception:
            pass
        try: w["warn_mtime"] = (j.dir / "log.txt").stat().st_mtime
        except OSError: w["warn_mtime"] = None
        w["quiet_since"] = start
