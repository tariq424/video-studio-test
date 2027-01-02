"""Owner 2027-01-01 (job 20261231_213933): b0 and b1 searched the SAME phrase, both missed, and the 'failed twice the same way'
rule switched Stock Finder off before the 5 Koda beats (b2..b8) were ever searched. A phrase already searched and missed is not
searched again and that answer is not a new failure: the rung stays on for the next, different phrase."""
import json
from pathlib import Path

from app.studio import config, rung_guard, stockfinder


def _cfg(**k):
    c = dict(config.DEFAULTS); c.update(k); return c


def _miss_runner(calls):
    def run(prompt, dest, timeout):
        calls.append(prompt)
        return 0, json.dumps({"status": "no_verified_match", "assets": [], "review_only": []}), ""
    return run


def test_a_missed_phrase_is_not_searched_again_for_another_beat(tmp_path):
    calls = []; run = _miss_runner(calls); job = tmp_path / "j"
    assert stockfinder.find(_cfg(), job, "b0", '"data center server racks"', tmp_path / "d", print, run=run)[0] is None
    p, why = stockfinder.find(_cfg(), job, "b1", '"data center server racks"', tmp_path / "d", print, run=run)
    assert p is None and calls == ['"data center server racks"']
    assert rung_guard.DECLINED.search(why), why   # counted neither way by the guard


def test_the_repeat_never_switches_the_rung_off(tmp_path):
    calls = []; run = _miss_runner(calls); job = tmp_path / "j"; g = rung_guard.Guard()
    for bid in ("b0", "b1"):
        _, why = stockfinder.find(_cfg(), job, bid, '"data center server racks"', tmp_path / "d", print, run=run)
        if not rung_guard.DECLINED.search(why):
            assert g.record("stockfinder", False, why, 2.0) is None
        else:
            assert g.record("stockfinder", False, why, 0.1) is None
    assert not g.blocked("stockfinder")
    # two DIFFERENT phrases missing the same way and SLOWLY still switch it off (the 12-31 rule; quick misses don't, 01-01)
    for bid, q in (("b2", '"data center corridor"'), ("b3", '"electrical switchgear room"')):
        _, why = stockfinder.find(_cfg(), job, bid, q, tmp_path / "d", print, run=run)
        g.record("stockfinder", False, why, 60.0)
    assert g.blocked("stockfinder")
