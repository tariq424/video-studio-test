"""Phase A3 (handoff 2026-12-19): a plain slot (a clip, a still or an animated still) is spliced with FFmpeg alone.
Only the new frames are made, only their captions are burned, and the swap itself stays the existing keyframe copy
(edit._splice). Remotion is kept for drawn/composited pieces (layers, graphics, insets, user overlays).

The congressman job's s0_2 apply took 484 s through Remotion; this path aims at about a minute for a 22.6 s beat.
Every step is bounded (media.ff timeout); any failure -> the caller falls back to Remotion and logs why."""
import subprocess, time
from pathlib import Path
from . import media

PLAIN = ("image", "video")
STEP_TIMEOUT = 240      # seconds per FFmpeg step; a whole plain splice is a handful of steps
HEAD = 11               # the 0.35 s seam dissolve (Teaser.tsx SeamIn), in frames at 30 fps


def plain_reason(bgs):
    """-> (True, why) when every background of the slot is a plain clip or still; else (False, what needs Remotion)."""
    if not bgs: return False, "no backgrounds"
    for g in bgs:
        t = g.get("type")
        if t not in PLAIN: return False, f"{t} is drawn/composited"
        if g.get("layers") or g.get("inset") or g.get("g"): return False, "layered/inset background"
    kinds = sorted({g["type"] for g in bgs})
    return True, "plain " + "+".join("still" if k == "image" else "clip" for k in kinds)


def _dims(p):
    o = subprocess.run([media._bin("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                        "-of", "csv=p=0", str(p)], capture_output=True, text=True, timeout=60).stdout.strip()
    w, h = (int(x) for x in o.split(",")[:2])
    return w, h


def _piece(src, kind, n, w, h, fps, out, enc, rate=1.0):
    """One background -> exactly n frames at w x h. A still gets the gentle push-in the renderer gives a still."""
    if kind == "image":
        media.ff("-loop", 1, "-i", src, "-vf",
                 f"scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,crop={w * 2}:{h * 2},"
                 f"zoompan=z='1+0.06*on/{max(1, n)}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={w}x{h}:fps={fps},setsar=1,scale=out_range=tv,format=yuv420p",
                 "-frames:v", n, "-an", *enc, out, timeout=STEP_TIMEOUT)
    else:
        sp = f"setpts=PTS/{rate}," if rate and abs(rate - 1.0) > 1e-3 else ""
        media.ff("-i", src, "-an", "-vf",
                 f"{sp}fps={fps},scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,"
                 f"tpad=stop_mode=clone:stop_duration=600,scale=out_range=tv,format=yuv420p", "-frames:v", n, *enc, out, timeout=STEP_TIMEOUT)


def caption_events(tz, t0, t1, max_words=6):
    """Caption groups for words spoken in [t0, t1) (absolute seconds), times relative to t0. Beat words are [word, t, ...]
    with t relative to the beat's start."""
    ws = []
    for b in tz.get("beats", []):
        st = float(b.get("start", 0))
        for w in b.get("words", []) or []:
            if len(w) > 1:
                t = st + float(w[1])
                if t0 <= t < t1: ws.append((str(w[0]), t - t0))
    caps, cur = [], []
    for i, (wd, t) in enumerate(ws):
        cur.append((wd, t))
        end_here = len(cur) >= max_words or wd.endswith((".", "?", "!")) or i == len(ws) - 1
        if end_here:
            nxt = ws[i + 1][1] if i + 1 < len(ws) else (t1 - t0)
            caps.append({"start": cur[0][1], "end": max(cur[-1][1] + 0.3, min(nxt, cur[-1][1] + 1.5)),
                         "words": [x[0] for x in cur], "key": -1})
            cur = []
    return caps


def frame_rgb(p, idx, size=(160, 90)):
    """Frame idx of p as a small RGB array (decoded, so a packet-copied frame and its source compare equal)."""
    import numpy as np
    raw = subprocess.run([media._bin("ffmpeg"), "-v", "error", "-nostdin", "-i", str(p), "-vf",
                          f"select=eq(n\\,{int(idx)}),scale={size[0]}:{size[1]}", "-frames:v", "1", "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True, timeout=120).stdout
    if len(raw) != size[0] * size[1] * 3: return None
    return np.frombuffer(raw, dtype=np.uint8).reshape(size[1], size[0], 3).astype(np.int16)


def verify_frames(outp, seg, a, n, fps, tol=4.0):
    """Start / middle / end frames of the spliced range in the final video must be the new segment's frames
    (mean abs difference under tol of 255). -> (ok, detail)"""
    import numpy as np
    bad = []
    for i in (0, n // 2, max(0, n - 1)):
        x, y = frame_rgb(outp, a + i), frame_rgb(seg, i)
        if x is None or y is None or float(np.abs(x - y).mean()) > tol: bad.append(a + i)
    return (not bad), ("start/middle/end match the new segment" if not bad else f"frames {', '.join(map(str, bad))} differ from the new segment")


def build_segment(*, tz, bgs_abs, pub, outp, a, e0, e, fps, enc, seg_kf, ed, log, head=True):
    """Frames [a, e) for the splice: the slot's backgrounds over [a, e0) made by FFmpeg with their captions burned, the seam
    dissolve in from frame a-1, and the next shot's dissolve over [e0, e) faded from our last frame into the clean next shot.
    bgs_abs: [(abs_start_s, bg)] in order. -> Path of a segment with exactly e - a frames, keyframes at seg_kf."""
    t0 = time.time(); ed = Path(ed); ed.mkdir(parents=True, exist_ok=True)
    w, h = _dims(outp); n_slot = e0 - a; n = e - a
    if n_slot <= 0: raise RuntimeError("empty slot")
    # 1) backgrounds -> one clip of n_slot frames
    parts, starts = [], [max(a, int(round(s * fps))) for s, _ in bgs_abs] + [e0]
    for i, (_, g) in enumerate(bgs_abs):
        k = max(0, starts[i + 1] - starts[i])
        if not k: continue
        src = Path(pub) / g["src"] if not Path(g["src"]).is_absolute() else Path(g["src"])
        if not src.exists(): raise RuntimeError(f"media missing: {src}")
        p = ed / f"ffs_p{i}.mp4"; _piece(src, g["type"], k, w, h, fps, p, enc, float(g.get("rate", 1.0) or 1.0)); parts.append(p)
    body = ed / "ffs_body.mp4"
    if len(parts) == 1: parts[0].replace(body)
    else:
        lst = ed / "ffs_parts.txt"; lst.write_text("".join(f"file '{p.resolve().as_posix()}'\n" for p in parts), encoding="utf-8")
        media.ff("-f", "concat", "-safe", 0, "-i", lst, "-an", *enc, "-frames:v", n_slot, body, timeout=STEP_TIMEOUT)
    log(f"  ffmpeg: backgrounds {n_slot} frames in {time.time() - t0:.0f}s")
    # 2) only this slot's captions
    from . import captions as C
    caps = caption_events(tz, a / fps, e0 / fps)
    capd = body
    if caps:
        ass = ed / "ffs_caps.ass"; C.write_ass(caps, ass)
        capd = ed / "ffs_caps.mp4"
        media.ff("-i", body.name, "-vf", f"ass={ass.name}", "-an", *enc, "-frames:v", n_slot, capd.name, timeout=STEP_TIMEOUT, cwd=str(ed))
        log(f"  ffmpeg: {len(caps)} caption line(s) burned for this slot only")
    # 3) seam dissolve in from the frame before the slot
    lead = capd
    if head and a > 0 and n_slot > HEAD:
        lead = ed / "ffs_head.mp4"
        media.ff("-ss", f"{(a - 1) / fps:.6f}", "-i", outp, "-i", capd, "-filter_complex",
                 f"[0:v]trim=end_frame=1,setpts=PTS-STARTPTS,scale={w}:{h},setsar=1,format=yuv420p,loop=loop={HEAD - 1}:size=1,setpts=N/{fps}/TB[o];"
                 f"[1:v]setsar=1,format=yuv420p,split[n1][n2];[n1]trim=end_frame={HEAD},setpts=PTS-STARTPTS[nh];"
                 f"[n2]trim=start_frame={HEAD},setpts=PTS-STARTPTS[nr];"
                 f"[o][nh]blend=all_expr='A*(1-N/{HEAD})+B*(N/{HEAD})'[bh];[bh][nr]concat=n=2:v=1:a=0[v]",
                 "-map", "[v]", "-an", *enc, "-frames:v", n_slot, lead, timeout=STEP_TIMEOUT)
    # 4) the next shot's dissolve: our last frame fades into the clean next shot, then the old frames as they are
    seg = ed / "ffs_seg.mp4"
    if e > e0:
        tail_n = e - e0; fade = min(HEAD, tail_n)
        media.ff("-i", lead, "-ss", f"{(e0 + fade) / fps:.6f}", "-i", outp, "-filter_complex",
                 f"[0:v]setsar=1,format=yuv420p,split[l][l2];"
                 f"[l2]trim=start_frame={n_slot - 1},setpts=PTS-STARTPTS,loop=loop={fade - 1}:size=1,setpts=N/{fps}/TB[hold];"
                 f"[1:v]scale={w}:{h},setsar=1,format=yuv420p,split[x1][x2];"
                 f"[x1]trim=end_frame={max(1, tail_n - fade)},setpts=PTS-STARTPTS[nx];"
                 f"[x2]trim=end_frame=1,setpts=PTS-STARTPTS,loop=loop={fade - 1}:size=1,setpts=N/{fps}/TB[nx0];"
                 f"[hold][nx0]blend=all_expr='A*(1-N/{fade})+B*(N/{fade})'[fd];"
                 f"[l][fd][nx]concat=n=3:v=1:a=0[v]",
                 "-map", "[v]", "-an", *enc, "-frames:v", n, "-force_key_frames", seg_kf, "-forced-idr", 1, "-color_range", "tv", seg, timeout=STEP_TIMEOUT)
    else:
        media.ff("-i", lead, "-an", *enc, "-frames:v", n, "-force_key_frames", seg_kf, "-forced-idr", 1, "-color_range", "tv", seg, timeout=STEP_TIMEOUT)
    for p in [*parts, body, ed / "ffs_caps.mp4", ed / "ffs_head.mp4"]:
        if Path(p) != seg: Path(p).unlink(missing_ok=True)
    log(f"  ffmpeg: segment {n} frames ready in {time.time() - t0:.0f}s")
    return seg
