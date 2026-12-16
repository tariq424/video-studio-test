"""Charts never on the near-black page (Grok Bot review 2026-12-15, job 20261212_222706: 20 of 113 slots 87-96 % dark)."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from studio import charts, explainer, beat_smoke  # noqa: E402

SPECS = [
    {"kind": "compare", "title": "Shanghai Maglev speed", "left": {"head": "Then", "body": "431 km/h"},
     "right": {"head": "Now", "body": "300 km/h"}},
    {"kind": "bar", "title": "Speeds", "labels": ["A", "B"], "values": [431, 300], "unit": " km/h"},
    {"kind": "stat", "big": "1 cm", "caption": "the air gap"},
    {"kind": "timeline", "title": "Line", "events": [{"when": "2002", "label": "opened"}, {"when": "2021", "label": "slowed"}]},
]


def dark_share(p):
    a = np.array(Image.open(p).convert("L"))
    return float((a < 30).mean())


class LitCharts(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.pic = self.d / "pic.jpg"
        Image.new("RGB", (1920, 1080), (150, 120, 90)).save(self.pic)

    def test_the_old_page_is_dark_and_the_new_one_is_not(self):
        for spec in SPECS:
            old, new = self.d / "old.png", self.d / "new.jpg"
            charts.render(spec, old)
            charts.over_backdrop(spec, self.pic, new)
            self.assertGreater(dark_share(old), 0.7, spec["kind"])
            self.assertLess(dark_share(new), 0.5, spec["kind"])

    def test_no_picture_still_not_black(self):
        out = self.d / "g.jpg"
        charts.over_backdrop(SPECS[0], None, out)
        a = np.array(Image.open(out).convert("L"))
        edges = np.concatenate([a[:40].ravel(), a[-40:].ravel()])
        self.assertGreater(edges.mean(), 30)

    def test_transparent_render_has_no_page(self):
        p = self.d / "t.png"
        charts.render(SPECS[1], p, transparent=True)
        self.assertEqual(Image.open(p).convert("RGBA").getpixel((5, 5))[3], 0)
        p2 = self.d / "o.png"
        charts.render(SPECS[0], p2)   # the opaque box colour is back after a transparent render
        self.assertGreater(dark_share(p2), 0.8)

    def test_explainer_uses_the_lit_chart(self):
        job = self.d / "job"; (job / "charts").mkdir(parents=True)
        v = {"id": "s0_1", "type": "chart", "chart": SPECS[0]}
        s = {"visuals": [v], "vo": "x", "title": "t"}
        with patch.object(explainer, "_backdrop", return_value=(self.pic, "the previous picture, blurred")), \
                patch.object(explainer, "_link", side_effect=lambda p, pub, sub: f"{sub}/{Path(p).name}"):
            got = explainer._lit_chart(job, self.d, v, s, 4.0, print)
        self.assertEqual(got["src"], "charts/_lit_s0_1.jpg")
        self.assertLess(dark_share(job / "charts" / "_lit_s0_1.jpg"), 0.5)

    def test_charts_never_render_stage_patterns(self):
        seen = {}
        def bd(job, v, s, slot, log, stage=True):
            seen["stage"] = stage; return None, "an abstract gradient"
        job = self.d / "job2"; (job / "charts").mkdir(parents=True)
        with patch.object(explainer, "_backdrop", side_effect=bd), \
                patch.object(explainer, "_link", side_effect=lambda p, pub, sub: p):
            explainer._lit_chart(job, self.d, {"id": "x", "chart": SPECS[2]}, {"visuals": []}, 3.0, print)
        self.assertIs(seen["stage"], False)

    def test_catalogued(self):
        self.assertIn("chart-dark", beat_smoke.CATALOG)


if __name__ == "__main__":
    unittest.main()
