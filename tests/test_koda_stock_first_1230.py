"""Owner 2026-12-30: "koda should be the first call for stocks, then python scripts and then the rest."
Job 20261230_174929: Koda was asked for 4 beats at 17:57:09 and delivered at 18:10-18:12, but the Short's walk checked each beat
once ("Muse's clip is not here yet") and filled them all with AI pictures by 18:07. Stock Finder came after the Flow picture
on 5 of 7 beats, so it never ran there."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import director, stock_exchange  # noqa: E402


class Clock:
    def __init__(self): self.t = 1000.0
    def __call__(self): return self.t
    def sleep(self, s): self.t += s


def test_the_walk_waits_for_koda_until_her_clips_are_in(monkeypatch):
    clk = Clock(); sent = 1000.0; arrive = {"b0": 1000 + 800, "b3": 1000 + 860}
    monkeypatch.setattr(stock_exchange, "_pull", lambda rp: None)
    monkeypatch.setattr(stock_exchange, "pending",
                        lambda cfg, job, kind, b, suffix="", now=None: (clk.t - sent) if b in arrive and clk.t < arrive[b] else None)
    logs = []
    w = director.koda_wait_stock({}, Path("j"), ["b0", "b1", "b3"], logs.append, lambda: False, sleep=clk.sleep, clock=clk)
    assert 860 <= w <= 875                       # waited until the last asked beat's clip was in, not the full 15 min
    assert any("waiting for Koda's stock for 2 beat(s)" in m for m in logs)


def test_the_wait_is_bounded(monkeypatch):
    clk = Clock()
    monkeypatch.setattr(stock_exchange, "_pull", lambda rp: None)
    monkeypatch.setattr(stock_exchange, "pending", lambda cfg, job, kind, b, suffix="", now=None: clk.t - 1000.0)   # never answers
    w = director.koda_wait_stock({"koda_stock_wait_min": 15}, Path("j"), ["b0"], lambda m: None, lambda: False,
                                 sleep=clk.sleep, clock=clk)
    assert 895 <= w <= 905


def test_no_ask_out_means_no_wait(monkeypatch):
    monkeypatch.setattr(stock_exchange, "_pull", lambda rp: None)
    monkeypatch.setattr(stock_exchange, "pending", lambda *a, **k: None)
    assert director.koda_wait_stock({}, Path("j"), ["b0"], lambda m: None, lambda: False, sleep=lambda s: 1 / 0) == 0


def test_stock_order_is_koda_then_stock_finder_then_the_rest():
    names = ["source", "imagebot_clip", "flow_batch", "archive", "blender", "stock", "stockfinder", "imagebot", "card"]
    out = director._stock_first(names, {}, "stock")
    assert out[:4] == ["source", "stock", "stockfinder", "imagebot_clip"]
    assert out[-1] == "card" and sorted(out) == sorted(names)


def test_a_beat_planned_to_animate_keeps_its_order():
    names = ["source", "flow_batch", "stock", "stockfinder", "card"]
    assert director._stock_first(names, {}, "animate") == names
