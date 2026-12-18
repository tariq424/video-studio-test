import json
from pathlib import Path

from studio import revisit


def test_classify_transient_vs_deterministic():
    assert revisit.classify_failure("HTTP 503 service unavailable") == "transient"
    assert revisit.classify_failure("connection reset by peer") == "transient"
    assert revisit.classify_failure("no such file or directory") == "deterministic"
    assert revisit.classify_failure("error: FileNotFoundError: missing voice.wav") == "deterministic"


def test_plant_appends_to_state_json(tmp_path):
    (tmp_path / "state.json").write_text("{}", encoding="utf-8")
    revisit.plant(tmp_path, beat_id="s3", stage="voice", rung="tts", failure_class="deterministic", reason="all engines failed")
    st = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert len(st["revisit_queue"]) == 1
    assert st["revisit_queue"][0]["id"] == "s3"
    assert st["revisit_queue"][0]["class"] == "deterministic"


def test_run_once_transient_retries_once():
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise TimeoutError("timed out")
        return "ok"

    assert revisit.run_once_transient(flaky, log=None) == "ok"
    assert calls["n"] == 2