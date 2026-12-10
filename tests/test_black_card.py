"""2026-12-09 (job 20261209_164758): a 32x18 brightness average called a dark-mode diagram "black" -> 6 cards; and the
card fallback put words on a near-black screen. Black = dark AND no edges; a card always has a picture or a lit gradient."""
import subprocess, sys
from pathlib import Path
from PIL import Image, ImageStat

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from studio import explainer, cards  # noqa: E402

DIAGRAM = ROOT / "tests" / "fixtures" / "dark_diagram.jpg"   # frame of the FFmpeg pipeline diagram that became a card


def _clip(tmp, src_img=None, color="black"):
    out = tmp / ("d.mp4" if src_img else "b.mp4")
    inp = ["-loop", "1", "-i", str(src_img)] if src_img else ["-f", "lavfi", "-i", f"color={color}:s=640x360"]
    subprocess.run(["ffmpeg", "-v", "error", "-y", *inp, "-t", "2", "-r", "10", "-pix_fmt", "yuv420p", "-vf", "scale=640:360", str(out)],
                   check=True, timeout=60)
    return out


def test_dark_diagram_is_content_not_black(tmp_path):
    assert not explainer._blank_image(DIAGRAM)
    assert not explainer._blank_video(_clip(tmp_path, DIAGRAM), 2.0)


def test_real_black_is_still_black(tmp_path):
    blk = tmp_path / "k.png"; Image.new("RGB", (640, 360), (0, 0, 0)).save(blk)
    flat = tmp_path / "g.png"; Image.new("RGB", (640, 360), (90, 90, 90)).save(flat)
    assert explainer._blank_image(blk) and explainer._blank_image(flat)
    assert explainer._blank_video(_clip(tmp_path), 2.0)


def test_card_without_any_picture_is_never_black():
    im = cards._abstract(1920, 1080, seed=3)
    assert ImageStat.Stat(im.convert("L")).mean[0] > 30


def _job(tmp_path):
    job = tmp_path / "job"; (job / "stills").mkdir(parents=True); (job / "charts").mkdir()
    pub = job / "build" / "public"; pub.mkdir(parents=True)
    return job, pub


def test_fallback_card_uses_previous_picture(tmp_path, monkeypatch):
    job, pub = _job(tmp_path)
    Image.new("RGB", (640, 360), (200, 120, 40)).save(job / "stills" / "s0_0.jpg")
    prev, me = {"id": "s0_0", "type": "still"}, {"id": "s0_1", "type": "still"}
    seen = {}
    monkeypatch.setattr(cards, "title_card", lambda text, still, out, sub="": (seen.update(still=still), Image.new("RGB", (8, 8)).save(out)))
    bg = explainer._fallback_card(job, pub, me, {"visuals": [prev, me]}, 4.0, lambda *_: None, "words", "clip is black")
    assert bg["type"] == "image" and Path(seen["still"]).name == "s0_0.jpg"


def test_fallback_card_stage_then_gradient(tmp_path, monkeypatch):
    job, pub = _job(tmp_path)
    from studio import stage_rung, config
    monkeypatch.setattr(config, "load", lambda: {"card_stage_bg": True})
    calls = []
    monkeypatch.setattr(stage_rung, "render_pattern", lambda *a, **k: calls.append(1) or None)   # STAGE unavailable
    me = {"id": "s0_7", "type": "still"}
    lines = []
    bg = explainer._fallback_card(job, pub, me, {"visuals": [me]}, 4.0, lines.append, "words", "clip is black")
    assert calls and bg["type"] == "image" and "abstract gradient" in lines[-1]
    im = Image.open(job / "charts" / "_card_s0_7.jpg")
    assert ImageStat.Stat(im.convert("L")).mean[0] > 30


def test_source_frame_is_not_the_card_background(tmp_path, monkeypatch):
    job, pub = _job(tmp_path)
    (job / "vid").mkdir(); Image.new("RGB", (640, 360), (200, 120, 40)).save(job / "stills" / "s0_0.jpg")
    src = {"id": "s0_0", "type": "still", "stock_src": "source"}
    me = {"id": "s0_1", "type": "still"}
    seen = {}
    from studio import stage_rung, config
    monkeypatch.setattr(config, "load", lambda: {"card_stage_bg": False})
    monkeypatch.setattr(cards, "title_card", lambda text, still, out, sub="": (seen.update(still=still), Image.new("RGB", (8, 8)).save(out)))
    explainer._fallback_card(job, pub, me, {"visuals": [src, me]}, 4.0, lambda *_: None, "w", "x")
    assert seen["still"] is None   # another creator's frame never backs our card (legal) -> gradient


def test_drawn_card_is_not_near_black():
    tsx = (ROOT / "remotion" / "src" / "Backdrops.tsx").read_text(encoding="utf-8")
    head = tsx[tsx.index("export const HeadlineBackdrop"):][:1500]
    assert "#070a12" not in head and "radial-gradient" in head
