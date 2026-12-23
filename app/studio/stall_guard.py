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


def check(job_dir, state, cfg, offset, stage_since, now=None):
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
    quiet = (now - size_mtime) / 60
    if quiet >= float(cfg.get("stall_quiet_minutes", 90)):
        return f"hung: no log output for {quiet:.0f} min in '{state.get('stage')}'"
    if (now - stage_since) / 3600 >= float(cfg.get("stall_stage_hours", 6)):
        return f"too long: '{state.get('stage')}' has run {(now - stage_since) / 3600:.1f} h"
    return None


def finalization_deadlock(state, cfg, quiet_min):
    """Harness rule 3 (12-22): every beat done and assemble green, but no finalization heartbeat (log output) for N minutes
    -> reason "finalization deadlock: ...", else None. The job is then flipped to failed at once."""
    if state.get("status") != "running" or "assemble" not in (state.get("done") or []): return None
    n = float(cfg.get("finalization_deadlock_minutes", 20))
    if quiet_min >= n:
        return (f"finalization deadlock: assemble is green and there has been no finalization heartbeat for {quiet_min:.0f} min "
                f"(limit {n:.0f}) in '{state.get('stage')}'")
    return None


def post_overrun(state, cfg, stage_since, now):
    """Tariq 2026-12-22: after assembly the only deadlock is no progress. A post-assembly stage (post:<name>) that runs far past
    its own budget is hung inside a call that never checks it - the job must not sit 'running': -> reason, else None."""
    stg = str(state.get("stage") or "")
    if not stg.startswith("post:"): return None
    from .pipeline import POST_STAGES
    budget = {k: b for k, _, b in POST_STAGES}.get(stg[5:])
    if budget is None: return None
    budget = float((cfg.get("post_stage_timeouts") or {}).get(stg[5:], budget))
    limit = budget + float(cfg.get("post_overrun_grace_s", 600))
    if now - stage_since > limit:
        return f"hung after assembly: '{stg}' has run {(now - stage_since) / 60:.0f} min, past its {budget / 60:.0f} min budget + grace"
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
        self.warned = {}    # jid -> log mtime of the quiet spell already flagged
        self.idle_since = None
        self.last_scan = 0.0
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
        for fj in list(self.flagged):   # Tariq 2026-12-22: a job the guard stopped ends FAILED with the exact reason
            st = self.studio.job(fj).state
            if st.get("status") in ("stopped", "paused") and st.get("stall"):
                why = (st.get("stall") or {}).get("reason") or "stall"
                self.studio.job(fj).save(status="error", error=f"Failed (stall guard) at '{st.get('stage')}': {why}"[:500])
                self.studio.job(fj).log(f"FAILED: stopped by the stall guard at '{st.get('stage')}': {why}")
                self.flagged.pop(fj, None)
        jid = self.studio.current
        if not jid:
            self.idle_tick(cfg, now)
            return
        self.idle_since = None
        j = self.studio.job(jid); s = j.state
        if s.get("status") != "running":
            return
        try: quiet = (now - (j.dir / "log.txt").stat().st_mtime) / 60
        except OSError: quiet = 0
        warn = float(cfg.get("stall_warn_minutes", 20))
        if quiet >= warn and self.warned.get(jid) != int((j.dir / "log.txt").stat().st_mtime):
            # spec 12-19 item 5: a quiet job is FLAGGED early - never a silent 90-minute hang
            self.warned[jid] = int((j.dir / "log.txt").stat().st_mtime)
            msg = (f"STALL WARNING: no log output for {quiet:.0f} min in '{s.get('stage')}' (flagged; stopped at "
                   f"{cfg.get('stall_quiet_minutes', 90)} min if still quiet)")
            j.log(msg); j.save(stall_warning=dict(reason=msg, at=now))
            try:
                from . import revisit
                revisit.plant(j.dir, stage=str(s.get("stage") or ""), rung="stall_guard", failure_class="timeout", reason=msg)
            except Exception:
                pass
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
        dead = finalization_deadlock(s, cfg, quiet)
        if dead:   # harness rule 3: flipped to failed NOW (the hung thread may never reach a safe point), then hard-stopped
            report(j.dir, s, dead)
            j.log(f"FAILED: {dead}"); j.save(status="error", stall=dict(reason=dead, at=now), error=f"Failed: {dead}"[:500])
            self.flagged[jid] = now + 10 ** 9
            self.studio.stop(jid)
            return
        reason = check(j.dir, s, cfg, w["offset"], w["since"], now) or post_overrun(s, cfg, w["since"], now)
        if not reason:
            return
        report(j.dir, s, reason)
        j.log(f"STALL GUARD: {reason}. Stopping this job (stall_report.md has the details); the queue moves on.")
        j.save(stall=dict(reason=reason, at=now), error=f"Stopped by the stall guard: {reason[:300]}")
        self.flagged[jid] = now
        self.studio.cancel_job(jid)


def stranded(jobs_dir, now, idle_min=15, crash_cool_min=30, days=3):
    """Spec 12-19 item 5 (no 8 h idle): jobs that should be running while the studio sits idle. -> [(jid, why, kind)]:
    kind "queued" (queued but not in the worker's queue: re-queue) or "crash_loop" (failed after its 3 crash retries, cooled
    down: one more automatic resume, then it stays flagged for the fix)."""
    out = []
    cut = time.strftime("%Y%m%d", time.localtime(now - days * 86400))
    for d in sorted(Path(jobs_dir).iterdir()) if Path(jobs_dir).is_dir() else []:
        if not d.is_dir() or d.name[:8] < cut: continue
        f = d / "state.json"
        try: st = json.loads(f.read_text(encoding="utf-8")); age = (now - f.stat().st_mtime) / 60
        except (OSError, ValueError): continue
        if st.get("status") == "queued" and age >= idle_min and not st.get("cancelled"):
            out.append((d.name, f"queued {age:.0f} min with nothing running", "queued"))
        elif (st.get("status") == "error" and int(st.get("auto_retries") or 0) >= 3 and not st.get("crash_resumed")
              and age >= crash_cool_min and not st.get("stall")):
            out.append((d.name, f"crash loop at '{st.get('retry_stage') or st.get('stage')}', cooled {age:.0f} min", "crash_loop"))
    return out


def _idle_tick(self, cfg, now):
    """Nothing running: after stall_idle_minutes, a stranded queued job is re-queued and a cooled crash-looped job gets one
    more automatic resume - each FLAGGED in its log and revisit. Checked every 5 min; never while the queue holds work."""
    if self.idle_since is None: self.idle_since = now
    if now - self.last_scan < 300: return
    self.last_scan = now
    # Tariq 2026-12-22: no silent fallback for a technical error - a broken queue (W-011: no qsize()) raises to _loop, which
    # prints it, instead of quietly skipping the idle watchdog every 5 minutes
    if self.studio.q.qsize(): return
    idle_min = float(cfg.get("stall_idle_minutes", 15))
    if (now - self.idle_since) / 60 < idle_min: return
    for jid, why, kind in stranded(self.studio.jobs_dir(), now, idle_min, float(cfg.get("crash_resume_cooldown_min", 30))):
        j = self.studio.job(jid)
        if kind == "crash_loop":
            j.save(status="queued", error="", auto_retries=0, crash_resumed=True)
            msg = f"IDLE WATCHDOG: {why}; one automatic resume from the saved state (flagged; a 4th crash stays failed for the fix)"
        else:
            msg = f"IDLE WATCHDOG: {why}; re-queued (flagged)"
        j.log(msg)
        try:
            from . import revisit
            revisit.plant(j.dir, stage="queue", rung="stall_guard", failure_class="timeout", reason=msg)
        except Exception:
            pass
        self.studio._enqueue(jid)
        self.idle_since = None
        return   # one at a time: the queue takes it from here


Guard.idle_tick = _idle_tick
