"""2026-12-11 (job 20261211_021013 Short b5 / b8 / b10): the ai_image rung's still -> clip must MOVE. A still saved as a clip with
no move goes on the timeline as a full-frame video that assembly only glues, and every shot cut from it stands still."""
import subprocess
import numpy as np
import pytest
from studio import qc_repair, beat_smoke

W, H = 270, 480


def _picture(path):
    from PIL import Image
    rng = np.random.default_rng(3)
    a = (rng.random((360, 640, 3)) * 255).astype(np.uint8)   # detail everywhere, so any move changes the frame
    a[:, ::40] = 255; a[::40, :] = 0
    Image.fromarray(a).save(path)


def _diffs(mp4):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(mp4), "-vf", "format=gray", "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    fr = np.frombuffer(raw, np.uint8)
    fr = fr[: len(fr) // (W * H) * (W * H)].reshape(-1, H, W).astype(np.float32)
    return np.abs(np.diff(fr, axis=0)).mean(axis=(1, 2)), len(fr)


@pytest.mark.parametrize("name", ["qcfix_b5_cloudflare", "qcfix_b8_cloudflare", "qcfix_b10_cloudflare"])
def test_an_ai_still_made_into_a_clip_never_stands_still(tmp_path, name):
    img = tmp_path / f"{name}.jpg"; _picture(img)
    out = qc_repair.still_clip(img, tmp_path / f"{name}_still.mp4", 6.0, W, H)
    assert out and out.exists()
    d, n = _diffs(out)
    assert abs(n - 180) <= 2
    run = best = 0
    for x in d:
        run = run + 1 if x < beat_smoke.HELD_DIFF else 0; best = max(best, run)
    assert best <= int(beat_smoke.HELD_MAX_S * 30), f"stands still for {best / 30:.1f}s"


def test_the_moves_vary_between_beats():
    picks = {qc_repair.STILL_MOVES[sum(f"qcfix_b{i}_cloudflare".encode()) % len(qc_repair.STILL_MOVES)] for i in range(12)}
    assert len(picks) >= 3
    assert "still-as-clip" in beat_smoke.CATALOG
