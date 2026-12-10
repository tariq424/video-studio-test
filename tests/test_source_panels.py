"""Gemini judge 2026-12-06, AI reckoning Short: the source channel's own burned-in graphics under narration about something
else (1:50 'THE FALL OF AI-RELATED SHARES', 2:48 a 1900 farm-workforce box), and STAGE floor labels running into each other
(0:00 'BIG TECHTECH'). Pinned here; beat_smoke.CATALOG 'source-panel' keeps catching the first."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from studio import beat_smoke, scene_beats, source_panels as sp  # noqa: E402

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _pre_legal(monkeypatch):
    """These pin the pre-2026-12-07 behaviour of other modules; the legal gate (test_legal_gate.py) is tested on its own."""
    from studio import legal_gate
    monkeypatch.setattr(legal_gate, "enforce", lambda *a, **k: 0.0)
    monkeypatch.setattr(legal_gate, "manifest", lambda *a, **k: {})


FARM = ("In 1900, about 41% of the US workforce worked in agriculture, and in 1920 about 30% of Americans lived on farms.")
SHARES = "THE FALL OF AI-RELATED SHARES IN 2026: Chip stocks - More than 40%, Neo-clouds - More than 70%"


def test_matching_reads_numbers_and_words():
    assert not sp.matches(FARM, "Cembalest's call: shift out of the AI-only portfolio and into security and resilience")
    assert not sp.matches(SHARES, "They're climbing, like corporate credit-card rates while you keep spending")
    assert sp.matches(SHARES, "Markets already took a beating: semiconductors down forty percent")       # a shared number
    assert sp.matches("CREDIT SPREAD 1.5 percentage points", "The warning sign is in credit spreads")  # one word, short box


def _words(text, start=0.0, step=0.4):
    return [[w, start + i * step, start + i * step + 0.3] for i, w in enumerate(text.split())]


class FakeReader:
    """Source seconds 10-19 show the farm box; the rest is clean."""
    def __init__(self): self.reads = []
    def at(self, s): self.reads.append(s); return FARM if 10 <= s < 19 else ""


def test_plan_leaves_out_a_mismatched_graphic_and_keeps_the_length():
    words = _words("shift out of the AI-only portfolio into security and resilience defense supply chains " * 6)
    pieces, dropped = sp.plan(FakeReader(), 4.0, 20.0, words, 0.0, [], 600.0)
    assert dropped and all(a >= 9 and e <= 22 for a, e, _ in dropped)
    assert sum(e - a for a, e in pieces) >= 19.5
    assert pieces[0][0] == 4.0 and len(pieces) == 2   # one jump cut over the box


def test_plan_keeps_a_graphic_the_narration_talks_about():
    words = _words("in 1900 about forty one percent of workers were on farms in agriculture " * 6)
    pieces, dropped = sp.plan(FakeReader(), 4.0, 20.0, words, 0.0, [], 600.0)
    assert not dropped and pieces == [(4.0, 24.0)]


def test_plan_never_runs_into_the_next_beats_moment_and_grows_back():
    words = _words("shift into security and resilience " * 12)
    pieces, dropped = sp.best_plan(FakeReader(), 8.0, 14.0, words, 0.0, [(26.0, 32.0)], 600.0)
    assert all(e <= 26.0 for _, e in pieces)
    assert sum(e - a for a, e in pieces) >= 13.5 and pieces[0][0] < 8.0   # the lead-up filled what the box took


def test_guard_skips_clips_that_are_not_staged_excerpts(tmp_path):
    d = {"audio": "v.wav", "total": 6, "tag": "", "beats": [{"id": "b1", "start": 0, "dur": 6, "words": [], "graphics": [], "icons": [],
         "bgs": [{"type": "video", "src": "vid/a.mp4", "from": 0.0, "tag": "SOURCE · X", "fit": "frame"}]}]}
    assert sp.clip_origin(tmp_path, "vid/a.mp4") is None
    beat_smoke.guard(d, tmp_path, log=lambda *_: None)   # no excerpt ledger: nothing read, nothing replaced
    assert d["beats"][0]["bgs"][0]["src"] == "vid/a.mp4"
    assert "source-panel" in beat_smoke.CATALOG


def test_stage_prints_a_label_once_and_only_where_it_fits():
    raw = {"look": "glass", "objects": [
        {"kind": "building", "label": "Big Tech", "at": [-0.5, 0.4]}, {"kind": "building", "label": "Big Tech", "at": [0.5, 0.4]},
        {"kind": "person", "label": "Someone pays", "at": [0.0, -0.5]}]}
    tall = scene_beats.clean(raw, 6.0, "the richest companies borrowing", portrait=True)
    labels = [o["label"] for o in tall["objects"] if o["kind"] in ("building", "person")]
    assert labels.count("Big Tech") <= 1 and "Someone pays" in labels
    assert all(not o["label"] or abs(o["at"][0]) <= 0.4 for o in tall["objects"])
    wide = scene_beats.clean(raw, 6.0, "the richest companies borrowing", portrait=False)
    assert [o["label"] for o in wide["objects"] if o["kind"] == "building"] == ["Big Tech", ""]


def test_only_failed_clips_keep_chrome_decoding(tmp_path):
    """2026-12-06 jitter: an old run's {"decoder": "browser"} sent every clip through Html5Video."""
    import json
    (tmp_path / "video_decoder.json").write_text(json.dumps({"decoder": "browser", "browser": ["vid/bad.mp4"]}), encoding="utf-8")
    d = {"audio": "v.wav", "total": 6, "tag": "", "beats": [{"id": "b1", "start": 0, "dur": 6, "words": [], "graphics": [], "icons": [],
         "bgs": [{"type": "video", "src": "vid/ok.mp4", "from": 0.0, "decoder": "browser", "loop": 3},
                 {"type": "video", "src": "vid/bad.mp4", "from": 3.0, "decoder": "browser", "loop": 3}]}]}
    done = beat_smoke.guard(d, tmp_path, log=lambda *_: None)
    bgs = d["beats"][0]["bgs"]
    assert "decoder" not in bgs[0] and bgs[1]["decoder"] == "browser"
    assert any(c == "browser-decoder" for _, c, _ in done)


def test_cold_open_plays_the_slots_remade_clip(tmp_path):
    """2026-12-06: s3_8 was re-made shaded, the cold open still showed the flat blueprint vid/s3_8.mp4."""
    d = {"audio": "v.wav", "total": 30, "tag": "", "beats": [
        {"id": "cold_open", "start": 0, "dur": 16, "words": [], "graphics": [], "icons": [],
         "bgs": [{"type": "video", "src": "vid/s3_7_dolly.mp4", "from": 8.0, "loop": 4},
                 {"type": "video", "src": "vid/s3_8.mp4", "from": 12.0, "decoder": "browser", "loop": 4}]},
        {"id": "s3", "start": 16, "dur": 14, "words": [], "graphics": [], "icons": [],
         "bgs": [{"type": "image", "src": "img/s3_7_pic.jpg", "from": 0.0, "slot": 7},
                 {"type": "video", "src": "media/fb/s3_8_shaded_v2.mp4", "from": 6.0, "slot": 8, "loop": 4}]}]}
    beat_smoke.guard(d, tmp_path, log=lambda *_: None)
    co = d["beats"][0]["bgs"]
    assert co[1]["src"] == "media/fb/s3_8_shaded_v2.mp4" and co[0]["src"] == "vid/s3_7_dolly.mp4"


class CappedReader(FakeReader):
    """Gives up after `cap` reads, like Reader at MAX_READS (job 20261209_164758 s4: the whole walk was thrown away)."""
    def __init__(self, cap): super().__init__(); self.cap = cap
    def at(self, s):
        if len(self.reads) >= self.cap: raise TimeoutError(f"{self.cap} reads")
        return super().at(s)


def test_the_read_cap_keeps_what_was_read_instead_of_throwing_it_away():
    words = _words("shift out of the AI-only portfolio into security and resilience defense supply chains " * 6)
    r = CappedReader(4)
    pieces, dropped = sp.plan(r, 4.0, 20.0, words, 0.0, [], 600.0)
    assert r.capped and pieces and pieces[0][0] == 4.0 and len(r.reads) == 4   # stopped, never raised
    r2 = CappedReader(30)
    full = sp.best_plan(r2, 4.0, 20.0, words, 0.0, [], 600.0)
    assert not getattr(r2, "capped", False) and sum(e - a for a, e in full[0]) >= 19.5
