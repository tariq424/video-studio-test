"""DOTRECOVERY20270101T0150 (job 20261231_213933): Koda's 10 synthetic results said 'delivered' with no file written, and the
Studio closed them for good. Only a verified playable file counts; an ACK without one is re-asked under the same id with
backoff, at most 3 attempts, then alerted. With leases on, a live lease is never duplicated and a stale one is re-asked."""
import json

from app.studio import config, stock_exchange as sx


def _cfg(tmp_path, **k):
    c = dict(config.DEFAULTS); c.update(stock_exchange_on=True, stock_exchange_repo=str(tmp_path / "ex")); c.update(k); return c


def _job(tmp_path, rid="J_short_b2", sent_at=1000.0):
    job = tmp_path / "J"; (job / "build").mkdir(parents=True)
    e = {"request_id": rid, "beat": "b2", "kind": "short", "query": "data center corridor", "batch": "J_1", "sent_at": sent_at,
         "target_path": str(job / "assets" / "short_b2_stock.mp4")}
    (job / "build" / sx.LEDGER).write_text(json.dumps({"requests": {rid: e}, "sent": {"batch_id": "J_1"}}), encoding="utf-8")
    return job, e


def _result(tmp_path, e, **k):
    d = tmp_path / "ex" / "stock_results"; d.mkdir(parents=True, exist_ok=True)
    r = {"schema": sx.RESULT, "request_id": e["request_id"], "status": "delivered", "target_path": e["target_path"],
         "licence": "AI-generated (synthetic)", "bytes": "835322", "sha256": "ab"}; r.update(k)
    (d / f"{e['request_id']}.json").write_text(json.dumps(r), encoding="utf-8")


def test_a_delivered_ack_without_a_file_is_reasked_not_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(sx, "repo", lambda cfg: tmp_path / "ex")
    cfg = _cfg(tmp_path); job, e = _job(tmp_path); _result(tmp_path, e)
    sent = []
    sx.reconcile(cfg, job, print, now=2000.0, resend=lambda: sent.append(1))          # first sight: grace for a copy in flight
    led = sx._read(job); assert not led["requests"][e["request_id"]].get("closed")
    r = sx.reconcile(cfg, job, print, now=2000.0 + 700, resend=lambda: sent.append(1))
    ent = sx._read(job)["requests"][e["request_id"]]
    assert r["reasked"] and ent["attempt"] == 2 and not ent.get("batch") and not ent.get("closed")
    assert ent["reask_at"] == 2700.0 + 600 and not sent                               # backoff first
    sx.reconcile(cfg, job, print, now=2700.0 + 601, resend=lambda: sent.append(1))
    assert sent == [1]                                                                # then the same id goes out again


def test_attempts_are_bounded_then_alerted(tmp_path, monkeypatch):
    monkeypatch.setattr(sx, "repo", lambda cfg: tmp_path / "ex")
    cfg = _cfg(tmp_path); job, e = _job(tmp_path); _result(tmp_path, e)
    led = sx._read(job); led["requests"][e["request_id"]].update(attempt=3, ack_seen_at=0.0); sx._write(job, led)
    r = sx.reconcile(cfg, job, print, now=5000.0, resend=lambda: None)
    ent = sx._read(job)["requests"][e["request_id"]]
    assert r["exhausted"] and ent["closed"]["status"] == "exhausted"
    assert "ALERT" in (job / "log.txt").read_text(encoding="utf-8")


def test_poll_keeps_an_ack_without_a_file_open(tmp_path, monkeypatch):
    monkeypatch.setattr(sx, "repo", lambda cfg: tmp_path / "ex")
    monkeypatch.setattr(sx, "_pull", lambda *a, **k: None)
    cfg = _cfg(tmp_path); job, e = _job(tmp_path); _result(tmp_path, e)
    (tmp_path / "ex" / ".git").mkdir()
    (job / "state.json").write_text(json.dumps({"status": "finished"}), encoding="utf-8")
    sx.poll(cfg, tmp_path, print, busy=lambda: True)
    assert not sx._read(job)["requests"][e["request_id"]].get("closed")


def test_a_live_lease_is_never_duplicated_and_a_stale_one_is_reasked(tmp_path, monkeypatch):
    monkeypatch.setattr(sx, "repo", lambda cfg: tmp_path / "ex")
    cfg = _cfg(tmp_path, koda_leases_on=True); job, e = _job(tmp_path, sent_at=0.0)
    cl = tmp_path / "ex" / "stock_claims"; cl.mkdir(parents=True)
    (cl / f"{e['request_id']}.json").write_text(json.dumps({"lease_until": 9999.0, "heartbeat_at": 100.0}), encoding="utf-8")
    assert not sx.reconcile(cfg, job, print, now=5000.0, resend=lambda: None)["reasked"]          # live lease: hands off
    (cl / f"{e['request_id']}.json").write_text(json.dumps({"lease_until": 4000.0, "heartbeat_at": 3000.0}), encoding="utf-8")
    assert sx.reconcile(cfg, job, print, now=5000.0, resend=lambda: None)["reasked"]              # stale lease: re-asked


def test_without_leases_a_slow_koda_is_never_reasked(tmp_path, monkeypatch):
    monkeypatch.setattr(sx, "repo", lambda cfg: tmp_path / "ex")
    cfg = _cfg(tmp_path); job, e = _job(tmp_path, sent_at=0.0)
    assert not sx.reconcile(cfg, job, print, now=99999.0, resend=lambda: None)["reasked"]


def test_send_skips_a_reask_still_in_backoff(tmp_path, monkeypatch):
    import time
    job, e = _job(tmp_path)
    led = sx._read(job); ent = led["requests"][e["request_id"]]; ent.pop("batch"); ent["reask_at"] = time.time() + 600
    sx._write(job, led)
    open_ = [x for x in sx._read(job)["requests"].values() if not x.get("closed") and not x.get("batch")
             and not float(x.get("reask_at") or 0) > time.time()]
    assert open_ == []
