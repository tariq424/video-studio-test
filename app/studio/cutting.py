"""Shot cutting (owner, 2026-11-29: "when you show still renditions you are mostly zooming or panning very very slowly ... show shots
from different angles, like overhead shot, dolly shot, zoom in, zoom out, pan etc."). One pass over a finished Teaser timeline,
for explainers and Shorts alike:

  - a generated / sourced STILL on screen longer than ~1.5 sub-shots is cut into sub-shots (explainer ~4 s, Short ~2.5 s). Each
    sub-shot is its own background, so camera_moves gives each a different designed move (wide, push, low angle, pan, pull,
    crane, dolly, hero, tilt, close, overhead spin) and they meet with HARD cuts (the Flow factory's rule: one slow move over
    12 s reads as "a zoomed image drifting"; cuts are what make the shots visible);
  - a CLIP plays at real speed, never slowed and never frozen. A slot longer than a sub-shot is cut between the clip and
    punch-in "angles" of it (a closer crop on a different part of the frame, from another point in the clip);
  - your own footage, source excerpts, slides/charts, credited photos and graphics are left exactly as they were.
Off with shot_cuts: false."""
import math

PUNCH = [None, {"s": 1.32, "x": 0.30, "y": 0.42}, {"s": 1.26, "x": 0.70, "y": 0.45}, {"s": 1.42, "x": 0.50, "y": 0.36}]
STARTS = [0.0, 0.55, 0.2, 0.85]


def _own(bg):
    tag = str(bg.get("tag") or "").upper()
    return bool(bg.get("user") or bg.get("seq") or bg.get("insert") or bg.get("framed") or "YOUR FOOTAGE" in tag or "SOURCE" in tag
                or "FILE" == tag or bg.get("textbg") or bg.get("inset"))


def still_ok(bg):
    if bg.get("type") != "image" or _own(bg): return False
    if bg.get("fit") == "still": return False                      # a slide / chart stays readable
    if bg.get("fit") == "frame" and bg.get("credit"): return False  # a credited photo is shown whole
    if bg.get("fit") == "portal": return False                     # someone else's picture in its framed window
    return bool(bg.get("src"))


# designed renders: a chart, a STAGE / Blender scene, motion graphics, Unreal, HyperFrames, three.js. Their framing IS the
# design; a punch-in crops into it (owner 2026-11-30: the PBS 4.8 GW chart played as a blown-up "4.8")
DESIGNED = ("BLENDER", "STAGE", "UNREAL", "MOTION", "HYPERFRAMES", "THREEJS", "STUDIO3D", "PHYSICS", "CHART", "GRAPHIC", "ATLAS", "CARD")


def designed(bg):
    tag = str(bg.get("tag") or "").upper()
    return any(k in tag for k in DESIGNED)


def clip_ok(bg):
    # a quote (quotes.py) plays whole with its own sound: never cut, sped or re-started
    return bg.get("type") == "video" and not _own(bg) and not designed(bg) and not bg.get("quote") and bool(bg.get("src"))


HOLD_MAX = 0.75    # 2026-12-10 (G4): no clip's last frame is held longer than this
SLOW_MAX = 1.15    # a rung's own render may be slowed this much to fill its slot


def last_frame_maker(pub):
    """-> fn(src) that writes a clip's last frame as img/tail_<stem>.jpg under pub (cached) and returns its relative path."""
    from pathlib import Path
    from . import media
    pub = Path(pub)
    def go(src):
        out = pub / "img" / f"tail_{Path(src).stem}.jpg"
        if not (out.is_file() and out.stat().st_size > 1000):
            out.parent.mkdir(parents=True, exist_ok=True)
            media.ff("-sseof", "-0.2", "-i", pub / src, "-frames:v", 1, "-q:v", 2, out, timeout=60)
        return f"img/{out.name}" if out.is_file() and out.stat().st_size > 1000 else None
    return go


def cuts_maker(pub):
    """-> fn(src) = the clip's own hard shot changes (s), cached in a .cuts.json beside it."""
    import json
    from pathlib import Path
    from . import source_visuals
    pub = Path(pub)
    def go(src):
        p = pub / src; side = p.with_suffix(".cuts.json")
        try: return json.loads(side.read_text(encoding="utf-8"))
        except (OSError, ValueError): pass
        cuts = source_visuals.shot_cuts(p) if p.is_file() else []
        try: side.write_text(json.dumps(cuts), encoding="utf-8")
        except OSError: pass
        return cuts
    return go


def _segments(cuts, d):
    """[(start, end)] of the clip's own shots."""
    edges = [0.0] + [c for c in sorted(cuts or []) if 0.05 < c < d - 0.05] + [d]
    return [(a, b) for a, b in zip(edges, edges[1:]) if b - a > 0.05]


def _inside(segs, length, k, lo=0.0):
    """A start (s) for a piece of `length` that lies inside one of the clip's own shots (the k-th that fits, cycling), or None."""
    fit = [(a, b) for a, b in segs if b - max(a, lo) >= length + 0.15]
    if not fit: return None
    a, b = fit[k % len(fit)]; a = max(a, lo)
    return round(a + (b - a - length - 0.15) * STARTS[(k // len(fit)) % len(STARTS)] + 0.04, 2)


def faces_maker(pub):
    """-> fn(src) = face boxes (fractions) seen in a few frames of the clip (cached per run)."""
    from pathlib import Path
    from . import reframe
    pub = Path(pub); memo = {}
    def go(src):
        if src not in memo:
            try: memo[src] = [f for fr in reframe._frames(pub / src, k=3, width=480) if fr is not None for f in reframe.faces(fr, min_frac=0.04)]
            except Exception: memo[src] = []
        return memo[src]
    return go


def keeps_faces(p, boxes):
    """True when a punch-in window {s, x, y} keeps every face whole (owner 2026-12-10: "the faces were being cut off when
    zoom ... only body or hand showed")."""
    if not p or not boxes: return True
    s = float(p.get("s") or 1.0); w = 1.0 / s
    x0, y0 = (1 - w) * float(p.get("x", 0.5)), (1 - w) * float(p.get("y", 0.5))
    return all(b[0] >= x0 and b[2] <= x0 + w and b[1] - (b[3] - b[1]) * 0.4 >= y0 and b[3] <= y0 + w for b in boxes)


def split(data, sub_secs, clip_len, log=print, last_frame=None, clip_cuts=None, faces=None):
    """Cut the timeline's shots in place. clip_len(src) -> the clip's length in seconds (0 if unknown). last_frame(src) -> a
    still of the clip's last frame (path relative to the timeline) or None. clip_cuts(src) -> the clip's own shot changes (s):
    2026-12-10 (G2, owner: "glitchy transitional jumps"): a piece of footage lies inside ONE of the clip's own shots when one is
    long enough, so the source's edit never jumps in the middle of our shot. -> number of cuts added."""
    added = 0
    for b in data.get("beats", []):
        bgs = b.get("bgs") or []
        if not bgs: continue
        out = []
        for i, bg in enumerate(bgs):
            a = float(bg.get("from", 0))
            e = float(bgs[i + 1].get("from", b["dur"])) if i + 1 < len(bgs) else float(b["dur"])
            dur = max(0.1, e - a)
            if (clip_cuts and bg.get("type") == "video" and "SOURCE" in str(bg.get("tag") or "").upper() and bg.get("src")
                    and not any(bg.get(k) for k in ("user", "seq", "insert", "framed", "inset", "quote", "loop"))):
                # G2: the source's own edit inside our shot read as a glitch (Nvidia 0:30, 1:51, 8:16 ...): the piece moves
                # inside one source shot when one is long enough, else it is split AT the source's edit, which then gets our
                # seam transition (a "cut" bg) instead of a hard jump mid-shot
                try: cs = sorted(clip_cuts(bg["src"]) or [])
                except Exception: cs = []
                st0 = float(bg.get("start") or 0); rt = float(bg.get("rate") or 1.0)
                inner = [c for c in cs if st0 + 0.3 < c < st0 + dur * rt - 0.3]
                if inner:
                    d = float(clip_len(bg["src"]) or 0)
                    s2 = _inside(_segments(cs, d), dur * rt, 0) if d > 0 else None
                    if s2 is not None:
                        out.append(dict(bg, start=s2)); continue
                    nb = dict(bg); out.append(nb)
                    for c in inner:
                        out.append(dict(bg, **{"from": round(a + (c - st0) / rt, 3), "start": round(c + 0.04, 2), "cut": True}))
                    added += len(inner); continue
            if still_ok(bg) and dur > sub_secs * 1.5:
                n = max(2, round(dur / sub_secs))
                for k in range(n):
                    nb = dict(bg, **{"from": round(a + dur * k / n, 3)})
                    nb.pop("cam", None)
                    if k: nb["cut"] = True
                    out.append(nb)
                added += n - 1
                continue
            # 2026-12-10 owner, Joe Kent explainer 1:03 ("is the double exposure intentional? ... definite judder"): an 8 s motion
            # graphic in a 13.4 s slot was replayed from 1.86 s and 0.68 s, each replay dissolving in over the clip still playing
            # - the same animation twice at once ("ATTACK ATTACK"), jumping back. Only footage (a tagged clip: source, stock,
            # archive, Flow/Veo...) is re-cut into angles; a rung's own render (untagged: motion, STAGE) plays once and holds.
            if clip_ok(bg) and not bg.get("tag"):   # a rung's own render: real speed, once, its last frame held
                d = float(clip_len(bg["src"]) or 0)
                nb = dict(bg); nb["rate"] = 1.0
                left = d - float(bg.get("start") or 0)
                if d > 0 and left < dur + 0.15:
                    gap = dur - left
                    # 2026-12-10 (G4, owner: "pauses of more than a second ... as if the video froze"): a 3-4 s held last frame
                    # became (a) a slower play, at most 1.15x, or (b) the render once, then its last frame as a still with
                    # its own camera move for the rest of the slot
                    if gap > HOLD_MAX and left * SLOW_MAX >= dur - HOLD_MAX:
                        nb["rate"] = round(max(1 / SLOW_MAX, left / dur), 3); gap = dur - left / nb["rate"]
                    if gap > HOLD_MAX and last_frame and left > 0.5:
                        still = None
                        try: still = last_frame(bg["src"])
                        except Exception: still = None
                        if still:
                            nb["freezeAt"] = round(max(0.1, left - 0.12), 2)
                            out.append(nb)
                            out.append({"type": "image", "src": still, "from": round(a + left - 0.12, 3), "cut": True,
                                        "tail_of": bg["src"]})
                            added += 1; continue
                    nb["freezeAt"] = round(max(0.1, left / float(nb.get("rate") or 1.0) - 0.12), 2)
                elif d > 0: nb.pop("freezeAt", None)
                out.append(nb); continue
            if clip_ok(bg):
                d = float(clip_len(bg["src"]) or 0)
                nb = dict(bg); nb.pop("freezeAt", None); nb["rate"] = 1.0   # real speed, never frozen
                if d <= 0:
                    out.append(dict(bg)); continue
                segs = None
                if clip_cuts and bg.get("tag"):
                    try: segs = _segments(clip_cuts(bg["src"]), d)
                    except Exception: segs = None
                    if segs and len(segs) < 2: segs = None   # one shot: nothing to snap to
                n = max(1, math.ceil(dur / max(0.5, min(d, sub_secs * 1.25))))
                if n == 1:
                    if segs:
                        st = _inside(segs, dur, 0, float(bg.get("start") or 0))
                        if st is not None: nb["start"] = st
                    out.append(nb); continue
                sub = dur / n
                for k in range(n):
                    sb = dict(nb, **{"from": round(a + sub * k, 3)})
                    room = max(0.0, d - sub - 0.15)
                    st = round(room * STARTS[k % len(STARTS)], 2) + float(bg.get("start", 0) or 0) * (k == 0)
                    if segs:
                        s2 = _inside(segs, sub, k)
                        if s2 is not None: st = s2
                    if st > 0: sb["start"] = st
                    else: sb.pop("start", None)
                    p = None if bg.get("fit") in ("frame", "portal") else PUNCH[k % len(PUNCH)]   # a landscape clip shown whole: cut, no crop
                    if p and faces:
                        try: fb = faces(bg["src"])
                        except Exception: fb = []
                        if not keeps_faces(p, fb): p = None   # a face would be cut: this angle shows the clip whole
                    if p: sb["punch"] = p
                    if k: sb["cut"] = True
                    if sub > d - 0.05: sb["freezeAt"] = max(0.1, round(d - (sb.get("start") or 0) - 0.12, 2))   # a very short clip
                    out.append(sb)
                added += n - 1
                continue
            out.append(bg)
        b["bgs"] = out
    if added: log(f"Shot cuts: {added} extra cut(s) - stills get a new camera move per sub-shot, clips play at real speed with punch-in angles")
    return added


def face_punches(data, root, log=print):
    """Owner 2026-12-04: repeated podcast clips (a Zoom grid) get "a different angle": every other shot from someone else's
    footage (a SOURCE clip) is a close-up punch-in on one person, cycling through the faces the clip shows, that face's tile
    centred in the frame. A clip with one face (already a close-up) or none is left whole. -> punch-ins added."""
    from pathlib import Path
    from . import reframe
    cache, k, added = {}, 0, 0
    for b in data.get("beats", []):
        for bg in b.get("bgs") or []:
            if bg.get("type") != "video" or not str(bg.get("tag") or "").startswith("SOURCE") or bg.get("punch") or bg.get("fit") in ("frame", "portal"):
                continue
            k += 1
            if k % 2: continue   # every other source shot stays whole
            src = bg.get("src")
            if src not in cache:
                try:
                    fr = reframe._frames(Path(root) / src, k=1, width=960)
                    cache[src] = reframe.faces(fr[0], min_frac=0.04) if fr else []
                except Exception:
                    cache[src] = []
            fs = cache[src]
            if len(fs) < 2: continue
            x0, y0, x1, y1 = fs[(k // 2) % len(fs)]
            cx, cy, fh = (x0 + x1) / 2, (y0 + y1) / 2 + 0.05, max(0.02, y1 - y0)   # a little headroom above the face
            s = min(3.0, max(1.6, 0.32 / fh))
            # Remotion scales about transform-origin; this origin puts (cx, cy) at the frame's centre after the zoom
            ox, oy = (2 * cx * s - 1) / (2 * (s - 1)), (2 * cy * s - 1) / (2 * (s - 1))
            bg["punch"] = {"s": round(float(s), 2), "x": round(float(min(1.0, max(0.0, ox))), 3), "y": round(float(min(1.0, max(0.0, oy))), 3)}
            added += 1
    if added: log(f"Source clips: {added} close-up punch-in(s) on one speaker of a group shot")
    return added
