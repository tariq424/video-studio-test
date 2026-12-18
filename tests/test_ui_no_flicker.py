"""Regression: job page polling must not flash-rebuild unchanged DOM (owner studio-011)."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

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


def test_player_below_helpers_present():
    html = _html()
    assert "function samePlayerBelow(s)" in html
    assert "function jplaysrcPlayerHtml(s)" in html
    assert "data-testid=\"player-below\"" in html
    assert "if(a.tagName==='VIDEO')return" in html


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


def test_browser_keeps_video_node_on_progress(tmp_path):
    """Real page + loadJobs(): progress poll must keep the same #jplaybody video#ov node."""
    import json
    import threading

    from flask import Flask, jsonify, send_from_directory
    from werkzeug.serving import make_server

    playwright_sync = pytest.importorskip("playwright.sync_api")

    jid = "job_flicker"
    d = tmp_path / jid
    d.mkdir()
    short_out = str(d / "output" / "clip.mp4").replace("\\", "/")

    def job_state(prog_n):
        return {
            "id": jid,
            "status": "running",
            "stage": "short_render",
            "mode": "short",
            "title": "Topic from API",
            "short_output": short_out,
            "done": ["transcript", "script", "short_script"],
            "created": 1,
            "prog": {"n": prog_n, "of": 11, "stage": "short_render", "out": "short"},
            "log": ["line1"] if prog_n == 3 else ["line1", "line2"],
        }

    state = {"detail": job_state(3)}

    app = Flask(__name__)

    @app.get("/")
    def index():
        return send_from_directory(ROOT / "app" / "static", "index.html")

    @app.get("/api/jobs")
    def jobs_api():
        return jsonify([state["detail"]])

    @app.get(f"/api/jobs/{jid}")
    def job_api():
        return jsonify(state["detail"])

    @app.get(f"/api/jobs/{jid}/edit/beats")
    def beats_api():
        return jsonify({"beats": [], "kind": "short"})

    srv = make_server("127.0.0.1", 0, app)
    port = srv.server_port
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with playwright_sync.sync_playwright() as p:
            for channel in ("msedge", "chrome", None):
                try:
                    browser = (
                        p.chromium.launch(channel=channel, headless=True)
                        if channel
                        else p.chromium.launch(headless=True)
                    )
                    break
                except Exception:
                    browser = None
            assert browser is not None
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{port}/", wait_until="domcontentloaded")
            page.evaluate(f"sel={json.dumps(jid)}")
            page.evaluate("loadJobs()")
            page.wait_for_selector("#jplaybody video#ov", timeout=10000)
            page.evaluate("() => { window.__vsVid = document.querySelector('#jplaybody video#ov'); }")
            state["detail"] = job_state(4)
            page.evaluate("loadJobs()")
            page.wait_for_timeout(200)
            same = page.evaluate(
                "() => document.querySelector('#jplaybody video#ov') === window.__vsVid"
            )
            browser.close()
        assert same, "progress poll replaced the video element"
    finally:
        srv.shutdown()