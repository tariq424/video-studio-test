"""Owner 2027-01-01: "there is a jerky snap each time a video with camera moves is replayed because the narration is not
done. it should be smooth transition between snippets as well as when a clip is replayed to span the narration."
A supplied clip (Koda's stock, your file) shorter than its narration used to restart from frame 0 (Remotion <Loop>): the camera
move jumped from its end back to its start. Now it slows a little and plays forward-and-back (ping-pong), so the picture never
jumps; and supplied clips dissolve in like every other shot instead of hard cutting."""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
ROOT = Path(__file__).resolve().parents[1]


def _pan_clip(p, secs=3):
    # a camera pan: a crop window sliding across a test pattern (the frame at the end is far from the frame at the start)
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=960x270:rate=30",
                    "-t", str(secs), "-vf", "crop=320:180:x='t*200':y=40,format=yuv420p", "-c:v", "libx264", str(p)], check=True)


def _frame(p, at):
    raw = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", f"{at:.3f}", "-i", str(p), "-frames:v", "1",
                          "-vf", "scale=64:36,format=gray", "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    return raw


def _diff(a, b): return sum(abs(x - y) for x, y in zip(a, b)) / max(1, len(a))


def test_a_short_clip_in_a_long_slot_never_jumps_back(tmp_path):
    from studio import edit, media
    sup = tmp_path / "supplied"; sup.mkdir(); clip = sup / "sup_s1_0_1.mp4"; _pan_clip(clip)
    item = {"type": "video", "src": "supplied/sup_s1_0_1.mp4", "user": True, "tag": "STOCK · Pexels"}
    out, mode, why = edit.user_layout(tmp_path, [item], 14.0)
    (_, pr, _, length), = out
    assert mode == "loop" and abs(length - 14.0) < 0.05
    assert pr.get("rate", 1) < 1.0                       # slowed first: fewer turns
    pp = tmp_path / pr["pingpong"]; assert pp.is_file()
    D = media.dur(pp); L = media.dur(clip)
    assert abs(D - 2 * L) < 0.3
    # where the Loop restarts (end of the ping-pong file -> its start) the picture is the same: no snap
    assert _diff(_frame(pp, D - 0.05), _frame(pp, 0)) < 6
    # the old snap for comparison: a plain loop restarts from the clip's last frame to its first
    assert _diff(_frame(clip, L - 0.05), _frame(clip, 0)) > 15
    assert pr["loop"] <= D / pr["rate"] + 1e-6           # the Loop length (output seconds) never runs past the file's last frame
    bg = edit.to_bg(tmp_path, item, dict(pr), 0.0, dest=tmp_path / "pub")
    assert bg["src"] == "media/fb/" + pp.name and "pingpong" not in bg and (tmp_path / "pub" / "media" / "fb" / pp.name).is_file()


def test_supplied_clips_dissolve_in_like_every_other_shot():
    s = (ROOT / "remotion" / "src" / "Teaser.tsx").read_text(encoding="utf-8")
    assert "const seam = x.start > 0 && !(x.bg as any).user;" not in s
    assert "const seam = x.start > 0;" in s
    from studio import edit                               # and a splice re-renders the dissolve into a supplied clip
    props = {"beats": [{"start": 10.0, "dur": 9.0, "bgs": [{"from": 0}, {"from": 7.0, "user": True}]}]}
    assert edit.dissolve_starts(props) == {300, 510}
