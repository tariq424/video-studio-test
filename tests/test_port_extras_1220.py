"""PORT-RUNG-YIELD-EXTRAS-20261220 (Tariq): Flow batch watchdog for a silent driver, the provenance API (+ UI panel), and the
QC liveness preflight from the PC-helper heartbeat (no ChatGPT login probe, QC never turned off)."""
import json
import sys
import time
from pathlib import Path

from app.studio import flow_batch as fb, plan_manifest as pm


def test_flow_watchdog_kills_a_silent_driver(tmp_path, monkeypatch):
    drv = tmp_path / "silent_driver.py"; drv.write_text("import time\ntime.sleep(120)\n", encoding="utf-8")
    monkeypatch.setattr(fb, "DRIVER", drv)
    wd = tmp_path / "wd"; wd.mkdir()
    lines = []
    cfg = {"flow_batch_python": sys.executable, "flow_batch_wait_min": -19.98}   # deadline (wait + 20) min = 1.2 s
    t0 = time.time()
    got, code = fb._one(cfg, tmp_path / "job", [{"id": "b1", "prompt": "x"}], lines.append, lambda: False,
                        "asset_bible", wd, None, 1, 0)
    assert time.time() - t0 < 60, "the silent driver was not stopped"
    assert got == {} and any("driver silent" in l for l in lines)


class _Job:
    def __init__(self, d, state): self.dir = d; self.state = state


def test_provenance_api(tmp_path, monkeypatch):
    import server
    job = tmp_path / "j"; b = job / "build"; b.mkdir(parents=True)
    (b / "provenance_trace.json").write_text(json.dumps({"b1": {"rung": "stock", "provider": "Pexels", "licence": "Pexels License",
                                                                "page": "https://www.pexels.com/video/1/"}}), encoding="utf-8")
    (b / "rung_yield.json").write_text(json.dumps({"stock": {"attempts": 3, "fired": 1, "yield_pct": 33.3}}), encoding="utf-8")
    (b / "asset_manifest.json").write_text(json.dumps({"preflight": {"qc_alive": {"ok": False, "reason": "heartbeat 40 min old"}}}),
                                           encoding="utf-8")
    monkeypatch.setattr(server.studio, "job", lambda jid: _Job(job, {"stall_warning": {"reason": "STALL WARNING: x"}}))
    d = server.app.test_client().get("/api/jobs/x/provenance").get_json()
    b1 = d["beats"][0]
    assert {k: b1[k] for k in ("id", "rung", "provider", "licence", "page")} == {"id": "b1", "rung": "stock", "provider": "Pexels",
                                                                                "licence": "Pexels License", "page": "https://www.pexels.com/video/1/"}
    assert "prompt" in b1 and "prompt_by" in b1   # 2026-12-20: the prompt / stock query per beat in the job report
    assert d["yield_"]["stock"]["fired"] == 1 and d["qc_alive"]["ok"] is False
    assert d["stall_warning"]["reason"].startswith("STALL WARNING") and "on" in d["source"]


def test_ui_has_provenance_panel():
    html = Path(__file__).resolve().parents[1].joinpath("app", "static", "index.html").read_text(encoding="utf-8")
    assert 'data-testid="provenance"' in html and "/api/jobs/${sel}/provenance" in html


def _preflight(tmp_path, monkeypatch, alive):
    from app.studio import stock_exchange as sx, revisit, wangp, flow_batch
    monkeypatch.setattr(sx, "helper_state", lambda cfg: (alive, "heartbeat 1 min old" if alive else "heartbeat 40 min old and no job running"))
    planted = []; monkeypatch.setattr(revisit, "plant", lambda job, **kw: planted.append(kw))
    monkeypatch.setattr(wangp, "installed", lambda cfg: True)
    monkeypatch.setattr(wangp, "is_down", lambda: False)
    monkeypatch.setattr(wangp, "quick_available", lambda cfg: (True, "ok"))
    monkeypatch.setattr(flow_batch, "enabled", lambda cfg: (True, ""))
    from app.studio import video_qc as vq
    monkeypatch.setattr(vq, "probe_accounts", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no ChatGPT login probe")))
    job = tmp_path / "j"; (job / "build").mkdir(parents=True)
    lines = []
    pf = pm.preflight_services({"video_qc_mode": "enforce"}, job, lines.append)
    return pf, planted, lines


def test_qc_liveness_preflight_offline_flags_not_disables(tmp_path, monkeypatch):
    pf, planted, lines = _preflight(tmp_path, monkeypatch, False)
    assert pf["qc_alive"]["ok"] is False and any("QC OFFLINE at preflight" in l for l in lines)
    assert any(p.get("failure_class") == "qc_offline" for p in planted)
    assert "koda_qc" not in pf.get("disabled_rungs", [])


def test_qc_liveness_preflight_alive(tmp_path, monkeypatch):
    pf, planted, lines = _preflight(tmp_path, monkeypatch, True)
    assert pf["qc_alive"]["ok"] is True and not any(p.get("failure_class") == "qc_offline" for p in planted)
