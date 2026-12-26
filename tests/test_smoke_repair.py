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
    monkeypatch.setattr(review, "supply", lambda ws, b, src, tag, c, l, **kw: supplied.append((b, src)) or f"c_{b}")
    monkeypatch.setattr(edit, "apply_batch", lambda j, batch, c, l: applied.append(batch))
    import contextlib
    monkeypatch.setattr(gpu_lock, "holder", lambda desc="", **k: contextlib.nullcontext())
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


def test_explainer_flagged_shot_maps_to_its_slot(monkeypatch):
    from studio import edit
    b = {"id": "s2", "bgs": [{"src": "a"}, {"src": "a", "cut": True}, {"src": "b"}, {"src": "c"}]}
    monkeypatch.setattr(edit, "long_layout", lambda j: [{"id": f"s2_{i}", "beat": "s2", "vi": i} for i in range(3)])
    assert sr._edit_ids("job", "long", b, ["shot 2: the picture stands still for 1.2s"]) == ["s2_1"]
    assert sr._edit_ids("job", "long", b, ["shot 1: x"]) == ["s2_0"]          # a cut belongs to the slot before it
    assert sr._edit_ids("job", "long", b, ["no shot named"]) == []          # several slots, can't tell
    assert sr._edit_ids("job", "short", b, []) == ["s2"]


def test_pick_prefers_what_is_said(tmp_path, monkeypatch):
    from studio import legal_gate, short_variety as sv
    pub, data = _pub(tmp_path)
    pool = [{"src": "media/c.jpg", "root": pub, "type": "image", "tag": "G", "kind": "own", "beat": None, "words": set()},
            {"src": "media/b.jpg", "root": pub, "type": "video", "tag": "G", "kind": "own", "beat": None,
             "words": {sv._stem("harbor")}}]
    monkeypatch.setattr(sv, "_pool", lambda j, p: [])
    monkeypatch.setattr(legal_gate, "_extra_pool", lambda d, j, p: pool)
    assert sr.pick(data, tmp_path, pub, "b1", {"media/a.jpg"})["src"] == "media/b.jpg"


def test_reflagged_beat_is_undone_and_clean_ones_reapplied(tmp_path, monkeypatch):
    from studio import edit, review, gpu_lock, beat_smoke, legal_gate, pipeline, short_variety as sv
    import contextlib
    pub, data = _pub(tmp_path)
    for n in ("d.jpg", "e.jpg"): (pub / "media" / n).write_bytes(b"x" * 20)
    (tmp_path / "output").mkdir(); (tmp_path / "output" / "short_final.mp4").write_bytes(b"v")
    _Job.store = {"smoke_open": {"short_final.mp4": {"b1": [("same-picture", "x")], "b2": [("flash", "shot 0: y")]}}}
    monkeypatch.setattr(pipeline, "Job", _Job)
    monkeypatch.setattr(beat_smoke, "scan", lambda mp4, d, log=print, only=None, report=True: {"b2": [("held-frame", "z")]})
    pool = [{"src": f"media/{n}", "root": pub, "type": "image", "tag": "G", "kind": "own", "beat": None, "words": set()}
            for n in ("d.jpg", "e.jpg")]
    monkeypatch.setattr(sv, "_pool", lambda j, p: [])
    monkeypatch.setattr(legal_gate, "_extra_pool", lambda d, j, p: pool)
    monkeypatch.setattr(legal_gate, "_framed", lambda cfg, p, log: (lambda cb, b, n, moves: cb))
    monkeypatch.setattr(edit, "kind", lambda j: "short")
    monkeypatch.setattr(edit, "workspace", lambda j, k=None: Path(j))
    monkeypatch.setattr(edit, "open_beat", lambda j, b, c, l: {"beats": {b: {"secs": 4.0}}})
    monkeypatch.setattr(review, "supply", lambda ws, b, src, tag, c, l, **kw: f"c_{b}")
    calls = []
    monkeypatch.setattr(edit, "apply_batch", lambda j, batch, c, l: calls.append(("apply", [x[0] for x in batch])))
    monkeypatch.setattr(edit, "undo", lambda j, l: calls.append(("undo",)))
    monkeypatch.setattr(gpu_lock, "holder", lambda desc="", **k: contextlib.nullcontext())
    left = sr.repair(tmp_path, {}, log=lambda *a: None)
    assert calls == [("apply", ["b1", "b2"]), ("undo",), ("apply", ["b1"])]
    assert left == {"short_final.mp4": ["b2"]}


def test_short_clip_is_not_picked_for_a_longer_slot(tmp_path, monkeypatch):
    from studio import legal_gate, short_variety as sv, beat_smoke
    pub, data = _pub(tmp_path)
    pool = [{"src": "media/c.jpg", "root": pub, "type": "video", "tag": "G", "kind": "own", "beat": None, "words": set()}]
    monkeypatch.setattr(sv, "_pool", lambda j, p: [])
    monkeypatch.setattr(legal_gate, "_extra_pool", lambda d, j, p: pool)
    monkeypatch.setattr(beat_smoke, "_probe", lambda p: (1920, 1080, 3.0))
    assert sr.pick(data, tmp_path, pub, "b1", set(), secs=4.0) is None
    assert sr.pick(data, tmp_path, pub, "b1", set(), secs=2.5)["src"] == "media/c.jpg"


def _undo_setup(tmp_path, monkeypatch, after):
    from studio import edit, review, gpu_lock, beat_smoke, legal_gate, pipeline, short_variety as sv
    import contextlib
    pub, data = _pub(tmp_path)
    for n in ("d.jpg", "e.jpg"): (pub / "media" / n).write_bytes(b"x" * 20)
    (tmp_path / "output").mkdir(); (tmp_path / "output" / "short_final.mp4").write_bytes(b"v")
    _Job.store = {"smoke_open": {"short_final.mp4": {"b1": [("same-picture", "x")], "b2": [("same-picture", "y"), ("held-frame", "shot 0: y")]}}}
    monkeypatch.setattr(pipeline, "Job", _Job)
    monkeypatch.setattr(beat_smoke, "scan", lambda mp4, d, log=print, only=None, report=True: after)
    pool = [{"src": f"media/{n}", "root": pub, "type": "image", "tag": "G", "kind": "own", "beat": None, "words": set()}
            for n in ("d.jpg", "e.jpg")]
    monkeypatch.setattr(sv, "_pool", lambda j, p: [])
    monkeypatch.setattr(legal_gate, "_extra_pool", lambda d, j, p: pool)
    monkeypatch.setattr(legal_gate, "_framed", lambda cfg, p, log: (lambda cb, b, n, moves: cb))
    monkeypatch.setattr(edit, "kind", lambda j: "short")
    monkeypatch.setattr(edit, "workspace", lambda j, k=None: Path(j))
    monkeypatch.setattr(edit, "open_beat", lambda j, b, c, l: {"beats": {b: {"secs": 4.0}}})
    monkeypatch.setattr(review, "supply", lambda ws, b, src, tag, c, l, **kw: f"c_{b}")
    calls = []
    monkeypatch.setattr(edit, "apply_batch", lambda j, batch, c, l: calls.append(("apply", [x[0] for x in batch])))
    monkeypatch.setattr(edit, "undo", lambda j, l: calls.append(("undo",)))
    monkeypatch.setattr(gpu_lock, "holder", lambda desc="", **k: contextlib.nullcontext())
    return calls


def test_beat_that_only_kept_an_old_bug_is_not_undone(tmp_path, monkeypatch):
    # 2026-12-24: s2 went {same-picture, held-frame} -> {same-picture}; the undo re-rendered 3 clean beats (508 s)
    calls = _undo_setup(tmp_path, monkeypatch, {"b2": [("same-picture", "y")]})
    left = sr.repair(tmp_path, {}, log=lambda *a: None)
    assert calls == [("apply", ["b1", "b2"])]
    assert left == {"short_final.mp4": ["b2"]}


def test_past_the_budget_a_worse_beat_is_undone_without_a_second_render(tmp_path, monkeypatch):
    import time as _t
    calls = _undo_setup(tmp_path, monkeypatch, {"b2": [("flash", "new")]})
    from studio import edit
    t0 = _t.monotonic(); spliced = []
    apply = edit.apply_batch
    monkeypatch.setattr(edit, "apply_batch", lambda *a: (spliced.append(1), apply(*a)))
    monkeypatch.setattr(sr.time, "monotonic", lambda: t0 + (10_000 if spliced else 0))   # inside the budget until the splice, then far past it
    left = sr.repair(tmp_path, {"smoke_repair_budget_s": 600}, log=lambda *a: None)
    assert calls == [("apply", ["b1", "b2"]), ("undo",)]
    assert set(left["short_final.mp4"]) == {"b1", "b2"}
