"""Cold open (owner 2026-12-03/04): every explainer opens with 15-20 s of the video's most striking MOVING shots, music only, no
voice - then the title card and the narrator's hook, as the Flow factory's films do ("The Visitor": 24 s of Veo shots, loud
music, a title card). Veo clips are a daily-capped luxury, so the shots come from what the job already made:
  1. the job's real 3D STAGE scenes (motion/<beat>.mp4 from the blender rung);
  2. its best pictures (Asset Bible, Flow, AI) turned into DEPTH-MESH 3D shots (stage_rung.render_plate deep=True): the camera
     orbits / pushes / cranes through real geometry - never the banned warp;
preferring the later, high-stakes sections (a tease of what is coming). Source clips (someone else's footage) are not used.
Settings: cold_open (true), cold_open_secs (16), cold_open_shots (4)."""
import random
from pathlib import Path

from . import media

MOVES = ["orbit", "dolly", "crane", "pull"]


def _candidates(job, plan):
    """[(kind, path, beat id)] in tease order: later sections first, then the earlier ones; one per beat."""
    from .explainer import picture_of
    secs = plan.get("sections") or []
    order = list(range(len(secs) // 3, len(secs))) + list(range(0, len(secs) // 3))
    # owner 2026-12-04: the teaser shows what is COMING - never a picture the video shows right after the title. Beats that start
    # in the narration's first minute (~150 words), or its first quarter in a short video, are left out.
    words = [len(str(s.get("vo") or "").split()) for s in secs]
    skip_until = min(150, 0.25 * sum(words))
    early, w = set(), 0
    for s, n in zip(secs, words):
        if w < skip_until:
            early.update(v["id"] for v in s.get("visuals", []))
        w += n
    out = []
    conv = _conveyor_files(job)
    for si in order:
        for v in secs[si].get("visuals", []):
            if v["id"] in early: continue
            if v.get("stock_src") == "source": continue
            mv = _moving_footage(job, v, conv)   # Tariq 2026-12-20: licensed stock / conveyor clips count (stock-first jobs)
            if mv:
                out.append(("footage", mv, v["id"])); continue
            mo = job / "motion" / f"{v['id']}.mp4"
            if v.get("director_rung") == "blender" and mo.is_file():
                out.append(("clip", mo, v["id"])); continue
            p = picture_of(job, v)
            if not p and v.get("stock") and str(v["stock"]).lower().endswith((".jpg", ".jpeg", ".png")) and v.get("stock_src") != "source":
                p = job / v["stock"]
            if p and Path(p).is_file():
                out.append(("picture", Path(p), v["id"]))
    return out


FOOTAGE_RUNGS = ("stock", "stock_exchange", "koda", "archive", "open_fill", "web_stock", "dvids")


def _conveyor_files(job):
    """{beat id: (rung, path)} of clips the conveyor locked (build/conveyor/state.json)."""
    try:
        import json
        st = json.loads((Path(job) / "build" / "conveyor" / "state.json").read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        return {}
    return {k: (str(r.get("rung") or ""), Path(job) / str(r.get("file"))) for k, r in st.items()
            if isinstance(r, dict) and r.get("file") and str(r.get("file")).lower().endswith(".mp4")}


def _moving_footage(job, v, conv):
    """A licence-free stock / Koda clip already locked for this slot (never someone else's source video). -> Path or None."""
    rung, p = conv.get(v.get("id"), ("", None))
    if p is not None and rung in FOOTAGE_RUNGS and p.is_file(): return p
    s = str(v.get("stock") or "")
    if s.lower().endswith(".mp4") and v.get("stock_src") not in ("source", None, "") and (Path(job) / s).is_file():
        return Path(job) / s
    return None


def shots(job, plan, cfg, W, H, log):
    """-> [(Path to a moving clip, seconds)] for the cold open (may be empty: then there is none)."""
    if not cfg.get("cold_open", True): return []
    # 2026-12-10 (owner: "long silent in the hook part. hook is very blah ... some pizazz and some music"): 16 s / 4 shots -> 7 s /
    # 5 fast cuts (~1.4 s), each cut on a whoosh/impact (music.hits), the title as big moving text over it
    total = float(cfg.get("cold_open_secs", 7)); n = max(2, int(cfg.get("cold_open_shots", 5)))
    each = total / n
    cands = _candidates(Path(job), plan)
    pics = [c for c in cands if c[0] == "picture"]; clips = [c for c in cands if c[0] == "clip"]
    foot = [c for c in cands if c[0] == "footage"]
    pick = (pics[:max(2, n - 1)] + clips)[:n] if pics else clips[:n]   # mostly real pictures in 3D, a STAGE scene for rhythm
    if len(pick) < n and foot:   # Tariq 2026-12-20: a stock-first job has few stills - its licensed moving footage fills the open
        pick = (pick + foot)[:n]
    if len(pick) < 2:
        log("COLD OPEN MISSING: not enough pictures, 3D scenes or stock clips for one; the video starts with its title "
            "(flagged by the hook gate)"); return []
    from . import stage_rung
    d = Path(job) / "build" / "cold_open"; d.mkdir(parents=True, exist_ok=True)
    rnd = random.Random(Path(job).name)
    out = []
    for k, (kind, p, bid) in enumerate(pick):
        if kind in ("clip", "footage"):
            if media.dur(p) >= each * 0.6: out.append((p, each, "STOCK" if kind == "footage" else "GENERATED"))
            continue
        mv = MOVES[(k + rnd.randrange(4)) % len(MOVES)]
        if cfg.get("plate_stills", False):
            clip = stage_rung.render_plate(cfg, p, d / f"{bid}_{mv}.mp4", W, H, each + 0.6, mv, log, f"cold_{bid}", deep=True)
        else:   # owner 2026-12-08: a still gets the factory's rigid move, never a depth mesh
            clip = _rigid(p, d / f"{bid}_{mv}_rigid.mp4", W, H, each + 0.6, k)
        if clip: out.append((Path(clip), each))
    if len(out) < 2:
        log("COLD OPEN MISSING: its shots did not render; the video starts with its title (flagged by the hook gate)"); return []
    log(f"Cold open: {len(out)} shot(s), {sum(x[1] for x in out):.0f}s, music only (" +
        ", ".join(Path(x[0]).stem for x in out) + ")")
    return out


RIGID = ("dolly", "pan-lr", "crane-down", "pull", "pan-rl", "push")


def _rigid(p, out, W, H, secs, k):
    """The Flow factory's rigid move on a still (whole picture, no depth). -> out or None."""
    try:
        import cv2
        from . import camera_moves
        if Path(out).is_file() and Path(out).stat().st_size > 10000: return out
        img = cv2.imread(str(p))
        if img is None: return None
        return camera_moves.render_path(img, [(RIGID[k % len(RIGID)], secs)], Path(out), size=(W, H), rigid=True)
    except Exception:
        return None


def silence(out, secs):
    """A silent narration track for the cold open (the music comes up in silence)."""
    media.ff("-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", f"{secs:.3f}", out)
    return out
