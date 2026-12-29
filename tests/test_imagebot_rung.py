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
        p = patch.object(imagebot_rung, "CLIENT", self.bridge); p.start(); self.addCleanup(p.stop)
        self.cfg = {"imagebot_port_on": True, "imagebot_node": str(self.node), "imagebot_dir": str(self.out),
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
                          "hyperframes", "threejs", "stylized", "animated_still", "card"])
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
            cfg = {"imagebot_port_on": True, "imagebot_node": str(node), "imagebot_dir": str(out), "imagebot_allow_in_tests": True}
            sent = imagebot_rung.prompt_for(self.TRICKY, vertical=False)
            with patch.dict(os.environ, {"ECHO_TO": str(echo), "PIC": str(pic)}), \
                    patch.object(imagebot_rung, "CLIENT", bridge):
                got, why = imagebot_rung.request(cfg, sent, d / "work", print)
            self.assertEqual(got, pic, why)
            # bytes, not text mode: text mode would hide a "\n" -> "\r\n" change made on the way
            self.assertEqual(echo.read_bytes(), sent.encode("utf-8"))
            self.assertNotIn(b"\r\n", (d / "work" / "imagebot_prompt.txt").read_bytes())
            self.assertIn(self.TRICKY, echo.read_text(encoding="utf-8"))

    def test_the_exact_prompt_is_logged(self):
        logs = []
        with patch.object(imagebot_rung, "request", return_value=(None, "no answer within 180 s")):
            imagebot_rung.make({"imagebot_port_on": True}, Path(tempfile.mkdtemp()), "b9", self.TRICKY, Path(tempfile.mkdtemp()), logs.append)
        line = next(l for l in logs if "imagebot prompt:" in l)
        self.assertIn(repr(imagebot_rung.prompt_for(self.TRICKY, False))[1:40], line)


NODE = Path(imagebot_rung.NODE)


class OwnClient(unittest.TestCase):
    """Owner 2026-12-15: Video Studio has its OWN ImageBot client in this repo, nothing shared with the grok-bridge."""

    def test_the_client_lives_in_this_repo(self):
        repo = Path(__file__).resolve().parents[1]
        self.assertEqual(imagebot_rung.CLIENT, repo / "app" / "studio" / "imagebot_js")
        for f in ("imagebot_request.mjs", "grok_cdp.mjs"):
            text = (imagebot_rung.CLIENT / f).read_text(encoding="utf-8")
            self.assertNotIn("grok-bridge\\", text.replace("/", "\\").split("Taken from")[0])   # no path into the bridge
        req = (imagebot_rung.CLIENT / "imagebot_request.mjs").read_text(encoding="utf-8")
        self.assertIn("'grok_cdp.mjs'", req)

    def test_the_driver_never_starts_or_kills_grok_bot(self):
        drv = (imagebot_rung.CLIENT / "grok_cdp.mjs").read_text(encoding="utf-8")
        for bad in ("taskkill", "spawn(", "child_process", "winctl"):
            self.assertNotIn(bad, drv)

    @unittest.skipUnless(NODE.is_file(), "node not installed")
    def test_run_with_a_mocked_page(self):
        """run() with a stand-in driver: the picture is saved under studio, the attach line is added, the lock is freed."""
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            script = d / "t.mjs"
            script.write_text(r"""
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
const [cli, out, lock] = process.argv.slice(2);
const m = await import(pathToFileURL(cli).href);
let sent = null;
const grok = {
  exclusive: fn => fn(),
  sendMessage: async (text, o) => { sent = { text, bot: o.bot }; return { afterIndex: 0 }; },
  replyImages: async () => [{ src: 'x' }],
  saveImages: async dir => { fs.mkdirSync(dir, { recursive: true }); const f = path.join(dir, 'image-1-1.jpg');
                             fs.writeFileSync(f, Buffer.alloc(3000, 1)); return [{ file: f }]; },
  waitForReply: async () => ({ messages: [{ kind: 'bot', text: 'Here it is.' }] }),
  fullStatus: async () => ({}),
};
const r = await m.run({ prompt: 'A red "mug" - on a desk\nat dawn', grok, portCheck: async () => true, lock,
                        outDir: path.join(out, 'studio', 'run1') });
process.stdout.write(JSON.stringify({ r, sent, lockLeft: fs.existsSync(lock), root: m.ROOT }) + '\n');
""", encoding="utf-8")
            res = subprocess.run([str(NODE), str(script), str(imagebot_rung.CLIENT / "imagebot_request.mjs"),
                                  str(d / "ImageBot"), str(d / "ImageBot" / ".imagebot.lock")],
                                 capture_output=True, text=True, encoding="utf-8", timeout=60)
            out = json.loads(res.stdout.strip().splitlines()[-1])
            self.assertTrue(out["r"]["ok"], out)
            self.assertTrue(Path(out["r"]["path"]).is_file())
            self.assertEqual(out["sent"]["bot"], "ImageBot")
            self.assertTrue(out["sent"]["text"].startswith('A red "mug" - on a desk\nat dawn'))
            self.assertIn("Attach the image to your reply.", out["sent"]["text"])
            self.assertFalse(out["lockLeft"])
            self.assertTrue(out["root"].lower().endswith("imagebot\\studio"), out["root"])

    @unittest.skipUnless(NODE.is_file(), "node not installed")
    def test_the_chat_window_is_chosen_not_the_first(self):
        """Grok Bot review 2026-12-15: two renderer pages on port 9333; use the one with the bot list."""
        js = r"""
const m = await import(process.argv[1]);
const pages = [{ id: 'a', type: 'page', url: 'x/renderer/index.html' }, { id: 'b', type: 'page', url: 'x/renderer/index.html' },
               { id: 'c', type: 'page', url: 'x/overlay.html' }];
const chat = await m.pickPage(pages, async p => p.id === 'b');
const none = await m.pickPage(pages, async () => false);
const one = await m.pickPage([pages[2], pages[0]], async () => { throw new Error('not probed'); });
process.stdout.write(JSON.stringify([chat.id, none.id, one.id]) + '\n');
"""
        from urllib.request import pathname2url
        url = "file:" + pathname2url(str(imagebot_rung.CLIENT / "grok_cdp.mjs"))
        res = subprocess.run([str(NODE), "--input-type=module", "-e", js, url], capture_output=True, text=True,
                             encoding="utf-8", timeout=60)
        self.assertEqual(json.loads(res.stdout.strip().splitlines()[-1]), ["b", "a", "a"], res.stderr)

    @unittest.skipUnless(NODE.is_file(), "node not installed")
    def test_no_debug_port_means_no_restart(self):
        with tempfile.TemporaryDirectory() as d:
            pf = Path(d) / "p.txt"; pf.write_text("a red mug on a desk at dawn", encoding="utf-8")
            res = subprocess.run([str(NODE), str(imagebot_rung.CLIENT / "imagebot_request.mjs"), "--prompt-file", str(pf),
                                  "--wait", "20"], capture_output=True, text=True, encoding="utf-8", timeout=60,
                                 env=dict(os.environ, GROK_CDP_PORT="1", IMAGEBOT_BASE=d))
            out = json.loads(res.stdout.strip().splitlines()[-1])
            self.assertFalse(out["ok"]); self.assertIn("not restarting", out["reason"])
            self.assertFalse((Path(d) / ".imagebot.lock").exists())


if __name__ == "__main__":
    unittest.main()
