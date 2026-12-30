"""Owner 2026-12-29 (job 20261229_013352, s0_1): "why did you have to make an image? could you not find his picture? i see many
of them in this same job". The pictures of Mo Gawdat in that job were frames of the source interview - another creator's video,
allowed only as short evidence snippets. Every other beat showing him fell to an AI maker (with hair; he is bald), because the
Asset Bible skipped the photo search for "the source video's own speaker". Now: when the source is another creator's video the
speaker gets an openly licensed photo (credited), and a beat whose shot names them uses it before any AI maker."""
import json
from pathlib import Path

from PIL import Image

from studio import asset_bible, conveyor, media_plan, photos, source_visuals


def _photo(tmp_path):
    p = tmp_path / "gawdat.jpg"; Image.new("RGB", (1200, 800), (90, 80, 70)).save(p)
    return {"path": str(p), "title": "Mo Gawdat", "creator": "Someone", "license": "by", "license_version": "2.0",
            "url": "https://commons.wikimedia.org/wiki/File:Mo_Gawdat.jpg"}


def _setup(tmp_path, monkeypatch, own):
    job = tmp_path / "20261229_013352"; (job / "assets").mkdir(parents=True)
    monkeypatch.setattr(source_visuals, "own", lambda j: own)
    monkeypatch.setattr(media_plan, "source_speakers", lambda j: ["Mo Gawdat"])
    monkeypatch.setattr(media_plan, "is_source_speaker", lambda n, sp: n in sp)
    calls = []
    monkeypatch.setattr(photos, "find", lambda cfg, subj, d, log, want=1: (calls.append(subj["name"]), [_photo(tmp_path)])[1])
    return job, calls


def test_another_creators_speaker_gets_a_licensed_photo(tmp_path, monkeypatch):
    job, calls = _setup(tmp_path, monkeypatch, own=False)
    from studio import faces
    monkeypatch.setattr(faces, "snapshots", lambda *a, **k: (_ for _ in ()).throw(AssertionError("frames of another creator's video")))
    monkeypatch.setattr(faces, "who", lambda *a, **k: None)
    ents = [{"id": "character_mo_gawdat", "kind": "character", "name": "Mo Gawdat"}]
    log = []
    asset_bible.real_people({"legal_sources": True}, job, ents, log.append)
    assert calls == ["Mo Gawdat"]
    e = ents[0]
    assert e["real"] == "photo" and (job / e["file"]).is_file() and e.get("credit")


def test_own_video_speaker_still_uses_the_source(tmp_path, monkeypatch):
    job, calls = _setup(tmp_path, monkeypatch, own=True)
    ents = [{"id": "character_mo_gawdat", "kind": "character", "name": "Mo Gawdat"}]
    asset_bible.real_people({"legal_sources": True}, job, ents, lambda *_: None)
    assert calls == []


def test_beat_naming_the_person_uses_the_photo_before_any_maker(tmp_path, monkeypatch):
    job = tmp_path / "j"; (job / "assets").mkdir(parents=True)
    pic = job / "assets" / "character_mo_gawdat.jpg"; Image.new("RGB", (1200, 800), (90, 80, 70)).save(pic)
    bible = {"entities": [{"id": "character_mo_gawdat", "kind": "character", "name": "Mo Gawdat", "real": "photo",
                           "file": "assets/character_mo_gawdat.jpg", "credit": "Photo: Mo Gawdat by Someone, CC BY 2.0",
                           "tag": "Someone / CC BY"}]}
    monkeypatch.setattr(asset_bible, "load", lambda j: bible)
    seen = {}
    def run(c, p, source, late=False, check=True):
        seen.update(pic=p, source=source, check=check); return c["out"], f"animated still (pan) from {source}"
    monkeypatch.setattr(conveyor, "_run_animated_still", run)
    c = {"cfg": {}, "job": job, "bid": "s0_1", "out": job / "o.mp4", "log": lambda *_: None,
         "shot": "Mo Gawdat, a middle-aged man, seated in a podcast studio", "vo": "Five hundred billion dollars."}
    out, why = conveyor._r_animated_still(c)
    assert out and seen["pic"] == pic and seen["source"] == "photo" and seen["check"] is False
    assert c["credit"].startswith("Photo: Mo Gawdat") and c["ai"] is False and "licensed photo of Mo Gawdat" in why
    # a beat that does not show him is untouched
    c2 = dict(c, shot="A data center at night", bid="s0_2")
    from studio import animated_still
    monkeypatch.setattr(animated_still, "find_landed_image", lambda *a, **k: (None, None))
    out2, why2 = conveyor._r_animated_still(c2)
    assert out2 is None
