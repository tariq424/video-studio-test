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
    pool = {"b1": {"look": "ai"}, "b4": {"gallery": ["x", "y", "z"]}, "b5": {"look": "ai"}}
    fb = conveyor._flow_beats({"flow_batch_max": 5}, items, pool, source_ids={"b2"})
    ids = [b["id"] for b in fb]
    # cap 5: the three gallery pictures and the two "ai" beats win; sent in beat order
    assert ids == ["b1", "b4__g0", "b4__g1", "b4__g2", "b5"]
    fb = conveyor._flow_beats({"flow_batch_max": 60}, items, pool, source_ids={"b2"})
    assert "b2" not in [b["id"] for b in fb] and len(fb) == 8


def test_timed_abandons_a_rung_past_its_cap():
    t0 = time.time()
    res, why = conveyor._timed(lambda c: time.sleep(5) or ("x", "late"), {}, 0.3)
    assert res is None and "timed out" in why and time.time() - t0 < 2


def test_beat_drops_to_next_rung_at_once_and_locks_the_first_that_passes(tmp_path, monkeypatch):
    job = tmp_path; (job / "build").mkdir()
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
    assert conveyor.chain({}, {"gallery": ["a", "b", "c"]})[:3] == ["source", "koda", "gallery"]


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
    assert conveyor.check({}, img, "a factory", "factory floor", dl)[0] is False
    assert conveyor.check({}, img, "a factory", "factory floor", dl)[0] is True
    assert conveyor.check({}, img, "a factory", "factory floor", dl)[0] is False
    assert conveyor.check({}, img, "a factory", "factory floor", dl, strict=False)[0] is True   # similar stock: related is enough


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
        assert "version" in d and d["min"] >= 3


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
    monkeypatch.setattr(conveyor, "check", lambda cfg, img, vo, shot, dl, strict=True, log=print: (seen.append((Path(img).name, shot, strict)), (True, ""))[1])
    monkeypatch.setattr(scene_lib, "render", lambda *a, **k: (None, "stub"))
    c = {"cfg": {}, "job": tmp_path, "bid": "b", "vo": "leaders", "shot": "main shot", "pool": {"gallery": ["p0", "p1", "p2"]},
         "deadline": time.time() + 100, "log": print, "idx": 0, "secs": 5.0, "out": tmp_path / "o.mp4"}
    conveyor._r_gallery(c)
    assert seen == [("b.jpg", "main shot", True), ("b__g0.jpg", "p0", True), ("b__g1.jpg", "p1", True), ("b__g2.jpg", "p2", True)]
