"""Grok 12-16 from Tariq's review of job 20261215_232549: charts and cards never move, charts sit in a safe area, a chart goes
on the beat that speaks its numbers."""
from app.studio import legal_gate, render


def test_charts_and_cards_are_static():
    assert legal_gate.static_bg({"type": "image", "src": "charts/_lit_s7_0.jpg", "tag": "GENERATED"})
    assert legal_gate.static_bg({"type": "image", "src": "x.jpg", "fit": "still"})
    assert legal_gate.static_bg({"type": "image", "src": "media/title_card.png"})
    assert legal_gate.static_bg({"type": "image", "src": "a.jpg", "tag": "GENERATED · CARD"})
    assert not legal_gate.static_bg({"type": "image", "src": "media/flow_s1_0.jpg", "tag": "GENERATED"})


def test_chart_moves_to_the_beat_that_speaks_its_numbers():
    plan = {"sections": [{"id": "s7", "title": "Wingbeats", "vo": "x", "visuals": [
        {"id": "s7_0", "type": "chart", "chart": {"kind": "bar", "values": [260, 300]}, "director": {"vo": "They beat their wings fast."}},
        {"id": "s7_1", "type": "still", "prompt": "p", "director": {"vo": "Some reach 260 beats, a few even 300 in a dive."}},
    ]}]}
    assert render.align_charts(plan, log=lambda *_: None) == 1
    v0, v1 = plan["sections"][0]["visuals"]
    assert v1["type"] == "chart" and v1["chart"]["values"] == [260, 300] and v0["type"] == "still" and "chart" not in v0


def test_chart_stays_when_its_own_beat_says_a_number():
    plan = {"sections": [{"id": "s1", "title": "t", "vo": "x", "visuals": [
        {"id": "s1_0", "type": "chart", "chart": {"kind": "bar", "values": [12, 40]}, "director": {"vo": "Only 12 of them."}},
        {"id": "s1_1", "type": "still", "director": {"vo": "12 and 40, both."}}]}]}
    assert render.align_charts(plan, log=lambda *_: None) == 0


def test_lit_chart_keeps_a_safe_area(tmp_path):
    from PIL import Image
    from app.studio import charts
    out = charts.over_backdrop({"kind": "stat", "big": "300", "caption": "beats per second"}, None, tmp_path / "c.jpg")
    im = Image.open(out).convert("L"); W, H = im.size
    edge = im.crop((0, 0, int(W * 0.07), H))
    assert edge.getextrema()[1] - edge.getextrema()[0] < 60   # no chart text in the outer 7 %
