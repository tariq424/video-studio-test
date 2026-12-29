"""ImageBot over Grok Bot's webhook (owner 2026-12-26): Grok Bot 1.15 will not start with its debug port, so the CLI route is
dead. One webhook batch per job asks for every open beat's picture; pictures land in F:\\ImageBot\\studio_<job>\\<bid>.jpg and
are used whenever their beat comes round - nothing waits, and a refused or dead webhook costs the job nothing."""
import os
import time
from pathlib import Path

from studio import animated_still, imagebot_rung as ib, rung_guard
from PIL import Image


def _cfg(tmp_path, key="k-123", url="https://example.test/hook"):
    (tmp_path / "key.txt").write_text(key + "\n", encoding="utf-8")
    (tmp_path / "url.txt").write_text(url + "\n", encoding="utf-8")
    return {"imagebot_dir": str(tmp_path / "ib"), "imagebot_webhook_key_file": str(tmp_path / "key.txt"),
            "imagebot_webhook_url_file": str(tmp_path / "url.txt")}


def _pic(p):
    p.parent.mkdir(parents=True, exist_ok=True)
    import random
    im = Image.new("RGB", (640, 360))
    im.putdata([(random.randrange(256), random.randrange(256), random.randrange(256)) for _ in range(640 * 360)])
    im.save(p, quality=90)
    old = time.time() - 10; os.utime(p, (old, old))
    return p


SHOT = "a container ship leaving a foggy harbour at dawn, cranes behind it"


def test_one_call_asks_for_every_beat_with_the_key(tmp_path):
    cfg, sent, log = _cfg(tmp_path), [], []
    job = tmp_path / "jobs" / "20261226_1"
    items = [{"id": "s1_1", "shot": SHOT}, {"id": "s1_2", "shot": SHOT + " at night"}, {"id": "s1_3", "shot": "a beat"}]
    n = ib.send_batch(cfg, job, items, log.append, post=lambda u, k, b: (sent.append((u, k, b)), (200, '{"success":true}'))[1])
    assert n == 2 and len(sent) == 1   # one call; the placeholder beat is not sent
    url, key, body = sent[0]
    assert url == "https://example.test/hook" and key == "k-123"
    assert [i["filename"] for i in body["items"]] == ["s1_1", "s1_2"]
    assert body["subfolder"] == "studio_20261226_1" and all(i["aspect_ratio"] == "16:9" for i in body["items"])
    assert any("asked for 2 still(s) and 0 clip(s) in one call" in l for l in log)


def test_key_file_may_hold_bearer_prefix_and_the_url_line(tmp_path):
    cfg = _cfg(tmp_path, key="https://example.test/hook\nAuthorization: Bearer abc")
    assert ib.webhook(cfg) == ("https://example.test/hook", "abc")


def test_refused_webhook_costs_nothing(tmp_path):
    log = []
    n = ib.send_batch(_cfg(tmp_path), tmp_path / "j", [{"id": "b1", "shot": SHOT}], log.append,
                      post=lambda u, k, b: (401, "Missing Authorization header"))
    assert n == 0 and any("refused or did not answer (401" in l for l in log)
    n = ib.send_batch(_cfg(tmp_path), tmp_path / "j", [{"id": "b1", "shot": SHOT}], log.append,
                      post=lambda u, k, b: (_ for _ in ()).throw(OSError("down")))
    assert n == 0


def test_no_webhook_set_up_sends_nothing(tmp_path):
    log, cfg = [], {"imagebot_webhook_key_file": str(tmp_path / "none"), "imagebot_webhook_url_file": str(tmp_path / "none")}
    assert ib.send_batch(cfg, tmp_path / "j", [{"id": "b1", "shot": SHOT}], log.append, post=lambda *a: (200, "")) == 0
    assert any("not sent" in l for l in log)


def test_tests_never_reach_the_real_webhook(tmp_path, monkeypatch):
    from studio import imagebot_hook
    monkeypatch.setattr(imagebot_hook, "_post", lambda *a: (_ for _ in ()).throw(AssertionError("real webhook called")))
    assert ib.send_batch(_cfg(tmp_path), tmp_path / "j", [{"id": "b1", "shot": SHOT}], lambda *_: None) == 0


def test_landed_picture_is_found_by_the_camera_move_rung(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    job = tmp_path / "jobs" / "20261226_2"; job.mkdir(parents=True)
    monkeypatch.setattr(ib, "OUT_DIR", str(tmp_path / "ib"))   # find_landed_image may be called without cfg
    assert animated_still.find_landed_image(job, "s2_1", cfg) == (None, None)
    _pic(ib.batch_dir(cfg, job) / "s2_1.jpg")
    pic, src = animated_still.find_landed_image(job, "s2_1", cfg)
    assert src == "imagebot" and pic.name == "s2_1.jpg"


def test_picture_still_being_written_is_not_taken(tmp_path):
    cfg = _cfg(tmp_path); job = tmp_path / "j"
    p = _pic(ib.batch_dir(cfg, job) / "b1.jpg")
    os.utime(p, None)   # written this instant
    assert ib.batch_picture(cfg, job, "b1") is None


def test_rung_uses_batch_picture_and_skips_when_not_here(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path); job = tmp_path / "jobs" / "20261226_3"; job.mkdir(parents=True)
    monkeypatch.setattr(ib, "alive", lambda *a, **k: (False, "ImageBot offline: Grok Bot is not answering on its debug port 9333"))
    out, why = ib.make(cfg, job, "b1", SHOT, job / "w1", lambda *_: None)
    assert out is None and why == "ImageBot batch picture is not here yet"
    assert rung_guard.DECLINED.search(why)   # a not-yet never switches ImageBot off for the job
    _pic(ib.batch_dir(cfg, job) / "b1.jpg")
    from studio import grok_rung
    monkeypatch.setattr(grok_rung, "_finish", lambda cfg, src, dst, *a, **k: (Path(dst).write_bytes(Path(src).read_bytes() * 2), True)[1])
    out, why = ib.make(cfg, job, "b1", SHOT, job / "w1", lambda *_: None)
    assert out and out.name == ib.FIT and why == "ImageBot picture"


def test_batch_status_counts_landed_and_asked(tmp_path):
    cfg = _cfg(tmp_path); job = tmp_path / "jobs" / "slow"; log = []
    ib.send_batch(cfg, job, [{"id": "b1", "shot": SHOT}], log.append, post=lambda *a: (200, "{}"))
    assert ib.batch_status(cfg, job) == (0, 1)   # owner 12-29: nothing waits; the job report gives the counts
    _pic(ib.batch_dir(cfg, job) / "b1.jpg")
    assert ib.batch_status(cfg, job) == (1, 1)


def test_made_beats_also_get_a_few_clips(tmp_path):
    cfg, sent = {**_cfg(tmp_path), "imagebot_batch_clips": 1}, []
    items = [{"id": "b1", "shot": SHOT, "clip": True}, {"id": "b2", "shot": SHOT + " later", "clip": True},
             {"id": "b3", "shot": SHOT + " again", "clip": True, "people": ["named person"]}]
    log = []   # owner 12-29: the clips are their own call, after the stock search
    ib.send_batch(cfg, tmp_path / "j", items, log.append, post=lambda u, k, b: (sent.append(b), (200, "{}"))[1], phase="clips")
    clips = sent[0]["items"]
    assert [i["filename"] for i in clips] == ["b1_clip"] and clips[0]["duration"] == 6   # capped; never for a named person
    assert any("0 still(s) and 1 clip(s)" in l for l in log)


def test_landed_clip_wins_over_the_still(tmp_path, monkeypatch):
    from studio import conveyor, grok_rung
    cfg = _cfg(tmp_path); job = tmp_path / "jobs" / "20261226_4"; job.mkdir(parents=True)
    d = ib.batch_dir(cfg, job); d.mkdir(parents=True)
    clip = d / "b1_clip.mp4"; clip.write_bytes(b"\0" * 50000); old = time.time() - 10; os.utime(clip, (old, old))
    _pic(d / "b1.jpg")
    out, why = conveyor._r_animated_still({"cfg": cfg, "job": job, "bid": "b1", "log": lambda *_: None})
    assert out is None and rung_guard.DECLINED.search(why)   # the still rung steps aside, never switched off for it
    monkeypatch.setattr(grok_rung, "_finish", lambda cfg, src, dst, *a, **k: (Path(dst).write_bytes(Path(src).read_bytes()), True)[1])
    p = ib.ready_clip(job, "b1", cfg)
    assert p == ib.clip_path(job, "b1") and p.stat().st_size == 50000


def test_planning_batch_then_conveyor_never_asks_twice(tmp_path):
    cfg, sent, log = _cfg(tmp_path), [], []
    job = tmp_path / "jobs" / "twice"
    post = lambda u, k, b: (sent.append(b), (200, "{}"))[1]
    ib.send_batch(cfg, job, [{"id": "b1", "shot": SHOT}], log.append, post=post)
    ib.send_batch(cfg, job, [{"id": "b1", "shot": SHOT}, {"id": "b2", "shot": SHOT + " b"}], log.append, post=post)
    assert [[i["filename"] for i in b["items"]] for b in sent] == [["b1"]]   # owner 12-29: one stills call per output
    assert any("already asked for" in l for l in log)


def test_empty_list_is_logged(tmp_path):
    log = []
    assert ib.send_batch(_cfg(tmp_path), tmp_path / "j", [], log.append, post=lambda *a: (200, "")) == 0
    assert log == ["ImageBot webhook: no long beats to ask stills for"]


def test_pool_items_skip_source_beats_and_flag_made_clips():
    from studio import conveyor
    vo = "The ship sails out of the harbour as the cranes swing the boxes aboard."   # owner 12-29: a clip needs motion
    from studio import rung_walk
    assert rung_walk.motion_needed(vo)
    items = [("s1", vo, "a harbour"), ("s2", vo, "a crane"), ("s3", vo, "court"), ("s4", "It was a quiet idea.", "an office")]
    pool = {"s1": {"look": "made", "shot": "a foggy harbour at dawn"}, "s2": {"look": "specific", "subject": "the Gantry crane", "shot": "a crane"},
            "s4": {"look": "made", "shot": "an office"}}
    out = conveyor._imagebot_items(items, pool, src={"s3"})
    assert [(o["id"], o["shot"], o["clip"]) for o in out] == [("s1", "a foggy harbour at dawn", True), ("s2", "a crane", False),
                                                              ("s4", "an office", False)]


def test_no_share_cap_one_still_per_beat(tmp_path):
    cfg, sent, log = {**_cfg(tmp_path), "imagebot_batch_clips": 0}, [], []   # owner 12-29: stills unlimited, one per beat
    items = [{"id": f"b{i}", "shot": SHOT + f" view {i}", "clip": i % 4 != 0} for i in range(12)] + [{"id": "b1", "shot": SHOT}]
    ib.send_batch(cfg, tmp_path / "j", items, log.append, post=lambda u, k, b: (sent.append(b), (200, "{}"))[1])
    ids = [i["filename"] for i in sent[0]["items"]]
    assert sorted(set(ids)) == sorted(f"b{i}" for i in range(12)) and len(ids) == 12


def test_late_imagebot_picture_upgrades_a_beat_that_fell_to_a_weak_rung(tmp_path, monkeypatch):
    """Owner 12-26: "just go down to other loops and revisit. eventually you will hit paydirt" - a beat that locked a card or a
    stylized picture before its ImageBot picture landed is revisited at the end of planning and takes it."""
    from studio import conveyor, plan_manifest
    import json as _j
    cfg = _cfg(tmp_path); job = tmp_path / "jobs" / "20261226_9"; (job / "build" / "conveyor").mkdir(parents=True)
    plan = {"sections": [{"id": "s1", "visuals": [{"id": "b1"}, {"id": "b2"}]}]}
    (job / "build" / "conveyor" / "state.json").write_text(_j.dumps({"b1": {"rung": "card"}, "b2": {"rung": "card"}}), encoding="utf-8")
    _pic(ib.batch_dir(cfg, job) / "b1.jpg")   # landed late for b1 only
    seen = []
    monkeypatch.setattr(plan_manifest, "assemble_only", lambda: False)
    monkeypatch.setattr(conveyor, "slot_secs", lambda *a, **k: {})
    from studio import story_facts
    monkeypatch.setattr(story_facts, "with_facts", lambda c, *a: c)
    def beat(c, job, plan, s, v, secs, row, idx, prev, log, stop, **kw):
        seen.append((v["id"], c["conveyor_rungs"])); return {"rung": "animated_still", "file": "x"}
    monkeypatch.setattr(conveyor, "beat", beat)
    log = []
    assert conveyor.flow_upgrade(cfg, job, plan, log.append) == 1
    assert seen == [("b1", ["animated_still"])]
    st = _j.loads((job / "build" / "conveyor" / "state.json").read_text(encoding="utf-8"))
    assert st["b1"]["upgraded_from"] == "card" and st["b2"]["rung"] == "card"
