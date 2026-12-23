"""The Studio job queue must answer qsize()/empty(): stall_guard, stock_exchange.watch (Koda's late clips) and the queue
position all call it, and without it their idle checks silently failed (found 2026-12-21)."""
from studio.pipeline import _StudioQueue


class _S:
    def _prio(self, jid): return 1


def test_qsize_and_empty():
    q = _StudioQueue(_S())
    assert q.qsize() == 0 and q.empty()
    q.put("a"); q.put("b")
    assert q.qsize() == 2 and not q.empty()
    assert q.get() == "a" and q.qsize() == 1
