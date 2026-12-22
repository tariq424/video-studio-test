"""Failure classification and revisit queue (architect ruling 2026-12-17).

Every failure is transient (retry once with backoff) or deterministic (flag and skip).
Revisit entries are appended to the job's state.json under revisit_queue."""
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path

from . import rung_guard

_TRANSIENT = rung_guard.TRANSIENT
_DETERMINISTIC = rung_guard.SYSTEMIC
_DETERMINISTIC_EXTRA = re.compile(
    r"(deterministic|missing file|bad config|code crash|not reachable|not installed|invalid data|"
    r"no usable|made no |produced no |narration failed)", re.I
)
_HTTP_5XX = re.compile(r"\b5\d{2}\b")
_BUSY = re.compile(r"busy|another job|gpu busy", re.I)


def classify_failure(reason=None, exc=None):
    """-> 'transient' | 'deterministic'."""
    s = " ".join(str(x or "") for x in (reason, exc if exc is None else f"{type(exc).__name__}: {exc}")).strip()
    if not s:
        return "deterministic"
    if _TRANSIENT.search(s) or _HTTP_5XX.search(s) or _BUSY.search(s):
        return "transient"
    if _DETERMINISTIC.search(s) or _DETERMINISTIC_EXTRA.search(s) or str(reason or "").startswith("error:"):
        return "deterministic"
    if isinstance(exc, (FileNotFoundError, ModuleNotFoundError, ImportError, ValueError, KeyError)):
        return "deterministic"
    return "deterministic"


def _job_state(job_dir):
    p = Path(job_dir) / "state.json"
    if not p.is_file():
        return {}, p
    try:
        return json.loads(p.read_text(encoding="utf-8")), p
    except (OSError, ValueError):
        return {}, p


_LOCK = threading.RLock()   # job 20261221_173541: two director threads planted in the same millisecond -> same tmp name, crash


def _write_state(p, state):
    state["updated"] = time.time()
    tmp = p.with_name(f"state.revisit.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp")
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    for _ in range(20):
        try:
            tmp.replace(p)
            return
        except PermissionError:
            time.sleep(0.05)
    tmp.replace(p)


def plant(job_dir, *, beat_id="", stage="", rung="", failure_class="", reason="", job_id=""):
    """Append one revisit flag to state.json. A flag is bookkeeping: it never crashes the job (19:24 broll crash)."""
    try:
        with _LOCK:
            return _plant(job_dir, beat_id=beat_id, stage=stage, rung=rung, failure_class=failure_class, reason=reason, job_id=job_id)
    except Exception:
        return None


def _plant(job_dir, *, beat_id="", stage="", rung="", failure_class="", reason="", job_id=""):
    state, p = _job_state(job_dir)
    if not p.parent.is_dir():
        return None
    entry = {
        "id": beat_id or job_id or "",
        "stage": stage or "",
        "rung": rung or "",
        "class": failure_class or classify_failure(reason),
        "reason": str(reason or "")[:240],
        "ts": time.time(),
    }
    q = list(state.get("revisit_queue") or [])
    q.append(entry)
    state["revisit_queue"] = q
    _write_state(p, state)
    return entry


def list_queue(job_dir):
    state, _ = _job_state(job_dir)
    return list(state.get("revisit_queue") or [])


def run_once_transient(call, reason="", log=None, label=""):
    """Run call(); on transient failure wait once and retry exactly one time."""
    try:
        return call()
    except Exception as e:
        why = str(e)
        if classify_failure(reason or why, e) != "transient":
            raise
        if log:
            log(f"{label}transient failure ({why[:100]}); one backoff retry")
        time.sleep(2.0)
        return call()