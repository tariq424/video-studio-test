"""DOTRECOVERY20270101T0150: Stock Finder's misses say what kind they are - blocked (leads with no authorized download), no
match, or download failed - and only 'no match' feeds the twice-the-same-way switch-off."""
import json

from app.studio import config, rung_guard, stockfinder


def _cfg(): c = dict(config.DEFAULTS); return c


def _run(res):
    def run(prompt, dest, timeout): return 0, json.dumps(res), ""
    return run


def test_three_kinds(tmp_path):
    j = tmp_path / "j"
    _, w1 = stockfinder.find(_cfg(), j, "b0", '"a"', tmp_path / "d", print, run=_run({"status": "review_required", "review_only": [{}, {}]}))
    _, w2 = stockfinder.find(_cfg(), j, "b1", '"b"', tmp_path / "d", print, run=_run({"status": "no_verified_match"}))
    _, w3 = stockfinder.find(_cfg(), j, "b2", '"c"', tmp_path / "d", print, run=_run({"status": "download_failed", "candidate_count": 3}))
    assert w1.startswith("Stock Finder blocked") and "no match" in w2 and w3.startswith("Stock Finder download failed")
    assert rung_guard.TWICE.search(w2) and not rung_guard.TWICE.search(w1) and not rung_guard.TWICE.search(w3)
