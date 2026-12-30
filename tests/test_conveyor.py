"""Owner 2026-12-12: the conveyor belt - bulk fetch beside the narration, then strictly one beat at a time: top rung -> local vision
check -> render -> lock the .mp4 -> next beat; a hard 2-minute cap per rung; B-roll is a file check. Plus the scene library
(pre-written Three.js templates fed with pictures as data) and the legal stock fallback adapted to the beat."""
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import conveyor, scene_lib, pipeline, media  # noqa: E402


@pytest.fixture(autouse=True)
def _no_enforce_video_qc(monkeypatch):
  from studio import video_qc
  monkeypatch.setattr(video_qc, "gate_beat", lambda *a, **k: ("allow", {}))


def _plan():
    return {"sections": [
        {"id": "s0", "vo": "one two three four five six", "visuals": [
            {"id": "s0_0", "type": "motion", "prompt": "a harbour at dawn"},
            {"id": "s0_1", "type": "chart", "chart": {"kind": "bar"}},
            {"id": "s0_2", "type": "still", "prompt": "a crowded market", "g": {"kind": "headline"}}]},
        {"id": "s1", "vo": "seven eight nine ten", "visuals": [
            {"id": "s1_0", "type": "motion", "prompt": "a factory floor"},
            {"id": "s1_1", "type": "motion", "prompt": "the owner's own clip", "stock_src": "yours", "stock": "x.mp4"}]}]}


def test_only_picture_beats_ride_the_belt():
    assert [v["id"] for _, v in conveyor.beats(_plan())] == ["s0_0", "s1_0"]


def test_conveyor_stage_sits_between_captions_and_broll():
    st = pipeline.stages_for("long")
    assert st.index("captions") < st.index("conveyor") < st.index("broll")
    assert "conveyor" in pipeline.GPU_STAGES and "conveyor" not in pipeline.stages_for("short")


def test_flow_gets_whole_batch_in_beat_order_gallery_first_and_no_source_beats():
    items = [(f"b{i}", f"line {i}", f"shot {i}") for i in range(6)]
    sp = {"look": "specific", "subject": "a jetliner"}
    pool = {"b0": sp, "b1": {"look": "made"}, "b3": sp, "b4": {"look": "specific", "subject": "x", "gallery": ["x", "y", "z"]},
            "b5": {"look": "made", "shot": "a wide shot of a quiet harbour at dawn"}}
    fb = conveyor._flow_beats({"flow_batch_max": 5}, items, pool, source_ids={"b2"})
    ids = [b["id"] for b in fb]
    # cap 5: the three gallery pictures and the two made beats win over the specific ones; sent in beat order
    assert ids == ["b1", "b4__g0", "b4__g1", "b4__g2", "b5"]
    assert fb[-1]["prompt"].startswith("a wide shot of a quiet harbour")   # the planner's sequenced shot
    fb = conveyor._flow_beats({"flow_batch_max": 60}, items, pool, source_ids={"b2"})
    assert "b2" not in [b["id"] for b in fb] and len(fb) == 8


def test_timed_abandons_a_rung_past_its_cap():
    t0 = time.time()
    res, why = conveyor._timed(lambda c: time.sleep(5) or ("x", "late"), {}, 0.3)
    assert res is None and "timed out" in why and time.time() - t0 < 8   # supervised: the worker is waited for briefly


def test_beat_drops_to_next_rung_at_once_and_locks_the_first_that_passes(tmp_path, monkeypatch):
    job = tmp_path; (job / "build").mkdir()
    (job / "state.json").write_text("{}", encoding="utf-8")
    calls = []

    def fail(c): calls.append("koda"); return None, "nothing delivered"

    def boom(c): calls.append("flow"); raise RuntimeError("driver crashed")

    def good(c):
        calls.append("stock"); Path(c["out"]).write_bytes(b"\0" * 20000); return c["out"], "stock clip"

    def never(c): calls.append("cloud"); return None, "unreachable"
    monkeypatch.setattr(conveyor, "RUNGS", {"koda": fail, "flow": boom, "stock": good, "cloud": never})
    import studio.director as d
    monkeypatch.setattr(d, "provenance", lambda *a, **k: None)
    v = {"id": "s1_0", "type": "motion", "prompt": "a factory floor", "picture": "stills/old.jpg"}
    s = {"id": "s1", "vo": "a factory floor", "visuals": [v]}
    rec = conveyor.beat({"conveyor_rungs": ["koda", "flow", "stock", "cloud"]}, job, {"sections": [s]}, s, v, 6.0, {}, 0, {}, print,
                        lambda: False)
    assert calls == ["koda", "flow", "stock"]
    assert rec["rung"] == "stock" and [t["ok"] for t in rec["tries"]] == [False, False, True]
    assert v["stock"] == "build/conveyor/clips/s1_0.mp4" and (job / v["stock"]).is_file()
    assert v["director_rung"] == "conveyor" and "picture" not in v
    assert conveyor.locked(job, v, {"s1_0": rec})
    rq = json.loads((job / "state.json").read_text(encoding="utf-8")).get("revisit_queue") or []
    assert [e["rung"] for e in rq if e.get("id") == "s1_0" and e.get("stage") == "conveyor"] == ["koda", "flow"]


def test_no_rung_passes_gives_the_card(tmp_path, monkeypatch):
    import studio.director as d
    monkeypatch.setattr(d, "provenance", lambda *a, **k: None)
    monkeypatch.setattr(conveyor, "RUNGS", {"stock": lambda c: (None, "none")})
    v = {"id": "b", "type": "still", "stock": "old.mp4", "stock_src": "stock"}
    s = {"id": "s", "vo": "x", "visuals": [v]}
    rec = conveyor.beat({"conveyor_rungs": ["stock"]}, tmp_path, {"sections": [s]}, s, v, 4.0, {}, 0, {}, print, lambda: False)
    assert rec["rung"] == "card" and "stock" not in v and v["type"] == "motion"
    assert conveyor.locked(tmp_path, v, {"b": rec})


def test_gallery_rung_only_for_gallery_beats():
    assert "gallery" not in conveyor.chain({}, {})
    assert conveyor.chain({}, {"gallery": ["a", "b", "c"]})[:5] == ["source", "stock", "stockfinder", "animated_still", "gallery"]


def test_broll_is_a_file_check(tmp_path):
    plan = _plan(); v = plan["sections"][0]["visuals"][0]
    (tmp_path / "build" / "conveyor" / "clips").mkdir(parents=True)
    (tmp_path / "build" / "conveyor" / "clips" / "s0_0.mp4").write_bytes(b"x")
    v.update(stock="build/conveyor/clips/s0_0.mp4", director_rung="conveyor")
    (tmp_path / "build" / "conveyor" / "state.json").write_text(json.dumps({"s0_0": {"rung": "stock"}}))
    assert conveyor.check_files(tmp_path, plan, print) == ["s1_0"]


def test_vision_check_rejects_and_accepts(tmp_path, monkeypatch):
    img = tmp_path / "a.jpg"; img.write_bytes(b"x")
    answers = iter(['{"score": 1, "seen": "a cat"}', '{"score": 2, "seen": "a factory"}',
                    '{"score": 3, "mostly_text": true, "seen": "a headline"}', '{"score": 1, "seen": "a mill"}'])
    monkeypatch.setattr(conveyor, "_vision", lambda *a: next(answers))
    dl = time.time() + 60
    cfg = {"judge_cache_off": True}
    assert conveyor.check(cfg, img, "a factory", "factory floor", dl)[0] is False
    assert conveyor.check(cfg, img, "a factory", "factory floor", dl)[0] is True
    assert conveyor.check(cfg, img, "a factory", "factory floor", dl)[0] is False
    assert conveyor.check(cfg, img, "a factory", "factory floor", dl, strict=False)[0] is True   # similar stock: related is enough


def test_vision_outage_never_stops_the_belt(tmp_path, monkeypatch):
    def down(*a): raise ConnectionError("ollama down")
    monkeypatch.setattr(conveyor, "_vision", down)
    assert conveyor.check({}, tmp_path / "a.jpg", "x", "y", time.time() + 60)[0] is True


def test_scene_library_picks_by_line_and_never_twice_in_a_row():
    assert scene_lib.pick("the news coverage on every channel", 5) == "screen_grid"
    assert scene_lib.pick("from city to city across the country", 4) == "pano_wall"
    assert scene_lib.pick("from city to city across the country", 4, avoid="pano_wall") != "pano_wall"
    assert scene_lib.pick("three products", 2) is None
    assert scene_lib.pick("media screens", 3) != "screen_grid"   # the grid needs 4+
    for t, d in scene_lib.TEMPLATES.items():
        assert "version" in d and (d["min"] >= 3 or t in scene_lib.SEEDS)
    # one seed picture (owner 2026-12-13): the two seed templates take turns, never the same twice in a row
    a = scene_lib.pick("anything", 1, 0); b = scene_lib.pick("anything", 1, 1, avoid=a)
    assert {a, b} == set(scene_lib.SEEDS) and scene_lib.pick("x", 3) not in scene_lib.SEEDS


def test_scene_library_template_is_pre_written():
    src = (Path(__file__).resolve().parents[1] / "remotion" / "src" / "SceneLib.tsx").read_text(encoding="utf-8")
    root = (Path(__file__).resolve().parents[1] / "remotion" / "src" / "Root.tsx").read_text(encoding="utf-8")
    for t in scene_lib.TEMPLATES: assert f'"{t}"' in src
    assert 'id="SceneLib"' in root


def _clip(path, w, h, secs):
    media.ff("-f", "lavfi", "-i", f"testsrc2=size={w}x{h}:rate=30:duration={secs}", "-pix_fmt", "yuv420p", "-c:v", "libx264",
             "-preset", "ultrafast", path, timeout=120)
    return path


def _wh(p):
    r = subprocess.run([media._bin("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                        "-of", "csv=p=0", str(p)], capture_output=True, text=True)
    return tuple(int(x) for x in r.stdout.strip().split(","))


def test_stock_adapted_to_the_beat_crop_trim_and_fit(tmp_path):
    long16 = _clip(tmp_path / "a.mp4", 1280, 720, 6)
    out, how = conveyor.adapt_clip(long16, 3.0, tmp_path / "o1.mp4")
    assert _wh(out) == (1920, 1080) and abs(media.dur(out) - 3.0) < 0.2 and "cropped" in how
    tall = _clip(tmp_path / "b.mp4", 720, 1280, 4)
    out, how = conveyor.adapt_clip(tall, 4.0, tmp_path / "o2.mp4")
    assert _wh(out) == (1920, 1080) and "blurred fill" in how


def test_short_stock_plays_at_real_speed_then_holds_with_a_push(tmp_path):
    short = _clip(tmp_path / "c.mp4", 1280, 720, 2)
    out, how = conveyor.adapt_clip(short, 5.0, tmp_path / "o3.mp4")
    assert _wh(out) == (1920, 1080) and abs(media.dur(out) - 5.0) < 0.35 and "real speed" in how


def test_ai_pictures_of_named_people_get_the_generated_tag(tmp_path, monkeypatch):
    import studio.director as d
    monkeypatch.setattr(d, "provenance", lambda *a, **k: None)

    def ai(c):
        c["ai"] = True; Path(c["out"]).write_bytes(b"\0" * 20000); return c["out"], "Flow picture"
    monkeypatch.setattr(conveyor, "RUNGS", {"flow": ai})
    for prompt, tagged in (("Donald Trump at a podium, photorealistic", True), ("an empty podium in a hall", False)):
        v = {"id": "b", "type": "motion", "prompt": prompt}
        s = {"id": "s", "vo": "x", "visuals": [v]}
        conveyor.beat({"conveyor_rungs": ["flow"]}, tmp_path, {"sections": [s]}, s, v, 4.0, {}, 0, {}, print, lambda: False)
        assert (v.get("tag", "").startswith("GENERATED")) is tagged


def test_gallery_checks_each_picture_against_its_own_prompt(tmp_path, monkeypatch):
    fd = tmp_path / "build" / "conveyor_flow"; fd.mkdir(parents=True)
    for n in ("b.jpg", "b__g0.jpg", "b__g1.jpg", "b__g2.jpg"): (fd / n).write_bytes(b"x")
    seen = []
    monkeypatch.setattr(conveyor, "check", lambda cfg, img, vo, shot, dl, strict=True, log=print, **k: (seen.append((Path(img).name, shot, strict)), (True, ""))[1])
    monkeypatch.setattr(scene_lib, "render", lambda *a, **k: (None, "stub"))
    c = {"cfg": {}, "job": tmp_path, "bid": "b", "vo": "leaders", "shot": "main shot", "pool": {"gallery": ["p0", "p1", "p2"]},
         "deadline": time.time() + 100, "log": print, "idx": 0, "secs": 5.0, "out": tmp_path / "o.mp4"}
    conveyor._r_gallery(c)
    assert seen == [("b.jpg", "main shot", True), ("b__g0.jpg", "p0", True), ("b__g1.jpg", "p1", True), ("b__g2.jpg", "p2", True)]


# ---- owner 2026-12-12: "you are using way more youtube content than our legal limits which is few quick snippets"
def _legal_setup(monkeypatch, tmp_path, role):
    import studio.director as d
    monkeypatch.setattr(d, "provenance", lambda *a, **k: None)
    got = {}

    def src(c):
        c["source_item"] = {"type": "video", "path": str(tmp_path / "ex.mp4"), "tag": "SOURCE · The Show", "short_credit": "Clip: The Show"}
        return "source", "source clip"

    def stock(c):
        got["rest"] = c["secs"]; Path(c["out"]).write_bytes(b"\0" * 20000); return c["out"], "stock clip"
    monkeypatch.setattr(conveyor, "RUNGS", {"source": src, "stock": stock})
    monkeypatch.setattr(conveyor, "portal_snippet", lambda s, secs, out, credit="": (Path(out).write_bytes(b"s"), out)[1])
    monkeypatch.setattr(conveyor, "join", lambda a, b, out: (Path(out).write_bytes(b"\0" * 30000), out)[1])
    v = {"id": "b", "type": "motion", "prompt": "x", "director": {"role": role, "source_allowed": True}, "source_visual": {"start": 5}}
    s = {"id": "s", "vo": "x", "visuals": [v]}
    return v, s, got


def test_third_party_footage_only_as_a_short_evidence_snippet(tmp_path, monkeypatch):
    v, s, got = _legal_setup(monkeypatch, tmp_path, "evidence")
    legal = {"cap": 30.0, "used": 0.0, "clip_max": 4.0}
    rec = conveyor.beat({"conveyor_rungs": ["source", "stock"]}, tmp_path, {"sections": [s]}, s, v, 10.0, {}, 0, {}, print,
                        lambda: False, legal=legal)
    assert rec["rung"] == "stock" and legal["used"] == 4.0
    assert got["rest"] == 6.0                       # our own picture fills the rest of the beat
    assert v["stock_src"] == "conveyor" and v["third_party_secs"] == 4.0 and v["credit"] == "Clip: The Show"
    assert not str(v.get("tag", "")).startswith("SOURCE")


def test_third_party_commentary_beats_get_no_source_footage(tmp_path, monkeypatch):
    v, s, got = _legal_setup(monkeypatch, tmp_path, "context")
    legal = {"cap": 30.0, "used": 0.0, "clip_max": 4.0}
    rec = conveyor.beat({"conveyor_rungs": ["source", "stock"]}, tmp_path, {"sections": [s]}, s, v, 10.0, {}, 0, {}, print,
                        lambda: False, legal=legal)
    assert rec["rung"] == "stock" and legal["used"] == 0 and got["rest"] == 10.0 and "third_party_secs" not in v


def test_third_party_budget_once_spent_stops_snippets(tmp_path, monkeypatch):
    v, s, got = _legal_setup(monkeypatch, tmp_path, "evidence")
    legal = {"cap": 30.0, "used": 28.0, "clip_max": 4.0}
    conveyor.beat({"conveyor_rungs": ["source", "stock"]}, tmp_path, {"sections": [s]}, s, v, 10.0, {}, 0, {}, print,
                  lambda: False, legal=legal)
    assert legal["used"] == 28.0 and "third_party_secs" not in v


def test_own_footage_is_exempt(tmp_path):
    (tmp_path / "src").mkdir(); (tmp_path / "src" / "meta.json").write_text('{"own_footage": true}')
    assert conveyor.legal_budget({}, tmp_path, 600) is None
    (tmp_path / "src" / "meta.json").write_text('{}')
    assert conveyor.legal_budget({}, tmp_path, 600) == {"cap": 90.0, "used": 0.0, "clip_max": 4.0}


def test_evidence_snippet_is_framed_muted_and_capped(tmp_path):
    src = _clip(tmp_path / "e.mp4", 1280, 720, 6)
    out = conveyor.portal_snippet(src, 4.0, tmp_path / "snip.mp4", "Clip: The Show · YouTube")
    assert _wh(out) == (1920, 1080) and abs(media.dur(out) - 4.0) < 0.2
    r = subprocess.run([media._bin("ffprobe"), "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0",
                        str(out)], capture_output=True, text=True)
    assert r.stdout.strip() == ""   # no sound


# owner 2026-12-12: "a distinct freeze pause" at a section break - a near-motionless stock clip over a long narration gap
def _lavfi(path, src):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", src, "-t", "3", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def test_near_still_clip_is_rejected(tmp_path):
    still = _lavfi(tmp_path / "still.mp4", "color=c=gray:s=320x180:r=25")
    moving = _lavfi(tmp_path / "moving.mp4", "testsrc2=s=320x180:r=25")
    assert conveyor.still_clip({}, still).startswith("near-still clip")
    assert conveyor.still_clip({}, moving) == ""


def test_still_stock_candidate_falls_to_the_next(tmp_path, monkeypatch):
    from studio import footage
    d = tmp_path / "job"; (d / "build").mkdir(parents=True)
    clips = {"a": _lavfi(tmp_path / "a.mp4", "color=c=gray:s=320x180:r=25"), "b": _lavfi(tmp_path / "b.mp4", "testsrc2=s=320x180:r=25")}
    monkeypatch.setattr(footage, "sheet", lambda cand, dd: (Path(dd) / f"{cand['id']}.jpg").write_bytes(b"x"))
    monkeypatch.setattr(footage, "fetch", lambda cand, out, secs: clips[cand["id"]])
    monkeypatch.setattr(conveyor, "check", lambda *a, **k: (True, "ok"))
    monkeypatch.setattr(conveyor, "adapt_clip", lambda src, secs, out, log=print: (out, f"from {Path(src).stem}"))
    c = {"job": d, "cfg": {}, "vo": "x", "shot": "x", "deadline": time.time() + 100, "log": lambda *a: None, "secs": 3.0,
         "out": tmp_path / "out.mp4"}
    out, why = conveyor._stock_try(c, [{"id": "a", "src": "pexels"}, {"id": "b", "src": "pexels"}], True, "stock")
    assert out and c["clip"]["id"] == "b" and "from b" in why


def test_section_length_ignores_the_voice_files_trailing_silence(tmp_path):
    from studio import explainer
    wav = tmp_path / "v.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", "10", str(wav)], check=True)
    assert abs(explainer.spoken_dur(wav, [("a", 0.2, 1.0), ("b", 1.1, 8.0)]) - 8.5) < 0.05
    assert abs(explainer.spoken_dur(wav, [("a", 0.2, 9.8)]) - 10.0) < 0.05   # never longer than the file
    assert abs(explainer.spoken_dur(wav, []) - 10.0) < 0.05                   # no word times: the file's length


# owner 2026-12-13: made pictures by default, real media only for specific subjects; fewer pictures; one look per video
def _sec(n_pics, words, chart=False):
    vis = [{"id": f"s0_{i}", "type": "motion", "prompt": f"p{i}"} for i in range(n_pics)]
    if chart: vis.insert(2, {"id": "s0_c", "type": "chart", "chart": {"kind": "bar"}})
    return {"id": "s0", "vo": " ".join(["word"] * words), "visuals": vis}


def test_thin_keeps_about_one_picture_per_22_seconds():
    plan = {"sections": [_sec(10, 286, chart=True)]}            # 286 words ~ 110 s -> 5 beats, one is the chart
    assert conveyor.thin({}, plan) == 6
    vis = plan["sections"][0]["visuals"]
    # owner 12-29: the first planned picture always stays (it sits on the opening lines)
    assert [v["id"] for v in vis] == ["s0_0", "s0_c", "s0_2", "s0_5", "s0_8"] and len(plan["sections"][0]["visuals_thinned"]) == 6
    assert conveyor.thin({}, plan) == 0                         # once per section: the pool and the belt agree
    walked = {"sections": [_sec(10, 286)]}; walked["sections"][0]["visuals"][0]["director_rung"] = "conveyor"
    assert conveyor.thin({}, walked) == 0                       # a section the belt already worked on stays as it is
    assert conveyor.thin({"conveyor_beat_secs": 0}, {"sections": [_sec(10, 286)]}) == 0


def test_chain_follows_the_look():
    made = conveyor.chain({}, {"look": "made"})
    spec = conveyor.chain({}, {"look": "specific", "subject": "Mount Fuji"})
    assert made.index("stock") < made.index("flow") and "stock_similar" not in made   # 2026-12-16: Flow is background-only, late
    assert spec.index("stock") < spec.index("flow") and "stock_similar" not in spec
    assert conveyor.look_of({"look": "stock"}) == "made" and conveyor.look_of({"look": "specific"}) == "made"   # no subject


def _vision_says(monkeypatch, reply):
    monkeypatch.setattr(conveyor, "_vision", lambda cfg, image, prompt, timeout: (_vision_says.prompts.append(prompt), reply)[1])
_vision_says.prompts = []


def test_specific_subject_must_be_shown(tmp_path, monkeypatch):
    img = tmp_path / "f.jpg"; img.write_bytes(b"x"); dl = time.time() + 60
    cfg = {"judge_cache_off": True}
    _vision_says(monkeypatch, '{"score": 3, "subject_shown": false, "seen": "a snowy mountain"}')
    ok, why = conveyor.check(cfg, img, "Mount Fuji at dawn", "x", dl, subject="Mount Fuji")
    assert not ok and "Mount Fuji" in why and "Mount Fuji" in _vision_says.prompts[-1]
    _vision_says(monkeypatch, '{"score": 2, "subject_shown": true, "seen": "Mount Fuji"}')
    meta = {}
    assert conveyor.check(cfg, img, "Mount Fuji at dawn", "x", dl, subject="Mount Fuji", meta=meta)[0] and meta["score"] == 2


def test_made_beat_stock_needs_the_line_itself(tmp_path, monkeypatch):
    img = tmp_path / "f.jpg"; img.write_bytes(b"x"); dl = time.time() + 60
    cfg = {"judge_cache_off": True}
    _vision_says(monkeypatch, '{"score": 1, "seen": "a person typing on a laptop"}')
    c = {"pool": {"look": "made"}, "cfg": cfg}   # Grok spec 12-16: 2 of 3 is enough (was 3); a mood-only 1 still fails
    assert conveyor.check(cfg, img, "the editor runs offline", "x", dl, **conveyor._real_media(c))[0] is False
    _vision_says(monkeypatch, '{"score": 2, "seen": "a person typing on a laptop"}')
    assert conveyor.check(cfg, img, "the editor runs offline", "x", dl, **conveyor._real_media(c))[0] is True
    assert conveyor.check(cfg, img, "the editor runs offline", "x", dl)[0] is True   # a made picture: the right kind is enough


def test_specific_beats_walk_first_and_report_coherence(tmp_path, monkeypatch):
    job = tmp_path / "job"; (job / "build" / "conveyor").mkdir(parents=True)
    plan = {"sections": [{"id": "s0", "vo": "a b c", "thinned": True, "visuals": [
        {"id": "s0_0", "type": "motion", "prompt": "x"}, {"id": "s0_1", "type": "motion", "prompt": "y"}]}]}
    (job / "build" / "conveyor" / "pool.json").write_text(json.dumps(
        {"s0_0": {"look": "made"}, "s0_1": {"look": "specific", "subject": "a jetliner"}}), encoding="utf-8")
    from studio import director, story_facts, footage
    monkeypatch.setattr(story_facts, "with_facts", lambda cfg, job, log: cfg)
    monkeypatch.setattr(director, "route_plan", lambda *a, **k: None)
    monkeypatch.setattr(director, "_cast_names", lambda job: [])
    monkeypatch.setattr(footage, "ensure_vet_model", lambda cfg, log: None)
    monkeypatch.setattr(footage, "unload_vet_model", lambda cfg: None)
    monkeypatch.setattr(conveyor, "start", lambda *a, **k: None)
    monkeypatch.setattr(conveyor, "slot_secs", lambda *a, **k: {"s0_0": 5.0, "s0_1": 5.0})
    monkeypatch.setattr(conveyor, "legal_budget", lambda *a, **k: None)
    monkeypatch.setattr(scene_lib, "bundle", lambda log=print: None)
    walked = []
    monkeypatch.setattr(conveyor, "beat", lambda cfg, job, plan, s, v, secs, row, idx, prev, log, stop, named=(), legal=None, **k:
                        (walked.append(v["id"]), {"rung": "flow", "fit": 3 if v["id"] == "s0_0" else 2, "tries": [], "look": conveyor.look_of(row)})[1])
    lines = []
    conveyor.run({}, job, plan, lines.append)
    assert walked == ["s0_1", "s0_0"]
    assert any("Coherence: 1 of 2 picture(s) show what the line says" in l for l in lines)
    assert "| look |" in (job / "build" / "conveyor" / "report.md").read_text(encoding="utf-8")


def test_flow_picture_becomes_a_seed_scene_or_a_camera_move(tmp_path, monkeypatch):
    pic = tmp_path / "p.jpg"; pic.write_bytes(b"x")
    made = []
    monkeypatch.setattr(scene_lib, "render", lambda t, imgs, secs, w, h, out, log, seed=0, timeout=0, cfg=None:
                        (made.append(t), (out, f"{t} rendered"))[1])
    monkeypatch.setattr(conveyor, "render_still", lambda pic, secs, out, idx, prev=None: "push")
    hows = []
    for idx in range(6):
        c = {"cfg": {"seed_scene_animate_only": False}, "idx": idx, "vo": "x", "secs": 8.0, "out": tmp_path / f"o{idx}.mp4", "deadline": time.time() + 100,
             "log": lambda *a: None, "prev_tpl": made[-1] if made else None}
        hows.append(move_how := conveyor.move_picture(c, pic, "Flow seed picture")[1])
    assert sum("Three.js" in h for h in hows) == 4 and sum("camera move" in h for h in hows) == 2   # two in three
    assert all(a != b for a, b in zip(made, made[1:]))
    monkeypatch.setattr(scene_lib, "render", lambda *a, **k: (None, "failed to render"))
    c = {"cfg": {"seed_scene_animate_only": False}, "idx": 0, "vo": "x", "secs": 8.0, "out": tmp_path / "o.mp4",
         "deadline": time.time() + 100, "log": lambda *a: None}
    assert "camera move" in conveyor.move_picture(c, pic, "Flow seed picture")[1]   # a failed scene falls back


def test_made_chain_has_makers_and_stage_before_the_card():
    made = conveyor.chain({}, {"look": "made", "gallery": ["a", "b", "c"]})
    # owner 2026-12-16: source, stock, gallery, makers, stage, flow, stylized (no Koda stock on made beats)
    assert made == ["source", "stock", "animated_still", "gallery", "makers", "animated_still_late", "stage", "flow", "stylized"] or made[:1] == ["source"]
    assert (made.index("stock") < made.index("animated_still") < made.index("gallery") < made.index("makers")
            < made.index("animated_still_late") < made.index("stage") < made.index("flow") < made.index("stylized"))
    assert "koda" not in made
    assert conveyor.NAMES["makers"] and conveyor.CAPS["makers"] == "conveyor_makers_secs"


def test_wide_search_most_specific_first_then_broader(monkeypatch):
    calls = []
    def fake(q, vo, log, k=4):
        calls.append(q); return [{"src": "pexels", "id": f"{q}#{i}"} for i in range(3)] + [{"src": "pexels", "id": "dup"}]
    monkeypatch.setattr(conveyor, "api_search", fake)
    got = conveyor.wide_search(["black cat green eyes sofa", "black cat couch", "cat living room"], "x", print, want=8)
    # 4 + 3 new (the duplicate once) = 7 < 8, so the broadest query runs too; capped at 8, most specific first
    assert calls == ["black cat green eyes sofa", "black cat couch", "cat living room"] and len(got) == 8 and got[0]["id"] == "black cat green eyes sofa#0"
    calls.clear(); conveyor.wide_search(["a", "b", "c"], "x", print, want=4)
    assert calls == ["a"]   # enough from the most specific search: no wider net needed
    assert conveyor.queries_of({"q": "harbour dawn"}) == ["harbour dawn"]


def test_avoid_goes_to_flow_and_the_check(tmp_path, monkeypatch):
    fb = conveyor._flow_beats({}, [("b0", "line", "shot")], {"b0": {"look": "made", "shot": "a tower crane over a city at dusk",
                                                                   "avoid": "the bird"}}, set())
    assert fb[0]["prompt"].endswith("Not: the bird.")
    img = tmp_path / "f.jpg"; img.write_bytes(b"x")
    _vision_says(monkeypatch, '{"score": 3, "seen": "a crane"}')
    conveyor.check({}, img, "the crane", "a tower crane", time.time() + 60, avoid="the bird")
    assert "(NOT the bird)" in _vision_says.prompts[-1]
