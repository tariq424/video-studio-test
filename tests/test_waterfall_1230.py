"""Dot's spec B (2026-12-30): measure before changing. The waterfall splits a job's wall time into two lanes (the Short runs
beside the explainer), rung tries into fired / hand-off / timeout / failed, and reads GPU wait and hold from build/timing.jsonl.
A fixed fixture log gives the same numbers before and after every speed change."""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import waterfall, timing, gpu_lock  # noqa: E402

LOG = """[10:00:00] == precheck ==
[10:01:00] == script ==
[10:05:00] == short_script ==
[10:06:00] == conveyor ==
[10:06:30] == short_fallback ==
[10:07:00]   s0_1: stock: failed (40s): stock: none of 3 candidate(s) passed
[10:08:00]   s0_1: makers: failed (90s): makers landed a still; animated_still takes it
[10:09:00]   s0_1: stage: failed (120s): timed out after 120 s (its processes were stopped)
[10:10:00]   s0_1: animated_still: fired (30s): animated still
[10:10:10]   bundling once for 3 piece(s)...
[10:20:10]   rendering 3 piece(s), up to 3 at a time: 0-10
[10:30:00]   model call failed (), retrying
[10:40:00]   plan stage: 3/3 drawn piece(s) pre-drawn (60s of cards and drawings; 3 rendered now in 1200s)
[10:41:00] == short_premake ==
[10:50:00] == premake ==
[11:00:00] Post-assembly 1/2: frame QC - started (budget 1800s)
[11:10:00] Post-assembly frame QC: DONE in 600s
[11:10:01] Finished.
"""


def _job(tmp_path):
    j = tmp_path / "job"; j.mkdir(); (j / "log.txt").write_text(LOG, encoding="utf-8")
    (j / "state.json").write_text(json.dumps({"mode": "long"}), encoding="utf-8")
    return j


def test_fixture_waterfall_numbers(tmp_path):
    a = waterfall.analyse(_job(tmp_path))
    assert a["wall_s"] == 70 * 60 + 1
    main = {r["stage"]: r["secs"] for r in a["lanes"]["main"]}
    assert main["conveyor"] == 44 * 60 and main["premake"] == 10 * 60, main
    short = {r["stage"]: r["secs"] for r in a["lanes"]["short"]}
    assert short["short_fallback"] == 34 * 60 + 30 and short["short_premake"] == 9 * 60, short   # ends at the main lane's next marker
    rt = a["rung_totals"]
    assert rt == {"fired": 30, "handoff": 90, "timeout": 120, "failed": 40}, rt
    kinds = {s["kind"]: s["secs"] for s in a["sinks"]}
    assert kinds["remotion_bundle"] == 600 and kinds["predraw"] == 1200 and kinds["model_call_stall"] == 590
    assert kinds["post:frame QC"] == 600


def test_gpu_wait_and_hold_go_to_the_ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("GPU_LOCK_FILE", str(tmp_path / "gpu.lock"))
    j = _job(tmp_path)
    monkeypatch.setattr(gpu_lock, "TIMING_HOOK", timing.hook_for(j))
    assert gpu_lock.acquire("unit test")
    gpu_lock._since -= 5                     # pretend it was held 5 s
    gpu_lock.release()
    rows = timing.read(j)
    assert any(r["kind"] == "gpu_hold" and r["secs"] >= 5 and r["desc"] == "unit test" for r in rows), rows
    a = waterfall.analyse(j)
    assert a["gpu"].get("gpu_hold", 0) >= 5


def test_saved_baseline_logs_parse():
    """Baselines from real jobs (skipped where the jobs folder is absent)."""
    import pytest
    j = Path(r"F:/videos_test/jobs/20261229_013352")
    if not (j / "log.txt").is_file(): pytest.skip("no saved job log here")
    a = waterfall.analyse(j)
    assert a["rung_totals"]["failed"] + a["rung_totals"]["timeout"] > a["rung_totals"]["fired"]
