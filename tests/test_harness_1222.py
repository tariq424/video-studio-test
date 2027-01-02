"""Harness rules (Tariq 2026-12-22): no silent drops. Each test is one rule; see KNOWN_BUGS.md for what they prove."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from studio import conveyor, pipeline, stall_guard, stock_exchange as sx, youtube_main

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import job_watchdog  # noqa: E402
import main_guard  # noqa: E402


# ---------------------------------------------------------------- rule 4: missing method fails the job (KB-001)
def test_missing_method_fails_the_job(tmp_path, monkeypatch):
    from test_crash_resume import FakeJob, _studio, _one
    job = FakeJob(tmp_path / "jobs" / "J1")
    st = _studio(tmp_path, job, AttributeError("'_StudioQueue' object has no attribute 'qsize'"))
    assert not _one(st, monkeypatch)
    assert job.state["status"] == "error" and "AttributeError" in job.state["error"] and "'plan'" in job.state["error"]


# ---------------------------------------------------------------- rule 3/4: upload timeout -> failed (KB-002)
def test_upload_timeout_raises(tmp_path):
    with pytest.raises(youtube_main.UploadTimeout):
        youtube_main.process_with_deadline({}, tmp_path, None, deadline=0.2, fn=lambda *a: time.sleep(3))
    assert youtube_main.process_with_deadline({}, tmp_path, None, deadline=5, fn=lambda *a: True) is True


def test_upload_timeout_flips_the_job_to_failed(tmp_path):
    (tmp_path / "state.json").write_text(json.dumps({"status": "finished", "stage": "done"}), encoding="utf-8")
    youtube_main.fail_job(tmp_path, "upload timeout: ran past its 1800 s deadline", log=lambda *a: None)
    st = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert st["status"] == "error" and st["stage"] == "upload" and "upload timeout" in st["error"]
    assert "FAILED at 'upload'" in (tmp_path / "log.txt").read_text(encoding="utf-8")


# ---------------------------------------------------------------- rule 3: green assemble + no heartbeat -> failed (KB-002)
class _J:
    def __init__(self, d, st): self.dir = Path(d); self.state = st; self.lines = []
    def save(self, **kw): self.state.update(kw)
    def log(self, m): self.lines.append(m)


class _Studio:
    def __init__(self, jobs, current=None):
        self.jobs = jobs; self.current = current; self.stopped = []
        self.q = type("Q", (), {"qsize": lambda self: 0})()
    def job(self, jid): return self.jobs[jid]
    def stop(self, jid): self.stopped.append(jid)
    def cancel_job(self, jid): self.stopped.append(jid)


def _guard(studio):
    g = object.__new__(stall_guard.Guard)
    g.studio = studio; g.watch = {}; g.flagged = {}; g.warned = {}; g.idle_since = None; g.last_scan = 0.0
    return g


def test_green_assemble_without_heartbeat_flips_to_failed(tmp_path):
    (tmp_path / "log.txt").write_text("[08:00:00] Post-assembly 6/6: frame QC - started\n", encoding="utf-8")
    old = time.time() - 25 * 60; os.utime(tmp_path / "log.txt", (old, old))
    j = _J(tmp_path, {"status": "running", "stage": "post:qc", "done": ["script", "voice", "conveyor", "assemble"]})
    studio = _Studio({"J1": j}, current="J1")
    _guard(studio).tick({"stall_guard": True, "stall_warn_minutes": 999}, time.time())
    assert j.state["status"] == "error" and "finalization deadlock" in j.state["error"]
    assert studio.stopped == ["J1"]


def test_no_deadlock_before_assemble_or_with_heartbeat():
    assert stall_guard.finalization_deadlock({"status": "running", "done": ["voice"]}, {}, 999) is None
    assert stall_guard.finalization_deadlock({"status": "running", "done": ["assemble"]}, {}, 5) is None
    assert stall_guard.finalization_deadlock({"status": "running", "done": ["assemble"]}, {}, 21)


# ---------------------------------------------------------------- rule 4: the watchdog process flips stale running jobs
def _job(root, name, st, quiet_min):
    d = root / name; d.mkdir(parents=True)
    (d / "state.json").write_text(json.dumps(st), encoding="utf-8"); (d / "log.txt").write_text("[x] y\n", encoding="utf-8")
    t = time.time() - quiet_min * 60
    for f in ("state.json", "log.txt"): os.utime(d / f, (t, t))
    return d


def test_watchdog_flips_orphaned_running_job(tmp_path):
    today = time.strftime("%Y%m%d")
    d = _job(tmp_path, f"{today}_000001", {"status": "running", "stage": "conveyor"}, 15)
    acts = job_watchdog.scan(tmp_path, current=(True, None))
    st = json.loads((d / "state.json").read_text(encoding="utf-8"))
    assert acts and acts[0][1] == "failed" and st["status"] == "error" and "idle" in st["error"]
    assert "FAILED (watchdog)" in (d / "log.txt").read_text(encoding="utf-8")


def test_watchdog_marks_stalled_current_job_then_fails_it(tmp_path):
    today = time.strftime("%Y%m%d")
    d = _job(tmp_path, f"{today}_000002", {"status": "running", "stage": "post:qc"}, 40)
    acts = job_watchdog.scan(tmp_path, current=(True, d.name))
    assert acts[0][1] == "stalled" and (d / "watchdog.json").is_file()
    assert json.loads((d / "state.json").read_text(encoding="utf-8"))["status"] == "running"
    assert job_watchdog.scan(tmp_path, current=(True, d.name)) == []   # marked once per stall
    _job(tmp_path, f"{today}_000003", {"status": "running", "stage": "voice"}, 200)
    acts = job_watchdog.scan(tmp_path, current=(True, f"{today}_000003"))
    assert acts[0][1] == "failed"


def test_watchdog_leaves_fresh_and_finished_jobs(tmp_path):
    today = time.strftime("%Y%m%d")
    _job(tmp_path, f"{today}_000004", {"status": "running", "stage": "voice"}, 1)
    _job(tmp_path, f"{today}_000005", {"status": "finished", "stage": "done"}, 600)
    assert job_watchdog.scan(tmp_path, current=(True, None)) == []


# ---------------------------------------------------------------- rule 5: late clip re-queued (KB-004); no re-judging
def _late_setup(tmp_path, monkeypatch):
    rp = tmp_path / "repo"; (rp / ".git").mkdir(parents=True); (rp / "stock_results").mkdir()
    job = tmp_path / "jobs" / "J1"; (job / "build").mkdir(parents=True)
    (job / "state.json").write_text(json.dumps({"status": "finished"}), encoding="utf-8")
    tgt = tmp_path / "clip.mp4"; tgt.write_bytes(b"x" * 100)
    rid = "J1_long_s0_2"
    led = {"sent": {"at": time.time()}, "requests": {rid: {"request_id": rid, "beat": "s0_2", "kind": "long", "target_path": str(tgt)}}}
    (job / "build" / sx.LEDGER).write_text(json.dumps(led), encoding="utf-8")
    (rp / "stock_results" / f"{rid}.json").write_text(json.dumps({"status": "delivered", "target_path": str(tgt)}), encoding="utf-8")
    monkeypatch.setattr(sx, "on", lambda cfg: True)
    monkeypatch.setattr(sx, "repo", lambda cfg: rp)
    monkeypatch.setattr(sx, "_pull", lambda *a, **k: None)
    monkeypatch.setattr(sx, "verify", lambda e, res: (True, "verified"))
    sx.LATE["items"].clear(); sx.LATE["event"].clear()
    return job, rid


def test_late_clip_is_requeued_while_busy_then_spliced(tmp_path, monkeypatch):
    job, rid = _late_setup(tmp_path, monkeypatch)
    spliced = []
    monkeypatch.setattr(sx, "apply_job", lambda cfg, j, items, log: spliced.append([e["beat"] for e, _ in items]) or len(items))   # -> beats spliced (01-01)
    lines = []
    assert sx.poll({}, tmp_path / "jobs", log=lines.append, busy=lambda: True) == 0
    assert sx.late_pending_count() == 1 and sx.LATE["event"].is_set() and not spliced
    assert any("re-queued" in ln for ln in lines)
    assert sx.poll({}, tmp_path / "jobs", log=lines.append, busy=lambda: False) == 1
    assert spliced == [["s0_2"]] and sx.late_pending_count() == 0 and not sx.LATE["event"].is_set()


def test_idle_comes_from_job_states_not_queue_size():
    class S:
        current = None
        q = None   # no queue at all: idleness must not need one
        def list(self): return [{"status": "finished"}]
    assert sx.studio_idle(S())
    S.list = lambda self: [{"status": "queued"}]
    assert not sx.studio_idle(S())


def test_delivered_stock_is_not_rejudged(tmp_path, monkeypatch):
    p = tmp_path / "c.mp4"; p.write_bytes(b"x" * 50)
    monkeypatch.setattr(sx, "_shows_face", lambda p: (_ for _ in ()).throw(AssertionError("no face re-judging")))
    monkeypatch.setattr("studio.media.ok", lambda p, *a: True)
    e = {"target_path": str(p), "person": "Some Person"}
    ok, why = sx.verify(e, {"schema": sx.RESULT, "target_path": str(p), "licence": "CC BY 4.0"})
    assert ok, why


def test_stock_request_and_cancel(tmp_path, monkeypatch):
    job, rid = _late_setup(tmp_path, monkeypatch)
    monkeypatch.setattr(sx, "_rid", lambda j, kind, bid: rid)
    monkeypatch.setattr(sx, "ready", lambda *a, **k: (Path("x.mp4"), {"source": "Pexels"}))
    assert sx.request({}, job, "s0_2")["status"] == "delivered"
    monkeypatch.setattr(sx, "ready", lambda *a, **k: None)
    monkeypatch.setattr(sx, "pending", lambda *a, **k: 30.0)
    assert sx.request({}, job, "s0_2") == {"status": "pending", "secs": 30.0}
    monkeypatch.setattr(sx, "pending", lambda *a, **k: None)
    assert sx.cancel({}, job, "s0_2", log=lambda *a: None) is True
    r = sx.request({}, job, "s0_2")
    assert r["status"] == "failure" and "cancelled" in r["why"]
    assert sx.cancel({}, job, "s0_2", log=lambda *a: None) is False


# ---------------------------------------------------------------- rule 3: beat states
def test_beat_states():
    assert conveyor.beat_state(None) == "pending"
    assert conveyor.beat_state({"state": "running"}) == "running"
    assert conveyor.beat_state({"rung": "makers", "revisit": "gpu"}) == "revisit"
    assert conveyor.beat_state({"rung": "card"}) == "done"
    assert conveyor.beat_state({"rung": "error", "why": "boom"}) == "failed"
    assert set(conveyor.BEAT_STATES) == {"pending", "running", "revisit", "done", "failed"}


def test_conveyor_state_file_carries_each_beat_state(tmp_path):
    f = tmp_path / "conveyor" / "state.json"; f.parent.mkdir()
    conveyor._write(f, {"a": {"rung": "stock"}, "b": {"rung": "card", "revisit": "koda"}, "c": {"state": "running"}})
    got = json.loads(f.read_text(encoding="utf-8"))
    assert got["a"]["state"] == "done" and got["b"]["state"] == "revisit" and got["c"]["state"] == "running"


# ---------------------------------------------------------------- rule 6: every log line timestamped; final state = last stage
def test_every_log_line_is_timestamped(tmp_path):
    j = pipeline.Job(tmp_path)
    j.log("ERROR: boom"); j.log("Traceback (most recent call last):\n  File x\nValueError: y")
    lines = (tmp_path / "log.txt").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 4 and all(ln.startswith("[") and ln[9:11] == "] " for ln in lines)


# ---------------------------------------------------------------- rule 1/2: main guard
def _git(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "r"; r.mkdir()
    _git(r, "init", "-q", "-b", "main"); _git(r, "config", "user.email", "t@t"); _git(r, "config", "user.name", "t")
    (r / "a.txt").write_text("1"); _git(r, "add", "a.txt"); _git(r, "commit", "-q", "-m", "init")
    return r


def test_main_guard_refuses_on_main(repo, monkeypatch):
    monkeypatch.chdir(repo)
    assert main_guard.main(["x", "check"]) == 1
    assert main_guard.main(["x", "pre-commit"]) == 1
    _git(repo, "checkout", "-q", "-b", "claude/task")
    assert main_guard.main(["x", "check"]) == 0 and main_guard.main(["x", "pre-commit"]) == 0


def test_main_moves_only_to_a_canary_passed_commit(repo):
    _git(repo, "checkout", "-q", "-b", "claude/task")
    (repo / "b.txt").write_text("2"); _git(repo, "add", "b.txt"); _git(repo, "commit", "-q", "-m", "work")
    sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    ok, why = main_guard.cleared(sha, cwd=repo)
    assert not ok and "canary" in why
    d = main_guard.runs_dir(repo); d.mkdir()
    (d / f"{sha}.json").write_text(json.dumps({"pass": False}))
    assert not main_guard.cleared(sha, cwd=repo)[0]
    (d / f"{sha}.json").write_text(json.dumps({"pass": True}))
    assert main_guard.cleared(sha, cwd=repo)[0]


def test_canary_judge_fails_a_running_job(tmp_path):
    import canary
    (tmp_path / "log.txt").write_text("[08:00:00] == voice ==\n", encoding="utf-8")
    ok, checks, tail = canary.judge(tmp_path, {"status": "running", "stage": "voice", "canary": True})
    names = {n: o for n, o, _ in checks}
    assert not ok and names["state finished/done"] is False and names["output MP4 exists"] is False
    assert tail == ["[08:00:00] == voice =="]


# ---------------------------------------------------------------- canary 1 findings (12-22)
def test_short_video_chapters_are_left_out():
    two = [{"seconds": 0, "title": "a"}, {"seconds": 15, "title": "b"}]
    assert youtube_main.clean_chapters(two) == []
    late = [{"seconds": 5, "title": "a"}, {"seconds": 15, "title": "b"}, {"seconds": 25, "title": "c"}]
    assert youtube_main.clean_chapters(late) == []
    ok = [{"seconds": 0, "title": "a"}, {"seconds": 15, "title": "b"}, {"seconds": 25, "title": "c"}]
    assert youtube_main.clean_chapters(ok) == ok and youtube_main.clean_chapters(None) == []


def test_refused_drop_leaves_no_pending_upload():
    src = open(youtube_main.__file__, encoding="utf-8").read()
    i = src.index('led["last_refusal"] = dict(msg=msg, sig=sig, desc=dsig, at=time.time())')
    assert 'led.pop("pending_drop", None)' in src[i - 300:i]
    assert 'fail_job(job_dir, f"drop refused twice by the publisher' in src


def test_watchdog_heartbeat_ignores_stall_warnings(tmp_path):
    """Canary 2 (12-22): Studio's stall warning every 20 min reset the watchdog's heartbeat, so it never marked the stall."""
    import importlib.util, os
    spec = importlib.util.spec_from_file_location("jw", Path(__file__).resolve().parents[1] / "scripts" / "job_watchdog.py")
    jw = importlib.util.module_from_spec(spec); spec.loader.exec_module(jw)
    log = tmp_path / "log.txt"
    log.write_text("[09:50:24] Conveyor: come-back - 1 beat(s) parked\n[10:10:39] STALL WARNING: no log output for 20 min\n"
                   "[10:30:40] STALL WARNING: no log output for 20 min\n", encoding="utf-8")
    mt = time.mktime(time.strptime(time.strftime("%Y-%m-%d") + " 10:30:41", "%Y-%m-%d %H:%M:%S"))
    os.utime(log, (mt, mt))
    hb = jw.heartbeat(tmp_path)
    assert time.strftime("%H:%M:%S", time.localtime(hb)) == "09:50:24"
    (tmp_path / "state.json").write_text(json.dumps({"status": "running", "stage": "conveyor"}), encoding="utf-8")
    os.utime(tmp_path / "state.json", (mt, mt))
    acts = jw.scan(tmp_path.parent, now=mt + 60, current=(True, tmp_path.name), days=400)
    assert any(a[0] == tmp_path.name and a[1] == "stalled" for a in acts)


def test_koda_query_is_not_cut_to_two_words():
    """Canary 2 (12-22): Koda was asked to find "A vast"."""
    from studio import stock_exchange as sx
    q = sx.compact("A vast, dimly lit data center hallway with rows of humming server racks stretching into darkness, haze")
    assert len(q.split()) >= 4 and "data center" in q


def test_custom_code_line_limit_counts_code_lines_only():
    """Canary 2 (12-22): a 94-line answer (comments and blanks included) was refused; comments are not code."""
    from studio import custom_code as cc
    body = "\n".join(["// a comment"] * 50 + ["ctx.fillRect(0, 0, W, H);"] * 30)
    assert "lines" not in (cc.validate("window.CC={duration:5,fps:24,draw:function(ctx,t,W,H){\n" + body + "\n}};", "") or "")


def test_watchdog_keeps_a_job_whose_render_is_still_writing(tmp_path):
    """Job 20261226_133645: the final FFmpeg join wrote no log line for ~11 min while Studio's API did not answer; the watchdog
    flipped the job to failed at 17:10:01 - and the join finished at 17:11:38. A media file still being written under build/
    is a heartbeat."""
    today = time.strftime("%Y%m%d")
    d = _job(tmp_path, f"{today}_000004", {"status": "running", "stage": "assemble"}, 12)
    out = d / "build" / "_assembly" / "joined.mp4"; out.parent.mkdir(parents=True); out.write_bytes(b"\0" * 4096)   # just written
    assert job_watchdog.scan(tmp_path, current=(True, None)) == []
    assert json.loads((d / "state.json").read_text(encoding="utf-8"))["status"] == "running"
    old = time.time() - 15 * 60; os.utime(out, (old, old))   # the render stopped writing too: now it is orphaned
    acts = job_watchdog.scan(tmp_path, current=(True, None))
    assert acts and acts[0][1] == "failed"
