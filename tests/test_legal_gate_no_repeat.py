"""2026-12-16 job 20261215_232549: the legal gate filled the Short's cut source runs (b2-b5) with b0's and b1's own pictures,
which were already on screen ('same-picture' in the smoke scan). A fill never brings back a picture another beat shows."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from studio import legal_gate as lg  # noqa: E402


def _beat(bid, bgs, words=("shroud", "linen", "image")):
    return {"id": bid, "dur": 20.0, "bgs": bgs, "words": [[w, 1.0 + i, 1.5 + i] for i, w in enumerate(words)]}


def _item(src, beat, words=("shrou", "linen")):
    return {"src": src, "root": "PUB", "type": "video", "tag": "GENERATED", "kind": "own", "beat": beat, "words": set(words)}


def _fix_pool(pool, pub):
    for it in pool: it["root"] = str(pub)
    return pool


def test_on_screen_counts_every_shot_not_only_fills():
    data = {"beats": [_beat("b0", [{"type": "video", "src": "media/fb/director_b0.mp4"}]),
                      _beat("b1", [{"type": "video", "src": "media/xa/plate.mp4", "still": "media/fb/b1.jpg", "legal_fill": True}])]}
    assert lg._on_screen(data) == {"media/fb/director_b0.mp4", "media/xa/plate.mp4", "media/fb/b1.jpg"}


def test_another_beats_shown_picture_is_never_pulled_in(tmp_path):
    pub = tmp_path
    data = {"beats": [_beat("b0", [{"type": "video", "src": "media/fb/director_b0.mp4"}]),
                      _beat("b1", [{"type": "video", "src": "media/fb/director_b1.mp4"}]),
                      _beat("b2", [{"type": "video", "src": "media/fb/source_b2.mp4", "tag": "SOURCE · X"}])]}
    pool = _fix_pool([_item("media/fb/director_b0.mp4", "b0"), _item("media/fb/director_b1.mp4", "b1")], pub)
    used = lg._on_screen(data)
    cb = lg._fill(data["beats"][2], 4.0, 4.0, pool, used, pub, None)
    assert cb.get("src") not in ("media/fb/director_b0.mp4", "media/fb/director_b1.mp4")   # headline / pattern instead


def test_a_fresh_picture_is_still_used_and_then_counts_as_used(tmp_path):
    pub = tmp_path
    data = {"beats": [_beat("b0", [{"type": "video", "src": "media/fb/director_b0.mp4"}]),
                      _beat("b2", [{"type": "video", "src": "media/fb/source_b2.mp4", "tag": "SOURCE · X"}])]}
    pool = _fix_pool([_item("media/fb/director_b0.mp4", "b0"), _item("media/fb/unused_scroll.mp4", "b5")], pub)
    used = lg._on_screen(data)
    first = lg._fill(data["beats"][1], 4.0, 4.0, pool, used, pub, None)
    assert first["src"] == "media/fb/unused_scroll.mp4"
    second = lg._fill(data["beats"][1], 8.0, 4.0, pool, used, pub, None)   # same beat: its pieces may go on (one camera path)
    assert second.get("src") == "media/fb/unused_scroll.mp4"
    other = lg._fill(_beat("b3", []), 0.0, 4.0, pool, used, pub, None)       # another beat: never
    assert other.get("src") not in ("media/fb/unused_scroll.mp4", "media/fb/director_b0.mp4")


def test_the_beats_own_picture_may_repeat(tmp_path):
    pub = tmp_path
    data = {"beats": [_beat("b2", [{"type": "video", "src": "media/fb/director_b2.mp4"},
                                   {"type": "video", "src": "media/fb/source_b2.mp4", "tag": "SOURCE · X", "from": 4.0}])]}
    pool = _fix_pool([_item("media/fb/director_b2.mp4", "b2")], pub)
    cb = lg._fill(data["beats"][0], 8.0, 4.0, pool, lg._on_screen(data), pub, None)
    assert cb["src"] == "media/fb/director_b2.mp4"
