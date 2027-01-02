"""Owner 2027-01-01: the scrubber under a finished video shows a thumbnail strip - one frame of the finished cut per beat,
clickable to jump there (served by /api/jobs/<id>/edit/thumb/<bid>, cached per output file)."""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))


def _job(tmp_path, monkeypatch, state):
    import server
    monkeypatch.setattr(server.studio, "job", lambda jid: type("J", (), {"dir": tmp_path, "state": state})())
    return server.app.test_client()


def test_a_beat_thumb_is_a_frame_of_the_finished_cut(tmp_path, monkeypatch):
    vid = tmp_path / "output" / "final.mp4"; vid.parent.mkdir()
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=10:duration=3",
                    "-pix_fmt", "yuv420p", str(vid)], check=True)
    c = _job(tmp_path, monkeypatch, {"output": "output/final.mp4"})
    r = c.get("/api/jobs/J/edit/thumb/s1_0?t=1.5&cut=long")
    assert r.status_code == 200 and r.data[:2] == b"\xff\xd8"          # a JPEG
    cached = list((tmp_path / "edit_thumbs").glob("long_*_s1_0_15.jpg"))
    assert len(cached) == 1
    assert c.get("/api/jobs/J/edit/thumb/s1_0?t=1.5&cut=long").status_code == 200   # served from the cache
    assert len(list((tmp_path / "edit_thumbs").glob("*.jpg"))) == 1


def test_bad_input_and_no_video_are_refused(tmp_path, monkeypatch):
    c = _job(tmp_path, monkeypatch, {})
    assert c.get("/api/jobs/J/edit/thumb/..%2Fx?t=1&cut=long").status_code in (400, 404)
    assert c.get("/api/jobs/J/edit/thumb/s1_0?t=abc&cut=long").status_code == 400
    assert c.get("/api/jobs/J/edit/thumb/s1_0?t=1&cut=short").status_code == 404


def test_the_scrubber_draws_the_strip():
    s = (Path(__file__).resolve().parents[1] / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert 'data-testid="scrub-thumbs"' in s and "/edit/thumb/${b.id}" in s and "'.sc-seg,.sc-bn,.sc-th'" in s
