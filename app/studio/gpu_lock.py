"""Machine-wide GPU barrier for Video Studio (design: DeepSeek round 1-2 via ai-exchange, fixes by Claude).

One GPU user at a time across every process (live 42020, test copies, QC scripts). Byte-range lock on a file
(msvcrt on Windows, fcntl elsewhere): the OS frees it when the holder process exits, so a crash never leaves a stale
lock. Metadata (holder pid/desc/since) is display-only; the OS lock is the truth.
Claude fixes over the DeepSeek draft: Windows LK_LOCK gives up after ~10 s, so acquire() polls LK_NBLCK; re-entrant
per thread with a count (nested holders no longer deadlock or release early); force-release never deletes the file.
CLI (for the WanGP watchdog):  python -m studio.gpu_lock status | force-release
"""
import argparse, contextlib, contextvars, json, os, threading, time
from pathlib import Path

if os.name == "nt":
    import msvcrt
else:
    import fcntl

_rl = threading.RLock()          # in-process: one owning thread at a time, re-entrant
_fh = None; _owner = None; _depth = 0; _desc = ""; _since = 0.0
# 2026-11-30: a rung attempt runs in a worker thread (rung_guard time budget) while the walk's own thread already holds the GPU.
# The worker borrows that hold: its nested holder() is a no-op instead of waiting on its own process forever (STAGE runaways).
_lent = {}   # worker thread id -> owner thread id
# owner 2026-12-14: never sit waiting on the GPU while other work can go on. A stage that runs "GPU-light" (the conveyor while
# the Factory or another process holds the GPU) sets this: every acquire()/holder() inside it - its rung threads too, via the
# copied context - waits at most this many seconds, then gives up (holder() raises GpuBusy) so the walk takes the next rung.
_YIELD = contextvars.ContextVar("gpu_yield", default=None)


_GAVE = contextvars.ContextVar("gpu_gave_up", default=None)   # a list a beat watches: who gave up on the busy GPU


TIMING_HOOK = None   # 2026-12-30 (Dot's spec B): fn(kind, desc, seconds) - the waterfall's GPU wait / hold; set per job by the pipeline


def _timing(kind, desc, secs):
    if TIMING_HOOK is not None and secs >= 1:
        try: TIMING_HOOK(kind, desc, round(secs, 1))
        except Exception: pass


def watch_give_ups():
    """A fresh list (shared with this context's rung threads) that records every GPU-light give-up from now on."""
    box = []; _GAVE.set(box); return box


def light_skip(what):
    """For GPU work that does not take this lock itself (WanGP, Blender Cycles): True - and the give-up is recorded - while
    GPU-light mode is on, so the caller skips it and the walk takes the next rung."""
    if _YIELD.get() is None: return False
    if _GAVE.get() is not None: _GAVE.get().append(what)
    return True


BUSY = "GPU busy (another job); skipped, beat marked for a revisit"


class GpuDeferred(RuntimeError):
    """A local GPU model call (the Ollama vision check) put off because another process holds the GPU (review VS-001)."""


def local_model_or_defer(what):
    """Call before a local GPU model request that does not take this lock (Ollama). In GPU-light mode, while another process
    holds the GPU, raise GpuDeferred (recorded as a give-up) instead of loading a model beside its work."""
    if _YIELD.get() is None or held_by_me(): return
    b = busy_elsewhere()
    if b is None: return
    if _GAVE.get() is not None: _GAVE.get().append(what)
    raise GpuDeferred(f"GPU busy ({b.get('desc') or 'another job'}); {what} deferred")


class GpuBusy(RuntimeError):
    pass


def set_yield(wait):
    """Turn GPU-light mode on (seconds to wait) or off (None) for this thread's context."""
    _YIELD.set(None if wait is None else float(wait))


def yield_wait():
    return _YIELD.get()


def busy_elsewhere():
    """The holder's metadata when ANOTHER PROCESS holds the GPU, else None. Any thread of this process counts as ours here
    (review VS-R01): acquire() still serialises threads; this only answers "is another app on the GPU"."""
    st = status()
    return st if st.get("held") and not st.get("mine") else None


def lend_to_me(owner_tid):
    # 2026-12-08 (parallel beats): a beat worker borrows the walk's hold, and a rung worker inside it borrows from the beat
    # worker - lending follows the chain back to the thread that really holds the GPU
    _lent[threading.get_ident()] = _lent.get(owner_tid, owner_tid)


def unlend():
    _lent.pop(threading.get_ident(), None)


def _borrowed():
    o = _lent.get(threading.get_ident())
    return o is not None and o == _owner


def lock_path():
    p = os.environ.get("GPU_LOCK_FILE")
    if not p:
        try:
            from . import config
            p = config.load().get("gpu_lock_file")
        except Exception:
            p = None
    return Path(p or r"F:\code\gpu.lock")


def meta_path():
    p = lock_path(); return p.with_name(p.name + ".json")


def _write_meta(d):
    p = meta_path(); p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    for _ in range(40):
        try: os.replace(tmp, p); return
        except PermissionError: time.sleep(0.05)


def _read_meta():
    try: return json.loads(meta_path().read_text(encoding="utf-8")) or {}
    except Exception: return {}


def _open():
    p = lock_path(); p.parent.mkdir(parents=True, exist_ok=True)
    fh = open(p, "a+b")
    fh.seek(0, os.SEEK_END)
    if fh.tell() == 0: fh.write(b"\0"); fh.flush()
    return fh


def _try_lock(fh):
    fh.seek(0)
    try:
        if os.name == "nt": msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else: fcntl.lockf(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB, 1, 0)
        return True
    except OSError:
        return False


def _unlock(fh):
    fh.seek(0)
    try:
        if os.name == "nt": msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else: fcntl.lockf(fh.fileno(), fcntl.LOCK_UN, 1, 0)
    except OSError:
        pass


# ---- W-010 pipeline scheduler: the GPU want board (SCHEDULER_DESIGN.md). A process waiting for the GPU posts its priority
# (0 = urgent .. 3 = maintenance) in gpu.lock.wants.json; a holder checks higher_want_elsewhere() at its safe points and
# yields, and acquire(prio=...) leaves a free lock to a live, strictly more urgent waiter. Calls without prio are unchanged.
WANT_TTL_S = 120.0
POLL_HOOK = None   # called on every wait poll (the scheduler's heartbeat: waiting for the GPU is not a stall)
WANT_REFRESH_S = 10.0


def wants_path():
    p = lock_path(); return p.with_name(p.name + ".wants.json")


def _me(owner=None):
    return str(owner) if owner is not None else str(os.getpid())


def _pid_alive(pid):
    try:
        import psutil
        return psutil.pid_exists(int(pid))
    except ImportError:
        pass
    except (TypeError, ValueError):
        return False
    try:
        if os.name == "nt":
            import ctypes
            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))   # PROCESS_QUERY_LIMITED_INFORMATION
            if not h: return False
            ctypes.windll.kernel32.CloseHandle(h); return True
        os.kill(int(pid), 0); return True
    except (OSError, ValueError):
        return False


_wlk = threading.Lock()


def _read_wants():
    try: return json.loads(wants_path().read_text(encoding="utf-8")) or {}
    except Exception: return {}


def _write_wants(d):
    p = wants_path(); p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    for _ in range(40):
        try: os.replace(tmp, p); return
        except PermissionError: time.sleep(0.05)
    try: tmp.unlink()
    except OSError: pass


def post_want(prio, desc="", owner=None):
    """Say this process (owner: 'pid' or 'pid:tag') waits for the GPU at priority prio. Re-posting refreshes it."""
    me = _me(owner); head = me.split(":")[0]
    with _wlk:
        d = _read_wants()
        d[me] = {"pid": int(head) if head.isdigit() else os.getpid(), "prio": int(prio), "desc": desc, "t": time.time()}
        _write_wants(d)


def clear_want(owner=None):
    with _wlk:
        d = _read_wants()
        if d.pop(_me(owner), None) is not None: _write_wants(d)


def wants(ttl=None):
    """Live wants: {owner: {pid, prio, desc, t}} without dead processes or entries older than ttl (WANT_TTL_S)."""
    ttl = WANT_TTL_S if ttl is None else ttl; now = time.time()
    return {o: w for o, w in _read_wants().items()
            if isinstance(w, dict) and now - float(w.get("t") or 0) <= ttl and _pid_alive(w.get("pid"))}


def higher_want_elsewhere(prio, owner=None):
    """The most urgent live want from ANOTHER owner with a strictly higher priority (lower number) than prio, else None."""
    me = _me(owner)
    best = min((dict(w, owner=o) for o, w in wants().items() if o != me and int(w.get("prio", 9)) < int(prio)),
               key=lambda w: w["prio"], default=None)
    return best


def acquire(desc="gpu", timeout=None, poll=0.5, on_wait=None, prio=None, owner=None):
    """Take the GPU. Blocks (polling) until free, or returns False after `timeout` seconds.
    on_wait(holder_meta) is called once when we first have to wait (for 'Waiting: GPU busy' messages).
    prio (W-010 scheduler, optional): post this wait on the want board, and leave a free lock to a more urgent waiter."""
    global _fh, _owner, _depth, _desc, _since
    if _borrowed(): return True
    y = _YIELD.get()
    if y is not None and _owner != threading.get_ident():   # GPU-light: a short wait, then the caller moves on
        timeout = y if timeout is None else min(float(timeout), y)
    t0 = time.time()
    if not _rl.acquire(timeout=-1 if timeout is None else timeout):
        if y is not None and _GAVE.get() is not None: _GAVE.get().append(desc)
        return False
    try:
        if _owner == threading.get_ident():
            _depth += 1; return True
        fh = _open(); told = False; posted = 0.0

        def _deferred():   # a more urgent process waits: a free lock is left to it
            return prio is not None and higher_want_elsewhere(prio, owner) is not None

        try:
            while _deferred() or not _try_lock(fh):
                if prio is not None and time.time() - posted > WANT_REFRESH_S:   # re-posting also heals a write lost to a racing process
                    try: post_want(prio, desc, owner); posted = time.time()
                    except Exception: pass
                if not told and on_wait:
                    try: on_wait(_read_meta())
                    except Exception: pass
                    told = True
                if POLL_HOOK is not None:
                    try: POLL_HOOK()
                    except Exception: pass
                if timeout is not None and time.time() - t0 >= timeout:
                    fh.close(); _rl.release()
                    if y is not None and _GAVE.get() is not None: _GAVE.get().append(desc)
                    return False
                time.sleep(poll)
        finally:
            if posted:
                try: clear_want(owner)
                except Exception: pass
        _fh, _owner, _depth, _desc, _since = fh, threading.get_ident(), 1, desc, time.time()
        _timing("gpu_wait", desc, _since - t0)
        _write_meta({"pid": os.getpid(), "desc": desc, "t": _since, **({"prio": int(prio)} if prio is not None else {})})
        return True
    except Exception:
        _rl.release(); raise


def release():
    """Release one level; the OS lock is dropped when the outermost holder releases. Only the owner thread may."""
    global _fh, _owner, _depth, _desc, _since
    if _owner != threading.get_ident(): return _borrowed()
    _depth -= 1
    if _depth <= 0:
        fh = _fh
        _timing("gpu_hold", _desc, time.time() - _since)
        _fh, _owner, _depth, _desc, _since = None, None, 0, "", 0.0
        try:
            _write_meta({})
            _unlock(fh)
        finally:
            fh.close()
    _rl.release()
    return True


def release_all():
    """Drop this thread's whole hold (every level). -> the depth to restore with reacquire(), 0 when it held nothing."""
    if _owner != threading.get_ident(): return 0
    n = _depth
    for _ in range(n): release()
    return n


def reacquire(n, desc="gpu", timeout=None):
    """Take the GPU back at the depth release_all() returned. -> False when `timeout` ran out (nothing held then)."""
    if n <= 0: return True
    if not acquire(desc=desc, timeout=timeout): return False
    for _ in range(n - 1): acquire(desc=desc)
    return True


# owner 2026-12-31 (job 20261231_155900: the Short's media was done at 16:47 and it sat ~64 min behind the explainer's
# 82-min conveyor, which held the GPU for its whole stage): threads of THIS process waiting for the GPU (the job's two cuts
# side by side). A long stage hands the GPU over at its safe points (hand_over) when the other cut is waiting.
LOCAL_WANT = set()
NO_GPU_WAIT = set()   # DOTRECOVERY 01-01: threads of this process only waiting on the network (Koda's stock), no GPU work


def hand_over(desc="gpu", log=None, settle=0.3):
    """At a safe point (between beats): when another thread of this process waits for the GPU we hold, let it take the GPU
    and wait to get it back (blocking - the caller's work needs the GPU, never runs without it). -> True when handed over."""
    me = threading.get_ident()
    if _owner != me or not (LOCAL_WANT - {me}): return False
    if log:
        try: log(f"  GPU handed to the other cut of this job between beats ({desc} waits for it back)")
        except Exception: pass
    LOCAL_WANT.add(me)
    try:
        n = release_all()
        time.sleep(settle)
        reacquire(n, desc=desc)
    finally:
        LOCAL_WANT.discard(me)
    return True


@contextlib.contextmanager
def off_gpu(desc="gpu", log=None, what="a stretch with no GPU work"):
    """Owner 2027-01-01 (job 20270101_024353: the Short's pre-render held the GPU 47 min, 19.5 of them a Remotion bundle copy,
    while the explainer's conveyor waited 2818 s): around work that needs no GPU, when another thread of this process waits for
    the GPU we hold, it takes the GPU for the stretch and we take it back (blocking) afterwards. -> yields True when lent."""
    me = threading.get_ident()
    if _owner != me or not (LOCAL_WANT - {me}):
        yield False
        return
    if log:
        try: log(f"  GPU lent to the other cut of this job while {what} (no GPU work)")
        except Exception: pass
    d = _desc or desc
    n = release_all()
    try:
        yield True
    finally:
        LOCAL_WANT.add(me)
        try: reacquire(n, desc=d)
        finally: LOCAL_WANT.discard(me)


def held_by_me():
    return _owner == threading.get_ident() or _borrowed()


def status():
    """{held, pid, desc, age, file}. Never trusts the metadata alone: probes the OS lock."""
    p = lock_path()
    if _fh is not None:
        return {"held": True, "pid": os.getpid(), "desc": _desc, "age": round(time.time() - _since, 1), "file": str(p), "mine": True}
    if not p.exists(): return {"held": False, "file": str(p)}
    fh = open(p, "a+b")
    try:
        if _try_lock(fh):
            _unlock(fh); return {"held": False, "file": str(p)}
    finally:
        fh.close()
    m = _read_meta()
    return {"held": True, "pid": m.get("pid", "?"), "desc": m.get("desc", "unknown"),
            "age": round(time.time() - float(m.get("t", time.time())), 1), "file": str(p)}


def force_release(reason="manual force-release"):
    """Manual escape hatch for a hung-but-alive holder. An OS byte lock belongs to its process and cannot be taken
    from outside, so this only marks the metadata; the real lock frees when that process is stopped. Never deletes
    the lock file (deleting it would let two holders lock two different files)."""
    st = status()
    if st.get("held") and not st.get("mine"):
        _write_meta(dict(_read_meta(), forced_release_requested=time.time(), reason=reason))
        st["note"] = f"held by pid {st.get('pid')}; stop that process to free the GPU"
    return st


@contextlib.contextmanager
def holder(desc="gpu", on_wait=None, timeout=None):
    """with holder(...): the GPU for the block. timeout (s): give up then with GpuBusy instead of waiting forever."""
    if not acquire(desc=desc, on_wait=on_wait, timeout=timeout):   # GPU-light mode or the timeout ran out
        b = busy_elsewhere() or {}
        raise GpuBusy(f"GPU busy ({b.get('desc', 'another job')}); skipped, beat marked for a revisit")
    try: yield
    finally: release()


def main(argv=None):
    ap = argparse.ArgumentParser(description="Video Studio GPU barrier")
    ap.add_argument("cmd", choices=["status", "force-release"])
    a = ap.parse_args(argv)
    print(json.dumps(status() if a.cmd == "status" else force_release(), indent=1))


if __name__ == "__main__":
    main()
