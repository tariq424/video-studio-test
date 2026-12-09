"""owner 2026-12-04: everything preplanned - per beat a first choice, backups, then a still, then the card."""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import asset_bible, config, roadmap
import pytest


@pytest.fixture(autouse=True)
def _pre_legal(request, monkeypatch):
    """The chains below are the pre-2026-12-07 order; test_legal_chain_* run with legal_sources on."""
    if "legal" not in request.node.name:
        monkeypatch.setattr(roadmap, "_legal", lambda job=None: False)


def test_legal_chain_flow_first_then_archives_source_only_as_evidence_no_snapshot():
    # owner 2026-12-07 eve (two-step DeepSeek): Flow's batch of template prompts is the primary B-roll; the planner's
    # public-domain / CC archive picks fill the gaps right after it; commercial stock is a true last resort
    c = roadmap.chain("The sailor handed over fleet movements.", src="clip", has_source=True)
    # owner 2026-12-07: a narrative beat's Atlas scene comes right before the Flow picture
    assert c[:4] == ["source", "blender", "flow_batch", "archive"] and "snapshot" not in c and c[-1] == "card"
    assert c.index("stock") > c.index("unreal") and c.index("stock") > c.index("grok")
    plain = roadmap.chain("He sat with his mother.", has_source=True)
    assert plain[:3] == ["blender", "flow_batch", "archive"] and "source" not in plain   # no source backup on every beat any more
    assert roadmap.legal_head(["grok", "unreal", "stock", "card"]) == ["archive", "source", "grok", "unreal", "stock", "card"]


def test_every_chain_ends_with_still_then_card():
    for vo in ("He sat with his mother.", "The jet slammed into the runway and the wing broke off.", "The 737 was descending."):
        c = roadmap.chain(vo)   # 2026-12-06: the whole shared ladder, then the source still, the drawn floor, the card
        assert c[-1] == "card" and c.index("cloud") < c.index("static_image") < c.index("snapshot") and len(c) == len(set(c))


def test_dynamic_only_when_called_for_rapier_and_js_first():
    assert roadmap.chain("The jet slammed into the runway and the wing broke off.")[:2] == ["physics_react", "blender"]
    assert roadmap.chain("The flydubai 737 was descending into Dubai.")[0] == "blender"
    quiet = roadmap.chain("He sat with his mother and talked about forgiveness.")
    head = quiet[:quiet.index("snapshot")]   # the drawn floor comes only after every picture rung and the source still
    # owner 2026-12-07 (replaces 2026-12-04): a narrative line's Atlas STAGE scene comes first, then the Flow picture
    assert quiet[:2] == ["blender", "flow_batch"] and "threejs" not in head and "motion" not in head


def test_flow_timeout_has_plan_b_atlas_or_rapier_only_when_the_line_calls_for_it():
    c = roadmap.chain("He sat with his mother.")
    assert c.index("blender") < c.index("flow_batch")   # owner 2026-12-07: narrative beat -> Atlas first (was: never)
    c = roadmap.chain("The building collapsed.")
    assert "physics_react" in c and "blender" in c


def test_the_source_moment_is_a_backup_on_every_beat():
    c = roadmap.chain("He sat with his mother.", has_source=True)
    assert c.index("flow_batch") < c.index("source") < c.index("stock") < c.index("cloud")
    c = roadmap.chain("The building collapsed.", has_source=True)
    assert c.index("source") < c.index("stock")


def test_plan_lists_source_clips_and_rotates_bible_angles(tmp_path):
    ent = {"id": "character_kw", "kind": "character", "name": "Katt", "words": ["katt"], "file": "assets/a.jpg",
           "angles": {"front": "assets/a.jpg", "profile": "assets/b.jpg", "wide": "assets/c.jpg"}}
    vis = [{"id": f"s0_{i}", "director": {"vo": "Katt walks in.", "role": "context", "source_allowed": i == 0},
            **({"source_visual": {"start": 12.0, "duration": 6.0, "purpose": "his own words"}} if i == 0 else {})} for i in range(3)]
    rm = roadmap.plan(dict(config.DEFAULTS), tmp_path, {"sections": [{"visuals": vis}]}, {"entities": [ent]}, log=lambda *_: None)
    assert rm["extract"] == [{"beat": "s0_0", "start": 12.0, "secs": 6.0, "why": "his own words"}]
    assert rm["beats"][0]["first"] == "source"
    assert [b["bible"]["angle"] for b in rm["beats"]] == ["front", "profile", "wide"]
    assert (tmp_path / "build" / "roadmap.md").is_file()


def test_bible_sheet_has_every_angle():
    assert [a for a, _ in asset_bible.angles_of({"asset_bible_angles": 3}, "location")] == ["wide", "overhead", "detail"]
    assert "aerial" in asset_bible.prompt_of({"kind": "location", "look": "A park."}, "overhead")


def test_timeline_check_flags_flashes_and_repeats(tmp_path):
    tz = {"beats": [{"id": "s1", "start": 0, "dur": 10, "bgs": [{"type": "image", "src": "a.jpg", "from": 0},
                                                              {"type": "video", "src": "v.mp4", "from": 1.0},
                                                              {"type": "video", "src": "v.mp4", "from": 5.0}]}]}
    notes = roadmap.check_timeline(tmp_path, tz, log=lambda *_: None)
    assert any("only 1.0s" in n for n in notes) and any("same shot" in n for n in notes)


def test_archive_rung_only_uses_the_planners_open_source_clips(tmp_path, monkeypatch):
    import sys
    from studio import director, footage, open_sources
    monkeypatch.setattr(open_sources, "stock_candidates", lambda job, bid, orient="landscape": [])
    st, why, _ = director._stock({}, tmp_path, tmp_path, "b01", "The rocket lifted off.", {}, print, lambda: False, archive_only=True)
    assert st == "skipped" and "archive" in why
    seen = []
    monkeypatch.setattr(footage, "search_slot", lambda *a, **k: seen.append(a) or [])
    monkeypatch.setattr(open_sources, "stock_candidates", lambda job, bid, orient="landscape": [{"id": "osx"}])
    def stop_here(*a, **k): raise RuntimeError("stop")   # ranking, vetting and download need models: only the search matters
    monkeypatch.setattr(footage, "rank", stop_here)
    try:
        footage.fill({}, [{"id": "b01", "text": "x", "queries": ["rocket"], "archive_only": True}], "landscape", {"b01": 1},
                     tmp_path / "a", print, lambda: False, 1920, 6.0, tmp_path / "a" / "f.json")
    except RuntimeError:
        pass
    assert seen == []   # no Pexels / Pixabay search for an archive-only slot
