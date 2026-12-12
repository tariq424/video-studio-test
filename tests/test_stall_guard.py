"""Stall guard (owner, 2026-11-25): a spinning or hung job is stopped with a written cause and the queue moves on."""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import stall_guard as sg

REAL = Path(r"F:\videos_test\jobs\20261124_232033\log.txt")


def _lines(entries):
    return [f"[{h:02d}:{m:02d}:00]   {t}" for h, m, t in entries]


def test_slow_repeat_is_spinning_but_quick_skips_are_not():
    slow = _lines([(6, 0 + 4 * i, f"source evidence unavailable: no well-framed moment near 90.0s; continuing (s7_{i})") for i in range(8)])
    hit = sg.spinning(slow)
    assert hit and hit[1] == 8 and hit[2] == 28
    quick = [f"[07:56:29]   s0_{i}: source moment at 90.0s was already found unusable; continuing visual ladder" for i in range(12)]
    assert sg.spinning(quick) is None   # the same failure, but seconds apart: the ladder is just moving on


def test_the_real_stuck_job_would_have_been_caught():
    if not REAL.exists():
        return
    lines = REAL.read_text(encoding="utf-8", errors="replace").splitlines()
    cut = next(i for i, ln in enumerate(lines) if "Resumed" in ln and "07:51" in ln)
    before = sg.spinning(lines[:cut])
    assert before and "no well-framed moment" in before[0] and before[1] >= 6
    after = sg.spinning(lines[cut + 1:])   # with the fix: one check, then instant skips
    # the job's log keeps growing (later broll lines repeat normally): what must never come back is THIS spin
    assert after is None or "no well-framed moment" not in after[0] or after[2] < 20


def test_only_this_run_counts_and_hung_and_too_long(tmp_path):
    log = tmp_path / "log.txt"
    old = "\n".join(_lines([(1, 4 * i, f"s1_{i}: download failed (timeout)") for i in range(10)])) + "\n"
    log.write_text(old, encoding="utf-8")
    cfg = {}
    assert sg.check(tmp_path, {"stage": "broll"}, cfg, offset=0, stage_since=time.time()) .startswith("spinning")
    assert sg.check(tmp_path, {"stage": "broll"}, cfg, offset=len(old.encode()), stage_since=time.time()) is None   # before the resume
    now = time.time()
    assert "hung" in sg.check(tmp_path, {"stage": "assemble"}, cfg, offset=len(old.encode()), stage_since=now, now=now + 91 * 60)
    log.write_text(old + "[09:00:00] still working\n", encoding="utf-8")
    assert "too long" in sg.check(tmp_path, {"stage": "broll"}, cfg, offset=len(old.encode()), stage_since=now - 7 * 3600, now=now)


class FakeJob:
    def __init__(self, d):
        self.dir = d; self.logged = []; self.saved = {}
        (d / "state.json").write_text(json.dumps({"status": "running", "stage": "broll", "title": "T"}))
    @property
    def state(self): return json.loads((self.dir / "state.json").read_text())
    def log(self, m): self.logged.append(m)
    def save(self, **kw):
        s = self.state; s.update(kw); (self.dir / "state.json").write_text(json.dumps(s)); self.saved.update(kw)


class FakeStudio:
    def __init__(self, job): self.current = "J"; self.j = job; self.cancelled = []; self.stopped = []
    def job(self, jid): return self.j
    def cancel_job(self, jid): self.cancelled.append(jid); return "stopping"
    def stop(self, jid): self.stopped.append(jid)


def test_guard_writes_the_cause_stops_the_job_then_hard_stops(tmp_path, monkeypatch):
    monkeypatch.setattr(sg.threading, "Thread", lambda **kw: type("T", (), {"start": lambda self: None})())
    job = FakeJob(tmp_path); (tmp_path / "log.txt").write_text("")
    studio = FakeStudio(job); g = sg.Guard(studio)
    now = time.time()
    g.tick({}, now)   # starts watching: history before this point never counts
    with open(tmp_path / "log.txt", "a", encoding="utf-8") as fh:
        fh.write("\n".join(_lines([(2, 5 * i, f"s4_{i}: stock search failed (HTTP 500)") for i in range(7)])) + "\n")
    g.tick({}, now + 60)
    assert studio.cancelled == ["J"] and (tmp_path / "stall_report.md").exists()
    assert "stall guard" in job.saved["error"] and any("STALL GUARD" in m for m in job.logged)
    assert "stock search failed" in (tmp_path / "stall_report.md").read_text()
    g.tick({}, now + 60 + 11 * 60)   # no safe point within 10 min: hard stop, once
    g.tick({}, now + 60 + 30 * 60)
    assert studio.stopped == ["J"]


def test_guard_can_be_switched_off(tmp_path, monkeypatch):
    monkeypatch.setattr(sg.threading, "Thread", lambda **kw: type("T", (), {"start": lambda self: None})())
    job = FakeJob(tmp_path); (tmp_path / "log.txt").write_text("")
    studio = FakeStudio(job); g = sg.Guard(studio)
    g.tick({"stall_guard": False})
    assert g.watch == {} and studio.cancelled == []


def test_stop_between_broll_slots_is_not_swallowed(tmp_path, monkeypatch):
    """owner, 2026-11-25: Stop / Abort were ignored inside broll; the slot loop now has a safe point that propagates."""
    from studio import source_visuals as sv
    monkeypatch.setattr(sv, "make", lambda *a, **k: None)
    plan = {"sections": [{"id": "s0", "visuals": [{"id": "s0_0"}, {"id": "s0_1"}]}]}
    calls = []
    def safe():
        calls.append(1)
        if len(calls) == 2: raise RuntimeError("cancelled")
    import pytest
    with pytest.raises(RuntimeError, match="cancelled"):
        sv.apply_long(tmp_path, plan, {}, lambda m: None, safe)
    assert len(calls) == 2


def test_a_ladder_that_keeps_firing_is_not_spinning():
    """Owner, 2026-11-29: each beat logs the same stock miss and then fires a picture - that is progress, not a stall."""
    from studio import stall_guard as g
    lines = []
    for k in range(30):
        mm, ss = divmod(k * 60, 60)
        t = f"[14:{mm:02d}:{ss:02d}]"
        lines += [f"{t}   s3_{k}: stock: failed: TypeError: fill() missing 2 arguments",
                  f"{t}   s3_{k}: chatgpt_chain: skipped: ai_image already fired",
                  f"{t}   s3_{k}: ai_image: fired: AI image (cloudflare) -> image-to-video",
                  f"{t} PROVENANCE long s3_{k}: role=context; rung=ai_image"]
    assert g.spinning(lines) is None
    stuck = [f"[14:{k:02d}:00]   model call failed (Error code: 400), retrying" for k in range(30)]
    assert g.spinning(stuck)


def test_a_paused_route_skipping_during_a_grok_prebake_is_not_spinning():
    """Newsroom job 20261211_211751 (2026-12-12): the Grok prebake made a picture a minute for 40 min; each item also
    logged the paused Grok-video route as skipped. The guard read 18 skips and no progress and stopped a healthy job."""
    from studio import stall_guard as sg
    lines = []
    for k in range(40):
        m = 33 + k
        h, mm = (23, m) if m < 60 else (0, m - 60)
        lines.append(f"[{h:02d}:{mm:02d}:26]   r16 skipped (paused after repeated timeouts, {54 - k} min left)")
        lines.append(f"[{h:02d}:{mm:02d}:30]   r15: done in {50 + k % 20}s (prefs: already clean || composer ready after 5s)")
    assert sg.spinning(lines) is None


def test_route_skips_alone_are_not_failures_but_real_failures_still_count():
    from studio import stall_guard as sg
    skips = [f"[10:{m:02d}:00]   r16 skipped (paused after repeated timeouts, 30 min left)" for m in range(0, 40, 2)]
    assert sg.spinning(skips) is None
    fails = [f"[10:{m:02d}:00]   s1_{m}: flow: failed: no answer" for m in range(0, 40, 2)]
    assert sg.spinning(fails) is not None
