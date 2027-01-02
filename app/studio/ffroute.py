"""FFmpeg-first rendering (owner spec 2027-01-02: "remove Remotion from the critical path").

Remotion (a headless Chrome per piece) is OFF by default (cfg remotion_enabled). Every shot a timeline holds is turned into
something FFmpeg cuts on its own, in the PLANNING stage (cached, so assembly only reads files):

  stock / AI / supplied MP4       -> played as it is (loops: the forward-and-back copy, stream-looped)
  still, chart, slide, card       -> one MP4 of the still with a rigid camera move (camera_moves.render_path: OpenCV + FFmpeg)
  headline and other graphic shots-> a card over the nearest picture (cards.py) -> the still route
  layers                          -> the first layer as a still
  insets / framed windows / quote -> the plain picture (Remotion-only extras, dropped with a log line)
  overlays (stat, hook, compare,   -> a PNG panel (PIL) faded in and out by FFmpeg, in the lower part of the frame
  timeline, quote, icons, cta)

A still whose move can't be rendered stays a still (FFmpeg shows it whole-frame): a suitable picture, never a retry chain.
Remotion runs only when remotion_enabled is set, and never as a fallback for an FFmpeg failure."""
import hashlib
import json
import os
import time
from pathlib import Path

from . import media

OVERLAY_KINDS = ("hook", "stat", "compare", "timeline", "quote", "icons", "cta")
FF_STILL_DIR = "media/ffstill"
GOLD = (255, 200, 61)


def remotion_on(cfg):
    return bool((cfg or {}).get("remotion_enabled", False))


def _dur_of(data):
    """{(bi, i): seconds the shot is on screen, plus the overlap under the next shot}."""
    from .ffassembly import shots, OVERLAP_S
    return {(s["bi"], s["i"]): s["dur"] + OVERLAP_S for s in shots(data)}


def _text_of(g):
    for k in ("text", "title", "headline", "caption", "label", "line"):
        if g.get(k): return str(g[k])
    if g.get("lines"): return " ".join(map(str, g["lines"]))
    return ""


def _move_for(bg, k):
    from .camera_moves import ROTATION
    if bg.get("fit") in ("still", "frame") or bg.get("credit") or bg.get("user"):
        return "whole"   # charts, slides, cards, credited photos, your pictures: the whole picture, a gentle push, nothing cut off
    return ROTATION[k % len(ROTATION)]


def still_mp4(pub, src, secs, move, size, log=print):
    """-> relative path of the still rendered as one rigid camera move of secs (cached by content + move + size + length)."""
    from . import camera_moves
    pub = Path(pub); p = pub / str(src).split("?")[0]
    st = p.stat()
    key = hashlib.sha1(f"{p.resolve()}|{st.st_size}|{st.st_mtime_ns}|{move}|{size}|{secs:.2f}".encode()).hexdigest()[:14]
    rel = f"{FF_STILL_DIR}/{p.stem[:40]}_{key}.mp4"; out = pub / rel
    if media.ok(out, 0.2): return rel
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.stem + ".part.mp4")
    camera_moves.render_path(p, [(move, float(secs))], tmp, size=size, rigid=True)
    if not media.ok(tmp, 0.2): raise RuntimeError("no video written")
    tmp.replace(out)
    return rel


def flatten(data, pub, log=print, size=None, cfg=None, stop=lambda: False):
    """Make every shot of `data` (a Remotion timeline, changed IN PLACE) something FFmpeg cuts on its own. Idempotent and
    cached: the planning stage pays for the still moves, assembly finds them on disk. -> {what: count}."""
    from . import cards
    from concurrent.futures import ThreadPoolExecutor
    pub = Path(pub); W, H = size or (int(data.get("w") or 1920), int(data.get("h") or 1080))
    t0 = time.time(); n = {"cards": 0, "stills": 0, "still_failed": 0, "dropped_extras": 0, "layers": 0}
    beats = data.get("beats") or []
    n["cards"] += cards.cards_over_pictures(data, pub, log, size=(W, H))
    # graphics other than headline cards, and layers: a card / first layer as a still
    for bi, b in enumerate(beats):
        for i, bg in enumerate(b.get("bgs") or []):
            keep = {k: v for k, v in bg.items() if k in ("from", "cut", "legal_fill", "slot", "tag")}
            if bg.get("type") == "layers" and bg.get("layers"):
                b["bgs"][i] = dict(keep, type="image", src=bg["layers"][0], fit=bg.get("fit") or "cover"); n["layers"] += 1
            elif bg.get("type") == "graphic":
                g = bg.get("g") or {}
                text = _text_of(g) or " ".join(str(b.get("vo") or "").split()[:10]) or str(data.get("title") or "")
                near = next((x for x in (b.get("bgs") or []) if x.get("type") in ("image", "video") and x.get("src")), None)
                frame = cards.frame_of(pub / str(near["src"]).split("?")[0], 1.0) if near else None
                k = hashlib.sha1(f"{json.dumps(g, sort_keys=True)[:400]}|{(W, H)}".encode()).hexdigest()[:10]
                out = pub / "media" / "cards" / f"ffcard_{k}.jpg"; out.parent.mkdir(parents=True, exist_ok=True)
                try:
                    if not out.is_file(): cards.title_card(text, frame, out, size=(W, H))
                    b["bgs"][i] = dict(keep, type="image", src=out.relative_to(pub).as_posix(), fit="still", tag=bg.get("tag") or "CARD")
                    n["cards"] += 1
                except Exception as e:
                    log(f"  FFmpeg route: {g.get('kind')} card failed ({str(e)[:80]}); the nearest picture instead")
                    if near: b["bgs"][i] = dict(near, **{"from": bg.get("from", 0)})
            elif bg.get("type") == "video":
                extra = [x for x in ("inset", "framed", "quote") if bg.get(x)]
                for x in extra: bg.pop(x, None)
                if extra: n["dropped_extras"] += 1
                if bg.get("credit") and not bg.get("side_credit"): bg["side_credit"] = bg["credit"]
                if bg.get("rate") is None: bg["rate"] = 1.0 if bg.get("user") else 0.85
    # every still -> a rigid camera-move MP4, three at a time
    dur = _dur_of(data); jobs = []
    for bi, b in enumerate(beats):
        for i, bg in enumerate(b.get("bgs") or []):
            if bg.get("type") == "image" and bg.get("src") and not str(bg["src"]).startswith("http"):
                if bg.get("credit") and not bg.get("side_credit"): bg["side_credit"] = bg["credit"]
                jobs.append((bi, i, bg, dur.get((bi, i), 5.0) + 0.5, _move_for(bg, len(jobs))))

    def one(job):
        bi, i, bg, secs, move = job
        if stop(): return job, None, "cancelled"
        try: return job, still_mp4(pub, bg["src"], secs, move, (W, H), log), ""
        except Exception as e: return job, None, f"{type(e).__name__}: {str(e)[:100]}"
    with ThreadPoolExecutor(max_workers=3) as ex:
        for (bi, i, bg, secs, move), rel, err in ex.map(one, jobs):
            if err == "cancelled": raise RuntimeError("cancelled")
            if not rel:
                n["still_failed"] += 1; log(f"  FFmpeg route: still {bg.get('src')} kept without a move ({err})"); continue
            keep = {k: v for k, v in bg.items() if k in ("from", "cut", "legal_fill", "slot", "tag", "side_credit")}
            beats[bi]["bgs"][i] = dict(keep, type="video", src=rel, rate=1.0, freezeAt=round(secs - 0.1, 3), _ffstill=move)
            n["stills"] += 1
    data["_ff"] = True
    log(f"  FFmpeg route (Remotion off): {n['stills']} still(s) given a camera move, {n['cards']} card(s), {n['layers']} layered shot(s) "
        f"as stills, {n['dropped_extras']} inset/window extra(s) dropped, {n['still_failed']} still(s) shown as they are; "
        f"{time.time() - t0:.0f}s")
    return n


# ---------------------------------------------------------------- overlays (Graphics.tsx kinds) as PNG panels
def _font(size, bold=True):
    from PIL import ImageFont
    for f in (["C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf"] if bold else ["C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf"]) \
            + ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]:
        if os.path.exists(f): return ImageFont.truetype(f, size)
    return ImageFont.load_default()


def _emoji_font(size):
    from PIL import ImageFont
    f = "C:/Windows/Fonts/seguiemj.ttf"
    return ImageFont.truetype(f, size) if os.path.exists(f) else _font(size)


def _wrap(d, text, font, width):
    words, lines, cur = str(text or "").split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if d.textlength(t, font=font) <= width or not cur: cur = t
        else: lines.append(cur); cur = w
    return lines + ([cur] if cur else [])


def _rows(g, W):
    """-> [(text, size, color, font kind)] rows of the panel for this overlay."""
    k = g.get("kind"); s = W / 1920 if W >= 1400 else W / 1080 * 0.9
    big, mid, small = int(86 * s), int(54 * s), int(38 * s)
    if k == "hook":
        return [(" ".join(map(str, g.get("lines") or [])) or _text_of(g), big, (255, 255, 255), "b")]
    if k == "stat":
        try: v = float(g.get("value")); val = f"{v:,.{int(g.get('decimals') or 0)}f}"
        except (TypeError, ValueError): val = str(g.get("value") or "")
        rows = [(f"{g.get('prefix') or ''}{val}{g.get('suffix') or ''}", int(big * 1.25), GOLD, "b"), (str(g.get("label") or ""), mid, (255, 255, 255), "b")]
        return rows + ([(str(g["sub"]), small, (210, 214, 222), "r")] if g.get("sub") else [])
    if k == "compare":
        L, R = g.get("left") or {}, g.get("right") or {}
        rows = [(f"{L.get('icon') or ''} {L.get('head') or ''}".strip(), mid, GOLD, "e"), (str(L.get("body") or ""), small, (255, 255, 255), "r"),
                (str(g.get("badge") or "vs"), small, (210, 214, 222), "b"),
                (f"{R.get('icon') or ''} {R.get('head') or ''}".strip(), mid, GOLD, "e"), (str(R.get("body") or ""), small, (255, 255, 255), "r")]
        return rows + ([(str(g["note"]), small, (210, 214, 222), "r")] if g.get("note") else [])
    if k == "timeline":
        return [(str(g.get("title") or ""), mid, GOLD, "b")] + [(f"{x.get('when') or ''}  {x.get('label') or ''}".strip(), small, (255, 255, 255), "r")
                                                             for x in (g.get("steps") or [])[:5]]
    if k == "quote":
        return [(f"\u201c{g.get('text') or ''}\u201d", mid, (255, 255, 255), "r"), (f"\u2014 {g.get('who') or ''}", small, GOLD, "b")]
    if k == "icons":
        return [(str(g.get("title") or ""), mid, GOLD, "b")] + [(f"{x.get('icon') or ''}  {x.get('label') or ''}".strip(), small, (255, 255, 255), "e")
                                                              for x in (g.get("items") or [])[:5]]
    if k == "cta":
        return [(str(g.get("title") or ""), mid, (255, 255, 255), "b"), (str(g.get("line") or ""), small, (210, 214, 222), "r")] + \
               ([(str(g["badge"]), small, GOLD, "b")] if g.get("badge") else [])
    return [(_text_of(g), mid, (255, 255, 255), "b")]


def overlay_png(g, W, H, wd):
    """A rounded dark panel with the overlay's words (gold accent), as a transparent PNG the width of the frame. -> Path."""
    from PIL import Image, ImageDraw
    key = hashlib.sha1(f"{json.dumps(g, sort_keys=True, ensure_ascii=False)}|{W}x{H}".encode("utf-8")).hexdigest()[:12]
    out = Path(wd) / f"ov_{g.get('kind')}_{key}.png"
    if out.is_file(): return out
    pw = int(W * (0.86 if H > W else 0.62)); pad = int(pw * 0.05)
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    lines = []
    for text, size, color, kind in _rows(g, W):
        if not str(text).strip(): continue
        f = _emoji_font(size) if kind == "e" else _font(size, kind != "r")
        for ln in _wrap(probe, text, f, pw - 2 * pad)[:3]: lines.append((ln, f, color, kind, size))
    if not lines: lines = [(" ", _font(40), (255, 255, 255), "b", 40)]
    gap = int(pad * 0.35)
    ph = 2 * pad + sum(int(sz * 1.18) for *_, sz in lines) + gap * (len(lines) - 1) + int(pad * 0.2)
    im = Image.new("RGBA", (pw, ph), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    d.rounded_rectangle([0, 0, pw - 1, ph - 1], radius=int(pad * 0.8), fill=(10, 14, 24, 215))
    d.rectangle([0, int(pad * 0.8), int(pad * 0.18), ph - int(pad * 0.8)], fill=GOLD + (255,))   # gold rule on the left
    y = pad
    for ln, f, color, kind, size in lines:
        tw = d.textlength(ln, font=f)
        kw = {"embedded_color": True} if kind == "e" else {}
        d.text(((pw - tw) / 2, y), ln, font=f, fill=color + (255,), **kw)
        y += int(size * 1.18) + gap
    out.parent.mkdir(parents=True, exist_ok=True); im.save(out)
    return out


def overlay_spans(data):
    """[(start s, end s, g)] of the overlays to draw (Teaser.tsx timing: up to 4.6 s each, a cta until the next graphic)."""
    out = []
    for b in data.get("beats") or []:
        gs = b.get("graphics") or []
        for n_, g in enumerate(gs):
            gg = g.get("g") or {}
            if gg.get("kind") not in OVERLAY_KINDS: continue
            nxt = gs[n_ + 1]["at"] if n_ + 1 < len(gs) else b["dur"]
            d = (nxt - g["at"]) if gg.get("kind") == "cta" else min(nxt - g["at"], 4.6)
            st = float(b["start"]) + float(g["at"])
            if d > 0.2: out.append((st, st + d, gg))
    return out


def segment(tz, pub, a, e, out, wd, size, log=print):
    """Frames a..e-1 of a finished timeline made by FFmpeg alone (a beat replacement, owner spec 2027-01-02): the timeline
    flattened (cached still moves / cards), the frames cut, then its captions, top tag and progress bar burned as in the full
    video. -> out. Raises on failure (the caller keeps the old frames; no Remotion fallback)."""
    from . import ffassembly
    wd = Path(wd); wd.mkdir(parents=True, exist_ok=True)
    fp = json.loads(json.dumps(tz))
    ffassembly.size(*size)
    try:
        flatten(fp, pub, log, size)
        raw = wd / f"ffseg_{a}_{e}_raw.mp4"
        ffassembly.cut_plain(fp, pub, a, e - 1, raw, log)
        got = ffassembly.dress_span(raw, fp, a / ffassembly.FPS, float(fp.get("total") or 0), out, wd / "dress", log, icons=False)
        if Path(got) != Path(out): Path(raw).replace(out)
        else: Path(raw).unlink(missing_ok=True)
        # exactly e - a frames (the caption pass trims by seconds and can lose the last frame: 642 for 643 on the nickel s1_4)
        exact = wd / f"ffseg_{a}_{e}_exact.mp4"
        media.ff("-i", out, "-vf", f"tpad=stop_mode=clone:stop=10,fps={ffassembly.FPS}", "-frames:v", e - a, "-an", "-c:v", "libx264",
                 "-preset", "veryfast", "-crf", 17, "-pix_fmt", "yuv420p", exact, timeout=900)
        Path(exact).replace(out)
    finally:
        ffassembly.size(1920, 1080)
    return Path(out)
