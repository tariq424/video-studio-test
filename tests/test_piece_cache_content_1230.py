"""Dot's spec #6 (2026-12-30): cache correctness is not just speed. A plain piece was reused when a file of the same frame range
and duration existed, and a pre-drawn piece's key hashed only the timeline JSON (paths, not content): a clip re-made at the
SAME path with the SAME length kept the old picture. Keys now carry each referenced file's size + mtime, the frame size and
FPS; a change invalidates only the pieces whose slice uses that file. No render: FFmpeg / Remotion are stubbed."""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import ffassembly  # noqa: E402


def _data(pub):
    (pub / "media").mkdir(parents=True, exist_ok=True)
    for n in ("a.mp4", "b.mp4"): (pub / "media" / n).write_bytes(b"x" * 100)
    return {"beats": [{"id": "b0", "start": 0.0, "dur": 10.0, "bgs": [{"type": "video", "src": "media/a.mp4"}]},
                      {"id": "b1", "start": 20.0, "dur": 10.0, "bgs": [{"type": "video", "src": "media/b.mp4"}]}]}


def _remake(f, size=100):
    time.sleep(0.02); f.write_bytes(b"y" * size); t = time.time() + 5; os.utime(f, (t, t))


def test_slice_key_follows_the_files_it_uses_and_only_those(tmp_path):
    pub = tmp_path / "build" / "public"; d = _data(pub)
    k0a, k0b = ffassembly._slice_sig(d, 0, 299, pub), ffassembly._slice_sig(d, 600, 899, pub)
    assert ffassembly._slice_sig(d, 0, 299, pub) == k0a
    _remake(pub / "media" / "a.mp4")                       # same path, same length in the timeline, new content
    assert ffassembly._slice_sig(d, 0, 299, pub) != k0a, "a re-made clip must invalidate the pieces that show it"
    assert ffassembly._slice_sig(d, 600, 899, pub) == k0b, "pieces that do not show it stay cached"


def test_a_plain_piece_is_recut_when_its_clip_changed(tmp_path, monkeypatch):
    pub = tmp_path / "build" / "public"; d = _data(pub); wd = tmp_path / "build" / "_assembly"; wd.mkdir(parents=True)
    cuts = []
    def fake_cut(data, pub_, a, b, out, log):
        cuts.append((a, b)); Path(out).write_bytes(b"piece")
    monkeypatch.setattr(ffassembly, "cut_plain", fake_cut)
    monkeypatch.setattr(ffassembly.media, "ok", lambda p, s=0.1: Path(p).is_file())
    monkeypatch.setattr(ffassembly.media, "dur", lambda p: 10.0)
    assert ffassembly._plain_piece(d, pub, wd, 0, 299, print)[1] is None and cuts == [(0, 299)]
    ffassembly._plain_piece(d, pub, wd, 0, 299, print)
    assert cuts == [(0, 299)], "unchanged: reused"
    _remake(pub / "media" / "a.mp4")
    ffassembly._plain_piece(d, pub, wd, 0, 299, print)
    assert cuts == [(0, 299), (0, 299)], "same duration but a re-made clip: cut again"


def test_an_identical_rewrite_keeps_the_key(tmp_path):
    """Canary 20261230_082859: the explainer re-writes its title / end cards at assembly with the same bytes; the plan's
    pre-drawn pieces must still be found."""
    pub = tmp_path / "build" / "public"; d = _data(pub)
    k0 = ffassembly._slice_sig(d, 0, 299, pub)
    time.sleep(0.02); (pub / "media" / "a.mp4").write_bytes(b"x" * 100); t = time.time() + 9; os.utime(pub / "media" / "a.mp4", (t, t))
    assert ffassembly._slice_sig(d, 0, 299, pub) == k0
