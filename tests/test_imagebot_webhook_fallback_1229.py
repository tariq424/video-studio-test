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
    monkeypatch.setattr(ib, "_post", lambda u, k, b: (sent.append(b), (200, '{"success":true}'))[1])
    monkeypatch.setattr(ib, "_named_people", lambda *a, **k: [])


def test_the_default_has_no_share_cap():
    assert config.DEFAULTS.get("imagebot_batch_max", "missing") is None


def test_uncapped_planning_batch_asks_for_every_made_beat(tmp_path):
    cfg, sent = {**_cfg(tmp_path), "imagebot_batch_max": None, "imagebot_batch_clips": 0}, []
    items = [{"id": f"b{i}", "shot": SHOT + f" view {i}", "clip": i % 4 != 0} for i in range(20)]   # b0, b4 ... specific
    ib.send_batch(cfg, tmp_path / "j1", items, lambda *_: None, post=lambda u, k, b: (sent.append(b), (200, "{}"))[1])
    ids = [i["filename"] for i in sent[0]["items"]]
    assert len(ids) == 15 and not {"b0", "b4", "b8", "b12", "b16"} & set(ids)   # all 15 made beats, not 8


def test_closed_port_falls_back_to_a_webhook_ask_for_that_beat(tmp_path, monkeypatch):
    sent, log = [], []
    _offline(monkeypatch, sent)
    cfg = _cfg(tmp_path); job = tmp_path / "jobs" / "20261229_1"; job.mkdir(parents=True)
    out, why = ib.make(cfg, job, "s3_4", SHOT, job / "w", log.append)
    assert out is None and "asked for it over the webhook" in why
    assert len(sent) == 1 and [i["filename"] for i in sent[0]["items"]] == ["s3_4"]
    assert sent[0]["subfolder"] == "studio_20261229_1"
    assert rung_guard.DECLINED.search(why)   # an ask in flight never closes the ImageBot door for the job
    out, why = ib.make(cfg, job, "s3_4", SHOT, job / "w", log.append)   # its turn again: never asked twice
    assert out is None and len(sent) == 1


def test_a_beat_outside_a_full_share_still_asks_on_its_own(tmp_path, monkeypatch):
    sent = []
    _offline(monkeypatch, sent)
    cfg = _cfg(tmp_path, imagebot_batch_max=1); job = tmp_path / "jobs" / "20261229_2"; job.mkdir(parents=True)
    ib.send_batch(cfg, job, [{"id": "b1", "shot": SHOT, "clip": True}], lambda *_: None)
    assert len(sent) == 1
    ib.make(cfg, job, "b7", SHOT + " from the bridge", job / "w", lambda *_: None)
    assert len(sent) == 2 and sent[1]["items"][0]["filename"] == "b7"


def test_a_refused_fallback_ask_is_just_not_here(tmp_path, monkeypatch):
    monkeypatch.setattr(ib, "alive", lambda *a, **k: (False, "offline"))
    monkeypatch.setattr(ib, "_post", lambda u, k, b: (503, "busy"))
    monkeypatch.setattr(ib, "_named_people", lambda *a, **k: [])
    cfg = _cfg(tmp_path); job = tmp_path / "jobs" / "20261229_3"; job.mkdir(parents=True)
    out, why = ib.make(cfg, job, "b2", SHOT, job / "w", lambda *_: None)
    assert out is None and why == "ImageBot batch picture is not here yet"
