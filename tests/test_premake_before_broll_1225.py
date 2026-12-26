"""owner 2026-12-25: every asset is made before broll; premake finishes before the hand-off; broll only checks the files."""
import json
from types import SimpleNamespace

from studio import pipeline


def test_premake_runs_before_broll_and_broll_right_before_assemble():
    st = pipeline.STAGES
    assert st.index("conveyor") < st.index("premake") < st.index("broll") < st.index("assemble")
    assert st.index("broll") == st.index("assemble") - 1
    long_order = pipeline.stages_for("long")
    assert long_order.index("premake") < long_order.index("broll")


def _job(tmp_path, man=None):
    (tmp_path / "build").mkdir()
    if man is not None: (tmp_path / "build" / "plan_assets.json").write_text(json.dumps(man))
    return SimpleNamespace(dir=tmp_path)


def test_broll_gate_says_when_premake_left_a_file_missing(tmp_path):
    logs = []
    pipeline._premake_check(_job(tmp_path, {"timeline_media": ["a", "b"], "missing": ["build/public/b.mp4"]}), logs.append)
    assert "missing 1 file" in logs[0]
    logs2 = []
    t2 = tmp_path / "x"; t2.mkdir()
    pipeline._premake_check(_job(t2, {"timeline_media": ["a", "b"], "missing": []}), logs2.append)
    assert "2 timeline file(s) all on disk" in logs2[0]


def test_broll_gate_says_when_premake_never_ran(tmp_path):
    logs = []
    pipeline._premake_check(_job(tmp_path), logs.append)
    assert "premake has not run" in logs[0]
