"""Owner 2026-12-29: "if port 9333 fails then fall back on webhook" and "lift the cap". With Grok Bot's debug port closed, a beat
that reaches the ImageBot rung without a batch picture asks for its own over the webhook (once), and the planning batch takes
every made beat instead of 8."""
from studio import config, imagebot_rung as ib, rung_guard

SHOT = "a container ship leaving a foggy harbour at dawn, cranes behind it"


def _cfg(tmp_path, **kw):
    (tmp_path / "key.txt").write_text("k-1\n", encoding="utf-8")
    (tmp_path / "url.txt").write_text("https://example.test/hook\n", encoding="utf-8")
    return {"imagebot_dir": str(tmp_path / "ib"), "imagebot_webhook_key_file": str(tmp_path / "key.txt"),
            "imagebot_webhook_url_file": str(tmp_path / "url.txt"), "imagebot_allow_in_tests": True, **kw}


def _offline(monkeypatch, sent):
    monkeypatch.setattr(ib, "alive", lambda *a, **k: (False, "ImageBot offline: Grok Bot is not answering on its debug port 9333"))
    from studio import imagebot_hook
    monkeypatch.setattr(imagebot_hook, "_post", lambda u, k, b: (sent.append(b), (200, '{"success":true}'))[1])
    monkeypatch.setattr(ib, "_named_people", lambda *a, **k: [])


def test_the_default_has_no_share_cap():
    assert config.DEFAULTS.get("imagebot_batch_max", "missing") is None


def test_uncapped_planning_batch_asks_for_every_beat(tmp_path):
    cfg, sent = {**_cfg(tmp_path), "imagebot_batch_max": None, "imagebot_batch_clips": 0}, []
    items = [{"id": f"b{i}", "shot": SHOT + f" view {i}", "clip": i % 4 != 0} for i in range(20)]
    ib.send_batch(cfg, tmp_path / "j1", items, lambda *_: None, post=lambda u, k, b: (sent.append(b), (200, "{}"))[1])
    assert len(sent) == 1 and len(sent[0]["items"]) == 20   # owner 12-29: one still per beat, no cap


def test_closed_port_never_asks_mid_walk(tmp_path, monkeypatch):
    """Superseded 12-29 (owner: "stop the one-call-per-beat requests made mid-walk"): a beat without a landed picture moves on."""
    sent, log = [], []
    _offline(monkeypatch, sent)
    cfg = _cfg(tmp_path); job = tmp_path / "jobs" / "20261229_1"; job.mkdir(parents=True)
    out, why = ib.make(cfg, job, "s3_4", SHOT, job / "w", log.append)
    assert out is None and why == "ImageBot batch picture is not here yet" and not sent
    assert rung_guard.DECLINED.search(why)   # a not-yet never closes the ImageBot door for the job
