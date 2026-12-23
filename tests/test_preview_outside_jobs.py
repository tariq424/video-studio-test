"""Remotion renders of a workspace outside the jobs folder (the rung smoke) used to fail with
"... is not in the subpath of <jobs_dir>": their media now comes from a throwaway local server."""
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
for p in (str(APP), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from studio import config, review  # noqa: E402


def _jobs(monkeypatch, tmp_path):
    jobs = tmp_path / "jobs"; jobs.mkdir()
    monkeypatch.setattr(config, "load", lambda: {"jobs_dir": str(jobs)})
    return jobs


def test_in_jobs(monkeypatch, tmp_path):
    jobs = _jobs(monkeypatch, tmp_path)
    assert review._in_jobs(jobs / "20261223_000000" / "short")
    assert not review._in_jobs(tmp_path / "smoke" / "physics")


def test_dir_server_serves_the_workspace_and_urlify_uses_it(tmp_path):
    sd = tmp_path / "smoke" / "physics"; (sd / "graphics").mkdir(parents=True)
    (sd / "graphics" / "a.png").write_bytes(b"PNGDATA")
    with review._DirServer(sd) as srv:
        bg = review._urlify({"src": "graphics/a.png", "layers": ["graphics/a.png"]}, sd, srv.base)
        assert bg["src"] == srv.base + "graphics/a.png" and bg["layers"] == [srv.base + "graphics/a.png"]
        with urllib.request.urlopen(bg["src"], timeout=5) as r:
            assert r.read() == b"PNGDATA" and r.headers["Access-Control-Allow-Origin"] == "*"


def test_remotion_outside_jobs_no_longer_raises_subpath(monkeypatch, tmp_path):
    _jobs(monkeypatch, tmp_path)
    sd = tmp_path / "smoke" / "physics"; sd.mkdir(parents=True)
    (sd / "x.png").write_bytes(b"X")
    seen = {}

    class P:
        returncode = 0; stdout = ""; stderr = ""

    def fake_run(cmd, **kw):
        pf = next(c for c in cmd if str(c).startswith("--props=")).split("=", 1)[1]
        props = json.loads(Path(pf).read_text(encoding="utf-8"))
        seen["src"] = props["bg"]["src"]
        with urllib.request.urlopen(seen["src"], timeout=5) as r:   # the server is up during the render
            seen["body"] = r.read()
        Path(cmd[5]).write_bytes(b"out")
        return P()

    monkeypatch.setattr(review, "_bundle", lambda log: (tmp_path, tmp_path / "bundle"))
    monkeypatch.setattr(review, "_fsize", lambda sd: (1920, 1080))
    monkeypatch.setattr(review.subprocess, "run", fake_run)
    from studio import short
    monkeypatch.setattr(short, "_npx", lambda: "npx")
    monkeypatch.setattr(short, "_gl", lambda cfg: "angle")
    out = review._remotion(sd, {"src": "x.png"}, 1, tmp_path / "o" / "raw.mp4", {}, print, frames=(0, 29))
    assert out.exists() and seen["body"] == b"X" and seen["src"].startswith("http://127.0.0.1:")
