"""Grok 12-16: a kept picture's span starts where its OWN line is in the narration (lines differ in length), and the smoke
check flags a picture whose slot no longer says the line it was judged for."""
import unittest
from unittest import mock

from app.studio import conveyor, explainer as X


def _section():
    # 6 lines of very different lengths: an index share (i/6) would put line 4 far from where it is spoken
    lines = [" ".join([f"a{k}"] + [f"x{k}{j}" for j in range(n)]) for k, n in enumerate((5, 40, 5, 5, 60, 5))]
    vis = [{"id": f"s1_{k}", "type": "motion", "prompt": "p", "director": {"vo": l}} for k, l in enumerate(lines)]
    return {"id": "s1", "vo": " ".join(lines), "visuals": vis}, lines


class LineStarts(unittest.TestCase):
    def test_found_lines(self):
        s, lines = _section()
        words = s["vo"].split(); at = conveyor.line_starts(words, s["visuals"])
        pos = 0
        for k, l in enumerate(lines):
            self.assertAlmostEqual(at[k], pos / len(words) if k else 0.0, places=6); pos += len(l.split())

    def test_lineless_visual_sits_between_neighbours(self):
        s, _ = _section(); s["visuals"][2] = {"id": "chart", "type": "chart"}
        at = conveyor.line_starts(s["vo"].split(), s["visuals"])
        self.assertTrue(at[1] < at[2] < at[3])

    def test_reworded_line_only_that_picture_falls_back(self):
        s, lines = _section(); s["visuals"][3]["director"]["vo"] = "a reworded line that was never said"
        logs = []
        words = s["vo"].split(); at = conveyor.line_starts(words, s["visuals"], logs.append, "s1")
        good = conveyor.line_starts(words, _section()[0]["visuals"])
        for k in (0, 1, 2, 4, 5): self.assertAlmostEqual(at[k], good[k])   # the found lines keep their own places
        self.assertTrue(at[2] < at[3] < at[4])                                 # the reworded one sits between them
        self.assertTrue(any("LINE NOT FOUND s1_3" in m for m in logs))

    def test_four_word_head_and_numbers(self):
        vis = [{"id": "a", "director": {"vo": "Birds fly far."}},
               {"id": "b", "director": {"vo": "It loses 1% of its weight, then sleeps all night"}}]
        words = "Birds fly far. It loses one percent of its weight overnight and sleeps".split()
        at = conveyor.line_starts(words, vis)
        self.assertAlmostEqual(at[1], 3 / len(conveyor._norm_words(" ".join(words))))

    def test_nothing_found_falls_back_to_shares(self):
        s, _ = _section()
        for v in s["visuals"]: v["director"]["vo"] = "zzz yyy xxx www vvv uuu"
        self.assertEqual(conveyor.line_starts(s["vo"].split(), s["visuals"]), [k / 6 for k in range(6)])

    def test_slot_bounds_logs_its_fallback(self):
        logs = []
        X.slot_bounds([], [{"id": "a", "span": [0, 0.5]}, {"id": "b", "span": [0.5, 1]}], 10.0, log=logs.append, sid="s4")
        self.assertTrue(any("s4 falls back to the equal split" in m for m in logs))
        logs.clear(); X.slot_bounds([("w", 0, 0.3)], [{"id": "a"}, {"id": "b"}], 10.0, log=logs.append, sid="s4")
        self.assertEqual(logs, [])   # an unthinned section is the normal split, not a fallback

    def test_thin_span_follows_the_spoken_line(self):
        s, lines = _section(); plan = {"sections": [s]}
        conveyor.thin({"conveyor_beat_secs": 22}, plan, lambda m: None)
        words = " ".join(lines).split()
        for v in s["visuals"][1:]:
            k = int(v["id"].split("_")[1])
            self.assertEqual(words[int(round(v["span"][0] * len(words)))], f"a{k}")   # the slot opens on its own first word


class VoSlices(unittest.TestCase):
    def _run(self, s):
        wt = [(w, i * 0.4, i * 0.4 + 0.3) for i, w in enumerate(s["vo"].split())]
        with mock.patch.object(X, "section_words", return_value=(wt, [])), \
             mock.patch.object(X, "spoken_dur", return_value=len(wt) * 0.4):
            return conveyor.vo_slices({}, "G:/claude_work/tmp", {"sections": [{"id": "s0", "vo": "", "visuals": []}, s]},
                                      log=lambda m: None)

    def test_clean_when_slots_say_the_line(self):
        s, _ = _section(); conveyor.thin({"conveyor_beat_secs": 22}, {"sections": [s]}, lambda m: None)
        self.assertEqual(self._run(s), {})

    def test_flags_a_slot_that_lost_its_line(self):
        s, lines = _section(); conveyor.thin({"conveyor_beat_secs": 22}, {"sections": [s]}, lambda m: None)
        v = s["visuals"][-1]
        v["director"]["vo_line"] = lines[1]   # judged for line 1, but plays at the end
        self.assertIn(v["id"], self._run(s))


if __name__ == "__main__":
    unittest.main()
