"""2026-12-15 fixes: r11 Blender port/lock, source ledger races, editorial review per beat, STAGE silent quit."""
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from studio import source_visuals, writer  # noqa: E402
from studio.routelib.blender_mcp import gpu  # noqa: E402


class R11Blender(unittest.TestCase):
    def test_gpu_lock_file_is_studios_own(self):
        self.assertTrue(gpu._GPU_LOCK_FILE.is_file(), gpu._GPU_LOCK_FILE)

    def test_r11_never_runs_without_the_lock(self):
        with patch.object(gpu, "_load_gpu_lock", return_value=None):
            with self.assertRaises(RuntimeError):
                with gpu.gpu_lock("t", print):
                    pass

    def test_a_lock_held_by_the_calling_studio_step_is_not_waited_for(self):
        mod = MagicMock()
        with patch.object(gpu, "_load_gpu_lock", return_value=mod), patch.dict(os.environ, {"VS_GPU_LOCK_HELD": "1"}):
            with gpu.gpu_lock("t", lambda m: None):
                pass
        mod.acquire.assert_not_called()

    def test_a_busy_gpu_gives_up_instead_of_hanging(self):
        mod = MagicMock(); mod.acquire.return_value = False
        with patch.object(gpu, "_load_gpu_lock", return_value=mod), patch.dict(os.environ, {"VS_GPU_LOCK_HELD": "0"}):
            with self.assertRaises(RuntimeError):
                with gpu.gpu_lock("t", lambda m: None):
                    pass

    def test_own_port_away_from_the_token_guarded_addon(self):
        self.assertNotEqual(gpu.MCP_PORT, 9876)
        expr = gpu.startup_expr(9886)
        self.assertIn("blendermcp_port = 9886", expr)
        compile(expr, "<startup>", "exec")
        # bpy.ops answers hasattr() for any name: the add-on module is found through module __dict__s only
        self.assertIn('in (getattr(x, "__dict__", None) or {})', expr)

    def test_a_model_must_be_the_thing_itself_not_a_lookalike(self):
        from studio.routelib.blender_mcp.layout import relevance, _words
        a = lambda n, t="", d="": {"name": n, "tags": t, "category": "", "desc": d}
        self.assertEqual(relevance("ceramic coffee mug", a("Ceramic Pot", "ceramic, pot", "a ceramic coffee pot")), 0.0)
        self.assertEqual(relevance("oak trees", a("Oak Tree 01", "tree, oak")), 1.0)
        self.assertEqual(relevance("wooden desk", a("Wooden Table", "table, desk")), 1.0)
        self.assertEqual(_words("trees boxes benches glass"), ["tree", "box", "bench", "glass"])

    def test_the_planner_falls_back_to_the_script_model_when_ollama_hangs(self):
        from studio.routelib.blender_mcp import planner
        plan = {"title": "Mug", "sky": {"query": "studio"}, "objects": [{"name": "mug", "query": "mug"}],
                "camera": {"move": "orbit"}}
        notes = []
        with patch.object(planner, "_plan_local", side_effect=TimeoutError("read timed out")), \
                patch.object(planner, "_plan_remote", return_value=planner.normalize(plan)):
            got = planner.plan_shot("a mug", notes.append)
        self.assertEqual(got["objects"][0]["name"], "mug")
        self.assertIn("script model", notes[0])


class SourceLedger(unittest.TestCase):
    def test_a_ledger_with_a_stale_tail_still_reads(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "usage.json"
            p.write_text(json.dumps({"s1": {"asset": "a.mp4"}}, indent=2) + ' fair use"\n  }\n}', encoding="utf-8")
            self.assertEqual(source_visuals.read_ledger(p), {"s1": {"asset": "a.mp4"}})

    def test_parallel_beats_keep_every_entry(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "usage.json"
            ts = [threading.Thread(target=source_visuals.ledger_set, args=(p, f"s{i}", {"asset": "x" * (i * 50)}))
                  for i in range(12)]
            for t in ts: t.start()
            for t in ts: t.join()
            led = json.loads(p.read_text(encoding="utf-8"))
            self.assertEqual(len(led), 12)


class EditorialPerBeat(unittest.TestCase):
    def test_a_joke_written_only_in_the_humor_field_goes_into_vo(self):
        vo = "Concat is free. No account, no watermark, no cloud uploads. Our take: the checklist is the flex."
        joke = "No account, no watermark, no cloud uploads, so the only thing it uploads is your expectations."
        got = writer._editorial_insert(vo, joke)
        self.assertTrue(writer._editorial_span(got, joke))
        self.assertEqual(got.count("No account"), 1)
        self.assertEqual(writer._editorial_insert(vo, "Our take: the checklist is the flex."), vo)

    def test_beats_that_passed_are_kept_when_another_never_passes(self):
        plan = {"sections": [{"id": "b0", "vo": "Fact one is here and it matters a lot to people."},
                             {"id": "b1", "vo": "Fact two is here and it matters a lot to people."}]}
        good = {"id": "b0", "vo": "Fact one is here and it matters a lot to people. Our view: that is bigger than it looks. "
                                  "Which is great unless you write the manual.",
                "analysis": "Our view: that is bigger than it looks.", "humor": "Which is great unless you write the manual."}
        bad = {"id": "b1", "vo": "x " * 400, "analysis": "x", "humor": "x x"}
        llm = MagicMock()
        llm.trace.return_value.chat_json.return_value = {"sections": [good, bad]}
        with patch.object(writer, "fact_check"), patch.object(writer, "jargon_check"):
            writer._editorial_review_candidate(llm, plan, {}, "source text", {"editorial_attempts": 2}, lambda m: None)
        self.assertIn("editorial", plan["sections"][0])
        self.assertNotIn("editorial", plan["sections"][1])
        self.assertEqual(plan["sections"][1]["vo"], "Fact two is here and it matters a lot to people.")
        # the second attempt asked only for the beat that failed
        second = llm.trace.return_value.chat_json.call_args_list[1][0][1]
        self.assertIn('"b1"', second); self.assertNotIn('"id": "b0"', second.split("SCRIPT:")[1].split("SOURCE")[0])


class StageSilentQuit(unittest.TestCase):
    def test_the_video_render_retries_once_when_the_renderer_quits_silently(self):
        src = (Path(__file__).resolve().parents[1] / "app" / "studio" / "stage_rung.py").read_text(encoding="utf-8")
        self.assertIn("the STAGE renderer quit with no output (exit", src)
        self.assertIn("the renderer quit with exit code", src)


if __name__ == "__main__":
    unittest.main()
