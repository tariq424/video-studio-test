"""Runs INSIDE Unreal Editor (-ExecutePythonScript) for ONE beat. The job (VS_UNREAL_JOB, written by unreal_rung.py) holds
the whole plan - every position, key and camera move was computed outside; this script only places and keys them:
  1. copy the template level to /Game/VS/Runs/Run and open it            -> status "loaded" (the host's start heartbeat)
  2. import the map texture, make material instances, put the map on "MapPlane"
  3. route segments (cylinders that appear one by one), place pins, the marker, the cine camera
  4. a level sequence keyed from the plan; Movie Render Queue (PIE executor) renders PNG frames  -> status "rendering"
  5. on finish -> status "done" (or "error") and the editor quits
The host kills the editor on any timeout; nothing here waits on anything without the host watching."""
import json, os, traceback
import unreal

JOB = json.loads(open(os.environ["VS_UNREAL_JOB"], encoding="utf-8").read())
STATUS = JOB["status"]
RUNS = "/Game/VS/Runs"
RUN_LEVEL = f"{RUNS}/Run"
MAT_DIR = "/Game/VS/Materials"
import builtins
_keep = builtins.__dict__.setdefault("_vs_unreal_keep", [])   # executor + callbacks outlive this script (runpy over MCP too)


def status(stage, msg=""):
    unreal.log(f"VSUNREAL {stage} {msg}")
    with open(STATUS, "a", encoding="utf-8") as fh: fh.write(json.dumps({"stage": stage, "msg": str(msg)[:400]}) + "\n")


def quit_editor():
    try: unreal.SystemLibrary.quit_editor()
    except Exception: unreal.SystemLibrary.execute_console_command(None, "QUIT_EDITOR")


def V(t): return unreal.Vector(float(t[0]), float(t[1]), float(t[2]))


# ---------------------------------------------------------------- level + materials
def open_run_level():
    eal = unreal.EditorAssetLibrary
    if eal.does_directory_exist(RUNS): eal.delete_directory(RUNS)
    les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    # smoke 2026-11-27 (UE 5.8): duplicate_asset + load_level of the copy aborted the editor ("World Memory Leaks": the
    # duplicated world stayed in memory). new_level_from_template makes the run level from the template in one step.
    if not les.new_level_from_template(RUN_LEVEL, JOB["template"]):
        if not les.load_level(JOB["template"]): raise RuntimeError(f"could not open the template {JOB['template']}")
        if not unreal.EditorLoadingAndSavingUtils.save_map(unreal.EditorLevelLibrary.get_editor_world(), RUN_LEVEL):
            raise RuntimeError("could not save the run level from the template")
    return les


def mic(name, parent, tex=None, color=None):
    tools = unreal.AssetToolsHelpers.get_asset_tools(); mel = unreal.MaterialEditingLibrary
    m = tools.create_asset(name, RUNS, unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
    mel.set_material_instance_parent(m, unreal.load_asset(f"{MAT_DIR}/{parent}"))
    if tex: mel.set_material_instance_texture_parameter_value(m, "MapTex", tex)
    if color: mel.set_material_instance_vector_parameter_value(m, "Color", unreal.LinearColor(*color, 1.0))
    unreal.EditorAssetLibrary.save_asset(m.get_path_name())
    return m


def import_map():
    t = unreal.AssetImportTask()
    t.set_editor_property("filename", JOB["map_png"]); t.set_editor_property("destination_path", RUNS)
    t.set_editor_property("destination_name", "T_Map"); t.set_editor_property("automated", True)
    t.set_editor_property("replace_existing", True); t.set_editor_property("save", True)
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([t])
    tex = unreal.load_asset(f"{RUNS}/T_Map")
    if not tex: raise RuntimeError("map texture import failed")
    try: tex.set_editor_property("never_stream", True)
    except Exception: pass
    return tex


# ---------------------------------------------------------------- actors
def mesh_actor(eas, mesh, loc, mat, label):
    a = eas.spawn_actor_from_class(unreal.StaticMeshActor, V(loc))
    a.set_actor_label(label)
    c = a.static_mesh_component
    c.set_static_mesh(unreal.load_asset(mesh)); c.set_material(0, mat)
    try: c.set_editor_property("cast_shadow", False)
    except Exception: pass
    a.set_mobility(unreal.ComponentMobility.MOVABLE)
    return a


def find_actor(label):
    eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    for a in eas.get_all_level_actors():
        if a.get_actor_label() == label: return a
    return None


# ---------------------------------------------------------------- sequencer helpers (5.3-5.5 API differences handled)
def channels(section):
    for fn in ("get_all_channels", "get_channels"):
        f = getattr(section, fn, None)
        if f:
            try:
                ch = f()
                if ch: return list(ch)
            except Exception: pass
    raise RuntimeError("no channel API on this Unreal version")


def unbounded(section):
    """The whole shot. (smoke 2026-11-27, UE 5.8: open-ended sections abort Movie Render Queue - an assertion in
    MovieSceneSequenceTransform - so every section gets the explicit range 0..frames+1.)"""
    section.set_range(0, int(JOB["frames"]) + 1)


def transform_keys(seq, actor, keys):
    """keys: [(frame, loc(3), rot(roll, pitch, yaw), scale(3))]"""
    b = seq.add_possessable(actor)
    tr = b.add_track(unreal.MovieScene3DTransformTrack); s = tr.add_section(); unbounded(s)
    ch = channels(s)
    for f, loc, rot, sc in keys:
        fn = unreal.FrameNumber(int(f))
        for i, v in enumerate(list(loc) + list(rot) + list(sc)):
            ch[i].add_key(fn, float(v))
    return b


def camera_cut(seq, cam_binding):
    add = getattr(seq, "add_track", None) or getattr(seq, "add_master_track")
    try: cut = add(unreal.MovieSceneCameraCutTrack)
    except Exception: cut = seq.add_master_track(unreal.MovieSceneCameraCutTrack)
    cs = cut.add_section(); unbounded(cs)
    try: bid = unreal.MovieSceneSequenceExtensions.get_portable_binding_id(seq, seq, cam_binding)
    except Exception: bid = seq.make_binding_id(cam_binding, unreal.MovieSceneObjectBindingSpace.LOCAL)
    cs.set_camera_binding_id(bid)


# ---------------------------------------------------------------- render
def render(seq_path):
    sub = unreal.get_editor_subsystem(unreal.MoviePipelineQueueSubsystem)
    q = sub.get_queue(); q.delete_all_jobs()
    j = q.allocate_new_job(unreal.MoviePipelineExecutorJob)
    j.set_editor_property("sequence", unreal.SoftObjectPath(seq_path))
    j.set_editor_property("map", unreal.SoftObjectPath(f"{RUN_LEVEL}.Run"))
    c = j.get_configuration()
    o = c.find_or_add_setting_by_class(unreal.MoviePipelineOutputSetting)
    o.set_editor_property("output_directory", unreal.DirectoryPath(JOB["frames_dir"]))
    o.set_editor_property("output_resolution", unreal.IntPoint(int(JOB["w"]), int(JOB["h"])))
    o.set_editor_property("file_name_format", "{frame_number}")
    o.set_editor_property("use_custom_frame_rate", True)
    o.set_editor_property("output_frame_rate", unreal.FrameRate(int(JOB["fps"]), 1))
    o.set_editor_property("override_existing_output", True)
    c.find_or_add_setting_by_class(unreal.MoviePipelineDeferredPassBase)
    c.find_or_add_setting_by_class(unreal.MoviePipelineImageSequenceOutput_PNG)
    aa = c.find_or_add_setting_by_class(unreal.MoviePipelineAntiAliasingSetting)
    for k, v in (("spatial_sample_count", 1), ("temporal_sample_count", 1), ("render_warm_up_frames", True),
                 ("engine_warm_up_count", 24), ("render_warm_up_count", 24)):
        try: aa.set_editor_property(k, v)
        except Exception: pass
    try:
        cv = c.find_or_add_setting_by_class(unreal.MoviePipelineConsoleVariableSetting)
        for k, v in (("r.Streaming.FullyLoadUsedTextures", 1), ("r.MotionBlurQuality", 0), ("r.DepthOfFieldQuality", 0)):
            try: cv.add_or_update_console_variable(k, v)
            except Exception: pass
    except Exception: pass

    def finished(executor, success):
        status("done" if success else "error", "render finished" if success else "Movie Render Queue reported failure")
        quit_editor()

    def errored(executor, pipeline, fatal, text):
        status("error", f"Movie Render Queue: {text}")
        quit_editor()

    ex = sub.render_queue_with_executor(unreal.MoviePipelinePIEExecutor)
    if not ex: raise RuntimeError("Movie Render Queue would not start")
    ex.on_executor_finished_delegate.add_callable_unique(finished)
    ex.on_executor_errored_delegate.add_callable_unique(errored)
    _keep.extend([ex, finished, errored])
    status("rendering", f"{JOB['frames']} frames {JOB['w']}x{JOB['h']}")


def main():
    les = open_run_level()
    status("loaded", unreal.SystemLibrary.get_engine_version())
    eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    tex = import_map()
    plane = find_actor("MapPlane")
    if not plane: raise RuntimeError("the template has no MapPlane")
    plane.static_mesh_component.set_material(0, mic("MI_Map", "M_MapUnlit", tex=tex))
    plane.set_actor_rotation(unreal.Rotator(roll=0, pitch=0, yaw=float(JOB.get("plane_yaw", 0))), False)
    route_m = mic("MI_Route", "M_Glow", color=[1.3 * x for x in JOB["route_color"]])
    mark_m = mic("MI_Marker", "M_Glow", color=[2.5 * x for x in JOB["marker_color"]])
    pin_m = mic("MI_Pin", "M_Glow", color=[1.2 * x for x in JOB["pin_color"]])
    seq = unreal.AssetToolsHelpers.get_asset_tools().create_asset("Seq", RUNS, unreal.LevelSequence, unreal.LevelSequenceFactoryNew())
    fps, n = int(JOB["fps"]), int(JOB["frames"])
    seq.set_display_rate(unreal.FrameRate(fps, 1)); seq.set_playback_start(0); seq.set_playback_end(n)
    for i, s in enumerate(JOB["segments"]):        # the route draws itself: each piece pops from nothing to full size
        a = mesh_actor(eas, "/Engine/BasicShapes/Cylinder.Cylinder", s["loc"], route_m, f"Route{i:03d}")
        rot = unreal.MathLibrary.make_rot_from_z(V(s["dir"]))
        full = (s["thick"] / 100.0, s["thick"] / 100.0, s["len"] / 100.0 * 1.04)
        r3 = (rot.roll, rot.pitch, rot.yaw); z = (0.0001, 0.0001, 0.0001); f = max(1, int(s["show"]))
        transform_keys(seq, a, [(0, s["loc"], r3, z), (f - 1, s["loc"], r3, z), (f, s["loc"], r3, full)])
    for i, p in enumerate(JOB["pins"]):
        h = 0.03 * JOB["map_uu"]
        a = mesh_actor(eas, "/Engine/BasicShapes/Cylinder.Cylinder", (p["loc"][0], p["loc"][1], p["loc"][2] + h / 2), pin_m, f"Pin{i}")
        a.set_actor_scale3d(unreal.Vector(4.0, 4.0, h / 100.0))
        b = mesh_actor(eas, "/Engine/BasicShapes/Sphere.Sphere", (p["loc"][0], p["loc"][1], p["loc"][2] + h), pin_m, f"PinHead{i}")
        b.set_actor_scale3d(unreal.Vector(12.0, 12.0, 12.0))
    mk = mesh_actor(eas, "/Engine/BasicShapes/Sphere.Sphere", JOB["marker"][0]["loc"], mark_m, "Marker")
    ms = 0.012 * JOB["map_uu"] / 100.0
    transform_keys(seq, mk, [(m["f"], m["loc"], (0, 0, 0), (ms, ms, ms)) for m in JOB["marker"]])
    cam = eas.spawn_actor_from_class(unreal.CineCameraActor, V(JOB["camera"][0]["loc"]))
    cam.set_actor_label("FlyCam")
    cc = cam.get_cine_camera_component()
    fb = cc.get_editor_property("filmback")
    fb.set_editor_property("sensor_width", float(JOB["sensor_w"])); fb.set_editor_property("sensor_height", float(JOB["sensor_h"]))
    cc.set_editor_property("filmback", fb)
    cc.set_editor_property("current_focal_length", float(JOB.get("focal", 22.0)))
    try:
        fs = cc.get_editor_property("focus_settings"); fs.set_editor_property("focus_method", unreal.CameraFocusMethod.DISABLE)
        cc.set_editor_property("focus_settings", fs)
    except Exception: pass
    cb = transform_keys(seq, cam, [(c["f"], c["loc"], (0.0, c["pitch"], c["yaw"]), (1, 1, 1)) for c in JOB["camera"]])
    camera_cut(seq, cb)
    unreal.EditorAssetLibrary.save_asset(seq.get_path_name())
    if not les.save_current_level(): raise RuntimeError("could not save the run level")
    status("scene", f"{len(JOB['segments'])} segments, {len(JOB['pins'])} pins")
    render(seq.get_path_name())


try:
    main()
except Exception as e:
    status("error", f"{type(e).__name__}: {e} | {traceback.format_exc()[-300:]}")
    quit_editor()
