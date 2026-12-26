"""Owner 2026-12-26: real/archival stock for people, news, history and current affairs; made beats stay with the makers."""
from studio import conveyor


def _c(look, cfg=None, koda_tried=True):
    row = {"look": look, "subject": "Port Newark 1956" if look == "specific" else ""}
    return {"cfg": cfg or {}, "pool": row, "koda_tried": koda_tried, "job": "J", "bid": "b1", "shot": "a port", "vo": "the port",
            "log": lambda *a: None}


def test_a_specific_beat_searches_our_own_stock_after_koda(monkeypatch):
    seen = []
    monkeypatch.setattr(conveyor, "wide_search", lambda qs, vo, log: seen.append(qs) or [])
    monkeypatch.setattr(conveyor, "_read", lambda p, d=None: {})
    out, why = conveyor._r_stock(_c("specific"))
    assert seen and out is None and why == "no stock candidates"


def test_a_made_beat_still_takes_stock_from_koda_only(monkeypatch):
    monkeypatch.setattr(conveyor, "wide_search", lambda *a: (_ for _ in ()).throw(AssertionError("no own search for made beats")))
    out, why = conveyor._r_stock(_c("made"))
    assert out is None and "Koda" in why


def test_the_planner_calls_history_and_news_specific():
    assert "historical scene" in conveyor.POOL_ASK and "current affairs" in conveyor.POOL_ASK
