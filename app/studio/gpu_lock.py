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


def acquire(desc="gpu", timeout=None, poll=0.5, on_wait=None):
    """Take the GPU. Blocks (polling) until free, or returns False after `timeout` seconds.
    on_wait(holder_meta) is called once when we first have to wait (for 'Waiting: GPU busy' messages)."""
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
        fh = _open(); told = False
        while not _try_lock(fh):
            if not told and on_wait:
                try: on_wait(_read_meta())
                except Exception: pass
                told = True
            if timeout is not None and time.time() - t0 >= timeout:
                fh.close(); _rl.release()
                if y is not None and _GAVE.get() is not None: _GAVE.get().append(desc)
                return False
            time.sleep(poll)
        _fh, _owner, _depth, _desc, _since = fh, threading.get_ident(), 1, desc, time.time()
        _write_meta({"pid": os.getpid(), "desc": desc, "t": _since})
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
