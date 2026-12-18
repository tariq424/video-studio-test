"""Beat walk must not block on claude-exchange git or a stuck background send (job 20261218_015648)."""
import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest import mock

import pytest

from studio import rung_guard, stock_exchange as sx


def _tiny_job(tmp_path):
    job = tmp_path / "j"; (job / "build").mkdir(parents=True); (job / "short").mkdir(parents=True)
    (job / "short" / "plan.json").write_text(json.dumps({"sections": [{"id": "b0", "vo": "hello", "template_prompt": "a scene"}]}),
                                               encoding="utf-8")
    return job


def test_note_returns_promptly_while_background_send_holds_git_lock(tmp_path, monkeypatch):
    """Provenance path uses the ledger lock only; a stuck git push must not block note()."""
    job = _tiny_job(tmp_path)
    cfg = {"stock_exchange": True, "claude_exchange_dir": str(tmp_path / "ex")}
    gate = threading.Event()
    monkeypatch.setattr(sx, "_entry", lambda *a, **k: {"request_id": "j_short_b0", "query": "hello", "beat": "b0"})
    monkeypatch.setattr("studio.media_plan.planned_use", lambda *a, **k: None)

    def bg_send():
        with sx._git_lock:
            gate.set()
            time.sleep(30)

    threading.Thread(target=bg_send, daemon=True).start()
    assert gate.wait(5)
    t0 = time.time()
    assert sx.note(job, "short", "b0", "card", log=lambda m: None, cfg=cfg) is True
    assert time.time() - t0 < sx.NOTE_LOCK_WAIT + 0.5
    led = json.loads((job / "build" / sx.LEDGER).read_text(encoding="utf-8"))
    assert "j_short_b0" in led["requests"]


def test_note_defers_when_ledger_lock_is_held(tmp_path, monkeypatch):
    job = _tiny_job(tmp_path)
    cfg = {"stock_exchange": True, "claude_exchange_dir": str(tmp_path / "ex")}
    ready = threading.Event()
    monkeypatch.setattr(sx, "_entry", lambda *a, **k: {"request_id": "j_short_b0", "query": "hello", "beat": "b0"})
    monkeypatch.setattr("studio.media_plan.planned_use", lambda *a, **k: None)

    def holder():
        with sx._lock:
            ready.set()
            time.sleep(30)

    threading.Thread(target=holder, daemon=True).start()
    assert ready.wait(5)
    logs = []
    t0 = time.time()
    assert sx.note(job, "short", "b0", "card", log=logs.append, cfg=cfg) is False
    assert time.time() - t0 < sx.NOTE_LOCK_WAIT + 0.5
    assert any("deferred" in m for m in logs)


def test_hung_git_push_times_out_and_kills_tree():
    from studio import procs
    seen = {}

    class _Popen(subprocess.Popen):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            seen["pid"] = self.pid

    old = subprocess.Popen
    subprocess.Popen = _Popen
    try:
        t0 = time.time()
        with pytest.raises(subprocess.TimeoutExpired):
            procs.run_tree([sys.executable, "-c", "import time; time.sleep(600)"], timeout=1, capture_output=True)
        assert time.time() - t0 < 8
    finally:
        subprocess.Popen = old
    import psutil
    pid = seen.get("pid")
    assert pid and (not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE)


def test_runaway_rung_plants_revisit_and_next_rung_runs(tmp_path, monkeypatch):
    (tmp_path / "state.json").write_text("{}", encoding="utf-8")
    guard = rung_guard.Guard()
    guard.job_dir = str(tmp_path)
    guard.beat_id = "b0"
    old = dict(rung_guard.BUDGET)
    rung_guard.BUDGET["motion"] = 0.35
    logs = []
    order = []

    def attempt(name):
        if name == "motion":
            time.sleep(2)
            return "fired", "should not", None
        if name == "animated_still":
            order.append(name)
            return "fired", "ken burns", None
        return "skipped", "later", None

    try:
        from studio import rung_walk
        fired = rung_walk.climb("b0", "text", "text", attempt, logs.append, names=["motion", "animated_still"], guard=guard)
        assert fired == "animated_still"
        assert any("RUNAWAY" in m for m in logs)
        st = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
        assert st.get("revisit_queue")
        assert st["revisit_queue"][0]["rung"] == "motion"
        assert st["revisit_queue"][0]["class"] == "transient"
    finally:
        rung_guard.BUDGET.clear()
        rung_guard.BUDGET.update(old)


def test_timed_rung_respects_pending_stop():
    def work():
        time.sleep(30)

    t0 = time.time()
    with pytest.raises(RuntimeError, match="cancelled"):
        rung_guard.timed(work, 60, "motion", print, "  b: ", stop=lambda: True)
    assert time.time() - t0 < 3