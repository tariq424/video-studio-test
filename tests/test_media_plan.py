"""owner 2026-12-10: everything in the plan stage; stock on top for beats stock can show; physics / spread / charts / maps /
trajectories are animated (never stock, never Muse); the judge decides; a failed stock goes down the rungs."""
import json
from pathlib import Path

import pytest

from studio import media_plan as mp, stock_exchange as sx


def test_rules_send_animatable_beats_away_from_stock():
    assert mp.rule("The plane suddenly dropped 3,000 feet over the Gulf") == "animate"     # trajectory / figures
    assert mp.rule("The germ spreads from one cell to the next") == "animate"              # spread
    assert mp.rule("Nvidia's share of the market rose 40 percent") == "animate"            # chart
    assert mp.rule("A container ship waits in a harbor at night") == "stock"           # spec 12-19: stock is the default
    assert mp.rule("An imagined future city of glass towers") == "ai"                  # only imagined / symbolic -> AI
    assert mp.rule("Crowds of protesters march on the capitol") == "stock"               # real people, news
    assert mp.rule("Traders shout on the trading floor", named=True) == "stock"         # a known person: real free footage
    assert mp.rule("A man coughs into his elbow on a crowded train") == "stock"         # owner's example: a person coughing


def test_model_stock_pick_without_people_stays_stock_with_short_terms(monkeypatch):
    class FakeLLM:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def chat_json(self, system, user, max_tokens=0, check=None):
            return {"beats": [{"id": "l:p1", "use": "stock", "query": "container port cranes fog"},
                              {"id": "l:p2", "use": "stock", "query": "man coughing on a train"}]}
    import studio.llm
    monkeypatch.setattr(studio.llm, "LLM", FakeLLM)
    j = mp.judge({}, [{"id": i, "kind": "long", "vo": "x", "shot": "", "queries": [], "source": False} for i in ("p1", "p2")],
                 lambda m: None)
    # spec 12-19 item 1: places / objects stay stock (no demotion to Flow), searched with 2-4 short subject words
    assert j[("long", "p1")]["use"] == "stock" and j[("long", "p1")]["query"] == "container port cranes fog"
    assert j[("long", "p2")]["use"] == "stock" and j[("long", "p2")]["query"] == "man coughing train"


def test_order_puts_stock_on_top_or_removes_it():
    chain = ["source", "blender", "flow_batch", "ai_image", "stock", "grok", "motion", "card"]
    assert mp.order(chain, "x", {"use": "stock"})[0] == "stock"
    a = mp.order(["flow_batch", "ai_image", "stock", "blender", "physics_react", "card"], "x", {"use": "animate"})
    assert "stock" not in a and a.index("blender") < a.index("flow_batch") and a.index("physics_react") < a.index("ai_image")
    ai = mp.order(chain, "x", {"use": "ai"})   # Flow / AI pictures first, stock as their backup, before motion and card
    assert ai.index("flow_batch") < ai.index("grok") < ai.index("stock") < ai.index("motion")
    s = mp.order(chain, "x", {"use": "source"})
    assert s[:2] == ["source", "stock"]


def test_judge_model_answer_but_hard_signals_win(monkeypatch):
    beats = [{"id": "s1", "kind": "long", "vo": "A quiet harbor at night", "shot": "", "queries": [], "source": False},
             {"id": "s2", "kind": "long", "vo": "Shares jumped 30 percent in a week", "shot": "", "queries": [], "source": False},
             {"id": "b1", "kind": "short", "vo": "A woman reads her inbox", "shot": "", "queries": [], "source": False},
             {"id": "b2", "kind": "short", "vo": "He said it on air", "shot": "", "queries": [], "source": True}]
    class FakeLLM:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def chat_json(self, system, user, max_tokens=0, check=None):
            assert "l:s1" in user and "s:b1" in user and "b2" not in user
            return {"beats": [{"id": "l:s1", "use": "stock", "query": "dock workers at night, 4k"},
                              {"id": "l:s2", "use": "stock", "query": "stock market"},
                              {"id": "s:b1", "use": "ai", "why": "specific"}]}
    import studio.llm
    monkeypatch.setattr(studio.llm, "LLM", FakeLLM)
    j = mp.judge({}, beats, lambda m: None)
    assert j[("long", "s1")]["use"] == "stock" and j[("long", "s1")]["query"] == "dock workers night"
    assert j[("long", "s2")]["use"] == "animate"          # figures always animate, whatever the model said
    assert j[("short", "b1")]["use"] == "ai" and j[("short", "b2")]["use"] == "source"


def _job(tmp_path):
    job = tmp_path / "jobs" / "20261210_120000"; (job / "build").mkdir(parents=True); (job / "short").mkdir()
    (job / "state.json").write_text("{}", encoding="utf-8")
    (job / "plan.json").write_text(json.dumps({"sections": [{"vo": "x", "visuals": [
        {"id": "s1", "prompt": "A container port at night", "director": {"vo": "A container port at night"}},
        {"id": "s2", "prompt": "a chart", "director": {"vo": "Shares rose 30 percent"}}]}]}), encoding="utf-8")
    (job / "short" / "plan.json").write_text(json.dumps({"sections": [
        {"id": "b8", "vo": "Chips stranded in a harbor", "template_prompt": "Establishing wide shot of a massive port at dusk, cranes"},
        {"id": "b10", "vo": "Export controls ship the runway", "template_prompt": "Establishing wide shot of a massive port at dusk, cranes"},
        {"id": "cta", "vo": "Follow", "cta": True}]}), encoding="utf-8")
    return job


def test_repeated_shot_gets_another_framing(tmp_path):
    job = _job(tmp_path)
    assert mp.dedupe_shots(job, lambda m: None) == 1
    sp = json.loads((job / "short" / "plan.json").read_text(encoding="utf-8"))["sections"]
    assert sp[0]["template_prompt"].startswith("Establishing wide shot")
    assert not sp[1]["template_prompt"].lower().startswith("establishing") and "massive port at dusk" in sp[1]["template_prompt"]


def test_plan_writes_once_and_muse_gets_every_picture_beat_stock_first(tmp_path, monkeypatch):
    job = _job(tmp_path)
    monkeypatch.setattr(mp, "route", lambda *a, **k: None)
    monkeypatch.setattr(mp, "judge", lambda cfg, beats, log: {
        ("long", "s1"): {"use": "stock", "query": "container port at night"}, ("long", "s2"): {"use": "animate"},
        ("short", "b8"): {"use": "ai"}, ("short", "b10"): {"use": "stock", "query": "harbor cranes"}})
    out = mp.plan({}, job, lambda m: None)
    assert out["long"]["s2"]["use"] == "animate" and mp.use(job, "short", "b10")["query"] == "harbor cranes"
    monkeypatch.setattr(mp, "judge", lambda *a: pytest.fail("judged twice"))
    mp.plan({}, job, lambda m: None)                                       # a resume keeps the plan
    allr = sx.plan_requests(job, {"conveyor_beat_secs": 0})   # predates folding (Grok spec 12-16)
    # owner 2026-12-16: a beat judged AI also gets a Koda generation ask (<beat>_gen); stock asks are checked below
    assert {r["request_id"] for r in allr if r.get("generate")} == {f"{job.name}_short_b8_gen"}
    ids = {r["request_id"]: r for r in allr if not r.get("generate")}
    # owner 2026-12-10 ("turn the stock search back on ... so Koda can download the videos"): every picture beat is asked,
    # planned animations never; the beats judged stock go first under the cap
    assert set(ids) == {f"{job.name}_s1", f"{job.name}_short_b10", f"{job.name}_short_b8"}
    assert ids[f"{job.name}_s1"]["query"] == "container port at night"
    assert ids[f"{job.name}_short_b8"]["fallback_used"] == "planned_ai" and ids[f"{job.name}_s1"]["fallback_used"] == "planned"
    asked, left = sx._pick(list(ids.values()), 1)   # the Short first (owner's rule), and within it the stock beat before the AI one
    assert [r["beat"] for r in asked] == ["b10"]
    asked, left = sx._pick(list(ids.values()), 3)
    assert [r["beat"] for r in asked] == ["b10", "b8", "s1"]


def test_explainer_prefetch_only_searches_planned_stock(tmp_path, monkeypatch):
    from studio import director
    job = _job(tmp_path)
    (job / "build" / mp.FILE).write_text(json.dumps({"long": {"s1": {"use": "stock", "query": "port"},
                                                               "s2": {"use": "animate"}}, "short": {}}), encoding="utf-8")
    calls = []
    monkeypatch.setattr(director, "_stock", lambda cfg, j, w, bid, *a, **k: calls.append(bid) or ("fired", "", {}))
    director.stock_prefetch({}, job, json.loads((job / "plan.json").read_text(encoding="utf-8")), None, lambda m: None,
                            lambda: False)
    beats = json.loads((job / "build" / director.PREFETCH).read_text(encoding="utf-8"))["beats"]
    assert calls == ["s1"] and beats["s2"] == "planned as animate"


def test_smoke_scan_flags_one_picture_on_two_beats(monkeypatch):
    from studio import beat_smoke
    data = {"beats": [{"id": "b8", "dur": 5, "bgs": [{"src": "media/grok_b8.mp4", "tag": "GENERATED"}]},
                      {"id": "b10", "dur": 5, "bgs": [{"src": "media/grok_b8.mp4", "tag": "GENERATED"}]},
                      {"id": "b11", "dur": 5, "bgs": [{"src": "media/src.mp4", "tag": "SOURCE"}]},
                      {"id": "b12", "dur": 5, "bgs": [{"src": "media/src.mp4", "tag": "SOURCE"}]}]}
    monkeypatch.setattr(beat_smoke, "_frames", lambda *a, **k: ([], []))
    monkeypatch.setattr(beat_smoke, "measure", lambda *a, **k: [])
    bad = beat_smoke.scan("x.mp4", data, log=lambda m: None, report=False)
    assert list(bad) == ["b10"] and bad["b10"][0][0] == "same-picture"


def test_a_429_cools_that_host_and_skips_its_previews(monkeypatch):
    from studio import footage
    class R:
        status_code = 429; headers = {"Retry-After": "60"}; content = b""
        def raise_for_status(self): pass
    calls = []
    monkeypatch.setattr(footage.requests, "get", lambda url, **k: calls.append(url) or R())
    monkeypatch.setattr(footage.time, "sleep", lambda s: None)
    footage._COOL.clear(); footage._LAST.clear()
    with pytest.raises(RuntimeError, match="429"):
        footage._polite_get("https://upload.wikimedia.org/a.jpg")
    with pytest.raises(RuntimeError, match="wait"):
        footage._polite_get("https://upload.wikimedia.org/b.jpg")
    assert calls == ["https://upload.wikimedia.org/a.jpg"]          # the second preview never hit the site
    assert 50 < footage._COOL["upload.wikimedia.org"] - footage.time.time() <= 60
    footage._COOL.clear()


def test_short_stock_search_skips_beats_planned_for_animation(tmp_path, monkeypatch):
    from studio import short
    job = _job(tmp_path)
    (job / "build" / mp.FILE).write_text(json.dumps({"long": {}, "short": {"b8": {"use": "animate"},
                                                                           "b10": {"use": "stock", "query": "harbor cranes"}}}),
                                         encoding="utf-8")
    assert mp.use(job, "short", "b8")["use"] == "animate" and mp.use(job, "short", "b10")["query"] == "harbor cranes"
    assert mp.use(job, "short", "zz") is None


def test_muse_is_only_asked_for_stock_beats_our_search_left_empty(tmp_path):
    job = _job(tmp_path)
    (job / "build" / mp.FILE).write_text(json.dumps({"long": {"s1": {"use": "stock", "query": "port"}, "s2": {"use": "stock"}},
                                                     "short": {"b8": {"use": "stock"}, "b10": {"use": "stock"}}}), encoding="utf-8")
    (job / "build" / "stock_prefetch.json").write_text(json.dumps({"beats": {"s1": "found", "s2": "nothing suitable"}}),
                                                       encoding="utf-8")
    (job / "short" / "stock").mkdir(); (job / "short" / "stock" / "pick.json").write_text(json.dumps({"b8": [{"id": "px1"}],
                                                                                                    "b10": []}), encoding="utf-8")
    # s1 found by our search, b8 picked; s2 is a figures beat (never Muse): only b10 goes out
    assert {r["request_id"] for r in sx.plan_requests(job, {"koda_stock_first": False})} == {f"{job.name}_short_b10"}
    # Tariq 2026-12-21 (koda_stock_first, the default): our search's picks are asked of Koda too; figures beats still never
    assert {f"{job.name}_short_b8", f"{job.name}_short_b10"} <= {r["request_id"] for r in sx.plan_requests(job)}


def test_dead_helper_task_is_started_again_never_killed(tmp_path, monkeypatch):
    led = tmp_path / "j1" / "build"; led.mkdir(parents=True)
    (led / sx.LEDGER).write_text(json.dumps({"sent": {"batch_id": "x"}, "requests": {"r1": {}}}), encoding="utf-8")
    ran = []
    class P:
        def __init__(self, out, rc=0): self.stdout, self.stderr, self.returncode = out, "", rc
    def run(cmd, **k):
        ran.append(cmd[:2]); return P("Status:  Ready\n") if "/Query" in cmd else P("SUCCESS")
    monkeypatch.setattr(sx.subprocess, "run", run)
    monkeypatch.setattr(sx, "on", lambda cfg: True)
    sx._helper.update(t=0.0, woke=0.0)
    logs = []
    assert sx.check_helper({}, tmp_path, log=logs.append) is False
    assert ["schtasks", "/Run"] in ran and ["schtasks", "/End"] not in ran and "started again" in logs[-1]
    assert sx.check_helper({}, tmp_path, log=logs.append) is None          # checked at most every 10 min
    sx._helper.update(t=0.0)
    sx.check_helper({}, tmp_path, log=logs.append)
    assert ran.count(["schtasks", "/Run"]) == 1 and "Fix_Koda_Helper" in logs[-1]   # once an hour; then the owner's .bat


def test_a_busy_helper_with_an_old_heartbeat_is_alive(tmp_path, monkeypatch):
    hb = tmp_path / "heartbeat.txt"; hb.write_text("alive"); import os; os.utime(hb, (0, 0))
    class P:
        stdout, stderr, returncode = "Status: Running\n", "", 0
    monkeypatch.setattr(sx.subprocess, "run", lambda *a, **k: P())
    monkeypatch.setattr(sx, "_ps", lambda c, timeout=30: "1")
    assert sx.helper_state({"koda_helper_heartbeat": str(hb)})[0] is True
    monkeypatch.setattr(sx, "_ps", lambda c, timeout=30: "0")
    assert sx.helper_state({"koda_helper_heartbeat": str(hb)})[0] is False


def test_a_hung_helper_task_is_ended_then_started(tmp_path, monkeypatch):
    led = tmp_path / "j1" / "build"; led.mkdir(parents=True)
    (led / sx.LEDGER).write_text(json.dumps({"sent": {"batch_id": "x"}, "requests": {"r1": {}}}), encoding="utf-8")
    ran = []
    class P:
        def __init__(self, out): self.stdout, self.stderr, self.returncode = out, "", 0
    monkeypatch.setattr(sx.subprocess, "run", lambda cmd, **k: ran.append(cmd[:2]) or P("Status: Running\n"))
    monkeypatch.setattr(sx, "_ps", lambda c, timeout=30: "0")
    monkeypatch.setattr(sx, "on", lambda cfg: True)
    sx._helper.update(t=0.0, woke=0.0)
    sx.check_helper({"koda_helper_heartbeat": str(tmp_path / "none.txt")}, tmp_path, log=lambda m: None)
    assert ran[-2:] == [["schtasks", "/End"], ["schtasks", "/Run"]]



def test_a_known_person_beat_asks_muse_for_real_unmodified_footage(tmp_path, monkeypatch):
    class FakeLLM:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def chat_json(self, system, user, max_tokens=0, check=None):
            return {"beats": [{"id": "l:s1", "use": "stock", "query": "chip ceo on stage", "person": "Jensen Huang"},
                              {"id": "l:s2", "use": "animate", "person": "Jensen Huang"},
                              {"id": "l:s3", "use": "ai", "person": "The Wall"}]}
    import studio.llm
    monkeypatch.setattr(studio.llm, "LLM", FakeLLM)
    beats = [{"id": "s1", "kind": "long", "vo": "Jensen Huang walked back on stage in Taipei", "shot": "", "queries": [], "source": False},
             {"id": "s2", "kind": "long", "vo": "Jensen Huang lost 189 million dollars in stock", "shot": "", "queries": [], "source": False},
             {"id": "s3", "kind": "long", "vo": "The Wall Street Journal countered a week later", "shot": "", "queries": [], "source": False}]
    j = mp.judge({}, beats, lambda m: None)
    assert j[("long", "s1")]["use"] == "stock" and j[("long", "s1")]["person"] == "Jensen Huang"
    assert j[("long", "s1")]["query"].startswith("Jensen Huang")
    assert j[("long", "s2")]["use"] == "animate" and "person" not in j[("long", "s2")]     # figures still animate
    assert j[("long", "s3")]["use"] == "ai" and "person" not in j[("long", "s3")]          # "The Wall" is no person
    assert not mp.real_name("Even China", "Even China called it") and not mp.real_name("When Huang", "When Huang left")
    assert mp.real_name("Raphael Warnock", "Senator Raphael Warnock argues")
    e = sx._entry(tmp_path / "j", "long", "s1", "", beats[0]["vo"], [j[("long", "s1")]["query"]], "planned", person="Jensen Huang")
    assert e and e["unmodified"] and e["must_show"] == "Jensen Huang" and "never a lookalike" in e["ask"]
    asked, left = sx._pick([{"request_id": f"r{i}", "kind": "short", "query": f"q{i}"} for i in range(12)] + [e], 12)
    assert asked[0] is e and len(asked) == 12                                                  # known people first


def test_known_people_are_real_names_and_the_source_host_is_not_asked_for(tmp_path):
    beats = [{"id": "s1", "kind": "long", "vo": "Senator Raphael Warnock says the Export Control Reform Act was bent", "source": False},
             {"id": "s2", "kind": "long", "vo": "Host Cyrus Janssen calls it propaganda on his show", "source": False},
             {"id": "s3", "kind": "long", "vo": "Congressman Meeks spoke first", "source": False}]
    names = mp.cast_names(tmp_path, beats)
    assert names == ["Raphael Warnock"]


def test_repeats_rotate_framings_and_never_half_strip(tmp_path):
    """2026-12-10 $40 Trillion Short: every repeat became 'Low angle looking up at view of ...' (a wide-angle lean, five times)."""
    job = _job(tmp_path)
    secs = [{"id": f"b{i}", "vo": "x", "template_prompt": "Low angle view of the US Treasury Building at dusk"} for i in range(6)]
    (job / "short" / "plan.json").write_text(json.dumps({"sections": secs}), encoding="utf-8")
    assert mp.dedupe_shots(job, lambda m: None) == 5
    sp = [s["template_prompt"] for s in json.loads((job / "short" / "plan.json").read_text(encoding="utf-8"))["sections"]]
    assert not any(" at view of" in t or t.lower().startswith("low angle") for t in sp[1:])
    assert len({t.split(" the US")[0] for t in sp[1:]}) >= 3   # framings rotate, not one angle for every repeat
    assert all("the US Treasury Building at dusk" in t for t in sp)
