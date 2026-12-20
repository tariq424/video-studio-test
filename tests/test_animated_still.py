"""Conveyor animated_still rung: eased zoompan on one landed still before drawn rungs."""
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import animated_still as ast, conveyor, media, video_qc as vq  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None and not Path(media._bin("ffmpeg")).exists(),
                                reason="ffmpeg not available")


def _test_jpg(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([media._bin("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=1280x720:rate=1",
                    "-frames:v", "1", str(path)], check=True, timeout=60)
    return path


def test_pick_motion_and_eased_expressions():
    assert ast.pick_motion("a wide harbour pan across the docks") == "pan"
    assert ast.pick_motion("pull back to reveal the city") == "pull_back"
    assert ast.pick_motion("dolly along the fence") == "dolly"
    assert ast.pick_motion("crane rising overhead") == "crane"
    assert ast.pick_motion("push in close on the face") == "push_in"
    for motion in ("push_in", "pull_back", "pan", "dolly", "crane"):
        z, x, y = ast._zoompan(motion, 90)
        assert "pow(on/" in z or (motion in ("pan", "crane") and z == "1.10")
        moving = x if motion in ("pan", "dolly") else y if motion == "crane" else z
        assert "pow(on/" in moving


def test_chain_order_has_animated_still_before_drawn():
    gal = {"gallery": ["a", "b", "c"]}
    made = conveyor.chain({}, {"look": "made", **gal})
    spec = conveyor.chain({}, {"look": "specific", **gal})
    for ch in (made, spec):
        assert "animated_still" in ch and "animated_still_late" in ch
        assert ch.index("animated_still") < ch.index("gallery") < ch.index("makers")
        assert ch.index("makers") < ch.index("animated_still_late") < ch.index("stage") < ch.index("stylized")
    override = conveyor.chain({"conveyor_rungs": ["stock", "gallery", "makers", "stage"]}, {"look": "made", **gal})
    assert override.index("animated_still") < override.index("gallery")
    assert override.index("makers") < override.index("animated_still_late") < override.index("stage")
    print(f"made_chain={made}\nspecific_chain={spec}")


def test_render_and_mate_audio(tmp_path):
    img = _test_jpg(tmp_path / "a.jpg")
    out = tmp_path / "out.mp4"
    t0 = time.time()
    ast.render(img, 4.0, out, "push_in")
    elapsed = time.time() - t0
    assert elapsed < 30
    print(f"animated_still render_seconds={elapsed:.2f}")
    assert media.ok(out, 0.2)
    dur = media.dur(out)
    assert abs(dur - 4.0) <= 0.05
    pr = subprocess.run([media._bin("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries",
                         "stream=width,height,pix_fmt", "-of", "csv=p=0", str(out)], capture_output=True, text=True, timeout=30)
    w, h, pix = pr.stdout.strip().split(",")[:3]
    assert w == "1280" and h == "720" and pix == "yuv420p"
    wav = tmp_path / "narr.wav"
    subprocess.run([media._bin("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100",
                    "-t", "4.0", str(wav)], check=True, timeout=30)
    mux = tmp_path / "mux.mp4"
    ast.mate_audio(out, wav, mux)
    assert media.ok(mux, 0.2)
    assert abs(media.dur(mux) - 4.0) <= 0.08
    apr = subprocess.run([media._bin("ffprobe"), "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(mux)],
                         capture_output=True, text=True, timeout=30)
    assert "audio" in apr.stdout


def test_stock_fail_landed_still_beats_drawn_rungs(tmp_path, monkeypatch):
    import studio.director as d

    monkeypatch.setattr(d, "provenance", lambda *a, **k: None)
    drawn = []

    def drawn_fail(name):
        def fn(c):
            drawn.append(name)
            return None, f"{name} skipped"
        return fn

    def stock_fail(c):
        return None, "stock forced fail"

    monkeypatch.setattr(conveyor, "RUNGS", {**conveyor.RUNGS, "stock": stock_fail, "gallery": drawn_fail("gallery"),
                                            "makers": drawn_fail("makers"), "stage": drawn_fail("stage"),
                                            "stylized": drawn_fail("stylized")})
    monkeypatch.setattr(conveyor, "check", lambda *a, **k: (True, "ok"))

    qc_calls = []

    def gate(cfg, job, *, bid, clip, prompt, vo, real, people, rung, more_rungs, log, stop=lambda: False, asker=None, **kw):
        qc_calls.append({"rung": rung, "real": real, "more": more_rungs})
        return "allow", {"verdict": "PASS", "reason": "ok"}

    monkeypatch.setattr(vq, "gate_beat", gate)

    job = tmp_path
    (job / "build").mkdir()
    (job / "state.json").write_text("{}", encoding="utf-8")
    bid = "s0_0"
    _test_jpg(job / "build" / "conveyor_flow" / f"{bid}.jpg")
    v = {"id": bid, "type": "motion", "prompt": "a harbour at dawn"}
    s = {"id": "s0", "vo": "harbour at dawn", "visuals": [v]}
    slot = 5.0
    t0 = time.time()
    rec = conveyor.beat({"look": "made", "video_qc_mode": "enforce", "frame_check_on": False}, job, {"sections": [s]}, s, v,
                        slot, {"look": "made", "shot": v["prompt"]}, 0, {}, print, lambda: False)
    print(f"acceptance_render_seconds={time.time() - t0:.2f}")
    assert rec["rung"] == "animated_still"
    assert drawn == []
    assert qc_calls and qc_calls[0]["rung"] == "animated_still"
    assert v.get("media") == "animated_still" and v.get("animated_still_source") == "flow"
    assert v.get("animated_still_prompt") == v["prompt"]
    clip = job / v["stock"]
    assert clip.is_file()
    assert abs(media.dur(clip) - slot) <= 0.05


def test_missing_image_and_ffmpeg_fail_plant_revisit(tmp_path, monkeypatch):
    import studio.director as d

    monkeypatch.setattr(d, "provenance", lambda *a, **k: None)
    monkeypatch.setattr(conveyor, "RUNGS", {**conveyor.RUNGS, "stock": lambda c: (None, "no stock"),
                                            "gallery": lambda c: (None, "skip"), "stylized": lambda c: (None, "skip"),
                                            "makers": lambda c: (None, "skip"), "stage": lambda c: (None, "skip"),
                                            "flow": lambda c: (None, "skip")})

    job = tmp_path
    (job / "build").mkdir()
    (job / "state.json").write_text("{}", encoding="utf-8")
    v = {"id": "b1", "type": "motion", "prompt": "x"}
    s = {"id": "s", "vo": "x", "visuals": [v]}
    rec = conveyor.beat({"conveyor_rungs": ["stock", "animated_still", "gallery"], "frame_check_on": False}, job,
                        {"sections": [s]}, s, v, 4.0, {}, 0, {}, print, lambda: False)
    assert rec["rung"] == "card"
    rq = json.loads((job / "state.json").read_text(encoding="utf-8")).get("revisit_queue") or []
    assert any(e.get("rung") == "animated_still" for e in rq if e.get("id") == "b1")

    def boom(c):
        raise RuntimeError("ffmpeg broke")
    monkeypatch.setattr(ast, "render", boom)
    _test_jpg(job / "build" / "conveyor_flow" / "b2.jpg")
    v2 = {"id": "b2", "type": "motion", "prompt": "y"}
    monkeypatch.setattr(conveyor, "check", lambda *a, **k: (True, "ok"))
    monkeypatch.setattr(conveyor, "RUNGS", {**conveyor.RUNGS, "stock": lambda c: (None, "no stock"),
                                            "gallery": lambda c: (None, "skip")})
    conveyor.beat({"conveyor_rungs": ["stock", "animated_still", "gallery"], "frame_check_on": False}, job,
                  {"sections": [s]}, s, v2, 4.0, {}, 0, {}, print, lambda: False)
    rq2 = json.loads((job / "state.json").read_text(encoding="utf-8")).get("revisit_queue") or []
    hit = [e for e in rq2 if e.get("id") == "b2" and e.get("rung") == "animated_still"]
    assert hit and "render failed" in (hit[0].get("reason") or "").lower()


def test_makers_still_fires_animated_still_late_not_drawn_rungs(tmp_path, monkeypatch):
    import studio.director as d

    monkeypatch.setattr(d, "provenance", lambda *a, **k: None)
    monkeypatch.setattr(conveyor, "check", lambda *a, **k: (True, "ok"))
    drawn = []

    def skip_rung(name):
        def fn(c):
            drawn.append(name)
            return None, f"{name} skipped"
        return fn

    def makers_still(c):
        work = c["tmp"] / "makers"
        work.mkdir(parents=True, exist_ok=True)
        _test_jpg(work / "cloud.jpg")
        c["ai"] = True
        c["skip_revisit"] = True
        return None, "makers landed a still; animated_still takes it"

    monkeypatch.setattr(conveyor, "RUNGS", {**conveyor.RUNGS, "stock": lambda c: (None, "no stock"),
                                            "gallery": skip_rung("gallery"), "makers": makers_still,
                                            "stage": skip_rung("stage"), "stylized": skip_rung("stylized"),
                                            "flow": lambda c: (None, "skip")})
    qc_calls = []

    def gate(cfg, job, *, bid, clip, prompt, vo, real, people, rung, more_rungs, log, stop=lambda: False, asker=None, **kw):
        qc_calls.append({"rung": rung})
        return "allow", {"verdict": "PASS", "reason": "ok"}

    monkeypatch.setattr(vq, "gate_beat", gate)

    job = tmp_path
    (job / "build").mkdir()
    (job / "state.json").write_text("{}", encoding="utf-8")
    bid = "late_0"
    v = {"id": bid, "type": "motion", "prompt": "harbour cranes at dusk"}
    s = {"id": "s0", "vo": "at dusk", "visuals": [v]}
    gal = {"look": "made", "shot": v["prompt"], "gallery": ["a", "b", "c"]}
    rec = conveyor.beat({"look": "made", "video_qc_mode": "enforce", "frame_check_on": False}, job, {"sections": [s]}, s, v,
                        5.0, gal, 0, {}, print, lambda: False)
    assert rec["rung"] == "animated_still"
    assert drawn == ["gallery"]
    assert qc_calls and qc_calls[0]["rung"] == "animated_still"
    assert v.get("media") == "animated_still" and v.get("animated_still_source") == "makers"
    assert any(t.get("rung") == "animated_still_late" and t.get("ok") for t in rec.get("tries") or [])


def test_flow_rung_renders_animated_still_on_picture(tmp_path, monkeypatch):
    from studio import flow_batch

    monkeypatch.setattr(flow_batch, "clip_for", lambda p: None)
    monkeypatch.setattr(conveyor, "check", lambda *a, **k: (True, "ok"))
    written = []

    def fake_render(pic, secs, out, motion):
        written.append(motion)
        subprocess.run([media._bin("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=1",
                        "-t", f"{secs:.2f}", str(out)], check=True, timeout=60)

    monkeypatch.setattr(ast, "render", fake_render)
    monkeypatch.setattr(ast, "verify", lambda out, secs: (True, {"why": "ok"}))   # tiny fake clip; verify has its own test
    job = tmp_path / "j"
    (job / "build" / "conveyor_flow").mkdir(parents=True)
    pic = _test_jpg(job / "build" / "conveyor_flow" / "b1.jpg")
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    c = {"job": job, "bid": "b1", "cfg": {}, "vo": "the harbour", "shot": "harbour at dawn", "deadline": time.time() + 100,
         "log": lambda *a: None, "secs": 4.0, "out": tmp / "o.mp4", "tmp": tmp, "idx": 0}
    out, why = conveyor._r_flow(c)
    assert out and c["out"].is_file() and c.get("as_animated") and "animated still" in why
    assert written


def test_flow_rung_locks_animated_still_media(tmp_path, monkeypatch):
    import studio.director as d
    from studio import flow_batch

    monkeypatch.setattr(d, "provenance", lambda *a, **k: None)
    monkeypatch.setattr(flow_batch, "clip_for", lambda p: None)
    monkeypatch.setattr(conveyor, "check", lambda *a, **k: (True, "ok"))

    job = tmp_path
    (job / "build").mkdir()
    (job / "state.json").write_text("{}", encoding="utf-8")
    bid = "flow_0"
    _test_jpg(job / "build" / "conveyor_flow" / f"{bid}.jpg")
    v = {"id": bid, "type": "motion", "prompt": "sunset over the harbour"}
    s = {"id": "s0", "vo": "at sunset", "visuals": [v]}
    rec = conveyor.beat({"conveyor_rungs": ["flow"], "frame_check_on": False, "video_qc_mode": "off"}, job, {"sections": [s]}, s, v,
                        4.0, {"shot": v["prompt"]}, 0, {}, print, lambda: False)
    assert rec["rung"] == "animated_still"
    assert v.get("media") == "animated_still" and v.get("conveyor_rung") == "animated_still"
    assert v.get("animated_still_source") == "flow" and v.get("animated_still_prompt") == v["prompt"]
    assert rec.get("origin") == "ai"


def test_flow_upgrade_counts_animated_still(tmp_path, monkeypatch):
    import json
    from studio import flow_batch, story_facts

    monkeypatch.setattr(story_facts, "with_facts", lambda cfg, job, log: cfg)
    monkeypatch.setattr(flow_batch, "clip_for", lambda p: None)
    monkeypatch.setattr(conveyor, "check", lambda *a, **k: (True, "ok"))
    monkeypatch.setattr(conveyor, "beats", lambda p: [(p["sections"][0], v) for v in p["sections"][0]["visuals"]])
    monkeypatch.setattr(conveyor, "slot_secs", lambda *a, **k: {})

    job = tmp_path / "j"
    (job / "build" / "conveyor").mkdir(parents=True)
    (job / "build" / "conveyor_flow").mkdir(parents=True)
    bid = "late_flow"
    _test_jpg(job / "build" / "conveyor_flow" / f"{bid}.jpg")
    state = {bid: {"rung": "card"}}
    (job / "build" / "conveyor" / "state.json").write_text(json.dumps(state), encoding="utf-8")
    v = {"id": bid, "type": "motion", "prompt": "cranes at dusk", "stock": "old_card"}
    plan = {"sections": [{"vo": "x", "visuals": [v]}]}

    up = conveyor.flow_upgrade({"video_qc_mode": "off"}, job, plan, log=lambda *_: None)
    assert up == 1
    st = json.loads((job / "build" / "conveyor" / "state.json").read_text(encoding="utf-8"))
    assert st[bid]["rung"] == "animated_still" and st[bid].get("upgraded_from") == "card"
    assert v.get("media") == "animated_still" and v.get("animated_still_source") == "flow"


def test_find_landed_image_ignores_qa_and_checkframes(tmp_path):
    bid = "qa_beat"
    work = tmp_path / "build" / "conveyor" / "work" / bid / "makers"
    work.mkdir(parents=True, exist_ok=True)
    _test_jpg(work / "makers_qa.jpg")
    _test_jpg(work / f"{bid}_checkframe.jpg")
    real = work / "cloud.jpg"
    _test_jpg(real)
    pic, src = ast.find_landed_image(tmp_path, bid)
    assert pic == real and src == "makers"
    flow = tmp_path / "build" / "conveyor_flow" / f"{bid}.jpg"
    _test_jpg(flow)
    pic2, src2 = ast.find_landed_image(tmp_path, bid)
    assert pic2 == flow and src2 == "flow"
    for p in work.iterdir():
        p.unlink()
    flow.unlink(missing_ok=True)
    _test_jpg(work / "stock_qa.jpg")
    assert ast.find_landed_image(tmp_path, bid) == (None, None)