"""2026-12-24: the Short's editorial pass grew each beat 1.7x + 15 words (272 -> 628 words for a 120 s Short, 214 s of narration).
A plan with word_cap lets the beats grow only as far as the requested length allows."""
import json
import unittest
from unittest.mock import MagicMock, patch

from studio import writer

BASE = "Fact one is here and it matters a lot to people who ship things around the world every day of the year."   # 22 words
GROWN = BASE + " Our view: that is bigger than it looks for everyone involved here. Which is great unless you write the manual."
REPLY = {"id": "b0", "vo": GROWN, "analysis": "Our view: that is bigger than it looks for everyone involved here.",
         "humor": "Which is great unless you write the manual."}


def run(plan):
    llm = MagicMock(); llm.trace.return_value.chat_json.return_value = {"sections": [REPLY]}
    with patch.object(writer, "fact_check"), patch.object(writer, "jargon_check"):
        writer._editorial_review_candidate(llm, plan, {}, "source text", {"editorial_attempts": 1}, lambda m: None)
    return llm


class WordCap(unittest.TestCase):
    def test_without_a_cap_the_beat_may_grow(self):
        plan = {"sections": [{"id": "b0", "vo": BASE}]}
        try: run(plan)
        except RuntimeError: self.fail("uncapped beat should pass")
        self.assertEqual(plan["sections"][0]["vo"], GROWN)

    def test_a_cap_at_the_current_length_stops_the_growth(self):
        plan = {"sections": [{"id": "b0", "vo": BASE}], "word_cap": 22}
        with self.assertRaises(RuntimeError):   # the grown beat (40 words) is over 22 * 1.0 + 3 (+10% slack): nothing passes
            run(plan)

    def test_cap_shows_in_the_max_words_asked(self):
        plan = {"sections": [{"id": "b0", "vo": BASE}], "word_cap": 30}
        llm = MagicMock(); llm.trace.return_value.chat_json.return_value = {"sections": [REPLY]}
        with patch.object(writer, "fact_check"), patch.object(writer, "jargon_check"):
            try: writer._editorial_review_candidate(llm, plan, {}, "source text", {"editorial_attempts": 1}, lambda m: None)
            except RuntimeError: pass
        sent = llm.trace.return_value.chat_json.call_args[0][1]
        self.assertIn('"max_words": 33', sent)   # int(30/22 * 22 + 3) = 33, not int(1.7 * 22 + 15) = 52


if __name__ == "__main__":
    unittest.main()


class FullScript(unittest.TestCase):
    def test_a_script_already_at_its_length_skips_the_pass(self):
        plan = {"sections": [{"id": "b0", "vo": BASE}], "word_cap": 20}
        llm = MagicMock(); logs = []
        out = writer.editorial_review(llm, plan, {}, "source text", {}, logs.append)
        self.assertIs(out, plan); self.assertFalse(llm.trace.called)
        self.assertTrue(any("skipped" in m for m in logs))
        self.assertNotIn("editorial_warnings", plan)
