"""2026-12-10 G4 (owner: "pauses of more than a second in some places as if the video froze"): a rung's own render shorter
than its slot held its last frame 3-4 s. Now: slowed at most 1.15x, else its last frame continues as a still (camera move)."""
from app.studio import cutting


def _tl(clip_dur, slot):
    return {"beats": [{"id": "b1", "dur": slot, "bgs": [{"type": "video", "src": "media/m.mp4", "from": 0}]}]}, clip_dur


def test_slightly_short_render_is_slowed_not_frozen():
    data, d = _tl(5.0, 6.2)
    cutting.split(data, 4.0, lambda s: d, last_frame=lambda s: "img/tail.jpg")
    bgs = data["beats"][0]["bgs"]
    assert len(bgs) == 1 and bgs[0]["rate"] < 1.0
    assert 6.2 - (5.0 / bgs[0]["rate"]) <= cutting.HOLD_MAX + 0.01


def test_much_shorter_render_continues_as_a_still():
    data, d = _tl(4.0, 9.0)
    cutting.split(data, 4.0, lambda s: d, last_frame=lambda s: "img/tail.jpg")
    bgs = data["beats"][0]["bgs"]
    assert [b["type"] for b in bgs] == ["video", "image"] and bgs[1]["src"] == "img/tail.jpg"
    assert abs(bgs[1]["from"] - 3.88) < 0.01


def test_no_still_maker_keeps_the_old_hold():
    data, d = _tl(4.0, 9.0)
    cutting.split(data, 4.0, lambda s: d)
    assert data["beats"][0]["bgs"][0]["freezeAt"] == 3.88


def test_footage_pieces_stay_inside_one_source_shot():
    """G2: a 20 s source clip with its own edits at 6 s and 13 s, cut into 4 s pieces: no piece crosses 6 or 13."""
    data = {"beats": [{"id": "b1", "dur": 12.0, "bgs": [{"type": "video", "src": "media/s.mp4", "from": 0, "tag": "ARCHIVE"}]}]}
    cutting.split(data, 4.0, lambda s: 20.0, clip_cuts=lambda s: [6.0, 13.0])
    bgs = data["beats"][0]["bgs"]
    assert len(bgs) >= 2
    for i, b in enumerate(bgs):
        end = bgs[i + 1]["from"] if i + 1 < len(bgs) else 12.0
        st = b.get("start", 0.0); ln = end - b["from"]
        assert not any(st < c < st + ln for c in (6.0, 13.0)), (st, ln)


def test_source_clip_crossing_its_own_edit():
    data = {"beats": [{"id": "b1", "dur": 8.0, "bgs": [{"type": "video", "src": "media/src.mp4", "from": 0, "tag": "SOURCE · x"}]}]}
    cutting.split(data, 4.0, lambda s: 8.5, clip_cuts=lambda s: [3.0])   # no shot of 8 s: split at the edit
    bgs = data["beats"][0]["bgs"]
    assert len(bgs) == 2 and bgs[1]["cut"] and abs(bgs[1]["from"] - 3.0) < 0.01
    data = {"beats": [{"id": "b1", "dur": 4.0, "bgs": [{"type": "video", "src": "media/src.mp4", "from": 0, "tag": "SOURCE · x"}]}]}
    cutting.split(data, 4.0, lambda s: 20.0, clip_cuts=lambda s: [3.0])  # a long shot after the edit: moved into it
    b = data["beats"][0]["bgs"]
    assert len(b) == 1 and b[0]["start"] > 3.0
