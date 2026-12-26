"""Job 20261225_182203: the asset manifest gate ran after premake and floored 7 beats the conveyor had accepted (3 charts,
4 licence-framed Koda clips), which changed the timeline and threw away 3 of premake's 4 drawn pieces."""
import json
import subprocess
from unittest.mock import MagicMock

import pytest

from studio import media, pipeline, plan_manifest, premake


def _clip(path, secs):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([media._bin("ffmpeg"), "-y", "-v", "error", "-f", "lavfi", "-i", f"color=c=0x406080:s=320x180:r=30:d={secs}",
                    "-pix_fmt", "yuv420p", str(path)], check=True)


@pytest.fixture
def job(tmp_path):
    _clip(tmp_path / "build" / "conveyor" / "clips" / "s1_6.mp4", 8)
    (tmp_path / "build" / "conveyor" / "state.json").write_text(json.dumps({
        "s1_6": {"rung": "koda", "file": "build/conveyor/clips/s1_6.mp4", "slot": 25.4, "fit": 3},
        "s3_2": {"rung": "koda", "file": None, "slot": 20.0}}), encoding="utf-8")
    plan = {"title": "t", "sections": [{"id": "s1", "vo": "a", "visuals": [
        {"id": "s1_6", "type": "motion", "stock": "build/conveyor/clips/s1_6.mp4", "conveyor_rung": "koda"},
        {"id": "s3_2", "type": "motion", "chart": {"kind": "bar"}, "conveyor_rung": "koda"}]}]}
    (tmp_path / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    return tmp_path, plan


def test_a_short_licence_clip_and_a_chart_beat_are_not_floored(job):
    d, plan = job
    logs = []
    am = plan_manifest.build_manifest({}, d, plan, logs.append)
    ready = {b["id"]: b["ready"] for b in am["beats"]}
    assert ready == {"s1_6": True, "s3_2": True}, logs
    assert not any("not accepted" in m for m in logs)


def test_a_black_or_broken_clip_is_still_refused(job, tmp_path):
    d, plan = job
    (d / "build" / "conveyor" / "clips" / "s1_6.mp4").write_bytes(b"0" * 2000)   # does not decode
    am = plan_manifest.build_manifest({}, d, plan, lambda m: None)
    assert {b["id"]: b["ready"] for b in am["beats"]}["s1_6"] is False


def test_the_gate_runs_before_premake_draws(tmp_path, monkeypatch):
    (tmp_path / "plan.json").write_text(json.dumps({"sections": [], "title": "t"}), encoding="utf-8")
    j = pipeline.Job(tmp_path); j.save(status="running", done=["script"], stock_plan_sent=True)
    order = []
    monkeypatch.setattr(pipeline, "stages_for", lambda mode: ["premake"])
    monkeypatch.setattr(pipeline, "GPU_STAGES", set())
    from studio import precheck
    monkeypatch.setattr(precheck, "run", lambda cfg, d, log: []); monkeypatch.setattr(precheck, "skips", lambda bad: {})
    monkeypatch.setattr(plan_manifest, "finish_planning", lambda *a, **k: order.append("finish_planning"))
    monkeypatch.setattr(plan_manifest, "gate_assemble", lambda *a, **k: order.append("gate"))
    monkeypatch.setattr(premake, "run_long", lambda *a, **k: order.append("premake"))
    class _Post(Exception): pass
    monkeypatch.setattr(pipeline.PostStage, "__enter__", lambda self: (_ for _ in ()).throw(_Post()))
    st = pipeline.Studio.__new__(pipeline.Studio); st.cancel = set(); st.live = False
    with pytest.raises(_Post):
        st._stages(j, {"mode": "long", "captions": False, "presenter": False}, {"long_renderer": "remotion"}, MagicMock(),
                   lambda m: None, lambda: False, MagicMock(), "jobX")
    assert order == ["finish_planning", "gate", "premake"]
