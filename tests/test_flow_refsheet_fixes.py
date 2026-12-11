"""2026-12-07 India explainer: the reference-sheet batch (15 portraits of the accused officers in uniform, 2 of them Veo) made
nothing, and the driver threw Flow's reply away and waited the full 5 minutes."""
import json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app")); sys.path.insert(0, str(ROOT / "scripts"))
from studio import asset_bible as ab

PLAN = {"sections": [{"visuals": [
    {"id": "s0_0", "director": {"vo": "The Wing Commander shared coordinates on his phone."}},
    {"id": "s0_1", "director": {"vo": "Later the Wing Commander was arrested at the air base."}},
    {"id": "s0_2", "director": {"vo": "The air base went into lockdown."}}]}]}
REPLY = {"entities": [
    {"kind": "character", "name": "the Indian Air Force Wing Commander", "words": ["wing commander"],
     "look": "a middle-aged Indian man in Indian Air Force uniform", "beats": []},
    {"kind": "location", "name": "the air base", "words": ["air base"], "look": "a runway with hangars at dusk", "beats": []}]}


class FakeLLM:
    def __init__(self, *a): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def chat_json(self, *a, **k): return REPLY


def _build(tmp_path, monkeypatch, cfg):
    from studio import llm, story_facts, flow_batch, photos, faces
    monkeypatch.setattr(llm, "LLM", FakeLLM)
    monkeypatch.setattr(story_facts, "line", lambda cfg, job, log=None: "")
    asked = []
    def fake_run(cfg, job, beats, log, stop=None, sub="flow_batch"):
        asked.append([b["id"] for b in beats]); out = {}
        for b in beats:
            q = Path(job) / "build" / sub / f"{b['id']}.jpg"; q.parent.mkdir(parents=True, exist_ok=True); q.write_bytes(b"jpg"); out[b["id"]] = q
        return out
    monkeypatch.setattr(flow_batch, "run", fake_run)
    monkeypatch.setattr(photos, "find", lambda *a, **k: [])
    monkeypatch.setattr(faces, "who", lambda job, ref, log=print: None)
    logs = []
    return ab.build(cfg, tmp_path, PLAN, logs.append), asked, logs


def test_people_known_by_role_get_no_ai_reference(tmp_path, monkeypatch):
    b, asked, logs = _build(tmp_path, monkeypatch, {})
    assert asked and not any(i.startswith("character_") for i in asked[0])   # never sent to Flow
    assert [e["id"] for e in b["entities"] if e.get("file")] == ["location_the_air_base"]
    assert any("no AI reference pictures of people" in m for m in logs)


def test_legacy_switch_still_draws_people(tmp_path, monkeypatch):
    b, asked, _ = _build(tmp_path, monkeypatch, {"bible_ai_characters": True})
    assert "character_the_indian_air_force_wing_commander" in asked[0]


def test_reference_sheets_never_spend_veo(tmp_path, monkeypatch):
    from studio import flow_batch
    monkeypatch.setattr(flow_batch, "enabled", lambda cfg: (True, ""))
    monkeypatch.setattr(flow_batch, "veo_pick", lambda cfg, beats: [beats[0]["id"]])
    class Boom(Exception): pass
    def no_run(*a, **k): raise Boom()
    monkeypatch.setattr(flow_batch.subprocess, "Popen", no_run)
    beats = [{"id": f"location_x{i}", "prompt": "a runway", "narration": ""} for i in range(3)]
    flow_batch.run({"flow_batch_min": 1}, tmp_path, [dict(b) for b in beats], lambda m: None, sub="asset_bible")
    assert "veo" not in json.loads((tmp_path / "build" / "asset_bible" / "batch.json").read_text(encoding="utf-8"))
    flow_batch.run({"flow_batch_min": 1}, tmp_path, [dict(b) for b in beats], lambda m: None, sub="flow_batch")
    assert json.loads((tmp_path / "build" / "flow_batch" / "batch.json").read_text(encoding="utf-8"))["veo"] == ["location_x0"]


def test_driver_keeps_flows_refusal_and_stops_early(monkeypatch):
    import flow_batch_driver as d
    clock = {"t": 0.0}
    monkeypatch.setattr(d.time, "time", lambda: clock["t"])
    class Page:
        def wait_for_timeout(self, ms): clock["t"] += ms / 1000
    monkeypatch.setattr(d.fw, "check_session", lambda page, msg: "Sorry, I can't create images of real people in uniform")
    monkeypatch.setattr(d.fw, "tiles", lambda page: [])
    monkeypatch.setattr(d.fw, "approve", lambda page: False)
    said = {}
    got = d._wait_stall(Page(), set(), 15, 15, "our message", first_wait=5, stall=3, video=True, said=said)
    assert got == [] and "real people" in said["refusal"]
    assert clock["t"] < 5 * 60   # did not wait out the 5 minutes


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
