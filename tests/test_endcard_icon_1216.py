"""Grok 12-16 (job 141425): emoji icons sit in the bottom band, the video fades out on its end beat, and the camera pass
never moves an end or title card."""
import re
import unittest
from pathlib import Path

from app.studio import ffassembly as F, legal_gate as L

ROOT = Path(__file__).resolve().parents[1]


class IconBand(unittest.TestCase):
    def tearDown(self):
        F.size(1920, 1080)

    def test_16x9_icon_in_bottom_band(self):
        F.size(1920, 1080)
        fs, right, top = F.icon_place({})
        self.assertEqual(top, 1080 - F.ICON_BAND_16x9 + round(fs * F.ICON_DY) - 1)
        self.assertGreater(top, 1080 * 0.8)          # bottom fifth: never mid-frame over a face
        self.assertLess(top + fs, 1080)              # still fully on screen

    def test_teaser_and_ffmpeg_agree(self):
        tsx = (ROOT / "remotion" / "src" / "Teaser.tsx").read_text(encoding="utf-8")
        m = re.search(r"export const ICON_BAND_16x9 = (\d+);", tsx)
        self.assertIsNotNone(m)
        self.assertEqual(int(m.group(1)), F.ICON_BAND_16x9)
        self.assertIn("height - ICON_BAND_16x9", tsx)

    def test_tall_unchanged(self):
        F.size(1080, 1920)
        self.assertEqual(F.icon_place({})[2], 1290 + round(84 * F.ICON_DY) - 1)


class EndFade(unittest.TestCase):
    def test_fade_with_end_beat(self):
        f = F.end_fade({"beats": [{"id": "s1"}, {"id": "end"}]}, 600.0, "c2")
        self.assertEqual(f, ";[c2]fade=t=out:st=599.000:d=1.0[v]")

    def test_no_end_beat_no_fade(self):
        self.assertEqual(F.end_fade({"beats": [{"id": "s1"}]}, 600.0, "c0"), ";[c0]null[v]")

    def test_short_video_never_negative(self):
        self.assertIn("st=0.000", F.end_fade({"beats": [{"id": "end"}]}, 0.5, "c0"))


class CardsNeverMoved(unittest.TestCase):
    def test_static_bg_catches_cards(self):
        for bg in ({"src": "media/xa/framed__end_card_abc.mp4"}, {"src": "end_card.png"}, {"src": "title_card_1.jpg"},
                   {"src": "x.jpg", "fit": "still"}, {"src": "x.jpg", "tag": "CARD"}, {"src": "charts/c1.png"}):
            self.assertTrue(L.static_bg(bg), bg)
        self.assertFalse(L.static_bg({"src": "media/xa/hummingbird.jpg"}))

    def test_atlas_stills_skips_end_card(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            pub = Path(d); (pub / "end_card.png").write_bytes(b"x")
            bg = {"type": "image", "src": "end_card.png", "from": 0, "fit": "still"}
            data = {"beats": [{"id": "end", "dur": 6.0, "bgs": [dict(bg)]}]}
            done = []
            L.atlas_stills(data, pub, pub, {}, log=lambda *a: None, done=done)
            self.assertEqual(data["beats"][0]["bgs"][0]["src"], "end_card.png")
            self.assertNotIn("moves", data["beats"][0]["bgs"][0])


class CardGuard(unittest.TestCase):
    def test_framed_end_card_goes_back_to_its_still(self):
        import tempfile
        from app.studio import beat_smoke as S
        with tempfile.TemporaryDirectory() as d:
            pub = Path(d); (pub / "end_card_x.png").write_bytes(b"x")
            data = {"beats": [{"id": "end", "dur": 6, "bgs": [{"type": "video", "src": "media/xa/framed_end_card_x_1.mp4",
                                                                "still": "end_card_x.png", "moves": ["spin"], "from": 0,
                                                                "tag": "GENERATED · CAMERA"}]},
                              {"id": "s1", "dur": 6, "bgs": [{"type": "video", "src": "media/xa/framed_bird_1.mp4",
                                                               "still": "bird.jpg", "moves": ["push"], "from": 0}]}]}
            (pub / "bird.jpg").write_bytes(b"x")
            done = []
            S._cards_still(data, pub, done)
            end = data["beats"][0]["bgs"][0]
            self.assertEqual((end["type"], end["src"], end["fit"], end["tag"]), ("image", "end_card_x.png", "still", "GENERATED"))
            self.assertEqual(data["beats"][1]["bgs"][0]["type"], "video")   # a picture beat keeps its move
            self.assertEqual([x[1] for x in done], ["card-moved"])

    def test_card_text_edge_checks_title_and_end_only(self):
        from unittest import mock
        from app.studio import beat_smoke as S, conveyor as C
        data = {"beats": [{"id": "title", "start": 0, "dur": 3}, {"id": "s1", "start": 3, "dur": 10},
                          {"id": "end", "start": 13, "dur": 6}]}
        seen = []
        with mock.patch.object(S, "_frame_png", side_effect=lambda m, t, f: seen.append(round(t, 1)) or True), \
             mock.patch.object(C, "text_at_edge", side_effect=lambda f: "end" in Path(f).name):
            bad = S.card_text_edge("x.mp4", data, log=lambda m: None)
        self.assertEqual(seen, [])     # no card shots: nothing to check
        data["beats"][0]["bgs"] = [{"type": "image", "src": "charts/_title_card.jpg", "from": 0}]
        data["beats"][2]["bgs"] = [{"type": "video", "src": "media/xa/framed__end_card_1.mp4", "still": "charts/_end_card.jpg", "from": 0}]
        data["beats"][1]["bgs"] = [{"type": "image", "src": "bird.jpg", "from": 0}]
        with mock.patch.object(S, "_frame_png", side_effect=lambda m, t, f: seen.append(round(t, 1)) or True), \
             mock.patch.object(C, "text_at_edge", side_effect=lambda f: "end" in Path(f).name):
            bad = S.card_text_edge("x.mp4", data, log=lambda m: None)
        self.assertEqual(seen, [1.5, 16.0, 17.8])     # title mid, end mid, end's last frame before the fade
        self.assertEqual(set(bad), {"end"})
        self.assertEqual(bad["end"][0][0], "card-text-edge")
        for cid in ("card-moved", "card-text-edge", "vo-slice"):
            self.assertIn(cid, S.CATALOG)


class CardRepair(unittest.TestCase):
    """Grok 12-16: card text at the edge is repaired - back on its still, scan, then smaller text; flagged only if both fail."""
    def _setup(self, d):
        pub = Path(d) / "build" / "public"; (pub / "charts").mkdir(parents=True)
        (pub / "charts" / "_end_card.jpg").write_bytes(b"x")
        tj = pub / "teaser.json"
        import json
        tj.write_text(json.dumps({"beats": [{"id": "s1", "start": 0, "dur": 10, "bgs": [{"type": "image", "src": "b.jpg", "from": 0}]},
                                            {"id": "end", "start": 10, "dur": 6, "bgs": [{"type": "video", "from": 0,
                                             "src": "media/xa/framed__end_card_1.mp4", "still": "charts/_end_card.jpg",
                                             "moves": ["spin"]}]}]}), encoding="utf-8")
        return pub, tj

    def _run(self, d, scans):
        from unittest import mock
        from app.studio import smoke_repair as R, beat_smoke as S, edit as E, gpu_lock
        import contextlib
        pub, tj = self._setup(d)
        spliced = []; order = self.order = []
        with mock.patch.object(R, "_resplice", side_effect=lambda job, k, mp4, data, units, cfg, log, fade_end=False: spliced.append((units, fade_end, [b["bgs"] for b in data["beats"] if b["id"] == "end"][0][0]))), \
             mock.patch.object(E, "tl_frames", return_value=([("s1_0", 0, 300), ("end", 300, 480)], 480)), \
             mock.patch.object(E, "ensure_keyframes", side_effect=lambda *a: order.append("keyframes")), \
             mock.patch.object(S, "scan", side_effect=scans), \
             mock.patch.object(gpu_lock, "holder", side_effect=lambda **kw: order.append("gpu") or contextlib.nullcontext()), \
             mock.patch("app.studio.explainer.remake_card", side_effect=lambda job, plan, which, out, scale=0.8: Path(out).write_bytes(b"y")), \
             mock.patch("app.studio.pipeline.Job") as J:
            J.return_value.plan.return_value = {"title": "T", "sections": []}
            fixed = R.repair_cards(Path(d), "long", pub, tj, Path(d) / "x.mp4", ["end"], {}, lambda m: None)
        return fixed, spliced, tj

    def test_still_fixes_it(self):
        import tempfile, json
        with tempfile.TemporaryDirectory() as d:
            fixed, spliced, tj = self._run(d, [{}])
            self.assertEqual(fixed, ["end"])
            self.assertEqual(len(spliced), 1)
            units, fade, bg = spliced[0]
            self.assertEqual((units, fade, bg["src"], bg["fit"]), ([(300, 480)], True, "charts/_end_card.jpg", "still"))
            self.assertEqual(json.loads(tj.read_text(encoding="utf-8"))["beats"][1]["bgs"][0]["type"], "image")
            self.assertEqual(self.order, ["keyframes", "gpu"])   # the CPU keyframe prep never holds the GPU lock

    def test_then_smaller_text(self):
        import tempfile
        bad = {"end": [("card-text-edge", "shot 0: x")]}
        with tempfile.TemporaryDirectory() as d:
            fixed, spliced, _ = self._run(d, [bad, bad, {}])
            self.assertEqual(fixed, ["end"])
            self.assertEqual([s[2]["src"] for s in spliced],
                             ["charts/_end_card.jpg", "charts/_end_card_fit.jpg", "charts/_end_card_s80.jpg"])

    def test_flagged_when_both_fail(self):
        import tempfile
        bad = {"end": [("card-text-edge", "shot 0: x")]}
        with tempfile.TemporaryDirectory() as d:
            fixed, spliced, _ = self._run(d, [bad, bad, bad])
            self.assertEqual(fixed, [])
            self.assertEqual(len(spliced), 3)

    def test_card_scale_draws_smaller(self):
        import tempfile
        from PIL import Image
        from app.studio import cards
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "bg.jpg"; Image.new("RGB", (1920, 1080), (90, 90, 90)).save(src)
            for sc in (1.0, 0.8):
                cards.W, cards.H = 1920, 1080
                cards.end_card("Hummingbirds Are Tiny Angry Physics Defying Machines", src, Path(d) / f"e{sc}.jpg", scale=sc)
                cards.title_card("Hummingbirds Are Tiny Angry Physics Defying Machines", src, Path(d) / f"t{sc}.jpg",
                                 size=(1920, 1080), scale=sc)
            from app.studio import conveyor
            for n in ("e0.8.jpg", "t0.8.jpg"): self.assertFalse(conveyor.text_at_edge(Path(d) / n), n)


class CardResplice(unittest.TestCase):
    def test_render_gets_http_media_and_the_end_fades(self):
        """141425 live run: the card render got relative paths and Remotion 404'd on vid/s7_2.mp4."""
        import tempfile
        from unittest import mock
        from app.studio import smoke_repair as R, edit as E, media, review
        seen, ff = {}, []
        def render(job, comp, props, out, cfg, log, frames=None, scale=1.0, audio=True):
            seen["props"] = props; seen["frames"] = frames
        with tempfile.TemporaryDirectory() as d:
            data = {"audio": "voice.wav", "beats": [{"id": "end", "start": 0, "dur": 6,
                                                     "bgs": [{"type": "image", "src": "charts/_end_card.jpg", "from": 0}]}]}
            with mock.patch.object(E, "tl_frames", return_value=([], 480)), \
                 mock.patch.object(E, "_render", side_effect=render), mock.patch.object(E, "_nframes", return_value=180), \
                 mock.patch.object(E, "_seg_kf", return_value="0"), mock.patch.object(E, "_splice"), \
                 mock.patch.object(E, "_stamp_keyframes"), mock.patch.object(media, "ff", side_effect=lambda *a: ff.append(a)), \
                 mock.patch.object(review, "files_url", return_value="http://127.0.0.1:42020/files/j/build/public"):
                R._resplice(Path(d), "long", Path(d) / "x.mp4", data, [(300, 480)], {"remotion_enabled": True}, lambda m: None, fade_end=True)   # the Remotion route (off by default since 2027-01-02)
        self.assertTrue(seen["props"]["beats"][0]["bgs"][0]["src"].startswith("http"))
        self.assertEqual(data["beats"][0]["bgs"][0]["src"], "charts/_end_card.jpg")   # the saved timeline stays relative
        self.assertEqual(seen["frames"], (300, 479))
        self.assertTrue(any("fade=t=out:st=5.000:d=1.0" in str(x) for x in ff[0]))


class CardWholeTitle(unittest.TestCase):
    def test_long_title_keeps_every_word(self):
        from PIL import Image, ImageDraw
        from app.studio import cards
        d = ImageDraw.Draw(Image.new("RGB", (1920, 1080)))
        t = "Hummingbirds Are Tiny, Angry, Physics-Defying Machines"
        f, lines = cards._fit(d, t, 64, 1920 // 2 - 200, 3, log=lambda m: None)
        self.assertEqual(" ".join(lines), t)
        self.assertLess(f.size, 64)
        logs = []   # past 0.6x a 4th line is allowed (logged) before any word is dropped
        f, lines = cards._fit(d, t, 64, 330, 3, log=logs.append)
        self.assertEqual((" ".join(lines), len(lines)), (t, 4)); self.assertTrue(logs)
        f, lines = cards._fit(d, "Short title", 64, 760, 3)
        self.assertEqual((f.size, lines), (64, ["Short title"]))

    def test_card_scan_catches_dropped_words(self):
        import tempfile, json
        from app.studio import beat_smoke as S, cards
        from PIL import Image
        with tempfile.TemporaryDirectory() as d:
            pub = Path(d); (pub / "charts").mkdir()
            src = pub / "bg.jpg"; Image.new("RGB", (1920, 1080), (90, 90, 90)).save(src)
            cards.W, cards.H = 1920, 1080
            t = "Hummingbirds Are Tiny, Angry, Physics-Defying Machines"
            cards.end_card(t, src, pub / "charts" / "_end_card.jpg")
            data = {"beats": [{"id": "end", "bgs": [{"type": "image", "src": "charts/_end_card.jpg", "from": 0}]}]}
            self.assertEqual(S.card_words(data, pub), {})            # _fit keeps every word
            (pub / "charts" / "_end_card.jpg.lines.json").write_text(json.dumps(
                {"title": t, "lines": ["Hummingbirds Are", "Tiny, Angry,", "Physics-Defying"]}), encoding="utf-8")
            bad = S.card_words(data, pub)                             # 141425's card as it was drawn
            self.assertEqual(bad["end"][0][0], "card-words"); self.assertIn("machines", bad["end"][0][1])
            from app.studio import smoke_repair as R
            self.assertEqual(R.card_beats(bad), ["end"])

    def test_link_carries_the_lines_note(self):
        import tempfile
        from app.studio import explainer as X
        with tempfile.TemporaryDirectory() as d:
            d = Path(d); (d / "c.jpg").write_bytes(b"x"); (d / "c.jpg.lines.json").write_text("{}")
            self.assertEqual(X._link(d / "c.jpg", d / "pub", "charts"), "charts/c.jpg")
            self.assertTrue((d / "pub" / "charts" / "c.jpg.lines.json").exists())
            with self.assertRaises(Exception): X._link(d / "missing.jpg", d / "pub", "charts")


if __name__ == "__main__":
    unittest.main()
