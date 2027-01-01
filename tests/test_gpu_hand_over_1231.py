"""Owner 2026-12-31 (job 20261231_155900): the Short's media was done at 16:47 and it sat ~64 min waiting for the GPU behind
the explainer's 82-min conveyor, which held the GPU for its whole stage. Between beats the conveyor now hands the GPU to the
job's other cut when that cut is waiting, and takes it back (blocking) before its next beat."""
import threading
import time

from app.studio import gpu_lock


def test_the_waiting_cut_gets_the_gpu_between_beats_and_the_holder_gets_it_back(tmp_path, monkeypatch):
    monkeypatch.setenv("GPU_LOCK_FILE", str(tmp_path / "gpu.lock"))
    order = []
    assert gpu_lock.acquire(desc="conveyor")
    gpu_lock.acquire(desc="conveyor nested")           # held two levels deep, like a stage plus a rung

    def short_cut():
        me = threading.get_ident()
        gpu_lock.LOCAL_WANT.add(me)
        try:
            gpu_lock.acquire(desc="short_premake")
        finally:
            gpu_lock.LOCAL_WANT.discard(me)
        order.append("short has it"); time.sleep(0.3); order.append("short done")
        gpu_lock.release()

    t = threading.Thread(target=short_cut); t.start()
    time.sleep(0.5)                                     # the Short is waiting now
    assert order == []
    assert gpu_lock.hand_over("conveyor before s3_5") is True
    order.append("conveyor back")
    t.join(5)
    assert order == ["short has it", "short done", "conveyor back"]
    assert gpu_lock.held_by_me()
    gpu_lock.release(); assert gpu_lock.held_by_me()   # the nesting depth came back too
    gpu_lock.release(); assert not gpu_lock.held_by_me()


def test_no_one_waiting_means_no_hand_over(tmp_path, monkeypatch):
    monkeypatch.setenv("GPU_LOCK_FILE", str(tmp_path / "gpu.lock"))
    assert gpu_lock.acquire(desc="conveyor")
    try:
        assert gpu_lock.hand_over("conveyor before s0_1") is False and gpu_lock.held_by_me()
    finally:
        gpu_lock.release()
