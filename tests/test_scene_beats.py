"""Owner 2026-11-30: "The Style Card is a visual grammar (how things look), not a set design (what things are)." The STAGE
rung writes a scene of the story's own objects and picks a look by context; the old fill-in sets are only the fallback."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import scene_beats as sb, stage_rung  # noqa: E402

TPL = Path(__file__).resolve().parents[1] / "app" / "studio" / "stage_kit" / "templates" / "scene-beat.js"


def test_the_look_owns_no_objects():
    src = TPL.read_text(encoding="utf-8")
    looks = src[src.index("const LOOKS = {"):src.index("const LOOKNAME")]
    for prop in ("bottle", "beaker", "jar", "book", "vessel", "pour"):
        assert prop not in looks.lower()
    assert all(f"{k}:" in looks for k in sb.LOOKS)


def test_clean_keeps_the_storys_objects_and_drops_what_cannot_be_drawn():
    raw = {"look": "glass", "title": "Truth from fragments", "line": "The flight landed and the rest is still being assembled from many scattered fragments of reporting",
           "objects": [{"kind": "fragments", "into": "airliner", "label": "The flight", "at": [0, 0], "size": "l"},
                       {"kind": "screen", "text": "7500", "at": [-0.8, 0]},
                       {"kind": "screen", "text": "9999", "at": [0.8, 0]},                  # a number nobody said: dropped
                       {"kind": "beaker", "label": "FRAGMENTS"},                            # not a kind: dropped, not replaced
                       {"kind": "path", "points": [[-1, 0, 0.9], [1, 0, 0.1]]}]}
    out = sb.clean(raw, 7.0, "squawk 7500 then the flight landed")
    kinds = [o["kind"] for o in out["objects"]]
    assert kinds == ["fragments", "screen", "path"] and out["objects"][1]["text"] == "7500"
    assert out["line"].endswith("…") and " ".join(out["line"][:-1].split()) in raw["line"]   # cut at a word, never mid-word


def test_portrait_keeps_objects_inside_the_tall_frame():
    out = sb.clean({"objects": [{"kind": "globe", "at": [1, 0]}]}, 6.0, "", portrait=True)
    assert out["objects"][0]["at"][0] == 0.7


def test_nothing_drawable_raises_so_the_fill_in_fallback_runs():
    try:
        sb.clean({"objects": [{"kind": "bottle"}]}, 6.0, "")
        assert False
    except ValueError:
        pass


def test_the_stage_rung_tries_the_scene_first_and_keeps_the_old_sets_as_fallback():
    src = (Path(stage_rung.__file__)).read_text(encoding="utf-8")
    a, b = src.index("scene_beats.system("), src.index("if content is None:")
    assert a < b and "clean_glass(" in src[b:] and 'tpl = "scene-beat"' in src
    assert (TPL.parent / "glass-beat.js").exists() and (TPL.parent / "paper-beat.js").exists()


def test_the_prompt_names_every_look_and_forbids_stand_in_props():
    s = sb.system(6.0, False, "glass")
    assert all(f'"{k}"' in s for k in sb.LOOKS) and "stand-in prop" in s and 'previous shot used "glass"' in s


ATLAS = TPL.parent / "scene-atlas.js"


def test_each_look_uses_its_reference_rig_on_the_atlas_runtime():
    src = ATLAS.read_text(encoding="utf-8")
    for look, marker in (("glass", "glass-light.js"), ("paper", "paper-pop-up.js"), ("blueprint", "blueprint-build.js"),
                         ("clay", "soft-clay.js"), ("neon", "neon-sign.js"), ("model", "white-model.js")):
        assert marker in src and f"LOOKNAME === '{look}'" in src or look == "model"
    assert "KA.mirrorFloor" in src and "KA.skyLight" in src and "bloom: 0.75" in src      # the neon floor, the sky light, the bloom
    assert "registerStyle(" in src


def test_crossing_lines_move_beside_the_subject_not_behind_it():
    src = ATLAS.read_text(encoding="utf-8")
    assert "free space beside it" in src and "world.updateMatrixWorld(true)" in src


def test_the_stage_rung_renders_scenes_on_the_atlas_player():
    src = Path(stage_rung.__file__).read_text(encoding="utf-8")
    i = src.index('elif tpl == "scene-beat" and cfg.get("stage_scene_atlas", True):')
    assert "scene-atlas.js" in src[i:i + 5000] and "atlas/player.html" in src[i:i + 5000]


def test_the_blueprint_look_is_a_drawing():
    src = ATLAS.read_text(encoding="utf-8")
    i = src.index("LOOKNAME === 'blueprint') {")
    bp = src[i:src.index("} else if (LOOKNAME === 'clay')", i)]
    assert "EdgesGeometry" in bp and "opacity: 0.07" in bp and "m.castShadow = false" in bp and "GreaterDepth" not in bp
    assert "dimension lines" in src and "title block" in src and "looking down onto the sheet" in src


def test_designed_renders_are_never_cropped_by_punch_ins():
    from studio import cutting
    data = {"beats": [{"dur": 12.0, "bgs": [{"type": "video", "src": "vid/s2_0.mp4", "tag": "GENERATED · BLENDER", "from": 0},
                                            {"type": "video", "src": "vid/px1.mp4", "from": 6.0}]}]}
    cutting.split(data, 4.0, lambda src: 6.0, log=lambda m: None)
    chart = [b for b in data["beats"][0]["bgs"] if b["src"] == "vid/s2_0.mp4"]
    stock = [b for b in data["beats"][0]["bgs"] if b["src"] == "vid/px1.mp4"]
    assert len(chart) == 1 and "punch" not in chart[0] and len(stock) >= 1


def test_a_place_is_built_as_a_room_and_no_invented_screen_or_figure_stands_in_it():
    """2026-12-09 (Taylor s1_4): "a stone temple floor ... torchlight" came out as a clay sweep, a cut-out pillar and a "16"
    screen. A place is one room object (floor, pattern, walls, columns, light from the prompt); a screen, number or symbol
    stays only when the prompt shows one; no figure screen is added; no water under a room."""
    from studio import scene_beats as sb
    idea = ("A stone temple floor with an inlaid geometric pattern, concentric circles, torchlight across the stones. "
            "Sixteen pillars by the sea.")
    raw = {"look": "clay", "objects": [{"kind": "screen", "text": "16"}, {"kind": "gauge", "value": 0.5},
                                       {"kind": "room", "floor": "stone", "pattern": "circles", "walls": "stone", "columns": "twisted",
                                        "light": "torch", "at": [0.7, 0.4], "label": "Temple"},
                                       {"kind": "room", "floor": "wood"}, {"kind": "lathe", "profile": [[0.3, 0], [0.2, 1]]}]}
    c = sb.clean(raw, 6, idea)
    kinds = [o["kind"] for o in c["objects"]]
    assert kinds == ["room", "lathe"] and c.get("room")
    r = c["objects"][0]
    assert (r["floor"], r["pattern"], r["walls"], r["columns"], r["light"]) == ("stone", "circles", "stone", "twisted", "torch")
    assert r["at"] == [0.0, 0.0] and r["label"] == ""
    c2 = sb.clean({"objects": [{"kind": "room", "floor": "lava", "light": "laser"}, {"kind": "screen", "text": "ON"}]}, 6,
                  "A control room with a big screen on the wall")
    assert [o["kind"] for o in c2["objects"]] == ["room", "screen"] and "floor" not in c2["objects"][0]
    assert "room" in sb.KINDS and "PLACE" in sb.system(6, False)


def test_the_atlas_template_builds_the_room_and_takes_the_look_set_away():
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "app" / "studio" / "stage_kit" / "templates" / "scene-atlas.js").read_text(encoding="utf-8")
    for bit in ("room: (g, o) =>", "const ROOM = OBJ.find", "!bareLook.has(c) && c.isMesh", "PointLight('#ff9a3c'", "'twisted'"):
        assert bit in js, bit
