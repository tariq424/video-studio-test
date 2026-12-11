"""owner 2026-12-04 (review of the Iran explainer): source clips ran out at 8:00, AI lookalikes of real people, an invented
"host", a valley for every mention of Iran, flat blueprint sketches, podcast-studio AI pictures and a stutter from a full disk."""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import asset_bible as ab, config, roadmap, scene_beats, source_visuals, story_facts


def test_the_source_budget_no_longer_runs_out_at_40(tmp_path):
    (tmp_path / "src").mkdir(); (tmp_path / "src" / "meta.json").write_text(json.dumps({"duration": 6086}))
    cfg = {"source_visual_max_uses": "auto", "source_clip_secs": 8}
    assert source_visuals.max_uses(cfg, job=tmp_path) > 40
    assert source_visuals.max_uses(dict(cfg, source_visual_ceiling=40), job=tmp_path) == 40


def test_quotes_default_to_one_per_section_boundary(tmp_path, monkeypatch):
    from studio import quotes, render, llm
    assert config.DEFAULTS["source_quotes_max"] == "auto"
    monkeypatch.setattr(render, "_source_video", lambda job: tmp_path / "s.mp4")
    plan = {"sections": [{"id": f"s{i}", "vo": f"Section {i} says something."} for i in range(6)]}
    monkeypatch.setattr(quotes, "candidates", lambda job, plan: {"s1": [(1.0, 5.0, "a full clear statement", [])]})
    seen = {}
    class Fake:
        def __init__(self, *a): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def chat_json(self, system, user, max_tokens=0): seen["system"] = system; return {"quotes": []}
    monkeypatch.setattr(llm, "LLM", Fake)
    quotes.plan_quotes({}, tmp_path, plan, lambda *_: None)
    assert "at most 5 such moments" in seen["system"]


def test_narrator_and_vague_places_are_not_bible_entities():
    beats = [("a", "Our take: Ritter is right. Iran has terms."), ("b", "Our take: Iran won't fold."), ("c", "Ritter says so.")]
    j = {"entities": [
        {"kind": "character", "name": "The host", "words": ["our take"], "look": "bearded man", "beats": []},
        {"kind": "location", "name": "Iran", "words": ["iran"], "look": "Not visually defined in the fact sheet.", "beats": []},
        {"kind": "character", "name": "Scott Ritter", "words": ["ritter"], "look": "man in his 60s, glasses", "beats": []}]}
    assert [e["id"] for e in ab._clean(j, beats, 8)] == ["character_scott_ritter"]


def test_a_place_is_a_beats_picture_only_when_the_line_is_about_the_place():
    bible = {"entities": [{"id": "location_iran", "kind": "location", "words": ["iran"]}]}
    assert ab.match(bible, "Iran has now set out seven conditions for peace.") is None
    assert ab.match(bible, "Strikes in Iran hit the coast.")["id"] == "location_iran"
    assert ab.match(bible, "Washington's position is weak.") is None


def test_a_real_person_in_the_source_is_a_still_of_them(tmp_path, monkeypatch):
    from studio import faces, photos
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "character_scott_ritter.jpg").write_bytes(b"ai")
    shots = []
    for i in range(3):
        p = tmp_path / "assets" / f"character_scott_ritter{'' if not i else '__src' + str(i)}.jpg"; p.write_bytes(b"x"); shots.append(p)
    monkeypatch.setattr(photos, "find", lambda *a, **k: [])
    monkeypatch.setattr(faces, "who", lambda job, ref, log=print: {"sim": 0.32, "margin": 0.2, "feat": [1.0]})
    monkeypatch.setattr(faces, "snapshots", lambda job, feat, out, base, n=3, log=print: shots)
    ents = [{"id": "character_scott_ritter", "kind": "character", "name": "Scott Ritter", "file": "assets/character_scott_ritter.jpg"},
            {"id": "character_the_pilot", "kind": "character", "name": "the pilot", "file": "assets/p.jpg"}]
    ab.real_people({}, tmp_path, ents, lambda *_: None)
    assert ents[0]["real"] == "source" and ents[0]["tag"] == "SOURCE" and len(ents[0]["angles"]) == 3
    assert ents[0]["file"] == "assets/character_scott_ritter.jpg"
    assert "file" not in ents[1]   # known only by role: no AI picture of a real person (owner 2026-12-04)


def test_a_real_person_nowhere_to_be_found_gets_no_ai_lookalike(tmp_path, monkeypatch):
    from studio import faces, photos
    monkeypatch.setattr(photos, "find", lambda *a, **k: [])
    monkeypatch.setattr(faces, "who", lambda job, ref, log=print: None)
    ents = [{"id": "character_dan_x", "kind": "character", "name": "Dan Bilzerian", "file": "assets/x.jpg", "angles": {"front": "assets/x.jpg"}}]
    (tmp_path / "assets").mkdir(); (tmp_path / "assets" / "x.jpg").write_bytes(b"ai")
    ab.real_people({}, tmp_path, ents, lambda *_: None)
    assert "file" not in ents[0] and "angles" not in ents[0]


def test_no_flat_blueprint_look_and_no_abstract_shards():
    assert "blueprint" not in scene_beats.LOOKS
    c = scene_beats.clean({"look": "blueprint", "objects": [{"kind": "fragments", "into": "sphere"}, {"kind": "screen", "text": "60"}]},
                          6.0, "60 ships were attacked and the deal broke apart.")
    kinds = [o["kind"] for o in c["objects"]]
    assert c["look"] != "blueprint" and "fragments" not in kinds and "screen" in kinds


def test_ai_pictures_show_where_it_happens_not_the_studio():
    assert "never the studio, podcast or interview" in story_facts.SHOT and "Never a named real person" in story_facts.SHOT


def test_the_roadmap_puts_the_source_moment_before_stock(tmp_path, monkeypatch):
    from studio import render
    monkeypatch.setattr(render, "_source_video", lambda job: tmp_path / "s.mp4")
    vis = [{"id": "s0_0", "director": {"vo": "Iran can now strike Germany.", "role": "context", "source_allowed": False}}]
    monkeypatch.setattr(roadmap, "_legal", lambda job=None: False)
    rm = roadmap.plan(dict(config.DEFAULTS), tmp_path, {"sections": [{"visuals": vis}]}, {}, log=lambda *_: None)
    ch = rm["beats"][0]["chain"]
    assert ch.index("source") < ch.index("stock")   # (STAGE may lead a narrative beat: owner 2026-12-07, Atlas first)
    # legal sources (owner 2026-12-07): another creator's clip is evidence only - not a backup on every beat
    monkeypatch.setattr(roadmap, "_legal", lambda job=None: True)
    ch = roadmap.plan(dict(config.DEFAULTS), tmp_path, {"sections": [{"visuals": vis}]}, {}, log=lambda *_: None)["beats"][0]["chain"]
    assert "source" not in ch and "snapshot" not in ch and ch[-1] == "card"


def test_stale_render_leftovers_are_swept_and_fresh_ones_kept(tmp_path, monkeypatch):
    import os, tempfile, time
    from studio import explainer
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    sysroot = tmp_path / "sys"; (sysroot / "Temp").mkdir(parents=True)
    monkeypatch.setenv("LOCALAPPDATA", str(sysroot))   # the real system temp is swept too - never touch it from a test
    leftover = sysroot / "Temp" / "remotion-old"; leftover.mkdir(); (leftover / "g.bin").write_bytes(b"y" * 50)
    os.utime(leftover, (time.time() - 7 * 3600,) * 2)
    old, new, other = tmp_path / "puppeteer_dev_chrome_profile-abc", tmp_path / "react-motion-render9", tmp_path / "keep_me"
    for d in (old, new, other):
        d.mkdir(); (d / "f.bin").write_bytes(b"x" * 100)
    t = time.time() - 7 * 3600
    for d in (old, other): os.utime(d, (t, t))
    assert explainer.sweep_render_leftovers(log=lambda *_: None) == 150   # the job temp AND the system temp
    assert not old.exists() and not leftover.exists() and new.exists() and other.exists()


import pytest as _pt


@_pt.fixture(autouse=True)
def _renditions_off(monkeypatch):
    """Pins the 12-04 "never an AI lookalike" mode, now behind ai_renditions_of_people (on by default since 2026-12-10)."""
    import importlib
    for name in ("studio.people", "app.studio.people"):
        try: mod = importlib.import_module(name)
        except ImportError: continue
        monkeypatch.setattr(mod, "renditions_ok", lambda cfg=None: bool((cfg or {}).get("ai_renditions_of_people", False)))
