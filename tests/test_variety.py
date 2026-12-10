"""Owner 2026-12-10 ("the transition double exposure dissolve rotate etc. all gone ... just slow pan zoom ... add variety"):
beat changes get varied transitions in new timelines (old timelines keep the dissolve), and rigid still moves get bigger."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from studio import camera_moves, config  # noqa: E402


def test_bigger_energy_goes_further_in_and_turns_more():
    W, H = 1920, 1080
    calm = camera_moves.windows("push", 2, 2 * W, 2 * H, W, H)
    lively = camera_moves.windows("push", 2, 2 * W, 2 * H, W, H, energy=1.6)
    assert lively[-1][2] < calm[-1][2]                      # tighter end: a stronger push
    spin = camera_moves.windows("spin", 2, 2 * W, 2 * H, W, H, energy=1.6)[-1][3]
    assert abs(spin) > 9 and abs(spin) <= 11.8              # more turn, capped so the corners stay in the picture
    face = (0.3, 0.2, 0.7, 0.9)                             # a big subject: the floor still keeps it whole
    assert camera_moves.windows("push", 2, 2 * W, 2 * H, W, H, box=face, energy=1.6)[-1][2] >= \
        camera_moves.need(face, 2 * W, 2 * H, W, H) * 0.999


def test_energy_is_a_setting_and_seams_default_varied():
    assert config.DEFAULTS.get("camera_energy", 0) > 1 and config.DEFAULTS.get("seam_variety") is True


def test_teaser_varies_beat_changes_but_keeps_old_timelines_dissolving():
    src = (ROOT / "remotion" / "src" / "Teaser.tsx").read_text(encoding="utf-8")
    assert 'seams === "varied"' in src and 'if (!varied) return "dissolve"' in src
    for style in ("zoom", "whip", "rotate", "flash", "slide"):
        assert f'kind === "{style}"' in src
    assert re.search(r'"seams": "varied" if cfg.get\("seam_variety", True\)',
                     (ROOT / "app" / "studio" / "explainer.py").read_text(encoding="utf-8"))
