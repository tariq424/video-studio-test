"""Owner 2026-12-06: Grok (the media routes' signed-in grok profile) wired in as a rung - upscaled, never stretched, over a
blurred fill - and 'explainer beats must use shared ladder. all videos should.'"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from studio import grok_rung, qc_repair, roadmap, rung_walk, rungs  # noqa: E402


def _size(p):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                          "-of", "csv=p=0", str(p)], capture_output=True, text=True).stdout.strip().strip(",")
    return tuple(int(x) for x in out.split(",")[:2])


def test_grok_is_on_the_shared_ladder_before_stock_and_has_a_handler():
    assert "grok" in rungs.SHARED_RUNG_NAMES and "grok" in dict(qc_repair.RUNGS)
    walk = rung_walk.walk_names("A quiet street at night.")
    assert walk.index("grok") < walk.index("stock") and walk.index("grok") < walk.index("meta_chain")
    assert rung_walk.TAGS["grok"] == "GENERATED · GROK"


def test_explainer_chain_is_the_shared_ladder_after_its_plan(monkeypatch):
    monkeypatch.setattr(roadmap, "_legal", lambda job=None: True)   # legal sources (owner 2026-12-07): the source snapshot is left out
    assert "snapshot" not in roadmap.chain("A quiet street at night after the storm.", has_source=True)
    monkeypatch.setattr(roadmap, "_legal", lambda job=None: False)
    ch = roadmap.chain("A quiet street at night after the storm.", has_source=True)
    for n in ("flow_batch", "grok", "meta_chain", "ai_image", "chatgpt_chain", "stock", "video", "static_image", "snapshot", "card"):
        assert n in ch, n
    assert ch.index("flow_batch") < ch.index("grok") < ch.index("stock") < ch.index("static_image") < ch.index("snapshot")
    assert ch[-1] == "card" and len(ch) == len(set(ch))


def test_a_small_grok_clip_is_upscaled_onto_the_frame_not_stretched(tmp_path):
    src = tmp_path / "g.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=736x384:rate=24:duration=2",
                    "-pix_fmt", "yuv420p", str(src)], check=True)
    out = grok_rung.fit_frame(src, tmp_path / "fit.mp4")
    assert out and _size(out) == (1920, 1080)
    vert = grok_rung.fit_frame(src, tmp_path / "fit_v.mp4", W=1080, H=1920)   # a Short: the same clip over a blurred fill
    assert vert and _size(vert) == (1080, 1920)
    assert "force_original_aspect_ratio=decrease" in grok_rung._graph(True)   # fit inside: never stretched or cropped


def test_grok_off_or_capped_means_no_call(tmp_path, monkeypatch):
    called = []
    from studio import mediaroutes
    monkeypatch.setattr(mediaroutes, "available", lambda cfg, route=None: True)
    monkeypatch.setattr(mediaroutes, "run", lambda *a, **k: called.append(a[1]))
    assert grok_rung.make({"grok_rung_on": False}, tmp_path, "b", "p", tmp_path / "w", print)[2].startswith("the Grok rung is off")
    clip, still, why = grok_rung.make({"grok_clips_max": 0}, tmp_path, "b", "p", tmp_path / "w", print)
    assert called == ["r15"] and "0 Grok clips already" in why   # capped: a still only


def test_prebake_seeds_from_the_previous_picture_of_the_section_and_the_walk_only_takes_premade(tmp_path, monkeypatch):
    """Owner 2026-12-06: 'use a seed image for grok media to preserve coherency' and 'plan and create the media upfront ...
    it just plops premade into its slot at stitch time'."""
    from studio import mediaroutes
    calls = []
    def run(cfg, route, desc, aspect, out, log, image=None, timeout=None):
        calls.append((route, Path(image).name if image else None))
        src = ["-f", "lavfi", "-i", "testsrc=size=736x384:rate=24:duration=1"]
        subprocess.run(["ffmpeg", "-v", "error", "-y", *src, *(["-frames:v", "1"] if str(out).endswith(".jpg") else
                        ["-pix_fmt", "yuv420p"]), str(out)], check=True)
        return {"output": out}
    monkeypatch.setattr(mediaroutes, "available", lambda cfg, route=None: True)
    monkeypatch.setattr(mediaroutes, "run", run)
    monkeypatch.setattr(grok_rung, "upscale", lambda *a, **k: None)   # Lanczos here; Real-ESRGAN is tested on the GPU box
    bible_pic = tmp_path / "harbour.jpg"; run({}, "x", "", "", bible_pic, None); calls.clear()
    items = [{"id": "a", "prompt": "p a", "section": 0, "work": tmp_path / "a"},
             {"id": "b", "prompt": "p b", "section": 0, "work": tmp_path / "b"},                    # seeded by a's picture
             {"id": "c", "prompt": "p c", "section": 1, "work": tmp_path / "c", "seed": str(bible_pic)}]   # its bible place
    got = grok_rung.prebake({"grok_clips_max": 12}, tmp_path, items, lambda *_: None)
    assert all(got[k][0] for k in "abc")
    assert calls[0] == ("r16", None)                                   # a: text-to-video, its first frame kept as the ref
    assert calls[1] == ("r15", "grok_ref.jpg") and calls[2] == ("r16", "grok_ref.jpg")   # b: new shot of a's subject, animated
    assert calls[3] == ("r15", "harbour.jpg")                           # c: seeded by its Asset Bible place
    assert json.loads((tmp_path / "build" / "grok_plan.json").read_text())["b"]["seed"].endswith("grok_ref.jpg")
    calls.clear()
    clip, _, why = grok_rung.make({}, tmp_path, "b", "", tmp_path / "b", print, premade_only=True)
    assert clip and calls == [] and "premade" in why
    assert grok_rung.make({}, tmp_path, "z", "", tmp_path / "z", print, premade_only=True)[2].startswith("no premade Grok media for this beat - ")


def test_upscale_skips_when_already_big_enough_or_no_esrgan(tmp_path):
    big = tmp_path / "big.jpg"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=1920x1080:rate=1:duration=1",
                    "-frames:v", "1", str(big)], check=True)
    assert grok_rung.upscale({}, big, tmp_path, print) is None
    assert grok_rung.upscale({"grok_esrgan_on": False}, tmp_path / "missing.jpg", tmp_path, print) is None


def test_shorts_prebake_grok_into_the_folder_the_walk_reads():
    # owner 2026-12-06: "also prebake grok media for shorts"
    src = (ROOT / "app" / "studio" / "director.py").read_text(encoding="utf-8")
    body = src[src.index("def short_fallback("):src.index("def _long_assets_of(")]
    pre, walk = body.index("grok_rung.prebake("), body.index("rung_walk.climb(")
    assert pre < walk and 'plan_file="grok_plan_short.json"' in body
    assert 'sd / "director" / b / "grok"' in body   # == rung_walk._repair_ctx work (short/director/<beat>) / "grok"


def test_esrgan_budget_sends_later_clips_to_lanczos(tmp_path, monkeypatch):
    clip = tmp_path / "c.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=736x384:rate=24:duration=1",
                    "-pix_fmt", "yuv420p", str(clip)], check=True)
    monkeypatch.setattr(grok_rung, "ESRGAN", clip)   # "installed"
    grok_rung._SPENT["jobX"] = 9999
    said = []
    assert grok_rung.upscale({"grok_esrgan_budget_s": 600}, clip, tmp_path, said.append, job="jobX") is None
    assert "budget" in said[0]


def test_a_grok_clip_made_before_the_walk_is_tried_first_on_the_explainer(tmp_path):
    """2026-12-10 explainer: Grok's prebake spent ~8 min on clips for s3_4 / s5_0, then the Asset Bible still above Grok fired
    and both clips were thrown away. A beat with its own premade Grok clip tries Grok first."""
    w = tmp_path / "grok"; w.mkdir()
    assert not grok_rung.has_clip(w)
    (w / "grok_fit.mp4").write_bytes(b"0" * 20000)
    assert grok_rung.has_clip(w)
    (w / "grok_fit.jpg").write_bytes(b"0" * 9000)
    assert grok_rung.has_clip(w)
    (tmp_path / "s").mkdir(); (tmp_path / "s" / "grok_fit.jpg").write_bytes(b"0" * 9000)
    assert not grok_rung.has_clip(tmp_path / "s")   # a premade still keeps its place in the ladder
    src = (ROOT / "app" / "studio" / "director.py").read_text(encoding="utf-8")
    body = src[src.index("def beat2("):]
    order = body.index("walk = media_plan.order(")
    first = body.index('walk = ["grok"] + [n for n in walk if n != "grok"]')
    climb = body.index("rung_walk.climb(", order)
    assert order < first < climb and 'grok_rung.has_clip(Path(ctx["work"]) / "grok")' in body
