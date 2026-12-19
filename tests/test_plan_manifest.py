"""Plan-first asset manifest, login preflight, splice-only assembly."""
import json

import pytest

from studio import plan_manifest as pm, video_qc as vq, conveyor


def _job(tmp_path):
    job = tmp_path / "j"
    (job / "build" / "conveyor" / "clips").mkdir(parents=True)
    (job / "src").mkdir(parents=True)
    (job / "src" / "meta.json").write_text("{}", encoding="utf-8")
    (job / "state.json").write_text("{}", encoding="utf-8")
    (job / "plan.json").write_text(json.dumps({"title": "T", "sections": [{"id": "s0", "vo": "hello", "visuals": [
        {"id": "s0_0", "type": "motion", "prompt": "p", "director_rung": "conveyor", "stock": "build/conveyor/clips/s0_0.mp4"}
    ]}]}), encoding="utf-8")
    clip = job / "build" / "conveyor" / "clips" / "s0_0.mp4"
    clip.write_bytes(b"mp4")
    (job / "build" / "conveyor" / "state.json").write_text(json.dumps({"s0_0": {"rung": "stock", "file": "build/conveyor/clips/s0_0.mp4"}}),
                                                               encoding="utf-8")
    return job


def test_preflight_disables_absent_qc(tmp_path, monkeypatch):
    job = _job(tmp_path)
    monkeypatch.setattr(vq, "probe_accounts", lambda cfg, log, prober=None, timeout_s=15: {
        "primary": {"ok": False, "reason": "signed out"}, "yahoo_shadow": {"ok": False, "reason": "D733 signed out"}})
    loud = []
    monkeypatch.setattr(vq, "_loud_disable", lambda *a, **k: loud.append(1))
    monkeypatch.setattr("studio.wangp.quick_available", lambda cfg: (True, "ok"))
    monkeypatch.setattr("studio.flow_batch.enabled", lambda cfg: (True, ""))
    pf = pm.preflight_services({"video_qc_mode": "enforce"}, job, print, mode="long")
    assert pf["done"] and pf["qc_disabled"]
    assert loud
    man = json.loads((job / "build" / "asset_manifest.json").read_text(encoding="utf-8"))
    assert man["preflight"]["done"]
    st = json.loads((job / "state.json").read_text(encoding="utf-8"))
    assert st.get("asset_manifest", {}).get("preflight_done")


def test_manifest_before_assemble_splice_only(tmp_path, monkeypatch):
    job = _job(tmp_path)
    plan = json.loads((job / "plan.json").read_text(encoding="utf-8"))
    cfg = {"video_qc_mode": "off", "music_on": False, "music_long": False, "flow_late_upgrade": False}
    vq.save_store(job, {"records": [{"bid": "s0_0", "verdict": "PASS", "account": "primary", "reason": "ok"}]})
    pm.finish_planning(cfg, job, plan, "seed1", lambda *_: None, save_plan=lambda p: (job / "plan.json").write_text(json.dumps(p), encoding="utf-8"))
    man = json.loads((job / "build" / "asset_manifest.json").read_text(encoding="utf-8"))
    assert man["complete"] and man["beats"][0]["qc_verdict"] == "OFF"
    assert man["beats"][0]["ready"]

    def bad_run(*a, **k):
        raise AssertionError("conveyor.run during assemble")

    monkeypatch.setattr(conveyor, "run", bad_run)

    with pm.splice_only_assembly():
        pm.gate_assemble(cfg, job, plan, lambda *_: None)
        with pytest.raises(RuntimeError, match="flow_upgrade during assemble"):
            conveyor.flow_upgrade(cfg, job, plan)


def test_gate_floors_unready_beat(tmp_path):
    job = tmp_path / "j"
    (job / "build" / "conveyor").mkdir(parents=True)
    (job / "state.json").write_text("{}", encoding="utf-8")
    plan = {"title": "T", "sections": [{"id": "s0", "vo": "x", "visuals": [{"id": "s0_0", "type": "motion", "prompt": "p"}]}]}
    (job / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    (job / "build" / "asset_manifest.json").write_text(json.dumps({
        "complete": False, "beats": [{"id": "s0_0", "ready": False, "rung": "", "qc_verdict": "SKIP"}], "assets": {}}), encoding="utf-8")
    pm.gate_assemble({"video_qc_mode": "off"}, job, plan, lambda *_: None,
                     save_plan=lambda p: (job / "plan.json").write_text(json.dumps(p), encoding="utf-8"))
    st = json.loads((job / "state.json").read_text(encoding="utf-8"))
    rq = st.get("revisit_queue") or []
    assert any(e.get("id") == "s0_0" and e.get("rung") == "card" for e in rq)
    man = json.loads((job / "build" / "asset_manifest.json").read_text(encoding="utf-8"))
    assert man["beats"][0]["rung"] == "card" and man["beats"][0]["ready"]