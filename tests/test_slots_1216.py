"""Grok 12-16 (job 20261216_141425): thin() kept 5 of s3's 12 pictures and equal slots put the torpor shot (planned for words
~50-58%) under the tongue lines (40-60%). A kept picture now runs from its own line to the next kept picture's line."""
import unittest

from app.studio import conveyor, explainer as X


def _section(n=12, words=279):
    vo = " ".join(f"w{i}" for i in range(words))
    return {"id": "s3", "vo": vo, "visuals": [{"id": f"s3_{i}", "type": "motion", "prompt": f"shot {i}",
                                              "director": {"vo": f"line {i}"}} for i in range(n)]}


class Slots1216(unittest.TestCase):
    def test_thin_gives_each_kept_picture_its_own_span(self):
        s = _section(); plan = {"sections": [s]}
        conveyor.thin({}, plan, lambda m: None)
        kept = s["visuals"]
        self.assertLess(len(kept), 12)
        ids = [int(v["id"].split("_")[1]) for v in kept]
        for j, v in enumerate(kept):
            a, b = v["span"]
            if j: self.assertAlmostEqual(a, ids[j] / 12, places=3)   # starts at its OWN line
            self.assertAlmostEqual(b, ids[j + 1] / 12 if j + 1 < len(ids) else 1.0, places=3)
            self.assertEqual(v["director"]["vo_line"], f"line {ids[j]}")
            self.assertTrue(v["director"]["vo"].startswith(f"w{int(round(279 * a))} "))

    def test_the_torpor_shot_cannot_land_under_the_tongue_lines(self):
        s = _section(); plan = {"sections": [s]}
        conveyor.thin({}, plan, lambda m: None)
        wt = [(f"w{i}", i * 0.35, i * 0.35 + 0.3) for i in range(279)]   # word timings
        D = X.LEAD + 279 * 0.35 + X.TAIL
        bnd = X.slot_bounds(wt, s["visuals"], D)
        for j, v in enumerate(s["visuals"]):
            i = int(v["id"].split("_")[1])
            if j == 0: continue
            own = X.LEAD + int(round(i / 12 * 279)) * 0.35
            self.assertAlmostEqual(bnd[j], own, delta=0.9)   # its slot opens on its own line, never 1-2 lines early

    def test_unthinned_sections_keep_the_older_split(self):
        vis = [{"id": "a"}, {"id": "b"}]
        wt = [(f"w{i}", i * 0.4, i * 0.4 + 0.3) for i in range(40)]
        self.assertEqual(X.slot_bounds(wt, vis, 17.0), X._bounds(wt, 2, 17.0))

    def test_first_section_title_then_spans(self):
        s = _section(); plan = {"sections": [s]}
        conveyor.thin({}, plan, lambda m: None)
        wt = [(f"w{i}", i * 0.35, i * 0.35 + 0.3) for i in range(279)]
        vis = [{"id": "_title", "type": "chart"}] + s["visuals"]
        bnd = X.slot_bounds(wt, vis, 100.0, first=True)
        self.assertEqual(bnd[0], 0.0); self.assertEqual(bnd[1], X.TITLE_SECS); self.assertEqual(len(bnd), len(vis) + 1)
        self.assertTrue(all(b2 > b1 for b1, b2 in zip(bnd, bnd[1:])))
