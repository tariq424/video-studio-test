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


def test_a_phrase_with_no_candidates_is_never_shortened(tmp_path):
    # owner 12-31: "the local stock finder must not use short phrases" - one search, the whole phrase
    calls = []
    run = _runner(tmp_path, [{"status": "no_verified_match", "candidate_count": 0}, _ok()], calls)
    p, _ = stockfinder.find(_cfg(), tmp_path / "j", "s1", '"harbour cranes loading containers"', tmp_path / "d", print, run=run)
    assert p is None and calls == ['"harbour cranes loading containers"']


def _koda_ledger(job, reqs):
    (job / "build").mkdir(parents=True, exist_ok=True)
    (job / "build" / "stock_exchange.json").write_text(json.dumps({"requests": reqs, "sent": None}), encoding="utf-8")


def test_it_searches_kodas_exact_phrase_in_quotes(tmp_path):
    # live 12-31 (job 20261230_201234): Koda was asked "container ship at sea in 1950s grainy footage"; Stock Finder got
    # "{'name': 'container ship', ...}" (a record's repr) on every beat
    job = tmp_path / "20261230_201234"
    _koda_ledger(job, {"20261230_201234_short_b4": {"query": "longshoremen loading sacks onto cargo ship"},
                       "20261230_201234_short_b4_gen": {"query": "Busy 1950s harbor dock", "generate": True},
                       "20261230_201234_b2": {"query": "container cranes at Port Newark at dusk"}})
    rec = {"name": "container ship", "brand": "", "kind": "ship", "colors": []}
    assert stockfinder.phrase_for(job, "short", "b4", rec, "shot", "vo") == '"longshoremen loading sacks onto cargo ship"'
    assert stockfinder.phrase_for(job, "long", "b2", rec, "shot", "vo") == '"container cranes at Port Newark at dusk"'


def test_no_koda_request_uses_the_phrase_her_request_would_carry(tmp_path):
    from app.studio import stock_exchange
    job = tmp_path / "j"
    rec = {"name": "container ship", "brand": "", "kind": "ship", "colors": []}
    q = stockfinder.phrase_for(job, "short", "b0", rec, "A container ship at sea", "vo")
    assert q == '"container ship"' and "{" not in q
    q2 = stockfinder.phrase_for(job, "short", "b1", None, "A rusting freighter, cinematic, 4k", "vo", ["rusting freighter at a quay"])
    assert q2 == '"' + stock_exchange.compact("rusting freighter at a quay") + '"'
    assert stockfinder.quoted('"already quoted"') == '"already quoted"' and stockfinder.quoted("") == ""


def test_both_walks_pass_the_koda_phrase(tmp_path, monkeypatch):
    job = tmp_path / "20261230_201234"
    _koda_ledger(job, {"20261230_201234_b7": {"query": "dock workers unloading crates by hand"}})
    seen = []
    monkeypatch.setattr(stockfinder, "find", lambda cfg, j, bid, prompt, *a, **k: (seen.append(prompt), (None, "none"))[1])
    c = {"cfg": _cfg(), "job": job, "bid": "b7", "shot": "Dock workers", "vo": "Men unloaded by hand.",
         "pool": {"subject": {"name": "dock workers"}}, "log": print, "deadline": 1e12}
    conveyor._r_stockfinder(c)
    assert seen == ['"dock workers unloading crates by hand"']


def test_a_crashed_script_is_off_for_the_job_and_marked_for_the_postmortem(tmp_path, monkeypatch):
    marks, calls = [], []
    from app.studio import rung_guard
    monkeypatch.setattr(rung_guard, "_postmortem", lambda j, n, w: marks.append((n, w)))
    def run(prompt, dest, timeout):
        calls.append(prompt); raise OSError("stockfinder.pyz missing")
    job = tmp_path / "j"
    assert stockfinder.find(_cfg(), job, "s1", '"ship"', tmp_path / "d", print, run=run)[0] is None
    assert "off for this job" in stockfinder.find(_cfg(), job, "s2", '"port"', tmp_path / "d", print, run=run)[1]
    assert len(calls) == 1 and marks and marks[0][0] == "stockfinder" and "script failed" in marks[0][1]
