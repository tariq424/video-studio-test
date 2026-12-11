"""2026-12-06 AI reckoning explainer: 14 Flow pictures were AI drawings of the real people the source shows (owner 2026-12-04:
real people come from the source). The smoke guard swaps such a picture for a still of the source."""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import beat_smoke, lookalike, media  # noqa: E402


def _job(tmp_path):
    job = tmp_path / "job"; pub = job / "build" / "public"; (pub / "img").mkdir(parents=True); (job / "src").mkdir()
    media.ff("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=10", "-t", 20, "-c:v", "libx264", "-pix_fmt", "yuv420p", job / "src" / "source_video.mp4")
    (job / "story_facts.json").write_text(json.dumps({"cast": [{"role": "Michael Cembalest"}, {"role": "his parents"}]}), encoding="utf-8")
    (job / "build" / "flow_batch").mkdir()
    (job / "build" / "flow_batch" / "batch.json").write_text(json.dumps({"beats": [
        {"id": "s0_4", "prompt": "Photorealistic image of Michael Cembalest in an office", "narration": "the spending wave"},
        {"id": "s0_6", "prompt": "An empty data hall at night", "narration": "the data hall"}]}), encoding="utf-8")
    from PIL import Image
    for n in ("s0_4_pic", "s0_6_pic"): Image.new("RGB", (64, 36), (90, 90, 90)).save(pub / "img" / f"{n}.jpg")
    data = {"beats": [{"id": "s0", "dur": 8, "graphics": [], "bgs": [
        {"type": "image", "src": "img/s0_4_pic.jpg", "from": 0, "cam": "push"}, {"type": "image", "src": "img/s0_4_pic.jpg", "from": 4, "cut": True},
        {"type": "image", "src": "img/s0_6_pic.jpg", "from": 6}]}]}
    return job, pub, data


def test_catalog():
    assert "ai-lookalike" in beat_smoke.CATALOG


def test_only_prompts_naming_the_cast_are_flagged(tmp_path):
    job, _, _ = _job(tmp_path)
    assert set(lookalike.flagged(job)) == {"s0_4"}


def test_a_flow_picture_of_a_real_person_becomes_a_source_still(tmp_path, monkeypatch):
    from studio import config
    _load = config.load
    monkeypatch.setattr(config, "load", lambda *a, **k: dict(_load(*a, **k), legal_sources=False))   # the legal gate has its own tests
    job, pub, data = _job(tmp_path)
    done = beat_smoke.guard(data, pub, log=lambda m: None)
    a, b, c = data["beats"][0]["bgs"]
    assert a["src"] == b["src"] == "img/s0_4_source.jpg" and (pub / a["src"]).is_file()
    assert a["tag"].startswith("SOURCE") and "cam" not in a and c["src"] == "img/s0_6_pic.jpg"
    assert any(cid == "ai-lookalike" for _, cid, _ in done)


def test_a_flow_clip_of_a_real_person_becomes_a_source_still_too(tmp_path):
    job, pub, data = _job(tmp_path)
    (pub / "vid").mkdir(); media.ff("-f", "lavfi", "-i", "testsrc2=size=160x90:rate=10", "-t", 3, "-pix_fmt", "yuv420p", pub / "vid" / "s0_4_shaded_v2.mp4")
    data["beats"][0]["bgs"] = [{"type": "video", "src": "vid/s0_4_shaded_v2.mp4", "from": 0, "rate": 1.0, "freezeAt": 2.0, "tag": "GENERATED"}]
    lookalike.fix(data, pub, job, lambda m: None, [])
    bg = data["beats"][0]["bgs"][0]
    assert bg["type"] == "image" and bg["src"] == "img/s0_4_source.jpg" and "freezeAt" not in bg and "rate" not in bg


def test_a_short_never_cuts_away_to_a_flow_picture_of_a_real_person(tmp_path):
    from studio import short_variety
    job, _, _ = _job(tmp_path)
    ep = job / "build" / "public"
    from PIL import Image
    Image.new("RGB", (64, 36), (10, 200, 10)).save(ep / "img" / "s0_9_pic.jpg")
    (ep / "teaser.json").write_text(json.dumps({"beats": [{"id": "s0", "dur": 8, "words": [["spending", 0.5, 0.9], ["datahall", 5, 5.4], ["glowing", 5.5, 6]],
        "bgs": [{"type": "image", "src": "img/s0_4_pic.jpg", "from": 0}, {"type": "image", "src": "img/s0_9_pic.jpg", "from": 4}]}]}), encoding="utf-8")
    pool = short_variety._pool(job, job / "short" / "public")
    assert [Path(p["src"]).name for p in pool] == ["s0_9_pic.jpg"]


import pytest as _pt


@_pt.fixture(autouse=True)
def _renditions_off(monkeypatch):
    """These tests pin the "never an AI lookalike" mode, now behind ai_renditions_of_people (off here; on by default since
    the owner's 2026-12-10 "DO render real people ... in keeping with our youtube legal document guidelines")."""
    import importlib
    for name in ("studio.people", "app.studio.people"):
        try: mod = importlib.import_module(name)
        except ImportError: continue
        monkeypatch.setattr(mod, "renditions_ok", lambda cfg=None: bool((cfg or {}).get("ai_renditions_of_people", False)))
