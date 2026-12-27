"""Single shared visual rung registry for Shorts, explainers, interviews, and QC repair."""
SHARED_RUNG_NAMES = (
    "stock", "grok", "imagebot", "meta_chain", "ai_image", "chatgpt_chain", "unreal", "blender", "physics_react", "video",
    "cloud", "marble", "local_i2v_own_frame", "wangp", "static_image",
    "studio3d", "physics", "motion", "hyperframes", "threejs", "stylized", "animated_still", "card",
)   # stylized: owner 2026-12-14, the court-artist / woodcut fallback before any card
# imagebot: owner 2026-12-15, Grok Bot's ImageBot still right after grok (imagebot_rung.py)
TERMINAL_FLOOR = ("illustration", "silhouette", "card")

# 12-26 (job 20261226_133645: repair walked grok's login wall and the Copilot -> Meta chain, ~4.5 min a span, before Bing at
# ~40 s): the browser chains and slow makers go after every quick rung; the floor stays last. Stable within each tier.
SLOW_RUNGS = ("grok", "meta_chain", "chatgpt_chain", "unreal", "video", "cloud", "marble", "local_i2v_own_frame", "wangp")
FLOOR_RUNGS = ("motion", "stylized", "animated_still", "illustration", "silhouette", "card")


def fastest_first(names):
    """Quick rungs, then the slow browser chains / makers, then the floor; each tier in its given order."""
    tier = lambda n: 2 if n in FLOOR_RUNGS else 1 if n in SLOW_RUNGS else 0
    return sorted(names, key=tier)


def physics_after_stage(names):
    """physics_react (Rapier) comes before Blender/STAGE wherever a walk puts it (owner 2026-12-04 eve: .js and Rapier first,
    they make the fastest videos; was "just below STAGE")."""
    names = list(names)
    if "physics_react" in names and "blender" in names and names.index("physics_react") > names.index("blender"):
        names.remove("physics_react"); names.insert(names.index("blender"), "physics_react")
    return names


def not_here(why):
    """A gated rung that does not apply to this line (physics_react on a line without real physics): skipped, not failed."""
    return str(why or "").startswith("not a physics line")
def build_registry(handlers: dict):
    return [(n, handlers[n]) for n in SHARED_RUNG_NAMES if n in handlers]
def short_order(own_footage: bool = False):
    base = [n for n in SHARED_RUNG_NAMES if n != "card"]
    return (["source"] + base + ["card"]) if own_footage else (base + ["card"])


# Owner, 2026-11-29: "we should NEVER fail all rungs and land on motion-clip ... all rungs must have a shared resource for both
# short and explainers". The picture rungs before the drawn floor, as the shared handlers (qc_repair.RUNGS) run them.
DRAWN_FLOOR = ("studio3d", "physics", "motion", "hyperframes", "threejs", "stylized", "animated_still", "card")
PICTURE_RUNGS = tuple(n for n in SHARED_RUNG_NAMES if n not in DRAWN_FLOOR and n != "stock")


def picture_walk(cfg, text, work, job_dir, width, height, secs, log, skip=(), src_mp4=None, key="slot", trail=None, order=None,
                 extra=None, info=None):
    """Walk the shared picture rungs (PICTURE_RUNGS minus `skip`, which the caller already tried) for one slot, before any
    drawing. -> (clip, rung name, why) or (None, "", reasons). Every rung is isolated: a failure moves to the next one.
    trail: a list that gets one {rung, ok, secs, why[, skipped]} per maker tried (Grok Bot review 2026-12-15: log every try).
    order: rung names to try first, in that order (owner 2026-12-16: the conveyor's makers order); the rest follow as usual.
    extra: more handlers {name: fn(ctx) -> (clip, still, why)} (the conveyor's koda_image). info: gets "still" - the picture the
    firing rung made, when it made one (so the caller can give it a Three.js move)."""
    import time
    from pathlib import Path
    from . import qc_repair
    work = Path(work); work.mkdir(parents=True, exist_ok=True)
    ctx = {"cfg": cfg, "log": log, "mp4": Path(src_mp4) if src_mp4 else work / "none.mp4", "job": Path(job_dir),
           "vert": height > width, "W": width, "H": height, "a": -1e9, "b": -1e9, "need": float(secs), "key": key,
           "work": work, "images": [], "vo": text}
    from . import rung_guard
    guard = rung_guard.for_job(job_dir)
    handlers = dict(qc_repair.RUNGS); handlers.update(extra or {}); tried = []
    names = [n for n in (order or ()) if n in handlers] + [n for n in PICTURE_RUNGS if n not in (order or ())]
    for name in names:
        if name in skip or name not in handlers: continue

        def one(fn=handlers[name]):
            try:
                clip, img, why = fn(ctx)
            except Exception as e:
                if str(e) == "cancelled" or type(e).__name__ == "Paused": raise
                clip, img, why = None, None, f"error: {type(e).__name__}: {str(e)[:120]}"
            if clip and info is not None and img: info["still"] = img
            return clip, why
        t0 = time.time()
        res, off = rung_guard.run(guard, name, one, lambda r: "fired" if r[0] else ("skipped" if not_here(r[1]) else "failed"),
                                  lambda r: r[1], log, "    shared ")
        if off:
            log(f"    shared {name}: skipped: {off}")
            if trail is not None: trail.append({"rung": name, "ok": False, "secs": 0.0, "why": str(off)[:160], "skipped": True})
            continue
        clip, why = res
        log(f"    shared {name}: {'fired' if clip else 'failed'}: {why}")
        if trail is not None:
            trail.append({"rung": name, "ok": bool(clip), "secs": round(time.time() - t0, 1), "why": str(why)[:160]})
        if clip: return clip, name, why
        tried.append(f"{name}: {why}")
    return None, "", "; ".join(tried)
