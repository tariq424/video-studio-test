"""Owner 2027-01-02 (Religions job): the makers landed a still for 3 of 5 chart beats, and the chart walk counted it 'failed'
('animated_still takes it'), so the charts sat on a dimmed blur that read as dark headline cards. A landed still is the chart's
picture now. No live rung: fake rungs only."""
from pathlib import Path
from PIL import Image
from studio import conveyor


def _plan():
    return {"sections": [{"id": "s2", "vo": "Over three hundred million people speak a Semitic language today.",
                          "visuals": [{"id": "s2_2", "type": "chart", "chart": {"kind": "compare", "title": "Speakers"}}]}]}


def test_a_landed_still_becomes_the_chart_picture(tmp_path, monkeypatch):
    def fake_makers(c):
        p = Path(c["tmp"]) / "grok.png"
        Image.effect_noise((640, 360), 60).convert("RGB").save(p)   # a real picture, not a flat 2 KB fill
        (Path(c["tmp"]) / "landed_still.txt").write_text(str(p), encoding="utf-8")
        return None, "makers landed a still (grok); animated_still takes it"
    called = []
    monkeypatch.setattr(conveyor, "RUNGS", dict(conveyor.RUNGS, makers=fake_makers,
                                               stage=lambda c: called.append("stage") or (None, "no")))
    monkeypatch.setattr(conveyor, "_timed", lambda fn, c, cap, name="rung": fn(c))
    monkeypatch.setattr(conveyor, "_plant_beat_revisit", lambda *a, **k: None)
    plan, state = _plan(), {}
    n = conveyor.chart_pictures({"chart_picture_rungs": ["makers", "stage"]}, tmp_path, plan, state, log=lambda m: None)
    v = plan["sections"][0]["visuals"][0]
    assert n == 1 and v.get("chart_bg") and (tmp_path / v["chart_bg"]).is_file()
    assert state["s2_2#chart_bg"]["rung"] == "makers" and not called   # no need to walk on to STAGE


def test_no_landed_file_is_still_a_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(conveyor, "RUNGS", dict(conveyor.RUNGS, makers=lambda c: (None, "makers landed a still (x); animated_still takes it")))
    monkeypatch.setattr(conveyor, "_timed", lambda fn, c, cap, name="rung": fn(c))
    monkeypatch.setattr(conveyor, "_plant_beat_revisit", lambda *a, **k: None)
    plan, state = _plan(), {}
    conveyor.chart_pictures({"chart_picture_rungs": ["makers"]}, tmp_path, plan, state, log=lambda m: None)
    assert not plan["sections"][0]["visuals"][0].get("chart_bg")
