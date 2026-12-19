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
        assert "animated_still" in ch
        assert ch.index("animated_still") < ch.index("gallery") < ch.index("stage") < ch.index("stylized")
    override = conveyor.chain({"conveyor_rungs": ["stock", "gallery", "stage"]}, {"look": "made", **gal})
    assert override.index("animated_still") < override.index("gallery")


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
    monkeypatch.setattr(conveyor, "RUNGS", {**conveyor.RUNGS, "stock": lambda c: (None, "no stock"),
                                            "gallery": lambda c: (None, "skip")})
    conveyor.beat({"conveyor_rungs": ["stock", "animated_still", "gallery"], "frame_check_on": False}, job,
                  {"sections": [s]}, s, v2, 4.0, {}, 0, {}, print, lambda: False)
    rq2 = json.loads((job / "state.json").read_text(encoding="utf-8")).get("revisit_queue") or []
    assert any(e.get("rung") == "animated_still" and e.get("id") == "b2" for e in rq2)