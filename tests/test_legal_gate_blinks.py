"""Job 20261209_164758 smoke [flash]: the legal gate cut a 4.6 s source shot to 4.0 s and filled the 0.6 s left with another
picture - a blink. The leftover now joins a neighbouring shot of our own, and an old blink fill is folded away on re-splice."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from studio import legal_gate, source_visuals  # noqa: E402


def _run(tmp_path, monkeypatch, bgs, dur):
    monkeypatch.setattr(source_visuals, "own", lambda job: False)
    data = {"beats": [{"id": "s1", "dur": dur, "words": [], "bgs": bgs}]}
    legal_gate.enforce(data, tmp_path, tmp_path, {"legal_fill_atlas": False, "legal_third_party_share": 1.0}, log=lambda *_: None)
    g = data["beats"][0]["bgs"]
    ends = [x["from"] for x in g[1:]] + [dur]
    return [(x.get("src"), round(e - x["from"], 2)) for x, e in zip(g, ends)]


def _src(f, name): return {"type": "video", "src": name, "rung": "source", "from": f}
def _own(f, name): return {"type": "video", "src": name, "from": f}


def test_leftover_joins_the_shot_before(tmp_path, monkeypatch):
    got = _run(tmp_path, monkeypatch, [_own(0, "a.mp4"), _src(3, "s.mp4"), _own(7.6, "b.mp4")], 10)
    assert got == [("a.mp4", 3.6), ("s.mp4", 4.0), ("b.mp4", 2.4)]


def test_leftover_joins_the_next_shot_when_the_source_opens_the_beat(tmp_path, monkeypatch):
    got = _run(tmp_path, monkeypatch, [_src(0, "s.mp4"), _own(4.6, "b.mp4")], 8)
    assert got == [("s.mp4", 4.0), ("b.mp4", 4.0)]


def test_an_old_blink_fill_is_folded_away(tmp_path, monkeypatch):
    blink = {"type": "image", "src": "img/x.jpg", "legal_fill": True, "cut": True, "from": 7.0}
    got = _run(tmp_path, monkeypatch, [_own(0, "a.mp4"), _src(3, "s.mp4"), blink, _own(7.6, "b.mp4")], 10)
    assert ("img/x.jpg", 0.6) not in got and min(d for _, d in got) >= legal_gate.MIN_FILL
    assert ("s.mp4", 4.0) in got


def test_a_blink_fill_at_the_end_of_the_beat_is_folded_too(tmp_path, monkeypatch):
    # s4/s5/s7 of the same job: the blink was the beat's last shot
    blink = {"type": "image", "src": "img/x.jpg", "legal_fill": True, "cut": True, "from": 9.6}
    got = _run(tmp_path, monkeypatch, [_own(0, "a.mp4"), _src(5.6, "s.mp4"), blink], 10)
    assert got == [("a.mp4", 6.0), ("s.mp4", 4.0)]
