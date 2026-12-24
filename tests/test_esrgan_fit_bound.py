"""24 Dec (job 20261224_023036 Short b8): a 720x1280 stock clip that needed 1.5x got x4 Real-ESRGAN on all 300 frames - 13 min
of GPU - and ran past the stock rung's 15-min budget. Real-ESRGAN on a clip now only runs when it needs more than 2x and its
estimated run fits in what is left of the video's budget; otherwise Lanczos (seconds)."""
import subprocess
from pathlib import Path

from studio import grok_rung as G


def _setup(monkeypatch, tmp_path, dims, frames):
    exe = tmp_path / "realesrgan.exe"; exe.write_bytes(b"x")
    monkeypatch.setattr(G, "ESRGAN", exe)
    monkeypatch.setattr(G, "_dims", lambda p: dims)
    monkeypatch.setattr(G, "_frames", lambda p, fps: frames)
    ran = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: ran.append(a) or (_ for _ in ()).throw(RuntimeError("stop here")))
    monkeypatch.setattr(G.media, "ff", lambda *a, **k: ran.append(("ff",) + a))
    src = tmp_path / "clip.mp4"; src.write_bytes(b"x")
    G._SPENT.clear()
    return src, ran


def test_a_clip_needing_2x_or_less_takes_lanczos(monkeypatch, tmp_path):
    src, ran = _setup(monkeypatch, tmp_path, (720, 1280, 30.0), 300)
    logs = []
    assert G.upscale({}, src, tmp_path / "w", logs.append, W=1080, H=1920, job="j") is None
    assert "only 1.50x" in logs[-1] and not ran          # nothing extracted, Real-ESRGAN never started


def test_a_run_that_would_overrun_the_budget_takes_lanczos(monkeypatch, tmp_path):
    src, ran = _setup(monkeypatch, tmp_path, (480, 640, 30.0), 3000)   # needs 2.25x+, ~2600 s estimated > 600 s budget
    logs = []
    assert G.upscale({}, src, tmp_path / "w", logs.append, W=1920, H=1080, job="j") is None
    assert "would take" in logs[-1] and not ran


def test_a_small_clip_needing_more_than_2x_still_gets_real_esrgan(monkeypatch, tmp_path):
    src, ran = _setup(monkeypatch, tmp_path, (464, 832, 30.0), 180)   # a Grok clip: 2.3x, ~195 s estimated, fits
    from studio import gpu_lock
    monkeypatch.setattr(gpu_lock, "acquire", lambda *a, **k: True); monkeypatch.setattr(gpu_lock, "release", lambda *a, **k: None)
    logs = []
    G.upscale({}, src, tmp_path / "w", logs.append, W=1080, H=1920, job="j")
    assert any(r and r[0] == "ff" for r in ran)                        # frames extracted
    assert any(r and isinstance(r[0], list) and "realesrgan" in str(r[0][0]) for r in ran)   # Real-ESRGAN started
