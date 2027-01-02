"""The planning stage's last step (owner 2026-12-08): "All assets (Flow, Grok, Atlas, DVIDS) must be built and saved into a plan
before the timeline walk begins. The timeline walk should just pull the pre-made files and hand them to the FFmpeg stitcher.
No more last-second renders."

Before this, the explainer's assembly still made things at the last second: every still's camera move, the cold open's shots,
the source quotes, the cards over a picture, the round-2 splice. They are all content-cached, so running the timeline build
once HERE, right after the beats' assets are made, puts every one of them on disk. The manifest (build/plan_assets.json, or
short/plan_assets.json) lists each beat's rung and files and every file the timeline uses.

At assembly, check() compares the files on disk before and after the timeline walk: anything made there is logged by name as
"made at assembly (not planned)" - the gate that keeps the rule visible.
"""
import json
import time
from pathlib import Path

DIRS = ("build/public", "charts", "motion", "stills", "build/director", "short/public")
SKIP = ("_chunks", "bundle", "remotion")


def files(job):
    """-> {relative path} of every asset file the timeline can use (not the render's pieces)."""
    job = Path(job); out = set()
    for d in DIRS:
        root = job / d
        if not root.is_dir(): continue
        for f in root.rglob("*"):
            if f.is_file() and not any(s in f.parts for s in SKIP) and f.suffix.lower() in (".mp4", ".jpg", ".jpeg", ".png", ".webp", ".wav"):
                out.add(f.relative_to(job).as_posix())
    return out


def _timeline_media(tl):
    srcs = set()
    for b in tl.get("beats") or []:
        for g in b.get("bgs") or []:
            for s in [g.get("src")] + list(g.get("layers") or []) + [(g.get("inset") or {}).get("src")]:
                if s and not str(s).startswith("http"): srcs.add(str(s).split("?")[0])
    return sorted(srcs)


def _write(job, root, plan, tl, made, secs, kind):
    beats = {}
    if kind == "long":
        from .director import _long_assets_of
        for s in plan.get("sections", []):
            for v in s.get("visuals", []):
                try: fs = _long_assets_of(job, v)
                except Exception: fs = []
                beats[v["id"]] = {"rung": v.get("director_rung"), "files": fs, "tag": v.get("tag"), "credit": v.get("credit") or v.get("clip_credit"),
                                  "on_disk": all((job / f).is_file() for f in fs)}
    media_ = _timeline_media(tl)
    pub = root / "public"
    missing = [m for m in media_ if not (pub / m).is_file()]
    man = {"made": time.strftime("%Y-%m-%d %H:%M"), "secs": round(secs), "beats": beats, "timeline_media": media_,
           "missing": missing, "made_in_premake": sorted(made)}
    (root / "plan_assets.json").write_text(json.dumps(man, indent=1, ensure_ascii=False), encoding="utf-8")
    return man


def run_long(job, plan, cfg, log, stop=lambda: False):
    """Every last-second render of the explainer made now. -> manifest"""
    from . import explainer, camera_moves
    job = Path(job); t0 = time.time(); before = files(job)
    log("Planning stage: pre-making every camera move, the cold open, quotes and cards before the timeline walk")
    explainer.build(job, plan, cfg, log, stop)
    pub = job / "build" / "public"
    if camera_moves.mode(cfg) == "framed": camera_moves.render_props(pub, cfg, log, stop)
    if cfg.get("long_assembly", "ffmpeg") == "ffmpeg":   # owner 2026-12-11: the cards and drawings drawn now, not at assembly
        from . import ffassembly
        data, _, total, render = explainer.drawn_setup(job, cfg, log, stop)
        ffassembly.size(explainer.W, explainer.H)
        from . import ffroute
        if not ffroute.remotion_on(cfg):   # owner 2027-01-02: FFmpeg-first - the stills' moves and cards made now, no Remotion
            ffroute.flatten(data, pub, log, (explainer.W, explainer.H), cfg, stop)
        else: ffassembly.predraw(data, total, render, job / "build" / "_predrawn", log)
    made = files(job) - before
    tl = json.loads((pub / "teaser.json").read_text(encoding="utf-8"))
    man = _write(job, job / "build", plan, tl, made, time.time() - t0, "long")
    log(f"Planning stage done: {len(man['timeline_media'])} file(s) in the timeline, all on disk"
        if not man["missing"] else f"Planning stage: {len(man['missing'])} timeline file(s) missing: {', '.join(man['missing'][:5])}")
    log(f"  {len(made)} file(s) pre-made now in {time.time() - t0:.0f}s; manifest build/plan_assets.json")
    return man


def run_short(job, plan, cfg, log, stop=lambda: False):
    from . import short, camera_moves
    job = Path(job); t0 = time.time(); before = files(job)
    log("Planning stage (Short): pre-making every camera move and card before the timeline walk")
    short.build(job, plan, cfg, log)
    pub = job / "short" / "public"
    if camera_moves.mode(cfg) == "framed": camera_moves.render_props(pub, cfg, log, stop)
    if cfg.get("short_assembly", "ffmpeg") == "ffmpeg":   # owner 2026-12-11: the Short's cards drawn now, not at assembly
        from . import ffassembly
        data, _, total, render = short.drawn_setup(job, cfg, log, stop)
        ffassembly.size(1080, 1920)
        from . import ffroute
        try:
            if not ffroute.remotion_on(cfg): ffroute.flatten(data, pub, log, (1080, 1920), cfg, stop)   # FFmpeg-first (2027-01-02)
            else: ffassembly.predraw(data, total, render, job / "short" / "_predrawn", log)
        finally: ffassembly.size(1920, 1080)
    made = files(job) - before
    tl = json.loads((pub / "teaser.json").read_text(encoding="utf-8"))
    man = _write(job, job / "short", plan, tl, made, time.time() - t0, "short")
    log(f"Planning stage (Short) done: {len(man['timeline_media'])} file(s) in the timeline"
        + (f", {len(man['missing'])} missing" if man["missing"] else ", all on disk") + f"; {len(made)} pre-made now")
    return man


def check(job, before, log, kind="long"):
    """After the timeline walk at assembly: anything made there was not planned. Logged by name; never stops the render."""
    made = sorted(files(job) - before)
    if made:
        log(f"  timeline walk: {len(made)} file(s) made at assembly (not planned): {', '.join(made[:6])}" + (" ..." if len(made) > 6 else ""))
    else:
        log("  timeline walk: every file came from the plan (nothing made at assembly)")
    return made
