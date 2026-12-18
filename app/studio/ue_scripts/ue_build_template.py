"""Runs INSIDE Unreal Editor (-ExecutePythonScript). Builds the route_flythrough template once:
  /Game/VS/Materials/M_MapUnlit   unlit, TextureSampleParameter2D "MapTex" -> emissive
  /Game/VS/Materials/M_Glow       unlit, VectorParameter "Color" -> emissive
  /Game/VS/Templates/RouteMap     an empty level with an unbound post-process volume (fixed exposure, no motion blur)
                                  and the 1 km map plane (actor label "MapPlane")
Progress goes to the status file in VS_UNREAL_STATUS (one JSON per line); the editor quits at the end.
Written against the UE 5.3-5.5 Python API; every call that changed between versions has a fallback."""
import json, os, traceback
import unreal

STATUS = os.environ.get("VS_UNREAL_STATUS", "")
LEVEL = os.environ.get("VS_UNREAL_TEMPLATE", "/Game/VS/Templates/RouteMap")
MAT_DIR = "/Game/VS/Materials"


def status(stage, msg=""):
    unreal.log(f"VSUNREAL {stage} {msg}")
    if STATUS:
        with open(STATUS, "a", encoding="utf-8") as fh: fh.write(json.dumps({"stage": stage, "msg": msg}) + "\n")


def quit_editor():
    try: unreal.SystemLibrary.quit_editor()
    except Exception: unreal.SystemLibrary.execute_console_command(None, "QUIT_EDITOR")


def make_material(name, build):
    path = f"{MAT_DIR}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(path): unreal.EditorAssetLibrary.delete_asset(path)
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    mat = tools.create_asset(name, MAT_DIR, unreal.Material, unreal.MaterialFactoryNew())
    mat.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_UNLIT)
    build(mat)
    unreal.MaterialEditingLibrary.recompile_material(mat)
    unreal.EditorAssetLibrary.save_asset(path)
    return mat


def map_mat(mat):
    mel = unreal.MaterialEditingLibrary
    ts = mel.create_material_expression(mat, unreal.MaterialExpressionTextureSampleParameter2D, -400, 0)
    ts.set_editor_property("parameter_name", "MapTex")
    ts.set_editor_property("texture", unreal.load_asset("/Engine/EngineResources/DefaultTexture.DefaultTexture"))
    mel.connect_material_property(ts, "RGB", unreal.MaterialProperty.MP_EMISSIVE_COLOR)


def glow_mat(mat):
    mel = unreal.MaterialEditingLibrary
    vp = mel.create_material_expression(mat, unreal.MaterialExpressionVectorParameter, -400, 0)
    vp.set_editor_property("parameter_name", "Color")
    vp.set_editor_property("default_value", unreal.LinearColor(1.0, 0.55, 0.08, 1.0))
    mel.connect_material_property(vp, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)


def new_level(path):
    les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    if unreal.EditorAssetLibrary.does_asset_exist(path): unreal.EditorAssetLibrary.delete_asset(path)
    if not les.new_level(path): raise RuntimeError(f"new_level({path}) failed")
    return les


def main():
    status("loaded", unreal.SystemLibrary.get_engine_version())
    make_material("M_MapUnlit", map_mat)
    make_material("M_Glow", glow_mat)
    status("materials")
    les = new_level(LEVEL)
    eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    ppv = eas.spawn_actor_from_class(unreal.PostProcessVolume, unreal.Vector(0, 0, 0))
    ppv.set_actor_label("FixedExposure")
    ppv.set_editor_property("unbound", True)
    s = ppv.get_editor_property("settings")
    for k, v in (("auto_exposure_method", unreal.AutoExposureMethod.AEM_MANUAL), ("auto_exposure_bias", 0.0),
                 ("auto_exposure_apply_physical_camera_exposure", False), ("motion_blur_amount", 0.0),
                 ("bloom_intensity", 0.4), ("vignette_intensity", 0.25)):
        try:
            s.set_editor_property("override_" + k, True); s.set_editor_property(k, v)
        except Exception as e:
            unreal.log_warning(f"VSUNREAL post-process {k}: {e}")
    ppv.set_editor_property("settings", s)
    plane = eas.spawn_actor_from_class(unreal.StaticMeshActor, unreal.Vector(0, 0, 0))
    plane.set_actor_label("MapPlane")
    plane.static_mesh_component.set_static_mesh(unreal.load_asset("/Engine/BasicShapes/Plane.Plane"))
    plane.static_mesh_component.set_material(0, unreal.load_asset(f"{MAT_DIR}/M_MapUnlit"))
    plane.set_actor_scale3d(unreal.Vector(1000.0, 1000.0, 1.0))       # 100 uu plane -> 1 km (MAP_UU)
    if not les.save_current_level(): raise RuntimeError("save_current_level failed")
    status("done", LEVEL)


try:
    main()
except Exception as e:
    status("error", f"{type(e).__name__}: {e} | {traceback.format_exc()[-400:]}")
finally:
    quit_editor()
