"""Grok 12-16 stock-coordination spec, job 20261216_141425: Koda writes some results with a UTF-8 BOM (3 _gen clips at 17:02)."""
import json, os, tempfile, unittest
from pathlib import Path
from unittest import mock


class BomResults1216(unittest.TestCase):
    def test_ready_reads_a_bom_result(self):
        from app.studio import stock_exchange as sx
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEMP")) as d:
            rp = Path(d) / "ex"; (rp / ".git").mkdir(parents=True); (rp / "stock_results").mkdir()
            job = Path(d) / "job"; (job / "build").mkdir(parents=True); target = job / "assets" / "long_s0_2_stock.mp4"
            rid = sx._rid(job, "long", "s0_2")
            led = {"sent": {"at": 1}, "requests": {rid: {"request_id": rid, "target_path": str(target)}}}
            (job / "build" / "stock_exchange.json").write_text(json.dumps(led), encoding="utf-8")
            (rp / "stock_results" / f"{rid}.json").write_bytes(b"\xef\xbb\xbf" + json.dumps(
                {"status": "delivered", "source": "Coverr", "licence": "Coverr License"}).encode("utf-8"))
            logs = []
            with mock.patch.object(sx, "on", lambda cfg: True), mock.patch.object(sx, "repo", lambda cfg: rp), \
                 mock.patch.object(sx, "_pull", lambda rp: None), mock.patch.object(sx, "verify", lambda e, r: (True, "")), \
                 mock.patch.object(sx, "_lp", lambda job: Path(job) / "build" / "stock_exchange.json", create=True):
                got = sx.ready({}, job, "long", "s0_2", logs.append)
            self.assertIsNotNone(got, logs)
            self.assertFalse(any("not read" in x for x in logs), logs)


class BarAndSeed1216(unittest.TestCase):
    def test_made_beats_accept_two_of_three(self):
        from app.studio import conveyor
        c = {"cfg": {}, "pool": {"look": "made"}}
        with mock.patch.object(conveyor, "look_of", lambda row: "made"), mock.patch.object(conveyor, "_avoid", lambda c: ""):
            self.assertEqual(conveyor._real_media(c)["need"], 2)

    def test_seed_scene_only_for_animate_beats(self):
        import time
        from app.studio import conveyor, scene_lib, media_plan
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEMP")) as d:
            n = {"r": 0}
            def fake_render(*a, **k): n["r"] += 1; return Path(d) / "s.mp4", "seed_fill"
            c = {"cfg": {"conveyor_seed_scene_share": 1.0}, "deadline": time.time() + 500, "secs": 6, "out": Path(d) / "o.mp4",
                 "log": lambda *a: None, "idx": 1, "job": Path(d), "bid": "s0_2", "vo": "a bird"}
            with mock.patch.object(scene_lib, "render", fake_render), mock.patch.object(scene_lib, "pick", lambda *a, **k: "seed_fill"), \
                 mock.patch.object(conveyor, "render_still", lambda *a, **k: "push_in"):
                with mock.patch.object(media_plan, "use", lambda *a: {"use": "stock"}):
                    out, how = conveyor.move_picture(dict(c), Path(d) / "p.jpg", "imagebot")
                self.assertEqual(n["r"], 0); self.assertIn("camera move", how)
                with mock.patch.object(media_plan, "use", lambda *a: {"use": "animate"}):
                    out, how = conveyor.move_picture(dict(c), Path(d) / "p.jpg", "imagebot")
                self.assertEqual(n["r"], 1)
