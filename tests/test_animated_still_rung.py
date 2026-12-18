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


def test_animated_still_registered_in_qc_repair_rungs():
    names = [n for n, _ in qc_repair.RUNGS]
    assert "animated_still" in names
    assert names.index("animated_still") == names.index("card") - 1


def test_fit_short_clip_uses_animated_still_not_freeze(monkeypatch, tmp_path):
    short = tmp_path / "short.mp4"
    short.write_bytes(b"\x00" * 5000)
    out = tmp_path / "fit.mp4"
    loops = []

    def fake_loop(img, dest, secs, size, k=0, credit=""):
        loops.append((secs, size))
        Path(dest).write_bytes(b"\x00" * 8000)
        return dest

    monkeypatch.setattr(qc_repair.media, "dur", lambda p: 1.0)
    monkeypatch.setattr(qc_repair.media, "ff", lambda *a, **k: None)
    monkeypatch.setattr("studio.photos.animated_still_loop", fake_loop)
    monkeypatch.setattr(qc_repair.media, "ok", lambda p, *a, **k: Path(p).is_file())

    qc_repair.fit(short, 4.0, 640, 360, 30.0, out)
    assert loops and loops[0][0] == 4.0