"""Owner 2026-12-14: "upon crash save system state, fix the bug, don't wait for me. resume." + failed jobs listed last
(except the newest) + stylized pictures never told "Photorealistic"."""
import json
import queue
import threading
from pathlib import Path

import pytest

from studio import pipeline, imagegen, stylized


class FakeJob:
    def __init__(self, d):
        self.dir = Path(d); self.dir.mkdir(parents=True, exist_ok=True)
        self.state = {"stage": "plan", "done": ["transcript"], "status": "running"}
        (self.dir / "state.json").write_text(json.dumps(self.state), encoding="utf-8")
        (self.dir / "build").mkdir(exist_ok=True)
        (self.dir / "build" / "plan.json").write_text('{"sections": []}', encoding="utf-8")
        self.lines = []

    def log(self, m): self.lines.append(m)

    def save(self, **kw): self.state.update(kw)


def _studio(tmp_path, job, err):
    st = object.__new__(pipeline.Studio)
    st.q = queue.Queue(); st.cancel = set(); st.current = None
    st.job = lambda jid: job
    st.jobs_dir = lambda: tmp_path / "jobs"
    st.enqueued = []
    st._enqueue = lambda jid: st.enqueued.append(jid)
    def run(jid): raise err
    st._run = run
    return st


def _one(st, monkeypatch):
    timers = []
    class T:
        def __init__(self, s, fn): timers.append(fn)
        def start(self): pass
    monkeypatch.setattr(pipeline.threading, "Timer", T)
    monkeypatch.setattr(pipeline.gpu_lock, "release", lambda *a, **k: None)
    st.q.put("J1")
    class Done(Exception): pass
    orig = st.q.get; calls = {"n": 0}
    def get():
        calls["n"] += 1
        if calls["n"] > 1: raise Done
        return orig()
    st.q.get = get
    with pytest.raises(Done): st._worker()
    return timers


def test_crash_in_an_early_stage_is_saved_and_retried(tmp_path, monkeypatch):
    job = FakeJob(tmp_path / "jobs" / "J1")
    st = _studio(tmp_path, job, IndexError("list index out of range"))
    timers = _one(st, monkeypatch)
    assert job.state["status"] == "queued" and job.state["auto_retries"] == 1 and job.state["retry_stage"] == "plan"
    assert timers, "a retry is scheduled"
    snaps = list((job.dir / "crash").glob("*/crash.json"))
    assert len(snaps) == 1
    rec = json.loads(snaps[0].read_text(encoding="utf-8"))
    assert rec["stage"] == "plan" and rec["done"] == ["transcript"] and "IndexError" in rec["traceback"]
    assert (snaps[0].parent / "state.json").exists() and (snaps[0].parent / "build_plan.json").exists()
    inbox = (tmp_path / "crashes" / "inbox.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(inbox[-1])["job"] == "J1"


def test_three_tries_per_stage_then_failed(tmp_path, monkeypatch):
    job = FakeJob(tmp_path / "jobs" / "J1"); job.state.update(auto_retries=3, retry_stage="plan")
    st = _studio(tmp_path, job, IndexError("boom"))
    timers = _one(st, monkeypatch)
    assert job.state["status"] == "error"
    # Tariq 2026-12-19: no 60 s retry any more, but a flagged crash-loop auto-resume (or the needs-a-fix flag) - never silent
    assert len(timers) <= 1 and "CRASH LOOP" in str(job.state.get("crash_flag"))


def test_new_stage_gets_fresh_tries(tmp_path, monkeypatch):
    job = FakeJob(tmp_path / "jobs" / "J1"); job.state.update(auto_retries=3, retry_stage="transcript")
    st = _studio(tmp_path, job, IndexError("boom"))
    assert _one(st, monkeypatch)
    assert job.state["auto_retries"] == 1


def test_owner_needed_failure_is_not_retried(tmp_path, monkeypatch):
    job = FakeJob(tmp_path / "jobs" / "J1")
    st = _studio(tmp_path, job, RuntimeError("WanGP is not running. Start Wan2GP in Pinokio, then press Resume."))
    assert not _one(st, monkeypatch)
    assert job.state["status"] == "error"


def test_failed_jobs_last_except_newest():
    jobs = [{"id": "a", "status": "finished"}, {"id": "b", "status": "error"}, {"id": "c", "status": "finished"},
            {"id": "d", "status": "stopped"}, {"id": "e", "status": "running"}, {"id": "f", "status": "paused"}]
    assert [s["id"] for s in pipeline.order_failed_last(jobs)] == ["a", "b", "c", "e", "d", "f"]
    assert pipeline.order_failed_last([]) == []


def test_stylized_prompt_never_photorealistic(monkeypatch):
    p, st = stylized.prompt("a ship in a storm", "")
    sec = {"id": "b1", "vo": "x", "described_prompt": p, "stylized": True}
    monkeypatch.setattr(imagegen, "_facts", lambda: "")
    out = imagegen._text_prompt({}, sec, print, 2000)
    assert "Photorealistic" not in out and p[:40] in out
    plain = imagegen._text_prompt({}, dict(sec, stylized=False), print, 2000)
    assert "Photorealistic" in plain


def test_stylized_make_marks_the_request(tmp_path, monkeypatch):
    seen = {}
    def gen(c, sd, sec, key, log, aspect="16:9"):
        seen.update(sec); return None, None, None
    monkeypatch.setattr(imagegen, "generate", gen)
    stylized.make({}, "a ship", "the ship sank", tmp_path / "o.jpg", "b1")
    assert seen.get("stylized") is True and seen["described_prompt"]
