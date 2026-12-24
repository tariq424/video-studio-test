"""RTOS-like pipeline scheduler (W-010; spec from Tariq via Koda, 2026-12-21). Design: SCHEDULER_DESIGN.md.

A small kernel on top of the shared GPU semaphore (gpu_lock):
  * priority classes P0 (breaking / manual urgent) .. P3 (maintenance); EDF on soft deadlines within a class
  * preemption only at a task's own safe points (ctx.safe_point): it saves a checkpoint, lets go of the GPU and is
    resumed later from that checkpoint - never killed, never mid-write
  * pend and come back: ctx.block(reason) frees the slot; deliver() makes the task ready again
  * aging: waiting P2/P3 tasks rise (to P1 at most) so background work runs; preemption compares BASE priorities, so
    aged work never preempts and P0 always does
  * admission: GPU work single-writer (one slot, held through gpu_lock across processes) behind a VRAM check; CPU /
    network work parallel up to cpu_slots
  * watchdog: heartbeats; the dispatcher sleeps until the earliest heartbeat expiry (event-driven, no polling loop); a
    stale task is STALLED, its log tail kept, its slot freed, retried once from its checkpoint, then FAILED with a report
  * metrics: JSONL events + summary() (wait, preemptions, checkpoint/resume cost, blocked reasons, throughput)

Task functions take a TaskContext and must resume from ctx.checkpoint (the same contract as the pipeline's stages:
finished work is recorded and skipped on the next run).
"""
import contextvars, itertools, json, math, os, threading, time, traceback
from collections import Counter
from pathlib import Path

P0, P1, P2, P3 = 0, 1, 2, 3
NAMES = {P0: "P0 urgent", P1: "P1 studio", P2: "P2 background", P3: "P3 maintenance"}
READY, RUNNING, BLOCKED, STALLED, DONE, FAILED = "ready", "running", "blocked", "stalled", "done", "failed"


class Preempted(Exception):
    """Raised by ctx.safe_point() when a higher-priority task wants the GPU (the checkpoint is already saved)."""


class Blocked(Exception):
    def __init__(self, reason, retry_after=None, ready_when=None, check_every=None):
        super().__init__(reason); self.reason = reason
        self.retry_after, self.ready_when, self.check_every = retry_after, ready_when, check_every


class Stalled(Exception):
    """Raised inside a run the watchdog has already written off (its retry owns the task now)."""


def job_class(state):
    """A Studio job's priority class from its state.json: Newsroom / urgent = P0, the owner's own jobs (hand, editor) = P1,
    background = P2, maintenance = P3."""
    s = state or {}
    p = str(s.get("priority") or "").lower()
    if s.get("newsroom") or p in ("newsroom", "urgent", "p0", "breaking"): return P0
    if p in ("background", "factory", "p2"): return P2
    if p in ("maintenance", "p3"): return P3
    return P1


_CUR = contextvars.ContextVar("sched_task", default=None)


def current():
    """The TaskContext of the task running in this thread, else None (code deep in a stage asks it for heartbeat / block)."""
    return _CUR.get()


def heartbeat():
    """Heartbeat for the task running in this thread (no-op outside a scheduled task)."""
    c = _CUR.get()
    if c is not None:
        try: c.heartbeat()
        except Stalled: pass


class Task:
    _ids = itertools.count(1)

    def __init__(self, fn, id=None, prio=P1, heavy=False, vram_gb=0.0, deadline=None, kind="studio", desc="", slot=None):
        """slot: an exclusive named slot (e.g. "job": one video at a time). heavy: the GPU slot (taken through the gpu object)."""
        self.id = id or f"t{next(self._ids)}"
        self.fn, self.prio, self.heavy, self.vram_gb = fn, int(prio), bool(heavy), float(vram_gb or 0)
        self.deadline, self.kind, self.desc, self.slot = deadline, kind, desc or self.id, slot
        self.stalled_exit = False; self.cancelled = False; self._timer = None
        self.state = READY; self.gen = 0
        self.checkpoint = {}; self.retries = 0; self.preemptions = 0; self.runs = 0
        self.submit_t = self.ready_since = None; self.wait_total = 0.0
        self.started_t = self.hb_t = None; self.gpu_waiting = False
        self.blocked_reason = ""; self.blocked_since = None; self.delivered = None; self._early_delivery = None
        self.result = None; self.error = ""; self.log = []; self.deadline_missed = False; self.vram_noted = False

    def view(self):
        return {"id": self.id, "prio": self.prio, "kind": self.kind, "state": self.state, "heavy": self.heavy, "slot": self.slot,
                "desc": self.desc, "blocked": self.blocked_reason or None, "blocked_since": self.blocked_since, "preemptions": self.preemptions, "retries": self.retries,
                "deadline": self.deadline, "checkpoint": dict(self.checkpoint)}


class TaskContext:
    def __init__(self, sched, task, gen):
        self.s, self.t, self.gen = sched, task, gen
        self.resumed = bool(task.checkpoint)
        self._t0 = sched.clock(); self._first = True

    @property
    def checkpoint(self): return self.t.checkpoint

    def _alive(self):
        if self.gen != self.t.gen: raise Stalled(self.t.id)

    def _progress(self):
        if self._first:
            self._first = False
            if self.resumed: self.s._metric("resume", self.t, cost_s=round(self.s.clock() - self._t0, 3))

    def heartbeat(self):
        self._alive()
        with self.s._cv: self.t.hb_t = self.s.clock()

    def log(self, msg):
        self.t.log.append(str(msg)); self.t.log[:] = self.t.log[-200:]

    def save(self, **state):
        """Record progress (the checkpoint a resume starts from). Persisted when the scheduler has a store."""
        self._alive(); self._progress()
        t0 = self.s.clock()
        self.t.checkpoint.update(state)
        self.s._persist(self.t)
        self.heartbeat()
        return self.s.clock() - t0

    def safe_point(self, **state):
        """A point where stopping loses nothing: save state, then yield to a higher-priority task if one waits."""
        cost = self.save(**state) if state else (self.heartbeat() or 0.0)
        by = self.s.should_yield(self.t)
        if by:
            self.s._metric("preempt", self.t, by=by, checkpoint_cost_s=round(cost, 4))
            self.t.preempt_logged = True
            raise Preempted(by)

    def block(self, reason, retry_after=None, ready_when=None, check_every=None, **state):
        """Wait for something outside (Koda stock, QC, network, a helper): the slot is freed; deliver() resumes the task.
        retry_after (s): deliver on a timer. ready_when(): a cheap check of the outside state, run every check_every s
        (on a timer, never by a spinning thread); the task is delivered when it returns true."""
        if state: self.save(**state)
        raise Blocked(reason, retry_after, ready_when, check_every)

    def should_yield(self):
        """-> who this task should yield its slot / the GPU to, else None (for safe points that raise their own exception)."""
        return self.s.should_yield(self.t)

    def others_ready(self):
        """True when another task waits for the same slot (or the GPU): a wait here would hold it up."""
        return self.s.others_ready(self.t)

    def delivery(self):
        return self.t.delivered


class LocalGpu:
    """An in-process GPU slot shared by several schedulers (tests; or one process hosting Studio and Factory work). It honours
    the want board like gpu_lock does: a free slot is not taken while another owner wants it at a higher priority."""

    def __init__(self, board=None):
        self.board = board; self._cv = threading.Condition(); self.holder = None

    def acquire(self, owner, prio, desc="gpu", timeout=None, on_wait=None):
        end = None if timeout is None else time.time() + timeout
        with self._cv:
            while self.holder is not None or (self.board and self.board.higher_than(owner, prio)):
                left = None if end is None else end - time.time()
                if left is not None and left <= 0: return False
                self._cv.wait(timeout=left if left is not None else 1.0)
            self.holder = (owner, desc); return True

    def release(self, owner):
        with self._cv:
            if self.holder and self.holder[0] == owner: self.holder = None
            self._cv.notify_all()

    def poke(self):
        with self._cv: self._cv.notify_all()


class MemoryBoard:
    """The GPU want board in memory: owner -> {prio, desc, t}."""

    def __init__(self, gpu=None):
        self._w = {}; self._lk = threading.Lock(); self.gpu = gpu

    def post(self, owner, prio, desc=""):
        with self._lk: self._w[owner] = {"owner": owner, "prio": int(prio), "desc": desc, "t": time.time()}
        if self.gpu: self.gpu.poke()

    def clear(self, owner):
        with self._lk: self._w.pop(owner, None)
        if self.gpu: self.gpu.poke()

    def higher_than(self, owner, prio):
        with self._lk:
            best = min((w for o, w in self._w.items() if o != owner and w["prio"] < prio), key=lambda w: w["prio"], default=None)
        return dict(best) if best else None


class FileGpu:
    """The real machine-wide GPU (gpu_lock + its want board file). Thread-owned: acquire and release in the task's thread."""

    def acquire(self, owner, prio, desc="gpu", timeout=None, on_wait=None):
        from . import gpu_lock
        return gpu_lock.acquire(desc=desc, timeout=timeout, prio=prio, owner=owner, on_wait=on_wait)

    def release(self, owner):
        from . import gpu_lock
        if gpu_lock.held_by_me(): gpu_lock.release()


class FileBoard:
    def post(self, owner, prio, desc=""):
        from . import gpu_lock; gpu_lock.post_want(prio, desc, owner=owner)

    def clear(self, owner):
        from . import gpu_lock; gpu_lock.clear_want(owner=owner)

    def higher_than(self, owner, prio):
        from . import gpu_lock; return gpu_lock.higher_want_elsewhere(prio, owner=owner)


_nv_cache = [0.0, None]


def nvidia_free_gb():
    """Free VRAM in GB from nvidia-smi (cached 10 s), or None when unknown (then nothing is refused for VRAM)."""
    if time.time() - _nv_cache[0] < 10: return _nv_cache[1]
    v = None
    try:
        import subprocess
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=5,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        v = round(min(float(x) for x in out.split() if x.strip()) / 1024, 2)
    except Exception:
        v = None
    _nv_cache[:] = [time.time(), v]
    return v


def vram_admit(need_gb, wait_s=120.0, log=print, probe=None, sleep=time.sleep, every=10.0, no_progress_s=20.0):
    """Admission before GPU work takes the lock: wait (bounded, heartbeating) until need_gb of VRAM is free - something that
    does not use the lock (an Ollama model, a WanGP leftover) may still hold it. -> True when admitted; after wait_s the work
    goes on anyway (never a deadlock: the stage's own out-of-memory fallbacks still apply). A hold that is not shrinking
    (free VRAM up by less than 0.25 GB over no_progress_s) is a resident model, not work about to finish: waiting longer
    cannot help, so the work goes on at once instead of idling the whole wait_s (23 Dec: a 2-minute idle per job)."""
    probe = probe or nvidia_free_gb
    free = probe()
    if not need_gb or free is None or free >= need_gb: return True
    log(f"Admission: {free:.1f} GB VRAM free, {need_gb:.0f} GB wanted; waiting up to {wait_s:.0f}s for it to free up")
    waited, mark, mark_t = 0.0, free, 0.0
    while waited < float(wait_s):
        sleep(every); heartbeat(); waited += every
        free = probe()
        if free is None or free >= need_gb:
            log(f"Admission: {free if free is not None else '?'} GB VRAM free; going on"); return True
        if free >= mark + 0.25: mark, mark_t = free, waited
        elif waited - mark_t >= float(no_progress_s):
            log(f"Admission: VRAM steady at {free:.1f} GB for {waited - mark_t:.0f}s (a resident hold); going on - "
                f"the stage's own fallbacks handle an out-of-memory")
            return False
    log(f"Admission: VRAM still short ({free:.1f} GB); going on - the stage's own fallbacks handle an out-of-memory")
    return False


class Scheduler:
    def __init__(self, owner=None, gpu=None, board=None, clock=time.time, cpu_slots=3, aging_step_s=600.0, stale_s=600.0,
                 vram_free=None, vram_recheck_s=30.0, metrics_path=None, store_dir=None, log_tail=None, on_report=None,
                 gpu_wait_hb_s=None, on_stall=None, stall_wait_exit=False):
        """on_stall(task): asked to stop a stalled run (e.g. Studio's hard stop). stall_wait_exit: keep the stalled task's
        slot until that run has really ended, then retry - for work that must never run twice at once (a job's folder)."""
        self.owner = owner or str(os.getpid())
        self.gpu = gpu if gpu is not None else FileGpu()
        self.board = board if board is not None else (FileBoard() if isinstance(self.gpu, FileGpu) else None)
        self.clock, self.cpu_slots = clock, max(1, int(cpu_slots))
        self.aging_step_s, self.stale_s = float(aging_step_s), float(stale_s)
        self.vram_free, self.vram_recheck_s = vram_free, float(vram_recheck_s)
        self.metrics_path = Path(metrics_path) if metrics_path else None
        self.store_dir = Path(store_dir) if store_dir else None
        self.log_tail, self.on_report = log_tail, on_report
        self.on_stall, self.stall_wait_exit = on_stall, bool(stall_wait_exit)
        self.gpu_wait_hb_s = gpu_wait_hb_s or max(0.05, min(10.0, self.stale_s / 3))
        self.tasks = {}; self.events = []
        self._cv = threading.Condition(threading.RLock())
        self._gpu_task = None; self._stop = False; self._want = None
        self._t_first = None; self._gpu_busy = 0.0; self._gpu_since = None
        self._th = threading.Thread(target=self._loop, daemon=True, name=f"scheduler-{self.owner}")
        self._th.start()

    # ------------------------------------------------------------------ public
    def submit(self, task, resume=True):
        """Queue a task. resume: pick up a checkpoint left by an earlier run (a crash or restart) from the store."""
        with self._cv:
            old = self.tasks.get(task.id)
            if old is not None and old.state in (READY, RUNNING, BLOCKED, STALLED):
                if old.state == BLOCKED: self._unblock(old, {"resubmitted": True})
                old.prio = task.prio; old.deadline = task.deadline
                self._cv.notify_all(); return old
            now = self.clock()
            if resume and not task.checkpoint:
                task.checkpoint = self._load(task.id)
            task.state = READY; task.submit_t = task.ready_since = now
            if self._t_first is None: self._t_first = now
            self.tasks[task.id] = task
            self._metric("submit", task, resumed=bool(task.checkpoint))
            self._cv.notify_all()
        return task

    def deliver(self, task_id, **data):
        """What a blocked task waited for has arrived: it becomes ready and resumes from its checkpoint."""
        with self._cv:
            t = self.tasks[task_id]
            if t.state == BLOCKED:
                self._unblock(t, data)
            elif t.state in (RUNNING, READY):
                t._early_delivery = data   # arrived before the task finished blocking: it goes straight back to ready
            self._cv.notify_all()

    def cancel(self, task_id, why="cancelled"):
        """Drop a READY or BLOCKED task (a running one is stopped by its own code). Logged, never silent."""
        with self._cv:
            t = self.tasks.get(task_id)
            if t is None or t.state not in (READY, BLOCKED): return False
            self._stop_timer(t)
            t.state = DONE; t.cancelled = True; t.result = why
            if t.ready_since is not None: t.wait_total += self.clock() - t.ready_since; t.ready_since = None
            self._metric("cancel", t, why=why); self._cv.notify_all(); return True

    def views(self):
        with self._cv:
            now = self.clock()
            return [dict(t.view(), eff_prio=self.effective_prio(t, now)) for t in
                    sorted(self.tasks.values(), key=lambda t: (t.state != RUNNING, t.state != READY, t.state != BLOCKED, t.submit_t or 0))]

    def others_ready(self, t):
        with self._cv:
            return any(u is not t and u.state == READY and ((t.heavy and u.heavy) or (t.slot and u.slot == t.slot))
                       for u in self.tasks.values())

    def kick(self):
        with self._cv: self._cv.notify_all()

    def stop(self):
        with self._cv: self._stop = True; self._cv.notify_all()
        if self.board: self.board.clear(self.owner)

    def effective_prio(self, t, now=None):
        if t.prio < P2 or self.aging_step_s <= 0: return t.prio
        now = self.clock() if now is None else now
        waited = t.wait_total + ((now - t.ready_since) if t.state == READY and t.ready_since is not None else 0.0)
        return max(P1, t.prio - int(waited // self.aging_step_s))

    def should_yield(self, t):
        """-> who t should yield the GPU to (a description), else None. Only GPU holders are preempted, only by a strictly
        higher BASE priority: aged work never preempts."""
        if not t.heavy and not t.slot: return None
        with self._cv:
            u = min((u for u in self.tasks.values() if u.state == READY and u.prio < t.prio
                     and ((t.heavy and u.heavy) or (t.slot and u.slot == t.slot))),
                    key=lambda u: u.prio, default=None)
            if u: return f"{u.desc} ({NAMES[u.prio]})"
        if self.board and t.heavy:
            w = self.board.higher_than(self.owner, t.prio)
            if w: return f"{w.get('desc') or w.get('owner')} (P{w['prio']}, elsewhere)"
        return None

    def wait_idle(self, timeout=10.0):
        """Wait until nothing is ready or running (blocked tasks may remain). -> True when idle."""
        end = time.time() + timeout
        with self._cv:
            while any(t.state in (READY, RUNNING) for t in self.tasks.values()):
                left = end - time.time()
                if left <= 0: return False
                self._cv.wait(timeout=min(left, 0.5))
        return True

    def wait_state(self, task_id, states, timeout=10.0):
        states = (states,) if isinstance(states, str) else tuple(states)
        end = time.time() + timeout
        with self._cv:
            while self.tasks[task_id].state not in states:
                left = end - time.time()
                if left <= 0: return False
                self._cv.wait(timeout=min(left, 0.5))
        return True

    def summary(self):
        with self._cv:
            ev = list(self.events); now = self.clock()
            done = [t for t in self.tasks.values() if t.state == DONE]
            ends = [e["t"] for e in ev if e["ev"] in ("done", "fail")]
            span = (max(ends) - self._t_first) if ends and self._t_first is not None else 0.0
            waits = [e["wait_s"] for e in ev if e["ev"] == "start"]
            busy = self._gpu_busy + ((now - self._gpu_since) if self._gpu_since is not None else 0.0)
            return {"done": len(done), "failed": sum(t.state == FAILED for t in self.tasks.values()),
                    "blocked_now": sum(t.state == BLOCKED for t in self.tasks.values()),
                    "makespan_s": round(span, 3), "throughput_per_h": round(len(done) / span * 3600, 2) if span > 0 else None,
                    "mean_wait_s": round(sum(waits) / len(waits), 3) if waits else 0.0, "max_wait_s": round(max(waits), 3) if waits else 0.0,
                    "preemptions": sum(e["ev"] == "preempt" for e in ev),
                    "checkpoint_cost_s": round(sum(e.get("checkpoint_cost_s", 0) for e in ev if e["ev"] == "preempt"), 4),
                    "resume_cost_s": round(sum(e.get("cost_s", 0) for e in ev if e["ev"] == "resume"), 4),
                    "blocked_reasons": dict(Counter(e["reason"] for e in ev if e["ev"] == "block")),
                    "deadline_misses": sum(e["ev"] == "deadline_miss" for e in ev),
                    "stalls": sum(e["ev"] == "stall" for e in ev),
                    "gpu_busy_s": round(busy, 3), "gpu_busy_share": round(busy / span, 3) if span > 0 else None}

    # ------------------------------------------------------------------ kernel
    def _key(self, now):
        return lambda t: (self.effective_prio(t, now), t.deadline if t.deadline is not None else math.inf, t.submit_t, t.id)

    def _loop(self):
        with self._cv:
            while not self._stop:
                now = self.clock()
                self._watchdog(now); self._deadlines(now); self._dispatch(now); self._sync_want()
                self._cv.wait(timeout=self._next_wake(now))

    def _next_wake(self, now):
        t = []
        for x in self.tasks.values():
            if x.state == RUNNING and x.hb_t is not None and self.stale_s > 0: t.append(x.hb_t + self.stale_s)
            if x.state == READY and x.deadline is not None and not x.deadline_missed: t.append(x.deadline)
            if x.state == READY and x.heavy and x.vram_noted: t.append(now + self.vram_recheck_s)
            if x.state == READY and x.prio >= P2 and self.aging_step_s > 0: t.append(now + self.aging_step_s)
        if self.board and self._want is not None: t.append(now + self.gpu_wait_hb_s)   # keep our posted want fresh
        return None if not t else max(0.01, min(t) - now)

    def _dispatch(self, now):
        running_light = sum(1 for t in self.tasks.values() if t.state == RUNNING and not t.heavy and not t.slot)
        heavy_tried = False
        busy_slots = {t.slot for t in self.tasks.values() if t.slot and (t.state == RUNNING or (t.state == STALLED and t.stalled_exit))}
        tried_slots = set()
        for t in sorted((t for t in self.tasks.values() if t.state == READY), key=self._key(now)):
            if t.slot:
                if t.slot in busy_slots or t.slot in tried_slots: continue
                tried_slots.add(t.slot)
                if t.heavy and (heavy_tried or self._gpu_task is not None): continue
                if t.heavy: heavy_tried = True
                busy_slots.add(t.slot); self._start(t, now)
            elif t.heavy:
                if heavy_tried or self._gpu_task is not None: continue
                heavy_tried = True   # only the best heavy candidate: a VRAM wait never lets a lower one jump the line
                if t.vram_gb and self.vram_free:
                    free = self.vram_free()
                    if free is not None and free < t.vram_gb:
                        if not t.vram_noted:
                            t.vram_noted = True
                            self._metric("admission_wait", t, need_gb=t.vram_gb, free_gb=free)
                        continue
                t.vram_noted = False
                self._start(t, now)
            else:
                if running_light >= self.cpu_slots: continue
                running_light += 1; self._start(t, now)

    def _start(self, t, now):
        wait = now - t.ready_since if t.ready_since is not None else 0.0
        t.wait_total += wait; t.ready_since = None
        t.state = RUNNING; t.runs += 1; t.gen += 1; t.started_t = t.hb_t = now
        if t.heavy:
            self._gpu_task = t; self._gpu_since = now
        self._metric("start", t, wait_s=round(wait, 3), run=t.runs, resumed=bool(t.checkpoint), eff_prio=self.effective_prio(t, now))
        threading.Thread(target=self._run_task, args=(t, t.gen), daemon=True, name=f"task-{t.id}").start()

    def _free_gpu_slot(self, t):
        if self._gpu_task is t:
            self._gpu_task = None
            if self._gpu_since is not None: self._gpu_busy += self.clock() - self._gpu_since
            self._gpu_since = None

    def _run_task(self, t, gen):
        ctx = TaskContext(self, t, gen); got = False; out = None
        tok = _CUR.set(ctx)
        try:
            if t.heavy:
                with self._cv: t.gpu_waiting = True; self._sync_want()
                while not got:
                    if gen != t.gen: raise Stalled(t.id)
                    got = self.gpu.acquire(self.owner, t.prio, desc=f"{self.owner}:{t.desc}", timeout=self.gpu_wait_hb_s)
                    with self._cv:
                        t.hb_t = self.clock()   # waiting for the GPU is alive, not stalled
                        if got: t.gpu_waiting = False; self._sync_want()
                        else: self._sync_want()
            out = ("done", t.fn(ctx))
        except Preempted as e: out = ("preempted", str(e))
        except Blocked as e: out = ("blocked", e.reason, e)
        except Stalled: out = ("stalled_exit", "")
        except Exception as e: out = ("error", f"{type(e).__name__}: {e}", traceback.format_exc()[-1500:])
        finally:
            _CUR.reset(tok)
            if got:
                try: self.gpu.release(self.owner)
                except Exception: pass
            with self._cv:
                t.gpu_waiting = False
                if gen == t.gen and t.state == RUNNING: self._finish(t, out)
                elif gen == t.gen and t.state == STALLED and t.stalled_exit: self._after_stall(t)
                self._sync_want()
                self._cv.notify_all()

    def _finish(self, t, out):
        now = self.clock(); kind = out[0]
        self._free_gpu_slot(t)
        if kind == "done":
            t.state = DONE; t.result = out[1]
            self._metric("done", t, run_s=round(now - t.started_t, 3), total_s=round(now - t.submit_t, 3), wait_s=round(t.wait_total, 3))
            if t.deadline is not None and now > t.deadline and not t.deadline_missed:
                t.deadline_missed = True; self._metric("deadline_miss", t, late_s=round(now - t.deadline, 3), phase="finished")
            self._drop_store(t)
        elif kind == "preempted":
            if not getattr(t, "preempt_logged", False):   # a task that yielded on its own (Studio's stage boundary) - counted here
                self._metric("preempt", t, by=out[1])
            t.preempt_logged = False
            t.preemptions += 1; t.state = READY; t.ready_since = now
        elif kind == "blocked":
            t.state = BLOCKED; t.blocked_reason = out[1]; t.blocked_since = now
            b = out[2] if len(out) > 2 else None
            self._metric("block", t, reason=out[1], **({"retry_after": b.retry_after} if b and b.retry_after else {}))
            if t._early_delivery is not None: self._unblock(t, t._early_delivery)
            elif b is not None and (b.retry_after or b.ready_when): self._arm(t, b)
        elif kind == "error":
            t.state = FAILED; t.error = out[1]; t.log.append(out[2])
            self._metric("fail", t, error=out[1][:300])
            self._report(t, f"{t.desc} failed: {out[1][:300]}")

    def _arm(self, t, b):
        """A timer (not a thread that spins) delivers the task: after retry_after, or once ready_when() is true."""
        every = float(b.check_every or b.retry_after or 30.0)

        def fire(gen=t.gen):
            ok = True
            if b.ready_when is not None:
                try: ok = bool(b.ready_when())
                except Exception: ok = True   # a broken check never strands the task
            with self._cv:
                if t.state != BLOCKED or t.gen != gen: return
                if ok: self._unblock(t, {"timer": True}); self._cv.notify_all()
                else: self._arm(t, b)

        self._stop_timer(t)
        t._timer = threading.Timer(float(b.retry_after) if b.retry_after and b.ready_when is None else every, fire)
        t._timer.daemon = True; t._timer.start()

    def _stop_timer(self, t):
        if t._timer is not None:
            try: t._timer.cancel()
            except Exception: pass
            t._timer = None

    def _unblock(self, t, data):
        self._stop_timer(t)
        now = self.clock()
        self._metric("deliver", t, reason=t.blocked_reason, blocked_s=round(now - (t.blocked_since or now), 3))
        t.delivered = data or True; t._early_delivery = None
        t.state = READY; t.ready_since = now; t.blocked_reason = ""; t.blocked_since = None

    def _watchdog(self, now):
        for t in list(self.tasks.values()):
            if t.state != RUNNING or t.hb_t is None or self.stale_s <= 0 or now - t.hb_t < self.stale_s: continue
            tail = list(t.log[-20:])
            if self.log_tail:
                try: tail.append(str(self.log_tail(t))[-2000:])
                except Exception: pass
            t.stall_tail = "\n".join(tail)[-2000:]; t.stall_quiet = now - t.hb_t
            self._metric("stall", t, quiet_s=round(now - t.hb_t, 3), tail=t.stall_tail)
            if self.on_stall:
                try: self.on_stall(t)
                except Exception: pass
            if self.stall_wait_exit:   # the slot is released once the stopped run has really ended (_after_stall)
                t.state = STALLED; t.stalled_exit = True
                continue
            t.gen += 1   # the stalled run is written off: anything it does from now on raises Stalled and is ignored
            self._free_gpu_slot(t)
            self._retry_or_fail(t, now)

    def _after_stall(self, t):
        t.stalled_exit = False; t.gen += 1
        self._free_gpu_slot(t)
        self._retry_or_fail(t, self.clock())

    def _retry_or_fail(self, t, now):
        if t.retries < 1:
            t.retries += 1; t.state = READY; t.ready_since = now
            self._metric("retry", t, from_checkpoint=dict(t.checkpoint))
        else:
            t.state = FAILED; t.error = f"stalled twice (no heartbeat for {getattr(t, 'stall_quiet', 0):.0f}s)"
            self._metric("fail", t, error=t.error)
            self._report(t, f"{t.desc} stalled twice; last log:\n" + getattr(t, "stall_tail", ""))

    def _deadlines(self, now):
        for t in self.tasks.values():
            if t.state in (READY, BLOCKED) and t.deadline is not None and now > t.deadline and not t.deadline_missed:
                t.deadline_missed = True   # logged, never dropped: it still runs
                self._metric("deadline_miss", t, late_s=round(now - t.deadline, 3), phase=t.state)

    def _sync_want(self):
        if not self.board: return
        ws = [t for t in self.tasks.values() if t.heavy and (t.state == READY or (t.state == RUNNING and t.gpu_waiting))]
        top = min(ws, key=lambda t: t.prio, default=None)
        want = (top.prio, top.desc) if top else None
        if want is None:
            if self._want is not None: self.board.clear(self.owner)
        else:
            self.board.post(self.owner, want[0], want[1])   # re-posted each time: refreshes the board's timestamp
        self._want = want

    # ------------------------------------------------------------------ metrics / store
    def _metric(self, ev, t, **kw):
        e = {"t": round(self.clock(), 3), "ev": ev, "task": t.id, "kind": t.kind, "prio": t.prio, **kw}
        self.events.append(e)
        if self.metrics_path: metric_line(self.metrics_path, e)

    def _report(self, t, text):
        if self.on_report:
            try: self.on_report(t, text)
            except Exception: pass

    def _ckpt_file(self, tid):
        return self.store_dir / f"{''.join(c if c.isalnum() or c in '-_' else '_' for c in tid)}.ckpt.json"

    def _persist(self, t):
        if not self.store_dir: return
        self.store_dir.mkdir(parents=True, exist_ok=True)
        p = self._ckpt_file(t.id); tmp = p.with_name(p.name + f".{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(t.checkpoint, indent=1), encoding="utf-8"); os.replace(tmp, p)

    def _load(self, tid):
        if not self.store_dir: return {}
        try: return json.loads(self._ckpt_file(tid).read_text(encoding="utf-8")) or {}
        except Exception: return {}

    def _drop_store(self, t):
        if self.store_dir:
            try: self._ckpt_file(t.id).unlink()
            except OSError: pass


_mlock = threading.Lock()


def metric_line(path, ev):
    """Append one metrics event (JSONL). Never raises."""
    try:
        p = Path(path); p.parent.mkdir(parents=True, exist_ok=True)
        with _mlock, open(p, "a", encoding="utf-8") as f: f.write(json.dumps(ev) + "\n")
    except Exception:
        pass
