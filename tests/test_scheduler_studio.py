"""W-010 part 2: Studio jobs run on the scheduler (settings scheduler_on). Exclusive job slot, preemption at stage boundaries
with zero redo, a Koda-blocked job lets the next job run and resumes by itself, watchdog stop + one retry, cancel, VRAM
admission, the conveyor come-back blocking, and the kernel additions they need (named slots, timed / checked delivery,
stall-wait-exit, re-submission)."""
import json
import threading
import time
from pathlib import Path

import pytest

from studio import scheduler as S
from studio import pipeline, debug, config, gpu_lock, conveyor


@pytest.fixture(autouse=True)
def lockfile(tmp_path, monkeypatch):
    monkeypatch.setenv("GPU_LOCK_FILE", str(tmp_path / "gpu.lock"))
    yield
    while gpu_lock.held_by_me(): gpu_lock.release()
    gpu_lock.POLL_HOOK = None


def _local(**kw):
    board = S.MemoryBoard(); gpu = S.LocalGpu(board); board.gpu = gpu
    return S.Scheduler(owner=kw.pop("owner", "t"), gpu=gpu, board=board, **kw)


# ---------------------------------------------------------------- kernel additions
def test_a_named_slot_is_exclusive_and_preemptible():
    s = _local()
    try:
        live, peak, lk = [0], [0], threading.Lock()
        gate, started = threading.Event(), threading.Event(); order = []
        def long_job(ctx):
            for i in range(ctx.checkpoint.get("i", 0), 4):
                if i == 1 and not started.is_set(): started.set(); gate.wait(5)
                order.append(("bg", i)); ctx.safe_point(i=i + 1)
        def job(name):
            def fn(ctx):
                with lk: live[0] += 1; peak[0] = max(peak[0], live[0])
                time.sleep(0.02); order.append((name, 0))
                with lk: live[0] -= 1
            return fn
        s.submit(S.Task(long_job, id="bg", prio=S.P2, slot="job"))
        assert started.wait(5)
        s.submit(S.Task(job("urgent"), id="urgent", prio=S.P0, slot="job"))
        s.submit(S.Task(job("light"), id="net"))   # no slot: runs beside
        gate.set(); assert s.wait_idle(10)
        slotted = [x for x in order if x[0] != "light"]
        assert slotted.index(("urgent", 0)) == slotted.index(("bg", 1)) + 1   # yielded at the next safe point
        assert ("light", 0) in order
        assert [x for x in order if x[0] == "bg"] == [("bg", i) for i in range(4)]
        assert s.tasks["bg"].preemptions == 1
    finally:
        s.stop()


def test_block_with_a_ready_check_is_delivered_by_a_timer():
    s = _local()
    try:
        box = {"ready": False}
        def fn(ctx):
            if not ctx.delivery(): ctx.block("koda stock", ready_when=lambda: box["ready"], check_every=0.05)
            return "landed"
        s.submit(S.Task(fn, id="k"))
        assert s.wait_state("k", S.BLOCKED, 5)
        time.sleep(0.2); assert s.tasks["k"].state == S.BLOCKED   # checked, not ready: stays blocked
        box["ready"] = True
        assert s.wait_state("k", S.DONE, 5) and s.tasks["k"].result == "landed"
    finally:
        s.stop()


def test_block_retry_after_and_cancel():
    s = _local()
    try:
        s.submit(S.Task(lambda c: c.delivery() or c.block("network", retry_after=0.1), id="n"))
        assert s.wait_state("n", S.DONE, 5)
        s.submit(S.Task(lambda c: c.block("QC verdict"), id="q"))
        assert s.wait_state("q", S.BLOCKED, 5)
        assert s.cancel("q", "Stop video") and s.tasks["q"].cancelled
        assert any(e["ev"] == "cancel" and e["why"] == "Stop video" for e in s.events)
    finally:
        s.stop()


def test_resubmitting_a_blocked_task_delivers_it_and_never_duplicates_a_live_one():
    s = _local(); runs = []
    try:
        def fn(ctx):
            runs.append(1)
            if not ctx.delivery(): ctx.block("helper")
        t1 = s.submit(S.Task(fn, id="j"))
        assert s.wait_state("j", S.BLOCKED, 5)
        t2 = s.submit(S.Task(fn, id="j"))   # Resume pressed
        assert t2 is t1 and s.wait_state("j", S.DONE, 5) and len(runs) == 2
    finally:
        s.stop()


def test_stall_wait_exit_keeps_the_slot_until_the_stopped_run_ends_then_retries():
    stops = []
    s = _local(stale_s=0.25, stall_wait_exit=True, on_stall=lambda t: stops.append(t.id))
    try:
        stop_flag = threading.Event(); runs = []
        def fn(ctx):
            runs.append(len(runs))
            if len(runs) == 1:
                stop_flag.wait(5)   # silent; ends only when asked to stop (like a job's safe point)
                return "stopped"
            return "done"
        s.submit(S.Task(fn, id="job1", slot="job"))
        assert s.wait_state("job1", S.STALLED, 5) and stops == ["job1"]
        s.submit(S.Task(lambda c: "other", id="job2", slot="job"))
        time.sleep(0.2)
        assert s.tasks["job2"].state == S.READY   # never two runs at once: the slot stays taken
        stop_flag.set()
        assert s.wait_idle(5)
        assert runs == [0, 1] and s.tasks["job1"].state == S.DONE and s.tasks["job2"].state == S.DONE
    finally:
        s.stop()


def test_vram_admission_waits_bounded_and_never_deadlocks():
    vals = iter([2.0, 3.0, 9.0]); logs = []
    assert S.vram_admit(6, wait_s=5, log=logs.append, probe=lambda: next(vals), sleep=lambda s: None, every=0.01)
    assert "waiting up to" in logs[0] and "going on" in logs[-1]
    logs.clear()
    assert S.vram_admit(6, wait_s=0.05, log=logs.append, probe=lambda: 1.0, sleep=lambda s: time.sleep(0.01), every=0.01) is False
    assert "still short" in logs[-1]
    assert S.vram_admit(6, probe=lambda: None)   # unknown VRAM never blocks


def test_vram_admission_does_not_idle_on_a_resident_hold():
    # 23 Dec: 5.5 GB free of 6 wanted, held by a resident model -> the job idled the full 120 s, then went on anyway
    logs = []; probes = []
    def probe(): probes.append(1); return 5.5
    assert S.vram_admit(6, wait_s=120, log=logs.append, probe=probe, sleep=lambda s: None, every=10, no_progress_s=20) is False
    assert "steady" in logs[-1] and len(probes) <= 4          # gave up after ~20 s of no change, not 120 s
    # a hold that IS shrinking keeps the wait going until it frees
    vals = iter([2.0, 3.0, 4.0, 5.0, 6.5]); logs.clear()
    assert S.vram_admit(6, wait_s=120, log=logs.append, probe=lambda: next(vals), sleep=lambda s: None, every=10, no_progress_s=20)
    assert "going on" in logs[-1] and "steady" not in logs[-1]


# ---------------------------------------------------------------- Studio on the kernel
STAGES = ["script", "voice", "conveyor", "assemble"]


def _studio(tmp_path, monkeypatch, run_stage, stale_s=600.0):
    real = config.load
    monkeypatch.setattr(config, "load", lambda: dict(real(), scheduler_on=True, stall_kill_minutes=0.001))
    monkeypatch.setattr(pipeline, "_sched_on", lambda cfg=None: True)
    from studio import explainer, web_stock
    monkeypatch.setattr(explainer, "sweep_render_leftovers", lambda **k: None)
    monkeypatch.setattr(web_stock, "reset", lambda: None)
    monkeypatch.setattr(pipeline, "finish_partial", lambda *a, **k: None)
    monkeypatch.setattr(pipeline, "crash_snapshot", lambda *a, **k: None)
    monkeypatch.setattr(debug, "trace", lambda *a, **k: None)
    monkeypatch.setattr(debug, "render_md", lambda *a, **k: None)
    st = object.__new__(pipeline.Studio)
    st.jobs_dir = lambda: tmp_path; st.current = None; st.cancel = set(); st.live = False
    st.q = pipeline._StudioQueue(st); st._yielding = {}
    st._editor_waits = {}; st._editor_waits_lk = threading.Lock()
    st.kernel = None
    st.kernel = st._make_kernel()
    st.kernel.stale_s = stale_s

    def fake_stages(j, s, cfg, wg, log, stop, dbg, jid):
        for name in STAGES:
            if name in j.state.get("done", []): continue
            st._preempt_point(j, jid, name, gpu_held=False, log=log)
            if stop() or j.state.get("pause_req"):
                if j.state.get("cancel_req"):
                    raise debug.Paused({"kind": "manual", "label": "Paused: manual", "where": name})
            j.save(stage=name)
            run_stage(st, j, jid, name, log, stop)
            j.save(done=j.state.get("done", []) + [name])
        j.save(status="done")
    st._stages = fake_stages
    return st


def _job(tmp_path, jid, **state):
    d = tmp_path / jid; d.mkdir()
    (d / "state.json").write_text(json.dumps(dict({"status": "queued", "created": time.time()}, **state)), encoding="utf-8")


def _stages_run(tmp_path, jid):
    return [ln.split("RAN ")[1].strip() for ln in (tmp_path / jid / "log.txt").read_text(encoding="utf-8").splitlines() if "RAN " in ln]


def test_studio_jobs_run_one_at_a_time_on_the_kernel(tmp_path, monkeypatch):
    live, peak, lk = [0], [0], threading.Lock()
    def run_stage(st, j, jid, name, log, stop):
        with lk: live[0] += 1; peak[0] = max(peak[0], live[0])
        time.sleep(0.01); log(f"RAN {name}")
        with lk: live[0] -= 1
    st = _studio(tmp_path, monkeypatch, run_stage)
    try:
        for i in range(3): _job(tmp_path, f"j{i}"); st._enqueue(f"j{i}")
        assert st.kernel.wait_idle(15)
        assert peak[0] == 1
        for i in range(3):
            assert pipeline.Job(tmp_path / f"j{i}").state["status"] == "done" and _stages_run(tmp_path, f"j{i}") == STAGES
        assert (tmp_path / "_scheduler_metrics.jsonl").exists()
    finally:
        st.kernel.stop()


def test_a_newsroom_job_preempts_a_running_job_at_a_stage_boundary_and_it_resumes_with_no_redo(tmp_path, monkeypatch):
    gate, reached = threading.Event(), threading.Event()
    def run_stage(st, j, jid, name, log, stop):
        if jid == "hand" and name == "voice" and not reached.is_set():
            reached.set(); gate.wait(5)
        log(f"RAN {name}")
    st = _studio(tmp_path, monkeypatch, run_stage)
    try:
        _job(tmp_path, "hand"); _job(tmp_path, "news", newsroom=True)
        st._enqueue("hand")
        assert reached.wait(5)
        st._enqueue("news"); gate.set()
        assert st.kernel.wait_idle(15)
        hand = pipeline.Job(tmp_path / "hand").state
        assert hand["status"] == "done" and hand["preemptions"] == 1 and hand["preempted"]["stage"] == "conveyor"
        assert _stages_run(tmp_path, "hand") == STAGES   # every stage exactly once
        assert pipeline.Job(tmp_path / "news").state["status"] == "done"
        done_at = {e["task"]: e["t"] for e in st.kernel.events if e["ev"] == "done"}
        assert done_at["news"] <= done_at["hand"]
        # the Studio yield is counted once by the kernel (it was written past it, so /api/scheduler showed 0)
        assert st.kernel.summary()["preemptions"] == 1
        assert sum(e["ev"] == "preempt" for e in st.kernel.events) == 1
    finally:
        st.kernel.stop()


def test_a_koda_blocked_job_lets_the_next_job_run_and_resumes_by_itself(tmp_path, monkeypatch):
    landed = {"v": False}
    monkeypatch.setattr(pipeline.Studio, "_ready_check", lambda self, jid, b: (lambda: landed["v"]))
    def run_stage(st, j, jid, name, log, stop):
        if jid == "a" and name == "conveyor" and not landed["v"]:
            from studio import scheduler as _s
            if _s.current().others_ready():
                raise debug.Paused({"kind": "blocked", "reason": "koda stock", "check": "koda", "check_every": 0.05,
                                    "stage": "conveyor", "label": "Waiting for Koda: 2 parked beat(s)"})
        log(f"RAN {name}")
    st = _studio(tmp_path, monkeypatch, run_stage)
    try:
        _job(tmp_path, "a"); _job(tmp_path, "b")
        st._enqueue("a"); st._enqueue("b")
        assert st.kernel.wait_state("b", S.DONE, 10)
        a = pipeline.Job(tmp_path / "a").state
        assert a["status"] == "blocked" and a["blocked"]["reason"] == "koda stock"
        assert st.kernel.tasks["a"].state == S.BLOCKED
        landed["v"] = True
        assert st.kernel.wait_state("a", S.DONE, 10)
        a = pipeline.Job(tmp_path / "a").state
        assert a["status"] == "done" and not a.get("blocked")
        assert _stages_run(tmp_path, "a") == STAGES
        assert st.kernel.summary()["blocked_reasons"] == {"koda stock": 1}
    finally:
        st.kernel.stop()


def test_stop_video_reaches_a_blocked_job(tmp_path, monkeypatch):
    def run_stage(st, j, jid, name, log, stop):
        if name == "conveyor":
            raise debug.Paused({"kind": "blocked", "reason": "koda stock", "check": "koda", "check_every": 30, "stage": name})
        log(f"RAN {name}")
    st = _studio(tmp_path, monkeypatch, run_stage)
    try:
        _job(tmp_path, "a"); st._enqueue("a")
        assert st.kernel.wait_state("a", S.BLOCKED, 10)
        assert st.cancel_job("a") == "stopped"
        assert st.kernel.tasks["a"].cancelled and pipeline.Job(tmp_path / "a").state["status"] == "stopped"
    finally:
        st.kernel.stop()


def test_the_watchdog_stops_a_silent_job_and_retries_it_once_from_where_it_stopped(tmp_path, monkeypatch):
    hung = {"n": 0}
    def run_stage(st, j, jid, name, log, stop):
        if name == "voice" and hung["n"] == 0:
            hung["n"] += 1
            end = time.time() + 5
            while not stop() and not j.state.get("cancel_req") and time.time() < end:   # silent: no log line
                time.sleep(0.02)
            raise RuntimeError("cancelled")
        log(f"RAN {name}")
    st = _studio(tmp_path, monkeypatch, run_stage, stale_s=0.4)
    try:
        _job(tmp_path, "a"); st._enqueue("a")
        assert st.kernel.wait_state("a", S.DONE, 15)
        s = pipeline.Job(tmp_path / "a").state
        assert s["status"] == "done" and st.kernel.tasks["a"].retries == 1
        assert _stages_run(tmp_path, "a") == STAGES
        log = (tmp_path / "a" / "log.txt").read_text(encoding="utf-8")
        assert "WATCHDOG: no progress" in log and "retrying once" in log
        time.sleep(0.2)   # past stall_kill_minutes: the delayed hard stop must not hit the retry run
        log = (tmp_path / "a" / "log.txt").read_text(encoding="utf-8")
        assert "Stop requested" not in log.split("retrying once")[1]
        assert (tmp_path / "a" / "scheduler_stall.txt").exists()
        st._submit("a")   # the crash path's late 60 s timer: a finished job is not run again
        assert "not queued again - the job is already done" in (tmp_path / "a" / "log.txt").read_text(encoding="utf-8")
    finally:
        st.kernel.stop()


def test_off_the_old_worker_runs_and_no_kernel_is_made(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "_sched_on", lambda cfg=None: False)
    st = object.__new__(pipeline.Studio); st.kernel = None
    st.jobs_dir = lambda: tmp_path; st.current = None; st.q = pipeline._StudioQueue(st)
    _job(tmp_path, "x"); st._enqueue("x")
    assert st.q.get() == "x"


def test_a_resumed_job_reuses_its_fresh_precheck(tmp_path):
    import os
    from studio import precheck
    b = tmp_path / "build"; b.mkdir()
    rows = [{"rung": "grok", "state": "failed", "why": "login wall"}, {"rung": "meta", "state": "ready", "why": ""}]
    (b / "precheck.json").write_text(json.dumps({"rows": rows}), encoding="utf-8")
    logs = []
    bad = precheck.recent(tmp_path, 1800, logs.append)
    assert [r["rung"] for r in bad] == ["grok"] and "reused" in logs[0]
    old = time.time() - 3600; os.utime(b / "precheck.json", (old, old))
    assert precheck.recent(tmp_path, 1800, logs.append) is None   # stale: a full precheck runs
    assert precheck.recent(tmp_path / "nojob", 1800, logs.append) is None


# ---------------------------------------------------------------- conveyor come-back
def _parked(tmp_path, monkeypatch, open_secs):
    job = tmp_path / "job"; (job / "build").mkdir(parents=True)
    plan = {"sections": [{"visuals": [{"id": "B1", "type": "still", "director_rung": "conveyor"},
                                      {"id": "B2", "type": "still", "director_rung": "conveyor"}]}]}
    monkeypatch.setattr(conveyor, "beats", lambda plan: [(plan["sections"][0], v) for v in plan["sections"][0]["visuals"]])
    d = conveyor._dir(job); d.mkdir(parents=True, exist_ok=True)
    (d / "state.json").write_text(json.dumps({"B1": {"rung": "card", "revisit": "koda", "pend_rung": "koda"},
                                              "B2": {"rung": "stock"}}), encoding="utf-8")
    monkeypatch.setattr(conveyor, "_pend", lambda cfg, job, bid, rung, now=None: open_secs["v"])
    return job, plan


def test_come_back_ready_reads_the_koda_ask(tmp_path, monkeypatch):
    open_secs = {"v": 120.0}
    job, plan = _parked(tmp_path, monkeypatch, open_secs)
    assert conveyor.come_back_ready({}, job, plan) is False   # still open
    open_secs["v"] = None
    assert conveyor.come_back_ready({}, job, plan) is True    # delivered, closed or past the cap


def test_come_back_blocks_when_another_job_waits_and_waits_in_place_otherwise(tmp_path, monkeypatch):
    open_secs = {"v": 120.0}
    job, plan = _parked(tmp_path, monkeypatch, open_secs)
    monkeypatch.setattr(conveyor, "slot_secs", lambda *a, **k: {})
    monkeypatch.setattr(conveyor, "legal_budget", lambda *a, **k: None)
    # nobody else waiting (here: no scheduler at all): the come-back waits in place, as before
    monkeypatch.setattr(conveyor, "beat", lambda *a, **k: {"rung": "koda"})
    n = {"polls": 0}
    def sleep(x):
        n["polls"] += 1
        if n["polls"] == 3: open_secs["v"] = None
    assert conveyor.come_back({"scheduler_on": True, "koda_pend_poll_secs": 0.01}, job, plan, log=lambda m: None, sleep=sleep) == 1
    assert n["polls"] == 3
    s = _local()
    try:
        open_secs["v"] = 120.0
        (conveyor._dir(job) / "state.json").write_text(json.dumps({"B1": {"rung": "card", "revisit": "koda"}}), encoding="utf-8")
        out = {}; go = threading.Event()
        def fn2(ctx):
            go.wait(5)
            try: conveyor.come_back({"scheduler_on": True, "koda_pend_poll_secs": 0.01}, job, plan, log=lambda m: None,
                                    sleep=lambda x: time.sleep(0.01))
            except debug.Paused as p: out["info"] = p.info
        s.submit(S.Task(fn2, id="mine", slot="job"))
        assert s.wait_state("mine", S.RUNNING, 5)
        s.submit(S.Task(lambda c: None, id="next_job", slot="job"))
        go.set(); assert s.wait_state("mine", S.DONE, 5)
        assert out["info"]["kind"] == "blocked" and out["info"]["check"] == "koda"
    finally:
        s.stop()
