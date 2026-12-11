"""2026-12-10 Joe Kent explainer 1:45: the 'directed energy weapon' still (a hooded man with a radio) fired on a beat whose
own shot was 'a woman sitting in a dim living room pressing one hand to her temple' - its narration said 'directed energy'."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import asset_bible  # noqa: E402

WEAPON = {"id": "object_directed_energy_weapon", "kind": "object", "name": "directed-energy weapon",
          "words": ["directed energy weapon", "device", "weapon"]}


def test_thing_still_only_on_a_shot_about_it():
    assert not asset_bible.shot_names(WEAPON, "A woman sitting in a dim living room pressing one hand to her temple")
    assert asset_bible.shot_names(WEAPON, "Close detail of the handheld device on a slate sill")
    assert asset_bible.shot_names(WEAPON, "")   # no written shot: the line decides


def test_people_are_not_filtered_by_the_shot():
    assert asset_bible.shot_names({"kind": "character", "words": ["kent"]}, "A government building at dusk")


def test_real_persons_look_reaches_flow_without_the_name(tmp_path):
    """2026-12-10 Joe Kent s1_4: load() dropped Heather (no picture, by rule) and with it her age - Flow drew an old woman."""
    import json
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "bible.json").write_text(json.dumps({"done": True, "entities": [
        {"id": "character_heather_kent", "kind": "character", "name": "Heather Kent", "words": ["heather", "she"],
         "look": "white American woman in her late 30s to early 40s"}]}))
    b = asset_bible.load(tmp_path)
    assert b["entities"] == []   # still no picture of her
    out = asset_bible.with_look(b, "what she assumed was a migraine", "A person standing unsteadily by a wall")
    assert "late 30s to early 40s" in out and "Heather" not in out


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
