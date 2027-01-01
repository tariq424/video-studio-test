"""Owner 2027-01-01 (job 20261231_213933): the Short's pre-render died after 3 quick tries of 'Timed out after 25000 ms while
trying to connect to the browser' (2 pieces at once, retries 1 min apart) and the job re-made the whole Short (~37 min). A
browser-start flake now pauses, runs the pieces one at a time and gets two extra tries before the job stops."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import explainer, media, short  # noqa: E402
import test_render_speed as trs  # noqa: E402

FAKE = trs.FAKE.replace('if mode == "hang":',
    'if mode == "browser":\n    print("TimeoutError: Timed out after 25000 ms while trying to connect to the browser! Chrome logged the following:", flush=True); sys.exit(1)\nif mode == "hang":')


def test_browser_start_flakes_get_more_tries_one_at_a_time(tmp_path, monkeypatch):
    job, rdir, out, cmd = trs._job(tmp_path, monkeypatch, {"0-59": ["browser"] * 4})
    (rdir / "remotion").write_text(FAKE, encoding="utf-8")
    monkeypatch.setattr(explainer, "_free_gb", lambda: 64.0)
    monkeypatch.setattr(explainer, "BROWSER_PAUSE_S", 0.1)
    cmd = [a if not a.startswith("--concurrency=") else "--concurrency=4" for a in cmd]
    logs = []
    explainer._render_chunked(job, {}, logs.append, lambda: False, rdir, out, 12.0, 3, cmd)   # 4 flakes, then it renders
    assert abs(media.dur(out) - 12.0) < 0.15
    assert trs._calls(rdir).count("0-59") == 5
    assert any("browser start flake" in m and "1 at a time" in m for m in logs)
