"""Smoke-flag auto-splice (2026-12-16, job 20261215_232549)."""
import json
from pathlib import Path

import pytest

from studio import smoke_repair as sr


def test_repairable_picks_picture_bugs_only():
    flags = {"b1": [("same-picture", "x")], "b2": [("voice-whine", "y")], "b3": [{"bug": "flash"}], "end": ["flash"]}
    assert sr.repairable(flags) == ["b1", "b3"]


def _pub(tmp_path):
    pub = tmp_path / "short" / "public"; (pub / "media").mkdir(parents=True)
    for n in ("a.jpg", "b.jpg", "c.jpg"):
        (pub / "media" / n).write_bytes(b"x" * 20)
    data = {"beats": [
        {"id": "b0", "dur": 4, "vo": "harbor ships", "bgs": [{"type": "image", "src": "media/a.jpg", "tag": "GENERATED"}]},
        {"id": "b1", "dur": 4, "vo": "harbor ships again", "bgs": [{"type": "image", "src": "media/a.jpg", "tag": "GENERATED"}]},
        {"id": "b2", "dur": 4, "vo": "desert road", "bgs": [{"type": "image", "src": "media/b.jpg", "tag": "GENERATED"}]},
    ]}
    (pub / "teaser.json").write_text(json.dumps(data), encoding="utf-8")
    return pub, data


def test_pick_never_returns_a_picture_on_screen(tmp_path, monkeypatch):
    from studio import legal_gate
    pub, data = _pub(tmp_path)
    pool = [{"src": f"media/{n}", "root": pub, "type": "image", "tag": "G", "kind": "own", "beat": None, "words": set()}
            for n in ("a.jpg", "b.jpg", "c.jpg")]
    monkeypatch.setattr(legal_gate, "_extra_pool", lambda d, j, p: pool)
    used = legal_gate._on_screen(data)
    it = sr.pick(data, tmp_path, pub, "b1", used)
    assert it and it["src"] == "media/c.jpg"
    used.add("media/c.jpg")
    assert sr.pick(data, tmp_path, pub, "b1", used) is None


class _Job:
    store = {}
    def __init__(self, d): self.dir = Path(d)
    @property
    def state(self): return dict(self.store)
    def save(self, **kw): self.store.update(kw)


def test_repair_splices_and_rescans_only_fixed_beats(tmp_path, monkeypatch):
    from studio import edit, review, gpu_lock, beat_smoke, legal_gate, pipeline
    pub, data = _pub(tmp_path)
    (tmp_path / "output").mkdir(); (tmp_path / "output" / "short_final.mp4").write_bytes(b"v")
    _Job.store = {"smoke_open": {"short_final.mp4": ["b1", "b2"]}, "edit_target": "short"}
    monkeypatch.setattr(pipeline, "Job", _Job)
    scans = []
    def scan(mp4, d, log=print, only=None, report=True):
        scans.append(set(only or ()))
        return {"b1": [("same-picture", "a.jpg on b0")], "b2": [("voice-whine", "tone")]} if report is False else {}
    monkeypatch.setattr(beat_smoke, "scan", scan)
    pool = [{"src": "media/c.jpg", "root": pub, "type": "image", "tag": "G", "kind": "own", "beat": None, "words": set()}]
    monkeypatch.setattr(legal_gate, "_extra_pool", lambda d, j, p: pool)
    monkeypatch.setattr(legal_gate, "_framed", lambda cfg, p, log: (lambda cb, b, n, moves: {**cb, "src": "media/xa/framed_c.mp4"}))
    monkeypatch.setattr(edit, "kind", lambda j: "short")
    monkeypatch.setattr(edit, "workspace", lambda j, k=None: Path(j))
    monkeypatch.setattr(edit, "open_beat", lambda j, b, c, l: {"beats": {b: {"secs": 4.0}}})
    supplied, applied = [], []
    monkeypatch.setattr(review, "supply", lambda ws, b, src, tag, c, l: supplied.append((b, src)) or f"c_{b}")
    monkeypatch.setattr(edit, "apply_batch", lambda j, batch, c, l: applied.append(batch))
    import contextlib
    monkeypatch.setattr(gpu_lock, "holder", lambda desc="": contextlib.nullcontext())
    left = sr.repair(tmp_path, {"smoke_repair_on": True}, log=lambda *a: None)
    assert [b for b, _ in supplied] == ["b1"] and supplied[0][1].endswith("framed_c.mp4")
    assert applied == [[("b1", ["c_b1"], "auto")]]
    assert scans[-1] == {"b1"}                      # only the repaired beat scanned again
    assert left == {"short_final.mp4": ["b2"]}      # b2's audio bug stays for the editor
    assert _Job.store["edit_target"] == "short"


def test_repair_off_or_clean_does_nothing(tmp_path, monkeypatch):
    from studio import pipeline
    _Job.store = {"smoke_open": {"x.mp4": ["b1"]}}
    monkeypatch.setattr(pipeline, "Job", _Job)
    assert sr.repair(tmp_path, {"smoke_repair_on": False}) == {"x.mp4": ["b1"]}
    _Job.store = {}
    assert sr.repair(tmp_path, {}) == {}
