"""Plan-first asset manifest, login preflight, splice-only assembly."""
import json
import time

import pytest

from studio import plan_manifest as pm, video_qc as vq, conveyor, music, stock_exchange as sx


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
    _real_loud = vq._loud_disable

    def _loud_wrap(*a, **k):
        loud.append(1)
        return _real_loud(*a, **k)

    monkeypatch.setattr(vq, "_loud_disable", _loud_wrap)
    monkeypatch.setattr("studio.wangp.quick_available", lambda cfg: (True, "ok"))
    monkeypatch.setattr("studio.flow_batch.enabled", lambda cfg: (True, ""))
    pf = pm.preflight_services({"video_qc_mode": "enforce"}, job, print, mode="long")
    assert pf["done"] and pf["qc_disabled"]
    assert loud
    man = json.loads((job / "build" / "asset_manifest.json").read_text(encoding="utf-8"))
    assert man["preflight"]["done"]
    st = json.loads((job / "state.json").read_text(encoding="utf-8"))
    assert st.get("asset_manifest", {}).get("preflight_done")
    rq = st.get("revisit_queue") or []
    assert any(e.get("class") == "service_absent" and e.get("rung") == "video_qc" for e in rq)


def test_probe_account_from_newest_qc_results(tmp_path, monkeypatch):
    ex = tmp_path / "ex"
    (ex / ".git").mkdir(parents=True)
    rs = ex / "stock_results"
    rs.mkdir()
    ok = {"schema": vq.RESULT, "status": "delivered", "verdict": "PASS", "reason": "ok"}
    bad = {"schema": vq.RESULT, "status": "error", "error": "D733 UIA gate signed out"}
    old_p = rs / "qc_old_primary.json"
    new_p = rs / "qc_20261219_004047_s0_2_primary.json"
    sh = rs / "qc_20261219_004047_s0_2_yahoo_shadow.json"
    old_p.write_text(json.dumps(ok), encoding="utf-8")
    new_p.write_text(json.dumps(bad), encoding="utf-8")
    sh.write_text(json.dumps(ok), encoding="utf-8")
    import os
    t = time.time()
    os.utime(old_p, (t - 100, t - 100))
    os.utime(new_p, (t - 10, t - 10))
    os.utime(sh, (t, t))
    cfg = {"claude_exchange": str(ex), "video_qc_accounts": ["primary", "yahoo_shadow"]}
    monkeypatch.setattr(sx, "repo", lambda c: ex)
    p_ok, p_why = vq.probe_account(cfg, "primary")
    s_ok, _ = vq.probe_account(cfg, "yahoo_shadow")
    assert p_ok is False and "D733" in p_why
    assert s_ok is True
    probes = vq.probe_accounts(cfg)
    assert probes["primary"]["ok"] is False and probes["yahoo_shadow"]["ok"] is True
    job2 = _job(tmp_path / "probe_pf")
    monkeypatch.setattr("studio.wangp.installed", lambda c: True)
    monkeypatch.setattr("studio.wangp.quick_available", lambda c, log=print: (True, "ok"))
    monkeypatch.setattr("studio.flow_batch.enabled", lambda c: (True, ""))
    pf = pm.preflight_services({**cfg, "video_qc_mode": "enforce", "wangp_on_demand": True}, job2, print, mode="long")
    assert "qc_disabled" not in pf


def test_preflight_wangp_installed_not_running_not_disabled(tmp_path, monkeypatch):
    job = _job(tmp_path)
    monkeypatch.setattr(vq, "probe_accounts", lambda *a, **k: {"primary": {"ok": True, "reason": "ok"}})
    monkeypatch.setattr("studio.wangp.installed", lambda cfg: True)
    monkeypatch.setattr("studio.wangp.quick_available", lambda cfg, log=print: (False, "WanGP not reachable"))
    monkeypatch.setattr("studio.wangp.is_down", lambda: False)
    monkeypatch.setattr("studio.flow_batch.enabled", lambda cfg: (True, ""))
    pf = pm.preflight_services({"video_qc_mode": "off", "wangp_on_demand": True}, job, print, mode="long")
    assert pf["services"]["wangp"]["ok"] is True
    assert "wangp" not in pf["disabled_rungs"]


def test_manifest_before_assemble_splice_only(tmp_path, monkeypatch):
    job = _job(tmp_path)
    plan = json.loads((job / "plan.json").read_text(encoding="utf-8"))
    cfg = {"video_qc_mode": "enforce", "music_on": False, "music_long": False, "flow_late_upgrade": False}
    vq.save_store(job, {"records": [{"bid": "s0_0", "verdict": "PASS", "account": "primary", "reason": "ok"}]})
    pm.finish_planning(cfg, job, plan, "seed1", lambda *_: None, save_plan=lambda p: (job / "plan.json").write_text(json.dumps(p), encoding="utf-8"))
    man = json.loads((job / "build" / "asset_manifest.json").read_text(encoding="utf-8"))
    assert man["complete"] and man["beats"][0]["qc_verdict"] == "PASS"
    assert man["beats"][0]["qc_account"] == "primary"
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


def test_mix_splice_only_skips_koda_and_choose(tmp_path, monkeypatch):
    mp4 = tmp_path / "out.mp4"
    mp4.write_bytes(b"x")
    hits = []
    monkeypatch.setattr(music, "from_koda", lambda *a, **k: hits.append("koda") or (None, None, None, None))
    monkeypatch.setattr(music, "choose", lambda *a, **k: hits.append("choose") or None)
    monkeypatch.setattr(music.media, "dur", lambda p: 6.0)
    with pm.splice_only_assembly():
        assert music.mix(mp4, {"music_on": True}, print, planned=None) is False
    assert hits == []