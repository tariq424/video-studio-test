"""RUNG-YIELD-FIXES-IMPLEMENT-20261219 (Tariq): stock-first planner, source preflight (never a silent zero), absent QC keeps
the clip, good-enough fit gate, crash-loop auto-resume / stall warning / Flow watchdog, provenance, stills -> MP4, yield."""
import json
import time
from pathlib import Path

from app.studio import media_plan as mp, rung_yield as ry, config, stall_guard as sg


# 1. planner: stock is the default wherever moving footage fits; short subject queries
def test_rule_defaults_to_stock():
    assert mp.rule("The city council voted on the new budget tonight") == "stock"
    assert config.DEFAULTS["stock_first"] is True


def test_subject_query_strips_camera_words():
    q = mp.subject_query("cinematic slow motion aerial drone shot of a mule on a mountain trail at golden hour")
    assert len(q.split()) <= 5 and "cinematic" not in q.lower() and "drone" not in q.lower()
    assert "mule" in q.lower()


# 2. source preflight: a job with no source moments says RUNG OFF with the reason, writes it, never a silent zero
def _job(tmp_path, visuals, meta=None):
    job = tmp_path / "j"; (job / "src").mkdir(parents=True); (job / "build").mkdir()
    (job / "src" / "meta.json").write_text(json.dumps(meta or {"webpage_url": "https://youtu.be/x", "channel": "C"}), encoding="utf-8")
    (job / "plan.json").write_text(json.dumps({"sections": [{"id": "s0", "visuals": visuals}]}), encoding="utf-8")
    return job


def test_source_preflight_off_with_reason(tmp_path, monkeypatch):
    job = _job(tmp_path, [{"id": "b1", "source_visual": {"start": 3}, "director": {"source_allowed": False}},
                          {"id": "b2", "director": {}}])
    from app.studio import revisit
    planted = []; monkeypatch.setattr(revisit, "plant", lambda j, **kw: planted.append(kw))
    lines = []
    rec = mp.source_preflight({"source_visuals": True}, job, log=lines.append)
    assert rec["on"] is False and "evidence-only" in rec["reason"] and rec["planned"] == 0
    assert any(l.startswith("RUNG OFF at planning: source") for l in lines)
    assert planted and planted[-1]["failure_class"] == "rung_off_at_planning"
    assert mp.rung_off(job, "source") == rec["reason"]


def test_source_preflight_on(tmp_path):
    job = _job(tmp_path, [{"id": "b1", "source_visual": {"start": 3}, "director": {"source_allowed": True}}])
    rec = mp.source_preflight({"source_visuals": True}, job, log=lambda *_: None)
    assert rec["on"] is True and rec["planned"] == 1 and mp.rung_off(job, "source") == ""


def test_source_rung_reports_na_not_failure(tmp_path):
    from app.studio import conveyor
    job = _job(tmp_path, [])
    (job / "build" / "rung_preflight.json").write_text(json.dumps({"source": {"reason": "no beat has a source moment cued"}}), encoding="utf-8")
    out, why = conveyor._r_source({"v": {"id": "b1"}, "job": job})
    assert out is None and why.startswith("n/a: rung off at planning")
    assert ry.reason_of(why) == "n/a"


# 3/4. config switches present
def test_qc_absent_and_fit_defaults():
    assert config.DEFAULTS["qc_absent_keeps_clip"] is True and config.DEFAULTS["fit_good_enough"] is True


# 4. fit gate: subject shown with a related scene passes even under the need; subject not shown is still a reject
def test_fit_good_enough(monkeypatch, tmp_path):
    from app.studio import conveyor
    img = tmp_path / "f.jpg"; img.write_bytes(b"x" * 100)
    def vis(subject_shown, score):
        return lambda *a, **k: json.dumps({"subject_shown": subject_shown, "score": score, "seen": "a mule on a dirt trail"})
    for shown, score, want in ((True, 1, True), (False, 3, False), (False, 1, False)):
        monkeypatch.setattr(conveyor, "_vision", vis(shown, score))
        ok, why = conveyor._check({"fit_good_enough": True}, img, "the mule climbs", "cinematic orbit", time.time() + 60,
                                  True, lambda *_: None, subject="mule", need=2, meta={})
        assert ok is want, (shown, score, why)
    monkeypatch.setattr(conveyor, "_vision", vis(True, 1))   # switch off: the old strict gate
    ok, why = conveyor._check({"fit_good_enough": False}, img, "x", "y", time.time() + 60, True, lambda *_: None, subject="mule", need=2, meta={})
    assert ok is False and why.startswith("fit 1/3")


# 5. stall warning before the hang stop; the warning line is not progress
def test_stall_warning_then_hang_still_measured(tmp_path):
    class J:
        def __init__(s, d): s.dir = d; s.state = {"status": "running", "stage": "visuals"}; s.saved = {}
        def log(s, m): (s.dir / "log.txt").open("a", encoding="utf-8").write(m + "\n")
        def save(s, **kw): s.saved.update(kw)
    d = tmp_path / "job"; d.mkdir(); (d / "log.txt").write_text("[00:00:00] start\n", encoding="utf-8")
    j = J(d)
    class S:
        current = "x"; stopped = []
        def job(s, jid): return j
        def cancel_job(s, jid): s.stopped.append(jid)
        def stop(s, jid): pass
    g = sg.Guard.__new__(sg.Guard); g.studio = S(); g.watch = {}; g.flagged = {}
    t0 = (d / "log.txt").stat().st_mtime
    cfg = {"stall_warn_minutes": 20, "stall_quiet_minutes": 90, "stall_stage_hours": 99}
    g.tick(cfg, now=t0 + 60)
    g.tick(cfg, now=t0 + 21 * 60)
    assert "STALL WARNING" in (d / "log.txt").read_text(encoding="utf-8") and "stall_warn" in j.saved
    g.tick(cfg, now=t0 + 91 * 60)   # the warning wrote to the log, yet the quiet time still counts from before it
    assert g.studio.stopped == ["x"]


def test_flow_batch_has_watchdog():
    src = Path(__file__).resolve().parents[1].joinpath("app", "studio", "flow_batch.py").read_text(encoding="utf-8")
    assert "threading.Timer((wait + 20) * 60" in src


def test_crash_loop_auto_resume_flags(monkeypatch, tmp_path):
    from app.studio import pipeline, revisit
    monkeypatch.setattr(revisit, "plant", lambda *a, **k: None)
    monkeypatch.setattr(pipeline.config, "load", lambda: {"crash_auto_resume_max": 1, "crash_auto_resume_min": 15})
    timers = []
    class T:
        def __init__(s, secs, fn): s.secs = secs; s.fn = fn; s.daemon = False; timers.append(s)
        def start(s): pass
    monkeypatch.setattr(pipeline.threading, "Timer", T)
    class J:
        def __init__(s): s.dir = tmp_path; s.state = {"status": "error"}; s.lines = []
        def save(s, **kw): s.state.update(kw)
        def log(s, m): s.lines.append(m)
    j = J(); queued = []
    st = pipeline.Studio.__new__(pipeline.Studio); st.cancel = set()
    st.job = lambda jid: j; st._enqueue = lambda jid: queued.append(jid)
    st._crash_loop(j, "x", "visuals", RuntimeError("boom"))
    assert timers and timers[0].secs == 15 * 60 and "auto-resume 1 of 1" in j.state["crash_flag"]
    timers[0].fn(); assert queued == ["x"] and j.state["status"] == "queued"
    j.state["status"] = "error"
    st._crash_loop(j, "x", "visuals", RuntimeError("boom"))
    assert len(timers) == 1 and "needs a fix" in j.state["crash_flag"]


# 8. yield accounting
def test_rung_yield_split(tmp_path):
    st = {"b1": {"rung": "stock", "tries": [
              {"rung": "source", "ok": False, "secs": 0, "why": "n/a: no source moment planned for this line"},
              {"rung": "stock", "ok": False, "secs": 10, "why": "stock Pexels 1: does not clearly show mule (x)"},
              {"rung": "stock", "ok": False, "secs": 5, "why": "licence unknown"},
              {"rung": "stock", "ok": True, "secs": 20, "why": "video QC absent - kept, flagged for QC before assembly"}]},
          "b2": {"rung": "animated_still", "tries": [{"rung": "koda", "ok": False, "secs": 3, "why": "faces of a real person"},
                                                      {"rung": "animated_still", "ok": True, "secs": 14, "why": "ok"}]}}
    out = ry.write(tmp_path, st)
    s = out["rungs"]["stock"]
    assert s["attempts"] == 3 and s["landed"] == 1 and s["rejects"] == {"subject": 1, "licence": 1}
    assert out["rungs"]["source"]["attempts"] == 0 and out["rungs"]["source"]["na"] == 1
    assert out["rungs"]["koda"]["rejects"] == {"faces": 1}
    assert json.loads((tmp_path / "build" / "rung_yield.json").read_text(encoding="utf-8"))["beats"] == 2
    assert "stock 1/3" in ry.summary_line(out)


# 7. stills -> MP4: a failed conversion stays flagged (the addendum test covers that); a working one updates manifest + state
def test_stills_to_mp4_updates_state(tmp_path, monkeypatch):
    from app.studio import plan_manifest as pm, animated_still as an, conveyor
    job = tmp_path / "j"; (job / "assets").mkdir(parents=True); (job / "build" / "conveyor").mkdir(parents=True)
    (job / "assets" / "b1.gif").write_bytes(b"x" * 2048)
    sf = job / "build" / "conveyor" / "state.json"
    sf.write_text(json.dumps({"b1": {"rung": "flow", "file": "assets/b1.gif", "slot": 3.0, "provenance": {"provider": "flow"}}}), encoding="utf-8")
    monkeypatch.setattr(an, "render", lambda img, secs, out, motion: Path(out).write_bytes(b"v" * 4096))
    monkeypatch.setattr(an, "verify", lambda out, secs: (True, {}))
    beats = [{"id": "b1", "path": "assets/b1.gif", "rung": "flow", "ready": True}]
    plan = {"sections": [{"id": "s0", "vo": "a mule climbs", "visuals": [{"id": "b1"}]}]}
    done = pm.stills_to_mp4({}, job, plan, beats, ["b1"], {"b1": {"slot": 3.0}}, lambda *_: None)
    assert done == {"b1"} and beats[0]["path"].endswith("stills_mp4/b1.mp4") and "animated_still from flow" in beats[0]["label"]
    st = json.loads(sf.read_text(encoding="utf-8"))["b1"]
    assert st["file"].endswith("b1.mp4") and st["converted_from"] == "assets/b1.gif"
    assert st["provenance"]["animated_still_from"] == "assets/b1.gif"
