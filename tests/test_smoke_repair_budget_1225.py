"""Job 20261225_182203: smoke repair flagged body shots that the cold open previews as repeats, then re-rendered 8 beats in
1568 s on a 1500 s budget."""
from studio import beat_smoke


def _data(*beats):
    return {"beats": [{"id": bid, "dur": 5.0, "bgs": [{"src": src, "from": 0}]} for bid, src in beats]}


def _same(data):
    bad = {}
    first_of = {}
    for b in data["beats"]:
        for bg in b["bgs"]:
            src = bg["src"]
            if b["id"] == "cold_open": continue
            if src in first_of and first_of[src] != b["id"]: bad.setdefault(b["id"], []).append(src)
            first_of.setdefault(src, b["id"])
    return bad


def test_the_rule_in_beat_smoke_skips_the_cold_open_but_not_body_repeats():
    import inspect
    src = inspect.getsource(beat_smoke)
    assert 'if b.get("id") == "cold_open": continue' in src
    assert _same(_data(("cold_open", "vid/s4_2.mp4"), ("s4", "vid/s4_2.mp4"))) == {}
    assert _same(_data(("cold_open", "a.mp4"), ("s1", "a.mp4"), ("s2", "a.mp4"))) == {"s2": ["a.mp4"]}


def test_the_batch_is_cut_to_the_time_left(tmp_path, monkeypatch):
    # 300 s left at ~200 s a beat: one beat is re-rendered, the other stays flagged for the beat editor
    from tests.test_smoke_repair import _undo_setup
    from studio import smoke_repair as sr
    calls = _undo_setup(tmp_path, monkeypatch, {})
    logs = []
    left = sr.repair(tmp_path, {"smoke_repair_budget_s": 300, "smoke_repair_secs_per_beat": 200}, log=logs.append)
    assert calls == [("apply", ["b1"])]
    assert "b2" in left["short_final.mp4"]
    assert any("beat editor" in str(m) and "time left" in str(m) for m in logs)


def test_with_time_for_all_the_whole_batch_renders(tmp_path, monkeypatch):
    from tests.test_smoke_repair import _undo_setup
    from studio import smoke_repair as sr
    calls = _undo_setup(tmp_path, monkeypatch, {})
    sr.repair(tmp_path, {"smoke_repair_budget_s": 1500, "smoke_repair_secs_per_beat": 200}, log=lambda *a: None)
    assert calls == [("apply", ["b1", "b2"])]


def test_picking_stops_when_the_batch_fills_the_time_left(tmp_path, monkeypatch):
    # job 20261225_214614: 11 replacements were picked (~37 s each) on 600 s, then none fit; with 300 s at 200 s a beat
    # only b1 is picked - b2's picture is never prepared
    from tests.test_smoke_repair import _undo_setup
    from studio import smoke_repair as sr, review
    calls = _undo_setup(tmp_path, monkeypatch, {})
    picked = []
    monkeypatch.setattr(review, "supply", lambda ws, b, src, tag, c, l, **kw: picked.append(b) or f"c_{b}")
    sr.repair(tmp_path, {"smoke_repair_budget_s": 300, "smoke_repair_secs_per_beat": 200}, log=lambda *a: None)
    assert calls == [("apply", ["b1"])]
    assert picked == ["b1"]
