"""ImageBot clips (owner 2026-12-15): the CLI and the fit are mocked; nothing reaches Grok Bot, nothing renders."""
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

from studio import imagebot_rung, config, grok_rung  # noqa: E402

NODE = Path(r"C:\Program Files\nodejs\node.exe")
JS = Path(__file__).resolve().parents[1] / "app" / "studio" / "imagebot_js"
SHOT = "A stone courtyard in Jerusalem at dawn, pilgrims walking past an old olive tree"


def _ok(path):
    return subprocess.CompletedProcess([], 0, json.dumps({"ok": True, "path": str(path)}) + "\n", "")


class ImageBotClips(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); d = Path(self.tmp.name)
        self.bridge = d / "bridge"; self.bridge.mkdir(); (self.bridge / "imagebot_request.mjs").write_text("//", encoding="utf-8")
        self.node = d / "node.exe"; self.node.write_bytes(b"x")
        self.out = d / "ImageBot"; self.out.mkdir()
        self.job = d / "job"; (self.job / "build").mkdir(parents=True)
        p = patch.object(imagebot_rung, "CLIENT", self.bridge); p.start(); self.addCleanup(p.stop)
        self.real_stoppable = imagebot_rung._run_stoppable   # the stop test uses the real one with a mocked Popen
        q = patch.object(imagebot_rung, "_run_stoppable",
                         side_effect=lambda cmd, limit, stop, flags: imagebot_rung.subprocess.run(cmd, timeout=limit))
        q.start(); self.addCleanup(q.stop)
        self.cfg = {"imagebot_port_on": True, "imagebot_node": str(self.node), "imagebot_dir": str(self.out), "imagebot_allow_in_tests": True,
                    "imagebot_video_on": True, "imagebot_clips_max": 2}
        self.logs = []

    def tearDown(self):
        self.tmp.cleanup()

    def _clip(self, name="clip-3-0.mp4", size=30000):
        p = self.out / name; p.write_bytes(b"\0\0\0\x18ftypmp42" + b"0" * size); return p

    def _fit(self, cfg, raw, out, work, log, W, H, job=None):
        Path(out).write_bytes(b"fitted" * 3000); return Path(out)

    def test_off_by_default_until_the_real_test(self):
        self.assertFalse(config.DEFAULTS.get("imagebot_video_on", True))
        self.assertIsNone(imagebot_rung.start_clips({}, self.job, [{"id": "s1_1", "shot": SHOT}], self.logs.append))

    def test_never_asks_for_a_resolution(self):
        p = imagebot_rung.clip_prompt(SHOT, vertical=False)
        for word in ("480p", "720p", "1080p", "4k", "resolution", "HD"):
            self.assertNotIn(word.lower(), p.lower())
        self.assertIn("16:9", p); self.assertIn("9:16", imagebot_rung.clip_prompt(SHOT, vertical=True))

    def test_video_flag_and_long_timeout_reach_the_cli(self):
        seen = {}
        def run(cmd, **kw):
            seen["cmd"], seen["timeout"] = cmd, kw.get("timeout"); return _ok(self._clip())
        with patch.object(imagebot_rung.subprocess, "run", side_effect=run):
            got, why = imagebot_rung.request(self.cfg, "x y z w", self.job / "w", print, video=True, limit=600)
        self.assertTrue(got and "--video" in seen["cmd"], why)
        self.assertGreaterEqual(seen["timeout"], 600)
        self.assertIn("clip", why)

    def test_a_still_or_a_tiny_file_is_not_a_clip(self):
        still = self.out / "image-1-0.jpg"; still.write_bytes(b"\xff\xd8" + b"0" * 40000)
        with patch.object(imagebot_rung.subprocess, "run", return_value=_ok(still)):
            got, why = imagebot_rung.request(self.cfg, "x", self.job / "w", print, video=True)
        self.assertIsNone(got); self.assertIn("not a clip", why)
        tiny = self._clip("clip-1-0.mp4", size=100)
        with patch.object(imagebot_rung.subprocess, "run", return_value=_ok(tiny)):
            self.assertIsNone(imagebot_rung.request(self.cfg, "x", self.job / "w", print, video=True)[0])

    def test_pass_makes_up_to_the_cap_and_whatever_size_grok_sends_is_fitted_here(self):
        items = [{"id": f"s1_{i}", "shot": SHOT} for i in range(4)]
        with patch.object(imagebot_rung.subprocess, "run", side_effect=lambda *a, **k: _ok(self._clip())), \
                patch.object(grok_rung, "_finish", side_effect=self._fit) as fit:
            got = imagebot_rung.clip_pass(self.cfg, self.job, items, self.logs.append)
        self.assertEqual(sorted(got), ["s1_0", "s1_1"])           # imagebot_clips_max 2
        self.assertEqual(fit.call_count, 2)                        # upscale / blurred fill on our side
        self.assertTrue(imagebot_rung.ready_clip(self.job, "s1_0"))
        self.assertIsNone(imagebot_rung.ready_clip(self.job, "s1_3"))

    def test_first_refusal_limit_or_timeout_ends_the_pass(self):
        for fail in (subprocess.TimeoutExpired("node", 610),
                     subprocess.CompletedProcess([], 0, json.dumps({"ok": False, "reason": "rate limit reached"}) + "\n", "")):
            with patch.object(imagebot_rung.subprocess, "run", side_effect=[fail]) as run:
                got = imagebot_rung.clip_pass(self.cfg, self.job, [{"id": "a", "shot": SHOT}, {"id": "b", "shot": SHOT}], self.logs.append)
            self.assertEqual(got, {}); self.assertEqual(run.call_count, 1)
        self.assertTrue(any("no more clips" in l for l in self.logs))

    def test_one_content_refusal_skips_the_beat_a_second_ends_the_pass(self):
        no = subprocess.CompletedProcess([], 0, json.dumps({"ok": False, "reason": "I can't make that video, it is against policy"}) + "\n", "")
        items = [{"id": k, "shot": SHOT} for k in "abcd"]
        with patch.object(imagebot_rung.subprocess, "run", side_effect=[no, no, no]) as run:
            got = imagebot_rung.clip_pass(self.cfg, self.job, items, self.logs.append)
        self.assertEqual(got, {}); self.assertEqual(run.call_count, 2)

    def test_stop_ends_our_own_cli_and_frees_imagebot(self):
        class P:
            returncode = None; killed = False
            def communicate(self, timeout=None):
                if self.killed: return "", ""
                raise subprocess.TimeoutExpired("node", timeout)
            def kill(self): self.killed = True
        proc = P(); flag = []
        with patch.object(imagebot_rung.subprocess, "Popen", return_value=proc), \
                patch.object(imagebot_rung, "_run_stoppable", self.real_stoppable):
            got, why = imagebot_rung.request(self.cfg, "x", self.job / "w", print, video=True,
                                             stop=lambda: flag.append(1) or len(flag) > 1)
        self.assertIsNone(got); self.assertTrue(proc.killed); self.assertIn("stopped", why)

    def test_busy_imagebot_is_waited_out_in_the_background_not_counted_as_a_failure(self):
        calls = []
        def make(*a, **k):
            calls.append(1); return (None, "ImageBot is busy with another beat") if len(calls) == 1 else (self.job / "c.mp4", "ok")
        with patch.object(imagebot_rung, "make_clip", side_effect=make):
            got = imagebot_rung.clip_pass(self.cfg, self.job, [{"id": "a", "shot": SHOT}], self.logs.append, sleep=lambda s: None)
        self.assertIn("a", got); self.assertEqual(len(calls), 2)

    def test_a_clip_imagebot_calls_flawed_is_skipped(self):
        reply = "The clip is attached. It has two flaws: the scroll morphs open and the candle flame stays frozen."
        ok = subprocess.CompletedProcess([], 0, json.dumps({"ok": True, "path": str(self._clip()), "reply": reply}) + "\n", "")
        with patch.object(imagebot_rung.subprocess, "run", return_value=ok), \
                patch.object(grok_rung, "_finish", side_effect=self._fit) as fit:
            clip, why = imagebot_rung.make_clip(self.cfg, self.job, "s1_0", SHOT, print)
        self.assertIsNone(clip); self.assertIn("flaw", why); fit.assert_not_called()
        clean = subprocess.CompletedProcess([], 0, json.dumps({"ok": True, "path": str(self._clip("clip-9-0.mp4")),
                                                                "reply": "The 6-second clip is attached, 16:9, with no visible flaws."}) + "\n", "")
        with patch.object(imagebot_rung.subprocess, "run", return_value=clean), patch.object(grok_rung, "_finish", side_effect=self._fit):
            self.assertIsNotNone(imagebot_rung.make_clip(self.cfg, self.job, "s1_1", SHOT, print)[0])

    def test_a_beat_never_sees_half_a_clip(self):
        def fit(cfg, raw, out, work, log, W, H, job=None):
            self.assertIsNone(imagebot_rung.ready_clip(self.job, "s1_0"))   # still being written elsewhere
            return self._fit(cfg, raw, out, work, log, W, H, job)
        with patch.object(imagebot_rung.subprocess, "run", return_value=_ok(self._clip())), \
                patch.object(grok_rung, "_finish", side_effect=fit):
            clip, why = imagebot_rung.make_clip(self.cfg, self.job, "s1_0", SHOT, print)
        self.assertEqual(clip, imagebot_rung.clip_path(self.job, "s1_0"), why)

    def test_tests_never_start_the_real_pass(self):
        cfg = dict(self.cfg); cfg.pop("imagebot_allow_in_tests")
        self.assertIsNone(imagebot_rung.start_clips(cfg, self.job, [{"id": "a", "shot": SHOT}], print))

    def test_the_conveyor_uses_a_ready_clip_and_never_waits_for_one(self):
        src = (Path(imagebot_rung.__file__).parent / "conveyor.py").read_text(encoding="utf-8")
        self.assertIn("imagebot_rung.ready_clip(", src)
        self.assertIn("imagebot_rung.start_clips(", src)
        self.assertNotIn(".join()", src.split("def _r_makers")[1].split("\ndef ")[0])


@unittest.skipUnless(NODE.is_file(), "Node not installed")
class ClipClientJs(unittest.TestCase):
    def _node(self, code):
        r = subprocess.run([str(NODE), "--input-type=module", "-e", code], cwd=str(JS), capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr); return r.stdout.strip()

    def test_video_ext_reads_the_header(self):
        out = self._node("""
import { videoExt } from './grok_cdp.mjs';
const mp4 = Buffer.concat([Buffer.from([0,0,0,0x18]), Buffer.from('ftypmp42'), Buffer.alloc(32)]);
const webm = Buffer.concat([Buffer.from([0x1a,0x45,0xdf,0xa3]), Buffer.alloc(32)]);
console.log([videoExt(mp4), videoExt(webm), videoExt(Buffer.from('<html>nope</html>'))].join(','));""")
        self.assertEqual(out.split(",")[:2], ["mp4", "webm"])
        self.assertFalse(out.split(",")[2])

    def test_the_real_page_script_compiles_and_matches_mp4_links(self):
        # 2026-12-16 real test: "\\.mp4" lost its backslashes in the template string, the page script threw and the clip
        # read as "no clip". Compile the REAL script and run its link filter.
        out = self._node(r"""
import { REPLY_VIDEOS } from './grok_cdp.mjs';
const body = REPLY_VIDEOS([1]);
const AsyncFunction = (async () => {}).constructor;
new AsyncFunction('G', body);   // throws on a bad regex
const re = body.match(/filter\(h => (\/.*?\/i)\.test\(h\) &&/)[1];
const f = eval(re);
console.log([f.test('https://x.com/a.mp4'), f.test('https://x.com/a.mp4?x=1'), f.test('https://x.com/amp4')].join(','));""")
        self.assertEqual(out.splitlines()[-1], "true,true,false")

    def test_a_dead_holders_lock_is_stale(self):
        out = self._node("""
import { alive } from './imagebot_request.mjs';
console.log([alive(String(process.pid)), alive('999999'), alive('')].join(','));""")
        self.assertEqual(out.splitlines()[-1], "true,false,true")

    def test_attach_line_asks_for_the_mp4_and_no_resolution(self):
        out = self._node("""
import { withAttach, ATTACH_CLIP } from './imagebot_request.mjs';
console.log(JSON.stringify([withAttach('Make one 6-second video clip', true), ATTACH_CLIP]));""")
        sent, line = json.loads(out.splitlines()[-1])
        self.assertTrue(sent.endswith(line)); self.assertIn("MP4", line)
        self.assertNotRegex(sent, r"\d{3,4}p")


if __name__ == "__main__":
    unittest.main()
