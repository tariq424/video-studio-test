"""2026-12-24 (owner: "build the Short and explainer parallelism"): in a long + Short job the Short's chain (PAR_SHORT) runs in a
side thread beside the explainer's once both scripts are written; the post-assembly checks wait for both."""
import json
import threading
import time
from unittest.mock import MagicMock

import pytest

from studio import pipeline, premake, precheck, plan_manifest, review, flow_batch

STAGES = ["script", "short_script", "review", "short_review", "short_premake", "captions", "premake"]


class _Post(Exception):
    pass


def _setup(tmp_path, monkeypatch, short_secs=0.4, long_secs=0.4, short_err=None, par=True):
    (tmp_path / "short").mkdir()
    (tmp_path / "plan.json").write_text(json.dumps({"sections": [], "title": "t"}), encoding="utf-8")
    (tmp_path / "short" / "plan.json").write_text(json.dumps({"sections": [], "title": "t"}), encoding="utf-8")
    j = pipeline.Job(tmp_path)
    j.save(status="running", done=["script", "short_script", "review"], stock_plan_sent=True)
    monkeypatch.setattr(pipeline, "stages_for", lambda mode: list(STAGES))
    monkeypatch.setattr(pipeline, "GPU_STAGES", set())
    monkeypatch.setattr(precheck, "run", lambda cfg, d, log: [])
    monkeypatch.setattr(precheck, "skips", lambda bad: {})
    monkeypatch.setattr(review, "collect", lambda *a, **k: (None, False))
    monkeypatch.setattr(plan_manifest, "finish_planning", lambda *a, **k: None)
    ran = {}
    def run_short(*a, **k):
        t0 = time.monotonic(); time.sleep(short_secs)
        if short_err: raise short_err
        ran["short"] = (threading.current_thread().name, t0, time.monotonic())
    def run_long(*a, **k):
        t0 = time.monotonic(); time.sleep(long_secs); ran["long"] = (threading.current_thread().name, t0, time.monotonic())
    monkeypatch.setattr(premake, "run_short", run_short)
    monkeypatch.setattr(premake, "run_long", run_long)
    def post_enter(self):
        ran["post"] = (set(j.state.get("done", [])), time.monotonic()); raise _Post()
    monkeypatch.setattr(pipeline.PostStage, "__enter__", post_enter)
    st = pipeline.Studio.__new__(pipeline.Studio); st.cancel = set(); st.live = False
    s = {"mode": "both", "captions": False, "presenter": False}
    cfg = {"parallel_short": par, "long_renderer": "remotion"}
    return st, j, s, cfg, ran


def _run(st, j, s, cfg, jid="job1"):
    try: st._stages(j, s, cfg, MagicMock(), lambda m: None, lambda: False, MagicMock(), jid)
    finally: pipeline.join_side(jid)


def test_short_runs_in_a_side_thread_beside_the_explainer(tmp_path, monkeypatch):
    st, j, s, cfg, ran = _setup(tmp_path, monkeypatch)
    t0 = time.monotonic()
    with pytest.raises(_Post): _run(st, j, s, cfg)
    assert ran["short"][0].startswith("short-side-") and not ran["long"][0].startswith("short-side-")
    assert ran["short"][1] < ran["long"][2] and ran["long"][1] < ran["short"][2]          # the two overlapped
    assert time.monotonic() - t0 < 0.75                                                  # not 0.4 + 0.4 one after the other
    done, post_t = ran["post"]
    assert {"short_review", "short_premake", "captions", "premake"} <= done               # post waits for both chains
    assert post_t >= max(ran["short"][2], ran["long"][2])


def test_the_short_side_error_fails_the_job(tmp_path, monkeypatch):
    st, j, s, cfg, ran = _setup(tmp_path, monkeypatch, short_err=ValueError("short broke"))
    with pytest.raises(ValueError, match="short broke"): _run(st, j, s, cfg)
    assert "post" not in ran and "long" in ran


def test_parallel_short_off_keeps_one_thread(tmp_path, monkeypatch):
    st, j, s, cfg, ran = _setup(tmp_path, monkeypatch, par=False)
    with pytest.raises(_Post): _run(st, j, s, cfg)
    assert not ran["short"][0].startswith("short-side-")
    assert ran["short"][2] <= ran["long"][1]                                             # Short first, then the explainer


def test_mark_done_keeps_both_threads_stages(tmp_path):
    j = pipeline.Job(tmp_path); j.save(done=[])
    names = [f"s{i}" for i in range(40)]
    ts = [threading.Thread(target=j.mark_done, args=(n,)) for n in names]
    for t in ts: t.start()
    for t in ts: t.join()
    assert sorted(j.state["done"]) == sorted(names)


def test_flow_batches_take_turns(tmp_path, monkeypatch):
    monkeypatch.setattr(flow_batch, "enabled", lambda cfg: (True, ""))
    inside, most = [0], [0]
    def one(cfg, job, chunk, log, stop, sub, wd, project, n, k):
        inside[0] += 1; most[0] = max(most[0], inside[0]); time.sleep(0.2); inside[0] -= 1
        return {b["id"]: tmp_path / f"{b['id']}.jpg" for b in chunk}, 0
    monkeypatch.setattr(flow_batch, "_one", one)
    beats = lambda p: [{"id": f"{p}{i}", "prompt": "x"} for i in range(3)]
    ts = [threading.Thread(target=flow_batch.run, args=({}, tmp_path / sub, beats(sub[0]), lambda m: None), kwargs={"sub": sub})
          for sub in ("a_long", "b_short")]
    for t in ts: t.start()
    for t in ts: t.join()
    assert most[0] == 1
