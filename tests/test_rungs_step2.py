"""Step 2 of Grok Bot's review (2026-12-15): chart beats get their own picture, every maker try is logged, STAGE goes before
stock on made beats. Nothing reaches a live service: every rung is mocked."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from studio import conveyor, rungs, explainer  # noqa: E402


def plan_with_chart():
    return {"sections": [{"id": "s0", "vo": "The maglev ran at 431 km/h and now runs at 300.", "visuals": [
        {"id": "s0_0", "type": "still", "prompt": "a maglev train"},
        {"id": "s0_1", "type": "chart", "chart": {"kind": "compare", "title": "Shanghai Maglev speed",
                                                   "left": {"head": "Then", "body": "431"}, "right": {"head": "Now", "body": "300"}}}]}]}


class ChartPictures(unittest.TestCase):
    def setUp(self):
        self.job = Path(tempfile.mkdtemp())

    def _clip(self, c):
        p = c["out"]; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b"clip")
        return p, "made"

    def _frame(self, clip, dest):
        Image.new("RGB", (640, 360), (140, 120, 90)).save(dest, quality=95)
        Image.effect_noise((640, 360), 60).convert("RGB").save(dest, quality=95)   # > 5 kB
        return dest

    def test_a_chart_gets_its_own_picture_and_stays_a_chart(self):
        plan = plan_with_chart(); state = {}
        with patch.dict(conveyor.RUNGS, {"makers": lambda c: self._clip(c), "stage": lambda c: (None, "unused")}), \
                patch.object(conveyor, "_mid_frame", side_effect=self._frame), \
                patch.object(conveyor, "vo_of", return_value="The maglev ran at 431 km/h"):
            n = conveyor.chart_pictures({}, self.job, plan, state, print)
        v = plan["sections"][0]["visuals"][1]
        self.assertEqual(n, 1)
        self.assertEqual(v["type"], "chart"); self.assertIn("chart", v)
        self.assertEqual(v["chart_bg"], "build/conveyor/chart_bg/s0_1.jpg")
        self.assertTrue((self.job / v["chart_bg"]).is_file())
        rec = state["s0_1#chart_bg"]
        self.assertTrue(rec["done"]); self.assertEqual(rec["rung"], "makers")
        self.assertEqual([t["rung"] for t in rec["tries"]], ["makers"])

    def test_makers_fail_then_stage(self):
        plan = plan_with_chart(); state = {}
        with patch.dict(conveyor.RUNGS, {"makers": lambda c: (None, "no maker gave a picture"),
                                         "stage": lambda c: self._clip(c)}), \
                patch.object(conveyor, "_mid_frame", side_effect=self._frame), \
                patch.object(conveyor, "vo_of", return_value="x"):
            conveyor.chart_pictures({}, self.job, plan, state, print)
        self.assertEqual([t["rung"] for t in state["s0_1#chart_bg"]["tries"]], ["makers", "stage"])
        self.assertEqual(state["s0_1#chart_bg"]["rung"], "stage")

    def test_nothing_fires_means_the_old_backdrop_and_no_rewalk(self):
        plan = plan_with_chart(); state = {}; calls = []
        fail = lambda c: (calls.append(1), (None, "nothing"))[1]
        with patch.dict(conveyor.RUNGS, {"makers": fail, "stage": fail}), patch.object(conveyor, "vo_of", return_value="x"):
            conveyor.chart_pictures({}, self.job, plan, state, print)
            conveyor.chart_pictures({}, self.job, plan, state, print)   # a resumed job does not walk it again
        self.assertNotIn("chart_bg", plan["sections"][0]["visuals"][1])
        self.assertEqual(len(calls), 2)
        self.assertEqual(state["s0_1#chart_bg"]["rung"], "none")

    def test_switch_off(self):
        self.assertEqual(conveyor.chart_pictures({"chart_pictures_on": False}, self.job, plan_with_chart(), {}, print), 0)

    def test_explainer_puts_the_chart_on_its_own_picture(self):
        plan = plan_with_chart(); v = plan["sections"][0]["visuals"][1]
        d = self.job / "build" / "conveyor" / "chart_bg"; d.mkdir(parents=True)
        Image.new("RGB", (320, 180), (200, 150, 100)).save(d / "s0_1.jpg")
        v["chart_bg"] = "build/conveyor/chart_bg/s0_1.jpg"
        frame, how = explainer._backdrop(self.job, v, plan["sections"][0], 4.0, print, stage=False)
        self.assertEqual(frame, self.job / v["chart_bg"]); self.assertIn("own picture", how)


class MakerTrail(unittest.TestCase):
    def test_picture_walk_records_every_maker(self):
        handlers = {"grok": lambda ctx: (None, None, "grok down"), "imagebot": lambda ctx: ("clip.mp4", None, "ImageBot picture")}
        trail = []
        with tempfile.TemporaryDirectory() as d, patch.object(rungs, "PICTURE_RUNGS", ("grok", "imagebot")), \
                patch("studio.qc_repair.RUNGS", list(handlers.items())):
            clip, name, _ = rungs.picture_walk({}, "a train", Path(d) / "w", Path(d), 1920, 1080, 5, print, trail=trail)
        self.assertEqual(name, "imagebot")
        self.assertEqual([(t["rung"], t["ok"]) for t in trail], [("grok", False), ("imagebot", True)])

    def test_report_shows_the_makers_inside(self):
        t = {"rung": "makers", "ok": False, "secs": 300, "why": "x",
             "sub": [{"rung": "grok", "ok": False, "secs": 40}, {"rung": "imagebot", "ok": True, "secs": 61}]}
        self.assertEqual(conveyor._try_text(t), "makers x 300s [grok x 40s, imagebot ok 61s]")


class ChainOrder(unittest.TestCase):
    def test_stage_before_koda_and_stock_on_made_beats(self):
        ch = conveyor.CHAINS["made"]
        self.assertLess(ch.index("stage"), ch.index("koda")); self.assertLess(ch.index("stage"), ch.index("stock"))
        self.assertLess(ch.index("makers"), ch.index("stage"))

    def test_specific_beats_still_try_real_media_first(self):
        ch = conveyor.CHAINS["specific"]
        self.assertLess(ch.index("koda"), ch.index("makers")); self.assertLess(ch.index("stock"), ch.index("stage"))


if __name__ == "__main__":
    unittest.main()
