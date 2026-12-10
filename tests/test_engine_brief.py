"""Owner 2026-12-09: the Director rewrites a beat's visual prompt into a literal build list for the 3D engine it goes to, and
after a rejected render rewrites it once more with the 3D check's reason; only a second rejection drops to the next rung.
Also job 20261209_164758 b8: "a film production monitor ... in a dim editing room" got a bare room and no monitor."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from studio import engine_prompt, scene_beats, rung_walk  # noqa: E402


def test_the_room_is_built_only_when_the_shot_is_the_place():
    assert engine_prompt.place_is_subject("A stone temple floor with an inlaid geometric pattern, torchlight")
    assert engine_prompt.place_is_subject("A control room with a big screen on the wall")
    b8 = ("A film production monitor showing a hybrid animation: a 3D wireframe overlay transforming into a richly textured "
          "anime scene, seen from a low angle in a dim editing room")
    assert not engine_prompt.place_is_subject(b8)
    raw = {"look": "neon", "objects": [{"kind": "room", "floor": "stone"}, {"kind": "sphere", "color": "blue"},
                                       {"kind": "ring", "color": "teal"}]}
    c = scene_beats.clean(raw, 6, b8 + " Claude is the director", idea=b8)
    kinds = [o["kind"] for o in c["objects"]]
    assert "room" not in kinds and not c.get("room") and "sphere" in kinds


class _LLM:
    asked = []
    answer = "MAIN: a tall glowing blue box for the monitor\nSUPPORT: a thin wire ring around it"
    def __init__(self, *a, **k): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def chat(self, system, user, max_tokens=0):
        _LLM.asked.append(user); return _LLM.answer


def test_rewrite_names_the_engine_the_place_rule_and_the_check_reason(monkeypatch):
    from studio import llm
    monkeypatch.setattr(llm, "LLM", _LLM); engine_prompt._CACHE.clear(); _LLM.asked.clear()
    b = engine_prompt.rewrite({}, "stage", "A film production monitor in a dim editing room", "vo")
    assert b.startswith("MAIN:") and "NO room" in _LLM.asked[-1]
    engine_prompt.rewrite({}, "stage", "A stone temple floor with an inlaid pattern", "vo", feedback="bad 3D render: bare floor")
    assert "room shell" in _LLM.asked[-1] and "REJECTED" in _LLM.asked[-1] and "bare floor" in _LLM.asked[-1]
    _LLM.answer = "NO FIT"
    assert engine_prompt.rewrite({}, "threejs", "a quote on a page", "vo") == ""
    assert engine_prompt.rewrite({"engine_brief_on": False}, "stage", "x", "vo") == ""
    _LLM.answer = "MAIN: a tall glowing blue box for the monitor\nSUPPORT: a thin wire ring around it"


def _walk(tmp_path, monkeypatch, verdicts, name="blender"):
    from studio import render_gate
    clip = tmp_path / "c.mp4"; clip.write_bytes(b"x" * 100)
    ctx = {"cfg": {}, "visual": {"prompt": "a temple floor"}, "work": str(tmp_path)}
    calls, seen = [], []
    def attempt(n):
        calls.append(n); seen.append(ctx.get("engine_feedback"))
        return "fired", "STAGE scene", {"clip": str(clip), "_ctx": ctx}
    v = iter(verdicts)
    monkeypatch.setattr(render_gate, "check", lambda *a, **k: next(v))
    got = rung_walk.climb("s1_4", "vo", "vo", attempt, lambda *_: None, names=[name, "card"])
    return got, calls, seen


def test_a_rejected_3d_render_is_rebriefed_and_rendered_once_more(tmp_path, monkeypatch):
    got, calls, seen = _walk(tmp_path, monkeypatch, [(False, "bad 3D render: nothing clear to see (bare floor)"), (True, "")])
    assert got == "blender" and calls == ["blender", "blender"]
    assert seen == [None, "bad 3D render: nothing clear to see (bare floor)"]


def test_a_second_rejection_drops_to_the_next_rung(tmp_path, monkeypatch):
    got, calls, _ = _walk(tmp_path, monkeypatch, [(False, "bad 3D render: x"), (False, "bad 3D render: y"), (True, "")])
    assert calls == ["blender", "blender", "card"] and got == "card"


def test_a_flat_picture_rung_is_not_rebriefed(tmp_path, monkeypatch):
    got, calls, _ = _walk(tmp_path, monkeypatch, [(False, "bad render: mostly big text, no scene"), (True, "")], name="ai_image")
    assert calls == ["ai_image", "card"]


def test_a_narration_figure_is_not_forced_onto_a_screen_the_idea_does_not_show():
    # job 20261210_010852 b8: "16" from the narration put a big screen over the house the shot was about
    raw = {"look": "model", "objects": [{"kind": "building", "label": "House"}, {"kind": "box"}]}
    house = "An aerial view of a quiet suburban street of houses at night"
    c = scene_beats.clean(raw, 6, "Kent says 16 officers reported the same symptoms", idea=house)
    assert "screen" not in [o["kind"] for o in c["objects"]]
    c = scene_beats.clean(raw, 6, "Kent says 16 officers reported the same symptoms", idea="A big screen showing the count of officers")
    assert any(o["kind"] == "screen" and "16" in o.get("text", "") for o in c["objects"])
