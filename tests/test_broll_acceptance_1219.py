"""Phase B (2026-12-19): B-roll acceptance - a landed file must decode, not be black, and cover half its slot."""
from app.studio import plan_manifest as pm, media


def test_accept_media(tmp_path):
    good = tmp_path / "g.mp4"; media.ff("-f", "lavfi", "-i", "testsrc=size=320x180:rate=30:duration=3", "-pix_fmt", "yuv420p", good)
    blk = tmp_path / "b.mp4"; media.ff("-f", "lavfi", "-i", "color=c=black:size=320x180:rate=30:duration=3", "-pix_fmt", "yuv420p", blk)
    assert pm.accept_media(good, 4.0)[0]
    ok, why = pm.accept_media(good, 10.0)
    assert not ok and "slot" in why
    ok, why = pm.accept_media(blk, 3.0)
    assert not ok and "black" in why
    assert not pm.accept_media(tmp_path / "missing.mp4", 3.0)[0]
    img = tmp_path / "i.jpg"; media.ff("-f", "lavfi", "-i", "testsrc=size=320x180", "-frames:v", 1, img)
    assert pm.accept_media(img)[0]
