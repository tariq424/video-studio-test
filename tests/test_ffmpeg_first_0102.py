"""Owner spec 2027-01-02 "FFmpeg-first rendering - remove Remotion from the critical path": stills, charts, cards, overlays,
assembly and beat replacement are FFmpeg; Remotion is off by default and never a fallback."""
import json, subprocess, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
ROOT = Path(__file__).resolve().parents[1]
W, H = 320, 180


def _pub(tmp):
    from PIL import Image
    pub = tmp / "public"; (pub / "media").mkdir(parents=True)
    Image.new("RGB", (640, 360), (40, 120, 200)).save(pub / "media" / "still.jpg")
    Image.new("RGB", (640, 360), (200, 80, 40)).save(pub / "media" / "layer.png")
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30", "-t", "2",
                    "-pix_fmt", "yuv420p", str(pub / "media" / "clip.mp4")], check=True)
    data = {"total": 12.0, "captions": False, "tag": "", "progress": False, "beats": [
        {"id": "b0", "start": 0.0, "dur": 4.0, "vo": "one nation holds half the nickel", "bgs": [
            {"from": 0, "type": "image", "src": "media/still.jpg", "fit": "cover"},
            {"from": 2.0, "type": "graphic", "g": {"kind": "headline", "text": "Half the world's nickel"}}],
         "graphics": [{"at": 0.5, "g": {"kind": "stat", "value": 44, "suffix": "%", "label": "of world reserves"}}]},
        {"id": "b1", "start": 4.0, "dur": 4.0, "vo": "a smelter boom", "bgs": [
            {"from": 0, "type": "graphic", "g": {"kind": "map", "title": "Sulawesi"}},
            {"from": 2.0, "type": "layers", "layers": ["media/layer.png"]}], "graphics": []},
        {"id": "b2", "start": 8.0, "dur": 4.0, "vo": "the clip", "bgs": [
            {"from": 0, "type": "video", "src": "media/clip.mp4", "user": True, "rate": 1.0, "loop": 1.9, "inset": {"src": "x"}}],
         "graphics": []}]}
    return pub, data


def test_remotion_is_off_by_default():
    from studio import ffroute, config
    assert ffroute.remotion_on({}) is False and config.DEFAULTS.get("remotion_enabled") is False if hasattr(config, "DEFAULTS") else True
    assert '"remotion_enabled": False' in (ROOT / "app" / "studio" / "config.py").read_text(encoding="utf-8")


def test_every_shot_becomes_something_ffmpeg_cuts(tmp_path):
    from studio import ffroute, ffassembly
    pub, data = _pub(tmp_path)
    n = ffroute.flatten(data, pub, print, (W, H))
    kinds = [bg["type"] for b in data["beats"] for bg in b["bgs"]]
    assert set(kinds) == {"video"} and n["stills"] == 4 and n["dropped_extras"] == 1   # photo + headline card + map card + layer
    assert not any(bg.get("inset") for b in data["beats"] for bg in b["bgs"])
    assert ffassembly.drawn_ranges(data, 12.0) == [] and all(k == "plain" for *_, k in ffassembly.pieces(data, 12.0))


def test_the_cut_has_every_frame_and_no_remotion(tmp_path, monkeypatch):
    from studio import ffroute, ffassembly, edit, explainer
    boom = lambda *a, **k: (_ for _ in ()).throw(AssertionError("Remotion was started"))
    monkeypatch.setattr(edit, "_render", boom); monkeypatch.setattr(explainer, "_render_chunked", boom)
    pub, data = _pub(tmp_path)
    ffassembly.size(W, H)
    try:
        ffroute.flatten(data, pub, print, (W, H))
        out = ffassembly.cut_plain(data, pub, 0, 359, tmp_path / "cut.mp4")
    finally: ffassembly.size(1920, 1080)
    fr = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries", "stream=nb_read_frames",
                         "-of", "csv=p=0", str(out)], capture_output=True, text=True).stdout.strip()
    assert int(fr) == 360
    seg = ffroute.segment(json.loads(json.dumps(_pub(tmp_path / "s")[1])), tmp_path / "s" / "public", 240, 330, tmp_path / "seg.mp4", tmp_path / "w", (W, H))
    fr2 = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries", "stream=nb_read_frames",
                          "-of", "csv=p=0", str(seg)], capture_output=True, text=True).stdout.strip()
    assert int(fr2) == 90   # exactly e - a: the editor refuses a segment one frame short


def test_overlay_panels_for_every_kind(tmp_path):
    from studio import ffroute
    from PIL import Image
    gs = [{"kind": "hook", "lines": ["Nickel", "is power"]}, {"kind": "stat", "value": 2.6, "decimals": 1, "suffix": "M tons", "label": "mined"},
          {"kind": "compare", "left": {"icon": "⛏", "head": "25M", "body": "reported"}, "right": {"icon": "📋", "head": "11M", "body": "JORC"}, "badge": "vs"},
          {"kind": "timeline", "title": "Ban", "steps": [{"when": "2014", "label": "ore export ban"}]},
          {"kind": "quote", "text": "We keep it", "who": "a minister"}, {"kind": "icons", "title": "Uses", "items": [{"icon": "🔋", "label": "batteries"}]},
          {"kind": "cta", "title": "Watch next", "line": "The full story"}]
    for g in gs:
        p = ffroute.overlay_png(g, 1080, 1920, tmp_path)
        with Image.open(p) as im: assert im.mode == "RGBA" and im.size[0] == int(1080 * 0.86) and im.getbbox()
    spans = ffroute.overlay_spans({"beats": [{"start": 10, "dur": 8, "graphics": [{"at": 1, "g": gs[1]}, {"at": 7, "g": gs[6]}]}]})
    assert spans[0][:2] == (11.0, 15.6) and spans[1][:2] == (17.0, 18.0)


def test_callers_route_through_ffmpeg_when_remotion_is_off():
    st = ROOT / "app" / "studio"
    pm = (st / "premake.py").read_text(encoding="utf-8"); ex = (st / "explainer.py").read_text(encoding="utf-8")
    sh = (st / "short.py").read_text(encoding="utf-8"); ed = (st / "edit.py").read_text(encoding="utf-8")
    sr = (st / "smoke_repair.py").read_text(encoding="utf-8")
    assert pm.count("if not ffroute.remotion_on(cfg)") == 2 and "ffroute.flatten(data, job / \"build\" / \"public\"" in ex
    assert "ffroute.flatten(sdata, job / \"short\" / \"public\"" in sh
    assert "ffroute.segment(tz, pub, a, e, raw, ed / f\"ff_{n}\"" in ed and "ffroute.segment(tz, pub, a, e, raw, ed / \"ff\"" in ed
    assert "ffroute.segment(data, edit._tl_pub(job, k)" in sr
