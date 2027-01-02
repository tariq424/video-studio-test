"""Owner 2026-12-31 (job 20261231_155900): "a rung that failed twice the same way is off for the job". Stock Finder went off
only after 4 identical misses; STAGE was rejected "mostly text (<a different description each time>)" beat after beat and
never went off, because the bracketed description made every reason look new."""
from app.studio import rung_guard


def test_stock_finder_is_off_after_two_identical_misses():
    g = rung_guard.Guard()
    why = "Stock Finder found no downloadable clip (no_verified_match; 0 lead(s) left for review)"
    assert g.record("stockfinder", False, why, 60) is None
    line = g.record("stockfinder", False, why, 60)
    assert line and "RUNG OFF" in line and g.blocked("stockfinder")
    # 2027-01-01: quick no-matches (each under 30 s) are that phrase's answer - the rung stays on
    q = rung_guard.Guard()
    assert q.record("stockfinder", False, why, 4) is None and q.record("stockfinder", False, why, 3) is None
    assert not q.blocked("stockfinder")


def test_stage_mostly_text_twice_is_off_even_after_an_earlier_success():
    g = rung_guard.Guard()
    g.record("stage", True, "", 60)
    assert g.record("stage", False, "STAGE scene rejected: mostly text (A permission gate with an ALLOW sign)", 73) is None
    line = g.record("stage", False, "STAGE scene rejected: mostly text (A collage of the words PDF, 16 and SHEET)", 73)
    assert line and g.blocked("stage")


def test_two_different_failures_do_not_switch_it_off():
    g = rung_guard.Guard()
    g.record("stage", False, "STAGE scene rejected: mostly text (x)", 60)
    assert g.record("stage", False, "STAGE render crashed: node exited 1", 60) is None
    assert not g.blocked("stage")


def test_a_success_between_resets_the_pair():
    g = rung_guard.Guard()
    g.record("stage", False, "STAGE scene rejected: mostly text (x)", 60)
    g.record("stage", True, "", 60)
    assert g.record("stage", False, "STAGE scene rejected: mostly text (y)", 60) is None


def test_never_off_rungs_stay_on():
    g = rung_guard.Guard()
    for _ in range(3): g.record("stock", False, "stock: none of 3 candidate(s) passed", 20)
    assert not g.blocked("stock")
