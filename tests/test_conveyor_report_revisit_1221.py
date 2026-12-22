"""Job 20261221_173541 (2026-12-21): (1) conveyor.report() raised TypeError on a plain-text note in a try's sub list and
threw away a finished 23-min walk; (2) two threads planting revisit flags in the same millisecond collided on one tmp file
name and crashed the job at broll. Both are bookkeeping and must never stop a job."""
import json
import threading

from studio import conveyor, revisit


def test_try_text_accepts_plain_notes_in_sub():
    t = {"rung": "stock", "ok": False, "secs": 12, "sub": ["koda: no Koda clip delivered for this beat (yet)",
                                                          {"rung": "grok", "ok": True, "secs": 40}]}
    s = conveyor._try_text(t)
    assert s.startswith("stock x 12s") and "koda: no Koda clip" in s and "grok ok 40s" in s


def test_concurrent_revisit_plants_never_raise_or_lose_flags(tmp_path):
    (tmp_path / "state.json").write_text(json.dumps({"status": "running"}), encoding="utf-8")
    errs = []
    def go(i):
        try:
            for k in range(10):
                revisit.plant(tmp_path, beat_id=f"b{i}_{k}", rung="threejs", reason="timed out")
        except Exception as e:
            errs.append(e)
    th = [threading.Thread(target=go, args=(i,)) for i in range(8)]
    [t.start() for t in th]; [t.join() for t in th]
    assert not errs
    q = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))["revisit_queue"]
    assert len(q) == 80
    assert not list(tmp_path.glob("state.revisit.*.tmp"))


def test_plant_swallows_write_errors(tmp_path, monkeypatch):
    (tmp_path / "state.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(revisit, "_write_state", lambda p, s: (_ for _ in ()).throw(FileNotFoundError("tmp gone")))
    assert revisit.plant(tmp_path, beat_id="b1", reason="x") is None
