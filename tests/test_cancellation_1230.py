"""Dot's spec C1 (2026-12-30): a deadline must END the work, not stop waiting for it. After a timeout no child process, no
borrowed GPU hold and no stuck join survives. Real tiny child processes (python sleeping), windowless; no render, no network."""
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import procs, rung_guard, gpu_lock, pipeline  # noqa: E402

NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# a child that starts a grandchild, prints the grandchild's pid, then sleeps (as node -> chrome does)
TREE = ("import subprocess,sys,time;"
        "g=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'],creationflags=%d);"
        "print(g.pid,flush=True);time.sleep(60)") % NOWIN


def _gone(pid, wait=5):
    t = time.time()
    while time.time() - t < wait:
        if not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE: return True
        time.sleep(0.1)
    return False


def test_run_tree_timeout_leaves_no_grandchild():
    t0 = time.time()
    with pytest.raises(subprocess.TimeoutExpired) as ei:
        procs.run_tree([sys.executable, "-c", TREE], 2, capture_output=True, text=True, creationflags=NOWIN)
    assert time.time() - t0 < 15
    out = ei.value.output or ""
    gpid = int(out.split()[0]) if out.strip() else None
    if gpid: assert _gone(gpid), "the grandchild outlived the timeout"


def test_a_runaway_rung_leaves_no_process_and_no_gpu_lease(tmp_path, monkeypatch):
    monkeypatch.setenv("GPU_LOCK_FILE", str(tmp_path / "gpu.lock"))
    seen = {}
    assert gpu_lock.acquire("walk")
    try:
        def rung():
            p = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(60)"], creationflags=NOWIN)
            seen["pid"], seen["tid"] = p.pid, threading.get_ident()
            time.sleep(30)
        res, why = rung_guard.timed(rung, 1.0, "unit", lambda m: None, "  ")
        assert res is None and why.startswith("runaway")
        assert _gone(seen["pid"]), "the rung's process outlived its budget"
        assert seen["tid"] not in gpu_lock._lent, "the abandoned worker still borrows the GPU hold"
    finally:
        gpu_lock.release()


def test_join_side_is_bounded_and_ends_the_shorts_processes():
    started = threading.Event(); info = {}
    def short_chain():
        tid = threading.get_ident(); pipeline._PAR["jfx"]["tid"] = tid
        with rung_guard._WLOCK: rung_guard._WATCH[tid] = []
        p = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(60)"], creationflags=NOWIN)
        info["pid"] = p.pid; started.set()
        while True: time.sleep(0.2)   # never reaches a safe point
    pipeline._PAR["jfx"] = {"thread": None}
    th = threading.Thread(target=short_chain, daemon=True); pipeline._PAR["jfx"]["thread"] = th; th.start(); started.wait(5)
    lines = []; t0 = time.time()
    pipeline.join_side("jfx", log=lines.append, wait=0.5)
    assert time.time() - t0 < 40
    assert _gone(info["pid"]), "the Short's process outlived the bounded stop"
    assert any("did not reach a stop" in x for x in lines), lines


def test_the_explainer_stops_waiting_on_a_silent_short(tmp_path):
    (tmp_path / "log.txt").write_text("x", encoding="utf-8")
    import os; old = time.time() - 3600; os.utime(tmp_path / "log.txt", (old, old))
    th = threading.Thread(target=lambda: time.sleep(60), daemon=True); th.start()
    par = {"thread": th, "err": []}; lines = []
    t0 = time.time()
    pipeline._wait_side(pipeline.Job(tmp_path), par, lines.append, lambda: False, stall_min=0.01, poll=0.2)
    assert time.time() - t0 < 45 and par.get("abort")
