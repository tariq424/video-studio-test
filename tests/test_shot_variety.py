"""Owner 2026-11-29: more interesting shots (different angles, faster cuts), a real hook opening, end card, music and narrator
rotation."""
import json
import random
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import camera_moves as cm, cards, cutting, explainer, music, tts  # noqa: E402


def _tl(bgs, dur=12.0):
    return {"beats": [{"id": "s1", "start": 0, "dur": dur, "bgs": bgs}]}


def test_a_long_still_becomes_sub_shots_with_hard_cuts():
    d = _tl([{"type": "image", "src": "img/a.jpg", "from": 0, "cam": "push"}])
    cutting.split(d, 4.0, lambda s: 0)
    bgs = d["beats"][0]["bgs"]
    assert len(bgs) == 3 and [b["from"] for b in bgs] == [0, 4.0, 8.0]
    assert not bgs[0].get("cut") and all(b["cut"] for b in bgs[1:]) and not any("cam" in b for b in bgs)


def test_a_short_clip_plays_at_real_speed_with_punch_in_angles_never_slowed_or_frozen():
    d = _tl([{"type": "video", "src": "vid/a.mp4", "from": 0, "rate": 0.6, "freezeAt": 9.88, "tag": "STOCK · Pexels"}])
    cutting.split(d, 4.0, lambda s: 6.0)
    bgs = d["beats"][0]["bgs"]
    assert len(bgs) >= 3 and all(b["rate"] == 1.0 and "freezeAt" not in b for b in bgs)
    assert any(b.get("punch") for b in bgs[1:]) and all(b.get("cut") for b in bgs[1:])
    assert all((b.get("start") or 0) + 12.0 / len(bgs) <= 6.0 for b in bgs)       # never past the clip's end


def test_own_footage_slides_and_landscape_frames_are_respected():
    d = _tl([{"type": "video", "src": "v.mp4", "from": 0, "tag": "YOUR FOOTAGE"}, {"type": "image", "src": "c.png", "from": 4, "fit": "still"}])
    before = json.dumps(d)
    cutting.split(d, 2.0, lambda s: 3.0)
    assert json.dumps(d) == before
    d = _tl([{"type": "video", "src": "w.mp4", "from": 0, "fit": "frame"}], dur=8)
    cutting.split(d, 2.5, lambda s: 3.0)
    assert not any(b.get("punch") for b in d["beats"][0]["bgs"])                 # a landscape clip shown whole: cuts, no crop


def test_the_rotation_has_the_factory_shots_and_they_render_with_perspective(tmp_path):
    for m in ("low-angle", "crane-down", "hero", "spin", "pan-lr", "pull", "dolly", "tilt-down"):
        assert m in cm.ROTATION
    assert cm.keystone("low-angle", 0) > cm.keystone("low-angle", 1) > 0 and cm.keystone("push", 0.5) == 0
    img = (np.random.default_rng(1).random((720, 1280, 3)) * 255).astype(np.uint8)
    out = cm.render_framed(img, 1.0, "low-angle", tmp_path / "low.mp4", size=(640, 360))
    assert out.is_file() and out.stat().st_size > 1000


def test_the_title_card_is_three_seconds_over_the_first_picture(tmp_path):
    from PIL import Image
    pic = tmp_path / "p.jpg"; Image.new("RGB", (1920, 1080), (200, 120, 40)).save(pic)
    t = cards.title_card("Jerusalem's Hidden Gateway", pic, tmp_path / "t.jpg", "Two thinkers link an ancient gate")
    e = cards.end_card("Jerusalem's Hidden Gateway", pic, tmp_path / "e.jpg")
    px = Image.open(t).getpixel((40, 40))
    assert px[0] > px[2] + 10                                    # the picture shows through (orange-ish), not a black card
    assert e.is_file() and Image.open(e).getpixel((1700, 540)) != (14, 17, 22)
    assert explainer.TITLE_SECS == 3.0


def test_music_rotates_least_recently_used_and_grows_a_thin_mood(tmp_path, monkeypatch):
    cfg = {"music_dir": str(tmp_path), "music_min_per_mood": 0, "music_exchange": False}   # own-browser growth (Koda off)
    for n in ("a", "b", "c"):
        (tmp_path / "bed").mkdir(exist_ok=True); (tmp_path / "bed" / f"somber_{n}.mp3").write_bytes(b"x")
        music.add_to_library(cfg, tmp_path / "bed" / f"somber_{n}.mp3", "bed", "somber", "d")
    rng = random.Random(1)
    got = [music.choose(cfg, "bed", "somber", rng, lambda m: None).name for _ in range(3)]
    assert sorted(got) == ["somber_a.mp3", "somber_b.mp3", "somber_c.mp3"]          # each once before any repeats
    made = []
    from studio import music_gen
    monkeypatch.setattr(music_gen, "allowed", lambda c: True)
    monkeypatch.setattr(music_gen, "generate", lambda c, desc, out, log, evidence_dir=None: (made.append(desc), Path(out).write_bytes(b"y")))
    cfg.update(music_min_per_mood=4, music_grow_per_day=3)
    music._GEN_FAIL.clear()   # no cooldown left by an earlier failed generation
    new = music.choose(cfg, "bed", "somber", rng, lambda m: None)
    assert made and new.name.startswith("somber_") and new.name not in got and "with " in made[0]


def test_the_voicestudio_narrators_are_on_the_menu_with_a_kokoro_stand_in(monkeypatch, tmp_path):
    for v in ("vs_anchor_bass", "vs_anchor_m", "vs_anchor_f"):
        assert tts.VOICE_MENU[v]["profile"].startswith("Newsroom Anchor") and tts.VOICE_MENU[v]["kokoro"] in tts.VOICE_MENU
    calls = []
    monkeypatch.setattr(tts, "cloned_ready", lambda c: "VoiceStudio is not running")
    monkeypatch.setattr(tts, "kokoro_batch", lambda c, items, log, tag="", stop=None: calls.append(c["kokoro_voice"]))
    tts.studio_voice_batch({"kokoro_voice": "vs_anchor_bass"}, [("hello", tmp_path / "a.wav")], lambda m: None)
    assert calls == ["am_fenrir"]                                # the whole narration by one stand-in voice


def test_narrators_rotate_away_from_recent_jobs(tmp_path):
    for i, v in enumerate(("af_sarah", "am_fenrir")):
        d = tmp_path / f"2026112{i}_000000"; d.mkdir(); (d / "state.json").write_text(json.dumps({"kokoro_voice": v}))
    assert tts.recent_voices({"jobs_dir": str(tmp_path)}) == ["am_fenrir", "af_sarah"]
    assert "{recent}" in tts.PICK


def test_a_short_whose_related_link_failed_is_reopened_later(tmp_path, monkeypatch):
    from studio import youtube_main as y
    out = tmp_path / "output"; out.mkdir()
    led = {"drops": [{"n": 1, "sig": "x", "long": {"video_id": "LONG1"}, "short": {"video_id": "SHORT1", "related": None,
                                                                                    "metadata": {"title": "t #shorts"}}}]}
    (out / "youtube_main.json").write_text(json.dumps(led), encoding="utf-8")
    calls, queued = [], []
    monkeypatch.setattr(y, "_link_only", lambda cfg, mine, say: calls.append(mine["long"]["video_id"]) or True)
    monkeypatch.setattr(y, "queue", lambda *a, **k: queued.append(a))
    assert y._relink({}, tmp_path, "job", "ch", led["drops"][0], lambda m: None)
    assert calls == ["LONG1"]
    saved = json.loads((out / "youtube_main.json").read_text(encoding="utf-8"))["drops"][0]
    assert saved["short"]["related"] == "LONG1" and saved["link_tries"] == 1 and not queued
    assert y._relink({}, tmp_path, "job", "ch", saved, lambda m: None) and calls == ["LONG1"]     # already linked: nothing to do
