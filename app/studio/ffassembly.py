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
import json, math, time
from pathlib import Path

from . import media

FPS = 30
W, H = 1920, 1080
SEAM_S = 0.9          # Teaser.tsx SEAM_DISSOLVE_S
OVERLAP_S = 1.0       # Teaser.tsx OVERLAP_S: a shot plays on under the next one
MARGIN_S = 1.0        # a drawing's entrance / exit around its stretch
MIN_PLAIN_S = 4.0     # a plain stretch shorter than this stays in Remotion (a Remotion piece start costs ~3-5 s)
SEAM_STYLES = ["zoom", "whip", "rotate", "flash", "slide", "dissolve"]
XFADE = {"dissolve": "fade", "zoom": "zoomin", "rotate": "fade", "whip": "slideleft", "slide": "slideup", "flash": "fadewhite"}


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
    if bg.get("fit") in ("portal", "frame", "still") and not (bg.get("punch") and bg.get("fit") == "frame"): return True
    return any(bg.get(x) for x in ("inset", "side_credit", "framed", "quote", "loop", "credit", "user"))


def drawn_ranges(data, total):
    """[(a, b)] seconds Remotion must draw, padded and merged."""
    rs = []
    for b in data.get("beats") or []:
        st = float(b["start"])
        gs = b.get("graphics") or []
        for n, g in enumerate(gs):
            nxt = gs[n + 1]["at"] if n + 1 < len(gs) else b["dur"]
            d = (nxt - g["at"]) if (g.get("g") or {}).get("kind") == "cta" else min(nxt - g["at"], 4.6)
            rs.append((st + g["at"], st + g["at"] + d))
        for ic in b.get("icons") or []:
            rs.append((st + ic["at"], st + ic["at"] + ic.get("dur", 1.5)))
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
    return [(a, b, k) for a, b, k in out if b >= a]


# ---------------------------------------------------------------- FFmpeg cut of a plain stretch
def _shot_filter(bg, t0, t1, idx):
    """Input args + filter for one shot shown from its local second t0 to t1 (Background.tsx Vid / cover fit / punch)."""
    L = max(1.0 / FPS, t1 - t0)
    if bg.get("type") == "image":   # (the fallback view only: a still shown whole-frame)
        chain = (f"[{idx}:v]fps={FPS},trim=duration={L:.4f},setpts=PTS-STARTPTS,scale={W}:{H}:force_original_aspect_ratio=increase,"
                 f"crop={W}:{H},setsar=1,format=yuv420p")
        return ["-loop", "1", "-t", f"{L + 1:.3f}", "-i"], chain
    rate = float(bg.get("rate") or 0.85); st = float(bg.get("start") or 0)
    fa = bg.get("freezeAt")
    play = L if fa is None else max(0.0, min(L, float(fa) - t0))
    ss = st + max(0.0, min(t0, float(fa) if fa is not None else t0)) * rate
    chain = f"[{idx}:v]setpts=(PTS-STARTPTS)/{rate:.5f},fps={FPS}"
    if fa is not None:
        chain += f",trim=duration={max(1.0 / FPS, play):.4f},setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration={L + 1:.3f}"
    chain += f",trim=duration={L:.4f},setpts=PTS-STARTPTS"
    p = bg.get("punch")
    chain += f",scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}"
    if p:
        s = float(p.get("s") or 1.0); x = float(p.get("x", 0.5)); y = float(p.get("y", 0.5))
        cw, ch = int(W / s) // 2 * 2, int(H / s) // 2 * 2
        chain += f",crop={cw}:{ch}:{int((W - cw) * x)}:{int((H - ch) * y)},scale={W}:{H}"
    chain += ",setsar=1,format=yuv420p"
    return ["-ss", f"{ss:.3f}", "-i"], chain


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
        args, chain = _shot_filter(s["bg"], lo, hi, n)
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
    flt.append(f"[{last}]trim=end_frame={nfr},setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop=2[v]")
    media.ff(*ins, "-filter_complex", ";".join(flt), "-map", "[v]", "-an", "-frames:v", nfr, "-r", FPS,
             "-c:v", "libx264", "-preset", "veryfast", "-crf", 17, "-pix_fmt", "yuv420p", out, timeout=1800)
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
def assemble(job, data, props_path, total, render_drawn, log=print, stop=lambda: False):
    """Cut the explainer: plain pieces by FFmpeg, drawn pieces by render_drawn([(f0, f1)]) -> {(f0, f1): mp4}, one join with the
    narration and burned captions. -> the joined mp4 (build/_assembly/joined.mp4)."""
    job = Path(job); pub = job / "build" / "public"; wd = job / "build" / "_assembly"; wd.mkdir(parents=True, exist_ok=True)
    ps = pieces(data, total)
    nplain = sum(1 for p in ps if p[2] == "plain"); plain_s = sum(b - a + 1 for a, b, k in ps if k == "plain") / FPS
    log(f"Assembly: {len(ps)} piece(s) - {nplain} plain cut by FFmpeg ({plain_s / 60:.1f} min), "
        f"{len(ps) - nplain} drawn by Remotion ({(total - plain_s) / 60:.1f} min)")
    files, failed_plain = {}, []
    t0 = time.time()
    for a, b, k in ps:
        if k != "plain": continue
        if stop(): raise RuntimeError("cancelled")
        out = wd / f"plain_{a:06}_{b:06}.mp4"
        try:
            if not (media.ok(out, 0.1) and abs(media.dur(out) - (b - a + 1) / FPS) < 0.2): cut_plain(data, pub, a, b, out, log)
            files[(a, b)] = out
        except Exception as e:
            log(f"  plain piece {a}-{b}: FFmpeg failed ({' '.join(str(e).split())[:160]}); Remotion draws it instead")
            failed_plain.append((a, b))
    log(f"  FFmpeg cut {len(files)} plain piece(s) in {time.time() - t0:.0f}s")
    want = [(a, b) for a, b, k in ps if k == "drawn"] + failed_plain
    if want:
        try:
            files.update(render_drawn(want))
        except Exception as e:
            log(f"  Remotion failed on drawn piece(s) ({' '.join(str(e).split())[:200]}); FFmpeg cuts their plain pictures")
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
    media.ff("-f", "concat", "-safe", 0, "-i", lst, "-i", pub / (data.get("audio") or "voice.wav"), "-map", "0:v", "-map", "1:a",
             "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", 17, "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "320k",
             "-t", f"{total:.3f}", "-movflags", "+faststart", joined, timeout=7200)
    if abs(media.dur(joined) - total) > 1.0: raise RuntimeError(f"joined video is {media.dur(joined):.1f}s, expected {total:.1f}s")
    log(f"  one FFmpeg join + {n} caption event(s) burned in {time.time() - t1:.0f}s")
    return joined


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
