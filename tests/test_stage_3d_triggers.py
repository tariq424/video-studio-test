"""Owner 2026-12-02: STAGE builds 3D for action beats (not only figures), a scene per sentence, and pictures move as Atlas
plates instead of the CPU depth parallax."""
import json
from pathlib import Path

from studio import atlas_beats, rung_walk, stage_rung, scene_beats, camera_moves


def test_action_lines_trigger_stage_first(monkeypatch):
    from studio import postmortem   # live postmortem demotions (e.g. a failing Meta rung) reorder the walk: not this test's concern
    monkeypatch.setattr(postmortem, "demoted", lambda cfg=None: set())
    for line in ("The plane took off at dawn.", "Workers are hauling seaweed onto the boat.", "The wings sweep down and forward."):
        assert atlas_beats.action(line), line
        w = rung_walk.walk_names(line)   # owner 2026-12-04 eve: Rapier and .js (atlas STAGE = "blender", three.js, motion) first
        assert w[:3] == ["physics_react", "blender", "threejs"], (line, w[:5])
        # 2026-12-10: drawn motion is the floor - after every picture rung, never in the front group
        assert all(w.index("motion") > w.index(n) for n in ("grok", "ai_image", "static_image") if n in w), w
    assert not atlas_beats.action("Moody's sees a shortfall.")


def test_sentences_join_short_ones_and_time_by_words():
    s = stage_rung.sentences("Birds fly. That is lift and it matters a lot. The tail steers and brakes the bird.")
    assert s == ["Birds fly. That is lift and it matters a lot.", "The tail steers and brakes the bird."]
    t = stage_rung.timed_sentences("One two three four five. Six seven eight nine ten.", 10.0)
    assert t == [("One two three four five.", 0.0, 5.0), ("Six seven eight nine ten.", 5.0, 10.0)]


def test_render_sequence_writes_one_style_per_sentence(tmp_path, monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        slug = cmd[cmd.index("--style") + 1]
        seen["src"] = (stage_rung.KIT / "atlas" / "styles" / f"{slug}.js").read_text(encoding="utf-8")
        Path(cmd[cmd.index("--video") + 1]).write_bytes(b"x" * 20000)

        class R: returncode = 0; stdout = ""; stderr = ""
        return R()

    monkeypatch.setattr(stage_rung.procs, "run_tree", fake_run)   # 2026-12-16: renders kill their whole tree at the deadline
    sc = {"look": "glass", "kicker": "", "title": "", "line": "", "camera": "dolly",
          "objects": [{"kind": "box", "label": "", "color": "", "at": [0, 0], "size": "m", "enter": 0.3, "motion": "rise"}]}
    parts = [("A.", 0.0, 4.0), ("B.", 4.0, 9.0), ("C.", 9.0, 12.0)]
    out, scenes = stage_rung.render_sequence({}, parts, tmp_path / "v.mp4", look="clay", title="CLAY", kicker="STAGE STYLE",
                                             log=lambda m: None, scenes=[sc, None, sc])
    assert out and out.exists()
    src = seen["src"]
    assert src.count("window.STAGE_CONTENT = ") == 2          # the sentence with no scene keeps the one before on screen
    seq = json.loads(src.split("window.STAGE_SEQUENCE = ")[1].rstrip(";\n "))
    assert seq == [{"start": 0.0, "end": 9.0}, {"start": 9.0, "end": 12.0}]
    assert '"look": "clay"' in src and '"title": "CLAY"' in src


def test_rack_is_a_scene_kind():
    assert "rack" in scene_beats.KINDS


def test_subshot_moves_map_to_atlas_moves():
    for m in camera_moves.ROTATION:
        assert camera_moves.ATLAS_MOVE.get(m) in stage_rung.PLATE_MOVES, m


def test_skin_replaces_drawn_standins_and_keeps_two_props():
    sc = {"look": "neon", "objects": [
        {"kind": "extrude", "label": "Wing", "at": [0, 0]}, {"kind": "path", "label": "Airflow", "at": [0.1, 0]},
        {"kind": "arrow", "label": "Lift", "at": [0.2, 0]}, {"kind": "ring", "label": "x", "at": [0.3, 0]},
        {"kind": "screen", "label": "Lift", "text": "40%", "at": [0.1, 0]}]}
    c = stage_rung.with_skin(sc, {"name": "wing", "motion": "flap"})
    kinds = [o["kind"] for o in c["objects"]]
    assert kinds == ["skin", "screen"]   # owner 2026-12-02: no arrows, paths or rings beside a Flow subject; a figure stays
    assert c["objects"][0]["enter"] == 0.0 and c["objects"][0]["skin"] == "wing" and c["objects"][0]["motion2"] == "flap"
    assert all(o["label"] == "" for o in c["objects"]) and all(abs(o["at"][0]) >= 0.5 for o in c["objects"][1:])


def test_skin_for_picks_by_words_then_keeps_the_previous():
    sk = [{"name": "wing", "words": ["wing"]}, {"name": "eagle", "words": ["eagle", "soar"]}]
    assert stage_rung.skin_for(sk, "Eagles soar on warm air")["name"] == "eagle"
    assert stage_rung.skin_for(sk, "That is thrust.", prev=sk[1])["name"] == "eagle"
    assert stage_rung.skin_for(sk, "That is thrust.")["name"] == "wing"


def test_blender_never_a_fall_through():
    # owner 2026-12-04 eve: a beat that doesn't ask for a dynamic scene gets a static picture, not a forced Blender plate
    assert "blender" not in rung_walk.walk_names("He sat with his mother in the kitchen and talked about forgiveness.")
