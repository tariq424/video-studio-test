"""owner 2026-12-14: never sit waiting on a GPU another job (the Factory) holds - GPU rungs give up fast, the next rung runs,
and a beat only the GPU could serve is revisited once this job has the GPU."""
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP))
from studio import conveyor, gpu_lock  # noqa: E402


@pytest.fixture
def other_holder(tmp_path, monkeypatch):
    """Another process (standing in for the Factory) holds the machine-wide GPU lock."""
    lock = tmp_path / "gpu.lock"
    monkeypatch.setenv("GPU_LOCK_FILE", str(lock))
    code = textwrap.dedent(f"""
        import sys, time; sys.path.insert(0, {str(APP)!r})
        from studio import gpu_lock
        gpu_lock.acquire("factory: blender build"); print("held", flush=True); time.sleep(20)
    """)
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True,
                         env={**__import__("os").environ, "GPU_LOCK_FILE": str(lock)})
    assert p.stdout.readline().strip() == "held"
    yield lock
    p.kill(); p.wait()
    gpu_lock.set_yield(None)


def test_gpu_light_gives_up_fast_and_says_who_holds_it(other_holder):
    assert gpu_lock.busy_elsewhere()["desc"] == "factory: blender build"
    gpu_lock.set_yield(0.5)
    gave = gpu_lock.watch_give_ups()
    t0 = time.time()
    with pytest.raises(gpu_lock.GpuBusy) as e:
        with gpu_lock.holder("STAGE scene b3"):
            pass
    assert time.time() - t0 < 3 and "factory: blender build" in str(e.value)
    assert gpu_lock.acquire("Unreal rung", timeout=3600) is False   # an explicit long wait is cut short too
    assert gave == ["STAGE scene b3", "Unreal rung"]


def test_a_beat_skips_the_busy_gpu_rung_takes_the_next_and_marks_only_card_beats(other_holder, tmp_path, monkeypatch):
    import studio.director as d
    monkeypatch.setattr(d, "provenance", lambda *a, **k: None)

    def stage(c):
        with gpu_lock.holder("STAGE scene"):
            return None, "never here"

    def stylized(c):
        Path(c["out"]).write_bytes(b"\0" * 20000); return c["out"], "woodcut"
    monkeypatch.setattr(conveyor, "RUNGS", {"stage": stage, "stylized": stylized})
    gpu_lock.set_yield(0.5)
    v = {"id": "b1", "type": "still"}; s = {"id": "s", "vo": "x", "visuals": [v]}
    t0 = time.time()
    rec = conveyor.beat({"conveyor_rungs": ["stage", "stylized"]}, tmp_path, {"sections": [s]}, s, v, 4.0, {}, 0, {}, print, lambda: False)
    assert rec["rung"] == "stylized" and "revisit" not in rec and time.time() - t0 < 5   # the next medium, no waiting
    w = {"id": "b2", "type": "still"}; s2 = {"id": "s2", "vo": "y", "visuals": [w]}
    rec2 = conveyor.beat({"conveyor_rungs": ["stage"]}, tmp_path, {"sections": [s2]}, s2, w, 4.0, {}, 0, {}, print, lambda: False)
    assert rec2["rung"] == "card" and rec2["revisit"] == "gpu"


def test_conveyor_rungs_borrow_the_jobs_own_gpu_hold(tmp_path, monkeypatch):
    """The bug under it all: STAGE's own holder() blocked on its own job's hold until the rung cap."""
    monkeypatch.setenv("GPU_LOCK_FILE", str(tmp_path / "gpu.lock"))
    assert gpu_lock.acquire("job:x:conveyor")
    try:
        def stage(c):
            with gpu_lock.holder("STAGE scene"):
                return "ok", "drawn"
        t0 = time.time()
        assert conveyor._timed(stage, {}, 5) == ("ok", "drawn") and time.time() - t0 < 2
    finally:
        gpu_lock.release()


def test_revisit_walks_marked_beats_again_once_the_gpu_is_free(tmp_path, monkeypatch):
    import studio.director as d
    monkeypatch.setattr(d, "provenance", lambda *a, **k: None)
    monkeypatch.setattr(d, "_cast_names", lambda job: [])
    import studio.footage as f
    monkeypatch.setattr(f, "ensure_vet_model", lambda *a, **k: None)
    monkeypatch.setattr(f, "unload_vet_model", lambda *a, **k: None)
    monkeypatch.setattr(conveyor, "slot_secs", lambda *a, **k: {})

    def stage(c):
        Path(c["out"]).write_bytes(b"\0" * 20000); return c["out"], "STAGE scene"
    monkeypatch.setattr(conveyor, "RUNGS", {"stage": stage})
    a = {"id": "b1", "type": "motion"}; b = {"id": "b2", "type": "motion"}
    plan = {"sections": [{"id": "s", "vo": "x", "visuals": [a, b]}]}
    conveyor._write(conveyor._dir(tmp_path) / "state.json", {"b1": {"rung": "card", "revisit": "gpu"}, "b2": {"rung": "stock"}})
    assert conveyor.pending_revisits(tmp_path) == ["b1"]
    n = conveyor.revisit({"conveyor_rungs": ["stage"]}, tmp_path, plan, print)
    assert n == 1 and conveyor.pending_revisits(tmp_path) == []
    st = conveyor._read(conveyor._dir(tmp_path) / "state.json", {})
    assert st["b1"]["rung"] == "stage" and st["b1"]["revisited"] and st["b2"] == {"rung": "stock"}
    assert a["stock"] == "build/conveyor/clips/b1.mp4"


def test_picture_stages_of_both_video_kinds_are_gpu_light():
    from studio import pipeline
    assert {"conveyor", "broll", "short_stock"} <= pipeline.GPU_LIGHT <= pipeline.GPU_STAGES
    assert "short_voice" not in pipeline.GPU_LIGHT and "assemble" not in pipeline.GPU_LIGHT   # those really need the GPU
