"""Phase A4 (2026-12-19): post-assembly stages are named, bounded, and always flip to done/timeout/failed."""
import time
import pytest
from app.studio import pipeline as P


class FakeJob:
    def __init__(self): self.state = {}
    def save(self, **kw): self.state.update(kw)


def test_stage_done_and_shows_what_runs():
    j, logs = FakeJob(), []
    with P.PostStage(j, "smoke", logs.append, lambda: False, {}, 1, 5):
        assert j.state["stage"] == "post:smoke" and "Post-assembly 1/5: smoke test" in j.state["prog"]["where"]
    assert j.state["post_stages"]["smoke"]["status"] == "done"


def test_stage_timeout_stops_loop():
    j, logs = FakeJob(), []
    with P.PostStage(j, "gemini", logs.append, lambda: False, {"post_stage_timeouts": {"gemini": 0.05}}, 4, 5) as ps:
        t0 = time.time()
        while not ps.stop(): time.sleep(0.01)
        assert time.time() - t0 < 2
    assert j.state["post_stages"]["gemini"]["status"] == "timeout"
    assert any("TIMEOUT" in l for l in logs)


def test_stage_failure_never_stops_job_but_pause_propagates():
    j = FakeJob()
    with P.PostStage(j, "qc", lambda *_: None, lambda: False, {}, 5, 5):
        raise ValueError("boom")
    assert j.state["post_stages"]["qc"]["status"] == "failed" and "boom" in j.state["post_stages"]["qc"]["error"]
    with pytest.raises(RuntimeError):
        with P.PostStage(j, "smoke", lambda *_: None, lambda: False, {}, 1, 5):
            raise RuntimeError("cancelled")
    assert j.state["post_stages"]["smoke"]["status"] == "stopped"
