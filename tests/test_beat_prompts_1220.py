"""BEAT6-PROMPT-AND-PROMPT-IN-UI-20261220 (Tariq): every beat prints the prompt / query that made it - stock included
("[stock search] <exact query>" + provider / clip id / page / licence), Koda asks, source moments, chart specs; never a
reconstructed query; the Defect report button is honest about which videos it works on."""
import json
from pathlib import Path

from app.studio import beat_prompts as bp


def _w(p, d):
    p.parent.mkdir(parents=True, exist_ok=True); p.write_text(json.dumps(d), encoding="utf-8")


def test_short_stock_beat_prints_exact_query_and_clips(tmp_path):
    j = tmp_path
    _w(j / "short" / "provenance.json", {"b5": {"rung": "stock", "assets": ["stock/clips/px6406020.mp4"],
                                                "made_with": "[stock] 3 checked stock clips (no prompt: not generated from text)"}})
    _w(j / "short" / "stock" / "pick.json", {"b5": [
        {"id": "px6406020", "src": "Pexels", "query": "delivery van residential street", "page": "https://www.pexels.com/video/x-6406020/", "license": None},
        {"id": "px6405952", "src": "Pexels", "query": "delivery van residential street", "page": "https://www.pexels.com/video/y-6405952/"}]})
    _w(j / "short" / "plan.json", {"sections": [{"id": "b5", "queries": ["planned query not used"], "still_prompt": "a van"}]})
    o = bp.lookup(j, "short")["b5"]
    assert o["by"] == "stock search (Pexels)"
    lines = o["prompt"].splitlines()
    assert lines[0] == "[stock search] delivery van residential street"
    assert "Pexels px6406020 \u00b7 https://www.pexels.com/video/x-6406020/ \u00b7 Pexels License" in lines[1]
    assert "planned query not used" not in o["prompt"] and o["prompt"].endswith("(no prompt: not generated from text)")


def test_long_koda_and_pexels_stock(tmp_path):
    j = tmp_path
    _w(j / "build" / "provenance.json", {"s0_0": {"rung": "stock_exchange", "made_with": "[conveyor Koda stock] Koda clip"}})
    _w(j / "build" / "provenance_trace.json", {
        "s0_0": {"provider": "koda:Coverr", "page": "https://coverr.co/s?q=x", "licence": "Coverr License", "rung": "koda"},
        "s1_4": {"provider": "Pexels", "id": "px1", "page": "https://www.pexels.com/video/1/", "licence": "Pexels License",
                 "query": "aerial logistics facility vans", "rung": "stock"}})
    _w(j / "build" / "stock_exchange.json", {"requests": {"J_s0_0": {"beat": "s0_0", "kind": "explainer", "query": "city council voting"}}})
    o = bp.lookup(j, "long")
    assert o["s0_0"]["prompt"].startswith("[stock search \u00b7 asked of Koda] city council voting")
    assert "koda:Coverr \u00b7 https://coverr.co/s?q=x \u00b7 Coverr License" in o["s0_0"]["prompt"]
    assert o["s1_4"]["prompt"].startswith("[stock search] aerial logistics facility vans") and o["s1_4"]["by"] == "stock search (Pexels)"


def test_stock_without_recorded_query_says_so(tmp_path):
    j = tmp_path
    _w(j / "short" / "provenance.json", {"b1": {"rung": "stock"}})
    _w(j / "short" / "stock" / "pick.json", {"b1": [{"id": "pb9", "src": "Pixabay", "page": "https://pixabay.com/v/9"}]})
    o = bp.lookup(j, "short")["b1"]
    assert o["prompt"].startswith("[stock] no search query was recorded for this beat") and "Pixabay Content License" in o["prompt"]


def test_source_moment_and_chart_spec(tmp_path):
    j = tmp_path
    _w(j / "build" / "provenance.json", {"s1_0": {"rung": "source"}, "s2_0": {"rung": "chart"}})
    _w(j / "plan.json", {"sections": [{"id": "s1", "visuals": [
        {"id": "s1_0", "source_visual": {"start": 61.5, "end": 64.0, "why": "the vote tally on screen"}},
        {"id": "s2_0", "type": "chart", "chart": {"kind": "bar", "values": [2.65, 2.80]}}]}]})
    o = bp.lookup(j, "long")
    assert o["s1_0"]["prompt"] == "[source moment] 61.5s\u201364.0s of the source video: the vote tally on screen"
    assert o["s2_0"]["prompt"].startswith("[chart spec] {\"kind\": \"bar\"")


def test_ui_shows_prompt_and_honest_defect_button():
    root = Path(__file__).resolve().parents[1] / "app" / "static"
    idx = (root / "index.html").read_text(encoding="utf-8"); beat = (root / "beat.html").read_text(encoding="utf-8")
    assert 'id="scr_prompt"' in idx and "Prompt / query (" in idx
    assert "(interview videos only)" in idx and "d.interview===false" in idx
    assert "Prompt / query that made it" in beat


def test_edit_beats_reports_interview_flag(monkeypatch, tmp_path):
    import server
    from studio import edit
    class J: dir = tmp_path; state = {}
    monkeypatch.setattr(server.studio, "job", lambda jid: J())
    monkeypatch.setattr(edit, "beats", lambda d, *a, **k: {"kind": "short", "beats": []})
    monkeypatch.setattr(edit, "_iv", lambda d: False)
    d = server.app.test_client().get("/api/jobs/x/edit/beats").get_json()
    assert d["interview"] is False
