"""Owner 2027-01-01 (job 20261231_213933: the Short's 11 beats were walked one after another, ~20 min, while the explainer's
went 3 at a time): the Short's beats are walked side by side, one worker per open door; every beat still lands."""
import json
import threading
import time

from test_director import library, model
from studio import director, rung_walk, source_visuals


def test_short_beats_run_side_by_side_and_all_land(tmp_path, monkeypatch):
    ids = [f"b{i}" for i in range(6)]
    library(tmp_path)
    model(monkeypatch, [{"id": b, "role": "joke"} for b in ids])
    sd = tmp_path / "short"; (sd / "stock").mkdir(parents=True)
    (sd / "stock/pick.json").write_text("{}")
    (sd / "timings.json").write_text(json.dumps({b: {"dur": 3} for b in ids}))
    plan = {"sections": [{"id": b, "vo": f"Line number {b} about the data center."} for b in ids]}
    monkeypatch.setattr(source_visuals, "make", lambda *a: None)
    live, peak, lock = [0], [0], threading.Lock()

    def production(name, ctx):
        if name != "unreal": return "failed", "unavailable", None
        with lock: live[0] += 1; peak[0] = max(peak[0], live[0])
        time.sleep(0.3)
        with lock: live[0] -= 1
        path = tmp_path / "motion" / (ctx["visual"]["id"] + ".mp4"); path.parent.mkdir(exist_ok=True); path.touch()
        return "fired", "test double", {"clip": str(path)}
    monkeypatch.setattr(rung_walk, "production_attempt", production)
    monkeypatch.setattr(director.media, "ok", lambda *a: True)
    monkeypatch.setattr(director.media, "dur", lambda *a: 3)
    monkeypatch.setattr(director, "LIMITS", dict(director.LIMITS, unreal=3))
    logs = []
    director.short_fallback(tmp_path, plan, {"short_beat_parallel": 3}, None, logs.append, lambda: False)
    out = json.loads((sd / "fallback.json").read_text())
    assert sorted(out) == ids and all(out[b][0]["rung"] == "unreal" for b in ids)
    assert peak[0] >= 2                                   # beats really ran at the same time
    assert any("walked 3 at a time" in m for m in logs)


def test_one_door_per_engine_is_respected(tmp_path, monkeypatch):
    ids = [f"b{i}" for i in range(4)]
    library(tmp_path)
    model(monkeypatch, [{"id": b, "role": "joke"} for b in ids])
    sd = tmp_path / "short"; (sd / "stock").mkdir(parents=True)
    (sd / "stock/pick.json").write_text("{}")
    (sd / "timings.json").write_text(json.dumps({b: {"dur": 3} for b in ids}))
    plan = {"sections": [{"id": b, "vo": f"Line {b}."} for b in ids]}
    monkeypatch.setattr(source_visuals, "make", lambda *a: None)
    live, peak, lock = [0], [0], threading.Lock()

    def production(name, ctx):
        if name != "unreal": return "failed", "unavailable", None
        with lock: live[0] += 1; peak[0] = max(peak[0], live[0])
        time.sleep(0.2)
        with lock: live[0] -= 1
        path = tmp_path / "motion" / (ctx["visual"]["id"] + ".mp4"); path.parent.mkdir(exist_ok=True); path.touch()
        return "fired", "test double", {"clip": str(path)}
    monkeypatch.setattr(rung_walk, "production_attempt", production)
    monkeypatch.setattr(director.media, "ok", lambda *a: True)
    monkeypatch.setattr(director.media, "dur", lambda *a: 3)
    director.short_fallback(tmp_path, plan, {"short_beat_parallel": 3}, None, print, lambda: False)   # unreal: 1 door
    assert peak[0] == 1
