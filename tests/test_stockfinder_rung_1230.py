"""Owner 2026-12-30: Stock Finder (F:\\scripts\\stockfinder.pyz) as a stock rung for empty beats - right after stock, one call
per beat, a per-job cap, no retry after an error or quota answer, only assets[].path used (never review_only leads), a frame
check before use, and the clip's licence and creator kept with the beat."""
import json
from pathlib import Path

from app.studio import config, conveyor, director, stockfinder


def _cfg(**k):
    c = dict(config.DEFAULTS); c.update(k); return c


def _runner(tmp_path, answers, calls):
    def run(prompt, dest, timeout):
        calls.append(prompt)
        res = answers.pop(0) if answers else {"status": "not_found", "assets": []}
        for a in res.get("assets", []):
            p = Path(dest) / a["name"]; p.write_bytes(b"v" * 5000); a["path"] = str(p)
        return (2 if res.get("status") == "error" else 0), json.dumps(res), ""
    return run


def _ok(name="stock-1-01.mp4"):
    return {"status": "ok", "candidate_count": 18, "assets": [{"name": name, "media_type": "video", "title": "Container ship",
            "source_url": "https://archive.org/details/x", "creator": "C. Vigniel", "license_label": "Public Domain Mark",
            "license_status": "source_declared"}],
            "review_only": [{"title": "a YouTube lead", "source_url": "https://www.youtube.com/watch?v=1"}]}


def test_one_call_per_beat_and_a_job_cap(tmp_path):
    job, calls = tmp_path / "j", []
    run = _runner(tmp_path, [_ok(), {"status": "not_found"}, _ok("b.mp4")], calls)
    cfg = _cfg(stockfinder_max_calls=2)
    p, a = stockfinder.find(cfg, job, "s1", "container ship", tmp_path / "d", print, run=run)
    assert p.is_file() and a["license_label"] == "Public Domain Mark"
    p2, _ = stockfinder.find(cfg, job, "s1", "container ship", tmp_path / "d", print, run=run)   # a resume: no second call
    assert p2 == p and len(calls) == 1
    assert stockfinder.find(cfg, job, "s2", "harbour cranes", tmp_path / "d", print, run=run)[0] is None
    assert "used its 2 searches" in stockfinder.find(cfg, job, "s3", "trucks", tmp_path / "d", print, run=run)[1]
    assert len(calls) == 2


def test_an_error_turns_it_off_for_the_job_with_no_retry(tmp_path):
    job, calls, logs = tmp_path / "j", [], []
    run = _runner(tmp_path, [{"status": "error", "error": "YouTube quota exceeded"}], calls)
    assert stockfinder.find(_cfg(), job, "s1", "ship", tmp_path / "d", logs.append, run=run)[0] is None
    assert "off for this job" in stockfinder.find(_cfg(), job, "s2", "port", tmp_path / "d", logs.append, run=run)[1]
    assert len(calls) == 1 and any("no retry" in l for l in logs)


def test_leads_are_never_used_as_files(tmp_path):
    calls = []
    run = _runner(tmp_path, [{"status": "review_required", "assets": [], "review_only": [{"title": "lead"}]}], calls)
    p, why = stockfinder.find(_cfg(), tmp_path / "j", "s1", "ship", tmp_path / "d", print, run=run)
    assert p is None and "1 lead(s)" in why


def test_never_called_from_tests_without_a_runner(tmp_path):
    assert "tests" in stockfinder.find(_cfg(), tmp_path / "j", "s1", "ship", tmp_path / "d", print)[1]


def test_it_sits_right_after_stock_in_both_walks():
    for look in ("made", "specific"):
        ch = conveyor.CHAINS[look]; assert ch[ch.index("stock") + 1] == "stockfinder"
    names = director._place_stockfinder(["source", "flow_batch", "archive", "stock", "imagebot", "card"], _cfg())
    assert names.index("stockfinder") == names.index("stock") + 1
    assert director._place_stockfinder(["source", "imagebot", "card"], _cfg()).index("stockfinder") == 1   # never before source
    assert "stockfinder" not in director._place_stockfinder(["stock", "card"], _cfg(stockfinder_on=False))


def test_long_rung_checks_a_frame_and_keeps_the_credit(tmp_path, monkeypatch):
    job = tmp_path / "j"; (job / "build").mkdir(parents=True)
    clip = tmp_path / "sf.mp4"; clip.write_bytes(b"v" * 5000)
    asset = {"title": "Container ship", "source_url": "https://archive.org/details/x", "creator": "C. Vigniel",
             "license_label": "Public Domain Mark"}
    monkeypatch.setattr(stockfinder, "find", lambda *a, **k: (clip, asset))
    monkeypatch.setattr(conveyor.media, "ff", lambda *a, **k: Path(a[-1]).write_bytes(b"j" * 100))
    monkeypatch.setattr(conveyor.media, "dur", lambda p: 48.0)
    monkeypatch.setattr(conveyor, "still_clip", lambda cfg, src: "")
    monkeypatch.setattr(conveyor, "adapt_clip", lambda src, secs, out, log: (out, "cover-cropped"))
    seen = {}
    def chk(cfg, frame, vo, shot, deadline, strict, log, **k):
        seen["frame"] = Path(frame).is_file(); return True, "fits"
    monkeypatch.setattr(conveyor, "check", chk)
    c = {"cfg": _cfg(), "job": job, "bid": "s0_3", "shot": "A container ship at sea", "vo": "Ships carry the boxes.",
         "pool": {"subject": "container ship"}, "log": print, "deadline": 1e12, "secs": 6.0, "out": tmp_path / "out.mp4"}
    out, why = conveyor._r_stockfinder(c)
    assert out and seen["frame"] and "Stock Finder clip" in why
    assert c["credit"] == "C. Vigniel · archive.org · Public Domain Mark" and c["prov"]["provider"] == "stockfinder"
    monkeypatch.setattr(conveyor, "check", lambda *a, **k: (False, "shows a bridge"))
    assert conveyor._r_stockfinder(dict(c))[0] is None


def test_a_long_phrase_with_no_candidates_is_narrowed_once(tmp_path):
    # live 12-30: 'harbour cranes loading containers' -> 0 candidates in 1 s; 'cranes' -> 36
    calls = []
    run = _runner(tmp_path, [{"status": "no_verified_match", "candidate_count": 0}, _ok()], calls)
    p, _ = stockfinder.find(_cfg(), tmp_path / "j", "s1", "harbour cranes loading containers", tmp_path / "d", print, run=run)
    assert p and calls == ["harbour cranes loading containers", "harbour cranes"]
    calls2 = []
    run2 = _runner(tmp_path, [{"status": "no_verified_match", "candidate_count": 0}, {"status": "not_found", "candidate_count": 0}], calls2)
    assert stockfinder.find(_cfg(), tmp_path / "j", "s2", "dock workers at night", tmp_path / "d", print, run=run2)[0] is None
    assert len(calls2) == 2   # never more than one narrower try
