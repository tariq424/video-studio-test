"""DOTRECOVERY20270101T0150: no GPU lock during a Koda wait - the waiting thread is marked as needing no GPU (the Short's walk
then hands the GPU to the explainer while all its workers only wait), and the mark is gone when the wait ends."""
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import director, gpu_lock, stock_exchange  # noqa: E402


def test_the_koda_wait_is_marked_no_gpu(monkeypatch):
    t = [1000.0]; seen = []
    monkeypatch.setattr(stock_exchange, "_pull", lambda rp: None)
    monkeypatch.setattr(stock_exchange, "pending", lambda *a, **k: (t[0] - 1000.0) if t[0] < 1100 else None)

    def sleep(s):
        seen.append(threading.get_ident() in gpu_lock.NO_GPU_WAIT); t[0] += s
    director.koda_wait_stock({}, Path("j"), ["b0"], print, lambda: False, sleep=sleep, clock=lambda: t[0])
    assert seen and all(seen)
    assert threading.get_ident() not in gpu_lock.NO_GPU_WAIT


def test_the_walk_hands_the_gpu_over_while_workers_only_wait(monkeypatch):
    src = Path(director.__file__).read_text(encoding="utf-8")
    i = src.index("def short_fallback(")
    body = src[i:src.index("\ndef ", i + 10)]
    assert "NO_GPU_WAIT" in body and "hand_over(" in body and "LOCAL_WANT" in body
