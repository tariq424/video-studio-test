"""Phase B (2026-12-19): animated stills are verified (length, size, motion, not black)."""
from app.studio import animated_still as ast, media


def test_verify_good_and_bad(tmp_path):
    img = tmp_path / "i.jpg"
    media.ff("-f", "lavfi", "-i", "testsrc=size=1280x720", "-frames:v", 1, img)
    out = tmp_path / "a.mp4"; ast.render(img, 2.0, out, "push_in")
    ok, info = ast.verify(out, 2.0)
    assert ok, info
    assert not ast.verify(out, 4.0)[0]                      # wrong length for the slot
    blk = tmp_path / "b.jpg"; media.ff("-f", "lavfi", "-i", "color=c=black:size=1280x720", "-frames:v", 1, blk)
    bo = tmp_path / "b.mp4"; ast.render(blk, 2.0, bo, "push_in")
    ok, info = ast.verify(bo, 2.0)
    assert not ok and "black" in info["why"]
