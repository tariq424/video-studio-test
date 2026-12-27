"""2026-12-26 job 20261226_133645: frame-QC repair of 4 smudge spans walked grok (login wall, 3 tries) and the Copilot ->
Meta chain (~4.5 min a span) before Bing (~40 s); the 30-min budget ran out and the story QC never ran. Repair walks
fastest first, and a login wall is a closed door for the job."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import qc_repair, rung_guard, rungs


def test_repair_walks_the_quick_makers_before_the_browser_chains():
    names = [n for n, _ in qc_repair.ordered(qc_repair.RUNGS)]
    for quick in ("stock", "imagebot", "ai_image"):
        for slow in ("grok", "meta_chain", "chatgpt_chain", "unreal"):
            assert names.index(quick) < names.index(slow), (quick, slow, names)
    assert names[-1] == "card" and names.index("stylized") > names.index("unreal")


def test_fastest_first_keeps_order_within_a_tier():
    assert rungs.fastest_first(["grok", "stock", "meta_chain", "ai_image", "card", "threejs"]) == \
        ["stock", "ai_image", "threejs", "grok", "meta_chain", "card"]


def test_a_login_wall_closes_the_door(tmp_path):
    g = rung_guard.Guard()
    msg = g.record("grok", False, "Grok down (login issue: login wall — sign-in needed: use OPEN LOGIN (profiles/grok))", 30)
    assert g.blocked("grok") and "CLOSED" in (msg or "")
