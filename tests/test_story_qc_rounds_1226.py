"""Story QC after assembly (owner 2026-12-26: "frame check should be done upon asset generation"): one full pass, then only
the repaired spans. Dec 25 job: a second full pass over 34 shots after a single repair cost 14 of the frame QC's 27 minutes."""
from studio import storyqc


def _bad(a, b): return {"a": a, "b": b, "t": a, "why": "off", "beat": "s1"}


def test_after_a_repair_only_the_repaired_span_is_checked(monkeypatch):
    calls = []
    def check(mp4, cfg, job, log, vert, stop, only):
        calls.append(only)
        return [_bad(4.2, 5.6)] if only is None else []
    monkeypatch.setattr(storyqc, "check", check)
    repaired, log = [], []
    left = storyqc.rounds("v.mp4", {}, "job", log.append, lambda: False, False, True, repaired.append, lambda o: None)
    assert left == [] and len(repaired) == 1
    assert calls[0] is None and len(calls) == 2 and calls[1] and all(isinstance(s, tuple) for s in calls[1])
    a, b = calls[1][0]
    assert a <= 4.2 and b >= 5.6   # the verify pass covers the repaired span, not all 34 shots
    assert any("repaired span(s) check out" in l for l in log)


def test_still_bad_after_two_repairs_goes_to_the_editor(monkeypatch):
    monkeypatch.setattr(storyqc, "check", lambda *a, **k: [_bad(10, 12)])
    kept, calls = [], []
    storyqc.rounds("v.mp4", {}, "job", lambda *_: None, lambda: False, False, True, calls.append, kept.append)
    assert len(calls) == 2 and kept and kept[0][0]["a"] == 10


def test_report_mode_never_repairs(monkeypatch):
    monkeypatch.setattr(storyqc, "check", lambda *a, **k: [_bad(1, 2)])
    calls = []
    storyqc.rounds("v.mp4", {}, "job", lambda *_: None, lambda: False, False, False, calls.append, lambda o: None)
    assert calls == []
