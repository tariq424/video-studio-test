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
        self.assertEqual(seen, [1.5, 16.0, 17.8])     # title mid, end mid, end's last frame before the fade
        self.assertEqual(set(bad), {"end"})
        self.assertEqual(bad["end"][0][0], "card-text-edge")
        for cid in ("card-moved", "card-text-edge", "vo-slice"):
            self.assertIn(cid, S.CATALOG)


if __name__ == "__main__":
    unittest.main()
