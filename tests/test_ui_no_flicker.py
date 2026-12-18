"""Regression: job page polling must not flash-rebuild unchanged DOM (owner studio-011)."""
import re
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = ROOT / "app" / "static" / "index.html"
HARNESS = ROOT / "tests" / "ui_flicker_harness.mjs"


def _html():
    return HTML.read_text(encoding="utf-8")


def test_page_uses_incremental_detail_refresh():
    html = _html()
    assert "function vsMorph(" in html
    assert "function detailMetaKey(" in html
    assert "function vsSyncLog(" in html
    assert "data-testid=\"job-outputs\"" in html
    assert "vsFileV(rel)" in html or "function vsFileV" in html
    assert "Date.now()" not in re.search(r"function buildActiveDetailHtml[\s\S]*?return h", html).group(0)


def test_read_only_jobs_still_skip_redraw():
    html = _html()
    assert "readOnly&&metaKey===lastDetailMeta&&logSig===lastLogSig" in html


def test_short_script_plan_skips_unchanged_dom():
    html = _html()
    assert "dataset.planSig" in html
    assert "if(el.dataset.planSig===psig)return" in html


def test_jobs_and_queue_panels_signature_guard():
    html = _html()
    assert "if(jsig!==lastJobsSig)" in html
    assert "if(wsig!==lastWaitSig)" in html
    assert "if(asig!==lastArchSig)" in html


def test_ui_morph_harness_offline():
    if not shutil.which("node"):
        import pytest
        pytest.skip("node not installed")
    r = subprocess.run(
        ["node", str(HARNESS)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert r.returncode == 0, (r.stdout + r.stderr)[-2000:]