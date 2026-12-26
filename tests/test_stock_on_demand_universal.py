"""Owner 2026-12-07: no job searches stock up front; stock is searched only by the rung walk."""
import re
from pathlib import Path

from app.studio import config

ROOT = Path(__file__).resolve().parents[1] / "app" / "studio"


def test_default_on():
    assert config.DEFAULTS.get("stock_on_demand", True) is True   # the legacy up-front long_broll search stays off
    # owner 2026-12-10 ("all assets ready at the plan stage, not JIT") reverses 12-07 for stock: the Short searches in its
    # short_stock stage and the explainer in its pre-production (director.stock_prefetch); the walks only pick
    assert config.DEFAULTS.get("short_stock_on_demand") is False


def test_long_broll_upfront_search_is_guarded():
    src = (ROOT / "pipeline.py").read_text(encoding="utf-8")
    i = src.index("footage.long_broll(")
    branch = src[src.rindex("def _legacy_broll(", 0, i):i]   # 12-25: the up-front broll moved out of the broll stage
    assert 'cfg.get("stock_on_demand", True)' in branch
    # the guarded elif comes before the long_broll elif, so with the default the up-front search never runs
    assert branch.index("stock_on_demand") < branch.rindex('elif cfg.get("long_broll", True)')


def test_own_footage_still_first():
    """'This is my own video' is not affected: own clips are taken before (and instead of) any stock."""
    p = (ROOT / "pipeline.py").read_text(encoding="utf-8")
    b = p[p.index("def _legacy_broll("):p.index("footage.long_broll(")]
    assert b.index('cfg.get("own_source")') < b.index("stock_on_demand")   # own video -> director walk, own clips first
    s = (ROOT / "short.py").read_text(encoding="utf-8")
    assert s.index("clips.for_short(") < s.index('on_demand = cfg.get("short_stock_on_demand"')
    assert 'if s["id"] in own: continue' in s
