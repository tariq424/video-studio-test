"""Unreal Engine rung (owner, 2026-11-25): a specialised, template-driven animation generator for beats the cheaper rungs
can't fill. LOCAL ONLY (this PC's GPU); never a pipeline replacement. Heavy: it sits next to blender / studio3d in the climb.

It fires ONLY when a pre-made Unreal scene template matches the beat's visual need. Templates so far:
  route_flythrough   a journey between named places (a flight, a voyage, a drive): a map plane, the route as a 3D arc that
                     draws itself, a moving marker, a camera flythrough. (The physics module draws a flight as an altitude
                     sine wave; this shows WHERE it went.)

How one beat runs:
  1. match()            regex gate: is this line about moving between places? (cheap, no model)
  2. route_params()     one small JSON call: the places the line names, with coordinates; < 2 valid places -> no clip
  3. map_texture()      the map (land / borders from world-atlas, labels baked in) drawn here in Python
  4. plan_scene()       every 3D position, key and camera move computed here (pure Python, unit-tested)
  5. _run_unreal()      UnrealEditor loads the template level, ue_scripts/ue_render.py injects the plan and renders it with
                        Movie Render Queue (PIE executor), then quits
  6. frames -> mp4, then QC: blank frames, qc_repair.clip_ok (hard faults), orientation, "does it show the route?"

Guards (non-negotiable, owner 2026-11-25):
  - one wall-clock deadline for the whole rung (cfg unreal_timeout, default 840 s = 14 min): GPU wait + Unreal + encode
  - fast failure: no editor / no template / editor exits / no "loaded" heartbeat within unreal_start_timeout -> no clip
  - the process TREE is killed on any timeout or Stop (Unreal spawns ShaderCompileWorkers); stdout is drained on a thread,
    so a silent editor can never hang the rung
  - single try per span: the answer (clip or why not) is kept in <key>_unreal.json and returned on every later call
  - every failure is a plain (None, why) so the ladder climbs at once; only "cancelled" propagates
  - GPU shared through gpu_lock (F:\\code\\gpu.lock); the editor process exits after every render (nothing stays in VRAM)

CLI:  python -m studio.unreal_rung status
      python -m studio.unreal_rung build            (creates the project + template level, warms the shader cache)
      python -m studio.unreal_rung try "<narration>" [--out DIR] [--secs 8] [--w 1920 --h 1080]
"""
import json, math, os, re, shutil, subprocess, sys, threading, time
from collections import deque
from pathlib import Path

HERE = Path(__file__).resolve().parent
UE_DIR = HERE / "ue_scripts"                     # the scripts that run INSIDE Unreal (+ the .uproject skeleton)
TEMPLATE_LEVEL = "/Game/VS/Templates/RouteMap"
WORLD_ATLAS = HERE.parents[1] / "remotion" / "node_modules" / "world-atlas"

DEFAULTS = {
    "unreal_on": True,
    "unreal_editor": "",                        # "" = search the usual install folders (Epic Games\\UE_5.*)
    "unreal_project_dir": r"F:\videos\unreal\VSUnreal",
    "unreal_timeout": 840,                      # hard wall clock for the whole rung (s)
    "unreal_start_timeout": 300,                # editor up + template loaded, else killed (s)
    "unreal_min_render": 180,                   # after the GPU wait, at least this much must be left, else give up (s)
    "unreal_fps": 24,
    "unreal_max_secs": 10,
    "unreal_transport": "mcp",                  # owner 2026-11-25: Unreal is driven through MCP; "cli" = -ExecutePythonScript
    "unreal_mcp_cmd": ["node", r"F:\videos\unreal\mcp\node_modules\@runreal\unreal-mcp\dist\bin.js"],   # @runreal/unreal-mcp 0.1.4
    "unreal_flags": ["-unattended", "-nosplash", "-nopause", "-nosound", "-stdout", "-FullStdOutLogOutput", "-NoLoadStartupPackages"],
}


def _c(cfg, k): return cfg.get(k, DEFAULTS[k])


def _log(log, m):
    try: (log or print)(m)
    except Exception: pass


# ---------------------------------------------------------------- install / template discovery
def editor_exe(cfg):
    """-> Path to UnrealEditor.exe, or None. The GUI editor (not -Cmd): Movie Render Queue's PIE executor needs a renderer."""
    p = str(_c(cfg, "unreal_editor") or "").strip()
    if p: return Path(p) if Path(p).is_file() else None
    roots = []
    for drive in "CDEFGJK":
        roots += [Path(f"{drive}:/Program Files/Epic Games"), Path(f"{drive}:/Epic Games")]
    found = []
    for r in roots:
        try:
            for d in r.glob("UE_5.*"):
                exe = d / "Engine" / "Binaries" / "Win64" / "UnrealEditor.exe"
                if exe.is_file(): found.append(exe)
        except OSError:
            pass
    def ver(e):
        m = re.search(r"UE_5\.(\d+)", str(e)); return int(m.group(1)) if m else 0
    return max(found, key=ver) if found else None


def project_file(cfg): return Path(_c(cfg, "unreal_project_dir")) / "VSUnreal.uproject"


def template_ready(cfg):
    return (Path(_c(cfg, "unreal_project_dir")) / "Content" / "VS" / "Templates" / "RouteMap.umap").is_file()


def available(cfg):
    """-> (ok, why). Cheap: file checks only."""
    if not _c(cfg, "unreal_on"): return False, "Unreal rung off"
    if not editor_exe(cfg): return False, "Unreal Engine not installed"
    if not project_file(cfg).is_file(): return False, "Unreal project not built (python -m studio.unreal_rung build)"
    if not template_ready(cfg): return False, "Unreal template level missing (python -m studio.unreal_rung build)"
    return True, ""


# ---------------------------------------------------------------- template matching
_MOVE = re.compile(r"\b(fl(?:ew|y|ies|ying|own)|flights?|route[sd]?|journey\w*|travell?\w*|sail\w*|voyage\w*|dr(?:ove|ive|iving)|"
                   r"divert\w*|rerout\w*|heading (?:to|for)|bound for|en route|non-?stop|layover|stopover|cross(?:ed|ing)|"
                   r"departed|took off|landed|arriv\w*|connect\w* (?:to|with))\b", re.I)
_BETWEEN = re.compile(r"\b(from\s+\S.{0,60}?\bto\s+\S|between\s+\S.{0,40}?\band\s+\S|to\s+[A-Z][a-z]+|for\s+[A-Z][a-z]+)", re.S)

TEMPLATES = {
    "route_flythrough": "a journey between two or more named places (flight, voyage, drive) shown as a 3D route over a map",
}


def match(vo, subject=None):
    """-> template id for this line, or None. Cheap regex gate; the parameter call has the final say (needs >= 2 real places)."""
    vo = str(vo or "")
    if len(vo.split()) < 4: return None
    if _MOVE.search(vo) and _BETWEEN.search(vo): return "route_flythrough"
    return None


ROUTE_PROMPT = """A news video will show a 3D map of a journey for this narration: "{vo}"
List the places of the journey IN ORDER (start, any stops or the diversion point, end), using ONLY places the narration names
(an airport may be given by its city). Give each its real coordinates in decimal degrees. "kind": "flight" for aircraft,
"sea" for ships/boats, "land" for road/rail, "none" when the narration does not describe a movement between places.
Reply with ONLY JSON: {{"kind": "flight|sea|land|none", "title": "2-4 words", "waypoints": [{{"name": "short label", "lat": 0.0, "lon": 0.0}}]}}"""


def route_params(cfg, vo, log):
    """One small JSON call (the script provider, as physics._fill does). -> {"kind", "title", "waypoints"} or None."""
    from .llm import LLM
    c = dict(cfg)
    if c.get("script_provider") == "claude" and not c.get("anthropic_api_key"):
        c["script_provider"] = "deepseek" if c.get("deepseek_api_key") else "local"
    try:
        with LLM(c, log, lambda: False) as llm:
            j = llm.chat_json("You extract places and coordinates for maps. Reply with JSON only.",
                              ROUTE_PROMPT.format(vo=str(vo)[:700].replace('"', "'")), max_tokens=600)
    except Exception as e:
        _log(log, f"    unreal: place model unavailable ({str(e)[:80]})"); return None
    if not isinstance(j, dict) or str(j.get("kind", "none")).lower() == "none": return None
    wps = valid_waypoints(j.get("waypoints"))
    if not wps: return None
    kind = str(j.get("kind")).lower(); kind = kind if kind in ("flight", "sea", "land") else "flight"
    return {"kind": kind, "title": str(j.get("title") or "")[:40], "waypoints": wps}


def _hav_km(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a["lat"], a["lon"], b["lat"], b["lon"]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(h)))


def valid_waypoints(wps, min_km=30.0):
    """Clean the model's list: numeric, in range, named, no consecutive near-duplicates; at most 6. -> list (>= 2) or None."""
    out = []
    for w in wps or []:
        try: lat, lon = float(w["lat"]), float(w["lon"])
        except Exception: continue
        name = re.sub(r"\s+", " ", str(w.get("name") or "")).strip()[:28]
        if not name or not (-85 <= lat <= 85) or not (-180 <= lon <= 180) or (lat == 0 and lon == 0): continue
        p = {"name": name, "lat": lat, "lon": lon}
        if out and _hav_km(out[-1], p) < min_km: continue
        out.append(p)
    out = out[:6]
    return out if len(out) >= 2 else None


# ---------------------------------------------------------------- geometry (pure Python)
def unwrap(wps):
    """Longitudes made continuous (a Pacific crossing stays one short arc, not a trip round the world)."""
    out, prev = [], None
    for w in wps:
        lon = w["lon"]
        if prev is not None:
            while lon - prev > 180: lon -= 360
            while lon - prev < -180: lon += 360
        out.append(dict(w, lon=lon)); prev = lon
    return out


def great_circle(a, b, n):
    """n+1 points (lat, lon) along the great circle a -> b (lon continuous with a)."""
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    v1 = (math.cos(la1) * math.cos(lo1), math.cos(la1) * math.sin(lo1), math.sin(la1))
    v2 = (math.cos(la2) * math.cos(lo2), math.cos(la2) * math.sin(lo2), math.sin(la2))
    om = math.acos(max(-1.0, min(1.0, sum(x * y for x, y in zip(v1, v2)))))
    pts, prev = [], None
    for i in range(n + 1):
        t = i / n
        if om < 1e-9: v = v1
        else:
            s1, s2 = math.sin((1 - t) * om) / math.sin(om), math.sin(t * om) / math.sin(om)
            v = tuple(s1 * x + s2 * y for x, y in zip(v1, v2))
        lat = math.degrees(math.atan2(v[2], math.hypot(v[0], v[1]))); lon = math.degrees(math.atan2(v[1], v[0]))
        if prev is not None:
            while lon - prev > 180: lon -= 360
            while lon - prev < -180: lon += 360
        elif abs(lon - a[1]) > 180: lon += 360 if a[1] > lon else -360
        pts.append((lat, lon)); prev = lon
    return pts


def path_points(wps, n=72):
    """The whole route as (lat, lon) samples, split over the legs by length."""
    wps = unwrap(wps)
    legs = [(wps[i], wps[i + 1]) for i in range(len(wps) - 1)]
    lens = [max(1.0, _hav_km(a, b)) for a, b in legs]; tot = sum(lens)
    pts = []
    for (a, b), L in zip(legs, lens):
        k = max(6, int(round(n * L / tot)))
        seg = great_circle((a["lat"], a["lon"]), (b["lat"], b["lon"]), k)
        pts += seg if not pts else seg[1:]
    return pts


def bbox(pts, margin=0.8, min_span=6.0):
    """Square-ish map window around the route (degrees, lon scaled by cos(lat) so the window is square on the ground)."""
    lats = [p[0] for p in pts]; lons = [p[1] for p in pts]
    clat = (max(lats) + min(lats)) / 2; clon = (max(lons) + min(lons)) / 2
    k = max(0.2, math.cos(math.radians(clat)))
    span = max(max(lats) - min(lats), (max(lons) - min(lons)) * k, min_span) * (1 + 2 * margin)
    span = min(span, 340.0)
    return {"clat": clat, "clon": clon, "k": k, "span_lat": span, "span_lon": span / k}


MAP_UU = 100000.0    # the map plane is 1 km square in Unreal units (cm)


def to_plane(lat, lon, bb):
    """(lat, lon) -> (x, y) on the plane: north = +X, east = +Y (Unreal: looking +X, +Y is to the right)."""
    x = (lat - bb["clat"]) / bb["span_lat"] * MAP_UU
    y = (lon - bb["clon"]) / bb["span_lon"] * MAP_UU
    return x, y


def _look(frm, to):
    dx, dy, dz = (to[i] - frm[i] for i in range(3))
    return math.degrees(math.atan2(dy, dx)), math.degrees(math.atan2(dz, math.hypot(dx, dy)))


def _smooth(u): return u * u * (3 - 2 * u)


FOCAL_MM, SENSOR_MM, YAW_MAX = 22.0, 24.89, 20.0
PLANE_YAW = 90.0   # smoke 2026-11-27 (UE 5.8): /Engine/BasicShapes/Plane lays the texture's u along +X; turned 90 deg, u runs east (+Y)
                   # and v south (-X), as map_texture draws it (a 0 deg plane showed the map turned, labels sideways)


def fov_tans(W, H):
    """tan(half horizontal FOV), tan(half vertical FOV) of the cine camera. The longer side of the frame gets SENSOR_MM
    (a 9:16 Short sees as much vertically as a 16:9 explainer does horizontally)."""
    t = SENSOR_MM / 2 / FOCAL_MM                                   # the frame's LONGER side gets this (portrait: vertical)
    return (t, t * H / W) if W >= H else (t * W / H, t)


def view_corners(cam, W, H):
    """Where the frame's four corner rays hit the map (z = 0) -> [(x, y) or None]. None = that corner sees past the map's plane."""
    th, tv = fov_tans(W, H)
    y, p = math.radians(cam["yaw"]), math.radians(cam["pitch"])
    f = (math.cos(p) * math.cos(y), math.cos(p) * math.sin(y), math.sin(p))
    r = (-math.sin(y), math.cos(y), 0.0)
    u = (-math.sin(p) * math.cos(y), -math.sin(p) * math.sin(y), math.cos(p))
    out = []
    for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
        d = [f[i] + sx * th * r[i] + sy * tv * u[i] for i in range(3)]
        if d[2] >= -1e-6: out.append(None); continue
        t = -cam["loc"][2] / d[2]
        out.append((cam["loc"][0] + t * d[0], cam["loc"][1] + t * d[1]))
    return out


def screen(cam, P, W, H):
    """Point P -> (sx, sy) in [-1, 1] when on screen (beyond 1 = off screen), or None when behind the camera."""
    th, tv = fov_tans(W, H)
    y, p = math.radians(cam["yaw"]), math.radians(cam["pitch"])
    f = (math.cos(p) * math.cos(y), math.cos(p) * math.sin(y), math.sin(p)); r = (-math.sin(y), math.cos(y), 0.0)
    u = (-math.sin(p) * math.cos(y), -math.sin(p) * math.sin(y), math.cos(p))
    rel = [P[i] - cam["loc"][i] for i in range(3)]; z = sum(a * b for a, b in zip(rel, f))
    if z <= 1: return None
    return sum(a * b for a, b in zip(rel, r)) / (z * th), sum(a * b for a, b in zip(rel, u)) / (z * tv)


def _fits(plan):
    """Every frame sees only map (no edge past the plane) and the last frame shows every pin."""
    W, H = plan["w"], plan["h"]
    for c in plan["camera"]:
        if not all(xy and abs(xy[0]) <= MAP_UU / 2 and abs(xy[1]) <= MAP_UU / 2 for xy in view_corners(c, W, H)): return False
    for pin in plan["pins"]:
        s = screen(plan["camera"][-1], pin["loc"], W, H)
        if not s or abs(s[0]) > 0.9 or abs(s[1]) > 0.9: return False
    return True


def plan_scene(route, secs, fps, W, H):
    """Everything Unreal needs, computed here. route: {"kind", "waypoints"}. -> plan dict (JSON-safe).
    The map window grows until every shot fits on it (long routes and portrait frames need more map round the route)."""
    pts = path_points(route["waypoints"])
    for m in (0.8, 1.2, 1.7, 2.4, 3.2, 4.5):
        for pw in (-60.0, -72.0, -84.0):                           # a steeper final look sees less past the route (long routes, Shorts)
            plan = _plan(route, pts, bbox(pts, margin=m), secs, fps, W, H, pw)
            if _fits(plan): break
        if _fits(plan): break
    plan["fits"] = _fits(plan)
    return plan


def _plan(route, pts, bb, secs, fps, W, H, PW=-60.0):
    flight = route.get("kind") == "flight"
    xy = [to_plane(la, lo, bb) for la, lo in pts]
    chord = math.hypot(xy[-1][0] - xy[0][0], xy[-1][1] - xy[0][1])
    lift = 300.0                                                   # everything floats a little above the map
    arc_h = (0.10 * chord) if flight else 0.0
    n = len(xy) - 1
    p3 = [(x, y, lift + arc_h * math.sin(math.pi * i / n)) for i, (x, y) in enumerate(xy)]
    frames = int(round(max(3.0, float(secs)) * fps))
    draw_end = int(frames * 0.82)                                  # the line is fully drawn at 82 %, then the camera pulls back
    thick = max(250.0, 0.006 * MAP_UU)
    segs = []
    for i in range(n):
        a, b = p3[i], p3[i + 1]
        mid = tuple((a[j] + b[j]) / 2 for j in range(3)); d = tuple(b[j] - a[j] for j in range(3))
        L = math.sqrt(sum(v * v for v in d)) or 1.0
        segs.append({"loc": mid, "dir": [v / L for v in d], "len": L, "thick": thick, "show": int(round(draw_end * (i + 1) / n))})
    pins = []
    for w in unwrap(route["waypoints"]):
        x, y = to_plane(w["lat"], w["lon"], bb); pins.append({"name": w["name"], "loc": (x, y, lift)})
    marker = []
    for f in range(0, frames + 1, 2):
        u = min(1.0, f / max(1, draw_end)); k = u * n; i = min(n - 1, int(k)); t = k - i
        loc = tuple(p3[i][j] + (p3[i + 1][j] - p3[i][j]) * t for j in range(3))
        marker.append({"f": f, "loc": loc})
    # camera (smoke test 2026-11-25: facing along the route turned the map and its labels sideways, and a guessed pull-back
    # cut the start off): the camera faces north (at most YAW_MAX toward the direction of travel) so the map reads upright,
    # follows the marker, and ends on a wide shot whose distance is computed from the lens so the whole route fits.
    th, tv = fov_tans(W, H)
    head = _look(p3[0], p3[-1])[0]
    Y = max(-YAW_MAX, min(YAW_MAX, ((head + 180) % 360) - 180))
    allc = ((min(p[0] for p in p3) + max(p[0] for p in p3)) / 2, (min(p[1] for p in p3) + max(p[1] for p in p3)) / 2, lift)
    gy, ry = (math.cos(math.radians(Y)), math.sin(math.radians(Y))), (-math.sin(math.radians(Y)), math.cos(math.radians(Y)))
    er = max(abs((p[0] - allc[0]) * ry[0] + (p[1] - allc[1]) * ry[1]) for p in p3)
    eg = max(abs((p[0] - allc[0]) * gy[0] + (p[1] - allc[1]) * gy[1]) for p in p3)
    PF = max(PW, -52.0)                                            # follow pitch (PW: the wide shot's)
    dw = 1.3 * max(er / th, eg * math.sin(math.radians(-PW)) / tv + arc_h / tv, 0.08 * MAP_UU)
    df = max(0.4 * dw, 0.06 * MAP_UU)
    def at(c, d, p):
        cp, sp = math.cos(math.radians(p)), math.sin(math.radians(p))
        return (c[0] - d * cp * gy[0], c[1] - d * cp * gy[1], c[2] - d * sp)
    cam = []
    for f in range(0, frames + 1, 2):
        u = f / frames
        mu = min(1.0, f / max(1, draw_end)); k = mu * n; i = min(n - 1, int(k)); t = k - i
        tgt = tuple(p3[i][j] + (p3[i + 1][j] - p3[i][j]) * t for j in range(3))
        if u < 0.15:                                               # open wide-ish over the start, settle in behind the marker
            w_ = _smooth(u / 0.15); d = dw * 0.7 * (1 - w_) + df * w_; p = PW * (1 - w_) + PF * w_; c = tgt
        elif mu < 1.0 or u < 0.84:
            d, p, c = df, PF, tgt
        else:                                                      # pull back to the whole route
            w_ = _smooth(min(1.0, (u - 0.84) / 0.16))
            d = df * (1 - w_) + dw * w_; p = PF * (1 - w_) + PW * w_; c = tuple(tgt[j] * (1 - w_) + allc[j] * w_ for j in range(3))
        key = {"f": f, "loc": at(c, d, p), "yaw": Y, "pitch": p}
        for _ in range(40):                                        # never see past the map's edge: move in until every corner is on it
            if all(xy and abs(xy[0]) <= MAP_UU / 2 and abs(xy[1]) <= MAP_UU / 2 for xy in view_corners(key, W, H)): break
            d *= 0.93; key["loc"] = at(c, d, p)
        cam.append(key)
    return {"template": "route_flythrough", "frames": frames, "fps": fps, "w": W, "h": H, "map_uu": MAP_UU, "bbox": bb,
            "focal": FOCAL_MM, "sensor_w": SENSOR_MM * min(1.0, W / H), "sensor_h": SENSOR_MM * min(1.0, H / W),
            "segments": segs, "pins": pins, "marker": marker, "camera": cam, "flight": flight,
            "plane_yaw": PLANE_YAW, "route_color": [1.0, 0.55, 0.08], "marker_color": [1.0, 0.95, 0.8], "pin_color": [0.95, 0.2, 0.15]}


# ---------------------------------------------------------------- the map texture (drawn here, not in Unreal)
def _topo(name):
    j = json.loads((WORLD_ATLAS / name).read_text(encoding="utf-8"))
    sc, tr = j["transform"]["scale"], j["transform"]["translate"]
    arcs = []
    for a in j["arcs"]:
        x = y = 0; pts = []
        for dx, dy in a:
            x += dx; y += dy; pts.append((x * sc[0] + tr[0], y * sc[1] + tr[1]))
        arcs.append(pts)
    def ring(idx):
        out = []
        for i in idx:
            seg = arcs[i] if i >= 0 else arcs[~i][::-1]
            out += seg if not out else seg[1:]
        return out
    return j, ring


def _geoms(j, obj):
    for g in j["objects"][obj]["geometries"]:
        if g["type"] == "Polygon": yield g["arcs"]
        elif g["type"] == "MultiPolygon":
            for poly in g["arcs"]: yield poly


def map_texture(route, out, size=4096, bb=None):
    """Draw the map for the route's window (bb: the plan's own bbox) -> (png path, bbox). Ocean, land, borders, graticule,
    place labels (baked in)."""
    from PIL import Image, ImageDraw, ImageFont
    bb = bb or bbox(path_points(route["waypoints"]))
    S = size
    def px(lon, lat):
        x, y = to_plane(lat, lon, bb)
        return (y / MAP_UU + 0.5) * S, (0.5 - x / MAP_UU) * S          # image: east right, north up
    im = Image.new("RGB", (S, S), (14, 30, 52)); d = ImageDraw.Draw(im)
    for g in range(-180, 181, 10):                                     # graticule
        d.line([px(g, la) for la in range(-80, 81, 5)], fill=(26, 46, 72), width=1)
    for la in range(-80, 81, 10):
        d.line([px(lo, la) for lo in range(-360, 361, 5)], fill=(26, 46, 72), width=1)
    try:
        land, lring = _topo("land-50m.json")
        for poly in _geoms(land, "land"):
            for shift in (-360, 0, 360):
                rings = [[px(x + shift, y) for x, y in lring(r)] for r in poly]
                if rings and len(rings[0]) > 2:
                    d.polygon(rings[0], fill=(58, 72, 66))
                    for h in rings[1:]:
                        if len(h) > 2: d.polygon(h, fill=(14, 30, 52))
        cj, cring = _topo("countries-50m.json")
        for poly in _geoms(cj, "countries"):
            for shift in (-360, 0, 360):
                for r in poly:
                    pl = [px(x + shift, y) for x, y in cring(r)]
                    if len(pl) > 1: d.line(pl, fill=(96, 112, 104), width=2)
    except Exception:
        pass                                                           # no world-atlas: a plain sea grid still reads as a map
    try: font = ImageFont.truetype("arialbd.ttf", max(28, S // 34))
    except Exception: font = ImageFont.load_default()
    for w in unwrap(route["waypoints"]):
        x, y = px(w["lon"], w["lat"])
        tb = d.textbbox((0, 0), w["name"], font=font); tw, th = tb[2] - tb[0], tb[3] - tb[1]
        tx, ty = x - tw / 2, y + S * 0.02
        d.rounded_rectangle([tx - 12, ty - 8, tx + tw + 12, ty + th + 14], radius=10, fill=(10, 16, 26))
        d.text((tx, ty), w["name"], font=font, fill=(250, 246, 236))
    out = Path(out); out.parent.mkdir(parents=True, exist_ok=True); im.save(out)
    return out, bb


# ---------------------------------------------------------------- running Unreal, guarded
def _command(cfg, job_file):
    """The editor command line. MCP transport: the editor just opens the project (Python remote execution on, see
    make_project) and the render code arrives over MCP; CLI transport: the render script runs at startup."""
    exe = editor_exe(cfg)
    run = [] if _c(cfg, "unreal_transport") == "mcp" else [f"-ExecutePythonScript={UE_DIR / 'ue_render.py'}"]
    return [str(exe), str(project_file(cfg)), *run, *map(str, _c(cfg, "unreal_flags"))]


def _append(status, d):
    with open(status, "a", encoding="utf-8") as fh: fh.write(json.dumps(d) + "\n")


def _mcp_code(jf):
    """What editor_run_python runs: point the render script at this job and run it (it returns at once; the render is async)."""
    return ("import unreal, os, runpy\n"
            f"os.environ['VS_UNREAL_JOB'] = {json.dumps(str(jf))}\n"
            f"runpy.run_path({json.dumps(str(UE_DIR / 'ue_render.py'))}, run_name='__main__')\n"
            "print('vs-sent')\n")


class _NotConnected(Exception):
    pass


def _is_err(res):
    return bool(getattr(res, "isError", False) or getattr(res, "is_error", False))   # mcp 1.x / 2.x


def _text(res):
    return "\n".join(getattr(c, "text", "") or "" for c in (getattr(res, "content", None) or []))


async def _mcp_session(cmd, code, errlog, done, state, ping_for=25.0):
    """One MCP server run: ping the editor until it answers (the server connects to it only at startup), then send the
    render code ONCE. -> the tool's text. Raises _NotConnected when the editor never answered (safe to try again)."""
    import asyncio
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    with open(errlog, "a", encoding="utf-8") as el:
        params = StdioServerParameters(command=cmd[0], args=list(cmd[1:]), env=dict(os.environ), encoding_error_handler="replace")
        async with stdio_client(params, errlog=el) as (r, w):
            async with ClientSession(r, w) as s:
                await asyncio.wait_for(s.initialize(), 30)
                t0 = time.time(); ok = False
                while not done.is_set() and time.time() - t0 < ping_for:
                    try:
                        res = await asyncio.wait_for(s.call_tool("editor_run_python", {"code": "import unreal\nprint('vs-ping')"},
                                                                 read_timeout_seconds=20), 25)
                        if not _is_err(res) and "vs-ping" in _text(res): ok = True; break
                    except Exception:
                        pass
                    await asyncio.sleep(2)
                if not ok: raise _NotConnected()
                state["sent"] = True                              # from here on: never sent again, any error is final
                res = await asyncio.wait_for(s.call_tool("editor_run_python", {"code": code}, read_timeout_seconds=120), 130)
                out = _text(res)
                if _is_err(res) or "vs-sent" not in out: raise RuntimeError(out[:300] or "editor_run_python failed")
                return _text(res)


def _mcp_sender(cfg, jf, status, done, log):
    """Thread: keep (re)starting the MCP server until the editor answers, send the render code once, then stop.
    It never decides failure itself: the watch loop's start limit / wall clock do, and set `done` to stop it."""
    import asyncio
    cmd = [str(x) for x in _c(cfg, "unreal_mcp_cmd")]
    errlog = Path(jf).with_name("mcp.log"); tries = 0; state = {"sent": False}
    while not done.is_set():
        tries += 1
        try:
            asyncio.run(_mcp_session(cmd, _mcp_code(jf), errlog, done, state))
            _append(status, {"stage": "mcp", "msg": f"render code sent over MCP (try {tries})"})
            return
        except BaseException as e:                                # (the MCP client wraps errors in exception groups)
            if done.is_set(): return
            if state["sent"]:                                     # the code reached the editor and failed: final, never resent
                _append(status, {"stage": "error", "msg": f"MCP: {_leaf(e)[:300]}"}); return
            with open(errlog, "a", encoding="utf-8") as el: el.write(f"try {tries}: {_leaf(e)[:300]}\n")
        done.wait(3)


def _leaf(e):
    """The innermost message of a (possibly nested) exception group."""
    while getattr(e, "exceptions", None): e = e.exceptions[0]
    return f"{type(e).__name__}: {e}"


def _kill_tree(pr):
    if pr.poll() is not None: return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pr.pid), "/T", "/F"], capture_output=True, timeout=30,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try: pr.kill()
    except Exception: pass
    try: pr.wait(timeout=15)
    except Exception: pass


def _status(path):
    """The heartbeat file the Unreal script appends to: one JSON object per line. -> list of dicts."""
    try: lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError: return []
    out = []
    for ln in lines:
        try: out.append(json.loads(ln))
        except Exception: pass
    return out


def _run_unreal(cfg, plan, work, deadline, log, stop=None, cmd=None):
    """Start the editor on the job, watch it, kill it on any guard. -> (frames_dir or None, why).
    Never blocks on the editor's output (a drain thread reads it); checks the guards twice a second."""
    work = Path(work); frames = work / "frames"
    shutil.rmtree(frames, ignore_errors=True); frames.mkdir(parents=True, exist_ok=True)
    status = work / "status.jsonl"; status.unlink(missing_ok=True)
    job = dict(plan, frames_dir=str(frames), status=str(status), template=TEMPLATE_LEVEL)
    jf = work / "job.json"; jf.write_text(json.dumps(job), encoding="utf-8")
    cmd = cmd or _command(cfg, jf)
    env = dict(os.environ, VS_UNREAL_JOB=str(jf))
    t0 = time.time(); start_limit = float(_c(cfg, "unreal_start_timeout"))
    ulog = work / "unreal.log"; tail = deque(maxlen=40)
    try:
        pr = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, cwd=str(work),
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as e:
        return None, f"Unreal would not start ({str(e)[:80]})"
    def drain():
        with open(ulog, "wb") as fh:
            for line in pr.stdout:
                fh.write(line); tail.append(line.decode("utf-8", "replace").rstrip())
    th = threading.Thread(target=drain, daemon=True); th.start()
    done = threading.Event()
    if _c(cfg, "unreal_transport") == "mcp":
        threading.Thread(target=_mcp_sender, args=(cfg, jf, status, done, log), daemon=True).start()
    seen = set(); why = None
    try:
        while True:
            time.sleep(0.5)
            if stop and stop():
                _kill_tree(pr); raise RuntimeError("cancelled")
            st = _status(status)
            for s in st:
                k = s.get("stage")
                if k and k not in seen:
                    seen.add(k); _log(log, f"    unreal: {k}{(' - ' + str(s.get('msg'))[:160]) if s.get('msg') else ''} ({time.time() - t0:.0f} s)")
            if "error" in seen:
                why = "Unreal: " + next((str(s.get("msg", ""))[:160] for s in st if s.get("stage") == "error"), "error"); break
            if "done" in seen: break
            if pr.poll() is not None:
                why = f"Unreal exited (code {pr.returncode}) before finishing"; break
            now = time.time()
            if "loaded" not in seen and now - t0 > start_limit:
                why = f"Unreal did not load the template within {int(start_limit)} s"; break
            if now > deadline:
                why = f"Unreal passed the rung's wall clock ({int(now - t0)} s)"; break
    finally:
        done.set()
        if why or (stop and stop()):
            _kill_tree(pr)
        else:
            try: pr.wait(timeout=60)                      # it quits on its own after "done"
            except subprocess.TimeoutExpired: _kill_tree(pr)
        th.join(timeout=5)
    if why:
        last = " | ".join(x for x in list(tail)[-6:] if x.strip())[:300]
        if last: _log(log, f"    unreal: last log lines: {last}")
        return None, why
    if len(list(frames.glob("*.png"))) < max(2, int(plan["frames"] * 0.95)):
        return None, f"Unreal wrote {len(list(frames.glob('*.png')))}/{plan['frames']} frames"
    return frames, ""


def frames_to_mp4(frames, out, fps):
    from . import media
    fs = sorted(Path(frames).glob("*.png"))
    seq = Path(frames) / "seq"; shutil.rmtree(seq, ignore_errors=True); seq.mkdir()
    for i, f in enumerate(fs): os.replace(f, seq / f"{i:04d}.png")
    media.ff("-framerate", fps, "-i", seq / "%04d.png", "-vf", "scale=in_range=full:out_range=tv,format=yuv420p", "-c:v", "libx264",
             "-preset", "medium", "-crf", "17", "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709",
             "-color_trc", "bt709", "-movflags", "+faststart", out, timeout=600)
    return Path(out) if media.ok(out) else None


# ---------------------------------------------------------------- QC
CONTENT = """This frame is from a 3D map animation of a journey: {names}.
Does it actually show a map seen from above or at an angle, with a bright route line drawn over it? Reply with ONLY JSON:
{{"map": true|false, "route_line": true|false, "seen": "max 12 words: what the frame shows"}}"""


def _frame(clip, t, out):
    from . import media
    media.ff("-ss", f"{t:.2f}", "-i", clip, "-frames:v", 1, "-vf", "scale=768:-2", out, timeout=120, check=False)
    return Path(out) if Path(out).exists() else None


EW, EH = 320, 180          # size the expected-frame comparison runs at (scaled to the output aspect)
MATCH_MIN = 0.55           # map-pixel correlation a frame must reach (set from the 2026-11-27 renders: see tests)


def expected_frame(plan, map_png, cam, w=None, h=None):
    """What the frame from camera key `cam` should look like, projected here (numpy): -> (gray map image, overlay mask).
    The mask marks the 3D overlays (route, pins, marker): they land in the right place even when the map texture is wrong,
    so the comparison uses the MAP pixels only."""
    import numpy as np
    from PIL import Image, ImageDraw
    W, H = plan["w"], plan["h"]
    w = w or (EW if W >= H else int(EW * W / H)); h = h or int(round(w * H / W))
    tex = np.asarray(Image.open(map_png).convert("L"), dtype=np.float32); S = tex.shape[0]
    th, tv = fov_tans(W, H)
    y, p = math.radians(cam["yaw"]), math.radians(cam["pitch"])
    f = np.array([math.cos(p) * math.cos(y), math.cos(p) * math.sin(y), math.sin(p)])
    r = np.array([-math.sin(y), math.cos(y), 0.0]); u = np.array([-math.sin(p) * math.cos(y), -math.sin(p) * math.sin(y), math.cos(p)])
    sx, sy = np.meshgrid((np.arange(w) + 0.5) / w * 2 - 1, 1 - (np.arange(h) + 0.5) / h * 2)
    d = f[None, None, :] + sx[..., None] * th * r + sy[..., None] * tv * u
    pos = np.asarray(cam["loc"], dtype=np.float64)
    t = np.where(d[..., 2] < -1e-6, -pos[2] / np.minimum(d[..., 2], -1e-6), np.inf)
    gx, gy = pos[0] + t * d[..., 0], pos[1] + t * d[..., 1]
    tu = np.clip(((gy / MAP_UU + 0.5) * S).astype(np.int64), 0, S - 1); tvv = np.clip(((0.5 - gx / MAP_UU) * S).astype(np.int64), 0, S - 1)
    img = tex[tvv, tu]
    mask = Image.new("L", (w, h), 0); dr = ImageDraw.Draw(mask)
    def pt(P):
        s = screen(cam, P, W, H)
        return None if not s else ((s[0] + 1) / 2 * w, (1 - s[1]) / 2 * h)
    lw = max(6, w // 18)
    for s in plan["segments"]:
        if s["show"] > cam["f"] + 2: continue
        a = [s["loc"][i] - s["dir"][i] * s["len"] / 2 for i in range(3)]; b = [s["loc"][i] + s["dir"][i] * s["len"] / 2 for i in range(3)]
        pa, pb = pt(a), pt(b)
        if pa and pb: dr.line([pa, pb], fill=255, width=lw)
    for q in plan["pins"]:
        top = (q["loc"][0], q["loc"][1], q["loc"][2] + 0.03 * plan["map_uu"])
        pa, pb = pt(q["loc"]), pt(top)
        if pa and pb: dr.line([pa, pb], fill=255, width=lw); dr.ellipse([pb[0] - lw * 2, pb[1] - lw * 2, pb[0] + lw * 2, pb[1] + lw * 2], fill=255)
    m = min(plan["marker"], key=lambda k: abs(k["f"] - cam["f"]))
    pm = pt(m["loc"])
    if pm: dr.ellipse([pm[0] - lw * 2.5, pm[1] - lw * 2.5, pm[0] + lw * 2.5, pm[1] + lw * 2.5], fill=255)
    return img, np.asarray(mask) > 0


def frame_match(plan, map_png, clip, work, keys=(0.3, 0.6, 1.0)):
    """Rendered frames vs the expected ones -> (worst correlation, [per-key]). Map pixels only (overlays masked out),
    both sides blurred a little; correlation ignores the renderer's brightness / tone curve. A turned, mirrored or
    misplaced map scores low; a right one high."""
    import numpy as np
    from PIL import Image, ImageFilter
    work = Path(work); work.mkdir(parents=True, exist_ok=True); scores = []
    for k in keys:
        cam = plan["camera"][min(len(plan["camera"]) - 1, int(round(k * (len(plan["camera"]) - 1))))]
        exp, mask = expected_frame(plan, map_png, cam)
        h, w = exp.shape
        got = _frame(clip, min(cam["f"] / plan["fps"], plan["frames"] / plan["fps"] - 0.05), work / f"match_{int(k * 100)}.png")
        if not got: return 0.0, scores
        g = np.asarray(Image.open(got).convert("L").resize((w, h), Image.BILINEAR).filter(ImageFilter.GaussianBlur(1.5)), dtype=np.float32)
        e = np.asarray(Image.fromarray(exp.astype(np.uint8)).filter(ImageFilter.GaussianBlur(1.5)), dtype=np.float32)
        keep = ~np.asarray(Image.fromarray((mask * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(5)), dtype=bool)
        a, b = g[keep] - g[keep].mean(), e[keep] - e[keep].mean()
        den = float(np.sqrt((a * a).sum() * (b * b).sum()))
        scores.append(round(float((a * b).sum() / den), 3) if den > 1e-6 else 0.0)
    return min(scores), scores


def qc_clip(cfg, clip, work, route, log, plan=None, map_png=None):
    """-> (ok, why). Blank frames (pixels); the rendered map against the expected one (pixels, when the plan is given:
    smoke 2026-11-27 - a map turned 90 deg passed the vision checks); hard faults (qc_repair.clip_ok); orientation;
    content (is it a map with a route?) on the frame at 70 %. Any doubt rejects: the ladder climbs."""
    from . import media, qc, qc_repair
    from PIL import Image, ImageStat
    work = Path(work); work.mkdir(parents=True, exist_ok=True)
    d = media.dur(clip)
    for f in (0.1, 0.5, 0.9):
        p = _frame(clip, d * f, work / f"blank_{int(f * 100)}.jpg")
        if not p: return False, f"no frame at {d * f:.1f}s"
        if ImageStat.Stat(Image.open(p).convert("L")).stddev[0] < 6.0: return False, f"blank frame at {d * f:.1f}s"
    if plan and map_png:
        worst, scores = frame_match(plan, map_png, clip, work)
        _log(log, f"    unreal: map match {scores}")
        if worst < MATCH_MIN: return False, f"the rendered map does not match the plan (match {scores}, need {MATCH_MIN})"
    ok, why = qc_repair.clip_ok(cfg, clip, work, "unreal")
    if not ok: return False, why
    mid = _frame(clip, d * 0.7, work / "content.jpg")
    if not mid: return False, "no frame for the content check"
    o, olog = qc._orientation(cfg, mid)
    if o: return False, f"{o} ({olog[:80]})"
    from . import footage
    from .llm import parse_json
    try:
        j = parse_json(footage._vision(dict(cfg, vet_provider="local"), mid,
                                       CONTENT.format(names=" -> ".join(w["name"] for w in route["waypoints"]))))
    except Exception as e:
        return False, f"content check unavailable ({str(e)[:60]})"
    if not (j.get("map") is True and j.get("route_line") is True):
        return False, f"does not show the route ({str(j.get('seen', ''))[:80]})"
    return True, ""


# ---------------------------------------------------------------- the rung
def tag(how): return "GENERATED · 3D MAP"


def clip(cfg, work, vo, key, W, H, secs, log, subject=None, stop=None, route=None):
    """The whole rung for one span. -> (clip path, how) or (None, why). Never raises, except "cancelled"."""
    t0 = time.time()
    try:
        return _clip(cfg, work, vo, key, W, H, secs, log, subject, stop, t0, route)
    except Exception as e:
        if str(e) == "cancelled": raise
        return None, f"crash ({type(e).__name__}: {str(e)[:100]})"


def _clip(cfg, work, vo, key, W, H, secs, log, subject, stop, t0, route=None):
    from . import media
    ok, why = available(cfg)
    if not ok: return None, why                                   # not installed / off: cheap, not remembered
    tpl = match(vo, subject)
    if not tpl: return None, "no Unreal template fits this line"
    work = Path(work); work.mkdir(parents=True, exist_ok=True)
    out = work / f"{key}_unreal.mp4"; note = work / f"{key}_unreal.json"
    if media.ok(out):
        try: return out, json.loads(note.read_text(encoding="utf-8")).get("how", "Unreal 3D map")
        except Exception: return out, "Unreal 3D map"
    if note.is_file():                                            # single try per span
        try:
            j = json.loads(note.read_text(encoding="utf-8"))
            if not j.get("ok"): return None, j.get("why", "tried before")
        except Exception: pass
    def fail(w):
        try: note.write_text(json.dumps({"ok": False, "why": w, "secs": round(time.time() - t0, 1)}), encoding="utf-8")
        except OSError: pass
        _log(log, f"    unreal: {w}")
        return None, w
    route = route or route_params(cfg, vo, log)
    if not route: return fail("the line names no route between two real places")
    deadline = t0 + float(_c(cfg, "unreal_timeout"))
    rw = work / f"{key}_unreal"; rw.mkdir(exist_ok=True)
    fps = int(_c(cfg, "unreal_fps")); secs = min(max(float(secs), 3.0), float(_c(cfg, "unreal_max_secs")))
    plan = plan_scene(route, secs, fps, W, H)
    if not plan.get("fits"): return fail("no camera framing fits this route on the map")
    tex, _ = map_texture(route, rw / "map.png", bb=plan["bbox"])
    plan["map_png"] = str(tex)
    _log(log, f"    unreal: {tpl}: {' -> '.join(w['name'] for w in route['waypoints'])} ({route['kind']}, {plan['frames']} frames)")
    from . import gpu_lock
    left = deadline - time.time() - float(_c(cfg, "unreal_min_render"))
    if left <= 0 or not gpu_lock.acquire("Unreal rung", timeout=left,
                                         on_wait=lambda m: _log(log, f"    unreal: waiting for the GPU ({m.get('desc', '?')})")):
        return fail("GPU busy for too long")
    try:
        frames, why = _run_unreal(cfg, plan, rw, deadline, log, stop)
    finally:
        gpu_lock.release()
    if not frames: return fail(why)
    r = frames_to_mp4(frames, out, fps)
    shutil.rmtree(frames, ignore_errors=True)
    if not r: return fail("encoding the frames failed")
    good, why = qc_clip(cfg, r, rw / "qc", route, log, plan=plan, map_png=tex)
    if not good:
        bad = r.with_name(r.stem + "_rejected.mp4"); os.replace(r, bad)
        return fail(f"QC rejected the render: {why}")
    how = f"Unreal 3D map: {' -> '.join(w['name'] for w in route['waypoints'])} ({time.time() - t0:.0f} s)"
    try: note.write_text(json.dumps({"ok": True, "how": how, "route": route, "secs": round(time.time() - t0, 1)}), encoding="utf-8")
    except OSError: pass
    return r, how


# ---------------------------------------------------------------- project / template build (one-off, by hand)
def make_project(cfg):
    """Write the .uproject (Python + Movie Render Queue + editor scripting plugins on). -> path."""
    pf = project_file(cfg); pf.parent.mkdir(parents=True, exist_ok=True)
    pf.write_text(json.dumps({"FileVersion": 3, "EngineAssociation": "", "Category": "", "Description": "Video Studio Unreal rung",
                              "Plugins": [{"Name": n, "Enabled": True} for n in
                                          ("PythonScriptPlugin", "MovieRenderPipeline", "EditorScriptingUtilities", "SequencerScripting")]},
                             indent=1), encoding="utf-8")
    ini = pf.parent / "Config" / "DefaultEngine.ini"; ini.parent.mkdir(exist_ok=True)
    ini.write_text(REMOTE_EXEC_INI, encoding="utf-8")
    return pf


# Python remote execution for the MCP server, kept on this PC: multicast bound to loopback, TTL 0 (never leaves the host).
REMOTE_EXEC_INI = """[/Script/PythonScriptPlugin.PythonScriptPluginSettings]
bRemoteExecution=True
RemoteExecutionMulticastGroupEndpoint=239.0.0.1:6766
RemoteExecutionMulticastBindAddress=127.0.0.1
RemoteExecutionMulticastTtl=0
RemoteExecutionSendBufferSizeBytes=2097152
RemoteExecutionReceiveBufferSizeBytes=2097152
"""


def build(cfg, log=print):
    """Create the project, run ue_scripts/ue_build_template.py in the editor (template level + materials), then a short warm-up
    render so the shaders are compiled before a live job ever waits on them. -> (ok, why)"""
    exe = editor_exe(cfg)
    if not exe: return False, "Unreal Engine not installed"
    make_project(cfg)
    work = Path(_c(cfg, "unreal_project_dir")) / "Saved" / "vs_build"; work.mkdir(parents=True, exist_ok=True)
    status = work / "status.jsonl"; status.unlink(missing_ok=True)
    cmd = [str(exe), str(project_file(cfg)), f"-ExecutePythonScript={UE_DIR / 'ue_build_template.py'}", *map(str, _c(cfg, "unreal_flags"))]
    env = dict(os.environ, VS_UNREAL_STATUS=str(status), VS_UNREAL_TEMPLATE=TEMPLATE_LEVEL)
    from . import gpu_lock
    _log(log, "build: waiting for the GPU lock")
    if not gpu_lock.acquire("Unreal template build", timeout=3600): return False, "GPU busy for an hour"
    try:
        return _build_locked(cfg, cmd, env, work, status, log)
    finally:
        gpu_lock.release()


def _build_locked(cfg, cmd, env, work, status, log):
    t0 = time.time(); _log(log, f"build: {' '.join(cmd)}")
    pr = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    def drain():
        with open(work / "build.log", "wb") as fh:
            for line in pr.stdout: fh.write(line)
    threading.Thread(target=drain, daemon=True).start()
    limit = 3600                                                   # the first launch compiles the engine's shaders: be patient once
    while pr.poll() is None and time.time() - t0 < limit:
        time.sleep(2)
        st = [s.get("stage") for s in _status(status)]
        if "done" in st or "error" in st: break
    try: pr.wait(timeout=120)
    except subprocess.TimeoutExpired: _kill_tree(pr)
    st = _status(status)
    if not any(s.get("stage") == "done" for s in st):
        _kill_tree(pr)
        return False, "template build failed: " + next((str(s.get("msg")) for s in st if s.get("stage") == "error"), f"see {work / 'build.log'}")
    _log(log, f"build: template saved ({time.time() - t0:.0f} s)")
    return True, f"template built in {time.time() - t0:.0f} s"


def try_line(cfg, vo, out, secs, W, H, log=print, keep_note=True):
    out = Path(out); out.mkdir(parents=True, exist_ok=True)
    if not keep_note:
        for f in out.glob("*_unreal.json"): f.unlink()
    return clip(cfg, out, vo, "try", W, H, secs, log)


def _cfg():
    try:
        from . import config
        return config.load()
    except Exception:
        return {}


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Video Studio Unreal rung")
    ap.add_argument("cmd", choices=["status", "build", "try"])
    ap.add_argument("vo", nargs="?", default="")
    ap.add_argument("--out", default=str(Path(DEFAULTS["unreal_project_dir"]).parent / "tries"))
    ap.add_argument("--secs", type=float, default=8.0)
    ap.add_argument("--w", type=int, default=1920); ap.add_argument("--h", type=int, default=1080)
    a = ap.parse_args(argv)
    cfg = _cfg()
    if a.cmd == "status":
        ok, why = available(cfg)
        print(json.dumps({"ok": ok, "why": why, "editor": str(editor_exe(cfg) or ""), "project": str(project_file(cfg))}, indent=1)); return
    if a.cmd == "build":
        print(build(cfg)); return
    t = time.time(); c, how = try_line(cfg, a.vo, a.out, a.secs, a.w, a.h)
    print(json.dumps({"clip": str(c or ""), "how": how, "secs": round(time.time() - t, 1)}, indent=1))


if __name__ == "__main__":
    main()
