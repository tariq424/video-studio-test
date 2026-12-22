"""AMAZON-MISMATCHES-QC-BEHIND-CURTAIN-20261220 (Tariq: "don't shoehorn. when in doubt shoot one out"): a slow QC verdict is
PENDING, never a job-wide disable; late verdicts are collected before assembly and a REJECT re-walks the beat without the
rejected rung; Koda's clips get a lenient spot-check; a drifted search query must still show the narration."""
import json
import time
from pathlib import Path

from app.studio import video_qc as vq, conveyor, stock_exchange as sx


def test_timeout_is_pending_not_a_job_disable(tmp_path):
    job = tmp_path / "j"; (job / "build").mkdir(parents=True)
    clip = tmp_path / "c.mp4"; clip.write_bytes(b"\0" * 2000)
    lines = []
    action, rec = vq.gate_beat({"video_qc_mode": "enforce"}, job, bid="s0_0", clip=clip, prompt="council chamber", vo="x", real=True,
                               people=(), rung="koda", more_rungs=[], log=lines.append, asker=lambda *a: (None, "timeout after 30 s", 30),
                               pending=lambda: False, sleep=lambda s: None)
    assert action == "absent" and rec.get("pending") and not vq.job_disabled(job)
    assert any("PENDING" in l for l in lines) and not any("VIDEO QC DISABLED" in l for l in lines)


def _late(tmp_path, monkeypatch, verdict):
    rp = tmp_path / "x"; (rp / "stock_results").mkdir(parents=True)
    job = tmp_path / "20261220_000001"; (job / "build").mkdir(parents=True)
    (rp / "stock_requests").mkdir(parents=True)
    (rp / "stock_requests" / f"qc_{job.name}_s0_0.json").write_text("{}", encoding="utf-8")
    if verdict:
        (rp / "stock_results" / f"qc_{job.name}_s0_0.json").write_text(json.dumps(
            {"schema": "stock-result/1", "status": "delivered", "verdict": verdict, "reason": "trees and sky, no council chamber at all"}), encoding="utf-8")
    monkeypatch.setattr(sx, "_pull", lambda rp, every=30: None)
    vq.mark_pending(job, bid="s0_0", rung="koda", clip=tmp_path / "c.mp4", prompt="council chamber", vo="x", real=True, people=())
    return {"claude_exchange_dir": str(rp), "video_qc_mode": "enforce", "koda_pend_hard_cap_min": 90}, job


def test_collect_reads_a_late_reject(tmp_path, monkeypatch):
    cfg, job = _late(tmp_path, monkeypatch, "REJECT")
    got = vq.collect(cfg, job, lambda *_: None, sleep=lambda s: None)
    assert got == {"s0_0": "REJECT"} and vq.load_pending(job)["s0_0"]["verdict"] == "REJECT"


def test_collect_flags_no_verdict_at_the_cap(tmp_path, monkeypatch):
    cfg, job = _late(tmp_path, monkeypatch, None)
    from app.studio import revisit
    planted = []; monkeypatch.setattr(revisit, "plant", lambda j, **kw: planted.append(kw))
    got = vq.collect(cfg, job, lambda *_: None, sleep=lambda s: None, now=lambda: time.time() + 2 * 3600)
    assert got == {"s0_0": "absent"} and any(p["failure_class"] == "qc_absent_final" for p in planted)


def test_rejected_clip_rewalks_without_the_rejected_rung(tmp_path, monkeypatch):
    cfg, job = _late(tmp_path, monkeypatch, "REJECT")
    conveyor._dir(job).mkdir(parents=True, exist_ok=True)
    (conveyor._dir(job) / "state.json").write_text(json.dumps({"s0_0": {"rung": "koda", "file": "x.mp4"}}), encoding="utf-8")
    calls = []
    def koda(c): calls.append("koda"); return None, "no"
    def stock(c): calls.append("stock"); return None, "no"
    def makers(c): calls.append("makers"); Path(c["out"]).write_bytes(b"\0" * 20000); return c["out"], "our own picture"
    monkeypatch.setattr(conveyor, "RUNGS", {"koda": koda, "stock": stock, "makers": makers})
    monkeypatch.setattr(conveyor, "slot_secs", lambda *a, **k: {"s0_0": 6.0})
    import app.studio.director as d
    monkeypatch.setattr(d, "provenance", lambda *a, **k: None)
    cfg.update(conveyor_rungs=["koda", "stock", "makers"], frame_check_on=False)
    monkeypatch.setattr(vq, "enforce_on", lambda c: True)
    monkeypatch.setattr(vq, "gate_beat", lambda *a, **k: ("allow", {}))
    v = {"id": "s0_0", "type": "motion", "prompt": "council chamber"}
    plan = {"sections": [{"id": "s0", "vo": "The council voted.", "visuals": [v]}]}
    n = conveyor.qc_come_back(cfg, job, plan, lambda *_: None, sleep=lambda s: None)
    st = json.loads((conveyor._dir(job) / "state.json").read_text(encoding="utf-8"))["s0_0"]
    assert n == 1 and calls == ["makers"] and st["rung"] == "makers" and st["qc_rewalk"] and st["qc_rejected_rung"] == "koda"


def test_query_drift():
    assert conveyor.query_drifted("smartphone notification banner dark", "Ad agencies pinned storyboards for the campaign on the wall")
    assert not conveyor.query_drifted("delivery van residential street", "Amazon's delivery partners hire the drivers")
    assert not conveyor.query_drifted("", "anything")


def test_koda_clip_is_used_as_delivered_no_gate_of_ours(tmp_path, monkeypatch):
    """Tariq 2026-12-22: stock is an abstract rung - her delivered clip is never re-judged (no spot-check, no frozen check)."""
    src = tmp_path / "k.mp4"; src.write_bytes(b"\0" * 20000)
    monkeypatch.setattr(sx, "ready", lambda *a, **k: (src, {"source": "Coverr", "licence": "Coverr License"}))
    monkeypatch.setattr(conveyor, "still_clip", lambda cfg, p: (_ for _ in ()).throw(AssertionError("no frozen check")))
    monkeypatch.setattr(conveyor, "check", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no vision check")))
    monkeypatch.setattr(sx, "may_modify", lambda lic: True)
    monkeypatch.setattr(conveyor, "adapt_clip", lambda src, secs, out, log=print: (out, "cropped"))
    c = {"cfg": {"koda_spot_check": True}, "job": tmp_path, "bid": "s0_0", "log": lambda *_: None, "tmp": tmp_path, "vo": "the council voted",
         "shot": "council chamber", "deadline": time.time() + 60, "out": tmp_path / "o.mp4", "secs": 6.0}
    out, why = conveyor._r_koda(c)
    assert out == c["out"] and "Koda clip" in why


def test_koda_failure_falls_to_next_rung(tmp_path, monkeypatch):
    src = tmp_path / "k.mp4"; src.write_bytes(b"\0" * 20000)
    monkeypatch.setattr(sx, "ready", lambda *a, **k: (src, {"source": "Coverr", "verdict": "REJECT", "reason": "watermark"}))
    c = {"cfg": {}, "job": tmp_path, "bid": "s0_0", "log": lambda *_: None, "tmp": tmp_path, "vo": "v", "shot": "s",
         "deadline": time.time() + 60, "out": tmp_path / "o.mp4", "secs": 6.0}
    out, why = conveyor._r_koda(c)
    assert out is None and "failure" in why