"""Owner 2026-11-30 (Flydubai review): runaway / bad / broken renditions are thrown away and the walk punts to the next rung;
fixable render errors are retried once; every picture stays true to the story facts; someone else's clip is credited."""
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import render_gate, rung_guard, rung_walk, source_visuals, story_facts, imagegen  # noqa: E402


# ------------------------------------------------------------------ runaway attempts
def test_a_runaway_attempt_is_stopped_its_processes_killed_and_its_late_result_thrown_away():
    logs, seen = [], {}

    def slow():
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        seen["pid"] = p.pid
        p.wait()                       # killed by the guard
        time.sleep(0.2)
        try:
            rung_guard.check_live()    # the late attempt must not write into the beat
            seen["wrote"] = True
        except RuntimeError:
            seen["blocked"] = True
        return "fired", "late", None

    t0 = time.time()
    r, runaway = rung_guard.timed(slow, 1.5, "unreal", logs.append, "  b1: ")
    assert r is None and runaway.startswith("runaway") and time.time() - t0 < 25
    assert any("RUNAWAY" in m for m in logs)
    assert _gone(seen["pid"])
    assert seen.get("blocked") and not seen.get("wrote")


def _gone(pid, within=5.0):
    """The process is dead (or a zombie). A kill is asynchronous on Windows, so allow a few seconds for it to land under
    full-suite load - a process that is never killed still fails."""
    import psutil
    end = time.time() + within
    while True:
        try:
            if not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
                return True
        except psutil.NoSuchProcess:
            return True
        if time.time() > end:
            return False
        time.sleep(0.1)


def _late_attempt(seen, delay):
    """An attempt that starts its process only after `delay` s (past a short budget), then waits on it."""
    def slow():
        time.sleep(delay)              # under load the worker can reach Popen after the guard already gave up
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        seen["pid"] = p.pid
        p.wait()
        try:
            rung_guard.check_live(); seen["wrote"] = True
        except RuntimeError:
            seen["blocked"] = True
        return "fired", "late", None
    return slow


def test_a_process_started_after_the_budget_ran_out_is_killed_at_once():
    # FIX-FLAKY-RENDER-GATE-20261219: the full-suite failure was a child left running after "runaway" - started after the
    # guard's kill. The Popen hook now kills anything an abandoned attempt starts.
    seen = {}
    t0 = time.time()
    r, runaway = rung_guard.timed(_late_attempt(seen, 1.0), 0.3, "unreal", lambda m: None, "  b2: ")
    assert r is None and runaway.startswith("runaway")
    assert time.time() - t0 < 15                  # the late child died at once, so the guard's join did not wait 60 s
    assert _gone(seen["pid"]) and seen.get("blocked") and not seen.get("wrote")


def test_both_import_paths_share_one_process_watch():
    # The real cause of the full-suite flake: imported as app.studio.rung_guard earlier in the run, that copy owned the Popen
    # hook and its own registry; studio.rung_guard's guard then found no processes to kill.
    import importlib
    root = str(Path(__file__).resolve().parents[1])
    if root not in sys.path:
        sys.path.insert(0, root)
    other = importlib.import_module("app.studio.rung_guard")
    assert other is not rung_guard and other._WATCH is rung_guard._WATCH and other._ABANDONED is rung_guard._ABANDONED
    for guard in (other, rung_guard):
        seen = {}
        r, runaway = guard.timed(_late_attempt(seen, 0.0), 1.0, "unreal", lambda m: None, "  b4: ")
        assert r is None and runaway.startswith("runaway") and _gone(seen["pid"]) and seen.get("blocked")


def test_the_guard_reinstalls_its_process_watch_if_popen_init_was_swapped_out():
    seen = {}
    hooked = subprocess.Popen.__init__
    assert getattr(hooked, "_vs_watch", False)
    subprocess.Popen.__init__ = hooked._vs_inner   # e.g. a library or a test double restored the bare __init__
    try:
        r, runaway = rung_guard.timed(_late_attempt(seen, 0.0), 1.0, "unreal", lambda m: None, "  b3: ")
        assert r is None and runaway.startswith("runaway")
        assert getattr(subprocess.Popen.__init__, "_vs_watch", False)
        assert _gone(seen["pid"]) and seen.get("blocked")
    finally:
        subprocess.Popen.__init__ = hooked


def test_a_runaway_is_a_failure_and_two_switch_the_rung_off():
    g = rung_guard.Guard(); logs = []
    old = dict(rung_guard.BUDGET); rung_guard.BUDGET["unreal"] = 0.5
    try:
        for _ in range(2):
            res, off = rung_guard.run(g, "unreal", lambda: time.sleep(3) or ("fired", "x", None), lambda r: r[0], lambda r: r[1],
                                      logs.append, "  b: ")
            assert res[0] == "failed" and res[1].startswith("runaway")
        assert g.blocked("unreal") and any("RUNG OFF: unreal" in m for m in logs)
    finally:
        rung_guard.BUDGET.clear(); rung_guard.BUDGET.update(old)


def test_a_fixable_ffmpeg_error_is_retried_once(monkeypatch):
    monkeypatch.setattr(rung_guard, "RETRY_PAUSE", 0.01)
    calls = []
    def flaky():
        calls.append(1)
        return ("failed", "ffmpeg: moov atom not found", None) if len(calls) == 1 else ("fired", "ok", None)
    logs = []
    res, _ = rung_guard.run(rung_guard.Guard(), "motion", flaky, lambda r: r[0], lambda r: r[1], logs.append, "  b: ")
    assert res[0] == "failed" and len(calls) == 1


def test_an_exception_inside_the_attempt_still_reaches_the_walk():
    def boom(): raise RuntimeError("cancelled")
    try:
        rung_guard.timed(boom, 5, "motion", print, "")
        assert False
    except RuntimeError as e:
        assert str(e) == "cancelled"


# ------------------------------------------------------------------ render gate
def _clip(tmp, color="gray", noise=True):
    out = tmp / f"c_{color}.mp4"
    from studio import media
    src = f"color=c={color}:s=320x180:d=1.5"
    vf = ["-vf", "noise=alls=60:allf=t"] if noise else []
    subprocess.run([media._bin("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", src, *vf, "-pix_fmt", "yuv420p", str(out)],
                   check=True, capture_output=True)
    return out


def test_a_missing_or_broken_render_is_rejected(tmp_path):
    ok, why = render_gate.check({}, tmp_path / "nope.mp4", "x", "motion")
    assert not ok and "missing" in why
    bad = tmp_path / "bad.mp4"; bad.write_bytes(b"not a video at all" * 100)
    ok, why = render_gate.check({}, bad, "x", "motion")
    assert not ok and "ffmpeg" in why


def test_a_blank_render_is_rejected(tmp_path):
    ok, why = render_gate.check({"render_gate_vision": False}, _clip(tmp_path, "black", noise=False), "x", "unreal")
    assert not ok and "blank" in why


def test_the_vision_check_rejects_a_text_blow_up_a_collage_and_a_contradiction(tmp_path, monkeypatch):
    clip = _clip(tmp_path)
    from studio import footage
    for answer, word in (('{"cut_text": true, "why": "s basically a"}', "cut off"),
                         ('{"mostly_text": true}', "big text"),
                         ('{"collage": true}', "collage"),
                         ('{"seen": "investigators at the wreckage of a burned airliner"}', "story facts")):
        monkeypatch.setattr(footage, "_vision", lambda c, img, ask, a=answer: a)
        monkeypatch.setattr(render_gate, "contradiction", lambda cfg, facts, seen, vo="", log=print: "wreckage" if "wreckage" in seen else "")
        ok, why = render_gate.check({"story_facts": "Outcome: landed safely. Never show: wreckage."}, clip, "the crash team", "ai_image")
        assert not ok and word in why, (answer, why)
    monkeypatch.setattr(footage, "_vision", lambda c, img, ask: '{"mostly_text": false, "cut_text": false, "seen": "two men in a cockpit"}')
    assert render_gate.check({"story_facts": "Never show: wreckage."}, clip, "a cockpit", "ai_image") == (True, "")


def test_a_designed_card_with_a_headline_is_not_text_junk(tmp_path, monkeypatch):
    from studio import footage
    monkeypatch.setattr(footage, "_vision", lambda c, img, ask: '{"mostly_text": true, "cut_text": false}')
    assert render_gate.check({}, _clip(tmp_path), "fear outpaces facts", "motion")[0]
    assert not render_gate.check({}, _clip(tmp_path), "fear outpaces facts", "unreal")[0]


def test_the_gate_never_blocks_a_job_when_the_vision_model_is_down(tmp_path, monkeypatch):
    from studio import footage
    def down(*a): raise RuntimeError("Ollama not running")
    monkeypatch.setattr(footage, "_vision", down)
    assert render_gate.check({}, _clip(tmp_path), "x", "motion")[0]


def test_source_stock_and_card_are_not_gated(tmp_path):
    for name in ("source", "stock", "card"):
        assert render_gate.check({}, tmp_path / "missing.mp4", "x", name) == (True, "")


def test_a_rejected_rendition_punts_to_the_next_rung_and_drops_its_picture(tmp_path, monkeypatch):
    visual = {"id": "s2_0", "picture": "stills/s2_0_pic.jpg"}
    clip = tmp_path / "a.mp4"; clip.write_bytes(b"x")
    ctx = {"cfg": {}, "visual": visual, "work": tmp_path}
    monkeypatch.setattr(render_gate, "check", lambda cfg, p, vo, name, work=None, log=print, idea="":
                        (False, "bad render: zoomed text cut off at the edges") if name == "unreal" else (True, ""))
    def attempt(name):
        if name == "unreal": return "fired", "T_DataWall", {"clip": str(clip), "_ctx": ctx}
        if name == "motion": return "fired", "motion clip", {"clip": str(clip), "_ctx": ctx}
        return "failed", "nothing", None
    logs = []
    fired = rung_walk.climb("s2_0", "a cockpit", "", attempt, logs.append, names=["unreal", "motion", "card"], guard=rung_guard.Guard())
    assert fired == "motion"
    assert any("unreal: failed: bad render" in m for m in logs)
    assert "picture" not in visual


# ------------------------------------------------------------------ story facts
FACTS = {"cast": [{"role": "captain", "sex": "man", "origin": "", "look": ""}, {"role": "co-pilot", "sex": "man", "origin": "", "look": ""}],
         "count_people": "two male pilots", "vehicles": ["flydubai Boeing 737-800"], "interiors": ["Boeing 737 flight deck with two yokes"],
         "places": ["Tabuk, Saudi Arabia"], "outcome": "the plane landed safely", "never": ["plane crash", "wreckage", "a woman pilot"]}


def test_the_fact_sheet_reads_as_one_line_for_every_prompt():
    s = story_facts.line_of(FACTS)
    for want in ("two male pilots", "Boeing 737-800", "two yokes", "landed safely", "Never show: plane crash, wreckage, a woman pilot"):
        assert want in s
    assert story_facts.prompt_tail({"story_facts": s}).startswith(" Stay true to these story facts:")
    assert story_facts.prompt_tail({}) == ""


def test_the_sheet_is_made_once_and_can_be_edited(tmp_path, monkeypatch):
    (tmp_path / "story_facts.json").write_text(json.dumps(FACTS), encoding="utf-8")
    cfg = story_facts.with_facts({}, tmp_path, print)
    assert "two male pilots" in cfg["story_facts"]
    edited = dict(FACTS, count_people="two pilots, one Indian and one Arab"); time.sleep(0.05)
    (tmp_path / "story_facts.json").write_text(json.dumps(edited), encoding="utf-8")
    import os; os.utime(tmp_path / "story_facts.json", None)
    assert "one Indian and one Arab" in story_facts.line({}, tmp_path)


def test_every_ai_picture_prompt_carries_the_facts():
    imagegen._PPL.update(now=[], snap=False, facts="Never show: wreckage.")
    try:
        assert "Never show: wreckage." in imagegen._rule_now() and "Never show: wreckage." in imagegen._facts()
    finally:
        imagegen._PPL["facts"] = ""


# ------------------------------------------------------------------ credit
def test_someone_elses_clip_is_credited_and_the_owners_footage_is_not(tmp_path):
    (tmp_path / "src").mkdir()
    meta = {"channel": "Haqeeqat TV - Science & Health", "webpage_url": "https://www.youtube.com/watch?v=abc"}
    (tmp_path / "src" / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    assert source_visuals.side_credit(tmp_path) == "Clip: Haqeeqat TV - Science & Health · YouTube"
    (tmp_path / "src" / "meta.json").write_text(json.dumps(dict(meta, own_footage=True)), encoding="utf-8")
    assert source_visuals.side_credit(tmp_path) == ""


# ------------------------------------------------------------------ context (owner, 2026-11-30, second Flydubai review)
def test_a_role_entity_no_longer_matches_every_pilot_line():
    from studio import people
    ents = [{"name": "Ukrainian pilot", "kind": "person"}, {"name": "Russian pilot", "kind": "person"},
            {"name": "Jose Escalante", "kind": "person"}]
    assert people.is_role("Ukrainian pilot") and not people.is_role("Jose Escalante")
    assert people.names("the co-pilot attacked the captain; both pilots were hurt", ents) == []
    assert people.names("Escalante owns a hotel", ents) == ["Jose Escalante"]


def test_the_stage_scene_writer_gets_the_story_context():
    from studio import stage_rung
    s = stage_rung.context_block({"story_facts": "Vehicle: flydubai Boeing 737-800."})
    assert "flydubai Boeing 737-800" in s and "stand-in props" in s
    assert stage_rung.pick_style("a suspected hijack signal and the system", {}) == "paper-popup"
    assert stage_rung.pick_style("pour the chemical into the liquid", {}) == "glass-and-light"


def test_the_text_wall_commentary_templates_are_off(tmp_path):
    from studio import director
    clip, why = director.template_clip({"cfg": {"stage_on": False}, "prompt": "the aircraft at", "work": tmp_path, "slot_id": "b1",
                                        "log": print}, "unreal")
    assert clip is None and "off" in why


def test_a_fired_rung_drops_an_older_picture(tmp_path):
    v = {"id": "s5_2", "picture": "stills/s5_2_pic.jpg"}
    clip = tmp_path / "c.mp4"; clip.write_bytes(b"x")
    rung_walk._apply_motion({"visual": v, "job": tmp_path}, clip, "BLENDER")
    assert "picture" not in v


def test_a_rung_attempt_shares_the_gpu_the_walk_already_holds(tmp_path, monkeypatch):
    """The STAGE rung ran out its 6 min budget twice waiting on its own process's GPU lock (seaweed job, 2026-11-30)."""
    from studio import gpu_lock
    monkeypatch.setenv("GPU_LOCK_FILE", str(tmp_path / "gpu.lock"))
    def attempt():
        with gpu_lock.holder("STAGE scene b0"):
            return "fired", "drawn", None
    with gpu_lock.holder("the walk"):
        t0 = time.time()
        r, runaway = rung_guard.timed(attempt, 5, "blender", print, "  b0: ")
        assert runaway is None and r[0] == "fired" and time.time() - t0 < 3
        assert gpu_lock.held_by_me()
    assert not gpu_lock.held_by_me()


# ------------------------------------------------------------------ speed (owner, 2026-11-30: "where is the time sink")
def test_a_rung_that_worked_earlier_still_goes_off_after_failures_in_a_row():
    """Seaweed job: the video rung fired 7 times, then failed 14 times in a row at ~4.5 min each (64 min)."""
    g = rung_guard.Guard()
    assert g.record("video", True, "", 80) is None
    assert g.record("video", False, "no AI video (Meta, Grok, Flow)", 270) is None
    assert "RUNG OFF" in g.record("video", False, "Meta video: frame check failed", 270)   # 9 min in a row -> off
    assert g.blocked("video")
    g2 = rung_guard.Guard()
    g2.record("ai_image", True, "", 60)
    for _ in range(2): assert g2.record("ai_image", False, "does not match", 60) is None
    assert g2.record("ai_image", False, "another reason", 60) and g2.blocked("ai_image")   # 3 slow failures in a row
    g3 = rung_guard.Guard()
    for _ in range(6): g3.record("stock", False, "nothing suitable", 60)
    assert not g3.blocked("stock")                                                        # stock is never switched off
    g4 = rung_guard.Guard()
    for _ in range(3): g4.record("motion", False, "x", 1)
    assert not g4.blocked("motion")                                                       # quick failures cost nothing


def test_stock_comes_after_the_ai_picture_rungs_unreal_and_rapier():
    # owner 2026-12-07 eve: stock is a true last resort - after the AI picture rungs, Unreal and Rapier
    for text in (None, "The crew talked about the long trip home.", "Sales grew 40 percent from 2019 to 2023."):
        names = rung_walk.walk_names(text)
        assert all(names.index(n) < names.index("stock") for n in ("grok", "ai_image", "chatgpt_chain", "unreal", "physics_react"))


def test_the_source_budget_follows_the_sources_length(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "meta.json").write_text(json.dumps({"duration": 333}), encoding="utf-8")
    assert source_visuals.max_uses({"source_visual_max_uses": "auto", "source_clip_secs": 8}, job=tmp_path) == 10   # a quarter of 5.5 min
    (tmp_path / "src" / "meta.json").write_text(json.dumps({"duration": 3600}), encoding="utf-8")
    # a quarter of an hour / 8 s = 112; the ceiling is 120 since 2026-12-04 (40 ran out at 8:00 of the Iran explainer)
    assert source_visuals.max_uses({"source_visual_max_uses": "auto", "source_clip_secs": 8}, job=tmp_path) == 112
    (tmp_path / "src" / "meta.json").write_text(json.dumps({"duration": 7098}), encoding="utf-8")
    assert source_visuals.max_uses({"source_visual_max_uses": "auto", "source_clip_secs": 8}, job=tmp_path) == 120
    assert source_visuals.max_uses({"source_visual_max_uses": 6}, job=tmp_path) == 6
    assert source_visuals.max_uses({"source_visual_max_uses": "auto"}) == 6


def test_a_named_persons_appearance_stays_out_of_picture_prompts():
    """2026-11-30 put "looks like" into every prompt; superseded (owner 2026-12-04 / 12-07: never AI look-alikes of real
    people; 2026-12-10 Nvidia job drew Huang and Trump look-alikes into unrelated beats). Kept only on request."""
    facts = {"cast": [{"role": "Donald Trump", "sex": "man", "origin": "American", "look": "",
                       "appearance": "white man in his late 70s, blond swept-back hair, dark suit, long red tie"}]}
    f = story_facts._clean(facts)
    assert "looks like" not in story_facts.line_of(f) and "looks like" not in story_facts.line_of(f, vo="Donald Trump said")
    assert "looks like: white man in his late 70s" in story_facts.line_of(f, appearance=True)


def test_a_3d_scene_with_no_geometry_broken_geometry_or_not_the_idea_is_rejected(tmp_path, monkeypatch):
    """2026-12-09 (Taylor s1_4): a melted cut-out pillar and a "16" screen passed as "a stone temple floor". A 3D rendition is
    asked whether it has real, sensible geometry of the beat's visual idea; the 2-D rungs are not asked."""
    from studio import footage
    clip, asked = _clip(tmp_path), []
    idea = "A stone temple floor with an inlaid pattern, torchlight"
    for answer, word in (('{"empty": true}', "nothing clear"), ('{"broken": true, "why": "melted pillar"}', "nonsensical"),
                         ('{"match": 1, "why": "a screen with 16"}', "match the idea")):
        def vis(c, img, ask, a=answer):
            asked.append(ask); return a if "3D scene" in ask else '{"mostly_text": false}'
        monkeypatch.setattr(footage, "_vision", vis)
        ok, why = render_gate.check({}, clip, "the twisted pillar", "blender", idea=idea)
        assert not ok and word in why, (answer, why)
    assert any(idea in a for a in asked)                      # judged against the visual prompt, not the narration
    monkeypatch.setattr(footage, "_vision", lambda c, img, ask: '{"empty": false, "broken": false, "match": 8}')
    assert render_gate.check({}, clip, "x", "blender", idea=idea) == (True, "")
    monkeypatch.setattr(footage, "_vision", lambda c, img, ask: '{"empty": true}' if "3D scene" in ask else '{}')
    assert render_gate.check({}, clip, "x", "ai_image", idea=idea)[0]    # a flat picture is not asked the 3D question
    assert not render_gate.check({}, clip, "x", "unreal", idea=idea)[0]


def test_an_off_topic_3d_scene_is_a_mismatch_not_empty(tmp_path, monkeypatch):
    """2026-12-09 (job 20261209_164758 s0_3/s0_6): three.js scenes full of the wrong things were reported "nothing clear to see"."""
    from studio import footage
    clip = _clip(tmp_path)
    for ans in ('{"empty": true, "match": 2, "why": "depicts a road, trees and a labeled structure"}',
                '{"empty": false, "match": 1, "why": "a 3D scene with labeled elements"}'):
        monkeypatch.setattr(footage, "_vision", lambda c, img, ask, a=ans: a if "3D scene" in ask else '{"mostly_text": false}')
        ok, why = render_gate.check({}, clip, "x", "threejs", idea="frames joined into an MP4")
        assert not ok and "doesn't match the idea" in why and "nothing clear" not in why, why
    monkeypatch.setattr(footage, "_vision", lambda c, img, ask: '{"empty": true, "match": 1, "why": "bare floor, no subject"}'
                        if "3D scene" in ask else '{"mostly_text": false}')
    assert "nothing clear to see" in render_gate.check({}, clip, "x", "blender", idea="a temple")[1]
