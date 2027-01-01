"""Owner 2027-01-01 (job 20270101_024353): the Short's pre-render held the GPU for 47 min (03:33-04:20), 19.5 min of it a
Remotion bundle (a folder copy, no GPU work) and 30 s pauses after browser-start flakes, while the explainer's conveyor waited
2818 s for the GPU before beat s3_0. A stretch with no GPU work now lends the GPU to the job's other cut when it is waiting and
takes it back afterwards."""
import threading
import time

from app.studio import gpu_lock


def test_a_waiting_cut_gets_the_gpu_for_a_no_gpu_stretch(tmp_path, monkeypatch):
    monkeypatch.setenv("GPU_LOCK_FILE", str(tmp_path / "gpu.lock"))
    order = []
    assert gpu_lock.acquire(desc="short_premake")
    gpu_lock.acquire(desc="short_premake nested")

    def conveyor():
        me = threading.get_ident()
        gpu_lock.LOCAL_WANT.add(me)
        try:
            got = gpu_lock.acquire(desc="conveyor before s3_0", timeout=5)
        finally:
            gpu_lock.LOCAL_WANT.discard(me)
        if not got: order.append("conveyor never got it"); return
        order.append("conveyor has it"); time.sleep(0.2); order.append("conveyor done")
        gpu_lock.release()

    t = threading.Thread(target=conveyor, daemon=True); t.start()
    time.sleep(0.5)
    if not hasattr(gpu_lock, "off_gpu"):
        gpu_lock.release(); gpu_lock.release(); t.join(6)
        raise AssertionError("no off_gpu: the pre-render keeps the GPU through its bundle")
    with gpu_lock.off_gpu("short_premake", what="bundling") as lent:
        assert lent is True and not gpu_lock.held_by_me()
        time.sleep(0.6)                                  # the bundle copy
        order.append("bundled")
    order.append("render")
    t.join(5)
    assert order[:2] == ["conveyor has it", "conveyor done"] and order[-1] == "render"
    assert gpu_lock.held_by_me()
    gpu_lock.release(); assert gpu_lock.held_by_me()    # the nesting depth came back
    gpu_lock.release(); assert not gpu_lock.held_by_me()


def test_nobody_waiting_keeps_the_gpu(tmp_path, monkeypatch):
    monkeypatch.setenv("GPU_LOCK_FILE", str(tmp_path / "gpu.lock"))
    assert gpu_lock.acquire(desc="premake")
    try:
        with gpu_lock.off_gpu("premake", what="bundling") as lent:
            assert lent is False and gpu_lock.held_by_me()
    finally:
        gpu_lock.release()


def test_not_holding_is_a_no_op(tmp_path, monkeypatch):
    monkeypatch.setenv("GPU_LOCK_FILE", str(tmp_path / "gpu.lock"))
    with gpu_lock.off_gpu("premake") as lent:
        assert lent is False and not gpu_lock.held_by_me()


def test_the_bundle_runs_off_the_gpu(tmp_path, monkeypatch):
    import importlib
    import test_render_speed as trs
    explainer = trs.explainer                                   # the same module copy the fixture patches
    procs = importlib.import_module(explainer.__package__ + ".procs")
    job, rdir, out, cmd = trs._job(tmp_path, monkeypatch, {})
    monkeypatch.setattr(explainer, "_free_gb", lambda: 64.0)
    seen = []
    real = procs.run_tree

    class _Off:
        def __init__(self, *a, **k): pass
        def __enter__(self): seen.append("off"); return True
        def __exit__(self, *a): seen.append("on"); return False
    monkeypatch.setattr(explainer.gpu_lock, "off_gpu", _Off)

    def run_tree(c, *a, **k):
        if "bundle" in c: seen.append("bundle")
        return real(c, *a, **k)
    monkeypatch.setattr(procs, "run_tree", run_tree)
    explainer._render_chunked(job, {}, lambda m: None, lambda: False, rdir, out, 12.0, 3, cmd)
    assert seen[:3] == ["off", "bundle", "on"]
