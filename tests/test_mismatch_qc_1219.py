"""Phase B (2026-12-19): a finished beat whose picture scores 0/3 against its narration is flagged and queued for revisit."""
import json
from app.studio import mismatch_qc as mq, conveyor, media, edit


def test_mismatch_flagged_and_unchecked_never_passes(tmp_path, monkeypatch):
    job = tmp_path / "job"; (job / "output").mkdir(parents=True); pub = job / "short" / "public"; pub.mkdir(parents=True)
    media.ff("-f", "lavfi", "-i", "testsrc=size=320x180:rate=30:duration=4", "-pix_fmt", "yuv420p", job / "output" / "short_x.mp4")
    tz = {"beats": [{"id": "b0", "start": 0.0, "words": [["mules", 0.1], ["haul", 0.4], ["heavy", 0.7], ["loads", 1.0]]},
                    {"id": "b1", "start": 2.0, "words": [["donkeys", 0.1], ["thrive", 0.4], ["in", 0.6], ["deserts", 0.9]]}]}
    (pub / "teaser.json").write_text(json.dumps(tz), encoding="utf-8")
    monkeypatch.setattr(edit, "short_frames", lambda t: ([("b0", 0, 60), ("b1", 60, 120)], 120))
    def fake_check(cfg, img, said, shot, dl, strict, log, need=None, meta=None, **k):
        if "mules" in said: meta.update(score=0, seen="a fluffy dog in a park"); return False, "fit 0"
        meta.update(unverified=True); return True, "vision check unavailable"
    monkeypatch.setattr(conveyor, "_check", fake_check)
    planted = []
    from app.studio import revisit
    monkeypatch.setattr(revisit, "plant", lambda job, **kw: planted.append(kw))
    res = mq.run({}, job, log=lambda *_: None)
    assert [r["bid"] for r in res["short_x.mp4"]] == ["b0"] and "dog" in res["short_x.mp4"][0]["seen"]
    rep = json.loads((job / "qc" / "mismatch.json").read_text(encoding="utf-8"))
    assert rep["checked"] == 1 and rep["unchecked"] == 1
    assert planted and planted[0]["failure_class"] == "vision_mismatch"
