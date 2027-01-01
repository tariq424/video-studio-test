"""Job 20261231_155900 (owner 2026-12-31): a beat that opens with a source snippet keeps its credit label (chip_<hash>.png)
in build/conveyor/work/<bid>/. find_landed_image took that label as "the still the makers landed": s5_1 zoomed the label for
32 s, and on s5_4 / s5_5 it hid the makers' real picture. Only pictures a maker wrote count."""
from pathlib import Path

from PIL import Image

from app.studio import animated_still as ast


def _img(p, color=(90, 120, 160)):
    p.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (640, 360), color).save(p, quality=95)
    return p


def _work(tmp_path, bid="s5_1"):
    return tmp_path / "build" / "conveyor" / "work" / bid


def test_a_credit_label_alone_is_never_a_landed_still(tmp_path):
    w = _work(tmp_path)
    _img(w / "chip_9864cd387e.png", (0, 0, 0))
    (w / "snippet.mp4").write_bytes(b"x" * 2000)
    pic, src = ast.find_landed_image(tmp_path, "s5_1")
    assert pic is None, f"took {pic} ({src})"


def test_the_makers_still_wins_over_a_credit_label(tmp_path):
    w = _work(tmp_path, "s5_4")
    _img(w / "chip_9864cd387e.png", (0, 0, 0))
    _img(w / "maker.jpg")
    (w / "maker_name.txt").write_text("cloudflare", encoding="utf-8")
    pic, src = ast.find_landed_image(tmp_path, "s5_4")
    assert pic is not None and pic.name == "maker.jpg"
    assert "Cloudflare" in src


def test_other_rungs_rejected_renders_are_not_landed_stills(tmp_path):
    w = _work(tmp_path, "s5_5")
    _img(w / "stage.jpg"); _img(w / "custom_code.jpg"); _img(w / "_gate_1.jpg")
    pic, _ = ast.find_landed_image(tmp_path, "s5_5")
    assert pic is None


def test_the_recorded_landed_still_is_used_first(tmp_path):
    w = _work(tmp_path, "s6_0")
    still = _img(w / "makers" / "imagebot" / "s6_0.jpg")
    _img(w / "maker.jpg", (10, 10, 10))
    (w / "landed_still.txt").write_text(str(still), encoding="utf-8")
    (w / "maker_name.txt").write_text("ImageBot", encoding="utf-8")
    pic, src = ast.find_landed_image(tmp_path, "s6_0")
    assert pic == still and "ImageBot" in src


def test_a_still_deep_in_the_makers_folder_is_found(tmp_path):
    w = _work(tmp_path, "s6_1")
    still = _img(w / "makers" / "bing" / "out.jpg")
    pic, src = ast.find_landed_image(tmp_path, "s6_1")
    assert pic == still and "Bing" in src
