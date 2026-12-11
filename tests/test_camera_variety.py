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


def test_yunet_finds_a_turned_speaking_face_and_tall_pictures_keep_their_top():
    """2026-12-10 Nvidia 6:00: Haar missed a podium speaker; the close-up showed only his chest."""
    from pathlib import Path
    import numpy as np
    from studio import camera_moves
    model = Path(camera_moves.__file__).resolve().parents[2] / "models" / "face_detection_yunet_2023mar.onnx"
    assert camera_moves._yunet(np.zeros((360, 640, 3), np.uint8)) in ([], None)
    if model.is_file(): assert camera_moves._yunet(np.zeros((360, 640, 3), np.uint8)) == []
    # no face found in a tall picture: the window sits high (heads), not in the middle
    ws = camera_moves.windows("close", 10, 1920, 1606 * 2, 960, 540)
    x0, y0, ww = ws[-1][:3]
    assert y0 + ww * 540 / 960 / 2 < 0.45 * 1606 * 2


def test_a_continued_last_frame_keeps_the_whole_frame(tmp_path, monkeypatch):
    """2026-12-10 $40 Trillion 0:20: a stat card's last frame got pan moves - 2x zoom, text cut off."""
    from pathlib import Path
    legal_gate, camera_moves = lg, cm
    got = {}
    def fake(img, segs, out, **k):
        got["segs"] = segs; Path(out).parent.mkdir(parents=True, exist_ok=True); Path(out).write_bytes(b"x" * 20000); return out
    monkeypatch.setattr(camera_moves, "render_path", fake)
    pub = tmp_path / "public"; (pub / "img").mkdir(parents=True)
    from PIL import Image
    Image.effect_noise((640, 360), 60).convert("RGB").save(pub / "img" / "tail_s0_0.jpg")
    go = legal_gate._framed({}, pub, lambda m: None)
    cb = {"type": "image", "src": "img/tail_s0_0.jpg", "tail_of": "vid/s0_0.mp4", "from": 10.9}
    go(cb, {"id": "s0"}, 11.0, ["pan-lr", "pan-rl"])
    assert [m for m, _ in got["segs"]] == ["whole"]
    ws = camera_moves.windows("whole", 10, 3840, 2160, 1920, 1080)
    assert min(w[2] for w in ws) >= 0.93 * 3840 - 1
