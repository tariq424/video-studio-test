"""BEHIND-CURTAIN-RECONSTRUCTION-AND-PEND-STOCK-20261220 (Tariq): physical events -> AI RECONSTRUCTION (whole arc, labelled);
Koda stock / conjure PEND and COME BACK instead of timing out into a generic fallback (hard cap flagged); named people are named,
never genericised."""
import json
import time
from pathlib import Path

from app.studio import media_plan as mp, stock_exchange as sx, conveyor


LANDING = "The flydubai jet plunged eleven thousand feet before the crew stabilised it and landed safely on the runway."


def test_physical_events_route_to_reconstruction():
    assert mp.reconstruct(LANDING)[0] == "aircraft"
    assert mp.reconstruct("The wildfire spread across the ridge as smoke billowed over the town")[0] == "fire"
    assert mp.reconstruct("In the titration the flask turns pink at the endpoint")[0] == "chemistry"
    assert mp.reconstruct("The council voted forty-one to eight") is None
    p = mp.recon_prompt(LANDING, "A white jet descending through clouds")
    assert "touchdown with tyre smoke" in p and "taxi on the ground" in p and "never cut before touchdown" in p
    chain = ["source", "stock", "blender", "flow_batch", "ai_image", "meta_chain", "card"]
    o = mp.order(chain, LANDING, {"use": "reconstruct"})
    assert o.index("meta_chain") < o.index("stock") and o.index("flow_batch") < o.index("stock") and o[-1] == "card"


def test_judge_marks_reconstruct_with_label(monkeypatch):
    import app.studio.llm as studio_llm
    class Boom:
        def __init__(self, *a, **k): raise RuntimeError("no model in tests")
    monkeypatch.setattr(studio_llm, "LLM", Boom)
    j = mp.judge({}, [{"id": "s1_0", "kind": "long", "vo": LANDING, "shot": "", "queries": ["jet landing"], "source": False}], lambda *_: None)
    e = j[("long", "s1_0")]
    assert e["use"] == "reconstruct" and e["label"] == "AI RECONSTRUCTION" and e["event"] == "aircraft" and "touchdown" in e["prompt"]


def _job(tmp_path, use="reconstruct"):
    job = tmp_path / "j"; (job / "build").mkdir(parents=True)
    (job / "plan.json").write_text(json.dumps({"sections": [{"id": "s1", "visuals": [
        {"id": "s1_0", "director": {"vo": LANDING}, "prompt": "a jet landing"}]}]}), encoding="utf-8")
    (job / "build" / mp.FILE).write_text(json.dumps({"long": {"s1_0": {"use": use, "query": "jet landing", "prompt": mp.recon_prompt(LANDING),
                                                                      "label": "AI RECONSTRUCTION", "event": "aircraft"}}, "short": {}}),
                                         encoding="utf-8")
    return job


def test_reconstruct_beat_asks_koda_for_a_reconstruction(tmp_path):
    job = _job(tmp_path)
    reqs = sx.plan_requests(job, {})
    rc = [r for r in reqs if r.get("reconstruct")]
    assert len(rc) == 1 and rc[0]["request_id"].endswith("s1_0_recon") and rc[0]["want"] == "video"
    assert "AI RECONSTRUCTION" in rc[0]["ask"] and "touchdown" in rc[0]["ask"]


class _Pend:
    """A Koda request that is out for `secs` until `landed` is set."""
    def __init__(self, secs): self.secs = secs; self.landed = False
    def __call__(self, cfg, job, kind, bid, suffix="", now=None): return None if self.landed else self.secs


def _belt(monkeypatch, tmp_path, pend):
    job = tmp_path / "jb"; (job / "build" / "conveyor").mkdir(parents=True)
    (job / "plan.json").write_text("{}", encoding="utf-8")
    calls = []
    def koda(c):
        calls.append("koda")
        if pend.landed:
            Path(c["out"]).write_bytes(b"\0" * 20000); c["prov"] = {"provider": "koda:Coverr", "licence": "Coverr License"}
            return c["out"], "Koda clip (Coverr)"
        return None, "no Koda clip delivered for this beat (yet)"
    def stock(c): calls.append("stock"); return None, "nothing suitable"
    def makers(c): calls.append("makers"); Path(c["out"]).write_bytes(b"\0" * 20000); return c["out"], "a generic stand-in"
    monkeypatch.setattr(conveyor, "RUNGS", {"koda": koda, "stock": stock, "makers": makers})
    monkeypatch.setattr(sx, "pending", pend)
    import app.studio.director as d
    monkeypatch.setattr(d, "provenance", lambda *a, **k: None)
    cfg = {"conveyor_rungs": ["koda", "stock", "makers"], "video_qc_mode": "off", "frame_check_on": False, "koda_pend_hard_cap_min": 90}
    v = {"id": "s1_0", "type": "motion", "prompt": "a delivery van"}
    s = {"id": "s1", "vo": "A delivery van on a street.", "visuals": [v]}
    return job, cfg, {"sections": [s]}, s, v, calls


def test_slow_koda_is_parked_then_collected_on_come_back(monkeypatch, tmp_path):
    pend = _Pend(300.0)   # Koda has been working 5 min: under the cap
    job, cfg, plan, s, v, calls = _belt(monkeypatch, tmp_path, pend)
    rec = conveyor.beat(cfg, job, plan, s, v, 6.0, {}, 0, {}, lambda *_: None, lambda: False)
    assert rec["rung"] == "pending" and rec["revisit"] == "koda" and rec["pend_rung"] == "koda"
    assert calls == ["koda", "stock"]            # our own real footage may still land it; the generic maker never fires
    assert any(t.get("why", "").startswith("held: waiting for Koda") for t in rec["tries"])
    (conveyor._dir(job) / "state.json").write_text(json.dumps({"s1_0": rec}), encoding="utf-8")
    monkeypatch.setattr(conveyor, "slot_secs", lambda *a, **k: {"s1_0": 6.0})
    monkeypatch.setattr(conveyor, "legal_budget", lambda *a, **k: None)
    sleeps = []
    def sleep(x):   # Koda delivers while the come-back waits
        sleeps.append(x); pend.landed = True
    n = conveyor.come_back(cfg, job, plan, lambda *_: None, sleep=sleep)
    st = json.loads((conveyor._dir(job) / "state.json").read_text(encoding="utf-8"))["s1_0"]
    assert n == 1 and sleeps and st["rung"] == "koda" and st["came_back"] and not st.get("revisit")


def test_past_the_hard_cap_the_ladder_runs_and_is_flagged(monkeypatch, tmp_path):
    pend = _Pend(2 * 3600.0)   # out 2 h > 90 min cap
    job, cfg, plan, s, v, calls = _belt(monkeypatch, tmp_path, pend)
    rec = conveyor.beat(cfg, job, plan, s, v, 6.0, {}, 0, {}, lambda *_: None, lambda: False)
    assert rec["rung"] == "makers" and calls == ["koda", "stock", "makers"]   # not parked: the usual ladder
    (conveyor._dir(job) / "state.json").write_text(json.dumps({"s1_0": {**rec, "revisit": "koda", "pend_rung": "koda"}}), encoding="utf-8")
    monkeypatch.setattr(conveyor, "slot_secs", lambda *a, **k: {"s1_0": 6.0})
    monkeypatch.setattr(conveyor, "legal_budget", lambda *a, **k: None)
    from app.studio import revisit
    planted = []; monkeypatch.setattr(revisit, "plant", lambda j, **kw: planted.append(kw))
    lines = []
    conveyor.come_back(cfg, job, plan, lines.append, sleep=lambda x: None)
    assert any("PEND TIMEOUT" in l for l in lines) and any(p.get("failure_class") == "koda_pend_timeout" for p in planted)


def test_config_values():
    from app.studio import config
    d = config.DEFAULTS
    assert d["koda_pend_on"] is True and d["koda_pend_hard_cap_min"] == 90 and d["koda_pend_poll_secs"] == 30
    assert d["reconstruct_on"] and d["koda_reconstruct_on"] and d["label_ai_people"]


def test_named_people_are_named_not_genericised():
    root = Path(conveyor.__file__).parent
    w = (root / "writer.py").read_text(encoding="utf-8")
    assert "describe generic people" not in w and "never 'a generic man' in their place" in w
    assert "Never show a real, named person's face" not in (root / "template_prompts.py").read_text(encoding="utf-8")
    assert "No identifiable real people" not in (root / "cloudgen.py").read_text(encoding="utf-8")
    assert "not identifiable (seen" not in (root / "stock_exchange.py").read_text(encoding="utf-8")


def test_onscreen_label_reaches_the_timeline():
    root = Path(conveyor.__file__).parent
    assert 'bg["onscreen_label"] = v["onscreen_label"]' in (root / "explainer.py").read_text(encoding="utf-8")
    tsx = (root.parents[1] / "remotion" / "src" / "Background.tsx").read_text(encoding="utf-8")
    assert "OnScreenLabel" in tsx and "onscreen_label" in tsx


def test_come_back_holds_the_job_at_most_the_wait_then_the_ladder_fills_it(monkeypatch, tmp_path):
    """Canary 2 (12-22): the job sat 80 min in the come-back doing nothing. Harness rule 5: hold at most koda_pend_wait_min,
    then the ladder; Koda's clip landing later is spliced by the late queue."""
    pend = _Pend(15 * 60.0)   # out 15 min: under the 90-min cap, past the 10-min wait
    job, cfg, plan, s, v, calls = _belt(monkeypatch, tmp_path, pend)
    (conveyor._dir(job) / "state.json").write_text(json.dumps({"s1_0": {"rung": "pending", "revisit": "koda", "pend_rung": "koda"}}),
                                                   encoding="utf-8")
    monkeypatch.setattr(conveyor, "slot_secs", lambda *a, **k: {"s1_0": 6.0})
    monkeypatch.setattr(conveyor, "legal_budget", lambda *a, **k: None)
    from app.studio import revisit
    monkeypatch.setattr(revisit, "plant", lambda j, **kw: None)
    lines, sleeps = [], []
    conveyor.come_back(cfg, job, plan, lines.append, sleep=sleeps.append)
    st = json.loads((conveyor._dir(job) / "state.json").read_text(encoding="utf-8"))["s1_0"]
    assert not sleeps and st["rung"] == "makers" and st["pend_timeout"]
    assert any("PEND TIMEOUT" in l and "spliced in if it lands later" in l for l in lines)


def test_come_back_wait_says_it_is_alive(monkeypatch, tmp_path):
    """A bounded wait is progress: a heartbeat line every koda_pend_heartbeat_min, so no stall guard or watchdog mistakes it."""
    clock = {"t": 1000.0}
    class Ticking(_Pend):
        def __call__(self, *a, **k): return None if self.landed else clock["t"] - 1000.0
    pend = Ticking(0)
    job, cfg, plan, s, v, calls = _belt(monkeypatch, tmp_path, pend)
    cfg.update(koda_pend_wait_min=10, koda_pend_heartbeat_min=5)
    (conveyor._dir(job) / "state.json").write_text(json.dumps({"s1_0": {"rung": "pending", "revisit": "koda", "pend_rung": "koda"}}),
                                                   encoding="utf-8")
    monkeypatch.setattr(conveyor, "slot_secs", lambda *a, **k: {"s1_0": 6.0})
    monkeypatch.setattr(conveyor, "legal_budget", lambda *a, **k: None)
    from app.studio import revisit
    monkeypatch.setattr(revisit, "plant", lambda j, **kw: None)
    lines = []
    def sleep(x): clock["t"] += x
    conveyor.come_back(cfg, job, plan, lines.append, sleep=sleep, now=lambda: clock["t"])
    beats_ = [l for l in lines if "still waiting for Koda" in l]
    assert len(beats_) >= 1 and clock["t"] - 1000.0 <= 10 * 60 + 60   # bounded by the wait, not the 90-min cap
