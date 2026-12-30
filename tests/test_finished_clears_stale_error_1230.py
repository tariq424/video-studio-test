"""Job 20261230_031429 finished cleanly, but its state.json still said error "Failed: no heartbeat for 12 min ... (watchdog)":
a false watchdog flip mid-run was never reconciled. A job that finishes keeps the old error only in error_history."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import pipeline  # noqa: E402


def test_finishing_moves_a_stale_error_to_history(tmp_path):
    (tmp_path / "state.json").write_text(json.dumps({"status": "running", "stage": "short_premake",
        "error": "Failed: no heartbeat for 12 min and Studio is not answering (stage 'short_premake')"}), encoding="utf-8")
    j = pipeline.Job(tmp_path)
    j.save(status="finished", stage="done")
    s = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert s["status"] == "finished" and not s.get("error")
    assert s["error_history"][-1]["error"].startswith("Failed: no heartbeat")


def test_a_failed_save_keeps_its_error(tmp_path):
    j = pipeline.Job(tmp_path)
    j.save(status="failed", error="real failure")
    assert json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))["error"] == "real failure"
