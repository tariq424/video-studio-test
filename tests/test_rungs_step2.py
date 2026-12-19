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


NONE = lambda c: (None, "nothing")
OTHERS = {"stock": NONE, "gallery": NONE, "flow": NONE}   # Grok 12-16: chart backdrops climb stock, gallery, makers, flow, stage


class ChartPictures(unittest.TestCase):
    def setUp(self):
        self.job = Path(tempfile.mkdtemp())
        p = patch.object(conveyor, "_gpu_taken", return_value=False)   # a live job holding the GPU must not change the test
        p.start(); self.addCleanup(p.stop)

    def _clip(self, c):
        p = c["out"]; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b"clip")
        return p, "made"

    def _frame(self, clip, dest):
        Image.new("RGB", (640, 360), (140, 120, 90)).save(dest, quality=95)
        Image.effect_noise((640, 360), 60).convert("RGB").save(dest, quality=95)   # > 5 kB
        return dest

    def test_a_chart_gets_its_own_picture_and_stays_a_chart(self):
        plan = plan_with_chart(); state = {}
        with patch.dict(conveyor.RUNGS, {**OTHERS, "makers": lambda c: self._clip(c), "stage": lambda c: (None, "no STAGE scene")}), \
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
        self.assertEqual([t["rung"] for t in rec["tries"]], ["stock", "gallery", "makers"])

    def test_stage_is_the_last_try(self):
        plan = plan_with_chart(); state = {}
        with patch.dict(conveyor.RUNGS, {**OTHERS, "makers": NONE, "stage": lambda c: self._clip(c)}), \
                patch.object(conveyor, "_mid_frame", side_effect=self._frame), \
                patch.object(conveyor, "vo_of", return_value="x"):
            conveyor.chart_pictures({}, self.job, plan, state, print)
        self.assertEqual([t["rung"] for t in state["s0_1#chart_bg"]["tries"]], ["stock", "gallery", "makers", "flow", "stage"])
        self.assertEqual(state["s0_1#chart_bg"]["rung"], "stage")

    def test_a_near_black_picture_does_not_count(self):
        plan = plan_with_chart(); state = {}
        def black(clip, dest):
            Image.effect_noise((640, 360), 8).point(lambda x: x // 40).convert("RGB").save(dest, quality=95); return dest
        with patch.dict(conveyor.RUNGS, {**OTHERS, "makers": lambda c: self._clip(c), "stage": NONE}), \
                patch.object(conveyor, "_mid_frame", side_effect=black), \
                patch.object(conveyor, "vo_of", return_value="x"):
            conveyor.chart_pictures({}, self.job, plan, state, print)
        self.assertNotIn("chart_bg", plan["sections"][0]["visuals"][1])
        self.assertIn("near-black", [t for t in state["s0_1#chart_bg"]["tries"] if t["rung"] == "makers"][0]["why"])

    def test_no_two_in_a_row_cutoff(self):
        plan = plan_with_chart(); sec = plan["sections"][0]
        for k in range(2, 5):
            sec["visuals"].append({"id": f"s0_{k}", "type": "chart", "chart": {"kind": "stat", "big": str(k), "caption": "x"}})
        state = {}; calls = []
        fail = lambda c: (calls.append(c["bid"]), (None, "nothing"))[1]
        with patch.dict(conveyor.RUNGS, {k: fail for k in conveyor.CHART_RUNGS}), patch.object(conveyor, "vo_of", return_value="x"):
            conveyor.chart_pictures({}, self.job, plan, state, print)
        self.assertEqual(len(calls), 4 * len(conveyor.CHART_RUNGS))   # every chart climbs the whole ladder
        self.assertNotIn("in a row", str(state["s0_3#chart_bg"].get("why", "")))

    def test_per_chart_cap_is_passed_to_the_rung(self):
        plan = plan_with_chart(); caps = []
        def timed(fn, c, cap, name="rung"): caps.append(cap); return None, "nothing"
        with patch.object(conveyor, "_timed", side_effect=timed), patch.object(conveyor, "vo_of", return_value="x"):
            conveyor.chart_pictures({"chart_picture_secs": 90}, self.job, plan, {}, print)
        self.assertLessEqual(caps[0], 90.0); self.assertLessEqual(sum(caps[:1]), 90.0)

    def test_nothing_fires_means_the_old_backdrop_and_no_rewalk(self):
        plan = plan_with_chart(); state = {}; calls = []
        fail = lambda c: (calls.append(1), (None, "nothing"))[1]
        with patch.dict(conveyor.RUNGS, {k: fail for k in conveyor.CHART_RUNGS}), patch.object(conveyor, "vo_of", return_value="x"):
            conveyor.chart_pictures({}, self.job, plan, state, print)
            conveyor.chart_pictures({}, self.job, plan, state, print)   # a resumed job does not walk it again
        self.assertNotIn("chart_bg", plan["sections"][0]["visuals"][1])
        self.assertEqual(len(calls), len(conveyor.CHART_RUNGS))   # the ladder once; the second call finds it done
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


class ChartGpuBusy(unittest.TestCase):
    def test_busy_gpu_skips_stage_and_goes_to_the_makers(self):
        job = Path(tempfile.mkdtemp()); plan = plan_with_chart(); state = {}; ran = []
        def mk(c):
            ran.append("makers"); return None, "nothing"
        with patch.object(conveyor, "_gpu_taken", return_value=True), \
                patch.dict(conveyor.RUNGS, {**OTHERS, "stage": lambda c: (_ for _ in ()).throw(AssertionError("no STAGE")), "makers": mk}), \
                patch.object(conveyor, "vo_of", return_value="x"):
            conveyor.chart_pictures({}, job, plan, state, print)
        tries = state["s0_1#chart_bg"]["tries"]
        self.assertEqual([(t["rung"], t.get("skipped", False)) for t in tries][-3:], [("makers", False), ("flow", False), ("stage", True)])
        self.assertEqual(ran, ["makers"])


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
        # owner 2026-12-16: stock right after source, then gallery, makers, STAGE, Flow (background only), stylized
        self.assertLess(ch.index("stock"), ch.index("animated_still")); self.assertLess(ch.index("animated_still"), ch.index("gallery"))
        self.assertLess(ch.index("makers"), ch.index("stage"))
        self.assertLess(ch.index("stage"), ch.index("flow")); self.assertNotIn("koda", ch)

    def test_specific_beats_still_try_real_media_first(self):
        ch = conveyor.CHAINS["specific"]
        self.assertLess(ch.index("koda"), ch.index("makers")); self.assertLess(ch.index("stock"), ch.index("stage"))



class StageSound(unittest.TestCase):
    """Video Factory's hang (2026-12-15): the score in one 4 MB+ CDP reply never arrived on clips over ~16 s."""

    def test_score_read_in_slices_and_every_send_times_out(self):
        src = (Path(__file__).resolve().parents[1] / "app" / "studio" / "stage_kit" / "tools" / "render.mjs").read_text(encoding="utf-8")
        self.assertIn("window.__score.slice(", src)
        self.assertNotIn("Buffer.from(await evaluate('window.renderAudio(48000)')", src)
        self.assertIn("CDP_TIMEOUT_MS", src)


if __name__ == "__main__":
    unittest.main()
