"""DOTRECOVERY20270101T0150 (job 20261231_213933: 22 min of frame QC re-checked beats the conveyor had already checked): the
final technical / story QC looks only at beats that changed after assembly (smoke-flagged); none changed -> skipped."""
import json

from app.studio import pipeline, qc, storyqc


def _job(tmp_path):
    t = tmp_path / "short" / "public"; t.mkdir(parents=True)
    (t / "teaser.json").write_text(json.dumps({"beats": [{"id": "b0", "start": 0, "dur": 5}, {"id": "b10", "start": 114.5, "dur": 5}]}))
    return tmp_path


def test_changed_spans(tmp_path):
    j = _job(tmp_path); mp4 = j / "output" / "X_short.mp4"
    assert pipeline.changed_spans(j, mp4, {}) == []
    assert pipeline.changed_spans(j, mp4, {"X_short.mp4": ["b10"]}) == [(114.5, 119.5)]
    assert pipeline.changed_spans(j, mp4, {"X_short.mp4": ["zz"]}) is None   # cannot place it: check everything


def test_story_rounds_skip_when_nothing_changed(monkeypatch):
    monkeypatch.setattr(storyqc, "check", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no full pass")))
    assert storyqc.rounds("x.mp4", {}, ".", print, lambda: False, True, True, None, None, first_only=[]) == []


def test_qc_part_samples_only_inside_the_changed_spans(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(qc.media, "dur", lambda p: 150.0)
    monkeypatch.setattr(qc.media, "ff", lambda *a, **k: seen.append(float(a[1])))
    monkeypatch.setattr(qc, "_judge_frame", lambda cfg, img: {"state": "ok", "prob": "", "raw": ""})
    p = tmp_path / "v.mp4"; p.write_bytes(b"x" * 100)
    try: qc.qc_part(p, {}, print, every=4.0, spans=[(114.5, 119.5)])
    except Exception: pass
    assert seen and all(114.0 <= t <= 120.0 for t in seen)
    seen.clear(); assert qc.qc_part(p, {}, print, every=4.0, spans=[]) == p and not seen
