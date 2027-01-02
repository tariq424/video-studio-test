"""Per-job rung guard (owner, 2026-11-29: "have exception handlers for each rung which check the logs and retry if possible or
punt to the next rung. these silent failure and spins should be aggressively managed").

Every rung walk (explainer stills, the Director, the Short's shared picture walk) goes through one Guard per job:
  - a failure that reads as passing (429, rate limit, timeout, dropped connection) is retried once after a short pause, only
    when the attempt itself was quick (a slow rung is never run twice);
  - a rung that keeps failing for the same reason is switched OFF for the rest of the job, so the next rungs take over at once:
      * a setup failure (missing file, no source frame, module/key/quota missing): 2 identical failures;
      * any other identical reason, while the rung has not fired once in this job: 4;
      * a rung that has spent SPIN_SECS failing in this job without firing once (spinning wheels);
  - stock, source, illustration and card are never switched off (their failures depend on each beat's content; card is the
    floor and always fires).
The job's log gets one line when a rung goes off, with the reason, and a summary of time spent per rung.

Owner, 2026-11-30: "have the exception handler punt and disregard the rendition and punt to the next rung. this include runaway
renditions, bad renditions, ffmpeg errors. if fixable the handler should retry. I want to minimize the rendition time."
  - every rung attempt has a time budget (BUDGET, settings rung_budget_s {name: secs}); past it the attempt is a RUNAWAY: the
    processes it started (ffmpeg, Blender, Unreal, Chrome, node...) are killed, whatever it makes later is thrown away
    (abandoned()), and the next rung takes over at once. Two runaways of the same rung switch it off for the job;
  - a fixable render error (ffmpeg could not write/decode, out of GPU memory, a broken pipe) is retried once after a pause;
  - bad renditions (text blow-ups, collages, blank or broken clips, a picture that contradicts the story) are rejected by
    render_gate.py inside the walk and count as failures here."""
import re
import subprocess
import threading
import time
from collections import Counter, defaultdict

TRANSIENT = re.compile(r"(\b429\b|\b50[234]\b|rate.?limit|too many requests|timed? ?out|timeout|runaway|connection ?(reset|aborted|refused|error)|"
                       r"HTTPSConnection|temporar|ECONNRESET|remote end closed|try again)", re.I)
SYSTEMIC = re.compile(r"(can't read|cannot read|no such file|not found|no module|ModuleNotFound|ImportError|not installed|"
                      r"unauthori[sz]ed|\b401\b|\b403\b|quota|credits|api key|no source frame|not configured|not set up)", re.I)
# a render error that a second try usually gets past (owner 2026-11-30: "if fixable the handler should retry")
FIXABLE = re.compile(r"(moov atom not found|invalid data found|error while decoding|conversion failed|broken pipe|"
                     r"out of memory|CUDA error|cudaErrorMemory|resource temporarily unavailable|being used by another process|"
                     r"permission denied|not divisible by 2|end of file|unexpected eof|Remotion.*timeout|delayRender)", re.I)
NEVER_OFF = {"stock", "source", "illustration", "animated_still", "card"}
# seconds one attempt of a rung may take before it is a runaway (a normal attempt takes well under half of this)
BUDGET = {"source": 600, "stock": 900, "card": 0, "provenance": 120, "flow_batch": 300, "unreal": 480, "blender": 360, "motion": 300,
          "hyperframes": 300, "threejs": 300, "physics": 300, "physics_react": 330, "studio3d": 420, "illustration": 240, "stylized": 300, "static_image": 180, "imagebot": 300,
          "ai_image": 420, "chatgpt_chain": 420, "meta_chain": 420, "cloud": 420, "video": 330, "asset_bible": 330, "wangp": 600,
          "local_i2v_own_frame": 480, "marble": 600}
DEFAULT_BUDGET = 480
SPIN_SECS = 600
STREAK_N = 3          # slow failures in a row (after any earlier success) before a rung is off for the job
STREAK_SECS = 480     # or this many seconds of failures in a row
RETRY_PAUSE = 5.0
# 2026-12-09 (job 20261209_164758): three STAGE scenes rejected by the 3D check in the Short ("doesn't show the idea", "bare
# floor") switched the blender/STAGE rung off for the whole explainer. A quality rejection says the picture was wrong for THAT
# beat, not that the engine is broken: it never counts toward the breakdown limits above, only toward its own, longer streak.
QUALITY = re.compile(r"^bad (3D )?render:")
QUALITY_STREAK_N = 6
# owner-approved plan 2026-12-10 (Nvidia job: Blender 68.6 min for 7 pictures, switched off only after 6 rejections in a row;
# Three.js 6 min / 0, Meta 4.9 min / 0): slow rungs get a per-JOB time budget and a short switch-off streak
JOB_BUDGET = {"blender": 600, "threejs": 300, "meta_chain": 300, "studio3d": 600, "unreal": 600, "chatgpt_chain": 420,
              "wangp": 600, "marble": 600, "local_i2v_own_frame": 480}
QUALITY_STREAK = {"blender": 2, "threejs": 2, "studio3d": 2, "unreal": 2}
FAIL_STREAK = {"threejs": 2, "meta_chain": 2, "chatgpt_chain": 2, "studio3d": 2}
# job 20261210_010852: three.js said "no 3D scene fits" for two beats about a named person (the right call) and a timeout made
# it a 3rd failure in a row -> off for the job. A rung declining a beat it can't show is a decision, not a breakdown.
DECLINED = re.compile(r"^no (3D )?(scene|fit)|NO FIT|not a fit|^ImageBot batch picture is not here|^ImageBot clip is here", re.I)
# owner 2026-12-26: "no rungs ... should be turned off, unless a knock on its door shows closed. then we ignore it for the rest of
# the job. maybe mark it for postmortem later in downtime." A closed door (unreachable, offline, not signed in / set up, no key,
# quota spent, switched off) is known on the FIRST knock: the rung is off for this job at once and goes on the postmortem list
# (<jobs root>/rung_postmortem.jsonl); the next job knocks again.
CLOSED = re.compile(r"not reachable|unreachable|\boffline\b|not answering|debug port|not signed in|login wall|sign-?in needed|sign(ed)? ?in (first|again|required)|"
                    r"log ?in (required|expired)|unauthori[sz]ed|\b40[13]\b|quota|out of credits|no credits|not set up|"
                    r"not configured|no api key|api key (missing|invalid)|not installed|\bstills off\b|rung is off|"
                    r"\(\w+_on\)|ECONNREFUSED|connection refused", re.I)   # 12-26: an offline skip costs 0 s and must not switch ImageBot off for the job (a relaunch is picked up)
# owner 2026-12-31: failures that say the rung itself can't deliver on this job (a search that finds nothing, a scene engine
# that draws text instead of a scene) - twice in a row the same way and it is off. A picture that doesn't fit ONE beat
# ("does not show the harbour") is not one of them: the next beat may fit (12-26 rule: the door stays open).
TWICE = re.compile(r"found no downloadable|no_verified_match|no (usable )?results?\b|nothing found|\b0 candidates?\b|mostly text", re.I)
QUICK_MISS_S = 30.0
PER_PHRASE = {"stockfinder", "stock_exchange"}
NOMATCH = re.compile(r"found no downloadable|no_verified_match|no match|nothing found|\b0 candidates?\b", re.I)
RETRY_IF_UNDER = 120.0
TIMED_OUT = re.compile(r"timed? ?out|timeout|passed the \d+ ?s cap", re.I)


def norm(why):
    """A failure reason with the parts that differ per slot (numbers, paths, quotes) removed."""
    s = str(why or "").lower()
    s = re.sub(r"[a-z]:\\[^\s)'\"]*|/[^\s)'\"]+/[^\s)'\"]*", "<path>", s)
    s = re.sub(r"\d+(\.\d+)?", "#", s)
    s = re.sub(r"['\"].*?['\"]", "<q>", s)
    s = re.sub(r"\([^()]*\)", "(..)", s)   # 12-31: the per-beat description in brackets ("mostly text (A laptop...)") is not the reason
    return re.sub(r"\s+", " ", s).strip()[:90]


# a rung that has nothing to work with on this kind of beat (not a breakdown): 2 identical ones switch it off
NOFIT = re.compile(r"^no (?:physical motion|drawing fits|3d model|model) |\bto model\b|not a motion-rung template", re.I)

class Guard:
    def __init__(self):
        self.lock = threading.Lock()
        self.fails = defaultdict(Counter)
        self.fired = Counter()
        self.spent = Counter()          # seconds per rung, all outcomes
        self.fail_secs = Counter()      # seconds per rung spent on failures
        self.streak = Counter()         # failures in a row since the rung last fired
        self.streak_secs = Counter()    # seconds those failures took
        self.off = {}
        self.qstreak = Counter()        # quality-gate rejections in a row (never mixed with breakdowns)
        self.closed = {}                # rung -> why its door was closed this job (the postmortem list)
        self.last_key = {}              # 12-31: the last failure reason per rung, to spot the same failure twice in a row
        self.same_run = Counter()

    def blocked(self, name):
        with self.lock:
            return self.off.get(name)

    def transient(self, why):
        return bool(TRANSIENT.search(str(why or "")))

    def record(self, name, ok, why, secs):
        """-> a log line when this result switches the rung off, else None."""
        with self.lock:
            self.spent[name] += secs
            cap = JOB_BUDGET.get(name)
            if cap and name not in NEVER_OFF and name not in self.off and self.spent[name] >= cap:
                reason = f"its time budget for this job is used ({self.spent[name] / 60:.1f} of {cap / 60:.0f} min)"
                self.off[name] = f"off for this job ({reason})"
                if ok: self.fired[name] += 1
                return f"  RUNG OFF: {name} -> {reason}; the next rungs take over for the rest of this job"
            if ok:
                self.fired[name] += 1; self.streak[name] = 0; self.streak_secs[name] = 0; self.qstreak[name] = 0
                self.same_run[name] = 0; self.last_key.pop(name, None)
                return None
            if DECLINED.search(str(why or "")):
                return None   # counted neither way: the streak of real failures stays where it was
            if CLOSED.search(str(why or "")) and name not in NEVER_OFF and name not in self.off:
                self.off[name] = f"off for this job (door closed: {str(why)[:100]})"
                self.closed[name] = str(why)[:240]
                _postmortem(getattr(self, "job_dir", ""), name, why)
                return (f"  RUNG CLOSED: {name} -> {str(why)[:100]}; skipped for the rest of this job (knocked again next job; "
                        f"on the postmortem list)")
            if QUALITY.search(str(why or "")):
                self.qstreak[name] += 1
                if name in NEVER_OFF or name in self.off or self.qstreak[name] < QUALITY_STREAK.get(name, QUALITY_STREAK_N):
                    return None
                reason = f"{self.qstreak[name]} pictures in a row rejected by the quality check (last: {str(why)[:80]})"
                self.off[name] = f"off for this job ({reason})"
                return f"  RUNG OFF: {name} -> {reason}; the next rungs take over for the rest of this job"
            self.fail_secs[name] += secs; self.streak[name] += 1; self.streak_secs[name] += secs
            if name in NEVER_OFF or name in self.off:
                return None
            key = norm(why); self.fails[name][key] += 1; n = self.fails[name][key]
            self.same_run[name] = self.same_run[name] + 1 if self.last_key.get(name) == key else 1
            self.last_key[name] = key
            reason = None
            # owner 2026-12-31 (job 20261231_155900: Stock Finder missed 4 times, STAGE "mostly text" again and again): a rung
            # that failed twice in a row the same way is off for the job
            if str(why or "").startswith("runaway") and n >= 2:
                reason = f"{n} runaways (each stopped at its time budget)"
            elif SYSTEMIC.search(str(why or "")) and n >= 2:
                reason = f"{n} identical setup failures: {str(why)[:100]}"
            elif NOFIT.search(str(why or "")) and n >= 2 and not self.fired[name]:
                # Grok 12-16 (job 141425: physics "no physical motion to model" 4 times before it switched off): the SAME
                # "nothing here for this rung" reason twice, and the rung never fired this job
                reason = f"{n} identical 'nothing to make' failures and no success this job: {str(why)[:100]}"
            elif self.same_run[name] >= 2 and TWICE.search(str(why or "")) and not (
                    name in PER_PHRASE and NOMATCH.search(str(why or "")) and float(secs or 0) < QUICK_MISS_S):
                # owner 12-31 rule kept for misses that cost time. 2027-01-01 (nickel): two QUICK no-matches (70 s, then 4.5 s)
                # switched the Stock Finder off for the whole Short and 7 beats never asked; a quick no-match is that phrase's
                # answer, not a broken rung (the per-job call cap still bounds it)
                reason = f"failed twice in a row the same way: {str(why)[:100]}"
            elif n >= 4 and not self.fired[name]:
                reason = f"{n} identical failures and no success this job: {str(why)[:100]}"
            elif self.fail_secs[name] >= SPIN_SECS and not self.fired[name]:
                reason = f"{self.fail_secs[name] / 60:.0f} min spent failing and no success this job (last: {str(why)[:80]})"
            # owner 2026-11-30 ("where is the time sink ... why we spin our wheels"): the video rung fired 7 times, then failed
            # 14 times in a row at ~4.5 min each (Meta made nothing) and was never switched off because it HAD worked. A rung
            # whose last STREAK_N attempts all failed slowly, or that has failed for STREAK_SECS on end, is off for the job.
            if not reason and name in FAIL_STREAK and self.streak[name] >= FAIL_STREAK[name]:
                reason = f"{self.streak[name]} failures in a row (last: {str(why)[:80]})"
            if not reason and self.streak[name] >= STREAK_N and self.streak_secs[name] >= STREAK_N * 45:
                reason = f"{self.streak[name]} failures in a row ({self.streak_secs[name] / 60:.0f} min; last: {str(why)[:80]})"
            elif not reason and self.streak_secs[name] >= STREAK_SECS:
                reason = f"{self.streak_secs[name] / 60:.0f} min of failures in a row (last: {str(why)[:80]})"
            if not reason:
                return None
            self.off[name] = f"off for this job ({reason})"
            return f"  RUNG OFF: {name} -> {reason}; the next rungs take over for the rest of this job"

    def summary(self):
        with self.lock:
            rows = sorted(self.spent.items(), key=lambda kv: -kv[1])
            return ", ".join(f"{n} {s / 60:.1f} min ({self.fired[n]} fired)" for n, s in rows if s >= 1)


def _postmortem(job_dir, name, why):
    """One line per closed door: <jobs root>/rung_postmortem.jsonl (looked at in downtime). Never raises."""
    import json, os
    from pathlib import Path
    try:
        if not job_dir: return
        jd = Path(job_dir)
        root = jd.parent.parent if jd.parent.name.startswith("jobs") else jd
        if os.environ.get("PYTEST_CURRENT_TEST") and "videos_test" in str(root).lower(): return   # tests never touch the real list
        with open(root / "rung_postmortem.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "job": jd.name, "rung": name, "why": str(why)[:300]}) + "\n")
    except Exception:
        pass


_GUARDS = {}
_GLOCK = threading.Lock()


def for_job(job):
    """One guard per job folder for the life of this server process (a resumed job starts fresh)."""
    key = str(job or "")
    with _GLOCK:
        g = _GUARDS.get(key)
        if g is None:
            g = _GUARDS[key] = Guard()
        g.job_dir = key
        return g


def reset(job):
    with _GLOCK:
        _GUARDS.pop(str(job or ""), None)


# ------------------------------------------------------------------ runaway attempts
# Every process started from a thread that runs a rung attempt is remembered, so a runaway attempt's renders can be killed
# without touching anything else the server runs.
# The registry lives on the subprocess module, shared by every loaded copy of this module: the code can be imported as both
# studio.rung_guard and app.studio.rung_guard, and with two private registries the copy that installed the Popen hook
# recorded the processes while the other copy's guard found none to kill (FIX-FLAKY-RENDER-GATE-20261219).
_REG = subprocess.__dict__.setdefault("_vs_rung_watch", {"watch": {}, "abandoned": set(), "lock": threading.Lock()})
_WATCH = _REG["watch"]           # thread id -> [pid, ...] of processes it started
_ABANDONED = _REG["abandoned"]   # thread ids whose attempt ran past its budget: anything they make later is thrown away
_WLOCK = _REG["lock"]


def _make_hook(inner):
    """A Popen.__init__ that runs `inner` (the __init__ it replaces), then remembers the new process for the attempt thread."""
    def _popen_init(self, *a, **k):
        inner(self, *a, **k)
        try:
            tid = threading.get_ident()
            with _WLOCK:
                if tid in _WATCH: _WATCH[tid].append(self.pid)
                late = tid in _ABANDONED
            if late:   # started after its attempt ran past the budget (the guard's kill already happened): kill it now
                _kill_tree([self.pid])
        except Exception:
            pass
    _popen_init._vs_watch = True
    _popen_init._vs_inner = inner
    return _popen_init


def _ensure_hook():
    """(Re)install the Popen hook. Something that swaps subprocess.Popen.__init__ out (a library, a test double put back
    wrong) would otherwise leave a runaway attempt's processes unwatched, and they would outlive the guard. The hook wraps
    whatever __init__ is there now, so nothing it replaced stops working."""
    cur = subprocess.Popen.__init__
    if not getattr(cur, "_vs_watch", False):
        subprocess.Popen.__init__ = _make_hook(cur)


_ensure_hook()


def abandoned():
    """True inside an attempt that already ran past its budget (its result is no longer wanted)."""
    return threading.get_ident() in _ABANDONED


def check_live():
    """Called before a rung writes its result into the beat: an abandoned attempt must not overwrite a later rung's picture."""
    if abandoned():
        raise RuntimeError("abandoned: this attempt ran past its time budget")


def _kill_tree(pids):
    n = 0
    try:
        import psutil
    except ImportError:
        return 0
    for pid in pids:
        try:
            p = psutil.Process(pid)
            for c in p.children(recursive=True) + [p]:
                try: c.kill(); n += 1
                except Exception: pass
        except Exception:
            pass
    return n


def budget(name, cfg=None):
    over = ((cfg or {}).get("rung_budget_s") or {}) if isinstance((cfg or {}).get("rung_budget_s"), dict) else {}
    try: return float(over.get(name, BUDGET.get(name, DEFAULT_BUDGET)))
    except (TypeError, ValueError): return float(BUDGET.get(name, DEFAULT_BUDGET))


def timed(call, secs, name, log, label, stop=None):
    """call() in a worker thread with a time budget. -> (result, None) or (None, "runaway: ...") when it ran past the budget
    (its processes are killed and its late result is thrown away). Exceptions from call() are raised here."""
    stop = stop or (lambda: False)
    if not secs or secs <= 0:
        return call(), None
    box = {}
    _ensure_hook()
    from . import gpu_lock
    owner = threading.get_ident() if gpu_lock.held_by_me() else None

    def work():
        tid = threading.get_ident()
        with _WLOCK: _WATCH[tid] = []
        if owner is not None: gpu_lock.lend_to_me(owner)   # the walk holds the GPU; this attempt shares it
        try:
            box["r"] = call()
        except BaseException as e:   # handed to the caller
            box["e"] = e
        finally:
            gpu_lock.unlend()
            with _WLOCK:
                _WATCH.pop(tid, None); _ABANDONED.discard(tid)

    from . import made_with
    th = threading.Thread(target=made_with.run_in_copy(work), name=f"rung-{name}", daemon=True)   # the rung sees its prompt record
    th.start()
    deadline = time.time() + secs
    while th.is_alive():
        if stop():
            with _WLOCK:
                _ABANDONED.add(th.ident); pids = list(_WATCH.get(th.ident, []))
            _kill_tree(pids)
            th.join(0.5)
            raise RuntimeError("cancelled")
        left = deadline - time.time()
        if left <= 0:
            break
        th.join(min(0.25, left))
    if th.is_alive():
        with _WLOCK:
            _ABANDONED.add(th.ident); pids = list(_WATCH.get(th.ident, []))
        killed = _kill_tree(pids)
        try: gpu_lock._lent.pop(th.ident, None)   # C1 12-30: an abandoned worker no longer borrows the walk's GPU hold
        except Exception: pass
        log(f"{label}{name}: RUNAWAY - still rendering after {secs / 60:.1f} min (its budget); stopped "
            f"{killed} process(es), its result will be thrown away; the next rung takes over")
        th.join(20)
        return None, f"runaway: over its {secs:.0f}s budget; stopped"
    if "e" in box:
        raise box["e"]
    return box.get("r"), None


NO_RETRY = {"meta_chain"}


def run(guard, name, call, outcome, why_of, log, label, stop=lambda: False, cfg=None):
    """Run one rung through the guard. `call()` -> result; `outcome(result)` -> "fired" / "failed" / "skipped";
    `why_of(result)` -> reason. -> (result, off_reason). When the rung is off, call is not made and result is None.
    A runaway attempt comes back as ("failed", "runaway: ...", None)."""
    if guard is None:
        return call(), None
    off = guard.blocked(name)
    if off:
        return None, off
    limit = budget(name, cfg)

    def once():
        r, runaway = timed(call, limit, name, log, label, stop=stop)
        return ("failed", runaway, None) if runaway else r

    t0 = time.time()
    result = once()
    secs = time.time() - t0
    why = str(why_of(result) or "")
    # owner addendum 2026-12-19: meta_chain (Meta AI account, own allowance) - one failure = flag + move on, no retry loop
    # owner 2026-12-21: "it timed out then you could have moved on to the next beat and revisited". A timeout is never retried
    # on the spot (the retry waits out the same cap again); the failure is planted for the revisit pass and the ladder moves on.
    timed_out = bool(TIMED_OUT.search(why))
    if timed_out and outcome(result) == "failed":
        log(f"{label}{name}: {why[:100]}; marked for the revisit pass, moving on")
    if outcome(result) == "failed" and not timed_out and name not in NO_RETRY and not why.startswith("runaway") and not stop() and secs < RETRY_IF_UNDER and guard.transient(why):
        log(f"{label}{name}: transient failure ({why[:100]}); one backoff retry")
        time.sleep(RETRY_PAUSE)
        t1 = time.time(); result = once(); secs += time.time() - t1
    st = outcome(result)
    if st in ("fired", "failed"):
        msg = guard.record(name, st == "fired", why_of(result), secs)
        if msg:
            log(msg)
        if st == "failed" and getattr(guard, "job_dir", None):
            from . import revisit
            revisit.plant(guard.job_dir, beat_id=str(getattr(guard, "beat_id", "") or ""), rung=name,
                          failure_class=revisit.classify_failure(why), reason=why)
    return result, None
