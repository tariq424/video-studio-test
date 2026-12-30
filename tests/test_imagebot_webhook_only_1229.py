"""Owner 2026-12-29: the Grok Bot webhook is the only route to Grok. grok.com routes off, no port 9333 probe, two calls per
output (stills, then clips), a job-wide clip cap kept on disk, the output's real shape, no retry after a failed POST,
Shorts batched and their clips picked up."""
import json
import os
import time
from pathlib import Path

import pytest

from app.studio import config, director, imagebot_hook, imagebot_rung as ib, precheck

SHOT = "A container ship leaves a grey harbour at dawn, cranes swinging over stacked steel boxes"


def _cfg(tmp_path, **k):
    c = dict(config.DEFAULTS, imagebot_dir=str(tmp_path / "ib"), imagebot_allow_in_tests=True)
    c.update(k)
    return c


def _poster(sent, code=200):
    def post(url, key, body):
        sent.append(json.loads(json.dumps(body)))
        return code, "{}"
    return post


def _items(n, clip=True, prefix="s"):
    return [{"id": f"{prefix}{i}", "shot": SHOT + f" {i}", "clip": clip} for i in range(n)]


def test_old_grok_routes_are_off_by_default():
    d = config.DEFAULTS
    assert d["grok_rung_on"] is False and d["grok_video_on"] is False
    assert d["imagebot_video_on"] is False and d["imagebot_port_on"] is False and d["imagebot_seed_on"] is False
    assert "grok" not in [r for r, *_ in precheck._sites(dict(d))]   # no grok.com profile, no sign-in ask


def test_no_port_9333_probe(monkeypatch):
    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("probed 9333")))
    up, why = ib.alive(dict(config.DEFAULTS, imagebot_probe_in_tests=True))
    assert up is False and "webhook" in why


def test_still_has_no_duration_and_nothing_has_a_resolution(tmp_path):
    sent = []
    cfg = _cfg(tmp_path)
    ib.send_batch(cfg, tmp_path / "j", _items(2), lambda *_: None, post=_poster(sent), phase="stills")
    ib.send_batch(cfg, tmp_path / "j", _items(2), lambda *_: None, post=_poster(sent), phase="clips")
    stills, clips = sent[0]["items"], sent[1]["items"]
    assert all("duration" not in it and "type" not in it for it in stills)
    assert all(it["type"] == "video" and it["duration"] == 6 and it["filename"].endswith("_clip") for it in clips)
    for it in stills + clips:
        assert not {"resolution", "width", "height", "size"} & set(it)
    assert sent[0]["subfolder"] == "studio_j"


def test_vertical_output_says_9_16_in_field_and_prompt(tmp_path):
    sent = []
    ib.send_batch(_cfg(tmp_path), tmp_path / "j", _items(1), lambda *_: None, post=_poster(sent), phase="stills",
                  output="short", vertical=True)
    it = sent[0]["items"][0]
    assert it["aspect_ratio"] == "9:16" and "9:16" in it["prompt"] and "16:9" not in it["prompt"]


def test_clip_cap_is_per_job_across_calls_and_resumes(tmp_path):
    cfg, job, sent = _cfg(tmp_path, imagebot_batch_clips=3), tmp_path / "j", []
    ib.send_batch(cfg, job, _items(2, prefix="s"), lambda *_: None, post=_poster(sent), phase="clips", output="long")
    ib.send_batch(cfg, job, _items(4, prefix="b"), lambda *_: None, post=_poster(sent), phase="clips", output="short",
                  vertical=True)
    assert [len(b["items"]) for b in sent] == [2, 1]
    # a resume: a fresh process reads the job's file - nothing is asked again
    st = json.loads((job / "build" / "imagebot_webhook.json").read_text(encoding="utf-8"))
    assert len(st["clips"]) == 3
    n = ib.send_batch(cfg, job, _items(4, prefix="x"), lambda *_: None, post=_poster(sent), phase="clips", output="short")
    assert n == 0 and len(sent) == 2


def test_one_call_per_output_and_phase(tmp_path):
    cfg, job, sent = _cfg(tmp_path), tmp_path / "j", []
    ib.send_batch(cfg, job, _items(2), lambda *_: None, post=_poster(sent), phase="stills")
    assert ib.send_batch(cfg, job, _items(3), lambda *_: None, post=_poster(sent), phase="stills") == 0
    assert len(sent) == 1


def test_failed_post_is_never_retried_and_plants_a_revisit(tmp_path):
    cfg, job, sent, log = _cfg(tmp_path), tmp_path / "j", [], []
    job.mkdir(); (job / "state.json").write_text("{}", encoding="utf-8")
    assert ib.send_batch(cfg, job, _items(2), log.append, post=_poster(sent, 500), phase="stills") == 0
    assert ib.send_batch(cfg, job, _items(2), log.append, post=_poster(sent), phase="clips") == 0
    assert ib.send_batch(cfg, job, _items(2), log.append, post=_poster(sent), phase="stills", output="short") == 0
    assert len(sent) == 1   # the one failed POST, nothing after it
    assert sum("refused or did not answer" in l for l in log) == 1
    q = json.loads((job / "state.json").read_text(encoding="utf-8")).get("revisit_queue") or []
    assert any(e.get("rung") == "imagebot_webhook" for e in q)


def test_a_beat_never_asks_on_its_own_mid_walk(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(imagebot_hook, "_post", lambda *a: (sent.append(a), (200, "{}"))[1])
    still, why = ib.make(_cfg(tmp_path), tmp_path / "j", "s1", SHOT, tmp_path / "w", lambda *_: None)
    assert still is None and "not here yet" in why and not sent


def test_short_batching_stills_then_clips(tmp_path, monkeypatch):
    from app.studio import media_plan
    monkeypatch.setattr(media_plan, "use", lambda job, kind, bid: {"use": "stock"} if bid == "b2" else {})
    plan = {"sections": [
        {"id": "b0", "vo": "The ship sails out and the cranes swing as the boxes rise.", "template_prompt": SHOT},
        {"id": "b1", "vo": "Malcom McLean had an idea in 1956.", "template_prompt": "Malcom McLean on a dock in 1956 looking at a ship"},
        {"id": "b2", "vo": "Trucks roll onto the pier at speed.", "template_prompt": SHOT + " trucks"},
        {"id": "b3", "vo": "Subscribe for more.", "cta": True}]}
    cfg, job, sent = _cfg(tmp_path), tmp_path / "j", []
    director.short_webhook(job, plan, cfg, lambda *_: None, "stills", post=_poster(sent))
    director.short_webhook(job, plan, cfg, lambda *_: None, "clips", post=_poster(sent))
    stills, clips = sent[0]["items"], sent[1]["items"]
    assert [i["filename"] for i in stills] == ["b0", "b1", "b2"] and all(i["aspect_ratio"] == "9:16" for i in stills)
    # b1 names a real person, b2 has stock in the plan: only b0 gets a clip
    assert [i["filename"] for i in clips] == ["b0_clip"] and clips[0]["aspect_ratio"] == "9:16"


def test_short_clip_is_fitted_to_9_16_and_picked_up(tmp_path, monkeypatch):
    from app.studio import grok_rung, rung_walk
    cfg, job = _cfg(tmp_path), tmp_path / "j"
    d = imagebot_hook.folder(cfg, job); d.mkdir(parents=True)
    (d / "b0_clip.mp4").write_bytes(b"x" * 30000); old = time.time() - 10; os.utime(d / "b0_clip.mp4", (old, old))
    seen = {}
    def fin(cfg_, src, out, work, log, W, H, job_):
        seen["wh"] = (W, H); Path(out).write_bytes(b"y" * 30000); return True
    monkeypatch.setattr(grok_rung, "_finish", fin)
    monkeypatch.setattr(rung_walk, "_fire_picture", lambda ctx, name, clip, img, why: ("fired", why, {"clip": str(clip)}))
    st, why, _ = director._short_clip(cfg, job, "b0", {"visual": {"id": "director_b0"}}, lambda *_: None)
    assert st == "fired" and seen["wh"] == (1080, 1920)
    assert imagebot_hook.load(job)["used"]["clips"] == ["b0"]


def test_seed_goes_in_the_subfolder_only_when_on(tmp_path):
    pic = tmp_path / "pic.jpg"; pic.write_bytes(b"z" * 9000)
    items = [{"id": "s0", "shot": SHOT, "clip": True, "seed": str(pic)}]
    sent = []
    ib.send_batch(_cfg(tmp_path), tmp_path / "j", items, lambda *_: None, post=_poster(sent), phase="clips")
    assert "seed" not in sent[0]["items"][0]
    sent = []
    ib.send_batch(_cfg(tmp_path, imagebot_seed_on=True), tmp_path / "k", items, lambda *_: None, post=_poster(sent), phase="clips")
    assert sent[0]["items"][0]["seed"] == "seeds/s0.jpg"
    assert (imagebot_hook.folder(_cfg(tmp_path), tmp_path / "k") / "seeds" / "s0.jpg").is_file()
    assert not list((tmp_path / "k").glob("*.jpg"))


def test_report_counts(tmp_path):
    cfg, job, sent, log = _cfg(tmp_path), tmp_path / "j", [], []
    ib.send_batch(cfg, job, _items(2), lambda *_: None, post=_poster(sent), phase="stills")
    d = imagebot_hook.folder(cfg, job); d.mkdir(parents=True, exist_ok=True)
    (d / "s0.jpg").write_bytes(b"x" * 9000); old = time.time() - 10; os.utime(d / "s0.jpg", (old, old))
    imagebot_hook.note_used(job, "stills", "s0")
    c = imagebot_hook.report(cfg, job, log.append)
    assert c["stills"] == {"requested": 2, "landed": 1, "used": 1} and "2 requested, 1 landed, 1 used" in log[0]


def _requested(job, *bids):
    st = imagebot_hook.load(job); st["clips"] = list(bids); imagebot_hook._save(job, st)


def test_short_walk_tries_the_clip_right_after_source_before_flow_and_stills(tmp_path):
    # smoke 20261229_185125: the clip went in after "archive", which sits after flow_batch - b5's Flow still fired first
    cfg, job = _cfg(tmp_path), tmp_path / "j"
    _requested(job, "b5")   # asked for, not landed yet: the walk still tries it (the beat checks on arrival)
    names = ["source", "flow_batch", "archive", "asset_bible", "imagebot", "stock", "animated_still", "card"]
    got = director._place_clip(list(names), cfg, job, "b5")
    assert got.index("imagebot_clip") == got.index("source") + 1
    assert got.index("imagebot_clip") < got.index("flow_batch") < got.index("imagebot")
    assert director._place_clip(list(names), cfg, job, "b9") == names   # no clip asked for this beat


def test_late_clip_replaces_stills_and_camera_move_stills_not_real_motion(tmp_path, monkeypatch):
    # smoke 20261229_185125: 3 clips landed, 0 used - the late pass skipped the imagebot still and type "video" camera moves
    cfg, job = _cfg(tmp_path), tmp_path / "j"
    work = job / "short" / "director"
    d = imagebot_hook.folder(cfg, job); d.mkdir(parents=True)
    old = time.time() - 10
    bids = ["b0", "b1", "b2", "b3", "b4"]
    for b in bids:
        (d / f"{b}_clip.mp4").write_bytes(b"x" * 30000); os.utime(d / f"{b}_clip.mp4", (old, old))
    output = {"b0": [{"type": "image", "src": "x.jpg", "rung": "imagebot"}],
              "b1": [{"type": "video", "src": "x.mp4", "rung": "animated_still"}],
              "b2": [{"type": "video", "src": "x.mp4", "rung": "flow_batch"}],    # a Flow Veo clip: real motion
              "b3": [{"type": "video", "src": "x.mp4", "rung": "imagebot_clip"}],  # already the clip
              "b4": [{"type": "image", "src": "x.jpg", "rung": "flow_batch"}]}   # a Flow still
    ctxs = {}
    for b in bids:
        (work / b).mkdir(parents=True)
        ctxs[b] = {"visual": {"id": "director_" + b}, "work": work / b}
    def clip(cfg_, job_, bid, ctx, log):
        m = Path(job_) / "motion"; m.mkdir(exist_ok=True); (m / f"director_{bid}.mp4").write_bytes(b"v" * 30000)
        return "fired", "ImageBot clip", None
    monkeypatch.setattr(director, "_short_clip", clip)
    monkeypatch.setattr(director.media, "dur", lambda p: 6.0)
    chains = {b: {"uses": [output[b][0]["rung"]]} for b in bids}
    n = director.short_late_clips(job, cfg, output, chains, ctxs, lambda *_: None)
    assert n == 3
    assert {b for b in bids if output[b][0]["rung"] == "imagebot_clip" and output[b][0].get("upgraded_from")} == {"b0", "b1", "b4"}
    assert output["b2"][0]["rung"] == "flow_batch" and chains["b0"]["uses"] == ["imagebot_clip"]


def test_webhook_clip_fit_never_runs_real_esrgan(tmp_path, monkeypatch):
    # quick job 20261229_194649 b5: a 480x832 webhook clip needed 2.25x, got x4 Real-ESRGAN on 145 frames (~3.7 s each),
    # ran past the beat's 8-min budget and switched the clip rung off. Webhook clips fit with Lanczos (seconds).
    from app.studio import grok_rung
    cfg, job = _cfg(tmp_path), tmp_path / "j"
    d = imagebot_hook.folder(cfg, job); d.mkdir(parents=True)
    (d / "b5_clip.mp4").write_bytes(b"x" * 30000); old = time.time() - 10; os.utime(d / "b5_clip.mp4", (old, old))
    monkeypatch.setattr(grok_rung, "ESRGAN", tmp_path / "realesrgan.exe"); (tmp_path / "realesrgan.exe").write_bytes(b"x")
    monkeypatch.setattr(grok_rung, "_dims", lambda p: (480, 832, 24.0))
    monkeypatch.setattr(grok_rung, "_frames", lambda p, fps: 145)
    calls = []
    monkeypatch.setattr(grok_rung.subprocess, "run", lambda *a, **k: calls.append("esrgan"))
    monkeypatch.setattr(grok_rung.media, "ff", lambda *a, **k: calls.append("ff"))
    fitted = {}
    monkeypatch.setattr(grok_rung, "fit_frame", lambda src, out, log, W, H: (fitted.update(wh=(W, H)), Path(out).write_bytes(b"y" * 30000), True)[2])
    assert ib.ready_clip(job, "b5", cfg, lambda *_: None, 1080, 1920)
    assert fitted["wh"] == (1080, 1920) and calls == []
