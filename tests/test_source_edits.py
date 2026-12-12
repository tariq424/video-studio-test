"""2026-12-11 He Turned Down Short b2: source shots crossed the source's own edits (smoke scan: source-jump in shot 0, a 0.03 s
flash in shot 1). beat_smoke.source_edits on the final timeline: no source piece shows frames from across one of the source's
own edits - not in its shown part, not in the TAIL s it plays under the next shot."""
from studio import beat_smoke as bs

CUTS = {"media/fb/np81.mp4": [0.833], "media/fb/x242.mp4": [1.667, 3.833, 11.667, 15.667], "media/fb/npbc.mp4": [3.0]}
SRC = "SOURCE · The Diary Of A CEO"


def _b2():
    v = lambda src, f, **k: dict({"type": "video", "src": src, "tag": SRC, "from": f, "rate": 1.0, "fit": "portal"}, **k)
    return {"beats": [{"id": "b2", "start": 33.4, "dur": 22.833, "bgs": [
        v("media/fb/np81.mp4", 0.0, start=0),
        v("media/fb/x242.mp4", 1.667, start=1.71, freezeAt=22.423, cut=True),
        v("media/fb/x242.mp4", 3.833, start=3.87, freezeAt=20.263, cut=True),
        {"type": "video", "src": "media/xa/fill_flow.mp4", "tag": "GENERATED · FLOW", "from": 7.833, "cut": True},
        v("media/fb/npbc.mp4", 11.667, start=0, cut=True),
        v("media/fb/x242.mp4", 15.667, start=15.71, freezeAt=8.423, cut=True),
        {"type": "video", "src": "media/xa/fill_flow2.mp4", "tag": "GENERATED · FLOW", "from": 19.667, "cut": True}]}]}


def _crossings(data):
    bad = []
    for b in data["beats"]:
        bgs = b["bgs"]
        for i, bg in enumerate(bgs):
            if bg["src"] not in CUTS: continue
            e = bgs[i + 1]["from"] if i + 1 < len(bgs) else b["dur"]
            s = float(bg.get("start") or 0); played = e - bg["from"] + bs.TAIL
            if bg.get("freezeAt") is not None: played = min(played, float(bg["freezeAt"]))
            bad += [(i, c) for c in CUTS[bg["src"]] if s + 0.001 < c < s + played]
    return bad


def test_no_source_piece_crosses_the_sources_own_edit():
    data = _b2()
    assert _crossings(data)   # the job's b2 as rendered: shot 0, 1 and 4 cross an edit
    done = []
    bs.source_edits(data, "unused", done, cuts=lambda src: CUTS.get(src, []))
    assert _crossings(data) == []
    assert any(c == "source-jump" for _, c, _ in done)


def test_pieces_stay_long_enough_and_in_order():
    data = _b2(); bs.source_edits(data, "unused", [], cuts=lambda src: CUTS.get(src, []))
    bgs = data["beats"][0]["bgs"]
    fr = [x["from"] for x in bgs]
    assert fr == sorted(fr)
    lens = [b - a for a, b in zip(fr, fr[1:] + [data["beats"][0]["dur"]])]
    assert min(lens) >= 0.5   # never a flash of our own making
    assert len(bgs) == 9      # shot 0 and shot 4 split at their edits


def test_non_source_shots_are_left_alone():
    data = _b2(); before = [dict(x) for x in data["beats"][0]["bgs"] if "FLOW" in x["tag"]]
    bs.source_edits(data, "unused", [], cuts=lambda src: [1.0, 2.0])
    assert [x for x in data["beats"][0]["bgs"] if "FLOW" in x["tag"]] == before
    assert "source_edits" in open(bs.__file__, encoding="utf-8").read().split("def guard", 1)[1].split("def _shots")[0]
