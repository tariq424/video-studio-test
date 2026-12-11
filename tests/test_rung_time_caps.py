"""Owner-approved plan 2026-12-10: per-job time budgets and short switch-off streaks for slow rungs; web routes pause after
2 timeouts within an hour (Nvidia job: Blender 68.6 min for 7 pictures, Three.js 6 min / 0, r16 timed out twice)."""
from studio import rung_guard as rg, mediaroutes as mr


def test_blender_is_off_once_its_job_budget_is_used():
    g = rg.Guard()
    assert g.record("blender", True, "", 300) is None
    line = g.record("blender", True, "", 301)
    assert line and "time budget" in line and g.blocked("blender")


def test_blender_off_after_two_quality_rejects_in_a_row():
    g = rg.Guard()
    assert g.record("blender", False, "bad 3D render: doesn't match", 30) is None
    assert g.record("blender", False, "bad 3D render: bare floor", 30) and g.blocked("blender")
    assert g.record("ai_image", False, "bad render: x", 5) is None       # other rungs keep the longer streak


def test_threejs_off_after_two_failures():
    g = rg.Guard()
    g.record("threejs", False, "timed out (render passed the 60 s cap)", 60)
    assert g.record("threejs", False, "crashed", 10) and g.blocked("threejs")


def test_stock_and_card_are_never_switched_off_by_budget():
    g = rg.Guard()
    for _ in range(5): g.record("stock", False, "nothing found", 400)
    assert not g.blocked("stock")


def test_two_route_timeouts_pause_it(monkeypatch, tmp_path):
    import subprocess
    class P:
        pid = 1
        def communicate(self, timeout=None): raise subprocess.TimeoutExpired("x", timeout)
    monkeypatch.setattr(mr, "available", lambda cfg, route=None: True)
    monkeypatch.setattr(mr.subprocess, "Popen", lambda *a, **k: P())
    monkeypatch.setattr(mr.subprocess, "run", lambda *a, **k: None)
    mr._timeouts.clear(); mr._paused.clear()
    logs = []
    assert mr.run({}, "r16", "x", "16:9", tmp_path / "o.png", logs.append, timeout=1) is None
    assert mr.run({}, "r16", "x", "16:9", tmp_path / "o.png", logs.append, timeout=1) is None
    assert "paused for an hour" in logs[-1]
    assert mr.run({}, "r16", "x", "16:9", tmp_path / "o.png", logs.append, timeout=1) is None and "paused after" in logs[-1]
    mr._timeouts.clear(); mr._paused.clear()


def test_ai_pictures_of_people_never_show_invented_harmful_acts():
    from studio import people
    p = people.policy_safe("A businessman in a dark suit being handcuffed outside the White House, at dusk. Cinematic.")
    assert "handcuff" not in p and "neutral, everyday public setting" in p and "dusk" in p
    assert people.policy_safe("A container ship crashes into a pier at night") == "A container ship crashes into a pier at night"
    assert "drunk" not in people.scrub("A man in a suit, drunk at a party, laughing")
