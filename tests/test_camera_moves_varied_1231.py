"""Owner 2026-12-31 (job 20261231_155900, s3_5): "animation is very minimal. just a barely perceptable push in? what happened
to other camera shots like overhead shot, crane shot, dolly shots". pick_motion fell back to push_in for every shot without a
camera word, the push was 12 % over the whole beat, and a short clip's last frame was pushed for up to 22 s (smoke: held)."""
import subprocess
from pathlib import Path

from app.studio import animated_still as ast, conveyor, media


def test_shots_without_a_camera_word_get_varied_moves():
    shots = [f"a person at a desk, scene {i}" for i in range(12)]
    moves = [ast.pick_motion(s, seed=f"s{i}_0") for i, s in enumerate(shots)]
    assert len(set(moves)) >= 4, moves
    assert moves.count("push_in") <= 4, moves


def test_a_move_is_never_the_same_as_the_neighbours():
    prev = None
    for i in range(20):
        m = ast.pick_motion("a laptop on a table", seed=f"s{i}", avoid=prev)
        assert m != prev
        prev = m


def test_a_camera_word_still_decides():
    assert ast.pick_motion("overhead shot of the desk", seed="x", avoid="crane") == "crane"
    assert ast.pick_motion("dolly along the fence") == "dolly"


def test_the_moves_are_big_enough_to_see():
    # push / pull: at least 25 % zoom over the beat; pan / crane: at least 15 % of the frame travelled
    z0 = eval(ast._zoompan("push_in", 90)[0].replace("pow(on/90,2)*(3-2*on/90)", "0"))
    z1 = eval(ast._zoompan("push_in", 90)[0].replace("pow(on/90,2)*(3-2*on/90)", "1"))
    assert z1 - z0 >= 0.25
    for m in ("pan", "crane"):
        assert ast._TRAVEL[m] >= 0.15 * (3840 if m == "pan" else 2160) * 0.9


def _clip(p, secs):
    subprocess.run([str(media._bin("ffmpeg")), "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    f"testsrc=size=640x360:rate=30:duration={secs}", "-pix_fmt", "yuv420p", str(p)],
                   check=True, stdin=subprocess.DEVNULL)
    return p


def test_a_short_clip_in_a_long_beat_is_not_frozen_for_the_rest(tmp_path):
    src = _clip(tmp_path / "src.mp4", 3)
    out, how = conveyor.adapt_clip(src, 12.0, tmp_path / "out.mp4", log=lambda *_: None)
    assert abs((media.dur(out) or 0) - 12.0) < 0.3
    assert "pushed in for" not in how, how   # no 9 s push on one frozen frame
