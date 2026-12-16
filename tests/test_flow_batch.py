"""Owner 2026-11-30: Flow in ONE batch per video for the beats nothing cheaper covered; off for good if Flow ever refuses."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import director, flow_batch, rung_walk  # noqa: E402

FAKE = r'''
import json, sys
from pathlib import Path
b = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")); out = Path(sys.argv[2])
mode = b["title"]
for x in b["beats"][:2]:
    (out / f"{x['id']}.jpg").write_bytes(b"jpg")
(out / "result.json").write_text(json.dumps({"saved": [x["id"] for x in b["beats"][:2]],
                                              "error": "FLAGGED: unusual activity" if mode == "flag" else None}))
print("Flow message: 3 scene(s) in one Agent message")
sys.exit(3 if mode == "flag" else 0)
'''


def _cfg(tmp_path):
    prof = tmp_path / "profile"; (prof / "Default").mkdir(parents=True, exist_ok=True)   # Video Studio's own signed-in profile
    return {"jobs_dir": str(tmp_path / "jobs"), "flow_profile_dir": str(prof), "flow_batch_python": sys.executable}


def _beats(n=3):
    return [{"id": f"s1_{i}", "prompt": f"shot {i}", "narration": "n"} for i in range(n)]


def test_one_batch_returns_the_pictures_it_made(tmp_path, monkeypatch):
    drv = tmp_path / "drv.py"; drv.write_text(FAKE); monkeypatch.setattr(flow_batch, "DRIVER", drv)
    (tmp_path / "jobs").mkdir(); job = tmp_path / "jobs" / "ok"; job.mkdir()
    lines = []
    got = flow_batch.run(_cfg(tmp_path), job, _beats(), lines.append)
    assert sorted(got) == ["s1_0", "s1_1"] and any("one Flow message" in l for l in lines)
    assert flow_batch.enabled(_cfg(tmp_path))[0]


def test_a_refusal_switches_the_batch_off_for_good(tmp_path, monkeypatch):
    drv = tmp_path / "drv.py"; drv.write_text(FAKE); monkeypatch.setattr(flow_batch, "DRIVER", drv)
    (tmp_path / "jobs").mkdir(); job = tmp_path / "jobs" / "flag"; job.mkdir()
    flow_batch.run(_cfg(tmp_path), job, _beats(), lambda m: None)
    on, why = flow_batch.enabled(_cfg(tmp_path))
    assert not on and "switched itself off" in why


def test_too_few_beats_are_not_worth_a_batch(tmp_path):
    (tmp_path / "jobs").mkdir()
    assert flow_batch.run(_cfg(tmp_path), tmp_path / "jobs", _beats(2), lambda m: None) == {}


def test_the_cheap_pass_runs_first_and_only_the_rest_go_to_flow(tmp_path, monkeypatch):
    calls, batched = [], []
    def climb(bid, prompt, vo, attempt, log, stop=None, names=None, guard=None):
        calls.append((bid, tuple(names)))
        if names[0] == "flow_batch":
            st, why, _ = attempt("flow_batch")
            return "flow_batch" if st == "fired" else "card"
        return "source" if bid == "a" else None         # beat a: the source; b, c: nothing cheap
    monkeypatch.setattr(rung_walk, "climb", climb)
    monkeypatch.setattr(rung_walk, "picture_attempt", lambda ctx, pic, label: ("fired", label, {}))
    monkeypatch.setattr(director, "route_plan", lambda *a, **k: None)
    monkeypatch.setattr(director, "kept_from_last_run", lambda job, v: False)
    monkeypatch.setattr(director, "provenance", lambda *a, **k: None)
    monkeypatch.setattr(director, "_long_assets_of", lambda job, v: [])
    monkeypatch.setattr(flow_batch, "enabled", lambda cfg: (True, ""))
    monkeypatch.setattr(flow_batch, "run", lambda cfg, job, beats, log, stop=None, **k: batched.extend(b["id"] for b in beats) or {"b": tmp_path / "b.jpg"})
    from studio import render
    monkeypatch.setattr(render, "_source_video", lambda job: None)
    plan = {"sections": [{"visuals": [{"id": i, "prompt": f"p {i}", "director": {"vo": f"vo {i}", "role": "context", "source_allowed": False}}
                                      for i in "abc"]}]}
    from studio import roadmap
    monkeypatch.setattr(roadmap, "_legal", lambda job=None: False)   # the source-first cheap pass (legal sources: archive leads, see roadmap)
    director.long_assets(tmp_path, plan, {"roadmap_on": False}, None, lambda m: None, lambda: False)   # the old walk
    first = [n for b, n in calls if b == "a"]
    # owner 2026-11-30: stock is no longer in the cheap pass; it follows the AI picture rungs
    assert first[0][0] == "source" and "flow_batch" not in first[0] and batched == ["b", "c"]   # STAGE / Rapier may share the cheap pass
    second = {b: n for b, n in calls if n[0] == "flow_batch"}
    assert set(second) == {"b", "c"} and second["b"].index("ai_image") < second["b"].index("stock")
    rungs = {v["id"]: v["director_rung"] for v in plan["sections"][0]["visuals"]}
    assert rungs == {"a": "source", "b": "flow_batch", "c": "card"}


def test_the_roadmap_is_followed_assets_first_then_one_flow_batch(tmp_path, monkeypatch):
    """owner 2026-12-04: planned first; a dynamic beat is made before Flow; a Flow beat that gets no picture goes to plan B."""
    calls, batched = [], []
    def climb(bid, prompt, vo, attempt, log, stop=None, names=None, guard=None):
        calls.append((bid, tuple(names)))
        if names[0] == "physics_react": return "physics_react"            # beat a: Rapier made it, before any Flow
        if names[0] == "flow_batch":
            st, why, _ = attempt("flow_batch")
            return "flow_batch" if st == "fired" else names[1]            # no Flow picture -> its plan B
        return None
    monkeypatch.setattr(rung_walk, "climb", climb)
    monkeypatch.setattr(rung_walk, "picture_attempt", lambda ctx, pic, label: ("fired", label, {}))
    for f in ("route_plan", "provenance"): monkeypatch.setattr(director, f, lambda *a, **k: None)
    monkeypatch.setattr(director, "kept_from_last_run", lambda job, v: False)
    monkeypatch.setattr(director, "_long_assets_of", lambda job, v: [])
    monkeypatch.setattr(flow_batch, "enabled", lambda cfg: (True, ""))
    monkeypatch.setattr(flow_batch, "run", lambda cfg, job, beats, log, stop=None, **k: batched.extend(b["id"] for b in beats) or {"b": tmp_path / "b.jpg"})
    from studio import render
    monkeypatch.setattr(render, "_source_video", lambda job: None)
    vo = {"a": "The tower collapsed onto the street.", "b": "He sat with his mother.", "c": "They talked for an hour."}
    plan = {"sections": [{"visuals": [{"id": i, "prompt": f"p {i}", "director": {"vo": vo[i], "role": "context", "source_allowed": False}}
                                      for i in "abc"]}]}
    director.long_assets(tmp_path, plan, {}, None, lambda m: None, lambda: False)
    ca = [n for b, n in calls if b == "a"]   # beats walk in parallel: find a's walk, not the first one logged
    assert ca and ca[0][0] == "physics_react" and batched == ["b", "c"]
    rungs = {v["id"]: v["director_rung"] for v in plan["sections"][0]["visuals"]}
    # c: Flow made nothing -> the next rung of its plan, now the shared ladder's Grok (fix39: never forced into a drawn scene)
    assert rungs["a"] == "physics_react" and rungs["b"] == "flow_batch" and rungs["c"] not in ("blender", "threejs", "motion", "card")
    assert (tmp_path / "build" / "roadmap.md").is_file()


def test_flow_pictures_are_rematched_when_flow_drops_the_scene_titles(monkeypatch):
    """Flydubai redo 2026-11-30: 16 pictures, no "S03" titles, the matcher got no JSON -> 0 saved. Now Video Studio's own
    LLM matches them (2026-12-06: no Video factory code), retried once; a made-up item is ignored."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("fbd", str(Path(__file__).resolve().parents[1] / "scripts" / "flow_batch_driver.py"))
    fbd = importlib.util.module_from_spec(spec); spec.loader.exec_module(fbd)
    replies = [ValueError("no JSON object in the reply"), {"s1_0": "T1", "s1_1": "T0", "s1_2": "T9"}]
    class FakeLLM:
        def __init__(self, *a): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def chat_json(self, *a, **k):
            r = replies.pop(0)
            if isinstance(r, Exception): raise r
            return r
    import studio.llm as L
    monkeypatch.setattr(L, "LLM", FakeLLM)
    rows = [{"asset": "s1_0", "mode": "still", "prompt": "flydubai 737 at Tabuk"}, {"asset": "s1_1", "mode": "still", "prompt": "two pilots"},
            {"asset": "s1_2", "mode": "still", "prompt": "map"}]
    tiles = [{"key": "a", "label": "Pilots on the flight deck"}, {"key": "b", "label": "Jet on desert tarmac"}]
    got = fbd._rematch(rows, tiles, {})
    assert got == {"s1_0": tiles[1], "s1_1": tiles[0]}   # a made-up T9 is ignored
