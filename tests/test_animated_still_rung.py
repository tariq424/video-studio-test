from pathlib import Path
from unittest import mock

from studio import qc_repair


def test_rung_animated_still_uses_kenburns_loop(monkeypatch, tmp_path):
    still = tmp_path / "pic.jpg"
    still.write_bytes(b"x" * 2000)
    work = tmp_path / "work"
    work.mkdir()
    ctx = {"work": work, "job": tmp_path, "images": [still], "need": 4.0, "W": 640, "H": 360}

    def fake_loop(img, out, secs, size, k=0, credit=""):
        Path(out).write_bytes(b"\x00" * 12000)
        return out

    monkeypatch.setattr("studio.photos.animated_still_loop", fake_loop)
    monkeypatch.setattr("studio.qc_repair.media.ok", lambda p, *a, **k: Path(p).is_file() and Path(p).stat().st_size > 1000)

    clip, img, why = qc_repair._rung_animated_still(ctx)
    assert clip is not None
    assert "looping" in why