"""Job 20261226_082111: frame QC repair asked the ChatGPT chain for 6 spans in a row; each failed the same way after ~5 min
("no usable description") - 25 min of the 30 min budget. The repair walk now uses the job's rung guard."""
from studio import qc_repair, rung_guard


def test_a_rung_that_keeps_failing_is_skipped_for_the_remaining_spans(tmp_path, monkeypatch):
    calls = []
    def slow_fail(ctx):
        calls.append(ctx["a"])
        return None, None, "blocker: failed at step 'no usable description'"
    monkeypatch.setattr(qc_repair, "RUNGS", [("chatgpt_chain", slow_fail)])
    monkeypatch.setattr(qc_repair, "_probe", lambda mp4: (1920, 1080, 30))
    monkeypatch.setattr(qc_repair.media, "dur", lambda p: 200.0)
    monkeypatch.setattr(qc_repair, "narration", lambda *a, **k: "the IRS softened the fine")
    mp4 = tmp_path / "v.mp4"; mp4.write_bytes(b"x")
    rung_guard.reset(tmp_path)
    marks = [(i * 10.0, i * 10.0 + 5, ["off_story"]) for i in range(6)]
    rep = qc_repair.repair(mp4, {}, tmp_path, lambda *_: None, marks=marks)
    assert len(calls) == 2   # FAIL_STREAK for chatgpt_chain: off after two failures in a row
    assert all(a["note"].startswith("skipped") for r in rep["spans"][2:] for a in r["attempts"])


def test_a_closed_door_is_skipped_at_once(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(qc_repair, "RUNGS", [("grok", lambda ctx: (calls.append(1), (None, None, "Grok Bot is not reachable on its debug port 9333"))[1])])
    monkeypatch.setattr(qc_repair, "_probe", lambda mp4: (1920, 1080, 30))
    monkeypatch.setattr(qc_repair.media, "dur", lambda p: 200.0)
    monkeypatch.setattr(qc_repair, "narration", lambda *a, **k: "words")
    mp4 = tmp_path / "v.mp4"; mp4.write_bytes(b"x"); rung_guard.reset(tmp_path)
    qc_repair.repair(mp4, {}, tmp_path, lambda *_: None, marks=[(0, 5, ["off_story"]), (10, 15, ["off_story"])])
    assert len(calls) == 1
