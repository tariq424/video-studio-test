"""Job 20261225_214614: 21 of 25 beats were conveyor animated stills, every one flagged by the smoke scan as stutter
(13-97% of frames repeat) because zoompan moves in whole source pixels. A slow pan must move on every frame."""
import shutil
import pytest
from studio import animated_still as ast, beat_smoke as bs

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


def _still(path):
    import numpy as np, cv2
    rng = np.random.default_rng(7)
    img = cv2.GaussianBlur((rng.random((1080, 1920, 3)) * 255).astype("uint8"), (0, 0), 1.5)
    cv2.imwrite(str(path), img)


@pytest.mark.parametrize("secs", [12.0, 33.0])
@pytest.mark.parametrize("motion", ["pan", "push_in", "crane"])
def test_a_slow_camera_move_does_not_stutter(tmp_path, motion, secs):
    img = tmp_path / "still.jpg"; _still(img)
    out = tmp_path / "clip.mp4"
    ast.render(img, secs, out, motion)
    d, _ = bs._frames(out)
    assert abs(len(d) - int(secs * 30)) <= 2
    assert bs.stutter(d[30:]) < 0.10      # the smoke scan flags >= 0.10
