"""FFmpeg-first assembly of the explainer (owner 2026-12-10: "use FFmpeg ... ffmpeg for assembly"; plan items 16-20, G1, G6).

The Nvidia explainer spent ~100 min in Remotion, which drew every frame in Chrome although most of the video is a plain clip.
Now:
  - the timeline is split into DRAWN stretches (a graphic, an icon, a framed/portal window, a side credit, an inset, a still
    shown as a slide) and PLAIN stretches (full-frame clips and camera-move renders only);
  - drawn stretches render in Remotion as before (parallel pieces, kept by signature), with captions switched off;
  - plain stretches are cut by FFmpeg: each shot fitted to the frame at its rate / start / hold, the shot changes made with
    the same transition family the timeline names (dissolve, zoom, whip, slide, flash -> xfade);
  - one join, the narration laid under it, and the karaoke captions burned by FFmpeg (.ass) over the whole video, so the
    captions look the same in both kinds of stretch;
  - fallbacks both ways: a plain piece FFmpeg fails is rendered by Remotion; a drawn piece Remotion fails is cut by FFmpeg
    (its plain pictures, without the drawing). The job never dies at assembly.
"""
import json, math, subprocess, time
from pathlib import Path

from . import media

FPS = 30
W, H = 1920, 1080
SEAM_S = 0.9          # Teaser.tsx SEAM_DISSOLVE_S
OVERLAP_S = 1.0       # Teaser.tsx OVERLAP_S: a shot plays on under the next one
MARGIN_S = 1.0        # a drawing's entrance / exit around its stretch
MIN_PLAIN_S = 4.0
PLAIN_MAX_S = 45.0    # one FFmpeg cut covers at most this much (they run side by side)     # a plain stretch shorter than this stays in Remotion (a Remotion piece start costs ~3-5 s)
SEAM_STYLES = ["zoom", "whip", "rotate", "flash", "slide", "dissolve"]
# 2026-12-11 (job 20261211_021013): FFmpeg's zoomin / slide / fadewhite seams jump far harder than Teaser.tsx's (frame
# differences up to 63 against Remotion's 6) and read as 31 flashes; every seam is a soft dissolve, as Remotion draws it.
XFADE = {'dissolve': 'fade', 'zoom': 'fade', 'rotate': 'fade', 'whip': 'fade', 'slide': 'fade', 'flash': 'fade'}


# ---------------------------------------------------------------- the timeline
def shots(data):
    """[{bi, i, k, bg, start, dur}] in drawing order (Teaser.tsx)."""
    out, k = [], 0
    for bi, b in enumerate(data.get("beats") or []):
        bgs = b.get("bgs") or []
        for i, bg in enumerate(bgs):
            end = bgs[i + 1]["from"] if i + 1 < len(bgs) else b["dur"]
            out.append({"bi": bi, "i": i, "k": k, "bg": bg, "start": float(b["start"]) + float(bg.get("from") or 0),
                        "dur": max(0.04, float(end) - float(bg.get("from") or 0))})
            k += 1
    return out


def seam_style(bi, i, k, varied):
    """Teaser.tsx seamStyle."""
    if not varied: return "dissolve"
    if i == 0: return SEAM_STYLES[(bi - 1 + len(SEAM_STYLES)) % (len(SEAM_STYLES) - 1)]
    return "zoom" if k % 4 == 3 else "dissolve"


def drawn_bg(bg):
    """True when Remotion must draw this shot (anything beyond a full-frame clip)."""
    if bg.get("type") != "video" or not bg.get("src"): return True
    # a still's camera move pre-rendered to an MP4 (legal_gate framed / camera_moves) keeps the still's fit="still", but
    # Background.tsx draws fit="still" only for images - the MP4 plays full frame, so FFmpeg cuts it. 2026-12-13 (job
    # 20261212_222706): 22 such shots (243 s) dragged 626 s of the explainer into Remotion - 1 h 41 min of a 4 h 36 min run.
    return any(bg.get(x) for x in ("inset", "framed", "quote", "loop", "credit", "user"))


def drawn_ranges(data, total):
    """[(a, b)] seconds Remotion must draw, padded and merged. A timeline the FFmpeg route flattened (ffroute.flatten, Remotion
    off - the default since 2027-01-02) has none: FFmpeg cuts every frame."""
    if data.get("_ff"): return []
    rs = []
    for b in data.get("beats") or []:
        st = float(b["start"])
        gs = b.get("graphics") or []
        for n, g in enumerate(gs):
            nxt = gs[n + 1]["at"] if n + 1 < len(gs) else b["dur"]
            d = (nxt - g["at"]) if (g.get("g") or {}).get("kind") == "cta" else min(nxt - g["at"], 4.6)
            rs.append((st + g["at"], st + g["at"] + d))
        # icons (emoji pop-ins) and side credits are drawn by FFmpeg too (overlay PNGs)
    for s in shots(data):
        if drawn_bg(s["bg"]): rs.append((s["start"], s["start"] + s["dur"] + OVERLAP_S))
    rs = sorted((max(0.0, a - MARGIN_S), min(total, b + MARGIN_S)) for a, b in rs)
    out = []
    for a, b in rs:
        if out and a <= out[-1][1] + MIN_PLAIN_S: out[-1] = (out[-1][0], max(out[-1][1], b))
        else: out.append((a, b))
    return out


def pieces(data, total):
    """[(first frame, last frame, "drawn" | "plain")] covering the video. A drawn piece starts at a shot start (Remotion draws
    the seam into it) and ends just after a later seam has finished, so every plain piece starts on a settled picture and
    contains only seams between plain shots."""
    nf = int(round(total * FPS)); starts = sorted({int(round(s["start"] * FPS)) for s in shots(data)} | {0})
    def down(f): return max([x for x in starts if x <= f] or [0])
    def up_settled(f):
        nx = [x for x in starts if x >= f]
        return min(nf, (nx[0] if nx else nf) + int(OVERLAP_S * FPS) + 1) if nx else nf
    marks = []
    for a, b in drawn_ranges(data, total):
        fa, fb = down(int(a * FPS)), up_settled(int(math.ceil(b * FPS)))
        if marks and fa <= marks[-1][1] + int(MIN_PLAIN_S * FPS): marks[-1] = (marks[-1][0], max(marks[-1][1], fb))
        else: marks.append((fa, fb))
    out, cur = [], 0
    for fa, fb in marks:
        if fa - cur >= int(MIN_PLAIN_S * FPS): out.append((cur, fa - 1, "plain"))
        elif fa > cur: fa = cur
        out.append((fa, min(nf, fb) - 1, "drawn")); cur = min(nf, fb)
    if cur < nf:
        if nf - cur >= int(MIN_PLAIN_S * FPS) or not out: out.append((cur, nf - 1, "plain"))
        else: out[-1] = (out[-1][0], nf - 1, out[-1][2])
    out = [(a, b, k) for a, b, k in out if b >= a]
    # a plain stretch is cut in pieces of at most PLAIN_MAX_S, split where the picture has settled (not inside a seam), so
    # several FFmpeg cuts run side by side and none holds hundreds of inputs open
    seam = [(x, x + int(OVERLAP_S * FPS) + 1) for x in starts]
    def settled(f): return not any(x <= f < y for x, y in seam)
    res = []
    for a, b, k in out:
        if k != "plain" or b - a + 1 <= PLAIN_MAX_S * FPS: res.append((a, b, k)); continue
        cur = a
        while b - cur + 1 > PLAIN_MAX_S * FPS:
            want = cur + int(PLAIN_MAX_S * FPS)
            cut = next((f for f in range(want, cur + int(MIN_PLAIN_S * FPS), -1) if settled(f)), want)
            res.append((cur, cut - 1, "plain")); cur = cut
        res.append((cur, b, "plain"))
    return res


# ---------------------------------------------------------------- FFmpeg cut of a plain stretch
_FPS_CACHE = {}


def src_fps(path):
    """A clip's own frame rate (0 when unknown), cached per file."""
    path = Path(path)
    try: key = (str(path), path.stat().st_mtime)
    except OSError: return 0.0
    if key not in _FPS_CACHE:
        try:
            r = subprocess.run([media._bin("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=avg_frame_rate",
                                "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=20)
            n, d = (r.stdout.strip().split("/") + ["1"])[:2]
            _FPS_CACHE[key] = float(n) / float(d) if float(d) else 0.0
        except Exception:
            _FPS_CACHE[key] = 0.0
    return _FPS_CACHE[key]


def _shot_filter(bg, t0, t1, idx):
    """Input args + filter for one shot shown from its local second t0 to t1 (Background.tsx Vid / cover fit / punch)."""
    L = max(1.0 / FPS, t1 - t0)
    if bg.get("type") == "image":   # (the fallback view only: a still shown whole-frame)
        chain = (f"[{idx}:v]fps={FPS},trim=duration={L:.4f},setpts=PTS-STARTPTS,scale={W}:{H}:force_original_aspect_ratio=increase,"
                 f"crop={W}:{H},setsar=1,format=yuv420p,fps={FPS},settb=1/30")
        return ["-loop", "1", "-t", f"{L + 1:.3f}", "-i"], chain
    rate = float(bg.get("rate") or 0.85); st = float(bg.get("start") or 0)
    fa = bg.get("freezeAt")
    # owner 2027-01-02 (FFmpeg-first): a looped clip (the forward-and-back copy, edit.pingpong) repeats by stream_loop
    lp = ["-stream_loop", "-1"] if bg.get("loop") and fa is None else []
    play = L if fa is None else max(0.0, min(L, float(fa) - t0))
    ss = st + max(0.0, min(t0, float(fa) if fa is not None else t0)) * rate
    # a slowed clip (rate < 1) blends neighbouring frames instead of repeating them (repeats read as judder - the smoke scan's
    # "stutter": 13-60% repeated frames on the Nvidia explainer's 0.85x clips)
    # 2026-12-11 Short b3: a 25 fps stock clip at rate 1 had every 5th frame repeated by fps=30 (12% stutter) - footage whose
    # played rate is not 30/60 fps is blended up to 30 the same way
    sf = float(bg.get("_fps") or 0) * rate
    odd = sf > 0 and not any(abs(sf - k) < 0.5 for k in (30, 60)) and abs(sf - 29.97) >= 0.05 and abs(sf - 59.94) >= 0.05
    retime = f"framerate=fps={FPS}:interp_start=0:interp_end=255:scene=100" if rate < 0.98 or odd else f"fps={FPS}"
    chain = f"[{idx}:v]setpts=(PTS-STARTPTS)/{rate:.5f},{retime}"
    if fa is not None:
        chain += f",trim=duration={max(1.0 / FPS, play):.4f},setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration={L + 1:.3f}"
    chain += f",trim=duration={L:.4f},setpts=PTS-STARTPTS"
    p = bg.get("punch")
    if bg.get("fit") == "portal":   # Background.tsx: the clip in its own window over a blurred, enlarged copy of itself
        bw, bh, left, top = portal_box(bg.get("aspect"))
        chain += (f",split[pa{idx}][pb{idx}];[pa{idx}]scale={int(W * 1.18)}:{int(H * 1.18)}:force_original_aspect_ratio=increase,"
                  f"crop={W}:{H},boxblur=42:2,eq=brightness=-0.3:saturation=1.1[pg{idx}];[pb{idx}]scale={bw - 6}:{bh - 6}:force_original_aspect_ratio=decrease,"
                  f"pad={bw - 6}:{bh - 6}:(ow-iw)/2:(oh-ih)/2:black,pad={bw}:{bh}:3:3:color=0xD9D9D9[pc{idx}];[pg{idx}][pc{idx}]overlay={left}:{top}")
        return lp + ["-ss", f"{ss:.3f}", "-i"], chain + f",setsar=1,format=yuv420p,fps={FPS},settb=1/30"
    if bg.get("fit") == "frame" and not p:   # Background.tsx: the clip whole, over a blurred enlarged copy of itself
        fh = int(W * 9 / 16) // 2 * 2
        chain += (f",split[fa{idx}][fb{idx}];[fa{idx}]scale={int(W * 1.15)}:{int(H * 1.15)}:force_original_aspect_ratio=increase,"
                  f"crop={W}:{H},boxblur=38:2,eq=brightness=-0.25[fg{idx}];[fb{idx}]scale={W}:{fh}:force_original_aspect_ratio=decrease,"
                  f"pad={W}:{fh}:(ow-iw)/2:(oh-ih)/2:black[fc{idx}];[fg{idx}][fc{idx}]overlay=0:(H-h)/2+40")
        return lp + ["-ss", f"{ss:.3f}", "-i"], chain + f",setsar=1,format=yuv420p,fps={FPS},settb=1/30"
    chain += f",scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}"
    if p:
        s = float(p.get("s") or 1.0); x = float(p.get("x", 0.5)); y = float(p.get("y", 0.5))
        cw, ch = int(W / s) // 2 * 2, int(H / s) // 2 * 2
        chain += f",crop={cw}:{ch}:{int((W - cw) * x)}:{int((H - ch) * y)},scale={W}:{H}"
    chain += f",setsar=1,format=yuv420p,fps={FPS},settb=1/30"   # one timebase for every xfade input
    # FFmpeg 7.1 (the build the studio runs) refuses xfade on an input whose frame rate a portal/framed shot's split+overlay left
    # unset ("current rate of 1/0 is invalid"): every piece of the 2026-12-11 explainer fell back to Remotion (178 min). fps=
    # pins every shot to a constant 30 fps.
    return lp + ["-ss", f"{ss:.3f}", "-i"], chain


_CUTTER = {}


def _version(exe):
    import subprocess
    try:
        o = subprocess.run([exe, "-hide_banner", "-version"], capture_output=True, text=True, timeout=30).stdout
        m = __import__("re").search(r"version\D*(\d+)\.(\d+)", o)
        return (int(m.group(1)), int(m.group(2))) if m else None
    except Exception:
        return None


def cutter(log=print):
    """The FFmpeg that cuts plain pieces: 8.0 or newer when the PC has one. 2026-12-11: the studio's FFmpeg 7.1 crossfade emits
    timestamps that run backwards ("non monotonically increasing dts") and ~30 extra frames per piece, so its pieces came out the
    wrong length; 8.1 cuts the same graph frame-exact. Order: cfg ffmpeg_assembly, ffmpeg on PATH, a WinGet FFmpeg, the default."""
    if "exe" in _CUTTER: return _CUTTER["exe"]
    import glob, os, shutil
    from . import config
    cands = [str(config.load().get("ffmpeg_assembly") or ""), shutil.which("ffmpeg") or ""]
    cands += sorted(glob.glob(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Packages", "*FFmpeg*",
                                           "*", "bin", "ffmpeg.exe")), reverse=True)
    best = None
    for c in cands:
        v = _version(c) if c and os.path.isfile(c) else None
        if v and v >= (8, 0) and (best is None or v > best[1]): best = (c, v)
    _CUTTER["exe"] = best[0] if best else None
    log(f"  plain pieces cut by FFmpeg {'.'.join(map(str, best[1]))} ({best[0]})" if best else
        "  plain pieces cut by the default FFmpeg (no FFmpeg 8 found; 7.x may cut crossfades short)")
    return _CUTTER["exe"]


def cut_plain(data, pub, f0, f1, out, log=print):
    """FFmpeg-render frames f0..f1 (a plain stretch) to out (video only). -> out."""
    pub = Path(pub); a, b = f0 / FPS, (f1 + 1) / FPS
    varied = data.get("seams") == "varied"
    sh = [s for s in shots(data) if s["start"] < b and s["start"] + s["dur"] + OVERLAP_S > a]
    # the shot on screen at a (its seam finished) and every shot starting inside the stretch
    on = [s for s in sh if s["start"] <= a + 1e-6]
    seq = ([on[-1]] if on else []) + [s for s in sh if s["start"] > a + 1e-6]
    if not seq: raise RuntimeError("no shot in this stretch")
    ins, flt = [], []
    for n, s in enumerate(seq):
        lo = max(a, s["start"]) - s["start"]
        nxt = seq[n + 1]["start"] if n + 1 < len(seq) else b
        hi = min(b, nxt + SEAM_S) - s["start"] if n + 1 < len(seq) else b - s["start"]
        if s["bg"].get("type") not in ("video", "image") or not s["bg"].get("src"):
            raise RuntimeError(f"shot {s['k']} is a drawing")
        bg = dict(s["bg"])
        if bg.get("type") == "video": bg["_fps"] = src_fps(pub / bg["src"])
        args, chain = _shot_filter(bg, lo, hi, n)
        ins += args + [str(pub / s["bg"]["src"])]
        flt.append(chain + f"[s{n}]")
    last, acc = "s0", 0.0
    for n in range(1, len(seq)):
        off = seq[n]["start"] - a
        kind = XFADE.get(seam_style(seq[n]["bi"], seq[n]["i"], seq[n]["k"], varied), "fade")
        if kind == "slideleft" and seq[n]["k"] % 2: kind = "slideright"
        flt.append(f"[{last}][s{n}]xfade=transition={kind}:duration={SEAM_S}:offset={max(0.0, off):.4f}[x{n}]")
        last = f"x{n}"
    nfr = f1 - f0 + 1
    # overlays: side credits while their shot plays, emoji icons popping in above the captions
    k_in = len(seq); wd = Path(out).parent
    for s in sh:
        txt = s["bg"].get("side_credit")
        if not txt: continue
        x0, x1 = max(0.0, s["start"] - a), min(b - a, s["start"] + s["dur"] - a)
        if x1 - x0 < 0.05: continue
        if s["bg"].get("fit") == "portal":   # CreditChip on the window's top-right corner
            png = _chip_png(txt, wd); bw, bh, left, top = portal_box(s["bg"].get("aspect"))
            fs = round(max(18, min(W, H) * 0.026))
            pos = f"x={left + bw - round(fs * 0.6)}-w:y={top + round(fs * 0.6)}"
        else:
            png = _credit_png(txt, wd); fs = max(16, round(min(W, H) * 0.02))
            pos = f"x=W-w-{round(fs * 0.6)}:y={round(H * 0.08)}"
        ins += ["-loop", "1", "-t", f"{b - a + 1:.3f}", "-i", str(png)]
        flt.append(f"[{last}][{k_in}:v]overlay={pos}:enable='between(t,{x0:.3f},{x1:.3f})'[o{k_in}]")
        last = f"o{k_in}"; k_in += 1
    for bt in data.get("beats") or []:
        for ic in bt.get("icons") or []:
            x0 = float(bt["start"]) + float(ic["at"]) - a; x1 = x0 + float(ic.get("dur", 1.5))
            if x1 <= 0 or x0 >= b - a: continue
            fs, right, top = icon_place(ic)
            png = _emoji_png(ic.get("e") or "", wd, fs)
            if not png: continue
            from PIL import Image
            with Image.open(png) as im_: h0 = im_.size[1]
            ins += ["-loop", "1", "-t", f"{b - a + 1:.3f}", "-i", str(png)]
            # Teaser.tsx Icon: pops in from 0.6x to full size over 0.18 s, anchored at its right-centre; fades in 0.12 s, out 0.15 s
            flt.append(f"[{k_in}:v]format=rgba,scale=w='trunc(iw*min(1,0.6+0.4*max(0,t-{x0:.3f})/0.18)/2)*2':h=-2:eval=frame,"
                       f"fade=t=in:st={max(0.0, x0):.3f}:d=0.12:alpha=1,fade=t=out:st={max(0.0, x1 - 0.15):.3f}:d=0.15:alpha=1[e{k_in}]")
            flt.append(f"[{last}][e{k_in}]overlay=x=W-w-{right}:y={top}+({h0}-h)/2:eval=frame:enable='between(t,{x0:.3f},{x1:.3f})'[o{k_in}]")
            last = f"o{k_in}"; k_in += 1
    if data.get("_ff"):   # owner 2027-01-02 (FFmpeg-first): stat / hook / compare / timeline / quote / icons / cta panels
        from . import ffroute
        for s0, s1, g in ffroute.overlay_spans(data):
            x0, x1 = s0 - a, s1 - a
            if x1 <= 0 or x0 >= b - a: continue
            png = ffroute.overlay_png(g, W, H, wd)
            ins += ["-loop", "1", "-t", f"{b - a + 1:.3f}", "-i", str(png)]
            fades = (f",fade=t=in:st={x0:.3f}:d=0.35:alpha=1" if x0 >= 0 else "") + \
                    (f",fade=t=out:st={max(0.0, x1 - 0.35):.3f}:d=0.35:alpha=1" if x1 <= b - a else "")   # no fade at a piece join
            flt.append(f"[{k_in}:v]format=rgba{fades}[g{k_in}]")
            bottom = 0.73 if H > W else 0.80   # above the captions, below faces (overlays sit low in the frame)
            flt.append(f"[{last}][g{k_in}]overlay=x=(W-w)/2:y=H*{bottom}-h:enable='between(t,{max(0.0, x0):.3f},{x1:.3f})'[o{k_in}]")
            last = f"o{k_in}"; k_in += 1
    flt.append(f"[{last}]trim=end_frame={nfr},setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop=2[v]")
    media.ff(*ins, "-filter_complex", ";".join(flt), "-map", "[v]", "-an", "-frames:v", nfr, "-r", FPS,
             "-c:v", "libx264", "-preset", "veryfast", "-crf", 17, "-pix_fmt", "yuv420p", out, timeout=1800, binary=cutter(log))
    if not media.ok(out, 0.1): raise RuntimeError("no output")
    return out


# ---------------------------------------------------------------- captions (Captions.tsx as ASS)
def _ass_time(t):
    t = max(0.0, t); h = int(t // 3600); m = int(t % 3600 // 60); s = t % 60
    return f"{h}:{m:02}:{s:05.2f}"


def _pages(words, mx):
    pages, cur = [], []
    import re
    for w in words:
        cur.append(w)
        end = re.search(r"[.!?][\"')\]]*$", str(w[0])); soft = re.search(r"[,;:]$", str(w[0])) and len(cur) >= 4
        if end or soft or len(cur) >= mx: pages.append(cur); cur = []
    if cur: pages.append(cur)
    return pages


GOLD, WHITE, DIM = "&H003DC8FF&", "&H00FFFFFF&", "&H73FFFFFF&"   # ASS colours are &HAABBGGRR (C.gold #FFC83D)


def captions_ass(data, out):
    """Write the karaoke captions of every beat as one .ass file. -> number of events."""
    tall = int(data.get("h") or H) > int(data.get("w") or W)
    w_, h_ = int(data.get("w") or W), int(data.get("h") or H)
    head = ("[Script Info]\nScriptType: v4.00+\nPlayResX: %d\nPlayResY: %d\nWrapStyle: 0\nScaledBorderAndShadow: yes\n\n"
            "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
            "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
            "Style: Cap,Arial,%d,&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,-1,0,0,0,100,100,-0.5,0,1,3,2,2,%d,%d,%d,1\n\n"
            "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
            % (w_, h_, 46 if tall else 52, 80 if tall else 220, 80 if tall else 220, (h_ - 1450 - 140) if tall else 50))
    ev = []
    for b in data.get("beats") or []:
        words = [w for w in (b.get("words") or []) if len(w) >= 3]
        gs = b.get("graphics") or []
        if not words or (gs and (gs[0].get("g") or {}).get("kind") == "cta"): continue
        st = float(b["start"]); bend = st + float(b["dur"])
        pages = _pages(words, 6 if tall else 9)
        for pi, pg in enumerate(pages):
            p0 = st + float(pg[0][1]) - 0.05
            p1 = min(bend, st + float(pages[pi + 1][0][1]) - 0.05) if pi + 1 < len(pages) else bend
            if p1 <= p0: continue
            cuts = {p0, p1}
            for j, (w, wa, wb) in enumerate(pg):
                nx = pg[j + 1] if j + 1 < len(pg) else None
                for x in (st + wa - 0.03, st + wb, st + (min(wb + 0.08, nx[1] - 0.03) if nx else wb + 0.08)):
                    if p0 < x < p1: cuts.add(x)
            cuts = sorted(cuts)
            for x0, x1 in zip(cuts, cuts[1:]):
                if x1 - x0 < 0.01: continue
                t = (x0 + x1) / 2 - st; parts = []
                for j, (w, wa, wb) in enumerate(pg):
                    nx = pg[j + 1] if j + 1 < len(pg) else None
                    active = wa - 0.03 <= t < (min(wb + 0.08, nx[1] - 0.03) if nx else wb + 0.08)
                    col = GOLD if active else (WHITE if t >= wb else DIM)
                    parts.append("{\\1c&H" + col[4:10] + "&\\1a&H" + col[2:4] + "&}" + str(w).replace("{", "(").replace("}", ")"))
                ev.append(f"Dialogue: 0,{_ass_time(x0)},{_ass_time(x1)},Cap,,0,0,0,,{' '.join(parts)}")
    Path(out).write_text(head + "\n".join(ev) + "\n", encoding="utf-8")
    return len(ev)


# ---------------------------------------------------------------- the whole video
def video_secs(mp4):
    """Length of the video stream alone (decoded frame count / fps), 0.0 when unreadable."""
    import subprocess
    try:
        o = subprocess.run([media._bin("ffprobe"), "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
                            "stream=nb_read_packets", "-of", "csv=p=0", str(mp4)], capture_output=True, text=True, timeout=300).stdout
        return int(o.strip().strip(",")) / FPS
    except Exception:
        return 0.0


def size(w, h):
    """The frame every cut of this module makes (1920x1080 explainer, 1080x1920 Short)."""
    global W, H
    W, H = int(w), int(h)


def assemble(job, data, props_path, total, render_drawn, log=print, stop=lambda: False, workers=3, pub=None, wd=None, frame=None):
    """Glue the video: plain pieces cut by FFmpeg, drawn pieces from render_drawn([(f0, f1)]) -> {(f0, f1): mp4} (at assembly:
    from_plan(), the pieces Remotion drew in the PLAN stage), one join with the narration, burned captions, the top label and
    the progress bar. A piece that has no file is cut by FFmpeg from its plain pictures. -> the joined mp4."""
    if frame: size(*frame)
    job = Path(job); pub = Path(pub or job / "build" / "public"); wd = Path(wd or job / "build" / "_assembly"); wd.mkdir(parents=True, exist_ok=True)
    ps = pieces(data, total)
    nplain = sum(1 for p in ps if p[2] == "plain"); plain_s = sum(b - a + 1 for a, b, k in ps if k == "plain") / FPS
    log(f"Assembly: {len(ps)} piece(s) - {nplain} plain cut by FFmpeg ({plain_s / 60:.1f} min), "
        f"{len(ps) - nplain} drawn in the plan stage ({(total - plain_s) / 60:.1f} min)")
    files, failed_plain = {}, []
    t0 = time.time()
    from concurrent.futures import ThreadPoolExecutor
    def one(ab):
        if stop(): return ab, None, "cancelled"
        out, err = _plain_piece(data, pub, wd, ab[0], ab[1], log)
        return ab, out, err
    todo = [(a, b) for a, b, k in ps if k == "plain"]
    with ThreadPoolExecutor(max_workers=max(1, int(workers))) as ex:
        for n_, (ab, out, err) in enumerate(ex.map(one, todo)):
            if out: files[ab] = out
            elif err == "cancelled": raise RuntimeError("cancelled")
            else:
                log(f"  plain piece {ab[0]}-{ab[1]}: FFmpeg failed ({err}); cut again from its plain pictures"); failed_plain.append(ab)
            if (n_ + 1) % 5 == 0: log(f"  FFmpeg cut {n_ + 1}/{len(todo)} plain piece(s) ({time.time() - t0:.0f}s)")
    log(f"  FFmpeg cut {len(files)} plain piece(s) in {time.time() - t0:.0f}s")
    want = [(a, b) for a, b, k in ps if k == "drawn"]
    if want:
        try:
            files.update(render_drawn(want))
        except Exception as e:
            log(f"  drawn piece(s) not available ({' '.join(str(e).split())[:200]}); FFmpeg cuts their plain pictures")
        miss = [ab for ab in want if ab not in files]
        if miss: log(f"  {len(miss)} drawn piece(s) not pre-drawn in the plan: FFmpeg cuts their pictures without the drawing")
    want += failed_plain
    if want:
        for a, b in want:
            if (a, b) in files and media.ok(files[(a, b)], 0.1): continue
            out = wd / f"fallback_{a:06}_{b:06}.mp4"
            try: cut_plain(_plain_view(data), pub, a, b, out, log)
            except Exception as e:   # nothing to show at all: a dark frame (never a dead job)
                log(f"  piece {a}-{b}: no picture could be cut ({str(e)[:120]}); a dark filler")
                media.ff("-f", "lavfi", "-i", f"color=c=0x101018:s={W}x{H}:r={FPS}", "-frames:v", b - a + 1, "-c:v", "libx264",
                         "-preset", "veryfast", "-pix_fmt", "yuv420p", out)
            files[(a, b)] = out
    order = [files[(a, b)] for a, b, k in ps]
    lst = wd / "list.txt"
    lst.write_text("".join(f"file '{Path(f).resolve().as_posix()}'\n" for f in order), encoding="utf-8")
    ass = wd / "captions.ass"; n = captions_ass(data, ass)
    joined = wd / "joined.mp4"
    vf = f"fps={FPS},format=yuv420p" + (f",ass='{_ffpath(ass)}'" if n else "")
    t1 = time.time()
    # 2026-12-10 (owner: Nvidia rebuild showed the wrong picture at 0:40, frozen): the concat DEMUXER dropped 2453 frames where
    # Remotion pieces (1/90000, yuvj420p) met FFmpeg pieces (1/15360, yuv420p), so pictures ran up to 30 s ahead of the voice.
    # The concat FILTER decodes every piece and restamps each frame by its count: frame N is always at N/30 s.
    ins, chains = [], []
    for i, f in enumerate(order):
        ins += ["-i", f]
        chains.append(f"[{i}:v]settb=1/{FPS},setpts=N/({FPS}*TB),format=yuv420p,setsar=1[p{i}]")
    k = len(order)
    flt = ";".join(chains) + ";" + "".join(f"[p{i}]" for i in range(k)) + f"concat=n={k}:v=1:a=0,{vf}[c0]"
    extra, last, n_in = [], "c0", k + 1   # Teaser.tsx Tag + Progress, over every frame (drawn pieces are pre-drawn without them)
    tag = str(data.get("tag") or "").strip()
    if tag:
        hide = next((float(b["start"]) for b in data.get("beats") or [] if any((g.get("g") or {}).get("kind") == "cta" for g in b.get("graphics") or [])), 1e9)
        extra += ["-loop", "1", "-t", f"{total + 1:.3f}", "-i", str(_tag_png(tag, wd))]
        flt += f";[{last}][{n_in}:v]overlay=x=(W-w)/2:y=60:enable='lt(t,{hide:.3f})'[c1]"; last, n_in = "c1", n_in + 1
    if data.get("progress") is not False:
        extra += ["-f", "lavfi", "-i", f"color=c=0xFFC83D:s={W}x10:r={FPS}"]
        flt += f";[{last}][{n_in}:v]overlay=x='-w+w*t/{total:.3f}':y=0:shortest=1[c2]"; last = "c2"
    flt += end_fade(data, total, last)
    media.ff(*ins, "-i", pub / (data.get("audio") or "voice.wav"), *extra, "-filter_complex", flt, "-map", "[v]", "-map", f"{k}:a",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", 17, "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "320k",
             "-t", f"{total:.3f}", "-movflags", "+faststart", joined, timeout=7200)
    vdur = video_secs(joined)   # the VIDEO stream: the container's length follows the audio and hid the dropped frames
    if abs(vdur - total) > 1.0: raise RuntimeError(f"joined video stream is {vdur:.1f}s, expected {total:.1f}s")
    log(f"  one FFmpeg join + {n} caption event(s) burned in {time.time() - t1:.0f}s")
    return joined


def portal_box(aspect):
    """Background.tsx portalBox: -> (bw, bh, left, top) in pixels, even sizes (a tall Short: 90% wide, at most 60% high)."""
    asp = float(aspect or 0) or 16 / 9; tall = H > W
    bw = min(W * (0.9 if tall else 0.78), H * (0.6 if tall else 0.78) * asp); bh = bw / asp
    bw, bh = int(bw) // 2 * 2, int(bh) // 2 * 2
    return bw, bh, (W - bw) // 2, int((H - bh) / 2 - round(H * 0.03))


def _chip_png(text, wd):
    """Background.tsx CreditChip: [red play box] [name in a white-bordered box]. -> png (cached by text)."""
    import hashlib, re
    from PIL import Image, ImageDraw, ImageFont
    p = Path(wd) / f"chip_{hashlib.sha1(text.encode()).hexdigest()[:10]}.png"
    if p.is_file(): return p
    fs = round(max(18, min(W, H) * 0.026))
    m = re.match(r"^Clip:\s*(.*?)(?:\s*·\s*(.+))?$", text) or None
    name = (m.group(1) if m else text).strip(); site = ((m.group(2) if m else "") or "").strip()
    try: font = ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", fs)
    except OSError: font = ImageFont.load_default()
    pad = round(fs * 0.6); nh = fs + 2 * round(fs * 0.3); nw = int(font.getlength(name)) + 2 * pad
    yt = bool(re.search("youtube", site, re.I))
    sw = (round(fs * 0.6) + 2 * round(fs * 0.45)) if yt else (int(font.getlength(site)) + 2 * round(fs * 0.45) if site else 0)
    gap = round(fs * 0.35) if site else 0
    im = Image.new("RGBA", (sw + gap + nw + 4, nh + 4), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    if site:
        d.rounded_rectangle((0, 0, sw, nh), radius=round(fs * 0.25), fill=(255, 0, 51, 255) if yt else (10, 10, 12, 217))
        if yt:
            cx, cy, r = sw / 2, nh / 2, fs * 0.36
            d.polygon([(cx - r * 0.7, cy - r), (cx - r * 0.7, cy + r), (cx + r, cy)], fill=(255, 255, 255, 255))
        else: d.text((round(fs * 0.45), round(fs * 0.3) - 2), site, font=font, fill=(255, 255, 255, 255))
    x = sw + gap
    d.rounded_rectangle((x, 0, x + nw, nh), radius=round(fs * 0.2), fill=(10, 10, 12, 200), outline=(255, 255, 255, 235), width=2)
    d.text((x + pad, round(fs * 0.3) - 2), name, font=font, fill=(255, 255, 255, 255))
    im.save(p); return p


def _tag_png(text, wd):
    """Teaser.tsx Tag: the top label pill (bold 30 px, white on black 45%, thin light border). -> png (cached by text)."""
    import hashlib
    from PIL import Image, ImageDraw, ImageFont
    p = Path(wd) / f"tag_{hashlib.sha1(text.encode()).hexdigest()[:10]}.png"
    if p.is_file(): return p
    try: font = ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", 30)
    except OSError: font = ImageFont.load_default()
    tw = int(font.getlength(text)) + len(text); w, h = tw + 48, 30 + 26
    im = Image.new("RGBA", (w + 2, h + 2), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, w, h), radius=h // 2, fill=(0, 0, 0, 115), outline=(255, 255, 255, 41), width=1)
    x = 24
    for ch in text:   # letterSpacing 1
        d.text((x, 10), ch, font=font, fill=(255, 255, 255, 255)); x += font.getlength(ch) + 1
    im.save(p); return p


def _credit_png(text, wd):
    """Background.tsx SideCredit: small vertical text, white 72%, read top to bottom. -> png (cached by text)."""
    import hashlib
    from PIL import Image, ImageDraw, ImageFont
    p = Path(wd) / f"credit_{hashlib.sha1(text.encode()).hexdigest()[:10]}.png"
    if p.is_file(): return p
    fs = max(16, round(min(W, H) * 0.02))
    try: font = ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", fs)
    except OSError: font = ImageFont.load_default()
    tw = int(font.getlength(text)) + 8; th = fs + 10
    im = Image.new("RGBA", (tw, th), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    d.text((5, 4), text, font=font, fill=(0, 0, 0, 200)); d.text((4, 3), text, font=font, fill=(255, 255, 255, 184))
    im = im.rotate(-90, expand=True)
    if im.height > H * 0.5: im = im.crop((0, 0, im.width, int(H * 0.5)))
    im.save(p); return p


# Teaser.tsx Icon: right 36 / top 1290 (470 when lifted above a whole-frame clip) / 84 px in a tall Short; right 60 / top H-300 /
# 80 px in a wide video. The glyph sits inside its CSS box: measured on job 20261211_021013's Short (Remotion frame 200 vs the
# FFmpeg cut of the same frame), the emoji's box starts 0.238 x font size below the div top and 0.083 x font size inside its
# right edge. 2026-12-11: FFmpeg used the wide spot everywhere (311 px lower, 18 px further left in a Short), so an emoji jumped
# where a Remotion-drawn piece met an FFmpeg-cut one.
ICON_DY, ICON_DX = 0.238, 0.083


ICON_BAND_16x9 = 170   # Grok 12-16 / overlays-at-bottom: Teaser.tsx ICON_BAND_16x9 (was H - 300, mid-right over the picture)
END_FADE_S = 1.0       # Grok 12-16 (job 141425 ended mid-spin): the video fades out over its last second, never ends on motion


def end_fade(data, total, last):
    """-> the filter tail that labels [v]: a fade to black over the last END_FADE_S when the video has an end beat, else null."""
    if any(b.get("id") == "end" for b in data.get("beats") or []):
        return f";[{last}]fade=t=out:st={max(0.0, total - END_FADE_S):.3f}:d={END_FADE_S}[v]"
    return f";[{last}]null[v]"


def dress_span(clip, data, a, total, out, wd, log=print, icons=True):
    """owner 2026-12-29 ("what happened to emoji text?"): a repair clip spliced over [a, a+len] of the finished video covered
    its burned captions, emoji icons, top tag and progress bar (job 20261229_013352 at 1:55, 6:17, 10:13). The clip gets them
    back here, timed as in the full video (the same ASS captions, the same icon PNGs). -> out (the clip itself on failure)."""
    wd = Path(wd); wd.mkdir(parents=True, exist_ok=True)
    L = media.dur(clip)
    try:
        ass = wd / "captions_dress.ass"; n = captions_ass(data, ass)
        ins, flt = ["-i", str(clip)], []
        flt.append(f"[0:v]setpts=PTS+{a:.3f}/TB" + (f",ass='{_ffpath(ass)}'" if n else "") + ",setpts=PTS-STARTPTS,format=yuv420p[c0]")
        last, k = "c0", 1
        for bt in (data.get("beats") or []) if icons else []:   # icons=False: cut_plain already drew them (ffroute.segment)
            for ic in bt.get("icons") or []:
                x0 = float(bt["start"]) + float(ic["at"]) - a; x1 = x0 + float(ic.get("dur", 1.5))
                if x1 <= 0 or x0 >= L: continue
                fs, right, top = icon_place(ic)
                png = _emoji_png(ic.get("e") or "", wd, fs)
                if not png: continue
                ins += ["-loop", "1", "-t", f"{L + 1:.3f}", "-i", str(png)]
                flt.append(f"[{last}][{k}:v]overlay=x=W-w-{right}:y={top}:enable='between(t,{x0:.3f},{x1:.3f})'[o{k}]")
                last, k = f"o{k}", k + 1
        tag = str(data.get("tag") or "").strip()
        if tag:
            hide = next((float(b["start"]) for b in data.get("beats") or []
                         if any((g.get("g") or {}).get("kind") == "cta" for g in b.get("graphics") or [])), 1e9)
            ins += ["-loop", "1", "-t", f"{L + 1:.3f}", "-i", str(_tag_png(tag, wd))]
            flt.append(f"[{last}][{k}:v]overlay=x=(W-w)/2:y=60:enable='lt(t+{a:.3f},{hide:.3f})'[o{k}]"); last, k = f"o{k}", k + 1
        if data.get("progress") is not False and total:
            ins += ["-f", "lavfi", "-i", f"color=c=0xFFC83D:s={W}x10:r={FPS}"]
            flt.append(f"[{last}][{k}:v]overlay=x='-w+w*(t+{a:.3f})/{total:.3f}':y=0:shortest=1[o{k}]"); last, k = f"o{k}", k + 1
        media.ff(*ins, "-filter_complex", ";".join(flt), "-map", f"[{last}]", "-an", "-t", f"{L:.3f}", "-c:v", "libx264",
                 "-preset", "veryfast", "-crf", 17, "-pix_fmt", "yuv420p", str(out), timeout=1800)
        if media.ok(out, 0.1) and abs(media.dur(out) - L) < 0.2: return Path(out)
        log("  repair clip: captions not redrawn (bad output); spliced without them")
    except Exception as e:
        log(f"  repair clip: captions not redrawn ({' '.join(str(e).split())[:160]}); spliced without them")
    return Path(clip)


def icon_place(ic):
    """-> (font px, right gap px, top px) of an icon's PNG on the W x H frame, matching Teaser.tsx Icon."""
    tall = H > W; fs = 84 if tall else 80
    top = (470 if ic.get("top") else 1290) if tall else H - ICON_BAND_16x9   # bottom band, level with the captions
    return fs, (36 if tall else 60) + round(fs * ICON_DX) - 1, top + round(fs * ICON_DY) - 1


def _emoji_png(e, wd, size=80):
    """Teaser.tsx Icon: a colour emoji (size px) with a soft drop shadow. -> png or None."""
    import hashlib
    from PIL import Image, ImageDraw, ImageFont, ImageFilter
    if not e: return None
    p = Path(wd) / f"emoji_{size}_{hashlib.sha1(e.encode()).hexdigest()[:10]}.png"
    if p.is_file(): return p
    try: font = ImageFont.truetype("C:/Windows/Fonts/seguiemj.ttf", size)
    except OSError: return None
    pad = round(size * 0.9)
    im = Image.new("RGBA", (size + pad, size + pad), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    d.text((round(size * 0.25), round(size * 0.19)), e, font=font, embedded_color=True)
    sh = Image.new("RGBA", im.size, (0, 0, 0, 0)); sh.putalpha(im.split()[3].point(lambda v: int(v * 0.6)))
    sh = sh.filter(ImageFilter.GaussianBlur(7)); out = Image.new("RGBA", (im.size[0], im.size[1] + 10), (0, 0, 0, 0))
    out.alpha_composite(sh, (0, 6)); out.alpha_composite(im, (0, 0))
    bbox = out.getbbox()
    (out.crop(bbox) if bbox else out).save(p); return p


def _ffpath(p):
    """A path for ffmpeg's ass= filter option (Windows drive colon escaped)."""
    return Path(p).resolve().as_posix().replace(":", "\\:")


def _plain_view(data):
    """The timeline with every drawn shot treated as a plain full-frame shot (the fallback when Remotion fails)."""
    d = json.loads(json.dumps(data))
    for b in d.get("beats") or []:
        for bg in b.get("bgs") or []:
            for x in ("fit", "inset", "side_credit", "framed", "quote", "loop", "credit"): bg.pop(x, None)
            if bg.get("type") not in ("video", "image") or not bg.get("src"):   # a graphic: the beat's previous picture
                prev = next((x for x in reversed(b["bgs"][:b["bgs"].index(bg)]) if x.get("src") and x.get("type") in ("video", "image")), None)
                if prev: bg.update(type=prev["type"], src=prev["src"], rate=prev.get("rate"), start=prev.get("start"))
    return d


# ---------------------------------------------------------------- the plan stage draws, assembly only glues
# owner 2026-12-11: "Do not let Remotion touch the timeline during Assembly. FFmpeg should just be gluing pre-made clips."
# The drawn stretches (cards, charts, insets, quotes, framed windows) are rendered by Remotion at the END OF PLANNING, each
# kept under a signature of its slice of the timeline; assembly takes them from disk (from_plan) and never starts Remotion.
MEDIA_EXT = (".mp4", ".webm", ".mov", ".m4v", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".mp3", ".wav", ".m4a", ".json")


_FP = {}   # (path, size, mtime_ns) -> content digest: a file is read once per change


def _digest(f, st):
    """Content digest: whole file up to 32 MB (cards, stills); bigger clips: size + first and last MB. Content, not mtime: the
    explainer re-writes its identical title / end cards at assembly (canary 20261230_082859), which must not miss the plan's pieces."""
    import hashlib
    k = (str(f), st.st_size, st.st_mtime_ns)
    if k in _FP: return _FP[k]
    h = hashlib.sha1(str(st.st_size).encode())
    with open(f, "rb") as fh:
        if st.st_size <= 32 * 2**20: h.update(fh.read())
        else:
            h.update(fh.read(2**20)); fh.seek(-2**20, 2); h.update(fh.read(2**20))
    _FP[k] = h.hexdigest()[:16]
    return _FP[k]


def _media_fp(part, pub):
    """[(path, digest)] of every file the beats reference (Dot's spec #6, 12-30): a clip re-made at the same path with the
    same length changes the keys of the pieces that show it, and only theirs."""
    seen, out = set(), []
    def walk(x):
        if isinstance(x, dict):
            for v in x.values(): walk(v)
        elif isinstance(x, list):
            for v in x: walk(v)
        elif isinstance(x, str) and x.lower().endswith(MEDIA_EXT) and x not in seen and len(x) < 400:
            seen.add(x)
            f = Path(x) if Path(x).is_absolute() else Path(pub) / x
            try: out.append((x, _digest(f, f.stat())))
            except OSError: out.append((x, "missing"))
    walk(part)
    return sorted(out)


def _plain_piece(data, pub, wd, a, b, log=print):
    """One FFmpeg plain piece -> (mp4, None) or (None, error). Reused only when its .sig (slice + files + size + fps) matches."""
    out = Path(wd) / f"plain_{a:06}_{b:06}.mp4"; sig_f = out.with_suffix(".sig")
    sig = _slice_sig(data, a, b, pub)
    try:
        if (media.ok(out, 0.1) and abs(media.dur(out) - (b - a + 1) / FPS) < 0.2 and sig_f.is_file()
                and sig_f.read_text(encoding="utf-8").strip() == sig):
            return out, None
        sig_f.unlink(missing_ok=True)
        cut_plain(data, pub, a, b, out, log)
        sig_f.write_text(sig, encoding="utf-8")   # written only after a successful cut
        return out, None
    except Exception as e:
        # 2026-12-10 ($40 Trillion explainer): all 5 pieces failed in 2 s and the log kept only the command's start, so the
        # cause was lost and Remotion drew the whole video (34 min). The log now carries FFmpeg's own error.
        why = getattr(e, "stderr", None) or str(e)
        return None, " ".join(str(why).split())[-300:]


def _slice_sig(data, a, b, pub=None):
    import hashlib
    t0, t1 = a / FPS - 2, (b + 1) / FPS + 2
    part = [x for x in data.get("beats") or [] if float(x["start"]) < t1 and float(x["start"]) + float(x["dur"]) > t0]
    # 12-26 (job 20261226_133645): a clip switched to Chrome's decoder DURING premake's drawing changed every slice of its
    # section; the decoder is how a clip is read, not what the slice shows
    part = [dict(x, bgs=[{k: v for k, v in bg.items() if k != "decoder"} for bg in x["bgs"]]) if isinstance(x.get("bgs"), list) else x
            for x in part]
    key = json.dumps({"a": a, "b": b, "w": W, "h": H, "fps": FPS, "beats": part,
                      **({"media": _media_fp(part, pub)} if pub is not None else {})}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def drawn_pieces(data, total):
    return [(a, b) for a, b, k in pieces(data, total) if k == "drawn"]


def predraw(data, total, render_drawn, wd, log=print):
    """PLAN stage: every drawn piece rendered now (render_drawn = the Remotion piece renderer) and kept as
    wd/drawn_<a>_<b>_<sig>.mp4. -> {(a, b): file}"""
    wd = Path(wd); wd.mkdir(parents=True, exist_ok=True)
    want = drawn_pieces(data, total)
    pub = Path(wd).parent / "public"   # #6 12-30: the key follows the files the slice shows
    have = {ab: wd / f"drawn_{ab[0]:06}_{ab[1]:06}_{_slice_sig(data, *ab, pub)}.mp4" for ab in want}
    todo = [ab for ab, f in have.items() if not media.ok(f, 0.1)]
    t0 = time.time()
    if todo:
        got = render_drawn(todo) or {}
        for ab in todo:
            if ab in got and media.ok(got[ab], 0.1):
                import shutil; shutil.copy2(got[ab], have[ab])
    done = {ab: f for ab, f in have.items() if media.ok(f, 0.1)}
    log(f"  plan stage: {len(done)}/{len(want)} drawn piece(s) pre-drawn ({sum(b - a + 1 for a, b in done) / FPS:.0f}s of cards and "
        f"drawings; {len(todo)} rendered now in {time.time() - t0:.0f}s)")
    return done


def from_plan(data, wd, log=print):
    """ASSEMBLY: render_drawn that only reads the plan stage's pieces (the same slice of the same timeline). Never renders."""
    wd = Path(wd)
    def get(ranges):
        out = {}
        for ab in ranges:
            f = wd / f"drawn_{ab[0]:06}_{ab[1]:06}_{_slice_sig(data, *ab, wd.parent / 'public')}.mp4"
            if media.ok(f, 0.1): out[ab] = f
        log(f"  {len(out)}/{len(ranges)} drawn piece(s) taken from the plan stage")
        return out
    return get
