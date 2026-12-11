"""2026-12-09: three 3D-check rejections in the Short switched STAGE (the blender rung) off for the whole explainer."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import rung_guard  # noqa: E402


def test_quality_rejections_do_not_trip_the_breakdown_limit():
    g = rung_guard.Guard()
    for why in ("bad 3D render: doesn't match the idea (3/10: x)", "bad 3D render: nothing clear to see (bare floor)",
                "bad 3D render: nothing clear to see (bare floor)", "bad render: mostly big text, no scene"):
        assert g.record("physics", False, why, 60) is None
    assert not g.blocked("physics")
    # owner-approved plan 2026-12-10: Blender itself is off after 2 quality rejects in a row
    g.record("blender", False, "bad 3D render: x", 60)
    assert g.record("blender", False, "bad 3D render: y", 60) and g.blocked("blender")


def test_a_long_quality_streak_still_switches_off():
    g = rung_guard.Guard()
    msgs = [g.record("physics", False, f"bad 3D render: doesn't match the idea ({i}/10)", 40) for i in range(6)]
    assert msgs[-1] and "quality check" in msgs[-1] and g.blocked("physics")


def test_a_success_resets_the_quality_streak_and_breakdowns_still_count():
    g = rung_guard.Guard()
    for _ in range(5): g.record("physics", False, "bad 3D render: x", 10)
    g.record("physics", True, "", 10)
    for _ in range(5): assert g.record("physics", False, "bad 3D render: x", 10) is None
    for _ in range(3): msg = g.record("hyperframes", False, "node crashed: exit 1", 60)
    assert msg and g.blocked("hyperframes")


def test_a_rung_declining_a_beat_never_counts_toward_off():
    from studio import rung_guard
    g = rung_guard.Guard()
    for _ in range(5):
        assert g.record("hyperframes", False, "no 3D scene fits (a named person's medical findings)", 20) is None
    assert "hyperframes" not in g.off
    assert g.record("hyperframes", False, "timed out (render passed the 60 s cap)", 61) is None   # one real failure: still on
