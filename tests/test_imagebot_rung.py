"""ImageBot rung (2026-12-15): the Node CLI is mocked; nothing reaches Grok Bot, nothing renders."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from studio import imagebot_rung, rungs, qc_repair, rung_walk  # noqa: E402


def _cli_result(stdout, rc=0):
    return subprocess.CompletedProcess([], rc, stdout, "")


class ImageBotRung(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.bridge = d / "bridge"; self.bridge.mkdir()
        (self.bridge / "imagebot_request.mjs").write_text("// stub", encoding="utf-8")
        self.node = d / "node.exe"; self.node.write_bytes(b"x")
        self.out = d / "ImageBot"; self.out.mkdir()
        self.job = d / "job"; (self.job / "build").mkdir(parents=True)
        self.cfg = {"imagebot_bridge": str(self.bridge), "imagebot_node": str(self.node), "imagebot_dir": str(self.out),
                    "imagebot_timeout": 180,
                    "imagebot_allow_in_tests": True}   # subprocess is mocked in these tests
        self.logs = []

    def tearDown(self):
        self.tmp.cleanup()

    def _picture(self, name="mug.jpg", age=0):
        p = self.out / name
        p.write_bytes(b"\xff\xd8" + b"0" * 5000)
        if age: t = time.time() - age; os.utime(p, (t, t))
        return p

    def test_sits_right_after_grok_and_nothing_else_moves(self):
        names = list(rungs.SHARED_RUNG_NAMES)
        self.assertEqual(names[names.index("grok") + 1], "imagebot")
        self.assertEqual([n for n in names if n != "imagebot"],
                         ["stock", "grok", "meta_chain", "ai_image", "chatgpt_chain", "unreal", "blender", "physics_react", "video",
                          "cloud", "marble", "local_i2v_own_frame", "wangp", "static_image", "studio3d", "physics", "motion",
                          "hyperframes", "threejs", "stylized", "card"])
        self.assertIn("imagebot", dict(qc_repair.RUNGS))
        self.assertEqual(rung_walk.TAGS["imagebot"], "GENERATED · GROK")

    def test_a_good_reply_is_used(self):
        pic = {}
        def run(cmd, **kw):
            pic["p"] = self._picture()
            self.assertIn("--prompt-file", cmd); self.assertEqual(kw["timeout"], 195)
            return _cli_result(json.dumps({"ok": True, "path": str(pic["p"]), "reply": str(pic["p"])}))
        with patch.object(imagebot_rung.subprocess, "run", side_effect=run):
            got, why = imagebot_rung.request(self.cfg, "a mug", self.job / "w", self.logs.append)
        self.assertEqual(got, pic["p"]); self.assertIn("ImageBot picture", why)

    def test_timeout_no_path_old_or_foreign_file_all_climb(self):
        cases = [
            subprocess.TimeoutExpired("node", 195),
            _cli_result(json.dumps({"ok": False, "reason": 'no reply within 170 s (an "Allow once" click may be waiting)'})),
            _cli_result(json.dumps({"ok": True, "path": str(self._picture("old.jpg", age=3600))})),
            _cli_result(json.dumps({"ok": True, "path": str(Path(self.tmp.name) / "elsewhere.jpg")})),
            _cli_result(json.dumps({"ok": True, "path": str(self.out / "missing.jpg")})),
            _cli_result("not json"),
        ]
        for c in cases:
            with patch.object(imagebot_rung.subprocess, "run", side_effect=[c] if isinstance(c, Exception) else None,
                              return_value=None if isinstance(c, Exception) else c):
                got, why = imagebot_rung.request(self.cfg, "a mug", self.job / "w", self.logs.append)
            self.assertIsNone(got, why)
            self.assertTrue(why)

    def test_never_parallel_and_never_waits(self):
        self.assertTrue(imagebot_rung._LOCK.acquire(blocking=False))
        try:
            with patch.object(imagebot_rung.subprocess, "run") as run:
                got, why = imagebot_rung.request(self.cfg, "a mug", self.job / "w", self.logs.append)
            run.assert_not_called()
            self.assertIsNone(got); self.assertIn("busy", why)
        finally:
            imagebot_rung._LOCK.release()

    def test_make_fits_like_grok_and_counts_toward_the_cap(self):
        def run(cmd, **kw):
            return _cli_result(json.dumps({"ok": True, "path": str(self._picture())}))
        def finish(cfg, raw, out, work, log, W, H, job=None):
            Path(out).write_bytes(b"\xff\xd8" + b"1" * 6000); return out
        work = self.job / "build" / "b1" / "imagebot"
        with patch.object(imagebot_rung.subprocess, "run", side_effect=run), \
                patch("studio.grok_rung._finish", side_effect=finish) as fin:
            still, why = imagebot_rung.make(self.cfg, self.job, "b1", "a white ceramic mug on an oak desk", work, self.logs.append, 1080, 1920)
        self.assertEqual(still, work / imagebot_rung.FIT)
        self.assertEqual(fin.call_args[0][5:7], (1080, 1920))
        self.assertEqual(imagebot_rung.made(self.job), 1)
        with patch.object(imagebot_rung.subprocess, "run") as run:
            got, why = imagebot_rung.make(dict(self.cfg, imagebot_max=1), self.job, "b2", "a red truck on a dusty road", self.job / "build" / "b2",
                                          self.logs.append)
        run.assert_not_called(); self.assertIsNone(got); self.assertIn("imagebot_max", why)

    def test_switched_off(self):
        got, why = imagebot_rung.make(dict(self.cfg, imagebot_enabled=False), self.job, "b", "x", self.job / "w", print)
        self.assertIsNone(got); self.assertIn("off", why)
        self.assertEqual(rung_walk._switched_off("imagebot", {"imagebot_enabled": False})[0], "skipped")

    def test_prompt_shape_seed_and_no_face_for_a_named_person(self):
        p = imagebot_rung.prompt_for("Jensen Huang on stage", vertical=True, people=["Jensen Huang"], seeded=True)
        self.assertIn("9:16", p); self.assertIn("attached reference picture", p); self.assertIn("never a face", p)
        self.assertIn("16:9", imagebot_rung.prompt_for("a mug", vertical=False))
        self.assertTrue(imagebot_rung._named_people({}, {}, "Jensen Huang walks in"))


class PromptArrivesWhole(unittest.TestCase):
    """2026-12-15: ImageBot got "...photorealistic: a beat." Placeholders never go out, tests never reach Grok Bot,
    and a real description reaches the CLI byte for byte."""

    TRICKY = 'A 1970s-era "Moon-shot" rocket\'s nose cone - lit at dusk & seen from below <low angle> | wide\nThe crew\'s gantry rises to the left.'

    def test_placeholders_and_empty_descriptions_climb(self):
        for shot in ("a beat", "beat", "", "  ", "The scene.", "x", "two words"):
            with patch.object(imagebot_rung.subprocess, "run") as run:
                got, why = imagebot_rung.make({"imagebot_allow_in_tests": True}, Path(tempfile.gettempdir()), "b", shot,
                                              Path(tempfile.mkdtemp()), lambda m: None)
            run.assert_not_called(); self.assertIsNone(got, shot); self.assertTrue(why)

    def test_tests_never_reach_the_real_cli(self):
        with patch.object(imagebot_rung.subprocess, "run") as run:
            got, why = imagebot_rung.request({}, "a red truck on a dusty road", Path(tempfile.mkdtemp()), print)
        run.assert_not_called(); self.assertIsNone(got); self.assertIn("tests", why)

    def test_hyphens_quotes_apostrophes_and_newlines_reach_the_cli_unchanged(self):
        node = Path(r"C:\Program Files\nodejs\node.exe")
        if not node.is_file(): self.skipTest("Node not installed")
        with tempfile.TemporaryDirectory() as d:
            d = Path(d); bridge = d / "bridge"; bridge.mkdir(); out = d / "ImageBot"; out.mkdir()
            # a stand-in CLI: reads --prompt-file exactly as the real one does, writes it back, "makes" a picture
            (bridge / "imagebot_request.mjs").write_text(r"""
import fs from 'node:fs';
const a = n => process.argv[process.argv.indexOf(n) + 1];
const text = fs.readFileSync(a('--prompt-file'), 'utf8');
fs.writeFileSync(process.env.ECHO_TO, text, 'utf8');
const pic = process.env.PIC; fs.writeFileSync(pic, Buffer.alloc(4000, 1));
process.stdout.write(JSON.stringify({ ok: true, path: pic, reply: pic }) + '\n');
""", encoding="utf-8")
            echo, pic = d / "echo.txt", out / "p.jpg"
            cfg = {"imagebot_bridge": str(bridge), "imagebot_node": str(node), "imagebot_dir": str(out),
                   "imagebot_allow_in_tests": True}
            sent = imagebot_rung.prompt_for(self.TRICKY, vertical=False)
            with patch.dict(os.environ, {"ECHO_TO": str(echo), "PIC": str(pic)}):
                got, why = imagebot_rung.request(cfg, sent, d / "work", print)
            self.assertEqual(got, pic, why)
            # bytes, not text mode: text mode would hide a "\n" -> "\r\n" change made on the way
            self.assertEqual(echo.read_bytes(), sent.encode("utf-8"))
            self.assertNotIn(b"\r\n", (d / "work" / "imagebot_prompt.txt").read_bytes())
            self.assertIn(self.TRICKY, echo.read_text(encoding="utf-8"))

    def test_the_exact_prompt_is_logged(self):
        logs = []
        with patch.object(imagebot_rung, "request", return_value=(None, "no answer within 180 s")):
            imagebot_rung.make({}, Path(tempfile.mkdtemp()), "b9", self.TRICKY, Path(tempfile.mkdtemp()), logs.append)
        line = next(l for l in logs if "imagebot prompt:" in l)
        self.assertIn(repr(imagebot_rung.prompt_for(self.TRICKY, False))[1:40], line)


if __name__ == "__main__":
    unittest.main()
