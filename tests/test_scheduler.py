"""W-010 pipeline scheduler (Koda's RTOS-like spec, Tariq 2026-12-21; SCHEDULER_DESIGN.md).

Factory + Studio concurrent on one GPU; P0 preempts P2 mid-render and resumes with no redo; a Koda-stock-blocked beat does
not stall other beats; starvation aging; EDF + deadline misses; watchdog retry once then fail; VRAM admission; bounded CPU
pool; the cross-process GPU want board; checkpoint resume after a crash; no throughput loss; and the Studio hooks."""
import json
import os
import threading
import time

import pytest

from studio import scheduler as S
from studio import gpu_lock, pipeline, debug


def _pair():
    board = S.MemoryBoard(); gpu = S.LocalGpu(board); board.gpu = gpu
    return gpu, board


def _sched(gpu=None, board=None, **kw):
    if gpu is None: gpu, board = _pair()
    return S.Scheduler(owner=kw.pop("owner", "studio"), gpu=gpu, board=board, **kw)


@pytest.fixture
def scheds():
    made = []
    yield made
    for s in made: s.stop()


class FakeClock:
    def __init__(self): self.t = 1000.0
    def __call__(self): return self.t


# ---------------------------------------------------------------- 1. Factory + Studio concurrent
def test_factory_and_studio_share_one_gpu_without_overlap(scheds):
    gpu, board = _pair()
    studio = _sched(gpu, board, owner="studio"); factory = _sched(gpu, board, owner="factory"); scheds += [studio, factory]
    spans, lk = [], threading.Lock()

    def work(name):
        def fn(ctx):
            t0 = time.perf_counter(); time.sleep(0.05); t1 = time.perf_counter()
            with lk: spans.append((t0, t1, name))
            return name
        return fn
    for i in range(4):
        studio.submit(S.Task(work(f"s{i}"), id=f"s{i}", prio=S.P1, heavy=True, kind="studio"))
        factory.submit(S.Task(work(f"f{i}"), id=f"f{i}", prio=S.P2, heavy=True, kind="factory"))
    assert studio.wait_idle(15) and factory.wait_idle(15)
    assert len(spans) == 8
    spans.sort()
    for (a0, a1, _), (b0, b1, _) in zip(spans, spans[1:]):
        assert b0 >= a1, "two GPU writers overlapped"
    assert studio.summary()["done"] == 4 and factory.summary()["done"] == 4


# ---------------------------------------------------------------- 2. P0 preempts P2 mid-render, resumes clean
def _render(segments, rendered, at_seg=None, started=None, gate=None):
    def fn(ctx):
        done = list(ctx.checkpoint.get("done", []))
        for i in range(segments):
            if i in done: continue   # zero redo of finished segments
            if at_seg is not None and i == at_seg and started is not None and not started.is_set():
                started.set(); gate.wait(5)   # a P0 arrives while this segment renders
            time.sleep(0.01); rendered.append(i); done.append(i)
            ctx.safe_point(done=done, temp=f"seg_{i}.mp4")   # never mid-write: only between segments
        return "rendered"
    return fn


def test_p0_preempts_p2_mid_render_and_resumes_with_no_redo(scheds, tmp_path):
    s = _sched(metrics_path=tmp_path / "m.jsonl", store_dir=tmp_path / "ck"); scheds.append(s)
    rendered, order = [], []
    started, gate = threading.Event(), threading.Event()
    bg = s.submit(S.Task(_render(6, rendered, at_seg=2, started=started, gate=gate), id="factory_render", prio=S.P2, heavy=True))
    assert started.wait(5)
    s.submit(S.Task(lambda ctx: order.append(("p0", list(rendered))) or "urgent", id="breaking", prio=S.P0, heavy=True))
    gate.set()
    assert s.wait_idle(15)
    assert bg.state == S.DONE and s.tasks["breaking"].state == S.DONE
    assert sorted(rendered) == list(range(6)) and len(rendered) == 6   # every segment exactly once
    assert order[0][1] == [0, 1, 2]   # P0 ran at the checkpoint right after segment 2
    assert bg.preemptions == 1 and bg.runs == 2
    sm = s.summary()
    assert sm["preemptions"] == 1 and sm["resume_cost_s"] >= 0 and sm["checkpoint_cost_s"] >= 0
    evs = [json.loads(x)["ev"] for x in (tmp_path / "m.jsonl").read_text().splitlines()]
    assert "preempt" in evs and "resume" in evs and evs.count("done") == 2
    assert not list((tmp_path / "ck").glob("*.ckpt.json"))   # finished tasks leave no checkpoint behind


def test_studio_p0_preempts_a_factory_p2_in_another_scheduler_through_the_want_board(scheds):
    gpu, board = _pair()
    factory = _sched(gpu, board, owner="factory"); studio = _sched(gpu, board, owner="studio"); scheds += [factory, studio]
    rendered, seen = [], []
    started, gate = threading.Event(), threading.Event()
    bg = factory.submit(S.Task(_render(5, rendered, at_seg=1, started=started, gate=gate), id="scene_build", prio=S.P2, heavy=True))
    assert started.wait(5)
    studio.submit(S.Task(lambda ctx: seen.append(list(rendered)), id="newsroom", prio=S.P0, heavy=True))
    deadline = time.time() + 5
    while not board.higher_than("factory", S.P2) and time.time() < deadline: time.sleep(0.01)
    gate.set()
    assert studio.wait_idle(15) and factory.wait_idle(15)
    assert seen == [[0, 1]] and sorted(rendered) == list(range(5)) and len(rendered) == 5
    assert bg.preemptions == 1


def test_aged_work_never_preempts_and_light_tasks_are_never_preempted(scheds):
    clk = FakeClock(); s = _sched(clock=clk, aging_step_s=10); scheds.append(s)
    running = S.Task(lambda c: None, id="run", prio=S.P1, heavy=True); running.state = S.RUNNING
    aged = S.Task(lambda c: None, id="aged", prio=S.P3, heavy=True); aged.state = S.READY; aged.ready_since = clk.t - 1000
    s.tasks.update(run=running, aged=aged)
    assert s.effective_prio(aged) == S.P1 and s.should_yield(running) is None
    light = S.Task(lambda c: None, id="light", prio=S.P3); light.state = S.RUNNING; s.tasks["light"] = light
    urgent = S.Task(lambda c: None, id="u", prio=S.P0, heavy=True); urgent.state = S.READY; urgent.ready_since = clk.t
    s.tasks["u"] = urgent
    assert s.should_yield(light) is None and "u" in s.should_yield(running)
    for k in ("run", "aged", "light", "u"): s.tasks.pop(k)


# ---------------------------------------------------------------- 3. pend and come back
def test_a_koda_stock_blocked_beat_does_not_stall_the_other_beats(scheds, tmp_path):
    s = _sched(cpu_slots=2, metrics_path=tmp_path / "m.jsonl"); scheds.append(s)
    landed = {}

    def beat(i):
        def fn(ctx):
            if i == 3:
                got = ctx.delivery()
                if not got: ctx.block("koda stock", asked=True)
                landed[i] = got["clip"]; return i
            time.sleep(0.02); landed[i] = f"stock_{i}.mp4"; return i
        return fn
    for i in range(8): s.submit(S.Task(beat(i), id=f"B{i}", prio=S.P1, kind="beat"))
    assert s.wait_idle(10)
    assert s.tasks["B3"].state == S.BLOCKED and s.tasks["B3"].blocked_reason == "koda stock"
    assert s.tasks["B3"].blocked_since is not None
    assert sorted(landed) == [0, 1, 2, 4, 5, 6, 7]   # everybody else finished while B3 waited
    s.deliver("B3", clip="koda_B3.mp4")
    assert s.wait_state("B3", S.DONE, 5)
    assert landed[3] == "koda_B3.mp4" and s.tasks["B3"].checkpoint == {"asked": True}
    sm = s.summary(); assert sm["blocked_reasons"] == {"koda stock": 1} and sm["done"] == 8


def test_a_blocked_gpu_job_frees_the_gpu_for_the_next_job(scheds):
    s = _sched(); scheds.append(s); ran = []
    def waits_for_qc(ctx):
        if not ctx.delivery(): ctx.block("QC verdict", beat=7)
        ran.append("resumed"); return 1
    s.submit(S.Task(waits_for_qc, id="A", prio=S.P0, heavy=True))
    assert s.wait_state("A", S.BLOCKED, 5)
    s.submit(S.Task(lambda c: ran.append("B"), id="B", prio=S.P2, heavy=True))
    assert s.wait_state("B", S.DONE, 5)
    s.deliver("A"); assert s.wait_state("A", S.DONE, 5)
    assert ran == ["B", "resumed"]


def test_a_delivery_that_arrives_before_the_block_is_not_lost(scheds):
    s = _sched(); scheds.append(s); go = threading.Event()
    def fn(ctx):
        if not ctx.delivery():
            go.wait(5); ctx.block("network")
        return "ok"
    s.submit(S.Task(fn, id="N"))
    assert s.wait_state("N", S.RUNNING, 5)
    s.deliver("N", data=1); go.set()
    assert s.wait_state("N", S.DONE, 5)


# ---------------------------------------------------------------- 4. aging
def test_starvation_aging_lets_waiting_factory_work_run(scheds):
    clk = FakeClock(); s = _sched(clock=clk, aging_step_s=60); scheds.append(s)
    hold = threading.Event(); order = []
    s.submit(S.Task(lambda c: hold.wait(5), id="busy", prio=S.P1, heavy=True))
    assert s.wait_state("busy", S.RUNNING, 5)
    s.submit(S.Task(lambda c: order.append("factory"), id="factory", prio=S.P2, heavy=True))
    clk.t += 61   # the Factory job has waited one aging step: it now ranks as P1, ahead of newer P1 work
    for i in range(3): s.submit(S.Task(lambda c, i=i: order.append(f"studio{i}"), id=f"studio{i}", prio=S.P1, heavy=True))
    assert s.effective_prio(s.tasks["factory"]) == S.P1
    hold.set()
    assert s.wait_idle(10)
    assert order[0] == "factory"


def test_without_aging_the_factory_job_would_wait_behind_every_studio_job(scheds):
    clk = FakeClock(); s = _sched(clock=clk, aging_step_s=0); scheds.append(s)
    hold = threading.Event(); order = []
    s.submit(S.Task(lambda c: hold.wait(5), id="busy", prio=S.P1, heavy=True))
    assert s.wait_state("busy", S.RUNNING, 5)
    s.submit(S.Task(lambda c: order.append("factory"), id="factory", prio=S.P2, heavy=True))
    clk.t += 10_000
    for i in range(3): s.submit(S.Task(lambda c, i=i: order.append(f"studio{i}"), id=f"studio{i}", prio=S.P1, heavy=True))
    hold.set(); assert s.wait_idle(10)
    assert order[-1] == "factory"


def test_maintenance_ages_one_class_per_step_and_stops_at_p1():
    clk = FakeClock(); s = _sched(clock=clk, aging_step_s=100)
    try:
        t = S.Task(lambda c: None, prio=S.P3); t.state = S.READY; t.ready_since = clk.t
        assert s.effective_prio(t) == S.P3
        clk.t += 100; assert s.effective_prio(t) == S.P2
        clk.t += 1000; assert s.effective_prio(t) == S.P1   # never reaches P0
        assert s.effective_prio(S.Task(lambda c: None, prio=S.P0)) == S.P0
    finally:
        s.stop()


# ---------------------------------------------------------------- 5. soft deadlines
def test_earliest_deadline_first_within_a_class_and_misses_are_logged_not_dropped(scheds):
    clk = FakeClock(); s = _sched(clock=clk); scheds.append(s)
    hold = threading.Event(); order = []
    s.submit(S.Task(lambda c: hold.wait(5), id="busy", prio=S.P1, heavy=True))
    assert s.wait_state("busy", S.RUNNING, 5)
    s.submit(S.Task(lambda c: order.append("late"), id="late", prio=S.P1, heavy=True, deadline=clk.t + 500))
    s.submit(S.Task(lambda c: order.append("soon"), id="soon", prio=S.P1, heavy=True, deadline=clk.t + 50))
    s.submit(S.Task(lambda c: order.append("none"), id="none", prio=S.P1, heavy=True))
    s.submit(S.Task(lambda c: order.append("urgent"), id="urgent", prio=S.P0, heavy=True, deadline=clk.t + 9999))
    clk.t += 100; s.kick()   # "soon" is now past its deadline while it waits
    hold.set(); assert s.wait_idle(10)
    assert order == ["urgent", "soon", "late", "none"]
    misses = [e for e in s.events if e["ev"] == "deadline_miss"]
    assert [e["task"] for e in misses] == ["soon"] and s.tasks["soon"].state == S.DONE
    assert s.summary()["deadline_misses"] == 1


# ---------------------------------------------------------------- 6. watchdog
def test_a_stalled_task_is_retried_once_from_its_checkpoint(scheds):
    s = _sched(stale_s=0.3, log_tail=lambda t: "render log: frame 120/900"); scheds.append(s)
    work = []
    def fn(ctx):
        start = ctx.checkpoint.get("seg", 0)
        for i in range(start, 4):
            if i == 2 and ctx.checkpoint.get("hung") is None:
                ctx.save(hung=True)
                time.sleep(0.9)   # no heartbeat: the watchdog writes this run off
                ctx.heartbeat()   # -> Stalled, ignored
            work.append(i); ctx.save(seg=i + 1)
        return "ok"
    t = s.submit(S.Task(fn, id="hangs_once", heavy=True))
    assert s.wait_state("hangs_once", S.DONE, 10)
    assert work == [0, 1, 2, 3] and t.retries == 1
    stall = next(e for e in s.events if e["ev"] == "stall")
    assert "frame 120/900" in stall["tail"]
    assert next(e for e in s.events if e["ev"] == "retry")["from_checkpoint"]["seg"] == 2


def test_a_task_that_stalls_twice_fails_with_a_report_and_frees_the_gpu(scheds):
    reports = []
    s = _sched(stale_s=0.2, on_report=lambda t, txt: reports.append(txt)); scheds.append(s)
    def fn(ctx):
        ctx.log("waiting on WanGP"); time.sleep(0.6); ctx.heartbeat()
    s.submit(S.Task(fn, id="hangs", heavy=True))
    assert s.wait_state("hangs", S.FAILED, 10)
    assert reports and "stalled twice" in reports[0] and "waiting on WanGP" in reports[0]
    s.submit(S.Task(lambda c: "next", id="next", heavy=True))
    assert s.wait_state("next", S.DONE, 5)


def test_the_dispatcher_sleeps_instead_of_polling_when_nothing_is_due(scheds):
    s = _sched(); scheds.append(s)
    assert s._next_wake(s.clock()) is None   # idle: waits on its condition with no timeout


# ---------------------------------------------------------------- 7. admission
def test_vram_check_before_admitting_gpu_work(scheds):
    free = {"gb": 2.0}
    s = _sched(vram_free=lambda: free["gb"], vram_recheck_s=0.05); scheds.append(s)
    s.submit(S.Task(lambda c: "big", id="hy3d", heavy=True, vram_gb=8))
    time.sleep(0.2)
    assert s.tasks["hy3d"].state == S.READY
    assert any(e["ev"] == "admission_wait" for e in s.events)
    free["gb"] = 10.0
    assert s.wait_state("hy3d", S.DONE, 5)


def test_cpu_and_network_tasks_run_in_parallel_but_bounded(scheds):
    s = _sched(cpu_slots=2); scheds.append(s)
    live, peak, lk = [0], [0], threading.Lock()
    def fn(ctx):
        with lk: live[0] += 1; peak[0] = max(peak[0], live[0])
        time.sleep(0.05)
        with lk: live[0] -= 1
    for i in range(6): s.submit(S.Task(fn, id=f"net{i}"))
    assert s.wait_idle(10)
    assert peak[0] == 2


def test_gpu_work_stays_single_writer_while_cpu_work_runs_beside_it(scheds):
    s = _sched(cpu_slots=3); scheds.append(s)
    live, peak, lk = [0], [0], threading.Lock()
    def heavy(ctx):
        with lk: live[0] += 1; peak[0] = max(peak[0], live[0])
        time.sleep(0.03)
        with lk: live[0] -= 1
    light_ran = []
    for i in range(4): s.submit(S.Task(heavy, id=f"g{i}", heavy=True))
    for i in range(3): s.submit(S.Task(lambda c, i=i: light_ran.append(i), id=f"c{i}"))
    assert s.wait_idle(10)
    assert peak[0] == 1 and sorted(light_ran) == [0, 1, 2]


# ---------------------------------------------------------------- crash resume from a persisted checkpoint
def test_a_crashed_task_resumes_from_its_saved_checkpoint_in_a_new_scheduler(tmp_path):
    work = []
    def fn(ctx):
        for i in range(ctx.checkpoint.get("next", 0), 6):
            if i == 3 and not ctx.resumed: raise RuntimeError("power cut")
            work.append(i); ctx.save(next=i + 1)
        return "ok"
    s1 = _sched(store_dir=tmp_path / "ck")
    try:
        s1.submit(S.Task(fn, id="job:1"))
        assert s1.wait_state("job:1", S.FAILED, 5)
    finally:
        s1.stop()
    s2 = _sched(store_dir=tmp_path / "ck")
    try:
        t = s2.submit(S.Task(fn, id="job:1"))
        assert t.checkpoint == {"next": 3}
        assert s2.wait_state("job:1", S.DONE, 5)
    finally:
        s2.stop()
    assert work == [0, 1, 2, 3, 4, 5]


# ---------------------------------------------------------------- 8. metrics: no throughput loss
def test_no_throughput_loss_versus_one_job_at_a_time(scheds):
    """Today: one job at a time, a job holds its place while it waits on Koda. The scheduler runs the same work and frees the
    GPU during the wait, so it finishes no later (and here sooner)."""
    WORK, WAIT = 0.05, 0.3
    def fifo():
        t0 = time.perf_counter()
        for i in range(5):
            time.sleep(WORK)
            if i == 0: time.sleep(WAIT)   # waiting on Koda while holding the slot
        return time.perf_counter() - t0
    base = fifo()
    s = _sched(); scheds.append(s)
    def waits(ctx):
        if not ctx.delivery():
            threading.Timer(WAIT, lambda: s.deliver("w0")).start(); ctx.block("koda stock")
        time.sleep(WORK)
    t0 = time.perf_counter()
    s.submit(S.Task(waits, id="w0", heavy=True))
    for i in range(1, 5): s.submit(S.Task(lambda c: time.sleep(WORK), id=f"w{i}", heavy=True))
    assert s.wait_idle(10) and s.wait_state("w0", S.DONE, 5)
    took = time.perf_counter() - t0
    sm = s.summary()
    assert sm["done"] == 5 and sm["throughput_per_h"] > 0 and 0 < sm["gpu_busy_share"] <= 1.01
    assert took <= base + 0.05, (took, base)


# ---------------------------------------------------------------- the real GPU want board (gpu_lock)
@pytest.fixture
def lockfile(tmp_path, monkeypatch):
    monkeypatch.setenv("GPU_LOCK_FILE", str(tmp_path / "gpu.lock"))
    yield tmp_path / "gpu.lock"
    while gpu_lock.held_by_me(): gpu_lock.release()


def test_want_board_sees_other_live_processes_only(lockfile):
    other = f"{os.getppid()}:factory"
    gpu_lock.post_want(0, "factory scene 4", owner=other)
    gpu_lock.post_want(0, "me", owner=str(os.getpid()))
    w = gpu_lock.higher_want_elsewhere(1)
    assert w and w["owner"] == other and w["desc"] == "factory scene 4"
    assert gpu_lock.higher_want_elsewhere(0) is None   # equal priority never preempts
    gpu_lock.clear_want(owner=other)
    assert gpu_lock.higher_want_elsewhere(1) is None


def test_want_board_ignores_dead_processes_and_stale_entries(lockfile):
    d = {"999999991": {"pid": 999999991, "prio": 0, "desc": "dead", "t": time.time()},
         f"{os.getppid()}": {"pid": os.getppid(), "prio": 0, "desc": "old", "t": time.time() - 10_000}}
    gpu_lock.wants_path().write_text(json.dumps(d), encoding="utf-8")
    assert gpu_lock.higher_want_elsewhere(3) is None


def test_acquire_with_prio_leaves_a_free_lock_to_a_more_urgent_process(lockfile):
    gpu_lock.post_want(0, "breaking news", owner=f"{os.getppid()}:studio-copy")
    assert gpu_lock.acquire(desc="factory", prio=2, timeout=0.4, poll=0.05) is False
    assert not gpu_lock.held_by_me()
    assert gpu_lock.acquire(desc="plain", timeout=1) is True   # calls without prio behave exactly as before
    gpu_lock.release()
    assert gpu_lock.acquire(desc="urgent too", prio=0, timeout=1) is True
    assert json.loads(gpu_lock.meta_path().read_text())["prio"] == 0
    gpu_lock.release()


def test_acquire_posts_its_wait_and_clears_it_after(lockfile):
    gpu_lock.post_want(0, "urgent", owner=f"{os.getppid()}:x")
    seen = []
    th = threading.Thread(target=lambda: seen.append(gpu_lock.acquire(desc="waiter", prio=1, owner="me:1", timeout=0.6, poll=0.05)))
    th.start(); time.sleep(0.2)
    assert "me:1" in gpu_lock._read_wants()
    th.join(5)
    assert seen == [False] and "me:1" not in gpu_lock._read_wants()


def test_scheduler_on_the_real_gpu_lock(lockfile, scheds):
    s = S.Scheduler(owner=f"{os.getpid()}:test"); scheds.append(s)
    seen = []
    s.submit(S.Task(lambda c: seen.append(gpu_lock.status()["held"]), id="real", heavy=True))
    assert s.wait_state("real", S.DONE, 5)
    assert seen == [True] and not gpu_lock.status()["held"]


# ---------------------------------------------------------------- Studio hooks
def test_job_classes():
    assert S.job_class({"newsroom": True}) == S.P0 and S.job_class({"priority": "urgent"}) == S.P0
    assert S.job_class({}) == S.P1 and S.job_class({"editor_owned": True}) == S.P1
    assert S.job_class({"priority": "background"}) == S.P2 and S.job_class({"priority": "maintenance"}) == S.P3


def _studio(tmp_path, jobs, on, monkeypatch):
    for jid, st in jobs.items():
        d = tmp_path / jid; d.mkdir(exist_ok=True)
        (d / "state.json").write_text(json.dumps(st), encoding="utf-8")
    monkeypatch.setattr(pipeline, "_sched_on", lambda cfg=None: on)
    st = object.__new__(pipeline.Studio)
    st.jobs_dir = lambda: tmp_path
    st.current = None
    st.q = pipeline._StudioQueue(st)
    return st


def test_studio_queue_uses_classes_and_deadlines_when_on(tmp_path, monkeypatch):
    st = _studio(tmp_path, {"hand": {"created": 1}, "news": {"newsroom": True}, "bg": {"priority": "background"},
                            "due_late": {"deadline": 9e9}, "due_soon": {"deadline": 5e9}}, True, monkeypatch)
    for j in ("bg", "hand", "due_late", "news", "due_soon"): st.q.put(j)
    assert st.q.top_prio() == S.P0
    assert [st.q.get() for _ in range(5)] == ["news", "due_soon", "due_late", "hand", "bg"]


def test_studio_queue_order_is_unchanged_when_off(tmp_path, monkeypatch):
    st = _studio(tmp_path, {"hand": {}, "news": {"newsroom": True}, "ed": {"editor_owned": True},
                            "due": {"deadline": 1.0}}, False, monkeypatch)
    for j in ("hand", "due", "news", "ed"): st.q.put(j)
    assert [st.q.get() for _ in range(4)] == ["ed", "news", "hand", "due"]


class _J:
    def __init__(self, d, state): self.dir = d; self.state = dict(state); self.lines = []
    def save(self, **kw): self.state.update(kw)
    def log(self, m): self.lines.append(m)


def test_a_running_job_yields_at_a_stage_boundary_to_a_more_urgent_queued_job(tmp_path, monkeypatch, lockfile):
    st = _studio(tmp_path, {"news": {"newsroom": True}}, True, monkeypatch)
    j = _J(tmp_path / "hand", {"priority": "normal"})
    st._preempt_point(j, "hand", "voice", gpu_held=True, log=j.log)   # nothing more urgent: goes on
    st.q.put("news")
    st._preempt_point(j, "hand", "voice", gpu_held=False, log=j.log)  # not holding the GPU: nothing to hand over
    with pytest.raises(debug.Paused) as e:
        st._preempt_point(j, "hand", "voice", gpu_held=True, log=j.log)
    assert e.value.info["kind"] == "preempt" and e.value.info["stage"] == "voice"


def test_a_running_job_yields_to_a_more_urgent_process_on_the_want_board(tmp_path, monkeypatch, lockfile):
    st = _studio(tmp_path, {}, True, monkeypatch)
    j = _J(tmp_path / "bg", {"priority": "background"})
    gpu_lock.post_want(1, "Studio copy: owner waiting", owner=f"{os.getppid()}:other")
    with pytest.raises(debug.Paused) as e:
        st._preempt_point(j, "bg", "assemble", gpu_held=True, log=j.log)
    assert "owner waiting" in e.value.info["by"]


def test_a_preempted_job_is_requeued_with_its_place_and_a_metrics_line(tmp_path, monkeypatch, lockfile):
    st = _studio(tmp_path, {}, True, monkeypatch)
    j = _J(tmp_path / "hand", {"status": "running"}); (tmp_path / "hand").mkdir()
    monkeypatch.setattr(pipeline.debug, "trace", lambda *a, **k: None)
    queued = []; st._enqueue = queued.append
    st._preempted(j, "hand", {"label": "Preempted by X", "stage": "assemble", "by": "X", "prio": 1, "t": 1.0}, j.log)
    assert queued == ["hand"] and j.state["status"] == "queued" and j.state["preemptions"] == 1
    assert j.state["preempted"]["stage"] == "assemble"
    assert "resumes from here" in j.lines[-1]
    ev = json.loads((tmp_path / "_scheduler_metrics.jsonl").read_text().splitlines()[-1])
    assert ev["ev"] == "preempt" and ev["task"] == "hand"


def test_scheduler_is_off_by_default():
    from studio import config
    assert config.DEFAULTS["scheduler_on"] is False
