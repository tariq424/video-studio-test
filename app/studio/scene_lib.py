"""Scene library: pre-written, parameterized Three.js templates fed with pictures as DATA (owner 2026-12-12: "Stop having the LLM
write custom Three.js code from scratch for every beat (which causes hallucinated pillars). Instead, build a library of pre-written,
parameterized Three.js templates ... When the pipeline fetches bulk images from Koda or Flow, it passes those images as data into
the template. The pre-written code maps the images onto the 3D geometry and animates the camera.")

    render(template, images, secs, w, h, out, log) -> (mp4 | None, why)

The templates live in remotion/src/SceneLib.tsx (one Remotion composition, "SceneLib"). No AI writes or edits code here: the only
inputs are the pictures (already checked by the vision model), the length and a seed. A template's look is FROZEN by version;
a change means a new version in TEMPLATES.

Speed: the Remotion project is bundled ONCE (remotion/_scene_bundle, rebuilt only when SceneLib.tsx / Root.tsx change) and the
pictures are served from a small local web server for the render, so a beat costs one render, never a webpack build.
"""
from . import procs
import functools, hashlib, http.server, json, re, shutil, subprocess, threading, time
from pathlib import Path

TEMPLATES = {
    "carousel":    {"version": "carousel-v1 (2026-12-12)", "min": 3, "max": 8,
                    "good_for": "a list of separate things: products, people's roles, options, examples, steps"},
    "pano_wall":   {"version": "pano-wall-v1 (2026-12-12)", "min": 3, "max": 7,
                    "good_for": "places, a journey, a timeline, a sweep across a scene or an era"},
    "screen_grid": {"version": "screen-grid-v1 (2026-12-12)", "min": 4, "max": 9,
                    "good_for": "media, news coverage, screens, data, many voices or sources at once, online / apps"},
    # owner 2026-12-13: ONE seed picture (Flow or any maker) rendered as a Three.js move - quicker than another AI video
    "seed_fill":   {"version": "seed-fill-v1 (2026-12-13)", "min": 1, "max": 1, "max_secs": 30,
                    "good_for": "any single picture: a push with a drift, a light sweep and dust in front"},
    "seed_float":  {"version": "seed-float-v1 (2026-12-13)", "min": 1, "max": 1, "max_secs": 30,
                    "good_for": "any single picture: a framed panel the camera orbits"},
}
SEEDS = ("seed_fill", "seed_float")
TIME_CAP = 120          # seconds: the whole render (the conveyor's per-rung cap)
MAX_SECS = 16.0         # longer beats render this long and the end is held (the camera has settled)

SCREENY = re.compile(r"\b(news|headlines?|media|screens?|tv|television|online|internet|apps?|social|posts?|tweets?|videos?|"
                     r"channels?|platforms?|data|feeds?|coverage|reports?|sources?|websites?|podcasts?|interviews?)\b", re.I)
PLACEY = re.compile(r"\b(cit(y|ies)|countr(y|ies)|world|across|journey|road|travel(l?ed)?|history|decades?|centur(y|ies)|era|"
                    r"years?|timeline|from .* to|landscape|regions?|coast|skyline|streets?|nations?)\b", re.I)


def pick(vo, n, seed=0, avoid=None):
    """The template for a beat with n pictures: screens for media / data lines, the curved wall for places / time, else the
    carousel. -> name or None (too few pictures). `avoid`: the template used just before (never the same twice in a row)."""
    if n == 1:   # one seed picture: the two seed templates take turns
        order = list(SEEDS[seed % 2:] + SEEDS[:seed % 2])
        if avoid in order: order.remove(avoid)
        return order[0]
    fits = [t for t, d in TEMPLATES.items() if d["min"] <= n and t not in SEEDS]
    if not fits: return None
    order = []
    if SCREENY.search(vo or ""): order.append("screen_grid")
    if PLACEY.search(vo or ""): order.append("pano_wall")
    order += ["carousel", "pano_wall", "screen_grid"][seed % 3:] + ["carousel", "pano_wall", "screen_grid"][:seed % 3]
    order = [t for i, t in enumerate(order) if t in fits and t not in order[:i]]
    if avoid in order and len(order) > 1: order.remove(avoid)
    return order[0] if order else None


# ------------------------------------------------------------------ one bundle, rebuilt only when the templates change
_BLOCK = threading.Lock()


def _rdir():
    from . import config
    return config.ROOT / "remotion"


def _stamp(rdir):
    h = hashlib.sha1()
    for f in sorted((rdir / "src").rglob("*.ts*")):
        h.update(f.name.encode()); h.update(str(f.stat().st_mtime_ns).encode())
    return h.hexdigest()[:16]


def bundle(log=print):
    """-> the bundle folder (built once; reused while the Remotion sources are unchanged)."""
    from . import short
    with _BLOCK:
        rdir = short._ensure_remotion(log)
        out = rdir / "_scene_bundle"; st = rdir / "_scene_bundle.stamp"; want = _stamp(rdir)
        if (out / "index.html").is_file() and st.is_file() and st.read_text().strip() == want:
            return out
        shutil.rmtree(out, ignore_errors=True)
        t0 = time.time()
        r = subprocess.run([short._npx(), "remotion", "bundle", "src/Root.tsx", f"--out-dir={out}"], cwd=rdir, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=600)
        if r.returncode != 0 or not (out / "index.html").is_file():
            raise RuntimeError("scene bundle failed: " + " ".join((r.stdout + r.stderr).split())[-300:])
        st.write_text(want)
        log(f"  scene library: Remotion bundle built in {time.time() - t0:.0f} s (reused until the templates change)")
        return out


# ------------------------------------------------------------------ pictures served to the render
class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a): pass

    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*"); super().end_headers()


class serve:
    """with serve(folder) as base_url: the folder's files over http://127.0.0.1:<port>/ (the render's pictures)."""
    def __init__(self, root):
        self.root = Path(root)

    def __enter__(self):
        h = functools.partial(_Quiet, directory=str(self.root))
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{self.srv.server_address[1]}"

    def __exit__(self, *a):
        try: self.srv.shutdown(); self.srv.server_close()
        except Exception: pass


def render(template, images, secs, w, h, out, log=print, seed=0, timeout=TIME_CAP, cfg=None):
    """-> (mp4 | None, why). One Remotion render of a frozen template with the beat's pictures, hard-capped at `timeout`."""
    from . import short, media
    cfg = cfg or {}
    if template not in TEMPLATES: return None, f"unknown template {template}"
    d = TEMPLATES[template]
    images = [Path(p) for p in images if Path(p).is_file()][: d["max"]]
    if len(images) < d["min"]: return None, f"{template} needs {d['min']}+ pictures, has {len(images)}"
    out = Path(out); out.parent.mkdir(parents=True, exist_ok=True); out.unlink(missing_ok=True)
    t0 = time.time()
    try: bdir = bundle(log)
    except Exception as e: return None, f"failed to render ({str(e)[:160]})"
    rsecs = max(2.0, min(float(secs), float(d.get("max_secs") or cfg.get("scene_lib_max_secs", MAX_SECS))))
    stage = out.parent / f"{out.stem}_pics"; shutil.rmtree(stage, ignore_errors=True); stage.mkdir(parents=True)
    names = []
    for i, p in enumerate(images):   # a private copy: only these pictures are served
        n = f"{i:02d}{p.suffix.lower() or '.jpg'}"; shutil.copyfile(p, stage / n); names.append(n)
    props = out.with_suffix(".props.json")
    left = max(20, timeout - (time.time() - t0))
    try:
        with serve(stage) as base:
            props.write_text(json.dumps({"template": template, "images": [f"{base}/{n}" for n in names], "secs": rsecs,
                                         "w": int(w), "h": int(h), "seed": int(seed)}), encoding="utf-8")
            cmd = [short._npx(), "remotion", "render", str(bdir), "SceneLib", str(out), f"--props={props}",
                   f"--gl={cfg.get('remotion_gl') or 'angle'}", f"--concurrency={int(cfg.get('scene_lib_concurrency', 4))}",
                   "--log=error", "--crf=16", "--x264-preset=veryfast"]
            p = procs.run_tree(cmd, cwd=_rdir(), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=left)
    except subprocess.TimeoutExpired:
        out.unlink(missing_ok=True); return None, f"timed out (render passed the {timeout:.0f} s cap)"
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    if p.returncode != 0 or not out.is_file() or out.stat().st_size < 10000:
        return None, f"failed to render (exit {p.returncode}: {' '.join((p.stdout + p.stderr).split())[-160:]})"
    if secs > rsecs + 0.05:   # a long beat holds the settled last frame
        held = out.with_name(out.stem + "_held.mp4")
        media.ff("-i", out, "-vf", f"tpad=stop_mode=clone:stop_duration={secs - rsecs:.2f}", "-an", "-c:v", "libx264", "-preset",
                 "veryfast", "-crf", "16", "-pix_fmt", "yuv420p", held, timeout=120)
        held.replace(out)
    from .made_with import note as _made
    _made("scene library", f"{template} ({d['version']}) with {len(images)} checked picture(s)")
    return out, f"{template} ({d['version']}), {len(images)} pictures, rendered in {time.time() - t0:.0f} s"
