"""owner 2026-12-10: explainer stock is searched in the plan; the walk's stock rung only picks from it (no mid-walk search)."""
import json
from pathlib import Path

from studio import director


def test_prefetch_marks_beats_and_walk_never_searches_unplanned(tmp_path, monkeypatch):
    job = tmp_path / "job"; (job / "build").mkdir(parents=True)
    plan = {"sections": [{"visuals": [{"id": "s1_1", "director": {"vo": "a quiet harbor at night"}},
                                      {"id": "s1_2", "director": {"vo": "a server room"}},
                                      {"id": "s1_3", "director": {"vo": "rates rose 40 percent"}}]}]}
    rm = {"beats": [{"id": "s1_1", "chain": ["source", "stock", "card"]}, {"id": "s1_2", "chain": ["stock", "card"]},
                    {"id": "s1_3", "chain": ["motion", "card"]}]}
    calls = []
    def fake_stock(cfg, j, work, bid, vo, visual, log, stop, archive_only=False):
        calls.append(bid); return ("fired", "ok", {}) if bid == "s1_1" else ("failed", "none", None)
    monkeypatch.setattr(director, "_stock", fake_stock)
    director.stock_prefetch({}, job, plan, rm, lambda m: None, lambda: False)
    beats = json.loads((job / "build" / director.PREFETCH).read_text(encoding="utf-8"))["beats"]
    assert calls == ["s1_1", "s1_2"] and beats == {"s1_1": "found", "s1_2": "nothing suitable", "s1_3": "no stock in its chain"}
    director.stock_prefetch({}, job, plan, rm, lambda m: None, lambda: False)
    assert calls == ["s1_1", "s1_2"]                                   # a resume never searches again


def test_time_cap_leaves_the_rest_unsearched(tmp_path, monkeypatch):
    job = tmp_path / "job"; (job / "build").mkdir(parents=True)
    plan = {"sections": [{"visuals": [{"id": f"s{i}", "director": {"vo": "x"}} for i in range(3)]}]}
    t = iter([0, 0, 1000, 1000, 1000, 1000, 1000, 1000])
    monkeypatch.setattr(director.time, "time", lambda: next(t, 1000))
    monkeypatch.setattr(director, "_stock", lambda *a, **k: ("fired", "ok", {}))
    director.stock_prefetch({"stock_prefetch_min": 1}, job, plan, None, lambda m: None, lambda: False)
    beats = json.loads((job / "build" / director.PREFETCH).read_text(encoding="utf-8"))["beats"]
    assert beats["s0"] == "found" and "cap" in beats["s2"]
