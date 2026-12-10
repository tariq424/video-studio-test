"""Owner 2026-12-10: 'maybe you should try stock video first' - stock right after the source moment, before the made pictures."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import rung_walk  # noqa: E402


def test_stock_goes_right_after_the_source():
    got = rung_walk.stock_early(["source", "blender", "flow_batch", "ai_image", "grok", "stock", "card"], "She has a migraine.")
    assert got[:3] == ["source", "stock", "blender"] and got[-1] == "card"
    assert rung_walk.stock_early(["asset_bible", "flow_batch", "grok", "stock"], "x")[0] == "stock"


def test_a_figures_beat_keeps_its_chart_first():
    walk = ["blender", "flow_batch", "stock", "card"]
    assert rung_walk.stock_early(walk, "Unemployment rose from 3.4% to 6.1% in two years.") == walk


def test_the_roadmap_puts_stock_before_the_made_pictures():
    from studio import roadmap
    c = roadmap.chain("Her first incident began as what she assumed was a migraine.", has_source=True)
    assert c.index("stock") < c.index("flow_batch") and c.index("stock") < c.index("ai_image") and c[-1] == "card"
    c = roadmap.chain("She described the moment.", src={"start": 1.0, "duration": 4.0}, has_source=True)
    assert c[0] == "source" and c[1] == "stock"
