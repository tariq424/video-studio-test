"""Tariq's directive 2026-12-22: no silent fallback for technical errors; after assembly a hung stage fails loudly; a stall stop
ends FAILED; stock is an abstract rung (no gate of ours on Koda's delivered clip)."""
import time

import pytest

from studio import stall_guard, conveyor
from test_crash_resume import FakeJob, _studio, _one


def test_code_bug_fails_at_once_not_retried(tmp_path, monkeypatch):
    job = FakeJob(tmp_path / "jobs" / "J1")
    st = _studio(tmp_path, job, AttributeError("'_StudioQueue' object has no attribute 'qsize'"))
    assert not _one(st, monkeypatch)   # no retry timer
    assert job.state["status"] == "error"
    assert "Technical error at 'plan'" in job.state["error"] and "AttributeError" in job.state["error"]
    assert any("FAILED (technical error" in ln for ln in job.lines)


def test_other_crashes_still_retry(tmp_path, monkeypatch):
    job = FakeJob(tmp_path / "jobs" / "J1")
    st = _studio(tmp_path, job, IndexError("list index out of range"))
    assert _one(st, monkeypatch) and job.state["status"] == "queued"


def test_post_stage_overrun_is_a_reason():
    now = time.time()
    s = {"stage": "post:video_qc"}   # budget 180 s
    assert stall_guard.post_overrun(s, {}, now - 100, now) is None
    why = stall_guard.post_overrun(s, {}, now - (180 + 601), now)
    assert why and "hung after assembly" in why and "post:video_qc" in why
    assert stall_guard.post_overrun({"stage": "conveyor"}, {}, now - 10 ** 6, now) is None


class _Q:
    def qsize(self): raise AttributeError("no qsize")


class _J:
    def __init__(self, st): self.state = st; self.lines = []
    def save(self, **kw): self.state.update(kw)
    def log(self, m): self.lines.append(m)


class _Studio:
    def __init__(self, jobs): self.jobs = jobs; self.current = None; self.q = _Q()
    def job(self, jid): return self.jobs[jid]


def _guard(studio):
    g = object.__new__(stall_guard.Guard)
    g.studio = studio; g.watch = {}; g.flagged = {}; g.warned = {}; g.idle_since = None; g.last_scan = 0.0
    return g


def test_idle_watchdog_raises_on_a_broken_queue():
    g = _guard(_Studio({}))
    g.idle_since = time.time() - 3600
    with pytest.raises(AttributeError):
        g.idle_tick({}, time.time())


def test_stall_stop_ends_failed_with_reason():
    j = _J({"status": "stopped", "stage": "post:qc", "stall": {"reason": "hung: no log output for 95 min in 'post:qc'"}})
    studio = _Studio({"J1": j}); studio.q = type("Q", (), {"qsize": lambda self: 0})()
    g = _guard(studio); g.flagged["J1"] = time.time()
    g.tick({"stall_guard": True}, time.time())
    assert j.state["status"] == "error" and "stall guard" in j.state["error"] and "95 min" in j.state["error"]
    assert "J1" not in g.flagged


def test_koda_clip_skips_our_frame_check_and_video_qc():
    src = open(conveyor.__file__, encoding="utf-8").read()
    assert 'koda_asset = rung == "koda" or (rung == "stock" and c.get("via_koda"))' in src
    assert "and not koda_asset and cfg.get(\"frame_check_on\", True)" in src
    assert 'endswith(".mp4") and not koda_asset' in src


def test_canary_trim_two_beats_second_forced_to_custom_code():
    from studio import pipeline
    plan = {"sections": [
        {"id": "s0", "vo": " ".join(f"w{i}" for i in range(120)), "visuals": [
            {"id": "s0_1", "type": "motion", "prompt": "a", "director": {"vo": "x"}},
            {"id": "s0_2", "type": "chart", "chart": {}},
            {"id": "s0_3", "type": "motion", "prompt": "b"}, {"id": "s0_4", "type": "motion", "prompt": "c"}]},
        {"id": "s1", "vo": "more", "visuals": [{"id": "s1_1", "type": "motion", "prompt": "d"}]},
        {"id": "cta", "cta": True, "vo": "subscribe", "visuals": []}]}
    out = pipeline.canary_trim(plan, log=lambda *a: None)
    assert [s["id"] for s in out["sections"]] == ["s0"]
    assert [v["id"] for v in out["sections"][0]["visuals"]] == ["s0_1", "s0_3"]
    assert out["sections"][0]["visuals"][1]["canary_rung"] == "custom_code"
    assert "vo" not in out["sections"][0]["visuals"][0]["director"]
    assert len(out["sections"][0]["vo"].split()) == pipeline.CANARY_WORDS
    assert out["sections"][0]["thinned"] is True   # canary 1: thinning must not fold the 2 beats into one
    from studio import conveyor as _c
    assert _c.thin({"conveyor_beat_secs": 22}, out, lambda m: None) == 0


def test_canary_needs_two_picture_beats():
    from studio import pipeline
    with pytest.raises(RuntimeError):
        pipeline.canary_trim({"sections": [{"id": "s0", "vo": "a", "visuals": [{"id": "s0_1", "prompt": "a"}]}]}, log=lambda *a: None)


def test_conveyor_honours_the_canary_rung():
    src = open(conveyor.__file__, encoding="utf-8").read()
    assert '[v["canary_rung"]] if v.get("canary_rung") in RUNGS else _walk_order(' in src
