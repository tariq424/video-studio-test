"""Owner 2026-12-06: 'all rungs should be prechecked before pipeline starts ... I would rather you fail and stop and try to
fix that and resume.' The Weinstein job started with the Flow batch not signed in and 40 beats fell to stock silently."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from studio import precheck  # noqa: E402


def _cfg(tmp):
    return {"jobs_dir": str(tmp / "jobs"), "deepseek_api_key": "x", "script_provider": "deepseek", "precheck_min_free_gb": 0}


def test_a_signed_out_rung_is_skipped_not_waited_on(tmp_path, monkeypatch):
    """Owner 2026-12-07: 'no justification waiting for 4 hours on grok login ... log it for postmortem ... move on to the next
    rung'. A failed sign-in opens no window, is logged for postmortem.PAT_PRE and switches that rung off for the job."""
    seen, opened, lines = [], [], []
    monkeypatch.setattr(precheck, "_signin", lambda cfg, site, fresh: seen.append(site) or
                        (("signed_in", "ok") if site != "grok" else ("login_wall", "accounts.x.ai")))
    monkeypatch.setattr(precheck, "open_login", lambda cfg, site, log: opened.append(site))
    monkeypatch.setattr(precheck.time, "sleep", lambda s: None)
    from studio import footage
    monkeypatch.setattr(footage, "_keys", lambda: {"PEXELS_API_KEY": "x"})   # never the machine's own .env
    bad = precheck.run(_cfg(tmp_path), tmp_path / "job", lines.append)
    assert [r["rung"] for r in bad] == ["grok"] and opened == []
    assert not [r for r in bad if precheck.fatal(r)]
    assert precheck.skips(bad) == {"grok_rung_on": False, "grok_video_on": False}
    assert any("precheck grok: FAILED - " in l and "skipped, next rung" in l for l in lines)
    assert seen.count("grok") == 2                      # retried once before failing
    assert "flow" in seen and (tmp_path / "job" / "build" / "precheck.json").is_file()
    from studio import postmortem
    got = postmortem.scan(chr(10).join("[10:00:00] " + l for l in lines))
    assert [f["rung"] for f in got["failures"]] == ["grok"]


def test_a_missing_script_key_still_stops_the_job(tmp_path, monkeypatch):
    monkeypatch.setattr(precheck, "_signin", lambda cfg, site, fresh: ("signed_in", "ok"))
    cfg = {**_cfg(tmp_path), "deepseek_api_key": ""}
    bad = precheck.run(cfg, tmp_path / "job", lambda *_: None)
    assert [r["rung"] for r in bad if precheck.fatal(r)] == ["script_model"]


def test_pipeline_skips_failed_rungs_and_pauses_only_on_fatal_rows():
    src = (ROOT / "app" / "studio" / "pipeline.py").read_text(encoding="utf-8")
    assert "precheck.fatal(r)" in src and "precheck.skips(bad)" in src


def test_rungs_that_are_off_are_not_checked(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(precheck, "_signin", lambda cfg, site, fresh: (seen.append(site) or ("signed_in", "ok")))
    cfg = {**_cfg(tmp_path), "flow_batch_on": False, "grok_video_on": False, "grok_rung_on": False, "meta_video_on": False, "meta_chain_on": False}
    precheck.checks(cfg, lambda *_: None)
    assert seen == []


def test_a_rung_that_switched_itself_off_is_named(tmp_path, monkeypatch):
    monkeypatch.setattr(precheck, "_signin", lambda cfg, site, fresh: ("signed_in", "ok"))
    (tmp_path / "flow_batch_off.json").write_text('{"why": "rate limited"}', encoding="utf-8")
    rows = precheck.checks(_cfg(tmp_path), lambda *_: None)
    fb = [r for r in rows if r["rung"] == "flow_batch"]
    assert len(fb) == 1 and fb[0]["state"] == "failed" and "rate limited" in fb[0]["why"]


def test_pipeline_runs_the_precheck_before_the_first_stage():
    src = (ROOT / "app" / "studio" / "pipeline.py").read_text(encoding="utf-8")
    assert src.index("precheck.run(") < src.index("for st in stages_for(mode):")


def test_the_sign_in_check_waits_for_a_slow_page(monkeypatch):
    """2026-12-10/11: grok.com/imagine stayed blank past the 3+4 s look, so a signed-in Grok was skipped as 'unknown'."""
    import sys, types
    from studio.routelib import check_signin as cs
    seen = iter([("unknown", "no login wall"), ("unknown", "no login wall"), ("signed_in", "signed-in sidebar (Library) present")])
    page = types.SimpleNamespace(wait_for_timeout=lambda ms: None)
    ctx = types.SimpleNamespace(close=lambda: None); pw = types.SimpleNamespace(stop=lambda: None)
    monkeypatch.setattr(cs.R, "_browser", lambda site: (pw, ctx, page, None))
    monkeypatch.setattr(cs.R, "_goto", lambda p, u: None)
    monkeypatch.setattr(cs.R, "_signin_state", lambda p, s: next(seen))
    monkeypatch.setattr(sys, "argv", ["x", "grok"])
    out = []
    monkeypatch.setattr("builtins.print", lambda s, **k: out.append(s))
    cs.main()
    import json
    assert json.loads(out[-1])["state"] == "signed_in"
