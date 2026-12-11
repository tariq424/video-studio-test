"""2026-12-10 (owner: "this kind of cut makes no sense and in this video you only do zooms"): face stills got only four zoom
moves and, with OpenCV 5's missing cv2.data cascades, no face box - so the tight end cut heads off."""
import numpy as np
from app.studio import camera_moves as cm, legal_gate as lg


class _Fake:
    def detectMultiScale(self, g, *a, **k):
        return [(100, 60, 60, 60), (400, 50, 60, 60)]


def test_faces_box_uses_bundled_cascade(monkeypatch):
    from app.studio import reframe
    monkeypatch.setattr(reframe, "_cascade", lambda: _Fake())
    monkeypatch.setattr(cm, "_FACES", [None])
    box = cm.faces_box(np.zeros((640, 640, 3), np.uint8))
    assert box is not None and box[1] < 0.1   # both heads inside, top of the box above the faces


def test_face_pool_is_not_only_zooms():
    kinds = {cm.MOVES[m][2] for m in lg.FACE_MOVES}
    assert {"pan", "low", "tilt", "crane", "hero"} <= kinds
    assert "spin" not in lg.FACE_MOVES and "overhead" not in lg.FACE_MOVES


def test_tight_end_keeps_every_head():
    box = (0.08, 0.10, 0.89, 0.64)
    for mv in lg.FACE_MOVES:
        for x0, y0, ww, _a in cm.windows(mv, 20, 3840, 3840, 1920, 1080, box=box):
            wh = ww * 1080 / 1920
            assert y0 <= box[1] * 3840 + 1, mv                                   # every head in frame
            if wh >= (box[3] - box[1]) * 3840: assert y0 + wh >= box[3] * 3840 - 1, mv


def test_ai_renditions_of_people_on_by_default(monkeypatch, tmp_path):
    from app.studio import people, lookalike, asset_bible, config
    monkeypatch.setattr(config, "load", lambda: {"ai_renditions_of_people": True})
    assert people.renditions_ok() and lookalike.flagged(tmp_path) == {}
    bible = {"entities": [{"id": "jensen", "kind": "character", "name": "Jensen Huang", "words": ["jensen"], "look": "black leather jacket"}]}
    p = asset_bible.with_look(bible, "Jensen walks on stage", "A keynote stage.")
    assert "not a likeness" not in p and "black leather jacket" in p
    # the content-policy gate stays on: no invented arrest of a real person
    assert "handcuff" not in people.policy_safe("Jensen Huang in handcuffs, being arrested. A courthouse.").lower()
    monkeypatch.setattr(config, "load", lambda: {"ai_renditions_of_people": False})
    assert not people.renditions_ok()


def test_punch_in_never_cuts_a_face():
    from app.studio import cutting
    face = [(0.42, 0.10, 0.58, 0.35)]                       # a head near the top
    assert not cutting.keeps_faces({"s": 1.42, "x": 0.5, "y": 0.9}, face)   # window low: head cut
    assert cutting.keeps_faces({"s": 1.26, "x": 0.5, "y": 0.0}, face)
    data = {"beats": [{"id": "b", "dur": 12.0, "bgs": [{"type": "video", "src": "m.mp4", "from": 0, "tag": "STOCK · x"}]}]}
    cutting.split(data, 4.0, lambda s: 5.0, faces=lambda s: [(0.0, 0.0, 1.0, 0.9)])   # a face filling the frame: no punch at all
    assert not any(b.get("punch") for b in data["beats"][0]["bgs"])
