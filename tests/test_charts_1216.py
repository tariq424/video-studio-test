"""Grok 12-16 from Tariq's review of job 20261215_232549: charts and cards never move, charts sit in a safe area, a chart goes
on the beat that speaks its numbers."""
import os, unittest
from pathlib import Path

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


def _job(tmp_path, meta, state=None):
    import json
    (tmp_path / "src").mkdir(parents=True); (tmp_path / "src" / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    (tmp_path / "state.json").write_text(json.dumps(state or {}), encoding="utf-8")
    return tmp_path


def test_based_on_credit_for_someone_elses_video(tmp_path):
    from app.studio import source_visuals as sv
    job = _job(tmp_path, {"title": "How Hummingbirds Hover", "channel": "Bird Lab", "webpage_url": "https://youtu.be/x"})
    assert sv.based_on(job) == "Based on: \u201cHow Hummingbirds Hover\u201d, Bird Lab, YouTube"


def test_no_credit_for_own_source_or_own_footage(tmp_path):
    from app.studio import source_visuals as sv
    assert sv.based_on(_job(tmp_path / "a", {"title": "t", "channel": "c"}, {"own_source": True})) == ""
    assert sv.based_on(_job(tmp_path / "b", {"title": "t", "channel": "c", "own_footage": True})) == ""


def test_cards_draw_the_credit_in_the_lower_third(tmp_path):
    from PIL import Image
    from app.studio import cards
    b = cards.title_card("Hummingbirds", None, tmp_path / "b.jpg", credit="Based on: \u201cX\u201d, Bird Lab, YouTube")
    ib = Image.open(b).convert("L"); W, H = ib.size
    assert ib.getpixel((int(W * 0.08) - 10, int(H * 0.80) + 10)) < 30   # the credit's dark band, inside the safe area


def test_quoted_speaker_lines_are_recognised():
    from app.studio import director
    assert director.QUOTE.search("As she puts it, the bird is a jet engine with feathers.")
    assert director.QUOTE.search("He says the dive hits nine G.")
    assert director.QUOTE.search("\u201cThat is the fastest,\u201d the researcher notes.")
    assert not director.QUOTE.search("Hummingbirds hover by tracing a figure eight.")
    assert director.QUOTE_SECS <= 4.0


def _words(tmp_path, name, x):
    from PIL import Image, ImageDraw, ImageFont
    im = Image.new("RGB", (1280, 720), (120, 140, 160)); d = ImageDraw.Draw(im)
    try: f = ImageFont.truetype("arial.ttf", 44)
    except OSError: f = ImageFont.load_default()
    d.text((x, 330), "HUMMINGBIRD WINGBEATS PER SECOND", font=f, fill=(250, 250, 250))
    p = tmp_path / name; im.save(p); return p


def test_text_at_edge_found_and_centred_text_passes(tmp_path):
    from app.studio import conveyor
    assert conveyor.text_at_edge(_words(tmp_path, "edge.png", 560))       # runs off the right edge
    assert not conveyor.text_at_edge(_words(tmp_path, "mid.png", 220))    # well inside


def test_frame_problem_black_and_text(tmp_path, monkeypatch):
    from PIL import Image
    from app.studio import conveyor
    black = tmp_path / "b.png"; Image.new("RGB", (640, 360), (6, 6, 8)).save(black)
    edge = _words(tmp_path, "e.png", 560)
    frames = {"black.mp4": black, "edge.mp4": edge}
    monkeypatch.setattr(conveyor, "_mid_frame", lambda clip, dest: frames[Path(clip).name])
    assert conveyor.frame_problem("black.mp4", "makers", tmp_path) == "mostly black frame"
    assert conveyor.frame_problem("edge.mp4", "stylized", tmp_path) == "words touch the frame edge"
    assert conveyor.frame_problem("edge.mp4", "stock", tmp_path) == ""   # real footage: words are part of the scene


def test_left_beat_climbs_the_ladder_for_its_own_picture():
    """Grok: the beat a chart leaves is a normal picture beat (type still, a prompt, no chart) - the conveyor walks it."""
    from app.studio import conveyor
    plan = {"sections": [{"id": "s7", "title": "Wingbeats", "vo": "x", "visuals": [
        {"id": "s7_0", "type": "chart", "chart": {"kind": "bar", "values": [260, 300]}, "director": {"vo": "Fast wings."}},
        {"id": "s7_1", "type": "still", "prompt": "p", "director": {"vo": "260 beats, even 300."}}]}]}
    render.align_charts(plan, log=lambda *_: None)
    walked = [v["id"] for _, v in conveyor.beats(plan)]
    assert "s7_0" in walked and "s7_1" not in walked
    assert [v["id"] for _, v in conveyor.chart_beats(plan)] == ["s7_1"]


def test_near_black_is_the_factory_test(tmp_path):
    from PIL import Image
    from app.studio import conveyor
    dusk = tmp_path / "dusk.png"; im = Image.new("L", (400, 200), 18); im.paste(90, (150, 60, 250, 140)); im.save(dusk)
    black = tmp_path / "black.png"; Image.new("L", (400, 200), 4).save(black)
    assert not conveyor.near_black(dusk) and conveyor.near_black(black)


def test_places_and_numbers_are_not_people():
    from app.studio import media_plan as mp
    for x in ("South America", "Formula One", "Nine Gs", "Gulf Coast", "North Atlantic"):
        assert not mp.real_name(x), x
    assert mp.real_name("Anna Smith") and mp.real_name("Senator Raphael Warnock")


def test_framing_lead_strips_close_detail_and_macro():
    from app.studio import media_plan as mp
    assert mp.LEAD.sub("", "close detail of a hummingbird tongue", count=1) == "a hummingbird tongue"
    assert mp.LEAD.sub("", "extreme macro photograph of a nest", count=1) == "a nest"


class FlowReadyFirst1216(unittest.TestCase):
    """Grok 12-16: a Flow picture already on disk walks before the makers; without one the chain is untouched."""

    def test_moves_flow_before_makers_when_on_disk(self):
        import tempfile
        from app.studio import conveyor
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEMP")) as d:
            job = Path(d); (job / "build" / "conveyor_flow").mkdir(parents=True)
            ch = ["source", "stock", "gallery", "makers", "stage", "flow", "stylized"]
            self.assertEqual(conveyor.flow_ready_first(ch, job, "s0_6"), ch)
            (job / "build" / "conveyor_flow" / "s0_6.jpg").write_bytes(b"x")
            self.assertEqual(conveyor.flow_ready_first(ch, job, "s0_6"),
                             ["source", "stock", "gallery", "flow", "makers", "stage", "stylized"])
            self.assertEqual(conveyor.flow_ready_first(ch, job, "s0_6", {"flow_ready_first": False}), ch)
            already = ["source", "flow", "makers"]
            self.assertEqual(conveyor.flow_ready_first(already, job, "s0_6"), already)


class MakersSceneCap1216(unittest.TestCase):
    """The makers' Three.js scene gets a 30 s cap; a timeout falls back to the rigid camera move and is counted."""

    def test_cap_passed_and_fallback_counted(self):
        import tempfile, time
        from unittest import mock
        from app.studio import conveyor, scene_lib
        seen = {}
        def fake_render(t, pics, secs, w, h, out, log, seed=0, timeout=0, cfg=None):
            seen["timeout"] = timeout; return None, "timed out (render passed the 30 s cap)"
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEMP")) as d:
            logs = []
            c = {"cfg": {"conveyor_seed_scene_share": 1.0, "seed_scene_animate_only": False}, "deadline": time.time() + 500, "secs": 6, "out": Path(d) / "o.mp4",
                 "log": logs.append, "idx": 1, "job": Path(d), "scene_cap": 30.0, "vo": "a bird"}
            with mock.patch.object(scene_lib, "render", fake_render), mock.patch.object(scene_lib, "pick", lambda *a, **k: "seed_fill"), \
                 mock.patch.object(conveyor, "render_still", lambda *a, **k: "push_in"):
                out, how = conveyor.move_picture(c, Path(d) / "p.jpg", "imagebot")
        self.assertEqual(seen["timeout"], 30)
        self.assertIn("camera move", how)
        self.assertTrue(any("over its 30 s cap" in str(x) for x in logs), logs)


class StockAndEcho1216(unittest.TestCase):
    """Grok 12-16 from job 141425: echo guard, stock breaker, adaptive seed scene."""

    def test_echoed(self):
        from app.studio import conveyor
        shot = "A telephoto shot of a hummingbird in full hover at a clear glass nectar feeder filled with red liquid."
        self.assertTrue(conveyor.echoed("A telephoto shot of a hummingbird in full hover at a clear glass nectar feeder filled", shot))
        self.assertFalse(conveyor.echoed("A person hanging upside down from a pole in a gym.", shot))
        self.assertFalse(conveyor.echoed("bird", shot))

    def test_echo_reasks_blind(self):
        import time
        from unittest import mock
        from app.studio import conveyor
        shot = "A telephoto shot of a hummingbird in full hover at a clear glass nectar feeder filled with red liquid."
        calls = []
        def fake(cfg, image, prompt, timeout):
            calls.append(prompt)
            if len(calls) == 1: return '{"score": 2, "seen": "%s"}' % shot
            if len(calls) == 2: return '{"seen": "a person on a trapeze"}'
            return '{"score": 0, "seen": "x"}'
        logs = []
        with mock.patch.object(conveyor, "_vision", fake):
            ok, why = conveyor.check({}, "x.jpg", "a line", shot, time.time() + 60, True, logs.append)
        self.assertEqual(len(calls), 3)
        self.assertIn("a person on a trapeze", calls[2])
        self.assertFalse(ok)
        self.assertIn("trapeze", why)

    def test_stock_breaker(self):
        from unittest import mock
        from app.studio import conveyor
        job = "G:/fake_job_breaker"; conveyor._STOCK_MISSES.pop(job, None)
        logs = []
        c = {"cfg": {"stock_breaker_misses": 3, "own_stock_search": True}, "job": job, "bid": "b", "koda_tried": True, "pool": {}, "shot": "s", "vo": "v",
             "log": logs.append}
        # spec 12-19: only EMPTY stock answers trip the breaker; candidates that fail the fit gate never switch stock off
        with mock.patch.object(conveyor, "_read", lambda *a, **k: {"b": [{"id": 1}]}), \
             mock.patch.object(conveyor, "_dir", lambda *a, **k: __import__("pathlib").Path("G:/nowhere")), \
             mock.patch.object(conveyor, "_stock_try", lambda *a, **k: (None, "none passed")):
            for _ in range(4): out, why = conveyor._r_stock(c)
        self.assertNotIn("stock off", why)
        with mock.patch.object(conveyor, "_read", lambda *a, **k: {"b": []}), \
             mock.patch.object(conveyor, "_dir", lambda *a, **k: __import__("pathlib").Path("G:/nowhere")), \
             mock.patch.object(conveyor, "wide_search", lambda *a, **k: []):
            for _ in range(3): conveyor._r_stock(c)
            out, why = conveyor._r_stock(c)
        self.assertIsNone(out); self.assertIn("stock off", why)
        self.assertTrue(any("STOCK BREAKER" in x for x in logs))
        conveyor._STOCK_MISSES.pop(job, None)

    def test_seed_scene_off_after_two_timeouts(self):
        import tempfile, time
        from unittest import mock
        from app.studio import conveyor, scene_lib
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEMP")) as d:
            n = {"r": 0}
            def fake_render(*a, **k): n["r"] += 1; return None, "timed out (render passed the 30 s cap)"
            c = {"cfg": {"conveyor_seed_scene_share": 1.0, "seed_scene_animate_only": False}, "deadline": time.time() + 500, "secs": 6, "out": Path(d) / "o.mp4",
                 "log": lambda *a: None, "idx": 1, "job": Path(d), "scene_cap": 30.0, "vo": "a bird"}
            with mock.patch.object(scene_lib, "render", fake_render), mock.patch.object(scene_lib, "pick", lambda *a, **k: "seed_fill"), \
                 mock.patch.object(conveyor, "render_still", lambda *a, **k: "push_in"):
                for _ in range(4): conveyor.move_picture(dict(c), Path(d) / "p.jpg", "imagebot")
            self.assertEqual(n["r"], 2)
            conveyor._SCENE_CAPPED.pop(str(Path(d)), None)
