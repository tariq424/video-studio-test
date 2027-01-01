"""DOTRECOVERY20270101T0150: the waterfall measures a NON-overlapping wall-clock critical path - every second counted once."""
from app.studio import waterfall


def test_critical_path_counts_each_second_once():
    lanes = {"main": [{"stage": "voice", "start_s": 0, "secs": 100}, {"stage": "assemble", "start_s": 150, "secs": 50}],
             "short": [{"stage": "short_fallback", "start_s": 50, "secs": 100}]}
    cp = {c["stage"]: c["secs"] for c in waterfall.critical_path(lanes, 220)}
    assert abs(sum(cp.values()) - 220) < 0.01
    assert cp == {"voice": 50.0, "short_fallback": 100.0, "assemble": 50.0, "(between stages)": 20.0}
