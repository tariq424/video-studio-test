"""Plan items 16-20: FFmpeg cuts the plain stretches, Remotion only draws what must be drawn, captions burned as .ass."""
import json
from app.studio import ffassembly as fa, media


def _tl(tmp_path):
    pub = tmp_path / "build" / "public"; (pub / "media").mkdir(parents=True)
    for n in ("a", "b", "c"):
        media.ff("-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30", "-t", 12, "-c:v", "libx264", "-pix_fmt", "yuv420p", pub / "media" / f"{n}.mp4")
    beats = [{"id": "b1", "start": 0.0, "dur": 20.0, "words": [["Hello", 0.5, 0.9], ["world.", 1.0, 1.5]], "graphics": [], "icons": [],
              "bgs": [{"type": "video", "src": "media/a.mp4", "from": 0, "rate": 1.0},
                      {"type": "video", "src": "media/b.mp4", "from": 8.0, "rate": 0.85, "cut": True}]},
             {"id": "b2", "start": 20.0, "dur": 12.0, "words": [], "icons": [],
              "graphics": [{"at": 1.0, "g": {"kind": "hook", "lines": ["A card"]}}],
              "bgs": [{"type": "video", "src": "media/c.mp4", "from": 0, "rate": 1.0, "freezeAt": 9.0}]}]
    return pub, {"audio": "voice.wav", "total": 32.0, "beats": beats, "w": 1920, "h": 1080, "seams": "varied"}


def test_pieces_cover_the_video_and_split_drawn_from_plain(tmp_path):
    _, d = _tl(tmp_path)
    ps = fa.pieces(d, 32.0)
    assert ps[0][0] == 0 and ps[-1][1] == 32 * 30 - 1
    assert all(ps[i][1] + 1 == ps[i + 1][0] for i in range(len(ps) - 1))
    assert {k for _, _, k in ps} == {"plain", "drawn"}
    drawn = [(a, b) for a, b, k in ps if k == "drawn"]
    assert any(a <= 21 * 30 <= b for a, b in drawn)          # the card's stretch is drawn


def test_plain_cut_has_the_exact_frames(tmp_path):
    pub, d = _tl(tmp_path)
    out = tmp_path / "p.mp4"
    fa.cut_plain(d, pub, 0, 15 * 30 - 1, out)
    assert abs(media.dur(out) - 15.0) < 0.05


def test_captions_ass_highlights_words(tmp_path):
    _, d = _tl(tmp_path)
    n = fa.captions_ass(d, tmp_path / "c.ass")
    txt = (tmp_path / "c.ass").read_text(encoding="utf-8")
    assert n >= 3 and "Hello" in txt and fa.GOLD[4:10] in txt


def test_assemble_survives_remotion_failing(tmp_path):
    pub, d = _tl(tmp_path)
    media.ff("-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", 32, pub / "voice.wav")
    def boom(ranges): raise RuntimeError("remotion down")
    j = fa.assemble(tmp_path, d, pub / "teaser.json", 32.0, boom, lambda *a: None)
    assert abs(media.dur(j) - 32.0) < 0.5


def test_join_keeps_every_frame_across_mixed_timebases(tmp_path):
    """2026-12-10: Remotion (1/90000, yuvj420p) + FFmpeg (1/15360) pieces lost frames in the concat demuxer."""
    import subprocess
    from studio import ffassembly, media, beat_smoke
    a, b = tmp_path / "a.mp4", tmp_path / "b.mp4"
    subprocess.run([media._bin("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "testsrc=s=320x180:r=30", "-frames:v", "45",
                    "-video_track_timescale", "15360", "-pix_fmt", "yuv420p", str(a)], check=True)
    subprocess.run([media._bin("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30", "-frames:v", "60",
                    "-video_track_timescale", "90000", "-pix_fmt", "yuvj420p", str(b)], check=True)
    pub = tmp_path / "pub"; pub.mkdir()
    subprocess.run([media._bin("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "sine=f=220:d=3.5", str(pub / "voice.wav")], check=True)
    k = 2; ins = []
    for f in (a, b): ins += ["-i", str(f)]
    flt = ";".join(f"[{i}:v]settb=1/30,setpts=N/(30*TB),format=yuv420p,setsar=1[p{i}]" for i in range(k)) + ";[p0][p1]concat=n=2:v=1:a=0[v]"
    out = tmp_path / "j.mp4"
    subprocess.run([media._bin("ffmpeg"), "-v", "error", *ins, "-i", str(pub / "voice.wav"), "-filter_complex", flt, "-map", "[v]",
                    "-map", "2:a", "-c:v", "libx264", "-c:a", "aac", "-t", "3.5", str(out)], check=True)
    assert abs(ffassembly.video_secs(out) - 3.5) < 0.05
    assert beat_smoke.av_drift(out, print) == 0.0
    assert "av-drift" in beat_smoke.CATALOG and "head-cut" in beat_smoke.CATALOG


def test_portal_and_held_shots_cut_frame_exact_with_rising_timestamps(tmp_path):
    """2026-12-11 explainer: every plain piece failed on the studio's FFmpeg 7.1 (xfade 'rate 1/0' after a portal shot's
    split/overlay, then backwards timestamps and extra frames) and Remotion drew all 19 min (178 min). Each shot is pinned to
    30 fps and the pieces are cut by FFmpeg 8+ when the PC has it."""
    import subprocess
    pub, d = _tl(tmp_path)
    b1 = d["beats"][0]["bgs"]
    b1[0].update({"fit": "portal", "aspect": 0.5625, "freezeAt": 4.0})
    b1.append({"type": "video", "src": "media/c.mp4", "from": 14.0, "rate": 1.0, "freezeAt": 3.0})
    out = tmp_path / "p2.mp4"
    fa.cut_plain(d, pub, 0, 19 * 30 - 1, out)
    pts = subprocess.run([media._bin("ffprobe"), "-v", "error", "-select_streams", "v", "-show_entries", "packet=dts",
                          "-of", "csv=p=0", str(out)], capture_output=True, text=True).stdout.split()
    assert len(pts) == 19 * 30
    dts = [int(x) for x in pts if x.lstrip("-").isdigit()]
    assert all(a < b for a, b in zip(dts, dts[1:]))


def test_cutter_prefers_ffmpeg_8(monkeypatch):
    fa._CUTTER.clear()
    exe = fa.cutter(lambda *_: None)
    if exe: assert fa._version(exe) >= (8, 0)
    fa._CUTTER.clear()


def _drawn_stub(tmp_path, calls):
    """A stand-in for the plan stage's Remotion piece renderer: a red clip per range."""
    def render(ranges):
        calls.append(list(ranges)); out = {}
        for a, b in ranges:
            f = tmp_path / f"r_{a}_{b}.mp4"
            media.ff("-f", "lavfi", "-i", f"color=c=red:s={fa.W}x{fa.H}:r=30", "-frames:v", b - a + 1, "-pix_fmt", "yuv420p", f)
            out[(a, b)] = f
        return out
    return render


def test_cards_are_drawn_in_the_plan_and_assembly_only_glues(tmp_path):
    """owner 2026-12-11: 'Do not let Remotion touch the timeline during Assembly. FFmpeg should just be gluing pre-made clips.'"""
    pub, d = _tl(tmp_path)
    media.ff("-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", 32, pub / "voice.wav")
    calls = []; pre = tmp_path / "build" / "_predrawn"
    fa.size(1920, 1080)
    got = fa.predraw(d, 32.0, _drawn_stub(tmp_path, calls), pre, lambda *a: None)
    assert got and len(calls) == 1 and set(got) == set(fa.drawn_pieces(d, 32.0))
    fa.predraw(d, 32.0, _drawn_stub(tmp_path, calls), pre, lambda *a: None)
    assert len(calls) == 1                                            # kept: a second plan pass draws nothing
    lines = []
    j = fa.assemble(tmp_path, d, pub / "teaser.json", 32.0, fa.from_plan(d, pre, lines.append), lines.append, frame=(1920, 1080))
    assert abs(media.dur(j) - 32.0) < 0.5
    assert any("taken from the plan stage" in l for l in lines)
    (a, b), = [ab for ab in got][:1]
    import cv2
    cap = cv2.VideoCapture(str(j)); cap.set(cv2.CAP_PROP_POS_FRAMES, (a + b) // 2); ok, fr = cap.read(); cap.release()
    assert ok and fr[300, 960][2] > 180 and fr[300, 960][1] < 80   # the pre-drawn (red) piece is in the video


def test_a_changed_slice_is_not_taken_and_ffmpeg_cuts_its_pictures(tmp_path):
    pub, d = _tl(tmp_path)
    media.ff("-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", 32, pub / "voice.wav")
    pre = tmp_path / "pre"; fa.size(1920, 1080)
    fa.predraw(d, 32.0, _drawn_stub(tmp_path, []), pre, lambda *a: None)
    d2 = json.loads(json.dumps(d)); d2["beats"][1]["graphics"][0]["g"]["lines"] = ["Another card"]
    lines = []
    j = fa.assemble(tmp_path, d2, pub / "teaser.json", 32.0, fa.from_plan(d2, pre, lines.append), lines.append, frame=(1920, 1080))
    assert abs(media.dur(j) - 32.0) < 0.5 and any("not pre-drawn in the plan" in l for l in lines)


def test_the_join_draws_the_top_label_and_the_progress_bar(tmp_path):
    """Teaser.tsx Tag + Progress were on Remotion frames only: FFmpeg pieces had neither."""
    import cv2
    pub, d = _tl(tmp_path)
    media.ff("-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", 32, pub / "voice.wav")
    d = dict(d, tag="THE SHOW · CONDENSED"); d.pop("progress", None)
    j = fa.assemble(tmp_path, d, pub / "teaser.json", 32.0, lambda r: {}, lambda *a: None, frame=(1920, 1080))
    cap = cv2.VideoCapture(str(j)); frames = {}
    for n in (30, 900):
        cap.set(cv2.CAP_PROP_POS_FRAMES, n); ok, fr = cap.read(); frames[n] = fr
    cap.release()
    gold = lambda fr, x: fr[4, x][2] > 200 and fr[4, x][1] > 150 and fr[4, x][0] < 120
    assert gold(frames[900], 1600) and not gold(frames[30], 1600)   # the bar grows with the video
    assert list((tmp_path / "build" / "_assembly").glob("tag_*.png"))


def _25fps_moving(p):
    media.ff("-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25", "-t", 8, "-c:v", "libx264", "-pix_fmt", "yuv420p", p)


def test_a_25fps_clip_at_full_speed_is_blended_not_padded(tmp_path):
    """2026-12-11 Short b3: Koda's 25 fps stock clip at rate 1 came out with every 5th frame repeated (12% stutter)."""
    from app.studio import beat_smoke as bs
    pub = tmp_path / "pub"; (pub / "media").mkdir(parents=True)
    _25fps_moving(pub / "media" / "s.mp4")
    d = {"audio": "v.wav", "total": 6.0, "w": 1920, "h": 1080,
         "beats": [{"id": "b1", "start": 0.0, "dur": 6.0, "words": [], "graphics": [], "icons": [],
                    "bgs": [{"type": "video", "src": "media/s.mp4", "from": 0, "rate": 1.0}]}]}
    out = tmp_path / "o.mp4"
    fa.cut_plain(d, pub, 0, 6 * 30 - 1, out)
    g, _ = bs._frames(out)
    assert bs.stutter(g) < 0.03


def test_a_25fps_stock_clip_is_fitted_without_repeated_frames(tmp_path):
    from app.studio import grok_rung, beat_smoke as bs
    src = tmp_path / "s.mp4"; _25fps_moving(src)
    out = grok_rung.fit_frame(src, tmp_path / "fit.mp4", W=1080, H=1920)
    g, _ = bs._frames(out)
    assert bs.stutter(g) < 0.03


def _emoji_box(tmp_path, w, h, top=None):
    """The emoji's visible box in an FFmpeg cut of a black w x h frame (the icon on screen 0-3 s, measured at 2 s)."""
    import numpy as np, subprocess
    pub = tmp_path / f"pub{w}{top}"; (pub / "media").mkdir(parents=True)
    media.ff("-f", "lavfi", "-i", "color=c=black:size=640x360:rate=30", "-t", 4, "-c:v", "libx264", "-pix_fmt", "yuv420p", pub / "media" / "k.mp4")
    ic = {"at": 0.0, "dur": 3.0, "e": "\U0001F3C6"}
    if top: ic["top"] = True
    d = {"audio": "v.wav", "total": 3.0, "w": w, "h": h,
         "beats": [{"id": "b1", "start": 0.0, "dur": 3.0, "words": [], "graphics": [], "icons": [ic],
                    "bgs": [{"type": "video", "src": "media/k.mp4", "from": 0, "rate": 1.0}]}]}
    fa.size(w, h)
    try:
        out = tmp_path / f"e{w}{top}.mp4"; fa.cut_plain(d, pub, 0, 89, out)
    finally:
        fa.size(1920, 1080)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-vf", "select=eq(n\\,60),format=gray", "-frames:v", "1",
                          "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    g = np.frombuffer(raw, np.uint8).reshape(h, w)
    ys, xs = np.nonzero(g > 60)
    return xs.min(), xs.max(), ys.min(), ys.max()


def test_the_emoji_sits_where_remotion_draws_it_in_a_short(tmp_path):
    """2026-12-11 He Turned Down Short: FFmpeg put every emoji at the wide video's spot (y H-300, 60 px in): 311 px below and 18 px
    left of Remotion's (Teaser.tsx: right 36, top 1290, 84 px), so it jumped where a drawn piece met a cut one. Remotion's box on
    that Short's frame 200: x 935-1037, y 1310-1416."""
    x0, x1, y0, y1 = _emoji_box(tmp_path, 1080, 1920)
    assert 1290 <= y0 <= 1335 and y1 <= 1420, (y0, y1)
    assert 1080 - x1 <= 60, x1
    x0, x1, y0, y1 = _emoji_box(tmp_path, 1080, 1920, top=True)   # lifted above a whole-frame source clip (LIFT_ICON_Y 470)
    assert 470 <= y0 <= 515, y0


def test_the_emoji_in_a_wide_video_sits_in_the_bottom_band(tmp_path):
    # Grok 12-16 (job 141425: the camera emoji at y 835, over the picture): the bottom band, H - ICON_BAND_16x9 (170)
    x0, x1, y0, y1 = _emoji_box(tmp_path, 1920, 1080)
    assert 910 <= y0 <= 955 and y1 < 1080 and 1920 - x1 >= 60, (y0, y1, x1)


def test_a_stills_prerendered_camera_move_is_cut_not_drawn():
    """Job 20261212_222706: 22 camera-move MP4s kept the still's fit="still" and dragged 626 s of the explainer into Remotion
    (1 h 41 min). Background.tsx draws fit="still" only for images; the MP4 plays full frame."""
    moved = {"type": "video", "src": "media/xa/framed_s0_1_e2879bb82e.mp4", "fit": "still", "rate": 1.0, "from": 0,
             "tag": "GENERATED · CAMERA", "still": "charts/s0_1.png", "moves": ["pan-lr", "pull"], "freezeAt": 12.98}
    assert not fa.drawn_bg(moved)
    assert fa.drawn_bg({"type": "image", "src": "charts/s0_1.png", "fit": "still"})          # the still itself is still drawn
    d = {"total": 40.0, "beats": [{"id": "b1", "start": 0.0, "dur": 40.0, "graphics": [], "icons": [],
                                   "bgs": [dict(moved, **{"from": 0}), dict(moved, **{"from": 13.0}), dict(moved, **{"from": 26.0})]}]}
    assert {k for _, _, k in fa.pieces(d, 40.0)} == {"plain"}
