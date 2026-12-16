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


class ShortAnimateOrder1216(unittest.TestCase):
    """Regression (Grok 12-16): director compared media_plan.use()'s dict to "animate", so animate beats lost their dynamic rungs."""

    def test_animate_beat_keeps_dynamic_rungs_first(self):
        from app.studio import director, media_plan
        names = ["source", "physics_react", "threejs", "flow_batch", "ai_image", "card"]
        plan = {"b1": {"use": "animate", "query": "x"}, "b2": {"use": "ai"}}
        with mock.patch.object(media_plan, "use", lambda job, kind, bid: plan.get(bid)):
            self.assertEqual(director.short_flow_order(names, "j", "b1", {"b1", "b2"}, {}), names)
            moved = director.short_flow_order(names, "j", "b2", {"b1", "b2"}, {})
            self.assertLess(moved.index("flow_batch"), moved.index("physics_react"))
            self.assertEqual(director.short_flow_order(names, "j", "b3", {"b1", "b2"}, {}), names)   # no Flow picture
            self.assertEqual(media_plan.planned_use("j", "short", "b1"), "animate")
            self.assertIsNone(media_plan.planned_use("j", "short", "b9"))


class Folded1216(unittest.TestCase):
    """Grok spec 12-16: Koda is asked only for picture beats; a folded beat's delivery goes to its parent."""

    def _plan(self):
        vo = " ".join(["word"] * 260)   # ~100 s of narration -> about 4-5 pictures kept of 10
        return {"sections": [{"id": "s0", "vo": vo, "visuals": [{"id": f"s0_{i}", "type": "motion", "prompt": "x"} for i in range(10)]}]}

    def test_folded_map_matches_thin(self):
        import copy
        from app.studio import conveyor
        plan = self._plan(); fold = conveyor.folded({}, plan)
        self.assertFalse(plan["sections"][0].get("thinned"))   # the job's plan is untouched
        p2 = copy.deepcopy(plan); conveyor.thin({}, p2, lambda m: None)
        kept = {v["id"] for v in p2["sections"][0]["visuals"]}
        self.assertTrue(fold); self.assertTrue(set(fold.values()) <= kept); self.assertFalse(set(fold) & kept)

    def test_plan_requests_skip_folded_beats(self):
        from app.studio import stock_exchange as sx, media_plan
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEMP")) as d:
            job = Path(d); plan = self._plan(); (job / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
            beats = [{"id": v["id"], "kind": "long", "vo": "v", "shot": "s", "queries": [], "source": False} for v in plan["sections"][0]["visuals"]]
            logs = []
            with mock.patch.object(media_plan, "beats_of", lambda job: beats), \
                 mock.patch.object(sx, "_filled_in_plan", lambda job: set()), \
                 mock.patch.object(sx, "_entry", lambda job, kind, bid, *a, **k: {"beat": bid}), \
                 mock.patch.object(sx, "_gen_entry", lambda *a, **k: None):
                reqs = sx.plan_requests(job, {}, logs.append)
            from app.studio import conveyor
            fold = conveyor.folded({}, plan)
            self.assertEqual({r["beat"] for r in reqs} & set(fold), set())
            self.assertTrue(any("folded into" in x for x in logs))

    def test_children_of(self):
        from app.studio import conveyor
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEMP")) as d:
            (Path(d) / "plan.json").write_text(json.dumps({"sections": [{"visuals_folded": {"s0_1": "s0_0", "s0_3": "s0_2"}}]}), encoding="utf-8")
            self.assertEqual(conveyor.children_of(d, "s0_0"), ["s0_1"])


class Inventory1216(unittest.TestCase):
    """Grok spec 12-16 item 1: one inventory per job; nothing judged twice; deliveries in within seconds."""

    def _job(self, d):
        job = Path(d) / "20261216_000001"; (job / "build" / "conveyor_flow").mkdir(parents=True)
        (job / "state.json").write_text("{}", encoding="utf-8")
        return job

    def test_sync_reads_flow_and_koda_files(self):
        from app.studio import inventory
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEMP")) as d:
            job = self._job(d); (job / "build" / "conveyor_flow" / "s0_2.jpg").write_bytes(b"x")
            clip = job / "assets" / "long_s0_4_stock.mp4"; clip.parent.mkdir(); clip.write_bytes(b"x")
            led = {"requests": {"r1": {"beat": "s0_4", "target_path": str(clip), "query": "hummingbird hovering"},
                                "r2": {"beat": "s0_6", "target_path": str(job / "assets" / "missing.mp4")}}}
            (job / "build" / "stock_exchange.json").write_text(json.dumps(led), encoding="utf-8")
            self.assertEqual(inventory.sync(job), 2)
            self.assertEqual(inventory.sync(job), 0)   # idempotent
            self.assertEqual([e["kind"] for e in inventory.for_beat(job, "s0_4")], ["koda_clip"])
            self.assertTrue((job / "build" / inventory.FILE).is_file())
            inventory.forget(job)

    def test_a_candidate_is_judged_once(self):
        import time
        from app.studio import conveyor, inventory
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEMP")) as d:
            job = self._job(d); img = job / "build" / "conveyor_flow" / "s0_2.jpg"; img.write_bytes(b"x")
            calls = []
            def fake(cfg, image, prompt, timeout): calls.append(1); return '{"score": 2, "seen": "a hummingbird at a feeder"}'
            with mock.patch.object(conveyor, "_vision", fake):
                a = conveyor.check({}, img, "a line", "a shot", time.time() + 60, True, lambda *x: None)
                m = {}
                b = conveyor.check({}, img, "a line", "a shot", time.time() + 60, True, lambda *x: None, meta=m)
                conveyor.check({}, img, "another line", "a shot", time.time() + 60, True, lambda *x: None)
            self.assertEqual(a, b); self.assertEqual(len(calls), 2); self.assertEqual(m.get("score"), 2)
            inventory.forget(job)

    def test_watch_ingests_a_delivery_within_seconds(self):
        import time, threading
        from app.studio import inventory
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEMP")) as d:
            job = self._job(d); ev = threading.Event()
            t = inventory.watch(job, ev.is_set, every=0.1)
            (job / "build" / "conveyor_flow" / "s1_0.jpg").write_bytes(b"x")
            deadline = time.time() + 3
            while time.time() < deadline and not inventory.for_beat(job, "s1_0"): time.sleep(0.05)
            ev.set(); t.join(2)
            self.assertTrue(inventory.for_beat(job, "s1_0"))
            inventory.forget(job)


class WatcherStops1216(unittest.TestCase):
    def test_watcher_stops_when_the_walk_raises(self):
        from app.studio import conveyor, inventory
        seen = {}
        def fake_watch(job, stop, every=5, log=None): seen["stop"] = stop; seen["every"] = every
        def boom(*a, **k):
            inv_done = a[6]
            inventory.watch("j", lambda: inv_done.is_set(), every=5)
            raise RuntimeError("walk crashed")
        with mock.patch.object(inventory, "watch", fake_watch), mock.patch.object(conveyor, "_run", boom):
            with self.assertRaises(RuntimeError): conveyor.run({}, "j", {}, lambda *a: None)
        self.assertTrue(seen["stop"]())

    def test_judge_version_changes_with_the_prompt(self):
        from app.studio import conveyor
        a = conveyor.judge_version({})
        with mock.patch.object(conveyor, "CHECK", conveyor.CHECK + " "):
            self.assertNotEqual(conveyor.judge_version({}), a)
        self.assertNotEqual(conveyor.judge_version({"vet_model": "other"}), a)


class NamedPerson1216(unittest.TestCase):
    """Grok 12-16 (job 141425, s1_2): a kestrel on the "American Pacific coast" got the named-person clause."""

    def test_places_are_not_people(self):
        from app.studio import imagebot_rung as ib
        for shot in ("Over a windswept cliff top on the American Pacific coast, a kestrel hovers", "A map of North America",
                     "Central America from orbit", "Grey Sea under a pale sky", "Rain over the Pacific Northwest forests"):
            self.assertEqual(ib._named_people({}, {}, shot), [], shot)
            self.assertNotIn("real, named person", ib.prompt_for(shot, False, ib._named_people({}, {}, shot)))
        self.assertTrue(ib._named_people({}, {}, "Jensen Huang at a podium in a dark hall"))

    def test_the_beats_own_people_win(self):
        from app.studio import imagebot_rung as ib, media_plan
        self.assertEqual(ib._named_people({}, {"people": ["Ada Lovelace"]}, "a candle-lit study"), ["Ada Lovelace"])
        with mock.patch.object(media_plan, "use", lambda job, kind, bid: {"use": "ai", "person": "Ada Lovelace"} if kind == "long" else None):
            self.assertEqual(ib._named_people({}, {}, "a candle-lit study with brass gears", "job", "s0_1"), ["Ada Lovelace"])

    def test_policy_safe_ignores_place_names(self):
        from app.studio import people
        p = "A storm hits the American Pacific coast and destroys a pier."
        self.assertEqual(people.policy_safe(p), p)
