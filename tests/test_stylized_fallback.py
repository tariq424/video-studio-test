"""owner 2026-12-14: keep trying other visual mediums (STAGE, a stylized sketch / woodcut) before a card, and a card is never black."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from PIL import Image, ImageStat  # noqa: E402

from studio import cards, conveyor, photos, qc_repair, rungs, stylized  # noqa: E402
from studio.rung_walk import walk_names  # noqa: E402


def test_style_by_scene():
    assert stylized.style_of("Union soldiers march past a burning farmhouse in 1864") == "woodcut"
    assert stylized.style_of("the judge reads the verdict to a packed courtroom crowd") == "court"
    assert stylized.style_of("a container ship in a storm at sea") == "editorial"
    p, st = stylized.prompt("a container ship in a storm at sea")
    assert p.startswith(stylized.STYLES["editorial"]) and "container ship" in p and "No words" in p


def test_conveyor_tries_stage_then_stylized_before_the_card():
    made = conveyor.chain({}, {"look": "made", "shot": "a container ship at sea"})   # 2026-12-16: stock right after source
    assert made[-1] == "stylized" and made.index("stock") < made.index("stage") < made.index("stylized")   # owner 12-26: stylized last
    sp = conveyor.chain({}, {"look": "specific", "subject": "x", "shot": "a jetliner"})
    assert sp[-1] == "stylized" and sp.index("stage") < sp.index("custom_code") < sp.index("stylized")
    hist = conveyor.chain({}, {"look": "made", "shot": "Roman legions crossing the Rhine"})
    assert hist.index("stylized") < hist.index("stage")


def test_shared_ladder_has_stylized_just_before_the_card():
    names = list(rungs.SHARED_RUNG_NAMES)
    assert names.index("animated_still") == names.index("card") - 1
    assert names.index("stylized") == names.index("animated_still") - 1
    assert "stylized" not in rungs.PICTURE_RUNGS            # a fallback, never an early picture maker
    reg = [n for n, _ in qc_repair.RUNGS]
    assert reg.index("stylized") < reg.index("card")
    w = walk_names("a quiet harbour at dawn")
    assert w.index("threejs") < w.index("stylized") < w.index("animated_still") < w.index("card")
    h = walk_names("the 18th century slave ships leaving the harbour")
    assert h.index("stylized") < h.index("threejs")


def _bright(p):
    return sum(ImageStat.Stat(Image.open(p).convert("L")).mean)


def test_card_with_no_picture_anywhere_is_not_black(tmp_path, monkeypatch):
    monkeypatch.setattr(cards, "stage_frame", lambda *a, **k: None)   # STAGE unavailable: the lit gradient
    data = {"beats": [{"id": "b1", "bgs": [{"type": "graphic", "g": {"kind": "headline", "text": "No picture here"}}]}]}
    assert cards.cards_over_pictures(data, tmp_path, size=(540, 960)) == 1
    bg = data["beats"][0]["bgs"][0]
    assert bg["type"] == "image" and _bright(tmp_path / bg["src"]) > 30


def test_headline_clip_is_not_black(tmp_path, monkeypatch):
    monkeypatch.setattr(cards, "stage_frame", lambda *a, **k: None)
    monkeypatch.setattr(photos, "kenburns", lambda png, out, *a, **k: out)
    photos.headline_clip("A headline", "", str(tmp_path / "c.mp4"), 3.0, (640, 360))
    assert _bright(tmp_path / "c.png") > 30
    still = tmp_path / "prev.jpg"; Image.new("RGB", (640, 360), (200, 120, 40)).save(still)
    photos.headline_clip("A headline", "", str(tmp_path / "d.mp4"), 3.0, (640, 360), still=still)
    assert _bright(tmp_path / "d.png") > 30


def test_card_over_a_dark_picture_is_lifted(tmp_path):
    dark = tmp_path / "dark.jpg"; Image.new("RGB", (640, 360), (20, 18, 16)).save(dark)
    out = tmp_path / "card.jpg"
    cards.title_card("Over a dark picture", dark, out, size=(640, 360))
    assert _bright(out) > 45
