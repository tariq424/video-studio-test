"""Owner 2026-12-07: 'some of our content is not legally sourced ... avoid other party videos which could put the channel in
jeopardy'. Another creator's clip: 2-4 s evidence in the portal window, all of them <= 15% of the runtime; the rest is ours."""
import json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from studio import legal_gate, short_variety, source_panels, postmortem  # noqa: E402

CFG = {"legal_sources": True, "legal_clip_max": 4.0, "legal_third_party_share": 0.15, "legal_fill_atlas": False}


def _data(n=3, dur=8.0):
    words = [["sailor", 0.5, 0.9], ["handed", 1.0, 1.3], ["fleet", 5.0, 5.3], ["movements", 5.4, 5.9]]
    return {"beats": [{"id": f"b{i}", "dur": dur, "words": words,
                       "bgs": [{"type": "video", "src": f"vid/{i}.mp4", "from": 0.0, "tag": "SOURCE · Some Channel"}]}
                      for i in range(n)]}


def _no_pool(monkeypatch, pool=()):
    monkeypatch.setattr(short_variety, "_pool", lambda job, pub: list(pool))
    monkeypatch.setattr(short_variety, "_place", lambda it, pub: short_variety._dest(it, pub))


def test_a_long_source_shot_becomes_4s_evidence_in_the_portal_then_ours(tmp_path, monkeypatch):
    _no_pool(monkeypatch, [{"src": "fleet.jpg", "root": tmp_path, "type": "image", "tag": "GENERATED", "kind": "explainer",
                            "words": {short_variety._stem("fleet")}}])
    d = _data(n=1, dur=8.0); CFG2 = dict(CFG, legal_third_party_share=1.0)
    done = []
    cut = legal_gate.enforce(d, tmp_path / "pub", tmp_path, CFG2, lambda *_: None, done)
    bgs = d["beats"][0]["bgs"]
    assert cut == 4.0 and bgs[0]["fit"] == "portal" and bgs[1]["from"] == 4.0 and bgs[1]["src"].endswith("fleet.jpg")
    assert ("b0", "legal-source") in [(b, c) for b, c, _ in done]
    assert legal_gate.enforce(d, tmp_path / "pub", tmp_path, CFG2, lambda *_: None) == 0.0   # idempotent on the next guard pass


def test_third_party_share_caps_the_whole_video_and_nothing_fitting_gives_a_headline(tmp_path, monkeypatch):
    _no_pool(monkeypatch)
    d = _data(n=5, dur=8.0)                       # 40 s runtime -> 6 s of third-party footage in all
    legal_gate.enforce(d, tmp_path / "pub", tmp_path, CFG, lambda *_: None)
    third = sum((b["bgs"][1]["from"] if len(b["bgs"]) > 1 else b["dur"]) for b in d["beats"] if legal_gate.third_party(b["bgs"][0]))
    assert third <= 6.0 + 1e-6
    fills = [bg for b in d["beats"] for bg in b["bgs"] if bg.get("legal_fill")]
    assert fills and all(bg["type"] == "graphic" and bg["g"]["kind"] == "headline" for bg in fills)


def test_own_footage_and_the_switch_are_exempt(tmp_path, monkeypatch):
    _no_pool(monkeypatch)
    d = _data(n=1)
    assert legal_gate.enforce(d, tmp_path, tmp_path, dict(CFG, legal_sources=False)) == 0.0
    (tmp_path / "src").mkdir(); (tmp_path / "src" / "meta.json").write_text('{"own_footage": true}', encoding="utf-8")
    assert legal_gate.enforce(d, tmp_path, tmp_path, CFG) == 0.0 and len(d["beats"][0]["bgs"]) == 1


def test_manifest_archives_every_shot_and_stock_licenses(tmp_path):
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "footage.json").write_text(json.dumps({"picked": {"s1": [{"file": "clips/px_1.mp4", "src": "pexels",
        "license": "Pexels License", "page": "https://www.pexels.com/video/1/"}]}}), encoding="utf-8")
    d = {"beats": [{"id": "s1", "dur": 10.0, "bgs": [
        {"type": "video", "src": "vid/px_1.mp4", "from": 0.0, "tag": "STOCK · PEXELS"},
        {"type": "video", "src": "vid/a.mp4", "from": 6.0, "tag": "SOURCE · X", "side_credit": "Clip: X · YouTube"}]}]}
    rec = legal_gate.manifest(d, tmp_path, tmp_path, "explainer")
    assert rec["shots"][0]["license"]["license"] == "Pexels License"
    assert rec["shots"][1]["kind"] == "third-party evidence" and rec["third_party_secs"] == 4.0
    assert "explainer" in json.loads((tmp_path / "licenses.json").read_text(encoding="utf-8"))


def test_source_panels_ignore_a_channel_badge_and_cap_the_walk():
    """India job 2026-12-07: a 'KAY RATED' badge on every frame read as a graphic -> ~1 h of vision reads."""
    class R(source_panels.Reader):
        def __init__(self): self.cache, self.reads, self.dirty = {}, 0, False
        def at(self, s):
            self.reads += 1; self.cache.setdefault(f"{s:.1f}", "KAY RATED"); return "KAY RATED"
    r = R()
    pieces, dropped = source_panels.best_plan(r, 100.0, 9.0, [["credit", 1.0, 1.5]], 0.0, [], 5000.0)
    assert sum(e - a for a, e in pieces) >= 8.9 and r.reads <= 10


def test_postmortem_reads_walk_route_and_precheck_lines():
    log = "\n".join([
        "[10:00:00]   precheck grok: FAILED - Grok clips and stills: login_wall (x); skipped, next rung",
        "[10:01:00]   b1: stock: failed: nothing suitable",
        "[10:02:00]   b1: grok: fired: still",
    ])
    got = postmortem.scan(log)
    assert sorted(f["rung"] for f in got["failures"]) == ["grok", "stock"] and got["fired"] == {"grok": 1}


def test_end_card_badge_never_cut_mid_word():
    """Gemini judge 2026-12-07 India Short: 'DEFENCE LEAKS · CONDENSE'."""
    from studio.short import fit_badge
    assert fit_badge("DEFENCE LEAKS · CONDENSED") == "DEFENCE LEAKS"
    assert fit_badge("MOONSHOTS #293 · CONDENSED") == "MOONSHOTS #293"
    assert fit_badge("AI · CONDENSED") == "AI · CONDENSED"
    assert fit_badge("A VERY LONG SERIES NAME THAT GOES ON") == "A VERY LONG SERIES NAME"


def test_a_sentence_the_next_beat_repeats_leaves_the_earlier_beat():
    """Gemini judge 2026-12-07 India Short 2:39: the punch-up line closed b9 and was all of b10."""
    from studio.short import dedupe_beats
    s = [{"id": "b9", "vo": "Culture is the problem. So it's not the plan that's the problem \u2014 it's the plan to have a plan.",
          "punchline": "So it's not the plan that's the problem \u2014 it's the plan to have a plan."},
         {"id": "b10", "vo": "So it's not the plan that's the problem\u2014it's the plan to have a plan."},
         {"id": "b11", "vo": "Follow for more.", "cta": {}}]
    assert dedupe_beats(s, lambda *_: None) == 1
    assert s[0]["vo"] == "Culture is the problem." and "punchline" not in s[0] and s[1]["vo"].startswith("So it's")


def test_the_legal_gate_has_the_last_word_after_the_short_cutaways(tmp_path, monkeypatch):
    """2026-12-09: the Taylor McMahon Short kept 20-30 s JRE shots - a cutaway with a face made short_variety._uncut take out
    the legal gate's fills too, and the source ran whole again. The guard runs the gate again after the cutaways."""
    _no_pool(monkeypatch, [{"src": "fleet.jpg", "root": tmp_path, "type": "image", "tag": "GENERATED", "kind": "explainer",
                            "words": {short_variety._stem("fleet")}}])
    d = _data(n=1, dur=8.0); CFG2 = dict(CFG, legal_third_party_share=1.0)
    legal_gate.enforce(d, tmp_path / "pub", tmp_path, CFG2, lambda *_: None, [])
    for bg in d["beats"][0]["bgs"]:
        if bg.get("legal_fill"): bg["src"] = "media/xa/" + bg["src"]   # the Short's fills live in media/xa/
    short_variety._uncut(d["beats"][0])                                # what the face rule did
    assert len(d["beats"][0]["bgs"]) == 1                              # the source runs whole again ...
    assert legal_gate.enforce(d, tmp_path / "pub", tmp_path, CFG2, lambda *_: None, []) == 4.0   # ... and is cut back
    src = (ROOT / "app" / "studio" / "beat_smoke.py").read_text(encoding="utf-8")
    assert src.index("short_variety.cutaways(") < src.index("legal gate (last word)")


def test_own_video_lifts_every_source_rule(tmp_path, monkeypatch):
    """owner 2026-12-09: the source inclusion rule does not apply when "This is my own video" is checked - no cap, no PIP,
    no evidence-only. The gate's last word, the planner ladder and the card-still fallback all honour it."""
    from studio import roadmap
    (tmp_path / "src").mkdir(); (tmp_path / "src" / "meta.json").write_text('{"own_footage": true}', encoding="utf-8")
    d = _data(n=1, dur=20.0)
    assert legal_gate.enforce(d, tmp_path / "pub", tmp_path, dict(CFG, legal_third_party_share=1.0), lambda *_: None, []) == 0.0
    assert len(d["beats"][0]["bgs"]) == 1                              # his shot stays whole
    assert roadmap._legal(tmp_path) is False
    assert roadmap.legal_head(["grok", "card"], tmp_path)[0] == "source"
    other = tmp_path / "other"; (other / "src").mkdir(parents=True)
    (other / "src" / "meta.json").write_text('{"own_footage": false}', encoding="utf-8")
    monkeypatch.setattr("studio.config.load", lambda: {"legal_sources": True})
    assert roadmap.legal_head(["grok"], other)[:2] == ["archive", "source"]


def test_faces_from_free_media_are_planned_kept_and_never_pulled_out(tmp_path, monkeypatch):
    """owner 2026-12-09: "you CAN use faces if you pull them from free media like DVIDS ... at the plan state and silently
    dropped if not found". A people ask searches DVIDS in the plan; a DVIDS / Commons clip with a face passes the stock people
    ban and stays as a Short cutaway; no DVIDS hit -> nothing, no error."""
    from studio import open_sources as os_, extra_footage, dvids, footage
    assert os_.wants_people({"ask": "US Navy sailors on deck", "generic": ""}) and os_.wants_people({"person": "Jim Mattis"})
    assert not os_.wants_people({"ask": "a tanker at sea", "generic": "a container port"})
    monkeypatch.setattr(dvids, "_api_key", lambda: "k")
    monkeypatch.setattr(os_, "_commons_search", lambda q, kind: [])
    monkeypatch.setattr(extra_footage, "dvids", lambda q, o, log, key, *a, **k: [
        {"file": "https://d/v.mp4", "page": "https://www.dvidshub.net/video/1", "desc": "Sailors man the rails. USS Example",
         "author": "Navy Media", "w": 1920, "h": 1080, "dur": 30.0}])
    got = os_._search_backup({"ask": "US Navy sailors man the rails", "generic": "sailors on a warship", "kind": "video"})
    assert got and got[0]["src"] == "DVIDS" and got[0]["license"] == "pd"
    monkeypatch.setattr(extra_footage, "dvids", lambda *a, **k: [])
    assert os_._search_backup({"ask": "sailors", "generic": "", "kind": "video"}) == []
    src = (ROOT / "app" / "studio" / "footage.py").read_text(encoding="utf-8")
    assert "not open_lic and cfg.get(\"stock_ban_people\"" in src
    assert short_variety._open({"side_credit": "Clip: Navy Media · DVIDS", "type": "video"})
    assert not short_variety._open({"side_credit": "Clip: JRE · YouTube", "tag": "SOURCE", "type": "video"})
    monkeypatch.setattr(short_variety, "_has_face", lambda p: True)
    b = {"id": 1, "bgs": [{"type": "video", "src": "media/src.mp4", "tag": "SOURCE", "from": 0},
                          {"type": "video", "src": "media/xa/explainer_v.mp4", "from": 3, "side_credit": "Clip: Navy · DVIDS", "cut": True}]}
    d = {"beats": [b], "w": 1080, "h": 1920}
    (tmp_path / "short").mkdir()
    short_variety.cutaways(d, tmp_path / "short", tmp_path, lambda *_: None, [])
    assert any("/xa/" in bg["src"] for bg in b["bgs"])   # the DVIDS face stays
