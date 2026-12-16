"""Grok 12-16 after job 20261216_141425: the Short's Flow batch runs in the background, Flow beats walk last, a ready Flow
picture comes before the drawn/simulated rungs, and 2 identical 'nothing to make' failures switch a rung off."""
from app.studio import director, rung_guard


def test_flow_beats_walk_last_in_story_order():
    secs = [{"id": f"b{i}"} for i in range(5)]
    order = [s["id"] for s in director.flow_last(secs, {"b0", "b2", "b3"}, None, {})]
    assert order == ["b1", "b4", "b0", "b2", "b3"]


def test_ready_flow_picture_before_dynamic_rungs():
    names = ["source", "physics", "threejs", "studio3d", "motion", "flow_batch", "archive", "grok", "imagebot", "card"]
    out = director.flow_before_dynamic(names)
    assert out[:2] == ["source", "flow_batch"] and out.index("physics") > out.index("flow_batch")
    assert sorted(out) == sorted(names) and out[-1] == "card"


def test_two_identical_nothing_to_make_failures_switch_off():
    g = rung_guard.Guard()
    assert g.record("physics", False, "no physical motion to model", 2.0) is None
    line = g.record("physics", False, "no physical motion to model", 2.0)
    assert line and "RUNG OFF: physics" in line


def test_nothing_to_make_never_switches_off_a_rung_that_fired():
    g = rung_guard.Guard()
    g.record("motion", True, "", 30.0)
    for _ in range(3): assert g.record("motion", False, "no drawing fits (motion is not a motion-rung template)", 5.0) is None


def test_music_never_waits_by_default():
    from app.studio import config
    assert config.DEFAULTS["music_wait_min"] == 0


def test_music_asked_when_each_script_is_written(monkeypatch):
    import threading
    from app.studio import pipeline, music_exchange
    sent = []
    monkeypatch.setattr(music_exchange, "send", lambda cfg, job, vids, log: sent.append(sorted(vids)))
    class J:
        dir = "x"
        def plan(self): return {"title": "T", "sections": [{"vo": "a"}]}
        def short_plan(self): return {"title": "S", "sections": [{"vo": "b"}]}
    monkeypatch.setattr(threading, "Thread", lambda target, args, daemon: type("T", (), {"start": lambda s: target(*args)})())
    pipeline._send_music(J(), {}, print, ("long",))
    pipeline._send_music(J(), {}, print, ("short",))
    assert sent == [["long"], ["short"]]
