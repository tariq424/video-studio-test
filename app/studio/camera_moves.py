"""Framed camera moves for stills (owner, 2026-11-16: "I like the way we pan, zoom, do overhead and dolly shots ... implement the same
technique on the Video Studio project"; spec: F:/videos/google-flow-videos/visitor_production/VIDEO_STUDIO_CAMERA_SPEC.md).

Instead of moving a still with CSS inside Remotion (which upscales the 1080p frame, so every % of zoom softens it and the moves
had to stay tiny), each still shot is pre-rendered here to an MP4:
  - the still is upscaled ONCE with Lanczos so the full window is 2x the output size,
  - every frame is ONE rigid affine resample of that master (zoom / pan / rotate the whole picture; no depth warp, so faces,
    limbs and straight lines never bend or tear), no sharpening (it makes fine texture shimmer),
  - the move follows a cosine ease-in-out aimed at a focus point (the subject's centre when the parallax cut-out found one).
Remotion then plays the MP4 untouched, and consecutive framed shots join with a 0.47 s dissolve (Background.tsx, "framed").

Only generated / sourced stills get this: the user's own files, clips, charts and slides (fit "still"), credited photos shown whole,
maps, graphics and captions are left exactly as they were. `camera_moves: "legacy"` in the config turns it all off.
Self-contained: nothing here depends on the Flow factory (F:/code/video-flow)."""
import hashlib
import json
import math
import os
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

FPS = 30
XF = 14                      # dissolve frames (0.47 s at 30 fps)
TAIL = 0.5                   # seconds a framed shot keeps playing under the next one (>= the dissolve)
DEFAULT_FOCUS = (0.5, 0.45)
VERSION = 8                  # 8 (2026-12-10): YuNet faces + tall-picture headroom; 6 (2026-12-10): drift easing, no dead stops; 5 (2026-12-04): no depth mesh on faces, zoom capped by resolution; 4: sub-shots are Atlas plates; bump to invalidate cached renders when the maths changes (3: depth parallax, continuous paths)

# (start width, end width) of the window as a fraction of the full frame; path type. Owner-approved values (spec 2.2).
MOVES = {
    "wide":      (1.00, 0.80, "zoom"),     # establishing: whole picture, clear ease in
    "push":      (1.00, 0.52, "zoom"),     # strong push in to the subject
    "close":     (0.58, 0.40, "zoom"),     # tight on the subject, still moving
    "pull":      (0.45, 1.00, "zoom"),     # start tight on the subject, reveal the scene
    "pan-lr":    (0.60, 0.60, "pan"),      # sweep across the picture
    "pan-rl":    (0.60, 0.60, "pan"),
    "tilt-down": (0.62, 0.55, "tilt"),     # from the top of the frame down onto the subject
    "dolly":     (1.00, 0.58, "dolly"),    # push in with a sideways drift
    "hold":      (0.44, 0.34, "zoom"),     # tight, slow creep (viewfinder POV); 2026-12-10: wider travel, never reads as frozen
    "spin":      (0.76, 0.50, "spin"),     # overhead drone: rotate while descending
    # owner 2026-11-29: the Flow factory's Blender shot list, as real perspective on the still (keystone), not flat zooms
    "low-angle": (0.70, 0.64, "low"),      # camera low, pitched up: the top recedes, a slow rise toward the subject
    "crane-down": (0.70, 0.66, "crane"),   # vertical move from the top of the picture to the bottom
    "hero":      (0.74, 0.52, "hero"),     # low three-quarter hero: keystone + slight roll, pushing in
    # owner 2026-12-01: "what about other shots like overhead shot, dolly shot, crane shot" - shots that MOVE THROUGH the picture:
    # the depth map makes near things travel faster than far ones (parallax), so these read as a camera in the scene
    "orbit-l":   (0.74, 0.64, "orbit"),    # arc round the subject to the left: foreground slides past, background holds
    "orbit-r":   (0.74, 0.64, "orbit"),
    "pedestal-up": (0.72, 0.62, "pedestal"),   # the camera rises straight up: the foreground drops away below
    "overhead":  (0.80, 0.56, "overhead"), # drone overhead: descending onto the subject with a slow turn and real depth
    # the subject is wider than the frame can hold (a 16:9 picture of a person in a 9:16 Short): the WHOLE picture over a blurred
    # copy of itself, a gentle push that never cuts into it (owner, 2026-11-17: a pan showed only his hands and tie)
    "whole":     (1.00, 0.94, "whole"),
}
# owner 2026-12-01: "you are mostly showing the same, zoom and pan then zoom and pan again". 16 moves, ordered so that shot size
# and direction change every time (wide -> close, left -> right, down -> up); 16 is coprime with the 3-beat share pattern, so
# every move comes round (15 was not: "close" always met a scene picture and was swapped out)
ROTATION = ["wide", "dolly", "orbit-r", "close", "crane-down", "pull", "low-angle", "orbit-l", "push", "pedestal-up", "hero",
            "pan-lr", "overhead", "tilt-down", "pan-rl", "spin"]
# how far the camera itself travels through the scene during a move (start, end), as parallax: X across, Y up, Z forward.
# Near things move more than far ones; the subject's own depth stays put (the shot is aimed at it).
TRAVEL = {"zoom-in": ((0, 0, 0), (0, 0, 0.45)), "zoom-out": ((0, 0, 0.45), (0, 0, 0)), "pan": ((-0.5, 0, 0), (0.5, 0, 0)),
          "tilt": ((0, 0.6, 0), (0, -0.2, 0)), "dolly": ((0.35, 0, 0), (-0.35, 0, 1.0)), "crane": ((0, 0.45, 0), (0, -0.45, 0.2)),
          "low": ((0, -0.5, 0), (0, 0, 0.3)), "hero": ((0.6, -0.4, 0), (0, 0, 0.8)), "orbit": ((1.0, 0, 0.1), (-1.0, 0, 0.25)),
          "pedestal": ((0, -0.45, 0), (0, 0.45, 0.1)), "overhead": ((0, 0.4, 0), (0, 0, 1.0)), "spin": ((0, 0, 0), (0, 0, 0.6)),
          "whole": ((0, 0, 0), (0, 0, 0))}
PAR_XY = 0.045               # at full travel, the nearest things shift this fraction of the window more than the subject
PAR_Z = 0.10                 # and grow this much more on a push
MAX_TRAVEL = 0.07            # window-widths a second: the fastest a move's framing may travel across the picture
# owner, 2026-11-17: "don't zoom so much that the subject is cropped ... zoom closer only for a close-up, and centred". The tight end
# of every move is at least the subject's box plus this margin, centred on it; without a known subject a move zooms at most to
# NO_SUBJECT_MIN of the frame (about 1.4x), centred.
MARGIN = 1.18
NO_SUBJECT_MIN = 0.72
REPEAT_MOVES = ("orbit-l", "dolly", "crane-down", "orbit-r", "pedestal-up", "hero", "low-angle", "overhead")   # a picture shown again
SUBJECT_MOVES = ("close", "hold")          # a clear subject / face: stay on it
SCENE_MOVES = ("wide", "pull", "spin")     # no single subject (landscape, crowd)


def mode(cfg):
    """owner 2026-12-03: static or real 3D; warped paper is banned (the CPU depth parallax is off everywhere). "static" (default): stills are shown as they are, no pre-rendered move. "atlas" (or the old "framed"): each
    still shot gets a real Atlas 3D move; a shot Atlas can't render stays static."""
    m = str((cfg or {}).get("camera_moves", "atlas")).lower()
    return "framed" if m in ("atlas", "framed") else "legacy"


def ease(p):
    return 0.5 - 0.5 * math.cos(math.pi * p)


def drift(p):
    """owner-approved plan 2026-12-10 (G3): a pure cosine ease stops the camera dead at the end of every move - a two-move
    shot froze for 1-1.8 s mid-shot and at its end (Nvidia explainer, 9 freezes). 70 % constant speed + 30 % ease: the
    camera slows into a move change but never stops."""
    return 0.7 * p + 0.3 * ease(p)


# ------------------------------------------------------------------ geometry
def need(box, img_w, img_h, W, H):
    """The window width (fraction of the full frame) that shows the whole subject box with a margin, in master pixels."""
    if not box: return None
    bw, bh = (box[2] - box[0]) * img_w, (box[3] - box[1]) * img_h
    return max(bw * MARGIN, bh * MARGIN * W / H) / (2 * W)


def windows(move, n, img_w, img_h, W, H, focus=None, box=None, energy=1.0):
    """Per-frame (x0, y0, ww, angle) in master-image pixels for a move over n frames. The master is the still scaled so the
    largest window of the output's aspect that fits it is exactly 2W x 2H; an image wider/taller than the frame keeps its extra
    width/height (a pan then sweeps across the whole picture). box = the subject (x0, y0, x1, y1, fractions of the picture): the
    tight end of the move never cuts into it and is centred on it."""
    w0, w1, kind = MOVES.get(move, MOVES["push"])
    e = max(1.0, float(energy or 1.0))
    if e > 1 and kind not in ("pan", "whole") and w0 != w1:
        # owner 2026-12-10 ("just slow pan zoom"): the tight end goes further in (the subject floor below still protects faces)
        lo, hi = min(w0, w1), max(w0, w1); lo = max(0.3, lo - (hi - lo) * (e - 1) * 0.6)
        w0, w1 = (hi, lo) if w0 > w1 else (lo, hi)
    if e > 1 and kind == "pan": w0 = w1 = max(0.45, w0 / e ** 0.35)   # a tighter window sweeps further across the picture
    fx, fy = focus or DEFAULT_FOCUS
    if not box and not focus and img_h * W > img_w * H * 1.05:
        fy = 0.35   # 2026-12-10: a picture taller than the frame with no face found: heads are near the top, never centre-crop them
    if box: fx, fy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    if kind == "whole": fx, fy, box = 0.5, 0.5, None   # (the picture was already fitted whole on a blurred canvas)
    MW, MH = 2 * W, 2 * H                         # the full-frame window in master pixels
    if kind == "pan" and img_w >= MW * 1.25:      # a wide picture in a tall frame: sweep it all at full height
        w0 = w1 = 0.9
    nd = need(box, img_w, img_h, W, H)
    floor = min(1.0, nd) if nd is not None else NO_SUBJECT_MIN / e ** 0.5
    if kind != "pan":
        lo, hi = min(w0, w1), max(w0, w1)
        lo2 = max(lo, floor)
        if hi < lo2 * 1.06:                       # the floor ate the move: keep some movement
            hi = min(1.0, lo2 * (1.25 if lo2 < 0.8 else 1.08)) if lo2 < 1.0 else 1.0
        hi = max(hi, lo2)
        w0, w1 = (lo2, hi) if w0 < w1 else (hi, lo2)
    elif nd is not None:
        w0 = w1 = max(w0, min(floor, 0.9))
    # 2026-12-10 (Nvidia s5_11, two people filling a square picture): the subject floor ate the whole zoom and the "push" stood
    # perfectly still for its shot. A move with no zoom left travels across the picture's spare height (or width) instead.
    slide = kind not in ("pan", "whole", "spin", "overhead") and abs(w1 - w0) < 0.03
    out = []
    for i in range(n):
        p = drift(i / max(1, n - 1))   # 2026-12-10: never a dead stop (G3)
        w = w0 + (w1 - w0) * p
        ww, wh = MW * w, MH * w
        if kind == "pan":
            a, b = (0.0, 1.0) if move == "pan-lr" else (1.0, 0.0)
            lo_x, hi_x = 0.0, img_w - ww
            if box and nd is not None and nd * MW <= ww:   # the subject fits: sweep only as far as keeps all of it in frame
                lo_x, hi_x = max(lo_x, box[2] * img_w - ww), min(hi_x, box[0] * img_w)
                if lo_x > hi_x: lo_x = hi_x = min(max(fx * img_w - ww / 2, 0.0), img_w - ww)
            x0 = lo_x + (a + (b - a) * p) * (hi_x - lo_x)
            cy = fy * img_h
            y0 = cy - wh / 2
        else:
            if kind == "tilt":
                cx = fx * img_w
                fyp = fy * img_h
                top = wh / 2 if not box else max(wh / 2, box[3] * img_h - wh / 2)   # start as high as keeps the subject whole
                cy = top + p * (fyp - top) if fyp > top else top
            elif kind == "crane":
                cx = fx * img_w
                top, bot = wh / 2, img_h - wh / 2
                if box:   # never cut into the subject: travel only as far as keeps all of it in frame
                    top, bot = max(top, box[3] * img_h - wh / 2), min(bot, box[1] * img_h + wh / 2)
                    if top > bot: top = bot = fy * img_h
                cy = top + p * (bot - top)
            elif kind == "low":
                cx, cy = fx * img_w, fy * img_h + (1 - p) * 0.12 * e * wh
                if box: cy = min(cy, box[1] * img_h + wh / 2)   # the rise never starts below the subject's top
            elif kind == "dolly":
                cx, cy = fx * img_w + (0.5 - p) * 0.08 * e * MW * (0.5 if box else 1.0), fy * img_h
            elif kind == "orbit":                 # the frame drifts against the arc, so the subject stays centred
                sgn = 1 if move == "orbit-l" else -1
                cx, cy = fx * img_w + sgn * (0.5 - p) * 0.06 * e * MW, fy * img_h
            elif kind == "pedestal":              # rising: the framing climbs from below the subject onto it
                cx, cy = fx * img_w, fy * img_h + (1 - p) * 0.10 * e * wh
                if box: cy = min(cy, box[1] * img_h + wh / 2)
            elif kind == "overhead":
                cx, cy = fx * img_w, fy * img_h
            else:
                cx, cy = fx * img_w, fy * img_h
            if kind in ("spin", "overhead"):      # keep a margin so the rotated corners stay inside the picture
                bw, bh = min(ww * 1.4, img_w), min(wh * 1.4, img_h)   # 1.4: room for the corners at <= 11.7 deg
                bx = min(max(cx - bw / 2, 0.0), img_w - bw)
                by = min(max(cy - bh / 2, 0.0), img_h - bh)
                x0, y0 = bx + (bw - ww) / 2, by + (bh - wh) / 2
            else:
                x0, y0 = cx - ww / 2, cy - wh / 2
        if slide:
            spare_y, spare_x = img_h - wh, img_w - ww
            q = p if sum(map(ord, move)) % 2 else 1 - p
            if spare_y > 0.04 * img_h:
                hi_y = min(spare_y, box[1] * img_h) if box else spare_y
                if hi_y < 0.04 * img_h: hi_y = min(spare_y, 0.08 * img_h)
                y0 = q * hi_y
            elif spare_x > 0.04 * img_w:
                x0 = q * spare_x
        x0 = min(max(x0, 0.0), max(0.0, img_w - ww))   # the frame never shifts for the perspective (it would crop the subject):
        y0 = min(max(y0, 0.0), max(0.0, img_h - wh))
        if box and kind != "whole":   # 2026-12-10 (Nvidia s5_11): heads are never cut - the window's top stays above the faces
            bt, bb = box[1] * img_h, box[3] * img_h
            if y0 > bt: y0 = bt
            elif wh >= bb - bt and y0 + wh < bb: y0 = min(bb - wh, max(0.0, img_h - wh))
        ang = min(e, 1.3) * (-9.0 * p if kind == "spin" else (-2.5 + 1.5 * p if kind == "hero" else (6.0 - 10.0 * p if kind == "overhead" else 0.0)))
        out.append((x0, y0, ww, ang))
    return out


def keystone(move, p):
    """Perspective of a pitched-up camera (fraction of the window width the top edge reaches out on each side), at progress p."""
    kind = MOVES.get(move, MOVES["push"])[2]
    if kind == "low": return 0.14 - 0.09 * p
    if kind == "hero": return 0.10 - 0.07 * p
    return 0.0


def master_size(iw, ih, W, H):
    """The master's size for a picture iw x ih (see _master)."""
    sc = (2 * W / iw) if iw / ih <= W / H else (2 * H / ih)
    return max(2 * W, int(round(iw * sc))), max(2 * H, int(round(ih * sc)))


def _master(img, W, H):
    """Scale (Lanczos, once) so the largest output-aspect window that fits the picture becomes 2W x 2H."""
    import cv2
    ih, iw = img.shape[:2]
    # the largest window of aspect W/H inside iw x ih: limited by width when the picture is narrower than the frame's aspect
    sc = (2 * W / iw) if iw / ih <= W / H else (2 * H / ih)
    nw, nh = master_size(iw, ih, W, H)
    interp = cv2.INTER_LANCZOS4 if sc > 1 else cv2.INTER_AREA
    return cv2.resize(img, (nw, nh), interpolation=interp)


def _whole_canvas(img, W, H):
    """A 2W x 2H master holding the WHOLE picture (fitted to 94% of the width or height, so the gentle push of "whole" never cuts
    into it) over a blurred, darkened, enlarged copy of itself."""
    import cv2
    CW, CH = 2 * W, 2 * H
    ih, iw = img.shape[:2]
    r = max(CW / iw, CH / ih)
    bg = cv2.resize(img, (int(iw * r + 1), int(ih * r + 1)), interpolation=cv2.INTER_AREA if r < 1 else cv2.INTER_LINEAR)
    y0, x0 = (bg.shape[0] - CH) // 2, (bg.shape[1] - CW) // 2
    bg = bg[y0:y0 + CH, x0:x0 + CW]
    small = cv2.resize(bg, (CW // 16, CH // 16), interpolation=cv2.INTER_AREA)
    bg = cv2.resize(cv2.GaussianBlur(small, (0, 0), 3), (CW, CH), interpolation=cv2.INTER_LINEAR)
    bg = (bg.astype(np.float32) * 0.55).astype(np.uint8)
    f = min(CW * 0.94 / iw, CH * 0.94 / ih)
    fw, fh = int(iw * f), int(ih * f)
    fg = cv2.resize(img, (fw, fh), interpolation=cv2.INTER_LANCZOS4 if f > 1 else cv2.INTER_AREA)
    ox, oy = (CW - fw) // 2, (CH - fh) // 2
    bg[oy:oy + fh, ox:ox + fw] = fg
    return bg


def _ffmpeg():
    try:
        from . import media
        return media._bin("ffmpeg")
    except Exception:
        return "ffmpeg"


def travel(move):
    """(start, end) camera travel (x, y, z) through the scene for a move (see TRAVEL)."""
    w0, w1, kind = MOVES.get(move, MOVES["push"])
    if kind == "zoom": kind = "zoom-in" if w1 < w0 else "zoom-out"
    t0, t1 = TRAVEL.get(kind, TRAVEL["zoom-in"])
    if move in ("pan-rl", "orbit-r"): t0, t1 = tuple((-t0[0], t0[1], t0[2])), tuple((-t1[0], t1[1], t1[2]))
    return t0, t1


_DEPTH = {}
_DLOCK = threading.Lock()


def _depth_of(m, key):
    """The still's depth (Depth Anything V2 Small, CPU), soft, at the master's size; 1 = nearest. None when unavailable."""
    with _DLOCK:
        if key in _DEPTH: return _DEPTH[key]
    try:
        import cv2
        from PIL import Image
        from . import depth
        h, w = m.shape[:2]; k = 640 / max(h, w)
        small = cv2.resize(m, (int(w * k), int(h * k)), interpolation=cv2.INTER_AREA)
        d = depth.depth_map(Image.fromarray(cv2.cvtColor(small, cv2.COLOR_BGR2RGB)), lambda _m: None).astype(np.float32)
        d = cv2.resize(d, (w, h), interpolation=cv2.INTER_LINEAR)
        d = cv2.GaussianBlur(d, (0, 0), sigmaX=w * 0.012)   # soft: near and far separate, edges stretch instead of tearing
    except Exception:
        d = None
    with _DLOCK:
        if len(_DEPTH) > 12: _DEPTH.clear()
        _DEPTH[key] = d
    return d


def _state(move, which, mw, mh, W, H, focus, box, energy=1.0):
    """A move's start (which=0) or end (1) state: window (x0, y0, ww, angle), keystone, camera travel."""
    win = windows(move, 2, mw, mh, W, H, focus, box, energy)[which]
    t = travel(move)[which]
    return [win[0], win[1], win[2], win[3], keystone(move, float(which)), t[0], t[1], t[2]]


def render_path(still, segs, out_mp4, focus=None, size=(1920, 1080), fps=FPS, box=None, rigid=False, energy=None):
    """Render a still as ONE continuous camera path through several moves -> out_mp4. segs = [(move, seconds), ...].
    owner 2026-12-01 ("when you are rendering a picture from different angles there is a noticeable jerk"): the sub-shots of one
    picture used to be separate renders, so the camera jumped from the end of one move to the start of the next on the same
    image. Now each move starts exactly where the last one ended; the shot changes, the camera never teleports.
    Every frame is the window of the move (zoom / pan / roll / keystone) plus depth parallax: near things travel more than far
    ones as the camera moves through the scene (no depth -> the flat move, as before)."""
    import cv2
    W, H = size
    img = still if isinstance(still, np.ndarray) else cv2.imread(str(still), cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeError(f"cannot read {still}")
    whole = MOVES.get(segs[0][0], MOVES["push"])[2] == "whole"
    m = _whole_canvas(img, W, H) if whole else _master(img, W, H)
    mh, mw = m.shape[:2]
    # rigid (owner 2026-12-07, "borrow from the factory"): the Flow factory's Visitor look - the whole picture moves as one,
    # no depth warp, so nothing bends
    dep = None if whole or rigid else _depth_of(m, (img.shape, img.tobytes()[::4099]))
    if energy is None:   # owner 2026-12-10: rigid moves (the only ones on stills now) get the setting camera_energy
        energy = 1.0
        if rigid:
            try:
                from . import config
                energy = float(config.load().get("camera_energy", 1.0) or 1.0)
            except Exception: pass
    fx, fy = focus or DEFAULT_FOCUS
    if not box and not focus and img_h * W > img_w * H * 1.05:
        fy = 0.35   # 2026-12-10: a picture taller than the frame with no face found: heads are near the top, never centre-crop them
    if box: fx, fy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    if dep is not None:
        dfoc = float(dep[min(mh - 1, int(fy * mh)), min(mw - 1, int(fx * mw))])
        dep = (dep - dfoc).astype(np.float32)          # the subject's depth stays put
    # the frames: each move eased from the previous move's end state to its own end state
    states, prev = [], None
    for k, (move, secs) in enumerate(segs):
        n = max(2, int(round(secs * fps)))
        a = prev if prev is not None else _state(move, 0, mw, mh, W, H, focus, box, energy)
        z = _state(move, 1, mw, mh, W, H, focus, box, energy)
        # a camera never sweeps faster than MAX_TRAVEL window-widths a second (a crane across the whole picture in 4 s raced)
        lim = MAX_TRAVEL * max(1.0, energy) * secs * max(a[2], z[2])
        dx, dy = z[0] - a[0], z[1] - a[1]
        far = math.hypot(dx, dy)
        if far > lim: z = [a[0] + dx * lim / far, a[1] + dy * lim / far] + z[2:]
        for i in range(n):
            if prev is not None and i == 0: continue   # the joint frame belongs to the move before
            p = drift(i / (n - 1))
            states.append([a[j] + (z[j] - a[j]) * p for j in range(8)])
        prev = z
    out_mp4 = Path(out_mp4); out_mp4.parent.mkdir(parents=True, exist_ok=True)
    # each writer has its own temp file: two renders of the same path once shared "<h>.part.mp4" and interleaved into a
    # corrupt clip (2026-12-01, Steve Eisman job: 33 of 181 clips broke the compositor and the guard stopped the job)
    tmp = out_mp4.with_name(f"{out_mp4.stem}.{os.getpid()}.{threading.get_ident()}.part.mp4")
    ff = subprocess.Popen([_ffmpeg(), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(fps),
                           "-i", "-", "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "15", "-pix_fmt", "yuv420p",
                           "-g", str(fps), "-movflags", "+faststart", str(tmp)],
                          stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    gx, gy = np.meshgrid(np.arange(W, dtype=np.float32), np.arange(H, dtype=np.float32))
    G = np.stack([gx.ravel(), gy.ravel(), np.ones(W * H, np.float32)])
    err = b""
    try:
        for x0, y0, ww, ang, kk, tx, ty, tz in states:
            wh = ww * H / W
            kk = max(0.0, min(kk, x0 / ww, (mw - x0 - ww) / ww))
            if kk > 0.005:   # real perspective: a trapezoid of the picture (wider at the top) onto the frame
                src = np.float32([[x0 - kk * ww, y0], [x0 + ww + kk * ww, y0], [x0 + ww, y0 + wh], [x0, y0 + wh]])
                P = cv2.getPerspectiveTransform(src, np.float32([[0, 0], [W, 0], [W, H], [0, H]]))
            else:
                sc = W / ww
                P = np.float64([[sc, 0, -x0 * sc], [0, sc, -y0 * sc], [0, 0, 1]])
            if ang:
                P = np.vstack([cv2.getRotationMatrix2D((W / 2, H / 2), ang, 1.0), [0, 0, 1]]) @ P
            if dep is None or (abs(tx) + abs(ty) + abs(tz)) < 1e-3:
                frame = cv2.warpPerspective(m, P, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
            else:   # where each output pixel looks in the master, then nudged by its own depth
                Q = (np.linalg.inv(P).astype(np.float32) @ G)
                X = (Q[0] / Q[2]).reshape(H, W); Y = (Q[1] / Q[2]).reshape(H, W)
                d = cv2.remap(dep, X, Y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
                ccx, ccy = x0 + ww / 2, y0 + wh / 2
                grow = 1.0 / (1.0 + PAR_Z * tz * d)               # nearer than the subject: grows as the camera pushes in
                X = ccx + (X - ccx) * grow - PAR_XY * ww * tx * d  # the camera moves right: near things slide left
                Y = ccy + (Y - ccy) * grow + PAR_XY * wh * ty * d  # the camera rises: near things drop
                frame = cv2.remap(m, X, Y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
            ff.stdin.write(frame.tobytes())
    finally:
        try: ff.stdin.close()
        except Exception: pass
        err = ff.stderr.read() if ff.stderr else b""
        ff.wait()
    if ff.returncode != 0 or not tmp.exists():
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"framed render failed for {getattr(still, 'name', 'still')}: {err.decode(errors='replace')[-200:]}")
    bad = _undecodable(tmp)
    if bad:   # never publish a clip the compositor cannot read
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"framed render for {getattr(still, 'name', 'still')} does not decode: {bad[:200]}")
    os.replace(tmp, out_mp4)
    return out_mp4


def _undecodable(mp4):
    """-> the decoder's first complaint about this clip, or "" when every frame decodes."""
    try:
        r = subprocess.run([_ffmpeg(), "-v", "error", "-i", str(mp4), "-f", "null", "-"], capture_output=True, timeout=300,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return "decode check timed out"
    return (r.stderr.decode(errors="replace").strip().splitlines() or [""])[0] if (r.returncode or r.stderr.strip()) else ""


def render_framed(still, seconds, move, out_mp4, focus=None, size=(1920, 1080), fps=FPS, box=None):
    """Render a still as one framed camera move -> out_mp4 (H.264, no audio)."""
    return render_path(still, [(move, seconds)], out_mp4, focus=focus, size=size, fps=fps, box=box)


# ------------------------------------------------------------------ stills from timeline backgrounds
def eligible(bg):
    """A generated / sourced still that gets a framed move. Never: your own files, slides/charts (fit still), credited photos
    shown whole, clips, graphics."""
    if bg.get("user"): return False
    t = bg.get("type")
    if t == "layers": return bool(bg.get("layers"))
    if t == "image":
        fit = bg.get("fit")
        if fit == "still": return False
        if fit == "frame" and bg.get("credit"): return False
        return bool(bg.get("src"))
    return False


def _read_rgba(p):
    import cv2
    im = cv2.imread(str(p), cv2.IMREAD_UNCHANGED)
    if im is None: raise RuntimeError(f"cannot read {p}")
    if im.ndim == 2: im = cv2.cvtColor(im, cv2.COLOR_GRAY2BGR)
    return im


_IMG = (".jpg", ".jpeg", ".png", ".webp")


def _job_of(root):
    r = Path(root).resolve()
    for d in [r, *r.parents]:
        if (d / "state.json").exists(): return d
    return None


class _Index:
    """basename -> paths of the job's working files (not the render folders), to find the original still behind a parallax layer."""
    def __init__(self, job):
        self.by = {}
        if not job: return
        for dp, dn, fn in os.walk(job):
            dn[:] = [d for d in dn if d not in ("public", "framed", "output", "edit", "qc", "logs") and not d.endswith("_frames")]
            for f in fn:
                if f.lower().endswith(_IMG): self.by.setdefault(f.lower(), []).append(Path(dp) / f)


def _cover(img, W, H):
    import cv2
    ih, iw = img.shape[:2]; r = max(W / iw, H / ih)
    im = cv2.resize(img, (int(iw * r + 0.5), int(ih * r + 0.5)), interpolation=cv2.INTER_AREA if r < 1 else cv2.INTER_LANCZOS4)
    x0, y0 = (im.shape[1] - W) // 2, (im.shape[0] - H) // 2
    return im[y0:y0 + H, x0:x0 + W], (x0, y0, r)


def _original(l0, ref, mask, index):
    """The still a parallax layer was cut from: a picture next to the layer's working copy whose name starts with the same shot id
    (stills/s0_0.jpg for s0_0_px_L0.jpg, imagegen/b0_cloudflare.jpg for b0_px_L0.jpg), accepted only if it matches the layer's
    pixels where the subject is. -> (BGR image, (x0, y0, r) of its crop to the frame) or None."""
    import re
    import cv2
    m = re.match(r"^(.+?)(_px\d*|_r|_hold|_tail|_p\d+)?_L0\.\w+$", l0.name)
    if not m or index is None: return None
    base = m.group(1).lower()
    for src_l0 in index.by.get(l0.name.lower(), []):
        cands = sorted((p for p in src_l0.parent.iterdir() if p.suffix.lower() in _IMG and not re.search(r"_L\d+\.", p.name)
                        and "_src" not in p.name and (p.stem.lower() == base or p.stem.lower().startswith(base + "_"))),
                       key=lambda p: (p.stem.lower() != base, p.name))
        for c in cands:
            im = cv2.imread(str(c), cv2.IMREAD_COLOR)
            if im is None: continue
            crop, geo = _cover(im, ref.shape[1], ref.shape[0])
            sel = mask if mask is not None and mask.mean() > 0.01 else np.ones(ref.shape[:2], bool)
            diff = float(np.abs(crop.astype(np.int16) - ref.astype(np.int16))[sel].mean())
            if diff < 14: return im, geo
    return None


def _box_of(mask):
    """The subject's box (x0, y0, x1, y1 as fractions) from a cut-out mask, ignoring stray specks (1st-99th percentile)."""
    ys, xs = np.nonzero(mask)
    if xs.size < 50: return None
    h, w = mask.shape
    return (float(np.percentile(xs, 1)) / w, float(np.percentile(ys, 1)) / h,
            float(np.percentile(xs, 99)) / w, float(np.percentile(ys, 99)) / h)


_FACES = [None]


def _yunet(small):
    """Faces [(x, y, w, h), ...] in `small` by YuNet, [] when it sees none, None when the model can't run."""
    import cv2
    try:
        model = Path(__file__).resolve().parents[2] / "models" / "face_detection_yunet_2023mar.onnx"
        if not model.is_file(): return None
        h, w = small.shape[:2]
        det = cv2.FaceDetectorYN.create(str(model), "", (w, h), 0.6, 0.3, 50)
        _, fs = det.detect(small)
        return [] if fs is None else [tuple(float(v) for v in r[:4]) for r in fs if r[2] >= 0.03 * min(w, h)]
    except Exception:
        return None


def faces_box(img):
    """Head-and-shoulders box around the faces in a picture (fractions), or None - for stills without a cut-out."""
    import cv2
    try:
        if _FACES[0] is None:
            # 2026-12-10: OpenCV 5 ships no cascades under cv2.data - this silently found no face, so camera moves cut
            # heads off (Nvidia s5_11). reframe._cascade loads the bundled copy.
            from . import reframe
            _FACES[0] = reframe._cascade()
        if not _FACES[0]: return None
        h, w = img.shape[:2]; sc = 640 / max(h, w)
        small = cv2.resize(img, (int(w * sc), int(h * sc)))
        g = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        # 2026-12-10 (owner, Nvidia 6:00 "head cutoff"): Haar missed a speaker with an open mouth and a turned head, so the
        # close-up cut his head off. YuNet (already used by shots.py) finds it at 0.91; Haar is only the fallback.
        fs = _yunet(small)
        if not fs:   # YuNet unavailable or saw nothing: Haar may still find one
            m = max(24, int(min(g.shape) * 0.06))
            fs = _FACES[0].detectMultiScale(g, 1.1, 6, minSize=(m, m))
    except Exception:
        return None
    if len(fs) == 0: return None
    gh, gw = g.shape
    x0 = min(x - 0.8 * fw for x, y, fw, fh in fs); x1 = max(x + 1.8 * fw for x, y, fw, fh in fs)
    y0 = min(y - 0.5 * fh for x, y, fw, fh in fs); y1 = max(y + 2.6 * fh for x, y, fw, fh in fs)
    return (max(0.0, x0 / gw), max(0.0, y0 / gh), min(1.0, x1 / gw), min(1.0, y1 / gh))


def picture(bg, root, index=None):
    """-> (BGR image, focus (x, y) or None, subject share or None, subject box or None) for an eligible background, or None when
    the true picture can't be had (a rembg cut-out whose original is gone: putting its layers back together leaves a halo, so that
    shot keeps its old look)."""
    import cv2
    root = Path(root)
    if bg.get("type") == "image":
        im = _read_rgba(root / bg["src"])
        im = im[..., :3] if im.shape[2] == 4 else im
        box = faces_box(im)
        return im, (((box[0] + box[2]) / 2, (box[1] + box[3]) / 2) if box else None), None, box
    lays = [_read_rgba(root / rel) for rel in bg["layers"]]
    l0 = lays[0][..., :3] if lays[0].shape[2] == 4 else lays[0]
    top = lays[-1] if len(lays) > 1 and lays[-1].ndim == 3 and lays[-1].shape[2] == 4 else None
    focus = share = mask = strict = box = None; full = None
    if top is not None:
        if top.shape[:2] != l0.shape[:2]: top = cv2.resize(top, (l0.shape[1], l0.shape[0]))
        a = top[..., 3].astype(np.float32) / 255.0
        mask = a > 0.5; strict = a > 0.95; share = float(mask.mean())
        if 0.01 < share < 0.8:
            ys, xs = np.nonzero(mask)
            focus = (float(np.median(xs)) / mask.shape[1], float(np.median(ys)) / mask.shape[0])
            box = _box_of(mask)
        if len(lays) == 2:
            under = top[..., :3][a == 0]
            if under.size and float(under.mean()) > 2: full = top[..., :3]     # the cut-out keeps the whole picture under its alpha
        else:
            full = l0; share = None                                            # depth slices over the full picture
    else:
        full = l0
    ref = full if full is not None else top[..., :3]
    orig = _original(root / bg["layers"][0], ref, strict if full is None else None, index)
    if orig is not None:
        im, (x0, y0, r) = orig
        X = lambda v: (v * l0.shape[1] + x0) / (im.shape[1] * r)
        Y = lambda v: (v * l0.shape[0] + y0) / (im.shape[0] * r)
        if focus: focus = (X(focus[0]), Y(focus[1]))
        if box: box = (max(0.0, X(box[0])), max(0.0, Y(box[1])), min(1.0, X(box[2])), min(1.0, Y(box[3])))
        out = im
    elif full is not None:
        out = full
    else:
        return None
    if box is None:
        box = faces_box(out)
        if box: focus = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
    if focus: focus = (min(max(focus[0], 0.15), 0.85), min(max(focus[1], 0.2), 0.75))
    return out, focus, share, box


# What the narration says over a shot picks its framing (owner, 2026-11-16: "add narration-driven shot choice"). First match wins;
# each cue lists its moves in preference order, so a cue repeated on the next shot still varies (close -> hold, pull -> wide).
CUES = [
    ("overhead", ["spin", "pull"], r"\b(aerial|overhead|from above|above the|bird'?s[- ]eye|drone|from the air|from the sky|top[- ]down|"
                                   r"satellite|from up high|high above)\b"),
    ("close", ["close", "hold"], r"\b(face|faces|eyes?|close[- ]?up|up close|closer look|look closely|detail|details|logo|badge|emblem|"
                                 r"grille|button|buttons|screen|hands?|tiny|small|inside the|stitch\w*|texture)\b"),
    ("tilt", ["tilt-down", "push"], r"\b(tall|taller|tallest|tower|towers|skyscraper\w*|height|rises?|rising|soar\w*|from the top|"
                                    r"top to bottom|looms?|towering)\b"),
    ("pan", ["pan-lr", "pan-rl"], r"\b(across|along|row of|rows of|line of|lined up|side by side|stretch(es|ed)?|one after another|"
                                  r"fleet|convoy|lineup|line-up)\b"),
    ("wide", ["pull", "wide"], r"\b(whole|entire|landscape|city|cities|horizon|panorama\w*|crowds?|everywhere|vast|huge|massive|"
                               r"skyline|the scene|all around|surround\w*)\b"),
    ("dolly", ["dolly", "push"], r"\b(approach\w*|towards?|heads? (in|into|for)|closer|moving in|step inside|enter\w*|drives? up)\b"),
]


def cue(text):
    """-> (cue name, moves in preference order) for the words spoken over a shot, or None."""
    import re
    t = (text or "").lower()
    for name, moves, rx in CUES:
        if re.search(rx, t): return name, moves
    return None


def shot_words(beat, bg, dur):
    """The narration spoken while this background is on screen (word times are relative to the beat)."""
    a = float(bg.get("from", 0)); e = a + dur
    return " ".join(str(w[0]) for w in beat.get("words", []) if len(w) > 2 and a - 0.2 <= float(w[1]) < e)


def choose(k, prev, t, last_spin, share, avoid=(), said=None, need=None):
    """The k-th framed shot's move: what the narration asks for (said = cue moves) when it can, else the rotation adapted to the
    picture; never the same move twice in a row; one spin a minute (30 s when the narration asks for an aerial view)."""
    if need is not None and need > 1.0:
        return "whole"   # no window of the frame's shape holds the whole subject: show the whole picture (even twice running)
    order = ROTATION[k % len(ROTATION):] + ROTATION[:k % len(ROTATION)]
    def ok(m, gap=60):
        if m == prev or m in avoid: return False
        if need is not None and need > 0.8 and m in SUBJECT_MOVES: return False   # a big subject: a close-up would crop it
        if m == "spin" and t - last_spin < gap: return False
        return True
    for m in said or ():
        if ok(m, 30): return m
    first = order[0]
    if share is not None and share >= 0.12 and first in ("wide", "spin"):
        on = ["push", "close", "dolly", "hold"]                            # a clear subject: on it (varied)
        order = on[k % 4:] + on[:k % 4] + order
    elif share is None and first in SUBJECT_MOVES:
        order = list(SCENE_MOVES) + order                                  # a scene: show it
    return next((m for m in order if ok(m)), "push" if prev != "push" else "dolly")


def _shots(data):
    """Backgrounds in the Teaser's drawing order with their start and length (Teaser.tsx)."""
    out = []
    for b in data["beats"]:
        bgs = b.get("bgs", [])
        for i, bg in enumerate(bgs):
            end = bgs[i + 1]["from"] if i + 1 < len(bgs) else b["dur"]
            out.append((b, bg, b["start"] + bg.get("from", 0), max(0.1, end - bg.get("from", 0))))
    return out


def framed_copy(data, root, cfg, log=print, stop=lambda: False, roots=None):
    """The Teaser timeline as Remotion should render it: a copy in which every eligible still is replaced by its framed-move MP4
    (written to <root>/framed/, cached by picture + move + length + focus + size) and consecutive framed shots dissolve.
    The timeline itself is never rewritten: only each still's chosen move is remembered on it ("cam"), so re-renders and beat
    edits keep the same moves. roots = {beat id: dir} for beats whose media paths are relative to another folder (editor preview).
    Legacy mode: a plain copy."""
    out = json.loads(json.dumps(data))
    if mode(cfg) == "legacy":
        return out
    W, H = int(data.get("w") or 1080), int(data.get("h") or 1920)
    root = Path(root); roots = roots or {}
    shots, oshots = _shots(data), _shots(out)
    index = _Index(_job_of(root))
    jobs, k, prev, last_spin = [], 0, None, -1e9
    # owner 2026-12-06: "If a Short has to show the same picture twice, it must use a different camera move (orbit, dolly,
    # crane) so it doesn't look like a duplicate" - the moves each picture has had; a picture shown again (not the next angle
    # of the same shot) gets one it has not had, travelling moves first
    seen = {}
    originals = {}     # id(new framed shot) -> the shot it replaced, for a render that fails
    drop = []          # sub-shots folded into the path of the picture before them
    last = None        # (beat id, picture src, the job, the output bg) of the last framed still
    for idx, ((b, bg, start, dur), (ob, obg, _, _)) in enumerate(zip(shots, oshots)):
        if stop(): raise RuntimeError("cancelled")
        if not eligible(bg):
            continue
        broot = Path(roots.get(b["id"], root))
        try:
            got = picture(bg, broot, index)
        except Exception as e:
            got = None; log(f"  camera move: {b['id']} still unreadable ({str(e)[:80]}); kept as it was")
        if got is None:
            continue
        img, focus, share, box = got
        mw, mh = master_size(img.shape[1], img.shape[0], W, H)
        nd = need(box, mw, mh, W, H)
        move = bg.get("cam")
        again = bool(seen.get(bg.get("src"))) and not (bg.get("cut") and last and last[0] == b["id"] and last[1] == bg.get("src"))
        had = seen.get(bg.get("src"), set()) if again else set()
        if move not in MOVES or move == prev or move in had:
            nxt = shots[idx + 1][1] if idx + 1 < len(shots) else None
            c = cue(shot_words(b, bg, dur))
            said = [m for m in REPEAT_MOVES if m not in had] if again and (nd is None or nd <= 0.8) else (c[1] if c else None)
            move = choose(k, prev, start, last_spin, share, ((nxt or {}).get("cam"),) + tuple(had), said, need=nd)
            bg["cam"] = move
        seen.setdefault(bg.get("src"), set()).add(move)
        if move in ("spin", "overhead"): last_spin = start
        if bg.get("cut") and last and last[0] == b["id"] and last[1] == bg.get("src") and cfg.get("camera_paths", True):
            # the next angle on the same picture: the camera carries on from where it is (one render, no jump)
            j = last[2]; j[1].append([move, round(dur, 3)]); drop.append((ob, obg))
            last[3]["moves"].append(move)
            prev = move; k += 1
            continue
        nb = {"type": "video", "src": "", "framed": True, "move": move, "moves": [move], "rate": 1.0, "from": bg.get("from", 0)}
        for x in ("slot", "inset", "tag", "cut"):
            if x in bg: nb[x] = bg[x]
        ob["bgs"][_at(ob["bgs"], obg)] = nb
        originals[id(nb)] = json.loads(json.dumps(bg))
        job = [img, [[move, round(dur, 3)]], None, broot, focus, box, nb]
        jobs.append(job); last = (b["id"], bg.get("src"), job, nb)
        prev = move; k += 1
    for ob, obg in drop: ob["bgs"].pop(_at(ob["bgs"], obg))
    for j in jobs:   # name each render by its picture + whole path, now that every path is complete
        j[1][-1][1] = round(j[1][-1][1] + TAIL, 3)
        h = hashlib.sha1(j[0].tobytes()[::97] + json.dumps([VERSION, j[1], j[4], j[5], W, H]).encode()).hexdigest()[:16]
        j[6]["src"] = f"framed/{h}.mp4"; j[2] = j[3] / j[6]["src"]
    jobs = [(j[0], j[1], j[2], j[4], j[5]) for j in jobs]
    # one render per output file: the same picture with the same path is used in several slots (253 renders for 176 clips),
    # and two workers writing one file at once corrupted it
    todo, mine, known_bad = [], set(), 0
    for j in jobs:
        if j[2] in mine or (j[2].exists() and j[2].stat().st_size > 1000): continue
        if _failed(j[2]).exists():   # owner 2026-12-04: a shot Atlas could not render stays static; it is not retried on every
            known_bad += 1; continue  # beat edit (two such shots cost ~245 s per edit on the Katt video)
        mine.add(j[2]); todo.append(j)
    if known_bad: log(f"Camera moves: {known_bad} shot(s) that could not be rendered before stay static")
    if todo:
        n = max(1, min(int(cfg.get("camera_moves_workers", 0) or 0) or max(2, (os.cpu_count() or 4) // 4), 8, len(todo)))
        if cfg.get("atlas_subshots", True): n = min(n, 3)   # each Atlas shot is a headless Chrome on the GPU
        log(f"Camera moves: rendering {len(todo)} framed still shot(s) at {W}x{H}, {n} at a time ({len(set(j[2] for j in jobs)) - len(todo)} cached)")
        errs, lock = [], threading.Lock()
        atlas = cfg.get("atlas_subshots", True) and cfg.get("plate_stills", False)   # owner 2026-12-08: rigid only
        def one(j):
            if stop(): return
            # owner 2026-12-02: "no flat parallax" - each sub-shot is the picture on a plane in 3D under an Atlas camera move;
            # the CPU depth-warp path is the fallback when Atlas can't render
            if atlas and j[1][0][0] != "whole" and _atlas_shot(cfg, j, W, H): return
            if not cfg.get("plate_stills", False):   # owner 2026-12-08: the factory's rigid move (whole picture, no depth warp)
                try: render_path(j[0], j[1], j[2], focus=j[3], size=(W, H), box=j[4], rigid=True)
                except Exception as e:
                    with lock: errs.append(str(e)[:160])
                return
            if not cfg.get("cpu_parallax", False):   # owner 2026-12-03: no CPU warp; the shot stays a static still
                with lock: errs.append("Atlas could not render it; shown static")
                _mark_failed(j[2], "Atlas could not render it")
                return
            try: render_path(j[0], j[1], j[2], focus=j[3], size=(W, H), box=j[4])
            except Exception as e:
                with lock: errs.append(str(e)[:160])
        with ThreadPoolExecutor(n) as ex: list(ex.map(one, todo))
        if stop(): raise RuntimeError("cancelled")
        if errs: log(f"  camera moves: {len(errs)} shot(s) failed ({errs[0]}); those keep the old motion")
    elif jobs:
        log(f"Camera moves: {len(jobs)} framed still shot(s), all cached")
    # a shot whose render failed goes back to ITS OWN old look. 2026-12-03 (Lex Fridman job): this loop paired the original
    # shots with the output's by position, but the output had already lost the sub-shots folded into a camera path, so with 28
    # failed renders it restored the wrong originals: two shots ran backwards in time, a headline card got a negative length
    # and the final render died on the same frame three times. Each new shot now remembers its own original.
    for ob in out.get("beats", []):
        for i, obg in enumerate(ob.get("bgs", [])):
            orig = originals.get(id(obg))
            if orig is not None and obg.get("framed") and not (Path(roots.get(ob.get("id"), root)) / obg["src"]).exists():
                ob["bgs"][i] = orig
    before = None
    for _, obg, _, _ in _shots(out):
        if obg.get("framed") and before is not None and before.get("framed") and not obg.get("cut"): obg["xf"] = True
        before = obg
    if cfg.get("reframe", True):   # wide clips aimed at their subject in a tall frame; speaker insets that show a face (reframe.py)
        from . import reframe
        try: reframe.apply(out, root, roots, log)
        except Exception as e: log(f"  reframe skipped ({str(e)[:120]})")
    return out


def _failed(target):
    return Path(target).with_name(Path(target).stem + ".failed")


def _mark_failed(target, why):
    """Remember that this exact shot (picture + path + size: the file name is its hash) could not be rendered."""
    try:
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        _failed(target).write_text(json.dumps({"why": why, "t": time.time()}), encoding="utf-8")
    except OSError:
        pass


def _at(lst, item):
    """The index of this very object in lst (list.index compares by value, and two shots can be equal)."""
    return next(i for i, x in enumerate(lst) if x is item)


# owner 2026-12-04: "repeated visuals ... from a different angle, close up, overhead, dolly": six real 3D moves on the depth mesh
ATLAS_MOVE = {"dolly": "dolly", "wide": "pull", "close": "close", "push": "dolly", "pull": "pull", "hold": "close", "zoom-in": "dolly",
              "zoom-out": "pull", "pan-lr": "pan", "pan-rl": "pan", "tilt-down": "crane", "crane-down": "crane", "pedestal-up": "crane",
              "low-angle": "crane", "overhead": "crane", "orbit-l": "orbit", "orbit-r": "orbit", "spin": "orbit", "hero": "orbit"}


def _atlas_shot(cfg, j, W, H):
    """One sub-shot as an Atlas plate: (img, path, out, focus, box). -> True when rendered."""
    import cv2
    from . import stage_rung
    out = Path(j[2]); out.parent.mkdir(parents=True, exist_ok=True)
    secs = sum(float(d) for _, d in j[1])
    still = out.with_suffix(".src.jpg")
    try:
        cv2.imwrite(str(still), j[0], [cv2.IMWRITE_JPEG_QUALITY, 93])
        clip = stage_rung.render_plate(cfg, still, out, W, H, max(1.0, secs), ATLAS_MOVE.get(j[1][0][0]), lambda m: None, slot=out.stem,
                                       deep=cfg.get("depth_moves", True))
        return bool(clip) and out.exists() and out.stat().st_size > 1000
    except Exception:
        return False
    finally:
        still.unlink(missing_ok=True)


def render_props(pub, cfg, log=print, stop=lambda: False):
    """Before a full Remotion render: write <pub>/teaser_render.json (the framed copy) and remember the moves in teaser.json.
    -> the props file to pass to Remotion."""
    pub = Path(pub); tl = pub / "teaser.json"
    data = json.loads(tl.read_text(encoding="utf-8"))
    before = json.dumps(data, sort_keys=True)
    out = framed_copy(data, pub, cfg, log, stop)
    if json.dumps(data, sort_keys=True) != before:
        tl.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    pf = pub / "teaser_render.json"
    pf.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return pf


def first_framed_at(props, fps=FPS):
    """Frames at which a framed shot starts in a render-props timeline (an edit next to one must re-render it: its dissolve shows
    the shot before it)."""
    return {max(1, math.floor((b["start"] + bg.get("from", 0)) * fps + 0.5)) if b["start"] + bg.get("from", 0) > 0 else 0
            for b, bg, _, _ in _shots(props) if bg.get("framed")}
