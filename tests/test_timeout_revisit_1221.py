"""Owner 2026-12-21: "why so many three.js jobs failed? it timed out then you could have moved on to the next beat and revisited?"
A timeout is never retried on the spot; the walk moves on and the timed-out rung gets one more try later (before the floor in
the shared ladder, after every beat is walked in the conveyor). Also: the smoother diorama-v2 style with more props."""
import json

from app.studio import rung_guard, rung_walk, conveyor, threejs_beat


class _Guard:
    job_dir = None
    beat_id = ""

    def blocked(self, name): return None
    def transient(self, why): return True
    def record(self, *a): return None


def test_a_timeout_is_not_retried_inline(monkeypatch):
    monkeypatch.setattr(rung_guard, "RETRY_PAUSE", 0, raising=False)
    calls, lines = [], []
    def call():
        calls.append(1); return ("failed", "timed out after 60 s", None)
    rung_guard.run(_Guard(), "threejs", call, lambda r: r[0], lambda r: r[1], lines.append, "  b1: ")
    assert len(calls) == 1 and any("revisit pass" in l for l in lines)


def test_a_passing_non_timeout_failure_still_gets_its_one_retry(monkeypatch):
    monkeypatch.setattr(rung_guard, "RETRY_PAUSE", 0, raising=False)
    calls = []
    def call():
        calls.append(1); return ("failed", "HTTP 503 from the server", None)
    rung_guard.run(_Guard(), "threejs", call, lambda r: r[0], lambda r: r[1], lambda *_: None, "  b1: ")
    assert len(calls) == 2


def test_climb_moves_on_and_revisits_the_timed_out_rung_before_the_card():
    calls, lines = [], []
    def attempt(n):
        calls.append(n)
        if n == "blender" and calls.count("blender") == 1:
            return "failed", "timed out after 120 s", None
        if n == "blender":
            return "fired", "3D scene", {"clip": ""}
        return "failed", "nothing found", None
    got = rung_walk.climb("s1_0", "vo", "vo", attempt, lines.append, names=["blender", "stock", "card"])
    assert got == "blender" and calls == ["blender", "stock", "blender"]
    assert any("revisiting blender" in l for l in lines)


def test_climb_revisit_that_fails_again_falls_to_the_card():
    calls = []
    def attempt(n):
        calls.append(n)
        if n == "card":
            return "fired", "card", {}
        return "failed", "timed out after 120 s" if n == "blender" else "no", None
    got = rung_walk.climb("s1_0", "vo", "vo", attempt, lambda *_: None, names=["blender", "stock", "card"])
    assert got == "card" and calls == ["blender", "stock", "blender", "card"]


def _come_back(tmp_path, monkeypatch, fires):
    job = tmp_path / "20261221_000001"; conveyor._dir(job).mkdir(parents=True, exist_ok=True)
    clip = job / "build" / "b.mp4"; clip.parent.mkdir(parents=True, exist_ok=True); clip.write_bytes(b"old")
    v = {"id": "s0_0", "stock": "build/b.mp4", "rung_note": "stock"}
    plan = {"x": 1}
    (conveyor._dir(job) / "state.json").write_text(json.dumps({"s0_0": {"rung": "stock", "tries": [
        {"rung": "blender", "ok": False, "why": "blender: passed the 120 s cap"}, {"rung": "stock", "ok": True}]}}), encoding="utf-8")
    monkeypatch.setattr(conveyor, "beats", lambda p: [({}, v)])
    monkeypatch.setattr(conveyor, "_walk_order", lambda *a, **k: ["blender", "stock", "card"])
    monkeypatch.setattr(conveyor, "_planned", lambda *a, **k: None)
    monkeypatch.setattr(conveyor, "slot_secs", lambda *a, **k: {"s0_0": 6.0})
    seen = []
    def beat(cfg, job_, plan_, s, v_, *a, **k):
        seen.append(cfg["conveyor_rungs"]); v_["stock"] = "build/new.mp4"; clip.write_bytes(b"new")
        return {"rung": "blender"} if fires else {"rung": "card", "why": "blender timed out again"}
    monkeypatch.setattr(conveyor, "beat", beat)
    got = conveyor.timeout_come_back({}, job, plan, lambda *_: None)
    state = json.loads((conveyor._dir(job) / "state.json").read_text(encoding="utf-8"))
    return got, v, state["s0_0"], clip, seen


def test_timeout_come_back_keeps_a_fired_retry(tmp_path, monkeypatch):
    got, v, rec, clip, seen = _come_back(tmp_path, monkeypatch, True)
    assert got == 1 and seen == [["blender"]] and rec["rung"] == "blender" and rec["timeout_revisited"]
    assert v["stock"] == "build/new.mp4"


def test_timeout_come_back_puts_the_beat_back_when_the_retry_misses(tmp_path, monkeypatch):
    got, v, rec, clip, seen = _come_back(tmp_path, monkeypatch, False)
    assert got == 0 and rec["rung"] == "stock" and rec["timeout_revisited"]
    assert v["stock"] == "build/b.mp4" and clip.read_bytes() == b"old"


def test_exact_chain_is_only_the_asked_rung():
    some = next(iter(conveyor.RUNGS))
    assert conveyor.chain({"conveyor_exact": True, "conveyor_rungs": [some, "no_such_rung"]}, {}) == [some]


def test_diorama_v2_is_the_default_and_knows_more_props():
    assert threejs_beat.style_of({}) == "diorama2" and threejs_beat.style_of({"threejs_style": "diorama"}) == "diorama"
    assert threejs_beat.style_of({"threejs_style": "nope"}) == "diorama2"
    assert "chip" in threejs_beat.kinds_of("diorama2") and "chip" not in threejs_beat.kinds_of("diorama")
    threejs_beat._checker(threejs_beat.KINDS)({"props": [{"kind": "chart", "trend": "up"}]})
    try:
        threejs_beat._check({"props": [{"kind": "chip"}]})
        assert False, "v1 must refuse v2 kinds"
    except ValueError:
        pass


def test_spec_keeps_the_chart_trend():
    class L:
        def trace(self, *a): return self
        def chat_json(self, *a, check=None, **k):
            j = json.loads(self.answer()); check(j); return j
        def answer(self): return json.dumps({"fit": True, "title": "Chip shares fall", "props": [
            {"kind": "chart", "label": "shares", "trend": "down"}, {"kind": "chip", "label": "chips"}]})
    spec, _ = threejs_beat.spec_for({}, "Chip shares fell sharply today.", 6, lambda *_: None, llm=L())
    assert spec and spec["style"] == "diorama2" and spec["props"][0].get("trend") == "down"


def test_made_by_says_what_made_it_and_how_long(tmp_path):
    from app.studio import made_ledger, edit
    made_ledger.note(tmp_path, "short", "b4", "Google Flow still (b0.jpg) with a camera move, smoke repair", 31.6)
    got = edit._made(tmp_path, "short", "b4", ["AI-made picture"])
    assert got == {"rungs": ["Google Flow still (b0.jpg) with a camera move, smoke repair"], "took": 31.6}
    assert made_ledger.secs_text(30.4) == "30 secs" and made_ledger.secs_text(95) == "1 min 35 secs"


def test_a_bare_generated_tag_is_not_called_wangp():
    from app.studio import edit
    assert edit.rung_label({"type": "video", "src": "public/media/fb/sup_b4_1.mp4", "tag": "GENERATED"}) == "AI-made picture"
    assert edit.rung_label({"type": "image", "src": "stills/s1.jpg", "tag": "GENERATED", "rung": "still"}) == "WanGP still"


def test_explainer_took_comes_from_the_conveyor(tmp_path):
    from app.studio import edit
    f = tmp_path / "build" / "conveyor"; f.mkdir(parents=True)
    (f / "state.json").write_text(json.dumps({"s0_2": {"rung": "stock", "tries": [{"rung": "threejs", "ok": False, "secs": 61},
                                                                                  {"rung": "stock", "ok": True, "secs": 9.2}]}}), encoding="utf-8")
    got = edit._made(tmp_path, "long", "x", ["Stock footage"], conv="s0_2")
    assert got["took"] == 9.2 and got["took_all"] == 70.2


def test_short_ladder_reads_dict_chains(tmp_path):
    from app.studio import edit
    f = tmp_path / "short" / "fallback"; f.mkdir(parents=True)
    (f / "chains.json").write_text(json.dumps({"b4": {"chain": [
        {"rung": "blender", "status": "fired", "reason": "STAGE scene"}, {"rung": "threejs", "status": "failed", "reason": "timed out", "secs": 61},
        {"rung": "motion", "status": "fired", "reason": "motion graphics"}, {"rung": "card", "status": "skipped", "reason": "motion already fired"}]}}),
        encoding="utf-8")
    sl = edit.ladder(tmp_path, "b4", "short")[0]
    assert sl["used"].startswith("motion") and len(sl["failed"]) == 2
    assert any("rejected after it rendered" in w for _, w in sl["failed"]) and not any("{" in w for _, w in sl["failed"])
