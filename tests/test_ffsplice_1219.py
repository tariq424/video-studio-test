"""Phase A3 (2026-12-19): plain clip/still slots are spliced by FFmpeg alone, with only their captions, and frame-checked."""
import time
from pathlib import Path
from app.studio import ffsplice as fs, media, edit

FPS = 30


def test_plain_reason():
    assert fs.plain_reason([{"type": "image", "src": "a.jpg"}])[0]
    assert fs.plain_reason([{"type": "video", "src": "a.mp4"}, {"type": "image", "src": "b.jpg"}]) == (True, "plain still+clip")
    ok, why = fs.plain_reason([{"type": "graphic", "g": {}}])
    assert not ok and "drawn" in why
    assert not fs.plain_reason([{"type": "image", "src": "a.jpg", "inset": {"src": "x.png"}}])[0]
    assert not fs.plain_reason([])[0]


def test_caption_events_window_only():
    tz = {"beats": [{"start": 10.0, "words": [["Hello", 0.0], ["there.", 0.4], ["Later", 5.0]]}]}
    caps = fs.caption_events(tz, 10.0, 12.0)
    assert len(caps) == 1 and caps[0]["words"] == ["Hello", "there."] and caps[0]["start"] == 0.0


def test_build_segment_still_and_frame_check(tmp_path):
    outp = tmp_path / "out.mp4"; img = tmp_path / "pub" / "media" / "s.jpg"; img.parent.mkdir(parents=True)
    media.ff("-f", "lavfi", "-i", f"testsrc=size=320x180:rate={FPS}:duration=4", *edit.ENC_S, "-force_key_frames", "1.0,3.0", outp)
    media.ff("-f", "lavfi", "-i", "color=c=red:size=640x360", "-frames:v", 1, img)
    tz = {"beats": [{"start": 0.0, "words": [["Red", 1.1], ["slot.", 1.4]]}]}
    a, e0, e = 30, 75, 90
    t0 = time.time()
    seg = fs.build_segment(tz=tz, bgs_abs=[(1.0, {"type": "image", "src": "media/s.jpg"})], pub=tmp_path / "pub", outp=outp,
                           a=a, e0=e0, e=e, fps=FPS, enc=edit.ENC_S, seg_kf="0", ed=tmp_path / "ed", log=lambda *_: None)
    assert edit._nframes(seg) == e - a
    assert time.time() - t0 < 60
    # the new frames placed at [a, e) of the video (decoded join; the real swap is edit._splice's packet copy)
    fin = tmp_path / "fin.mp4"
    media.ff("-i", outp, "-i", seg, "-filter_complex",
             f"[0:v]split[x][y];[x]trim=end_frame={a},setpts=PTS-STARTPTS[p0];[y]trim=start_frame={e},setpts=PTS-STARTPTS[p2];"
             f"[1:v]setpts=PTS-STARTPTS[p1];[p0][p1][p2]concat=n=3:v=1:a=0[v]", "-map", "[v]", *edit.ENC_S, fin)
    ok, why = fs.verify_frames(fin, seg, a, e - a, FPS)
    assert ok, why
    bad, _ = fs.verify_frames(outp, seg, a, e - a, FPS)   # the untouched original does not pass
    assert not bad
