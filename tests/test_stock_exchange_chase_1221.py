"""STOCK-FIRST (Tariq 2026-12-21): job 20261220_231331 asked Koda for 42 beats of stock; 12 came back not_found ~30 min before
the belt reached them and nothing more was asked - those beats fell to local animated stills. Now a not_found answer on a
running job becomes ONE follow-up ask for finished media (found or made, her choice; not a "generate" ask), the belt's Koda
step takes it (made media labelled AI ILLUSTRATION), the beat pends for it like any open Koda ask, and a Koda clip that fires
through the made chain's stock rung is recorded as Koda's (stock_exchange), not keyword stock. (File name holds
"stock_exchange" so conftest leaves send() real.)"""
import json
import time
from pathlib import Path

from studio import stock_exchange as sx, conveyor


def _setup(tmp_path, monkeypatch, status="running"):
    rp = tmp_path / "exch"; (rp / ".git").mkdir(parents=True); (rp / "stock_results").mkdir()
    jobs = tmp_path / "jobs"; job = jobs / "20261221_120000"; (job / "build").mkdir(parents=True)
    (job / "state.json").write_text(json.dumps({"status": status}), encoding="utf-8")
    (job / "plan.json").write_text(json.dumps({"sections": [{"id": "s1", "visuals": [
        {"id": f"s1_{i}", "prompt": f"senate chamber shot {i}", "director": {"vo": f"The Senate voted on line {i}."}} for i in range(4)]}]}),
        encoding="utf-8")
    reqs = {}
    for i in range(4):
        rid = f"{job.name}_s1_{i}"
        reqs[rid] = {"request_id": rid, "beat": f"s1_{i}", "kind": "explainer", "query": f"q{i}", "batch": "b1",
                     "target_path": str(job / "assets" / f"s1_{i}_stock.mp4")}
    reqs[f"{job.name}_short_b0"] = {"request_id": f"{job.name}_short_b0", "beat": "b0", "kind": "short", "query": "x", "batch": "b1"}
    (job / "build" / sx.LEDGER).write_text(json.dumps({"requests": reqs, "sent": {"at": time.time()}}), encoding="utf-8")
    def res(rid, st):
        (rp / "stock_results" / f"{rid}.json").write_text(json.dumps({"schema": sx.RESULT, "request_id": rid, "status": st}), encoding="utf-8")
    res(f"{job.name}_s1_0", "not_found"); res(f"{job.name}_s1_1", "delivered"); res(f"{job.name}_s1_2", "not_found")
    res(f"{job.name}_short_b0", "not_found")
    (job / "build" / "conveyor" / "clips").mkdir(parents=True); (job / "build" / "conveyor" / "clips" / "s1_2.mp4").write_bytes(b"x")
    class P: returncode, stdout, stderr = 0, "", ""
    monkeypatch.setattr(sx, "_git", lambda rp_, *a, **k: P())
    monkeypatch.setattr(sx, "_pull", lambda rp_, every=30: None)
    monkeypatch.setattr(sx, "repo", lambda cfg: rp)
    return rp, jobs, job


def test_not_found_on_a_running_job_asks_koda_for_finished_media(tmp_path, monkeypatch):
    rp, jobs, job = _setup(tmp_path, monkeypatch)
    logs = []
    n = sx.chase({"koda_generate_on": False}, jobs, log=logs.append)   # owner 12-19: generate asks off - this is a MEDIA ask
    assert n == 1   # s1_0 only: s1_1 delivered, s1_2 already locked on the belt, s1_3 unanswered, the Short is not chased
    led = sx._read(job)
    m = led["requests"][f"{job.name}_s1_0_media"]
    assert m["want"] == "video" and m["made_ok"] and not m.get("generate") and m["batch"] and m["chase_of"] == f"{job.name}_s1_0"
    assert "found or made" in m["ask"].lower() and "AI ILLUSTRATION" in m["ask"] and "Senate voted on line 0" in m["ask"]
    assert led["requests"][f"{job.name}_s1_0"]["chased"]
    sent = [r for f in (rp / "stock_requests").glob("*.json") for r in json.loads(f.read_text(encoding="utf-8"))["requests"]]
    assert [r["request_id"] for r in sent] == [f"{job.name}_s1_0_media"]
    assert any("asked her for finished media" in l for l in logs)
    assert sx.chase({}, jobs, log=logs.append) == 0   # asked once only


def test_chase_leaves_finished_jobs_and_can_be_switched_off(tmp_path, monkeypatch):
    rp, jobs, job = _setup(tmp_path, monkeypatch, status="done")
    assert sx.chase({}, jobs, log=lambda m: None) == 0
    (job / "state.json").write_text(json.dumps({"status": "running"}), encoding="utf-8")
    assert sx.chase({"koda_chase_not_found": False}, jobs, log=lambda m: None) == 0


def test_made_media_with_generated_licence_verifies(tmp_path):
    p = tmp_path / "s1_0_media.mp4"; p.write_bytes(b"\0" * 100)
    e = sx._media_entry(tmp_path, "s1_0", "a shot", "a line", of="r")
    e["target_path"] = str(p)
    import studio.media as media
    orig = media.ok; media.ok = lambda f: True
    try:
        ok, why = sx.verify(e, {"schema": sx.RESULT, "target_path": str(p), "licence": "generated"})
        assert ok, why
        assert not sx.verify(e, {"schema": sx.RESULT, "target_path": str(p), "licence": "CC BY-NC"})[0]   # never non-commercial
    finally:
        media.ok = orig


def _c(tmp_path):
    return {"cfg": {}, "job": tmp_path, "bid": "s1_0", "log": lambda *a: None, "tmp": tmp_path, "out": tmp_path / "out.mp4",
            "secs": 5.0, "vo": "v", "shot": "s", "deadline": time.time() + 60}


def test_koda_rung_takes_followup_media_and_labels_made(tmp_path, monkeypatch):
    src = tmp_path / "m.mp4"; src.write_bytes(b"\0" * 100)
    monkeypatch.setattr(sx, "ready", lambda *a, **k: None)
    monkeypatch.setattr(sx, "ready_media", lambda *a, **k: (src, {"licence": "generated", "source": "Koda"}))
    monkeypatch.setattr(conveyor, "children_of", lambda job, bid: [])
    monkeypatch.setattr(conveyor, "still_clip", lambda cfg, p: None)
    monkeypatch.setattr(conveyor, "adapt_clip", lambda s, secs, out, log: (out, "fitted"))
    c = _c(tmp_path)
    out, why = conveyor._r_koda(c)
    assert out and "Koda made media" in why and c["ai"] and c["onscreen_label"] == "AI ILLUSTRATION"
    assert c["prov"]["provider"] == "koda:made" and c["credit"] == ""


def test_koda_clip_through_stock_rung_is_marked_koda(tmp_path, monkeypatch):
    monkeypatch.setattr(conveyor, "_r_koda", lambda c: (c["out"], "Koda clip (Coverr)"))
    c = _c(tmp_path)
    out, why = conveyor._r_stock(c)
    assert out and c["via_koda"] is True


def test_open_followup_media_ask_pends_the_beat(monkeypatch, tmp_path):
    seen = []
    def pending(cfg, job, kind, bid, suffix="", now=None):
        seen.append(suffix); return 120.0 if suffix == "_media" else None
    monkeypatch.setattr(sx, "pending", pending)
    assert conveyor._pend({}, tmp_path, "s1_0", "stock") == 120.0 and seen == ["_media"]
    seen.clear()
    assert conveyor._pend({}, tmp_path, "s1_0", "koda") == 120.0 and seen == ["", "_media"]
    assert conveyor._pend({}, tmp_path, "s1_0", "makers") is None
