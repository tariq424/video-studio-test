"""Opening title card and closing end card for explainers (owner, 2026-11-29: "there used to be a hook at the start ... end cards";
the design follows the Flow factory's cards.py, kept self-contained here).

  title_card: the title over the hook's FIRST PICTURE, blurred and darkened (a gold rule under it) - on screen ~3 s, then the
              hook's pictures take over while the hook is still being spoken (it used to be a black card over the whole hook)
  end_card:   the title and a Subscribe pill on the left over the last picture, blurred; the right half stays clear for
              YouTube's end-screen elements
Faceless channel: no person's or owner's name is ever drawn on a card."""
import os
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 1920, 1080
FONTS = ["C:/Windows/Fonts/georgiab.ttf", "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/segoeuib.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]


def _font(size):
    for f in FONTS:
        if os.path.exists(f):
            return ImageFont.truetype(f, size)
    return ImageFont.load_default()


def _wrap(d, text, font, width):
    words, lines, cur = str(text or "").split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if d.textlength(t, font=font) <= width: cur = t
        else:
            if cur: lines.append(cur)
            cur = w
    return lines + [cur] if cur else lines


def frame_of(path, at=1.0):
    """A still for a card: the picture itself, or one frame of a clip (written next to it as <stem>_card.jpg). -> Path or None."""
    p = Path(path) if path else None
    if not p or not p.is_file(): return None
    if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"): return p
    out = p.with_name(p.stem + "_card.jpg")
    try:
        from . import media
        ff = media._bin("ffmpeg")
    except Exception:
        ff = "ffmpeg"
    subprocess.run([ff, "-y", "-v", "error", "-ss", str(at), "-i", str(p), "-frames:v", "1", str(out)], capture_output=True, timeout=60)
    return out if out.is_file() else None


def _lift(im, floor=60):
    """owner 2026-12-14 (a card is NEVER black): a dark picture blended toward the card's shade came out near black (mean luma
    15-25); lift it until its mean luma is at least `floor`."""
    from PIL import Image, ImageEnhance, ImageStat
    lum = lambda x: ImageStat.Stat(x.convert("L")).mean[0]
    if im.mode not in ("RGB", "RGBA"): im = im.convert("RGB")
    m = lum(im)
    if m >= floor: return im
    if m >= 4: im = ImageEnhance.Brightness(im).enhance(min(6.0, floor / m)); m = lum(im)
    if m < floor:   # 2026-12-14 (review VS-006): black or near-black - scaling keeps 0 at 0, so blend in a lit slate tone
        tone = Image.new(im.mode, im.size, (58, 70, 92) + ((255,) if im.mode == "RGBA" else ()))
        a = min(1.0, (floor - m) / max(1.0, lum(tone) - m) + 0.02)
        im = Image.blend(im, tone, a)
    return im


def _bg(still, size=None):
    W, H = size or (globals()['W'], globals()['H'])
    if still and Path(still).is_file():
        try:
            im = Image.open(still).convert("RGB")
            r = max(W / im.width, H / im.height)
            im = im.resize((int(im.width * r + 1), int(im.height * r + 1)))
            x, y = (im.width - W) // 2, (im.height - H) // 2
            im = im.crop((x, y, x + W, y + H)).filter(ImageFilter.GaussianBlur(18))
            return _lift(Image.blend(im, Image.new("RGB", (W, H), (8, 10, 14)), 0.55))
        except Exception:
            pass
    return _abstract(W, H)


def _abstract(W, H, seed=None):
    """Owner 2026-12-09: a card never sits on pitch black. With no picture at all: a deep two-colour gradient with soft light
    blooms (blurred), so the words always have something behind them."""
    import random
    rnd = random.Random(seed)
    pal = [((18, 52, 86), (92, 38, 110)), ((12, 70, 72), (30, 40, 110)), ((90, 44, 24), (40, 26, 80)), ((24, 60, 40), (20, 50, 100))]
    a, b = rnd.choice(pal)
    w, h = 64, 36
    g = Image.new("RGB", (w, h))
    px = g.load()
    for y in range(h):
        for x in range(w):
            t = (x / w * 0.65 + y / h * 0.35)
            px[x, y] = tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))
    im = g.resize((W, H), Image.BICUBIC)
    glow = Image.new("RGB", (W, H), (0, 0, 0)); d = ImageDraw.Draw(glow)
    for _ in range(5):
        r = rnd.randint(H // 6, H // 2); x, y = rnd.randint(0, W), rnd.randint(0, H)
        c = tuple(min(255, int(v * 1.8)) for v in rnd.choice((a, b)))
        d.ellipse((x - r, y - r, x + r, y + r), fill=c)
    glow = glow.filter(ImageFilter.GaussianBlur(H // 8))
    return Image.blend(im, glow, 0.35)


def _lower_third(d, W, H, text, y=None):
    """A small credit line in the lower third, inside the 8% safe area, on a dark band so it reads over any picture."""
    if not text: return
    f = _font(30 if W > H else 34)
    lines = _wrap(d, text, f, int(W * 0.84))[:2]
    x = int(W * 0.08); y = y if y is not None else int(H * 0.80)
    w = max(d.textlength(ln, font=f) for ln in lines)
    d.rounded_rectangle([x - 20, y - 12, x + w + 20, y + 44 * len(lines) + 4], radius=12, fill=(10, 14, 22))
    for ln in lines:
        d.text((x, y), ln, font=f, fill=(230, 224, 214)); y += 44


def _fit(d, text, size, width, most, floor=0.6, log=print):
    """(font, lines) with every word of text on at most `most` lines: the font shrinks (to floor x size), then one more line
    is allowed, before anything is dropped - and a drop is logged. 141425's end card lost 'Machines' to a hard 3-line cut."""
    k = 1.0
    while True:
        f = _font(max(10, int(size * k))); lines = _wrap(d, text, f, width)
        if len(lines) <= most: return f, lines
        if k <= floor + 1e-9: break
        k -= 0.05
    if len(lines) <= most + 1:
        log(f"  card: '{str(text)[:60]}' needs a {most + 1}th line at {k:.2f}x"); return f, lines
    log(f"  card: '{str(text)[:60]}' does not fit {most + 1} lines at {k:.2f}x - words dropped (the card scan flags it)")
    return f, lines[:most + 1]


def _lines_note(out, text, lines):
    """<card>.lines.json: the title and the lines actually drawn (beat_smoke checks no word was dropped)."""
    import json
    try: Path(str(out) + ".lines.json").write_text(json.dumps({"title": str(text or ""), "lines": list(lines)}), encoding="utf-8")
    except OSError: pass


def title_card(title, still, out, subtitle="", size=None, credit="", scale=1.0):
    """scale < 1 (Grok 12-16, smoke repair card-text-edge): smaller text, wider margins."""
    W, H = size or (globals()["W"], globals()["H"])
    im = _bg(still, (W, H))
    d = ImageDraw.Draw(im)
    _lower_third(d, W, H, credit)
    fs = _font(int(44 * scale))
    margin = (360 if W > H else 160) + int((1 - scale) * W * 0.5)
    f, lines = _fit(d, title, int(96 * scale), W - margin, 3 if W > H else 6)
    sub = _wrap(d, subtitle, fs, W - 500)[:2] if subtitle else []
    step = int(getattr(f, "size", 96 * scale) * 1.25)
    y = H // 2 - len(lines) * step // 2 - len(sub) * 30
    for ln in lines:
        d.text(((W - d.textlength(ln, font=f)) / 2, y), ln, font=f, fill=(244, 239, 230))
        y += step
    d.line([(W // 2 - 120, y + 20), (W // 2 + 120, y + 20)], fill=(214, 180, 106), width=4)
    y += 60
    for ln in sub:
        d.text(((W - d.textlength(ln, font=fs)) / 2, y), ln, font=fs, fill=(214, 180, 106))
        y += 58
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    im.save(out, quality=94); _lines_note(out, title, lines)
    return Path(out)


def end_card(title, still, out, scale=1.0):
    im = _bg(still)
    d = ImageDraw.Draw(im)
    x = 140 + int((1 - scale) * 400)
    f3 = _font(int(52 * scale))
    f1, lines = _fit(d, title, int(64 * scale), int((W // 2 - 200) * scale), 3)
    y = 300
    for ln in lines:
        d.text((x, y), ln, font=f1, fill=(244, 239, 230))
        y += int(getattr(f1, "size", 64 * scale) * 1.25)
    y += 40
    label = "Subscribe"
    tw = d.textlength(label, font=f3)
    d.rounded_rectangle([x, y, x + tw + 90, y + 96], radius=48, fill=(204, 0, 0))
    d.text((x + 45, y + 18), label, font=f3, fill=(255, 255, 255))
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    im.save(out, quality=94); _lines_note(out, title, lines)
    return Path(out)


def stage_frame(out_dir, size, key, log=print):
    """Owner 2026-12-14 ("a card must NEVER be black"): an abstract STAGE pattern frame to put a card's words over when the video
    has no picture to blur. -> Path of a still, or None (the caller's own gradient, _abstract, then stands in)."""
    try:
        from . import config, stage_rung
        cfg = config.load()
        if not cfg.get("card_stage_bg", True): return None
        out = Path(out_dir) / f"_card_bg_{key}.mp4"; out.parent.mkdir(parents=True, exist_ok=True)
        clip = out if out.is_file() and out.stat().st_size > 10000 else stage_rung.render_pattern(
            cfg, out, int(size[0]), int(size[1]), 3.0, None, log, f"{key}_card")
        return frame_of(clip) if clip else None
    except Exception as e:
        log(f"  STAGE card background failed ({str(e)[:80]}); a lit gradient instead")
        return None


def cards_over_pictures(data, pub, log=print, size=None):
    """Owner 2026-12-08: the worst case is the card's words over a picture, never a black card with an emoji. Every drawn
    headline card in a timeline becomes the same words over the nearest picture of the video (blurred, darkened; the
    camera move still runs over it). Owner 2026-12-14: a card with no picture anywhere goes over an abstract STAGE pattern
    (else a lit gradient) - never the drawn card on black. -> number replaced."""
    pub = Path(pub); beats = data.get("beats") or []
    flat = [(bi, i, bg) for bi, b in enumerate(beats) for i, bg in enumerate(b.get("bgs") or [])]
    pics = [(bi, i, bg) for bi, i, bg in flat if bg.get("type") in ("image", "video") and bg.get("src")
            and not str(bg["src"]).startswith("http") and (pub / str(bg["src"]).split("?")[0]).is_file()
            and not str(bg.get("tag") or "").upper().startswith("SOURCE") and not bg.get("quote")]
    n = 0
    for bi, i, bg in flat:
        g = bg.get("g") or {}
        if bg.get("type") != "graphic" or g.get("kind") != "headline" or not g.get("text"): continue
        if beats[bi].get("id") in ("end", "cold_open"): continue
        near = min(pics, key=lambda p: (abs(p[0] - bi), abs(p[1] - i)), default=None)
        frame = frame_of(pub / str(near[2]["src"]).split("?")[0], 1.0) if near else None
        import hashlib
        key = hashlib.sha1(f"{g.get('text')}|{g.get('sub')}|{near[2]['src'] if near else ''}|{size}".encode()).hexdigest()[:10]
        if not frame: frame = stage_frame(pub / "media" / "cards", size or (W, H), key, log)   # None -> the lit gradient
        out = pub / "media" / "cards" / f"card_{key}.jpg"
        try:
            if not out.is_file(): title_card(g.get("text") or "", frame, out, g.get("sub") or "", size=size)
        except Exception as e:
            log(f"  card over a picture failed ({str(e)[:80]}); the drawn card stays"); continue
        keep = {k: v for k, v in bg.items() if k in ("from", "cut", "legal_fill", "slot")}
        beats[bi]["bgs"][i] = dict(keep, type="image", src=out.relative_to(pub).as_posix(), fit="still", tag=bg.get("tag") or "CARD")
        n += 1
    if n: log(f"  {n} card(s) drawn over a picture of the video (never a black card)")
    return n
