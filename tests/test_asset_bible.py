"""Owner 2026-12-01: the Asset Bible is made before the beat walk, and beats naming an entity reuse its picture."""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import asset_bible as ab

PLAN = {"sections": [{"visuals": [
    {"id": "s0_0", "director": {"vo": "Steve Eisman made his name betting against housing."}},
    {"id": "s0_1", "director": {"vo": "Now Eisman says the AI boom is built on borrowed money."}},
    {"id": "s1_0", "director": {"vo": "Inside a vast data center, racks of chips run day and night."}},
    {"id": "s1_1", "director": {"vo": "Each new data center costs billions before it earns a cent."}},
    {"id": "s1_2", "director": {"vo": "The bond market is watching."}}]}]}

LLM_REPLY = {"entities": [
    {"kind": "character", "name": "Steve Eisman", "words": ["steve eisman", "eisman"], "look": "a man in his sixties, grey hair, dark suit", "beats": []},
    {"kind": "location", "name": "the data center", "words": ["data center"], "look": "a vast hall of server racks, blue light", "beats": []},
    {"kind": "object", "name": "the bond market", "words": ["bond market"], "look": "a trading screen", "beats": []},   # once only
    {"kind": "character", "name": "Ghost", "words": ["nobody says this"], "look": "x", "beats": []}]}


class FakeLLM:
    def __init__(self, *a): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def chat_json(self, system, user, max_tokens=0, **k):
        assert "Steve Eisman made his name" in user and "[s1_2]" in user   # the WHOLE script is read
        return LLM_REPLY


def test_build_makes_tagged_reference_pictures(tmp_path, monkeypatch):
    from studio import llm, story_facts, flow_batch
    monkeypatch.setattr(llm, "LLM", FakeLLM)
    monkeypatch.setattr(story_facts, "line", lambda cfg, job, log=None: "investor: man, 60s, grey hair")
    asked = []
    def fake_run(cfg, job, beats, log, stop=None, sub="flow_batch"):
        asked.append((sub, [b["id"] for b in beats], [b["prompt"] for b in beats]))
        out = {}
        for b in beats:
            p = Path(job) / "build" / sub / f"{b['id']}.jpg"; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b"jpg")
            out[b["id"]] = p
        return out
    monkeypatch.setattr(flow_batch, "run", fake_run)
    from studio import photos, faces
    monkeypatch.setattr(photos, "find", lambda *a, **k: [])          # no network in tests
    monkeypatch.setattr(faces, "who", lambda job, ref, log=print: None)   # not in the (absent) source video
    b = ab.build({}, tmp_path, PLAN, lambda m: None)
    # owner 2026-12-04: every entity from three angles, all in the same ONE Flow message
    # owner 2026-12-07: no AI reference pictures of people at all - only the places and objects go to Flow
    assert asked[0][0] == "asset_bible" and asked[0][1] == ["location_the_data_center", "location_the_data_center__overhead", "location_the_data_center__detail"]
    # fix39 (owner 2026-12-04): a named real person found nowhere gets NO picture, never the AI lookalike
    assert [e["id"] for e in b["entities"]] == ["location_the_data_center"]
    assert sorted(b["entities"][0]["angles"]) == ["detail", "overhead", "wide"]
    assert all("Eisman" not in p for p in asked[0][2])   # the name never goes into the picture prompt
    assert (tmp_path / "assets" / "location_the_data_center.jpg").is_file()
    assert [e["beats"] for e in b["entities"]] == [["s1_0", "s1_1"]]
    # made once: a second build (a resume) does not ask Flow again
    ab.build({}, tmp_path, PLAN, lambda m: None)
    assert len(asked) == 1


def test_match_prefers_the_character():
    bible = {"entities": [{"id": "location_dc", "kind": "location", "words": ["data center"]},
                          {"id": "character_se", "kind": "character", "words": ["eisman"]}]}
    assert ab.match(bible, "Eisman toured the data center.")["id"] == "character_se"
    assert ab.match(bible, "A new data center opened.")["id"] == "location_dc"
    assert ab.match(bible, "Rates went up.") is None
    assert ab.match(bible, "The eismanite rock") is None   # whole words only


def test_a_place_filed_as_an_object_becomes_a_location():
    beats = [("s1", "The data center draws power."), ("s2", "Another data center opens.")]
    j = {"entities": [{"kind": "object", "name": "the data center", "words": ["data center"],
                       "look": "A large industrial building housing servers.", "beats": ["s1", "s2"]}]}
    out = ab._clean(j, beats, 8)
    assert out[0]["kind"] == "location" and out[0]["id"] == "location_the_data_center"


def test_backdrop_picks_the_location_alongside_the_character():
    b = {"entities": [{"id": "character_x", "kind": "character", "words": ["eisman"], "file": "a.jpg"},
                      {"id": "location_dc", "kind": "location", "words": ["data centers"], "file": "b.jpg"}]}
    vo = "Eisman says data centers are the bubble."
    assert ab.match(b, vo)["id"] == "character_x"
    assert ab.backdrop(b, vo)["id"] == "location_dc"
    assert ab.backdrop(b, "Eisman alone.") is None


def test_main_location_backs_a_scene_whose_line_names_no_place():
    bible = {"entities": [{"id": "character_x", "kind": "character", "words": ["eisman"], "beats": ["a", "b", "c", "d"]},
                          {"id": "location_dc", "kind": "location", "words": ["data center"], "beats": ["a", "b", "c"]},
                          {"id": "location_ny", "kind": "location", "words": ["new york"], "beats": ["d"]}]}
    assert ab.backdrop(bible, "Moody's projects a shortfall.") is None
    assert ab.main_location(bible)["id"] == "location_dc"
    assert ab.main_location({"entities": bible["entities"][2:]}) is None   # named in one beat only: not the video's place


def test_a_flow_scene_carries_the_look_of_the_bible_entity_it_names():
    bible = {"entities": [{"id": "character_x", "kind": "character", "name": "Steve Eisman", "words": ["eisman"], "look": "greying hair, glasses"},
                          {"id": "location_dc", "kind": "location", "name": "data centers", "words": ["data center"], "look": "server halls"}]}
    p = ab.with_look(bible, "Eisman says the data center boom is debt.", "A man at a desk.")
    # 2026-12-10: a real person (no picture, by rule) gets their look without their name - never a likeness request
    assert p.startswith("A man at a desk.") and "greying hair, glasses" in p and "Eisman" not in p and "data centers: server halls" in p
    assert ab.with_look(bible, "Moody's projects a shortfall.", "A chart.") == "A chart."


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
