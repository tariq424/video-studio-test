"""owner 2026-12-10: everything in the plan stage; stock on top for beats stock can show; physics / spread / charts / maps /
trajectories are animated (never stock, never Muse); the judge decides; a failed stock goes down the rungs."""
import json
from pathlib import Path

import pytest

from studio import media_plan as mp, stock_exchange as sx


def test_rules_send_animatable_beats_away_from_stock():
    assert mp.rule("The plane suddenly dropped 3,000 feet over the Gulf") == "animate"     # trajectory / figures
    assert mp.rule("The germ spreads from one cell to the next") == "animate"              # spread
    assert mp.rule("Nvidia's share of the market rose 40 percent") == "animate"            # chart
    assert mp.rule("A container ship waits in a harbor at night") == "stock"
    assert mp.rule("A container ship waits in a harbor", named=True) == "ai"


def test_order_puts_stock_on_top_or_removes_it():
    chain = ["source", "blender", "flow_batch", "ai_image", "stock", "grok", "motion", "card"]
    assert mp.order(chain, "x", {"use": "stock"})[0] == "stock"
    a = mp.order(["flow_batch", "ai_image", "stock", "blender", "physics_react", "card"], "x", {"use": "animate"})
    assert "stock" not in a and a.index("blender") < a.index("flow_batch") and a.index("physics_react") < a.index("ai_image")
    assert "stock" not in mp.order(chain, "x", {"use": "ai"})
    s = mp.order(chain, "x", {"use": "source"})
    assert s[:2] == ["source", "stock"]


def test_judge_model_answer_but_hard_signals_win(monkeypatch):
    beats = [{"id": "s1", "kind": "long", "vo": "A quiet harbor at night", "shot": "", "queries": [], "source": False},
             {"id": "s2", "kind": "long", "vo": "Shares jumped 30 percent in a week", "shot": "", "queries": [], "source": False},
             {"id": "b1", "kind": "short", "vo": "A woman reads her inbox", "shot": "", "queries": [], "source": False},
             {"id": "b2", "kind": "short", "vo": "He said it on air", "shot": "", "queries": [], "source": True}]
    class FakeLLM:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def chat_json(self, system, user, max_tokens=0, check=None):
            assert "l:s1" in user and "s:b1" in user and "b2" not in user
            return {"beats": [{"id": "l:s1", "use": "stock", "query": "container port at night, 4k"},
                              {"id": "l:s2", "use": "stock", "query": "stock market"},
                              {"id": "s:b1", "use": "ai", "why": "specific"}]}
    import studio.llm
    monkeypatch.setattr(studio.llm, "LLM", FakeLLM)
    j = mp.judge({}, beats, lambda m: None)
    assert j[("long", "s1")]["use"] == "stock" and j[("long", "s1")]["query"] == "container port at night"
    assert j[("long", "s2")]["use"] == "animate"          # figures always animate, whatever the model said
    assert j[("short", "b1")]["use"] == "ai" and j[("short", "b2")]["use"] == "source"


def _job(tmp_path):
    job = tmp_path / "jobs" / "20261210_120000"; (job / "build").mkdir(parents=True); (job / "short").mkdir()
    (job / "state.json").write_text("{}", encoding="utf-8")
    (job / "plan.json").write_text(json.dumps({"sections": [{"vo": "x", "visuals": [
        {"id": "s1", "prompt": "A container port at night", "director": {"vo": "A container port at night"}},
        {"id": "s2", "prompt": "a chart", "director": {"vo": "Shares rose 30 percent"}}]}]}), encoding="utf-8")
    (job / "short" / "plan.json").write_text(json.dumps({"sections": [
        {"id": "b8", "vo": "Chips stranded in a harbor", "template_prompt": "Establishing wide shot of a massive port at dusk, cranes"},
        {"id": "b10", "vo": "Export controls ship the runway", "template_prompt": "Establishing wide shot of a massive port at dusk, cranes"},
        {"id": "cta", "vo": "Follow", "cta": True}]}), encoding="utf-8")
    return job


def test_repeated_shot_gets_another_framing(tmp_path):
    job = _job(tmp_path)
    assert mp.dedupe_shots(job, lambda m: None) == 1
    sp = json.loads((job / "short" / "plan.json").read_text(encoding="utf-8"))["sections"]
    assert sp[0]["template_prompt"].startswith("Establishing wide shot")
    assert not sp[1]["template_prompt"].lower().startswith("establishing") and "massive port at dusk" in sp[1]["template_prompt"]


def test_plan_writes_once_and_muse_gets_only_stock_beats(tmp_path, monkeypatch):
    job = _job(tmp_path)
    monkeypatch.setattr(mp, "route", lambda *a, **k: None)
    monkeypatch.setattr(mp, "judge", lambda cfg, beats, log: {
        ("long", "s1"): {"use": "stock", "query": "container port at night"}, ("long", "s2"): {"use": "animate"},
        ("short", "b8"): {"use": "ai"}, ("short", "b10"): {"use": "stock", "query": "harbor cranes"}})
    out = mp.plan({}, job, lambda m: None)
    assert out["long"]["s2"]["use"] == "animate" and mp.use(job, "short", "b10")["query"] == "harbor cranes"
    monkeypatch.setattr(mp, "judge", lambda *a: pytest.fail("judged twice"))
    mp.plan({}, job, lambda m: None)                                       # a resume keeps the plan
    ids = {r["request_id"]: r for r in sx.plan_requests(job)}
    assert set(ids) == {f"{job.name}_s1", f"{job.name}_short_b10"}
    assert ids[f"{job.name}_s1"]["query"] == "container port at night"


def test_explainer_prefetch_only_searches_planned_stock(tmp_path, monkeypatch):
    from studio import director
    job = _job(tmp_path)
    (job / "build" / mp.FILE).write_text(json.dumps({"long": {"s1": {"use": "stock", "query": "port"},
                                                               "s2": {"use": "animate"}}, "short": {}}), encoding="utf-8")
    calls = []
    monkeypatch.setattr(director, "_stock", lambda cfg, j, w, bid, *a, **k: calls.append(bid) or ("fired", "", {}))
    director.stock_prefetch({}, job, json.loads((job / "plan.json").read_text(encoding="utf-8")), None, lambda m: None,
                            lambda: False)
    beats = json.loads((job / "build" / director.PREFETCH).read_text(encoding="utf-8"))["beats"]
    assert calls == ["s1"] and beats["s2"] == "planned as animate"


def test_smoke_scan_flags_one_picture_on_two_beats(monkeypatch):
    from studio import beat_smoke
    data = {"beats": [{"id": "b8", "dur": 5, "bgs": [{"src": "media/grok_b8.mp4", "tag": "GENERATED"}]},
                      {"id": "b10", "dur": 5, "bgs": [{"src": "media/grok_b8.mp4", "tag": "GENERATED"}]},
                      {"id": "b11", "dur": 5, "bgs": [{"src": "media/src.mp4", "tag": "SOURCE"}]},
                      {"id": "b12", "dur": 5, "bgs": [{"src": "media/src.mp4", "tag": "SOURCE"}]}]}
    monkeypatch.setattr(beat_smoke, "_frames", lambda *a, **k: ([], []))
    monkeypatch.setattr(beat_smoke, "measure", lambda *a, **k: [])
    bad = beat_smoke.scan("x.mp4", data, log=lambda m: None, report=False)
    assert list(bad) == ["b10"] and bad["b10"][0][0] == "same-picture"


def test_a_429_cools_that_host_and_skips_its_previews(monkeypatch):
    from studio import footage
    class R:
        status_code = 429; headers = {"Retry-After": "60"}; content = b""
        def raise_for_status(self): pass
    calls = []
    monkeypatch.setattr(footage.requests, "get", lambda url, **k: calls.append(url) or R())
    monkeypatch.setattr(footage.time, "sleep", lambda s: None)
    footage._COOL.clear(); footage._LAST.clear()
    with pytest.raises(RuntimeError, match="429"):
        footage._polite_get("https://upload.wikimedia.org/a.jpg")
    with pytest.raises(RuntimeError, match="wait"):
        footage._polite_get("https://upload.wikimedia.org/b.jpg")
    assert calls == ["https://upload.wikimedia.org/a.jpg"]          # the second preview never hit the site
    assert 50 < footage._COOL["upload.wikimedia.org"] - footage.time.time() <= 60
    footage._COOL.clear()


def test_short_stock_search_skips_beats_planned_for_animation(tmp_path, monkeypatch):
    from studio import short
    job = _job(tmp_path)
    (job / "build" / mp.FILE).write_text(json.dumps({"long": {}, "short": {"b8": {"use": "animate"},
                                                                           "b10": {"use": "stock", "query": "harbor cranes"}}}),
                                         encoding="utf-8")
    assert mp.use(job, "short", "b8")["use"] == "animate" and mp.use(job, "short", "b10")["query"] == "harbor cranes"
    assert mp.use(job, "short", "zz") is None
