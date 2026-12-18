"""owner, 2026-11-25: the Unreal rung - template-driven, local only, guarded (hard wall clock, fast failure, single try,
clear failure so the ladder climbs). The guards are tested with a fake editor (a Python script) that hangs, crashes,
goes silent or renders, so no Unreal install is needed here."""
import json
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import unreal_rung as U  # noqa: E402

FAKE = textwrap.dedent(r'''
    import json, os, subprocess, sys, time
    job = json.load(open(os.environ["VS_UNREAL_JOB"], encoding="utf-8"))
    mode = os.environ.get("FAKE_MODE", "ok")
    def st(s, m=""):
        with open(job["status"], "a", encoding="utf-8") as fh: fh.write(json.dumps({"stage": s, "msg": m}) + "\n")
    if mode == "hang":
        time.sleep(600)
    if mode == "crash":
        sys.exit(3)
    if mode == "idle":                        # an editor waiting for MCP: does nothing on its own
        time.sleep(600)
    st("loaded", "5.5.0-fake")
    if mode == "silent":                      # a child process too: the whole tree must die
        subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
        time.sleep(600)
    if mode == "error":
        st("error", "Movie Render Queue: out of video memory"); time.sleep(600)
    from PIL import Image
    import random
    for i in range(job["frames"]):
        im = Image.new("RGB", (64, 36), (random.randint(0, 255), 90, 160))
        im.putpixel((i % 64, 5), (255, 255, 255)); im.save(os.path.join(job["frames_dir"], f"{i:04d}.png"))
    if mode == "short":
        st("done"); sys.exit(0)
    st("rendering"); st("done")
''')


@pytest.fixture
def fake(tmp_path, monkeypatch):
    f = tmp_path / "fake_editor.py"; f.write_text(FAKE, encoding="utf-8")
    monkeypatch.setattr(U, "_command", lambda cfg, jf: [sys.executable, str(f)])
    return f


def _plan(frames=12):
    return {"frames": frames, "fps": 24, "w": 64, "h": 36}


def _cfg(**k):
    return {"unreal_start_timeout": 3, "unreal_timeout": 60, "unreal_min_render": 1, "unreal_transport": "cli", **k}


ROUTE = {"kind": "flight", "title": "Diverted", "waypoints": [{"name": "Dubai", "lat": 25.25, "lon": 55.36},
                                                              {"name": "Karachi", "lat": 24.9, "lon": 67.16}]}


# ---------------------------------------------------------------- guards
def test_an_editor_that_never_loads_is_killed_at_the_start_limit(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "hang")
    t = time.time()
    fr, why = U._run_unreal(_cfg(), _plan(), tmp_path / "w", time.time() + 60, print)
    assert fr is None and "did not load the template" in why and time.time() - t < 15


def test_a_silent_editor_after_loading_is_killed_at_the_wall_clock_with_its_children(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "silent")
    t = time.time()
    fr, why = U._run_unreal(_cfg(unreal_start_timeout=30), _plan(), tmp_path / "w", time.time() + 4, print)
    assert fr is None and "wall clock" in why and time.time() - t < 20


def test_a_crashing_editor_fails_at_once(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "crash")
    t = time.time()
    fr, why = U._run_unreal(_cfg(unreal_start_timeout=30), _plan(), tmp_path / "w", time.time() + 60, print)
    assert fr is None and "exited (code 3)" in why and time.time() - t < 10


def test_an_error_reported_from_inside_unreal_fails_at_once(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "error")
    t = time.time()
    fr, why = U._run_unreal(_cfg(), _plan(), tmp_path / "w", time.time() + 60, print)
    assert fr is None and "out of video memory" in why and time.time() - t < 10


def test_done_without_the_frames_is_a_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(U, "_command", lambda cfg, jf: [sys.executable, "-c",
        "import json,os;j=json.load(open(os.environ['VS_UNREAL_JOB']));"
        "open(j['status'],'a').write(json.dumps({'stage':'loaded'})+'\\n'+json.dumps({'stage':'done'})+'\\n')"])
    fr, why = U._run_unreal(_cfg(), _plan(12), tmp_path / "w", time.time() + 60, print)
    assert fr is None and "0/12 frames" in why


def test_stop_kills_the_editor_and_cancels(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "silent")
    t = time.time()
    with pytest.raises(RuntimeError, match="cancelled"):
        U._run_unreal(_cfg(unreal_start_timeout=30), _plan(), tmp_path / "w", time.time() + 60, print, stop=lambda: time.time() - t > 2)
    assert time.time() - t < 15


def test_a_good_render_returns_its_frames(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "ok")
    fr, why = U._run_unreal(_cfg(), _plan(12), tmp_path / "w", time.time() + 60, print)
    assert fr and len(list(fr.glob("*.png"))) == 12 and why == ""
    assert json.loads((tmp_path / "w" / "job.json").read_text(encoding="utf-8"))["template"] == U.TEMPLATE_LEVEL


# ---------------------------------------------------------------- the whole rung
@pytest.fixture
def rung(fake, tmp_path, monkeypatch):
    from studio import gpu_lock
    monkeypatch.setattr(U, "available", lambda cfg: (True, ""))
    calls = []
    monkeypatch.setattr(U, "route_params", lambda cfg, vo, log: calls.append(vo) or ROUTE)
    monkeypatch.setattr(gpu_lock, "acquire", lambda *a, **k: True)
    monkeypatch.setattr(gpu_lock, "release", lambda *a, **k: True)
    monkeypatch.setenv("FAKE_MODE", "ok")
    return calls


VO = "The flight from Dubai was diverted to Karachi after a warning light came on."


def test_not_installed_fails_fast_and_is_not_remembered(tmp_path):
    t = time.time()
    c, why = U.clip({"unreal_editor": str(tmp_path / "nope.exe")}, tmp_path / "w", VO, "k", 64, 36, 3, print)
    assert c is None and "not installed" in why and time.time() - t < 2
    assert not list((tmp_path).glob("**/*_unreal.json"))


def test_a_line_no_template_fits_is_refused_without_a_model_call(rung, tmp_path):
    c, why = U.clip({}, tmp_path / "w", "She felt hopeful about the future of the company.", "k", 64, 36, 3, print)
    assert c is None and "no Unreal template" in why and rung == []


def test_qc_pass_gives_a_clip_and_it_is_reused(rung, tmp_path, monkeypatch):
    monkeypatch.setattr(U, "qc_clip", lambda *a, **k: (True, ""))
    c, how = U.clip(_cfg(unreal_fps=4), tmp_path / "w", VO, "k1", 64, 36, 3, print)
    assert c and c.name == "k1_unreal.mp4" and "Dubai -> Karachi" in how
    c2, how2 = U.clip(_cfg(unreal_fps=4), tmp_path / "w", VO, "k1", 64, 36, 3, print)
    assert c2 == c and len(rung) == 1


def test_qc_fail_climbs_and_is_tried_once_per_span(rung, tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(U, "qc_clip", lambda *a, **k: seen.append(1) or (False, "blank frame at 1.0s"))
    for _ in range(3):
        c, why = U.clip(_cfg(unreal_fps=4), tmp_path / "w", VO, "k2", 64, 36, 3, print)
        assert c is None and "QC rejected" in why
    assert len(seen) == 1 and len(rung) == 1
    assert (tmp_path / "w" / "k2_unreal_rejected.mp4").is_file() and not (tmp_path / "w" / "k2_unreal.mp4").exists()


def test_a_crash_inside_the_rung_is_a_plain_failure(rung, tmp_path, monkeypatch):
    def boom(*a, **k): raise ValueError("bad plan")
    monkeypatch.setattr(U, "plan_scene", boom)
    c, why = U.clip(_cfg(), tmp_path / "w", VO, "k3", 64, 36, 3, print)
    assert c is None and "crash" in why and "bad plan" in why


def test_a_busy_gpu_fails_instead_of_waiting_forever(rung, tmp_path, monkeypatch):
    from studio import gpu_lock
    monkeypatch.setattr(gpu_lock, "acquire", lambda *a, **k: False)
    c, why = U.clip(_cfg(), tmp_path / "w", VO, "k4", 64, 36, 3, print)
    assert c is None and "GPU busy" in why


def test_cancel_propagates(rung, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "silent")
    t = time.time()
    with pytest.raises(RuntimeError, match="cancelled"):
        U.clip(_cfg(unreal_start_timeout=30), tmp_path / "w", VO, "k5", 64, 36, 3, print, stop=lambda: time.time() - t > 2)


def test_the_blank_check_rejects_a_flat_clip(tmp_path):
    from studio import media
    out = tmp_path / "flat.mp4"
    media.ff("-f", "lavfi", "-i", "color=c=0x0e1e34:s=320x180:d=3", "-pix_fmt", "yuv420p", out)
    ok, why = U.qc_clip({}, out, tmp_path / "qc", ROUTE, print)
    assert not ok and "blank" in why


# ---------------------------------------------------------------- matching, places, geometry
@pytest.mark.parametrize("vo", [
    "The flight from Dubai was diverted to Karachi after a warning light came on.",
    "The tanker sailed from Rotterdam to Singapore through the Suez Canal.",
    "Flydubai flew the route between Dubai and Bishkek for the first time.",
])
def test_journeys_match_the_route_template(vo):
    assert U.match(vo) == "route_flythrough"


@pytest.mark.parametrize("vo", ["She felt hopeful about the future.", "The engine was inspected in the hangar for three hours.",
                                "Prices rose from 10 to 12 percent."])
def test_other_lines_do_not(vo):
    assert U.match(vo) is None


def test_waypoints_are_cleaned():
    assert U.valid_waypoints([{"name": "A", "lat": 0, "lon": 0}, {"name": "B", "lat": 10, "lon": 10}]) is None   # 0,0 is no place
    assert U.valid_waypoints([{"name": "A", "lat": 95, "lon": 0}, {"name": "B", "lat": 10, "lon": 10}]) is None
    assert U.valid_waypoints([{"name": "A", "lat": 25.25, "lon": 55.36}, {"name": "A2", "lat": 25.26, "lon": 55.37}]) is None
    w = U.valid_waypoints([{"name": "Dubai", "lat": "25.25", "lon": 55.36}, {"name": "x"}, {"name": "Karachi", "lat": 24.9, "lon": 67.16}])
    assert [p["name"] for p in w] == ["Dubai", "Karachi"]


def test_a_pacific_crossing_is_one_short_arc():
    pts = U.path_points([{"name": "Tokyo", "lat": 35.5, "lon": 139.8}, {"name": "Los Angeles", "lat": 33.9, "lon": -118.4}])
    assert max(abs(pts[i + 1][1] - pts[i][1]) for i in range(len(pts) - 1)) < 10
    assert pts[-1][1] > 180   # continuous east, not back round the world


def test_the_plan_stays_on_the_map_and_never_shows_the_horizon():
    p = U.plan_scene(ROUTE, 8, 24, 1920, 1080)
    assert p["frames"] == 192 and len(p["segments"]) >= 6 and len(p["pins"]) == 2
    half = U.MAP_UU / 2
    for s in p["segments"]: assert abs(s["loc"][0]) < half and abs(s["loc"][1]) < half
    for c in p["camera"]: assert c["pitch"] <= -18 and abs(c["loc"][0]) < half * 1.2 and abs(c["loc"][1]) < half * 1.2
    yaws = [c["yaw"] for c in p["camera"]]
    assert max(abs(yaws[i + 1] - yaws[i]) for i in range(len(yaws) - 1)) < 20   # no camera whip
    assert max(s["show"] for s in p["segments"]) <= p["frames"] and p["segments"][0]["show"] >= 1
    assert p["segments"][len(p["segments"]) // 2]["loc"][2] > p["segments"][0]["loc"][2]   # a flight arcs up
    sea = U.plan_scene({**ROUTE, "kind": "sea"}, 8, 24, 1080, 1920)
    assert len({round(s["loc"][2]) for s in sea["segments"]}) == 1   # a voyage stays on the surface


def test_the_map_texture_is_drawn_with_land_and_labels(tmp_path):
    if not (U.WORLD_ATLAS / "land-50m.json").is_file(): pytest.skip("world-atlas not installed")
    from PIL import Image
    png, bb = U.map_texture(ROUTE, tmp_path / "map.png", size=1024)
    im = Image.open(png).convert("RGB"); assert im.size == (1024, 1024)
    cols = im.getcolors(1 << 20)
    assert any(c == (58, 72, 66) and n > 20000 for n, c in cols)     # land
    assert any(c == (250, 246, 236) for n, c in cols)                  # label text


ROUTES = [ROUTE,
          {"kind": "flight", "waypoints": [{"name": "Tokyo", "lat": 35.5, "lon": 139.8}, {"name": "Los Angeles", "lat": 33.9, "lon": -118.4}]},
          {"kind": "flight", "waypoints": [{"name": "Oslo", "lat": 59.9, "lon": 10.7}, {"name": "Cape Town", "lat": -33.9, "lon": 18.4}]},
          {"kind": "sea", "waypoints": [{"name": "Rotterdam", "lat": 51.9, "lon": 4.5}, {"name": "Suez", "lat": 30.0, "lon": 32.5},
                                        {"name": "Singapore", "lat": 1.3, "lon": 103.8}]},
          {"kind": "land", "waypoints": [{"name": "Nashua", "lat": 42.77, "lon": -71.47}, {"name": "Boston", "lat": 42.36, "lon": -71.06}]}]


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("wh", [(1920, 1080), (1080, 1920)])
def test_smoke_2026_11_25_the_map_reads_upright_and_the_end_shows_the_whole_route(route, wh):
    """Smoke test 2026-11-25: the camera faced along the route (map and labels sideways) and the guessed pull-back cut
    Dubai off. Now: yaw within 20 deg of north on every frame, the last frame sees every pin, and every frame's corners land
    on the map plane (no empty edge past it)."""
    import math
    W, H = wh
    p = U.plan_scene(route, 8, 24, W, H)
    half = U.MAP_UU / 2
    for c in p["camera"]:
        assert abs(c["yaw"]) <= U.YAW_MAX + 1e-6
        for xy in U.view_corners(c, W, H):
            assert xy is not None and abs(xy[0]) <= half and abs(xy[1]) <= half, (c["f"], xy)
    th, tv = U.fov_tans(W, H)
    c = p["camera"][-1]; y, pt = math.radians(c["yaw"]), math.radians(c["pitch"])
    f = (math.cos(pt) * math.cos(y), math.cos(pt) * math.sin(y), math.sin(pt)); r = (-math.sin(y), math.cos(y), 0.0)
    u = (-math.sin(pt) * math.cos(y), -math.sin(pt) * math.sin(y), math.cos(pt))
    for pin in p["pins"]:
        rel = [pin["loc"][i] - c["loc"][i] for i in range(3)]; z = sum(a * b for a, b in zip(rel, f))
        sx = sum(a * b for a, b in zip(rel, r)) / (z * th); sy = sum(a * b for a, b in zip(rel, u)) / (z * tv)
        assert z > 0 and abs(sx) < 0.95 and abs(sy) < 0.95, (pin["name"], sx, sy)



# ---------------------------------------------------------------- MCP transport (owner, 2026-11-25: "you run it through MCP")
FAKE_MCP = textwrap.dedent(r"""
    import json, os, re, sys, threading, time
    from mcp.server.mcpserver import MCPServer
    mode = os.environ.get("FAKE_MCP", "ok")
    if mode == "never":
        sys.exit(1)                                  # like @runreal/unreal-mcp when no editor answers
    t0 = time.time()
    srv = MCPServer("fake-unreal")

    def render(jf):
        job = json.load(open(jf, encoding="utf-8"))
        def st(s):
            with open(job["status"], "a", encoding="utf-8") as fh: fh.write(json.dumps({"stage": s}) + "\n")
        st("loaded")
        from PIL import Image
        for i in range(job["frames"]):
            Image.new("RGB", (64, 36), (i * 9 % 255, 90, 160)).save(os.path.join(job["frames_dir"], f"{i:04d}.png"))
        st("done")

    @srv.tool()
    def editor_run_python(code: str) -> str:
        if "vs-ping" in code:
            if mode == "late" and time.time() - t0 < 4: raise RuntimeError("Remote node is not available")
            return "vs-ping"
        with open(os.environ["FAKE_MCP_LOG"], "a", encoding="utf-8") as fh: fh.write("render\n")
        if mode == "raise": return "Command failed with: NameError: name unrel is not defined"   # no vs-sent marker
        jf = json.loads(re.search(r"os.environ\['VS_UNREAL_JOB'\] = (\"[^\n]+\")", code).group(1))
        threading.Thread(target=render, args=(jf,)).start()
        return "vs-sent"

    srv.run()
""")


@pytest.fixture
def mcp_fake(fake, tmp_path, monkeypatch):
    srv = tmp_path / "fake_mcp.py"; srv.write_text(FAKE_MCP, encoding="utf-8")
    monkeypatch.setenv("FAKE_MODE", "idle")
    monkeypatch.setenv("FAKE_MCP_LOG", str(tmp_path / "renders.log"))
    return {**_cfg(unreal_transport="mcp", unreal_start_timeout=40), "unreal_mcp_cmd": [sys.executable, str(srv)]}


def _sends(tmp_path):
    f = tmp_path / "renders.log"
    return f.read_text(encoding="utf-8").count("render") if f.exists() else 0


def test_mcp_sends_the_render_once_and_gets_the_frames(mcp_fake, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MCP", "ok")
    fr, why = U._run_unreal(mcp_fake, _plan(12), tmp_path / "w", time.time() + 90, print)
    assert fr and len(list(fr.glob("*.png"))) == 12 and why == "" and _sends(tmp_path) == 1
    assert '"stage": "mcp"' in (tmp_path / "w" / "status.jsonl").read_text(encoding="utf-8")


def test_mcp_waits_for_a_late_editor(mcp_fake, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MCP", "late")
    fr, why = U._run_unreal(mcp_fake, _plan(12), tmp_path / "w", time.time() + 90, print)
    assert fr and why == "" and _sends(tmp_path) == 1


def test_mcp_that_never_connects_fails_at_the_start_limit(mcp_fake, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MCP", "never")
    t = time.time()
    fr, why = U._run_unreal({**mcp_fake, "unreal_start_timeout": 6}, _plan(12), tmp_path / "w", time.time() + 90, print)
    assert fr is None and "did not load the template" in why and time.time() - t < 25 and _sends(tmp_path) == 0


def test_mcp_render_code_failing_in_the_editor_fails_at_once_and_is_not_resent(mcp_fake, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MCP", "raise")
    t = time.time()
    fr, why = U._run_unreal(mcp_fake, _plan(12), tmp_path / "w", time.time() + 90, print)
    assert fr is None and "unrel" in why and time.time() - t < 30 and _sends(tmp_path) == 1


def test_mcp_mode_starts_the_editor_without_a_startup_script(tmp_path):
    exe = tmp_path / "UnrealEditor.exe"; exe.write_text("", encoding="utf-8")
    assert not any("ExecutePythonScript" in x for x in U._command({"unreal_editor": str(exe)}, tmp_path / "j.json"))
    assert any("ExecutePythonScript" in x for x in U._command({"unreal_editor": str(exe), "unreal_transport": "cli"}, tmp_path / "j.json"))


def test_the_project_keeps_remote_execution_on_this_pc(tmp_path):
    U.make_project({"unreal_project_dir": str(tmp_path / "P")})
    ini = (tmp_path / "P" / "Config" / "DefaultEngine.ini").read_text(encoding="utf-8")
    assert "bRemoteExecution=True" in ini and "MulticastBindAddress=127.0.0.1" in ini and "MulticastTtl=0" in ini


# ---------------------------------------------------------------- real Unreal output (smoke 2026-11-27, UE 5.8.4 over MCP)
FIX = Path(__file__).resolve().parent / "fixtures" / "unreal"


def test_the_map_check_passes_the_real_render_and_rejects_the_turned_map(tmp_path):
    """The first real render had the map turned 90 deg (labels sideways, Karachi's pin over the sea) and the vision checks
    passed it. The pixel check compares the map against the plan: the fixed render scores ~0.99, the turned one ~0."""
    plan = json.loads((FIX / "plan.json").read_text(encoding="utf-8"))
    good, gs = U.frame_match(plan, FIX / "map.png", FIX / "good.mp4", tmp_path / "g")
    bad, bs = U.frame_match(plan, FIX / "map.png", FIX / "rotated.mp4", tmp_path / "b")
    assert good >= U.MATCH_MIN + 0.2, gs
    assert bad < U.MATCH_MIN - 0.2, bs


def test_the_map_plane_is_turned_to_match_the_texture():
    assert U.plan_scene(ROUTE, 8, 24, 1920, 1080)["plane_yaw"] == 90.0
