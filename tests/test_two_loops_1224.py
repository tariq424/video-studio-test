"""2026-12-24 (owner): the conveyor's stock work and rung work are two loops. Loop A finds and judges real footage for every
beat; a beat it cannot serve goes on the failed-stock queue; Loop B walks the rest of the ladder for those (card last)."""
import json
import threading
import time

from studio import conveyor, scene_lib


def _job(tmp_path, monkeypatch, n=4, state=None):
    job = tmp_path / "job"; (job / "build" / "conveyor").mkdir(parents=True)
    vis = [{"id": f"s0_{i}", "type": "motion", "prompt": "x"} for i in range(n)]
    plan = {"sections": [{"id": "s0", "vo": "a b c", "thinned": True, "visuals": vis}]}
    (job / "build" / "conveyor" / "pool.json").write_text(json.dumps({v["id"]: {"look": "specific"} for v in vis}), encoding="utf-8")
    if state: (job / "build" / "conveyor" / "state.json").write_text(json.dumps(state), encoding="utf-8")
    from studio import director, story_facts, footage
    monkeypatch.setattr(story_facts, "with_facts", lambda cfg, job, log: cfg)
    monkeypatch.setattr(director, "route_plan", lambda *a, **k: None)
    monkeypatch.setattr(director, "_cast_names", lambda job: [])
    monkeypatch.setattr(footage, "ensure_vet_model", lambda cfg, log: None)
    monkeypatch.setattr(footage, "unload_vet_model", lambda cfg: None)
    monkeypatch.setattr(conveyor, "start", lambda *a, **k: None)
    monkeypatch.setattr(conveyor, "slot_secs", lambda *a, **k: {v["id"]: 5.0 for v in vis})
    # 12-25: production always has a legal budget (unless the footage is the owner's) - faking it to None hid that the two
    # loops never ran in a real job. The helper now gives a real one.
    monkeypatch.setattr(conveyor, "legal_budget", lambda *a, **k: {"cap": 30.0, "used": 0.0, "clip_max": 4.0})
    monkeypatch.setattr(conveyor, "_walk_order", lambda cfg, row, job, bid, planned: ["source", "koda", "stock", "gallery", "flow", "stage"])
    monkeypatch.setattr(scene_lib, "bundle", lambda log=print: None)
    return job, plan


def _fake(calls, fails, b_secs=0.0, a_secs=0.0):
    lk = threading.Lock()
    def beat(cfg, job, plan, s, v, secs, row, idx, prev, log, stop, named=(), legal=None, allow_pend=True, rungs=None, floor=True):
        bid = v["id"]
        loop = "A" if floor is False else "B"
        time.sleep(a_secs if loop == "A" else b_secs)
        with lk: calls.append((loop, bid, tuple(rungs or ()), time.monotonic(), threading.current_thread().name))
        if loop == "A":
            if bid in fails: return {"rung": "stock_failed", "tries": [{"rung": "stock", "ok": False}], "look": "specific"}
            return {"rung": "stock", "tries": [{"rung": "stock", "ok": True}], "look": "specific", "fit": 3}
        return {"rung": "flow", "tries": [{"rung": "flow", "ok": True}], "look": "specific", "fit": 2}
    return beat


def test_split_chain():
    assert conveyor.split_chain(["source", "koda", "stock", "animated_still", "gallery", "flow", "stock_similar"]) == \
        (["source", "koda", "stock", "animated_still"], ["gallery", "flow", "stock_similar"])
    assert conveyor.split_chain(["flow", "stock"]) == ([], ["flow", "stock"])


def test_failed_stock_goes_to_the_rung_loop_and_passed_stock_never_does(tmp_path, monkeypatch):
    job, plan = _job(tmp_path, monkeypatch)
    calls = []; monkeypatch.setattr(conveyor, "beat", _fake(calls, fails={"s0_1", "s0_3"}))
    state = conveyor.run({}, job, plan, lambda m: None)
    a = [c for c in calls if c[0] == "A"]; b = [c for c in calls if c[0] == "B"]
    assert [c[1] for c in a] == ["s0_0", "s0_1", "s0_2", "s0_3"] and all(c[2] == ("source", "koda", "stock") for c in a)
    assert sorted(c[1] for c in b) == ["s0_1", "s0_3"] and all(c[2] == ("gallery", "flow", "stage") for c in b)
    assert all(c[4].startswith("stock-loop-") for c in a) and not any(c[4].startswith("stock-loop-") for c in b)
    assert state["s0_0"]["rung"] == "stock" and state["s0_1"]["rung"] == "flow"
    assert [t["rung"] for t in state["s0_1"]["tries"]] == ["stock", "flow"]   # the stock trail stays with the beat


def test_stock_loop_never_waits_for_the_rung_loop(tmp_path, monkeypatch):
    job, plan = _job(tmp_path, monkeypatch, n=6)
    calls = []; monkeypatch.setattr(conveyor, "beat", _fake(calls, fails={"s0_0", "s0_1"}, b_secs=0.5, a_secs=0.02))
    conveyor.run({"conveyor_workers": 1}, job, plan, lambda m: None)   # one rung worker: the timing below assumes it
    a_end = max(c[3] for c in calls if c[0] == "A"); b_end = max(c[3] for c in calls if c[0] == "B")
    assert a_end < b_end - 0.4   # every stock search was done while the rung loop was still rendering the first failure


def test_resumed_stock_failed_beat_skips_the_stock_loop(tmp_path, monkeypatch):
    job, plan = _job(tmp_path, monkeypatch, n=2, state={"s0_1": {"rung": "stock_failed", "tries": [{"rung": "stock", "ok": False}]}})
    calls = []; monkeypatch.setattr(conveyor, "beat", _fake(calls, fails=set()))
    conveyor.run({}, job, plan, lambda m: None)
    assert [(c[0], c[1]) for c in calls if c[1] == "s0_1"] == [("B", "s0_1")]


def test_two_loops_off_is_the_single_walk(tmp_path, monkeypatch):
    job, plan = _job(tmp_path, monkeypatch, n=2)
    calls = []; monkeypatch.setattr(conveyor, "beat", _fake(calls, fails=set()))
    conveyor.run({"conveyor_two_loops": False}, job, plan, lambda m: None)
    assert [c[0] for c in calls] == ["B", "B"] and all(c[2] == () for c in calls)


def test_beat_without_a_floor_never_locks_the_card(tmp_path, monkeypatch):
    job = tmp_path / "job"; (job / "build" / "conveyor").mkdir(parents=True)
    plan = {"sections": [{"id": "s0", "vo": "words here", "visuals": [{"id": "s0_0", "type": "motion"}]}]}
    s = plan["sections"][0]; v = s["visuals"][0]
    monkeypatch.setitem(conveyor.RUNGS, "stock", lambda c: (None, "nothing fits"))
    monkeypatch.setattr(conveyor, "_pend", lambda *a, **k: None)
    monkeypatch.setattr(conveyor, "_plant_beat_revisit", lambda *a, **k: None)
    locks = []; monkeypatch.setattr(conveyor, "_lock", lambda c, rung, res, why: locks.append(rung))
    rec = conveyor.beat({}, job, plan, s, v, 5.0, {}, 0, {}, lambda m: None, lambda: False, rungs=["stock"], floor=False)
    assert rec["rung"] == "stock_failed" and locks == []
    rec = conveyor.beat({}, job, plan, s, v, 5.0, {}, 0, {}, lambda m: None, lambda: False, rungs=["stock"], floor=True)
    assert rec["rung"] == "card" and locks == ["card"]


def _qfile(job):
    return json.loads((job / "build" / "conveyor" / "failed_stock_queue.json").read_text(encoding="utf-8"))


def test_the_queue_and_its_pointers_live_on_disk(tmp_path, monkeypatch):
    """owner 2026-12-25: "queue may live on disk also but pointer must" - items, the rung loop's head, the stock loop's done list."""
    job, plan = _job(tmp_path, monkeypatch)
    calls = []; monkeypatch.setattr(conveyor, "beat", _fake(calls, fails={"s0_1", "s0_3"}))
    conveyor.run({}, job, plan, lambda m: None)
    q = _qfile(job)
    assert [it["bid"] for it in q["items"]] == ["s0_1", "s0_3"] and q["items"][0]["tries"][0]["rung"] == "stock"
    assert q["head"] == 2 and sorted(q["stock_done"]) == ["s0_0", "s0_1", "s0_2", "s0_3"]


def test_a_resume_starts_the_rung_loop_at_the_pointer(tmp_path, monkeypatch):
    """A crash after the stock loop queued s0_1 and s0_3 but before the rung loop walked s0_3: the resume walks s0_3 in the
    rung loop with its stock trail and never sends it back through stock; s0_1 (before head) is not walked again."""
    state = {"s0_0": {"rung": "stock", "fit": 3, "look": "specific"}, "s0_1": {"rung": "flow", "fit": 2, "look": "specific"},
             "s0_2": {"rung": "stock", "fit": 3, "look": "specific"}}
    job, plan = _job(tmp_path, monkeypatch, state=state)
    (job / "build" / "conveyor" / "failed_stock_queue.json").write_text(json.dumps({
        "items": [{"bid": "s0_1", "tries": [{"rung": "stock", "ok": False}], "done": True},
                  {"bid": "s0_3", "tries": [{"rung": "koda", "ok": False}]}],
        "head": 1, "stock_done": ["s0_0", "s0_1", "s0_2", "s0_3"]}), encoding="utf-8")
    monkeypatch.setattr(conveyor, "locked", lambda job, v, st: (st.get(v["id"]) or {}).get("rung") in ("stock", "flow")
                        and v["id"] != "s0_3")
    calls = []; monkeypatch.setattr(conveyor, "beat", _fake(calls, fails=set()))
    st = conveyor.run({}, job, plan, lambda m: None)
    assert [(c[0], c[1]) for c in calls] == [("B", "s0_3")]
    assert [t["rung"] for t in st["s0_3"]["tries"]] == ["koda", "flow"]
    assert _qfile(job)["head"] == 2


def test_two_loops_run_when_a_legal_budget_is_set_and_source_stays_in_the_stock_loop(tmp_path, monkeypatch):
    """12-25: every real job has a legal budget; the two loops must run anyway, and only Loop A may spend it (source)."""
    job, plan = _job(tmp_path, monkeypatch)
    monkeypatch.setattr(conveyor, "_walk_order", lambda cfg, row, job, bid, planned: ["source", "stock", "gallery", "source", "flow"])
    calls = []; monkeypatch.setattr(conveyor, "beat", _fake(calls, fails={"s0_2"}))
    logs = []
    conveyor.run({}, job, plan, logs.append)
    assert any("two loops" in m for m in logs)
    b = [c for c in calls if c[0] == "B"]
    assert [c[1] for c in b] == ["s0_2"] and "source" not in b[0][2]


def _pending_fake(calls, deliver_after, never):
    """Loop A: beats in deliver_after are 'pending' (Koda working) for N looks, then stock lands; beats in never stay pending
    until the loop stops allowing a pend, then fail."""
    lk = threading.Lock(); seen = {}
    def beat(cfg, job, plan, s, v, secs, row, idx, prev, log, stop, named=(), legal=None, allow_pend=True, rungs=None, floor=True):
        bid = v["id"]; loop = "A" if floor is False else "B"
        with lk:
            calls.append((loop, bid, allow_pend)); seen[bid] = seen.get(bid, 0) + (loop == "A")
        if loop == "B": return {"rung": "flow", "tries": [{"rung": "flow", "ok": True}], "look": "specific", "fit": 2}
        if bid in never:
            return ({"rung": "pending", "tries": [{"rung": "koda", "ok": False}]} if allow_pend
                    else {"rung": "stock_failed", "tries": [{"rung": "koda", "ok": False}], "look": "specific"})
        if seen[bid] <= deliver_after.get(bid, 0): return {"rung": "pending", "tries": [{"rung": "koda", "ok": False}]}
        return {"rung": "koda", "tries": [{"rung": "koda", "ok": True}], "look": "specific", "fit": 3}
    return beat


def test_the_stock_loop_looks_again_before_it_fails_a_beat(tmp_path, monkeypatch):
    """owner 12-25: 'the loop should run multiple times before adding to the failed queue'."""
    job, plan = _job(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(conveyor, "beat", _pending_fake(calls, deliver_after={"s0_1": 2}, never={"s0_3"}))
    st = conveyor.run({"stock_loop_retry_s": 0.05, "stock_loop_wait_s": 0.4}, job, plan, lambda m: None)
    assert st["s0_1"]["rung"] == "koda"                                   # Koda delivered on the third look: no rungs
    assert not any(c[0] == "B" and c[1] == "s0_1" for c in calls)
    assert sum(1 for c in calls if c[1] == "s0_3" and c[0] == "A") >= 3   # looked at several times
    assert ("A", "s0_3", False) in calls and st["s0_3"]["rung"] == "flow"  # then given up on, and the rung loop made it
