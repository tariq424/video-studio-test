"""Dot's spec C1 (2026-12-30). Job 20261229_013352 lost ~22 min before its conveyor walk to two model calls (02:26 -> 02:38
-> 02:46) and the watchdog false-failed the job meanwhile. A reply that keeps trickling was never cut (only gaps were), and
DeepSeek's web search had no client timeout at all. Now: every call has a wall-clock deadline that CLOSES the stream (the
HTTP response is released, nothing keeps running), the web client has a timeout, and retries stop when the call's total
budget is spent (no orphan retries). Fake clients only: no network."""
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import llm  # noqa: E402

CFG = {"script_provider": "deepseek", "deepseek_api_key": "k", "deepseek_base_url": "http://127.0.0.1:9", "deepseek_model": "m"}


class Trickle:
    """A stream whose reply never ends: one event every 0.05 s."""
    closed = False
    def __init__(self, **kw): pass
    def __enter__(self): return self
    def __exit__(self, *a): Trickle.closed = True
    def __iter__(self):
        while True:
            time.sleep(0.05); yield object()
    def get_final_message(self): raise AssertionError("never reached")


class FakeClient:
    made = []
    def __init__(self, **kw): FakeClient.made.append(kw); self.messages = self
    def stream(self, **kw): return Trickle()
    def create(self, **kw): raise ConnectionError("reset")


@pytest.fixture
def fake(monkeypatch):
    import anthropic
    FakeClient.made = []; Trickle.closed = False
    monkeypatch.setattr(anthropic, "Anthropic", FakeClient)
    return FakeClient


def test_a_trickling_reply_is_cut_at_the_deadline_and_its_stream_closed(fake):
    L = llm.LLM(dict(CFG, llm_call_deadline_s=0.4), log=lambda m: None)
    t0 = time.time()
    with pytest.raises(TimeoutError):
        L._chat("s", "u", 4)
    assert time.time() - t0 < 2.0
    assert Trickle.closed, "the stream (HTTP response) must be closed, not left reading in the background"


def test_the_web_search_client_has_a_timeout(fake):
    L = llm.LLM(CFG, log=lambda m: None)
    with pytest.raises(Exception): L._chat_web("s", "u", 100)
    assert fake.made and fake.made[-1].get("timeout"), fake.made


def test_retries_stop_when_the_total_budget_is_spent(monkeypatch, fake):
    calls = []
    L = llm.LLM(dict(CFG, llm_total_deadline_s=0.3), log=lambda m: None)
    def boom(*a, **k):
        calls.append(1); time.sleep(0.2); raise ConnectionError("peer closed connection")
    monkeypatch.setattr(L, "_chat", boom)
    t0 = time.time()
    with pytest.raises(Exception):
        L.chat("s", "u")
    assert len(calls) <= 2, f"{len(calls)} attempts after the budget was spent"
