"""owner 2026-12-05 review of the AI-reckoning job: Short clipped and zoomed, charts dropped, judder in source clips and
between beats, raw dicts in the review panel. Each fix is pinned here, and the beat smoke catalog must keep catching them."""
import json, subprocess, sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from studio import beat_smoke, charts, source_visuals  # noqa: E402

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _pre_legal(monkeypatch):
    """These pin the pre-2026-12-07 behaviour of other modules; the legal gate (test_legal_gate.py) is tested on its own."""
    from studio import legal_gate
    monkeypatch.setattr(legal_gate, "enforce", lambda *a, **k: 0.0)
    monkeypatch.setattr(legal_gate, "manifest", lambda *a, **k: {})



def _tl(bg, tall=True, dur=6.0):
    d = {"audio": "voice.wav", "total": dur, "tag": "", "beats": [{"id": "b1", "start": 0.0, "dur": dur, "words": [], "bgs": [bg],
                                                                    "graphics": [], "icons": []}]}
    if not tall: d.update(w=1920, h=1080)
    return d


def test_guard_shows_a_wide_source_clip_whole_in_a_short(tmp_path):
    d = _tl({"type": "video", "src": "vid/a.mp4", "from": 0.0, "tag": "SOURCE · Some Channel"})
    with patch.object(beat_smoke, "_probe", return_value=(1280.0, 720.0, 6.0)):
        done = beat_smoke.guard(d, tmp_path, log=lambda m: None)
    assert d["beats"][0]["bgs"][0]["fit"] == "frame"
    assert ("b1", "short-crop") in [(b, c) for b, c, _ in done]


def test_guard_leaves_the_explainer_and_framer_crops_alone(tmp_path):
    wide = _tl({"type": "video", "src": "vid/a.mp4", "from": 0.0, "tag": "SOURCE · X"}, tall=False)
    framed = _tl({"type": "video", "src": "vid/a.mp4", "from": 0.0, "tag": "SOURCE · X", "pos": 0.4})
    with patch.object(beat_smoke, "_probe", return_value=(1280.0, 720.0, 6.0)):
        beat_smoke.guard(wide, tmp_path, log=lambda m: None); beat_smoke.guard(framed, tmp_path, log=lambda m: None)
    assert "fit" not in wide["beats"][0]["bgs"][0] and "fit" not in framed["beats"][0]["bgs"][0]


def test_guard_never_plays_a_clip_slowed_and_drops_zoom_on_whole_clips(tmp_path):
    d = _tl({"type": "video", "src": "vid/s.mp4", "from": 0.0, "rate": 0.6, "fit": "portal", "punch": {"s": 1.3}}, tall=False, dur=10.0)
    with patch.object(beat_smoke, "_probe", return_value=(1920.0, 1080.0, 6.0)):
        done = beat_smoke.guard(d, tmp_path, log=lambda m: None)
    bg = d["beats"][0]["bgs"][0]
    assert bg["rate"] == 1.0 and abs(bg["freezeAt"] - 5.88) < 0.01 and "punch" not in bg
    assert {c for _, c, _ in done} == {"slow-motion", "punch-on-whole"}


def test_stutter_metric_tells_repeated_frames_from_smooth_motion():
    smooth = [1.0] * 120
    dup = [0.0 if i % 5 == 4 else 1.25 for i in range(120)]        # 24 fps on a 30 fps timeline: every 5th frame repeats
    slow = [0.0 if i % 5 in (1, 3) else 1.6 for i in range(120)]    # rate 0.6
    assert beat_smoke.stutter(smooth) < 0.05
    assert beat_smoke.stutter(dup) >= 0.15 and beat_smoke.stutter(slow) >= 0.3


def test_scan_flags_a_flash_and_a_black_hole_but_not_a_dark_scene():
    bg = {"type": "image", "src": "x.jpg", "from": 0.0}
    diffs = [0.5] * 60 + [60.0] + [0.5] * 8 + [60.0] + [0.5] * 60     # a 0.3 s picture between two hard cuts
    lumas = [100.0] * 130
    assert [c for c, _ in beat_smoke.measure(diffs, lumas, 0, 130, bg)] == ["flash"]
    lumas = [100.0] * 40 + [2.0] * 20 + [100.0] * 70
    assert "black-hole" in [c for c, _ in beat_smoke.measure([0.5] * 130, lumas, 0, 130, bg)]


def test_every_catalog_entry_says_where_it_came_from():
    for cid, (why, what) in beat_smoke.CATALOG.items():
        assert "2026-" in why and what, cid


def test_chart_keeps_the_numbers_the_narration_says():
    vo = ("At one point, the S&P 500 corrected twelve percent, semiconductors dropped forty percent, and some of the new "
          "cloud companies fell seventy percent.")
    spec = {"kind": "bar", "title": "The Sell-Off", "labels": ["S&P 500", "Semis", "Neoclouds", "Banks"], "values": [-12, -40, -70, -9],
            "unit": "%", "note": "Illustrative of cited drawdowns"}
    assert charts.weak(spec).startswith("its numbers are made up")
    kept = charts.salvage(spec, vo)
    assert kept["labels"] == ["S&P 500", "Semis", "Neoclouds"] and kept["values"] == [-12, -40, -70] and "note" not in kept
    assert charts.weak(kept) == ""
    invented = {"kind": "line", "title": "FCF", "x": [2023, 2025], "y": [40, -10], "note": "Illustrative"}
    assert charts.salvage(invented, vo) is None


def test_24fps_source_is_blended_up_to_30_not_repeated(tmp_path):
    clip = tmp_path / "c24.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=24", "-t", "1", "-pix_fmt", "yuv420p", str(clip)], check=True)
    assert source_visuals.to30(clip) == "framerate=fps=30"
    c30 = tmp_path / "c30.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=30", "-t", "1", "-pix_fmt", "yuv420p", str(c30)], check=True)
    assert source_visuals.to30(c30) == "fps=30"


def test_beats_dissolve_into_each_other():
    t = (ROOT / "remotion" / "src" / "Teaser.tsx").read_text(encoding="utf-8")
    assert "SeamIn" in t and "SEAM_DISSOLVE_S = 0.9" in t and "OVERLAP_S = 1.0" in t and "const seam = x.start > 0;" in t   # 2027-01-01: supplied clips dissolve too
    e = (ROOT / "app" / "studio" / "edit.py").read_text(encoding="utf-8")
    assert '        if st > 0:   # every shot change' in e   # a splice re-renders the seam after it (supplied clips too)


def test_explainer_clips_play_at_real_speed():
    s = (ROOT / "app" / "studio" / "explainer.py").read_text(encoding="utf-8")
    assert "rate = max(0.6, min(1.0" not in s and "extend_excerpt(job, src, slot, log)" in s


def test_studio_temp_never_on_the_system_drive():
    s = (ROOT / "app" / "server.py").read_text(encoding="utf-8")
    assert 'Path(r"G:\\studio_tmp")' in s and "startswith(sysdrive)" in s


def test_review_panel_reads_a_result_record():
    s = (ROOT / "app" / "static" / "ladder.js").read_text(encoding="utf-8")
    assert "typeof sl.used === 'object'" in s and "'reason':" in s


def test_a_clip_ending_inside_the_overlap_holds_its_last_frame(tmp_path):
    # 2026-12-05: a 6.33 s clip in a 6.16 s slot played past its end under the next shot and the render stalled
    d = _tl({"type": "video", "src": "vid/c.mp4", "from": 0.0, "rate": 0.969}, tall=False, dur=6.16)
    with patch.object(beat_smoke, "_probe", return_value=(1920.0, 1080.0, 6.33)):
        beat_smoke.guard(d, tmp_path, log=lambda m: None)
    bg = d["beats"][0]["bgs"][0]
    assert bg["rate"] == 1.0 and abs(bg["freezeAt"] - 6.21) < 0.01   # 6.33 s clip, 6.16 s slot + 1.0 s overlap


def test_any_clip_that_would_run_out_under_the_next_shot_holds(tmp_path):
    d = _tl({"type": "video", "src": "vid/g.mp4", "from": 0.0, "rate": 1.0}, tall=False, dur=6.0)
    with patch.object(beat_smoke, "_probe", return_value=(1920.0, 1080.0, 6.9)):
        done = beat_smoke.guard(d, tmp_path, log=lambda m: None)
    assert abs(d["beats"][0]["bgs"][0]["freezeAt"] - 6.78) < 0.01 and [c for _, c, _ in done] == ["overrun"]


def test_a_remade_file_replaces_its_stale_public_copy(tmp_path):
    from studio import edit
    sd, pub = tmp_path / "job", tmp_path / "pub"; (sd / "motion").mkdir(parents=True)
    f = sd / "motion" / "s2_7_shaded.mp4"; f.write_bytes(b"old scene")
    edit.to_bg(sd, {"type": "video", "src": "motion/s2_7_shaded.mp4"}, {}, 0.0, dest=pub)
    f.write_bytes(b"the scene drawn again, longer")
    bg = edit.to_bg(sd, {"type": "video", "src": "motion/s2_7_shaded.mp4"}, {}, 0.0, dest=pub)
    assert (pub / bg["src"]).read_bytes() == b"the scene drawn again, longer"


def test_negative_bars_are_drawn_not_an_empty_axis(tmp_path):
    """2026-12-05 s2_1 'The Sell-Off': all-negative drawdowns gave a 0..1 axis with no bars."""
    from PIL import Image
    out = tmp_path / "c.png"
    charts.render({"kind": "bar", "title": "The Sell-Off", "labels": ["S&P 500", "Semis", "Neoclouds", "Hyperscalers"],
                   "values": [-12, -40, -70, -40], "unit": "%"}, out)
    im = Image.open(out).convert("RGB"); w, h = im.size
    px = im.crop((int(w * 0.08), int(h * 0.28), int(w * 0.94), int(h * 0.86))).getdata()
    colored = sum(1 for r, g, b in px if max(r, g, b) - min(r, g, b) > 80)   # bar fill (palette colours), not grey grid/text
    assert colored > 0.05 * len(px)
    assert "chart-negative" in beat_smoke.CATALOG


def test_cards_over_a_whole_frame_source_clip_move_above_it(tmp_path):
    """2026-12-05 Short 0:45 / 2:51: compare and icon cards sat on the source clip's own caption panel."""
    data = {"width": 1080, "height": 1920, "beats": [{"id": "b3", "dur": 10.0, "words": [],
            "bgs": [{"type": "video", "src": "x.mp4", "tag": "SOURCE", "fit": "frame", "from": 0.0, "freezeAt": 9.0},
                    {"type": "image", "src": "y.png", "from": 6.0}],
            "graphics": [{"at": 0.3, "g": {"kind": "compare"}}, {"at": 6.5, "g": {"kind": "stat"}}],
            "icons": [{"at": 1.0, "dur": 1.5, "e": "x"}, {"at": 7.0, "dur": 1.0, "e": "y"}]}]}
    done = beat_smoke.guard(data, tmp_path, log=lambda m: None)
    b = data["beats"][0]
    assert [bool(g.get("top")) for g in b["graphics"]] == [True, False]   # owner: "move them above it"
    assert [bool(i.get("top")) for i in b["icons"]] == [True, False]
    assert any(c == "card-over-source" for _, c, _ in done)


def test_empty_beat_is_filled_and_scanned(tmp_path, monkeypatch):
    """2026-12-10 Joe Kent Short b9: 0 s of evidence left, then its fills taken out as face cutaways -> 18 s, no picture."""
    from studio import legal_gate, short_variety
    pub = tmp_path / "short" / "public"; (pub / "img").mkdir(parents=True)
    (pub / "img" / "a.jpg").write_bytes(b"x")
    item = {"root": str(pub), "src": "img/a.jpg", "kind": "flow", "type": "image", "tag": "GENERATED", "words": {"wife"}, "beat": None}
    monkeypatch.setattr(short_variety, "_pool", lambda job, pub: [dict(item)])
    monkeypatch.setattr(legal_gate, "_extra_pool", lambda data, job, pub: [])
    monkeypatch.setattr(legal_gate, "_atlas", lambda cfg, pub, log: None)
    data = {"beats": [{"id": "b9", "start": 0, "dur": 18.2, "bgs": []}, {"id": "end", "dur": 2, "bgs": []}]}
    done = []
    assert legal_gate.fill_empty(data, pub, tmp_path, {}, lambda m: None, done) == 1
    bgs = data["beats"][0]["bgs"]
    assert len(bgs) == 4 and bgs[0]["from"] == 0.0 and all(bg["src"] == "img/a.jpg" for bg in bgs)
    assert done[0][1] == "empty-beat" and "empty-beat" in beat_smoke.CATALOG
    assert data["beats"][1]["bgs"] == []   # the end card is not a picture beat


def test_leading_gap_in_a_beat_is_filled(tmp_path, monkeypatch):
    """2026-12-10 $40 Trillion Short 1:12-1:36: the face rule took out b5's first pictures; a later one stayed at 23.4 s."""
    from studio import legal_gate, short_variety
    pub = tmp_path / "short" / "public"; (pub / "img").mkdir(parents=True)
    (pub / "img" / "a.jpg").write_bytes(b"x")
    item = {"root": str(pub), "src": "img/a.jpg", "kind": "flow", "type": "image", "tag": "GENERATED", "words": {"gold"}, "beat": None}
    monkeypatch.setattr(short_variety, "_pool", lambda job, pub: [dict(item)])
    monkeypatch.setattr(legal_gate, "_extra_pool", lambda data, job, pub: [])
    monkeypatch.setattr(legal_gate, "_atlas", lambda cfg, pub, log: None)
    keep = {"type": "video", "src": "media/fb/x.mp4", "from": 23.4, "cut": True}
    data = {"beats": [{"id": "b5", "start": 72.5, "dur": 37.4, "bgs": [dict(keep)]}]}
    done = []
    assert legal_gate.fill_empty(data, pub, tmp_path, {}, lambda m: None, done) == 1
    bgs = data["beats"][0]["bgs"]
    assert bgs[0]["from"] == 0.0 and bgs[-1]["src"] == "media/fb/x.mp4" and bgs[-1]["from"] == 23.4
    assert all(bgs[i]["from"] < bgs[i + 1]["from"] for i in range(len(bgs) - 1))
    assert max(bgs[i + 1]["from"] - bgs[i]["from"] for i in range(len(bgs) - 1)) <= legal_gate.FILL_MAX + 0.01
    # a beat that already starts with a picture is left alone
    assert legal_gate.fill_empty(data, pub, tmp_path, {}, lambda m: None, []) == 0


def test_dark_stretch_flags_an_empty_frame_not_a_chart(tmp_path):
    """2026-12-10 $40 Trillion Short: 22.5 s of dark backdrop passed every check; dark charts must still pass."""
    import subprocess
    from studio import media, open_fill
    empty, chart = tmp_path / "empty.mp4", tmp_path / "chart.mp4"
    subprocess.run([media._bin("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "color=c=0x0b0e14:s=540x960:d=5:r=30",
                    "-pix_fmt", "yuv420p", str(empty)], check=True)
    subprocess.run([media._bin("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "color=c=0x0b0e14:s=540x960:d=5:r=30", "-vf",
                    "drawgrid=w=40:h=40:t=2:c=white@0.9", "-pix_fmt", "yuv420p", str(chart)], check=True)
    assert beat_smoke.dark_stretch(empty, lambda m: None)
    assert beat_smoke.dark_stretch(chart, lambda m: None) == []
    assert "dark-stretch" in beat_smoke.CATALOG
    from PIL import Image
    assert open_fill.blank(Image.new("RGB", (1000, 800))) and not open_fill.blank(Image.effect_noise((1000, 800), 60))


def test_face_rule_never_empties_a_slot(tmp_path, monkeypatch):
    """2026-12-10 owner: 'make sure the background picture never gets deleted by the face rule again' ($40 Trillion b5)."""
    from studio import legal_gate, short_variety
    b = {"id": "b5", "start": 72.5, "dur": 37.4, "bgs": [
        {"type": "image", "src": "media/xa/flow_b5.jpg", "from": 0.0},
        {"type": "image", "src": "media/xa/flow_b6.jpg", "from": 9.0, "cut": True},
        {"type": "video", "src": "media/fb/x.mp4", "from": 23.4, "cut": True}]}
    assert short_variety._uncut(b) == 2
    assert [bg["type"] for bg in b["bgs"]] == ["hole", "video"] and b["bgs"][0]["from"] == 0.0
    pub = tmp_path / "short" / "public"; (pub / "img").mkdir(parents=True); (pub / "img" / "a.jpg").write_bytes(b"x")
    item = {"root": str(pub), "src": "img/a.jpg", "kind": "flow", "type": "image", "tag": "GENERATED", "words": set(), "beat": None}
    monkeypatch.setattr(short_variety, "_pool", lambda job, pub: [dict(item)])
    monkeypatch.setattr(legal_gate, "_extra_pool", lambda data, job, pub: [])
    monkeypatch.setattr(legal_gate, "_atlas", lambda cfg, pub, log: None)
    done = []
    assert legal_gate.fill_empty({"beats": [b]}, pub, tmp_path, {}, lambda m: None, done) == 1
    bgs = b["bgs"]
    assert not any(bg.get("type") == "hole" for bg in bgs) and bgs[0]["from"] == 0.0 and bgs[-1]["src"] == "media/fb/x.mp4"
    assert max(bgs[i + 1]["from"] - bgs[i]["from"] for i in range(len(bgs) - 1)) <= legal_gate.FILL_MAX + 0.01


def test_captions_changing_on_a_still_are_not_stutter_but_real_repeats_are(tmp_path):
    """2026-12-11: karaoke captions changing on a still camera move read as 28-60% stutter and as flashes; the scan now
    ignores the caption band. 24 fps footage padded to 30 (every 5th frame repeated) is still caught."""
    from app.studio import beat_smoke as bs, media
    cap = tmp_path / "cap.mp4"
    media.ff("-f", "lavfi", "-i", "color=c=0x406080:s=1920x1080:r=30", "-t", 4,
             "-vf", "drawbox=x=400:y=950:w=800:h=80:c=white@1:t=fill:enable='lt(mod(n,9),3)'",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", cap)
    d, _ = bs._frames(cap)
    assert bs.stutter(d[30:]) == 0.0
    assert not [p for p in bs.measure(d, [100.0] * len(d), 0, len(d), {"type": "video"}) if p[0] in ("flash", "stutter")]
    rep = tmp_path / "rep.mp4"
    media.ff("-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=24", "-t", 4, "-vf", "fps=30",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", rep)
    d, _ = bs._frames(rep)
    assert bs.stutter(d[30:]) >= 0.10
