"""owner 2026-12-04: "don't yank it so fast" - a picture must not flash on screen for a moment."""
import subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import edit, source_visuals as sv


def test_dissolve_starts_cover_every_crossfaded_shot():
    props = {"beats": [{"start": 10.0, "dur": 9.0, "bgs": [{"from": 0}, {"from": 3.0}, {"from": 5.0, "cut": True}, {"from": 7.0, "user": True}]}]}
    # 10.0 s: the beat's first shot dissolves over the previous beat (Teaser.tsx SeamIn, owner 2026-12-05); 13.0 s: within the beat
    # every shot change dissolves (double exposure, 2026-12-05): 10.0 s beat seam, 13.0 s, 15.0 s (a cut); 17.0 s, your file,
    # too since 2027-01-01 (owner: "smooth transition between snippets")
    assert edit.dissolve_starts(props) == {300, 390, 450, 510}
    assert edit.dissolve_starts(props, {12}) == {12, 300, 390, 450, 510}
    first = {"beats": [{"start": 0.0, "dur": 4.0, "bgs": [{"from": 0}]}]}
    assert edit.dissolve_starts(first) == set()            # the video's very first frame has nothing to dissolve from


def _bars(path, colors):
    ins = sum((["-f", "lavfi", "-i", f"color=c={c}:s=320x180:d={d}:r=30"] for c, d in colors), [])
    flt = "".join(f"[{i}:v]" for i in range(len(colors))) + f"concat=n={len(colors)}:v=1[v]"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *ins, "-filter_complex", flt, "-map", "[v]", "-pix_fmt", "yuv420p", str(path)], check=True)


def test_excerpt_moves_so_its_first_shot_holds(tmp_path):
    src = tmp_path / "src.mp4"; _bars(src, [("blue", 4), ("red", 6), ("green", 4)])
    dest = tmp_path / "x.mp4"; sv._cut_to(src, 3.2, 6.0, dest)            # blue for 0.8 s, then red: a flash
    assert sv.shot_cuts(dest)[0] < sv.FLASH
    start = sv.no_flash(src, 3.2, 6.0, dest, 14.0, log=lambda *_: None)
    assert abs(start - 1.5) < 0.05                                        # moved back: blue now holds 2.5 s
    c = sv.shot_cuts(dest); assert c and c[0] >= sv.FLASH


def test_excerpt_tail_flash_is_trimmed(tmp_path):
    src = tmp_path / "src.mp4"; _bars(src, [("red", 6), ("white", 4)])
    dest = tmp_path / "x.mp4"; sv._cut_to(src, 0.8, 6.0, dest)            # white for the last 0.8 s
    sv.no_flash(src, 0.8, 6.0, dest, 10.0, log=lambda *_: None)
    assert not sv.shot_cuts(dest) and sv._quick_dur(dest) < 5.3
