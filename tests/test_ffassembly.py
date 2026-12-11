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
