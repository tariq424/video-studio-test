"""Owner 2026-12-31 (job 20261231_155900): the 4-min login / service preflight ran after the script; it now starts in the
background when the script stage starts, and the first asset stage only joins it."""
import threading
import time
from types import SimpleNamespace

from app.studio import pipeline, plan_manifest


def test_the_preflight_runs_beside_the_script_and_the_asset_stage_joins_it(tmp_path, monkeypatch):
    calls, done = [], {"v": False}

    def fake(cfg, job_dir, log=print, mode="long"):
        if done["v"]: calls.append("cached"); return
        calls.append(("start", threading.current_thread().name)); time.sleep(0.4); done["v"] = True; calls.append("done")

    monkeypatch.setattr(plan_manifest, "preflight_services", fake)
    monkeypatch.setattr(pipeline, "_PREFLIGHT", {})
    j = SimpleNamespace(dir=tmp_path / "20261231_155900")
    t0 = time.time()
    t = pipeline.start_preflight({}, j, lambda m: None, "both")
    assert t is not None and time.time() - t0 < 0.2          # returns at once: the script is written meanwhile
    assert pipeline.start_preflight({}, j, lambda m: None, "both") is t   # never twice
    pipeline._asset_preflight({}, j, lambda m: None, "both")  # the first asset stage
    assert calls[0][0] == "start" and calls[0][1].startswith("preflight-")
    assert calls[1:] == ["done", "cached"]
