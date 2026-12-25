"""2026-12-23 (5-minute test job): "Stop video" asked during the conveyor waited for every beat to be walked - the walk only
checked the hard Abort. It now stops (or pauses) between beats; the walked beats are kept, so the resume starts at the next."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import conveyor, scene_lib, debug  # noqa: E402


@pytest.fixture(autouse=True)
def _no_enforce_video_qc(monkeypatch):
    from studio import video_qc
    monkeypatch.setattr(video_qc, "enforce_on", lambda cfg: False)


def _setup(tmp_path, monkeypatch, n=4):
    job = tmp_path / "job"; (job / "build" / "conveyor").mkdir(parents=True)
    (job / "state.json").write_text(json.dumps({"status": "running"}), encoding="utf-8")
    ids = [f"s0_{i}" for i in range(n)]
    plan = {"sections": [{"id": "s0", "vo": "a b c", "thinned": True, "visuals": [{"id": i, "type": "motion", "prompt": "x"} for i in ids]}]}
    (job / "build" / "conveyor" / "pool.json").write_text(json.dumps({i: {"look": "specific", "subject": "x"} for i in ids}), encoding="utf-8")
    from studio import director, story_facts, footage
    monkeypatch.setattr(story_facts, "with_facts", lambda cfg, job, log: cfg)
    monkeypatch.setattr(director, "route_plan", lambda *a, **k: None)
    monkeypatch.setattr(director, "_cast_names", lambda job: [])
    monkeypatch.setattr(footage, "ensure_vet_model", lambda cfg, log: None)
    monkeypatch.setattr(footage, "unload_vet_model", lambda cfg: None)
    monkeypatch.setattr(conveyor, "start", lambda *a, **k: None)
    monkeypatch.setattr(conveyor, "slot_secs", lambda *a, **k: {i: 5.0 for i in ids})
    monkeypatch.setattr(conveyor, "legal_budget", lambda *a, **k: None)
    monkeypatch.setattr(scene_lib, "bundle", lambda log=print: None)
    return job, plan


def test_stop_video_takes_effect_between_beats_and_keeps_walked_beats(tmp_path, monkeypatch):
    job, plan = _setup(tmp_path, monkeypatch)
    walked = []

    def fake_beat(cfg, job_, plan_, s, v, secs, row, idx, prev, log, stop, named=(), legal=None, **k):
        walked.append(v["id"])
        if len(walked) == 2:   # "Stop video" pressed while beat 2 walks
            st = json.loads((job / "state.json").read_text(encoding="utf-8")); st.update(pause_req=True, cancel_req=True)
            (job / "state.json").write_text(json.dumps(st), encoding="utf-8")
        return {"rung": "flow", "fit": 3, "tries": [], "look": "specific", "state": "locked", "clip": "x.mp4"}
    monkeypatch.setattr(conveyor, "beat", fake_beat)
    monkeypatch.setattr(conveyor, "locked", lambda job_, v, state: (state.get(v["id"]) or {}).get("state") in ("done", "locked"))
    with pytest.raises(debug.Paused) as e:
        conveyor.run({}, job, plan, lambda m: None)
    assert e.value.info["kind"] == "manual" and e.value.info["where"] == "conveyor"
    assert walked == ["s0_0", "s0_1"]   # not all four
    saved = json.loads((job / "build" / "conveyor" / "state.json").read_text(encoding="utf-8"))
    assert saved["s0_0"]["state"] == saved["s0_1"]["state"] == "done"
    # resume: the stop is cleared, the walk goes on from beat 3 with no redo
    (job / "state.json").write_text(json.dumps({"status": "running"}), encoding="utf-8")
    walked.clear()
    try:
        conveyor.run({}, job, plan, lambda m: None)
    except Exception:
        pass   # the report step after the walk may need more of a real job; the walk order is what is checked
    assert walked == ["s0_2", "s0_3"]


def test_pause_between_beats_without_a_request_does_nothing(tmp_path):
    (tmp_path / "state.json").write_text(json.dumps({"status": "running"}), encoding="utf-8")
    conveyor.pause_between_beats(tmp_path, "s0_0")
    conveyor.pause_between_beats(tmp_path / "missing", "s0_0")   # no state file: never raises
