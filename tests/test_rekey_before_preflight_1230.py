"""2026-12-30 (quick job 20261229_231457): the plan stage pre-drew 6 of 6 Short cards, but assembly found 5. sanitize_timeline
clamped each clip's freezeAt from its measured duration, THEN the asset gate re-keyed 3 sparse-keyframe clips (new duration).
The second build measured the re-keyed files, freezeAt changed, the slice's signature changed, and the drawing was lost.
Clips are re-keyed before they are measured, so every build of the same timeline is identical."""
import copy
from pathlib import Path

from app.studio import asset_gate, render_media


def _data():
    return {"beats": [{"id": "b5", "start": 0, "dur": 19.7,
                       "bgs": [{"type": "video", "src": "media/fb/director_b5.mp4", "from": 0.0, "rate": 1.0, "freezeAt": 6.0}]}]}


def test_two_builds_of_the_same_timeline_get_the_same_freeze(tmp_path, monkeypatch):
    pub = tmp_path / "short" / "public"; (pub / "media" / "fb").mkdir(parents=True)
    clip = pub / "media" / "fb" / "director_b5.mp4"; clip.write_bytes(b"x" * 20000)
    keyed = set()
    monkeypatch.setattr(render_media, "inspect_video",
                        lambda p: {"duration": 6.042 if Path(p).name in keyed else 5.92, "fps": 24.0, "frames": 145})
    monkeypatch.setattr(asset_gate, "_needs_rekey", lambda p, gap=2.0: Path(p).name not in keyed)
    monkeypatch.setattr(asset_gate, "_rekey", lambda p, log: keyed.add(Path(p).name) or True)
    monkeypatch.setattr(asset_gate, "_moov_at_end", lambda p: False)
    monkeypatch.setattr(render_media, "still_of_clip", lambda root, src: None)
    first = render_media.sanitize_timeline(copy.deepcopy(_data()), pub, lambda *_: None)
    second = render_media.sanitize_timeline(copy.deepcopy(_data()), pub, lambda *_: None)
    assert keyed == {"director_b5.mp4"}
    assert first["beats"][0]["bgs"][0]["freezeAt"] == second["beats"][0]["bgs"][0]["freezeAt"]
