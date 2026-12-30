"""Dot's spec #2 (2026-12-30). Job 20261230_031429 pre-drew 84 s of cards in 2292 s: up to 3 pieces ran at once and each got
--concurrency=4, i.e. 12 Remotion workers on 6 GB free RAM, 8 min at 0 frames, then ~100 frames/min against the benchmark's 178 at
4 workers in total. The workers are now ONE budget (the --concurrency the render was given, already RAM-aware) split across the
pieces running at once, and fewer pieces start when free RAM cannot hold a Chrome per piece. No render here: unit level only."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import explainer  # noqa: E402


def test_split_never_exceeds_the_total():
    for total in (1, 2, 3, 4, 6, 8):
        for k in (1, 2, 3, 5):
            pieces, per = explainer.split_workers(total, k, free_gb=64)
            assert 1 <= pieces <= k and per >= 1 and pieces * per <= max(total, 1), (total, k, pieces, per)


def test_one_versus_two_pieces_at_a_total_of_four():
    assert explainer.split_workers(4, 1, free_gb=64) == (1, 4)
    assert explainer.split_workers(4, 2, free_gb=64) == (2, 2)
    assert explainer.split_workers(4, 3, free_gb=64) == (2, 2)     # the 031429 case: was 3 x 4 = 12


def test_low_free_ram_starts_fewer_pieces():
    assert explainer.split_workers(4, 3, free_gb=3.0)[0] == 1        # one Chrome per ~2.5 GB of headroom
    assert explainer.split_workers(4, 3, free_gb=6.0) == (2, 2)


def test_piece_flags_carry_the_per_piece_share():
    flags = ["--concurrency=4", "--gl=angle"]
    out = explainer.piece_flags(flags, {}, 2)
    assert "--concurrency=2" in out and "--concurrency=4" not in out
    assert explainer.piece_flags(flags, {}, 1).count("--concurrency=4") == 1
