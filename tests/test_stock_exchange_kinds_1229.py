"""Koda 2026-12-29 (owner: "do the koda build"): besides stock, a request may want a licence-free image, a finished animated
still (MP4) or a drawn scene (Remotion: charts, counters, diagrams). Same exchange, same cap, nothing waits; only a beat whose
own ladder came up short (card / pattern / stylized ...) is asked, ONE request per beat:
  figures / a planned animation -> drawn_scene; a made (place / object) beat -> image, animated_still when the beat is long;
  a stock beat -> the stock ask as before."""
import json
from pathlib import Path

import pytest
from PIL import Image

from studio import stock_exchange as sx, media_plan


def _job(tmp_path, name="20261229_190000"):
    job = tmp_path / "jobs" / name; (job / "assets").mkdir(parents=True); (job / "build").mkdir()
    (job / "state.json").write_text(json.dumps({"status": "finished"}), encoding="utf-8")
    plan = {"sections": [{"visuals": [
        {"id": "s1_1", "prompt": "a chart", "director": {"vo": "Prices rose 40 percent in 2024."}},
        {"id": "s1_2", "prompt": "A quiet harbour office at dawn, photorealistic",
         "director": {"vo": "The idea started in a small office by the water."}},
        {"id": "s1_3", "prompt": "A long grey container ship in a harbour, cinematic",
         "director": {"vo": " ".join(["The ship waited in the harbour while the crews loaded box after box onto its deck"] * 2)}},
        {"id": "s1_4", "prompt": "Dock workers in 1956", "director": {"vo": "Dock workers lost their jobs."}}]}]}
    (job / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    (job / "short").mkdir()
    (job / "short" / "plan.json").write_text(json.dumps({"sections": [
        {"id": "b2", "template_prompt": "A harbour office at dawn", "vo": "It began in an office."}]}), encoding="utf-8")
    return job


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    use = {"s1_1": "animate", "s1_2": "ai", "s1_3": "ai", "s1_4": "stock", "b2": "ai"}
    monkeypatch.setattr(media_plan, "planned_use", lambda job, kind, bid: use.get(bid))
    return {"stock_exchange": True, "claude_exchange_dir": str(tmp_path / "exch"), "conveyor_beat_secs": 0}


def _led(job):
    return json.loads((job / "build" / sx.LEDGER).read_text(encoding="utf-8"))["requests"]


def test_figures_beat_that_ended_on_a_card_wants_a_drawn_scene(tmp_path, cfg):
    job = _job(tmp_path)
    assert sx.note(job, "long", "s1_1", "card", cfg=cfg)
    e = _led(job)[f"{job.name}_s1_1_kind"]
    assert e["want"] == "drawn_scene" and e["media"] == "video" and e["frame"] == "16:9" and e["duration"] > 0
    assert e["target_path"].endswith("s1_1_kind.mp4") and "Prices rose 40 percent" in e["context"]
    assert f"{job.name}_s1_1" not in _led(job)   # one request per beat, never a stock search for a chart


def test_made_beat_wants_an_image_or_an_animated_still_when_long(tmp_path, cfg):
    job = _job(tmp_path)
    assert sx.note(job, "long", "s1_2", "stylized", cfg=cfg)
    assert sx.note(job, "long", "s1_3", "card", cfg=cfg)
    assert sx.note(job, "short", "b2", "pattern", cfg=cfg)
    led = _led(job)
    short_ = led[f"{job.name}_s1_2_kind"]; long_ = led[f"{job.name}_s1_3_kind"]; vert = led[f"{job.name}_short_b2_kind"]
    assert short_["want"] == "image" and short_["media"] == "image" and short_["target_path"].endswith(".jpg")
    assert long_["want"] == "animated_still" and long_["media"] == "video" and long_["duration"] >= 8
    assert vert["frame"] == "9:16" and vert["orient"] == "portrait"
    assert not any(k.endswith(("_s1_2", "_s1_3")) for k in led)


def test_stock_beat_keeps_the_stock_ask(tmp_path, cfg):
    job = _job(tmp_path)
    assert sx.note(job, "long", "s1_4", "card", cfg=cfg)
    assert list(_led(job)) == [f"{job.name}_s1_4"]


def test_a_beat_whose_ladder_worked_is_never_asked(tmp_path, cfg):
    job = _job(tmp_path)
    assert not sx.note(job, "long", "s1_1", "custom_code", cfg=cfg)
    assert not sx.note(job, "long", "s1_2", "flow", cfg=cfg)


def test_kinds_off_is_the_old_behaviour(tmp_path, cfg):
    job = _job(tmp_path)
    off = dict(cfg, koda_kinds_on=False)
    assert not sx.note(job, "long", "s1_1", "card", cfg=off)   # a planned animation is never asked
    assert not sx.note(job, "long", "s1_2", "stylized", cfg=off)


def test_delivered_image_is_verified_as_a_picture(tmp_path, cfg):
    job = _job(tmp_path)
    sx.note(job, "long", "s1_2", "stylized", cfg=cfg)
    e = _led(job)[f"{job.name}_s1_2_kind"]
    Image.new("RGB", (640, 360), (40, 90, 120)).save(e["target_path"])
    ok, why = sx.verify(e, {"schema": sx.RESULT, "target_path": e["target_path"], "licence": "Pexels License"})
    assert ok, why


def test_image_goes_to_the_splice_as_it_is_and_drawn_scene_is_labelled(tmp_path, cfg, monkeypatch):
    job = _job(tmp_path)
    sx.note(job, "long", "s1_2", "stylized", cfg=cfg)
    e = _led(job)[f"{job.name}_s1_2_kind"]
    monkeypatch.setattr(sx, "_fit", lambda *a, **k: pytest.fail("a still is not cut or upscaled as a clip"))
    assert sx._source_for(cfg, job, "long", e, 6.0, print, "Pexels License") == Path(e["target_path"])
    assert sx._tag({"source": "pexels"}, {"want": "drawn_scene"}) == "ILLUSTRATIVE"
    assert sx._tag({"source": "pexels"}, {"want": "image"}) == "STOCK · Pexels"
    assert sx._tag({"source": "koda", "licence": "generated"}, {"want": "animated_still"}) == "GENERATED"
