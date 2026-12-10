"""Owner 2026-12-07 eve: a Short searches no stock before the rung walk (the India test lost 22 min to an unused up-front
search); only the end card's background is fetched up front, spoken beats are searched when their walk reaches stock."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import clips, footage, open_sources, short  # noqa: E402


def test_do_stock_searches_only_the_end_card(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(open_sources, "collect", lambda *a, **k: None)
    monkeypatch.setattr(clips, "enabled", lambda cfg: False)
    monkeypatch.setattr(footage, "fill", lambda cfg, slots, *a, **k: seen.extend(s["id"] for s in slots) or {})
    (tmp_path / "short" / "stock").mkdir(parents=True)
    plan = {"sections": [{"id": "b0", "vo": "one two three", "queries": ["a"]}, {"id": "b1", "vo": "four", "queries": ["b"]},
                         {"id": "b2", "vo": "Follow for more.", "queries": [], "cta": True}]}
    short.do_stock(tmp_path, plan, {"wpm": 150}, print, lambda: False)
    assert seen == ["b2"]
    seen.clear()
    short.do_stock(tmp_path, plan, {"wpm": 150, "short_stock_on_demand": False}, print, lambda: False)
    assert seen == ["b2"]   # owner 2026-12-10: no stock search of our own (Muse finds stock)
    seen.clear()
    short.do_stock(tmp_path, plan, {"wpm": 150, "short_stock_on_demand": False, "own_stock_search": True}, print, lambda: False)
    assert seen == ["b0", "b1", "b2"]   # the old up-front search is still there behind the setting
