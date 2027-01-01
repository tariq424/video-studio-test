"""Owner 2027-01-01 (job 20261231_213933): the smoke repair of a 0.3 s flash took 16 min because the FFmpeg segment came out
785 frames for a 786-frame slot and the edit fell back to a full Remotion render. One or two frames off is padded by FFmpeg."""
from app.studio import edit, media


def _clip(p, frames):
    media.ff("-f", "lavfi", "-i", f"testsrc=size=160x90:rate=30", "-frames:v", frames, *edit.ENC_S, p)
    return p


def test_one_frame_short_is_padded_not_rerendered(tmp_path):
    seg = _clip(tmp_path / "seg.mp4", 29); logs = []
    assert edit._fit_frames(seg, 30, "0", logs.append)
    assert edit._nframes(seg) == 30 and "padded" in " ".join(logs)


def test_one_frame_long_is_trimmed(tmp_path):
    seg = _clip(tmp_path / "seg.mp4", 31)
    assert edit._fit_frames(seg, 30, "0", print) and edit._nframes(seg) == 30


def test_far_off_still_falls_back(tmp_path):
    seg = _clip(tmp_path / "seg.mp4", 20)
    assert not edit._fit_frames(seg, 30, "0", print) and edit._nframes(seg) == 20
