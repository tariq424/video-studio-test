"""Long explainer rendered with the Short's architecture (Remotion `Teaser` composition at 1920x1080): one timeline built from
the actual narration. Replaces the ffmpeg section-stitching (assemble.py), whose separate timelines drifted: captions with one
static highlight, the end card inside the last narration slot, audio trimmed to the stitched video, frames lost when an
illustration clip's colour range differed.

  - section timeline = LEAD + narration (actual wav length) + TAIL; the video length is the sum, never a fixed target
  - word times from faster-whisper on each section's narration (captions.word_times, as for the Short) -> the same karaoke
    Captions component as the Short (the spoken word lights up)
  - emoji icons above the caption (captions.pick_emojis), as before but drawn by Remotion
  - visuals laid out on word boundaries; stock / motion clips slowed to fill their slot, then held (never black)
  - end card = its own beat AFTER the narration (no captions, nothing else), "Thanks for watching" + attribution
  - guaranteed visual: a missing file, a failed chart or a near-black frame becomes a branded card (gradient + text), never black
Media are hard-linked into build/public (no copies), audio = the narration with the same padding, loudness-normalised."""
import json, os, re, shutil, subprocess, time
from pathlib import Path
from . import media, config, gpu_lock, captions as C

LEAD, TAIL, END_SECS = 0.4, 0.8, 5.0
TITLE_SECS = 3.0   # owner 2026-11-29: the title card is on screen ~3 s, then the hook's own pictures (it used to fill a hook slot)
W, H = 1920, 1080


def _link(src, pub, sub):
    """Hard-link (or copy) a job file into build/public/<sub>/ -> path relative to public."""
    src = Path(src); d = pub / sub; d.mkdir(parents=True, exist_ok=True)
    dst = d / src.name
    for a, b in ((src, dst), (Path(str(src) + ".lines.json"), Path(str(dst) + ".lines.json"))):   # + a card's drawn lines
        if b.exists() or (a is not src and not a.exists()): continue
        try: os.link(a, b)
        except Exception: shutil.copy2(a, b)
    return f"{sub}/{src.name}"


def _luma_image(p):
    """Mean brightness, or 0 for an image with no content at all (flat colour, std-dev < 3: an empty chart)."""
    try:
        from PIL import Image, ImageStat
        st = ImageStat.Stat(Image.open(p).convert("L").resize((96, 54)))
        return 0.0 if st.stddev[0] < 3 else st.mean[0]
    except Exception: return 0.0


def _luma_video(p, t):
    try:
        r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", str(p), "-frames:v", "1", "-vf", "scale=32:18,format=gray",
                            "-f", "rawvideo", "-"], capture_output=True, timeout=60)
        return sum(r.stdout) / max(1, len(r.stdout))
    except Exception: return 0.0


# 2026-12-09 (job 20261209_164758): a 32x18 brightness average called a dark-mode diagram (thin white lines on black, the
# FFmpeg pipeline the narration explains) "black" and 6 shots became cards. A frame is black only when it is dark AND has no
# detail: edges are counted on a 320x180 copy, so thin lines and small text count as content.
EDGE_MIN = 0.004   # share of pixels on an edge: a dark UI / diagram is ~0.02+, a black or fade frame ~0


def _detail(im):
    """Share of pixels on a visible edge (PIL grey image). -> 0..1"""
    from PIL import ImageFilter
    h = im.filter(ImageFilter.FIND_EDGES).histogram()
    return sum(h[29:256]) / max(1, sum(h[:256]))


def _blank_image(p):
    """True for a picture with nothing to see: dark (mean < 6) and no edges, or one flat colour."""
    try:
        from PIL import Image, ImageStat
        im = Image.open(p).convert("L").resize((320, 180))
        st = ImageStat.Stat(im)
        if st.stddev[0] < 3: return True
        return st.mean[0] < 6 and _detail(im) < EDGE_MIN
    except Exception: return True


def _blank_video(p, d):
    """True only when every sampled frame (25/50/75 %) is blank - a fade at one point never condemns a clip."""
    from PIL import Image
    for f in (0.25, 0.5, 0.75):
        try:
            r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{d * f:.2f}", "-i", str(p), "-frames:v", "1", "-vf",
                                "scale=320:180,format=gray", "-f", "rawvideo", "-"], capture_output=True, timeout=60)
            if len(r.stdout) < 320 * 180: continue
            im = Image.frombytes("L", (320, 180), r.stdout[:320 * 180])
            from PIL import ImageStat
            if ImageStat.Stat(im).mean[0] >= 6 or _detail(im) >= EDGE_MIN: return False
        except Exception: continue
    return True


def _card(text, kicker=""):
    """The drawn headline card (HeadlineBackdrop): only if even a picture card cannot be written (see _fallback_card)."""
    return {"type": "graphic", "g": {"kind": "headline", "kicker": kicker, "text": text[:90], "sub": ""}}


def _fallback_card(job, pub, v, s, slot, log, text, why):
    """Owner 2026-12-09: a card never has a pitch-black background. The words go over, in order: a blurred copy of the previous
    picture in this section (our own; another creator's frame only outside legal mode), an abstract STAGE pattern made for
    this slot, then cards' own abstract gradient. The drawn card only if no picture can be written at all."""
    from . import cards
    frame, how = _backdrop(job, v, s, slot, log)
    try:
        out = job / "charts" / f"_card_{v.get('id')}.jpg"
        cards.title_card(text[:90], frame, out)
    except Exception as e:
        log(f"  {v.get('id')}: {why} -> drawn card (picture card failed: {str(e)[:80]})"); return _card(text)
    log(f"  {v.get('id')}: {why} -> card over {how}")
    return {"type": "image", "src": _link(out, pub, "charts"), "fit": "still", "tag": v.get("tag") or "CARD"}


def _backdrop(job, v, s, slot, log, stage=True):
    """-> (still or None, how): what a card or chart sits on, never pitch black (see _fallback_card for the order)."""
    from . import cards
    own = job / v["chart_bg"] if v.get("chart_bg") else None   # a chart beat's own picture (conveyor.chart_pictures)
    if own and own.is_file(): return own, "its own picture, blurred"
    vis = s.get("visuals", []); i = next((k for k, x in enumerate(vis) if x is v), len(vis))
    mine = lambda x: x is not v and not x.get("g") and not x.get("source_visual") and not (x.get("stock_src") == "source")
    order = list(reversed(vis[:i])) + vis[i + 1:]
    still = next((m for m in (slot_media(job, x) for x in order if mine(x)) if m), None)
    if still and still.suffix.lower() == ".mp4" and _blank_video(still, media.dur(still) or 1.0): still = None
    how = "the previous picture, blurred"
    if not still:
        snap = job / "build" / "director" / str(v.get("id")) / "backup_snapshot.jpg"
        from . import roadmap
        if snap.is_file() and not roadmap._legal(job): still = snap
    frame = cards.frame_of(still) if still else None
    if not frame: how = "an abstract gradient"
    return frame, how


def _lit_chart(job, pub, v, s, slot, log):
    """Grok Bot's review 2026-12-15 (job 20261212_222706: 20 of 113 slots 87-96% dark): a chart is never drawn on the old
    near-black #0d1117 page. It is drawn see-through and laid over the backdrop a card would get (the section's previous
    picture blurred, else a STAGE pattern, else a lit gradient), on a translucent panel so it stays readable.
    -> the slot, or None (the caller keeps the plain chart)."""
    from . import charts
    spec = v.get("chart")
    if not spec or not config.load().get("chart_lit_backdrop", True): return None
    try:
        frame, how = _backdrop(job, v, s, slot, log, stage=False)   # no STAGE render per chart: picture or gradient
        out = job / "charts" / f"_lit_{v.get('id')}.jpg"
        charts.over_backdrop(spec, frame, out, (W, H))
        log(f"  {v.get('id')}: chart over {how}")
        return {"type": "image", "src": _link(out, pub, "charts"), "fit": "still",
                **({"tag": v["chart_bg_tag"]} if v.get("chart_bg_tag") and how.startswith("its own") else {})}
    except Exception as e:
        log(f"  {v.get('id')}: lit chart failed ({str(e)[:100]}); plain chart")
        return None


def section_words(cfg, job, s, log):
    """[(word, start, end)] for the section's narration (cached), and its caption groups with emoji (as the old explainer)."""
    d = job / "captions"; d.mkdir(exist_ok=True); f = d / f"words_{s['id']}.json"
    if f.exists(): wt = [tuple(x) for x in json.loads(f.read_text(encoding="utf-8"))]
    else:
        import unicodedata
        from . import tts as _t; text = _t.ascii_text(s["vo"])   # dashes keep words apart (2026-11-20)
        wt = C.word_times(job / "voice" / f"{s['id']}.wav", text); f.write_text(json.dumps(wt), encoding="utf-8")
    cf = d / f"icons_{s['id']}.json"
    if cf.exists(): groups = json.loads(cf.read_text(encoding="utf-8"))
    else:
        groups = C.groups(wt)
        try: groups = C.pick_emojis(cfg, groups, log)
        except Exception as e: log(f"  emoji pick failed for {s['id']} ({str(e)[:80]})")
        cf.write_text(json.dumps(groups, ensure_ascii=False), encoding="utf-8")
    return wt, groups


def _bounds(wt, n, D):
    """n visual slots over the section, cut on word starts near equal time splits."""
    starts = [LEAD + a for _, a, _ in wt] or [0.0]
    b = [0.0]
    for i in range(1, n):
        target = D * i / n
        cand = min(starts, key=lambda x: abs(x - target)) if starts else target
        b.append(max(b[-1] + 0.8, cand))
    b.append(D)
    if b[-2] >= D - 0.5: b = [D * i / n for i in range(n + 1)]   # degenerate (few words): even split
    return b


def slot_bounds(wt, vis, D, first=False, log=None, sid=""):
    """The section's slot boundaries. Grok 12-16 (job 141425: thin() kept 5 of s3's 12 pictures and EQUAL slots put the torpor
    shot under the tongue lines): visuals that carry "span" [a, b] (fractions of the section's words, set by conveyor.thin)
    run from the start of their own line to the start of the next kept picture's line; otherwise the older equal split."""
    lo = 1 if (first and vis and vis[0].get("id") == "_title") else 0
    spans = [v.get("span") for v in vis[lo:]]
    if not wt or not spans or any(not (isinstance(x, (list, tuple)) and len(x) == 2) for x in spans):
        if log and any(isinstance(x, (list, tuple)) for x in spans):   # Grok 12-16: a quiet fallback hides the bug it guards
            log(f"  slots: {sid or 'section'} falls back to the equal split ({'no word times' if not wt else 'a picture without a span'})")
        bnd = _bounds(wt, len(vis), D)
        if first and len(vis) > 1 and bnd[1] > TITLE_SECS:   # the title for ~3 s, then the hook's pictures share the rest
            n = len(vis)
            bnd = [0.0, TITLE_SECS] + [TITLE_SECS + (D - TITLE_SECS) * k / (n - 1) for k in range(1, n - 1)] + [D]
        return bnd
    starts = [LEAD + a for _, a, _ in wt]; n = len(starts)
    b = [0.0] + ([min(TITLE_SECS, D / 2)] if lo else [])
    for k in range(1, len(spans)):
        i = min(n - 1, max(0, int(round(float(spans[k][0]) * n))))
        b.append(max(b[-1] + 0.8, starts[i]))
    b.append(D)
    if len(b) >= 2 and b[-2] >= D - 0.5:   # degenerate: the older split
        if log: log(f"  slots: {sid or 'section'} falls back to the equal split (spans crowd the end of the narration)")
        return _bounds(wt, len(vis), D)
    return b


MIN_RATE = 0.6   # the slowest a clip is played (Teaser rate floor); past that it freezes


def playable(job, v):
    """How long a visual can fill without freezing: a source clip its own length (+0.4 s), another clip its length at MIN_RATE,
    an edited slot its edited length; a still, chart or graphic has no limit (None)."""
    if v.get("edit_bgs"): return None
    if v.get("g") or v.get("chart") or v.get("type") == "chart": return None
    m = slot_media(job, v)
    if not m or Path(m).suffix.lower() != ".mp4": return None
    if picture_of(job, v): return None   # a picture rung's still is shown with camera moves, not its drift clip
    d = media.dur(m) or 0
    if d <= 0: return None
    return d + 0.4 if v.get("stock_src") == "source" else d / MIN_RATE


def fill_slots(D, caps):
    """Share D seconds over visuals in order: an even share each, a visual with a limit (caps[i], None = none) gets at most its
    limit and the rest is shared among the others. -> (lengths, seconds no visual could fill). Leftover time (every visual at its
    limit) is spread in proportion to the limits, so the holds are short and even instead of one long freeze."""
    n = len(caps); out = [0.0] * n; free = list(range(n)); left = float(D)
    while free:
        share = left / len(free)
        capped = [i for i in free if caps[i] is not None and caps[i] < share]
        if not capped:
            for i in free: out[i] = share
            return out, 0.0
        for i in capped:
            out[i] = caps[i]; left -= caps[i]; free.remove(i)
    tot = sum(out) or 1.0
    return [x + left * x / tot for x in out], left


PICTURE_RUNGS = ("ai_image", "chatgpt_chain", "cloud", "wangp", "static_image")


def picture_of(job, v):
    """owner 2026-11-29: the still a picture rung made for this slot (it was animated into a slow drift clip; the explainer now
    shows the still itself with real camera moves, cut into sub-shots). -> Path or None."""
    p = v.get("picture")
    if p and (job / p).is_file(): return job / p
    if v.get("director_rung") in PICTURE_RUNGS or str(v.get("tag") or "").upper() in ("AI_IMAGE", "CHATGPT_CHAIN", "CLOUD", "WANGP", "STATIC_IMAGE"):
        got = sorted((x for x in (job / "imagegen").glob(f"qcfix_{v['id']}_*.jpg") if not x.name.startswith("chk_")),
                     key=lambda x: x.stat().st_mtime) if (job / "imagegen").is_dir() else []
        if got: return got[-1]
    return None


def slot_media(job, v):
    """The picture (or clip) a slot shows, for a card's background. -> Path or None."""
    for p in (picture_of(job, v), job / "stills" / f"{v.get('id')}.jpg", job / v["stock"] if v.get("stock") else None,
              job / "motion" / f"{v.get('id')}.mp4"):
        if p and Path(p).is_file(): return Path(p)
    return None


def _cards(job, plan, log):
    """The title card over the hook's first picture and the end card over the last one (studio/cards.py). -> (title, end) rel paths."""
    from . import cards
    vis = [v for s in plan["sections"] for v in s.get("visuals", [])]
    first = next((m for m in (slot_media(job, v) for v in vis[:4]) if m), None)
    last = next((m for m in (slot_media(job, v) for v in reversed(vis[-4:])) if m), None)
    out = []
    from . import source_visuals
    try: credit = source_visuals.based_on(job)   # Grok 12-16: on-screen credit of the original (not own_source)
    except Exception: credit = ""
    try:
        cards.title_card(plan.get("title") or "", cards.frame_of(first), job / "charts" / "_title_card.jpg", plan.get("subtitle") or "",
                         credit=credit)
        out.append("charts/_title_card.jpg")
    except Exception as e:
        log(f"  title card over the first picture failed ({str(e)[:80]}); the plain title is used"); out.append("")
    try:
        cards.end_card(plan.get("title") or "", cards.frame_of(last, 2.0), job / "charts" / "_end_card.jpg")   # owner 11-18: no source on the end card
        out.append("charts/_end_card.jpg")
    except Exception as e:
        log(f"  end card failed ({str(e)[:80]}); the plain end card is used"); out.append("")
    return out


def remake_card(job, plan, which, out, scale=0.8):
    """Grok 12-16 (smoke repair, card-text-edge): the title or end card drawn again with smaller text inside the safe margins,
    over the same picture _cards used. -> out"""
    from . import cards, source_visuals
    job = Path(job)
    vis = [v for s in plan["sections"] for v in s.get("visuals", [])]
    if which == "title":
        first = next((m for m in (slot_media(job, v) for v in vis[:4]) if m), None)
        try: credit = source_visuals.based_on(job)
        except Exception: credit = ""
        return cards.title_card(plan.get("title") or "", cards.frame_of(first), out, plan.get("subtitle") or "", credit=credit,
                                scale=scale)
    last = next((m for m in (slot_media(job, v) for v in reversed(vis[-4:])) if m), None)
    return cards.end_card(plan.get("title") or "", cards.frame_of(last, 2.0), out, scale=scale)


def _credit_source(job, v, bg):
    """A clip of someone else's video carries a small side credit while it plays (source_visuals.side_credit)."""
    if v.get("clip_credit") and v.get("stock"):   # a free-licence clip (Wikimedia Commons, DVIDS): its author and licence
        bg["side_credit"] = v["clip_credit"]; return
    if v.get("stock_src") == "source" or str(v.get("tag") or "").startswith("SOURCE"):
        from . import source_visuals
        c = source_visuals.side_credit(job)
        if c:
            bg["side_credit"] = c
            if _portal_on():   # owner 2026-12-04: someone else's clip plays in its own framed window, credit chip bottom-left
                bg["fit"] = "portal"; bg.pop("credit", None)
                a = aspect_of(job / v["stock"]) if v.get("stock") else 0
                if a: bg["aspect"] = round(a, 4)


def aspect_of(path):
    """width / height of a picture or clip (0 when unknown) - the portal window takes the clip's own shape, never stretched."""
    try:
        path = Path(path)
        if path.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
            from PIL import Image
            with Image.open(path) as im: return im.width / im.height
        import cv2
        c = cv2.VideoCapture(str(path)); w = c.get(cv2.CAP_PROP_FRAME_WIDTH); h = c.get(cv2.CAP_PROP_FRAME_HEIGHT); c.release()
        return float(w) / float(h) if w > 0 and h > 0 else 0.0
    except Exception:
        return 0.0


def _portal_on():
    try: return bool(config.load().get("source_portal", True))
    except Exception: return True


def _card_over_picture(job, pub, v, s, log):
    """Owner 2026-12-08: the worst case is the card's words over a picture, never a black card with an emoji. The picture: another
    of our pictures in the same section, else (outside legal mode) the beat's ready source still (roadmap.prefetch_backups). -> bg or None
    (no picture anywhere: the drawn card stays)."""
    if not config.load().get("card_over_picture", True): return None
    from . import cards
    # our own pictures of the section first; the source still only outside legal mode (another creator's frame)
    still = next((m for m in (slot_media(job, x) for x in s.get("visuals", [])
                              if x is not v and not x.get("g") and not x.get("source_visual")) if m), None)
    snap = job / "build" / "director" / str(v.get("id")) / "backup_snapshot.jpg"
    if not still and snap.is_file():
        from . import roadmap
        if not roadmap._legal(job): still = snap
    frame = cards.frame_of(still) if still else None
    if not frame: return None
    try:
        g = v["g"]; out = job / "charts" / f"_card_{v.get('id')}.jpg"
        cards.title_card(g.get("text") or "", frame, out, g.get("sub") or "")
    except Exception as e:
        log(f"  {v.get('id')}: card over a picture failed ({str(e)[:80]}); the drawn card stays"); return None
    return {"type": "image", "src": _link(out, pub, "charts"), "fit": "still", "tag": v.get("tag") or "CARD"}


def _visual_bg(job, pub, v, slot, s, log):
    """One visual -> a Teaser background, or the branded card."""
    title = s.get("title") or ""
    if v.get("card") and (job / v["card"]).is_file():   # the designed title card
        return {"type": "image", "src": _link(job / v["card"], pub, "charts"), "fit": "still"}
    if v.get("g") and not v.get("edit_clip"):   # illustration / silhouette / card / simulation: drawn live
        if (v["g"] or {}).get("kind") == "headline":
            over = _card_over_picture(job, pub, v, s, log)
            if over: return over
            if config.load().get("card_over_picture", True):
                g = v["g"] or {}
                return _fallback_card(job, pub, v, s, slot, log, g.get("text") or title, "headline card")
        return {"type": "graphic", "g": v["g"], **({"tag": v["tag"]} if v.get("tag") else {})}
    if v.get("layers") and not v.get("edit_clip") and all((job / x).is_file() for x in v["layers"]):   # rembg parallax of a generated image
        return {"type": "layers", "layers": [_link(job / x, pub, "img") for x in v["layers"]], **({"tag": v["tag"]} if v.get("tag") else {})}
    try:
        if v.get("edit_clip") and (job / v["edit_clip"]).exists(): src = job / v["edit_clip"]; kind = "video"
        elif v.get("stock"):
            src = job / v["stock"]; kind = "image" if src.suffix.lower() in (".jpg", ".jpeg", ".png") else "video"
        elif v["type"] == "motion" and picture_of(job, v):   # the picture itself, with real camera moves (cutting.py)
            src = picture_of(job, v); kind = "image"
        elif v["type"] == "motion": src = job / "motion" / f"{v['id']}.mp4"; kind = "video"
        elif v["type"] == "chart": src = job / "charts" / f"{v['id']}.png"; kind = "chart"
        else: src = job / "stills" / f"{v['id']}.jpg"; kind = "image"
        if not src.exists():
            return _fallback_card(job, pub, v, s, slot, log, title or s["vo"][:80], f"{src.name} missing")
        if kind == "chart":
            if _luma_image(src) < 8:
                ch = v.get("chart") or {}
                text = " ".join(str(x) for x in ch.get("lines") or []) or ch.get("title") or ch.get("text") or title
                return _fallback_card(job, pub, v, s, slot, log, text, "chart is blank")
            return _lit_chart(job, pub, v, s, slot, log) or {"type": "image", "src": _link(src, pub, "charts"), "fit": "still"}
        if kind == "image":
            if _blank_image(src): return _fallback_card(job, pub, v, s, slot, log, title or s["vo"][:80], "image is black")
            bg = {"type": "image", "src": _link(src, pub, "img")}
            if v.get("onscreen_label"): bg["onscreen_label"] = v["onscreen_label"]
            if v.get("credit"): bg.update(fit="frame", credit=v.get("short_credit") or "")
            if v.get("tag") and (v.get("stock_src") == "source" or str(v["tag"]).startswith("GENERATED · ")): bg["tag"] = v["tag"]
            _credit_source(job, v, bg)
            return bg
        d = media.dur(src) or 0.1
        if _blank_video(src, d): return _fallback_card(job, pub, v, s, slot, log, title or s["vo"][:80], "clip is black")
        # owner 2026-12-05 ("visible judder when using source clips"): a clip shorter than its slot was slowed to fit (rate 0.6-0.98),
        # which repeats frames - a visible stutter. Video always plays at real speed: a source excerpt is re-cut longer from the
        # source; anything else plays once and holds its last frame (with the slow push-in, Background.tsx).
        if d < slot - 0.1 and v.get("stock_src") == "source" and "source_excerpts" in str(src):
            from . import source_visuals
            longer = source_visuals.extend_excerpt(job, src, slot, log)
            if longer: src = longer; d = media.dur(src) or d
        rate = 1.0
        bg = {"type": "video", "src": _link(src, pub, "vid"), "rate": rate}
        if v.get("onscreen_label"): bg["onscreen_label"] = v["onscreen_label"]   # Tariq 2026-12-20: AI RECONSTRUCTION / AI ILLUSTRATION
        # shorter than its slot plus the 0.4-0.5 s it plays under the next shot (Teaser.tsx): hold its last frame - a clip that
        # simply ends there makes the player seek past its end and the render stalls (2026-12-05)
        if d < slot + 1.15:
            try:
                from . import photos
                looped = job / "build" / "loops" / f"{v['id']}_loop.mp4"
                looped.parent.mkdir(parents=True, exist_ok=True)
                mid = job / "build" / "loops" / f"{v['id']}_mid.jpg"
                media.ff("-ss", f"{max(0.1, d * 0.4):.2f}", "-i", src, "-frames:v", "1", mid, check=False, timeout=60)
                still = mid if mid.is_file() else src
                photos.animated_still_loop(str(still), str(looped), max(d, slot + 0.5), (W, H), 0)
                if media.ok(looped):
                    src = looped
                    d = media.dur(looped) or d
                    bg = {"type": "video", "src": _link(src, pub, "vid"), "rate": 1.0}
                else:
                    bg["freezeAt"] = round(max(0.1, d - 0.12), 2)
            except Exception:
                bg["freezeAt"] = round(max(0.1, d - 0.12), 2)
        if v.get("tag") and (v.get("stock_src") == "source" or str(v.get("tag")).startswith("GENERATED · ")): bg["tag"] = v["tag"]
        _credit_source(job, v, bg)
        log(f"  {v['id']}: video {src.name} ({d:.1f}s{', ' + v['tag'] if bg.get('tag') else ''}) in a {slot:.1f}s slot")
        return bg
    except Exception as e:
        return _fallback_card(job, pub, v, s, slot, log, title or s["vo"][:80], str(e)[:80])


def _quotes(job, plan, cfg, log, stop):
    """{section_id: (quote, clip, wav, secs)} - the source quotes (quotes.py) this explainer plays before those sections."""
    if not cfg.get("source_quotes", True): return {}
    out = {}
    try:
        from . import quotes as Q
        for q in Q.plan_quotes(cfg, job, plan, log, stop):
            got = Q.extract(job, q, log)
            if got: out[q["before"]] = (q, *got)
    except Exception as e:
        if str(e) == "cancelled" or type(e).__name__ == "Paused": raise
        log(f"Source quotes skipped ({' '.join(str(e).split())[:160]})")
    finally:   # owner 2026-11-19: no model stays loaded after use (quotes.refine heard the excerpts with Whisper)
        try:
            from . import captions; captions.release()
        except Exception: pass
    return out


def _quote_beat(job, pub, got, t):
    """A quote as a timeline beat of its own: the excerpt in its portal, credited, captioned from its own caption cues."""
    from . import quotes as Q, source_visuals
    q, clip, wav, secs = got
    D = round(secs + 0.25, 3)
    bg = {"type": "video", "src": _link(clip, pub, "vid"), "rate": 1.0, "from": 0.0, "fit": "portal", "quote": True,
          "tag": "SOURCE · QUOTE"}
    credit = source_visuals.side_credit(job)
    if credit: bg["side_credit"] = credit
    a = aspect_of(clip)
    if a: bg["aspect"] = round(a, 4)
    words = Q.beat_words(q, secs)
    return ({"id": f"quote_{q['before']}", "quote": True, "start": round(t, 3), "dur": D, "words": words, "bgs": [bg],
             "graphics": [], "icons": []}, wav, D)


def spoken_dur(vo, wt):
    """The narration's length up to its last word (+0.5 s): a voice file's own trailing silence (~1.6 s) on top of TAIL and the
    section pause read as a dead stop (owner 2026-12-12, a 6.7 s gap at a section break). The designed pause stays."""
    vd = media.dur(vo) or 0.0
    try:
        end = max(float(w[2]) for w in wt) + 0.5 if wt else vd
    except Exception:
        end = vd
    return round(min(vd, end), 3) if end > 1.0 else vd


def build(job, plan, cfg, log, stop=lambda: False):
    """Write build/public/teaser.json + voice.wav for the whole explainer. -> total seconds."""
    b = job / "build"; pub = b / "public"; pub.mkdir(parents=True, exist_ok=True)
    beats, t, audio_parts = [], 0.0, []
    secs = plan["sections"]
    title_card, end_card = _cards(job, plan, log)
    from .pipeline import progress
    W_, H_ = (1920, 1080)
    try:
        from . import cold_open
        co = cold_open.shots(job, plan, cfg, W_, H_, log)
    except Exception as e:
        co = []; log(f"Cold open skipped ({str(e)[:120]})")
    if co:   # owner 2026-12-04: music-only moving shots before the title and the narrator's hook
        C = round(sum(x[1] for x in co), 3)
        cbgs, a = [], 0.0
        for k, item in enumerate(co):
            clip, sec = item[0], item[1]
            tag = item[2] if len(item) > 2 else "GENERATED"   # licensed stock in the open is labelled STOCK, not generated
            bg = {"type": "video", "src": _link(clip, pub, "vid"), "rate": 1.0, "from": round(a, 3), "tag": tag}
            if k: bg["cut"] = True
            cbgs.append(bg); a += sec
        sil = cold_open.silence(job / "voice" / "_cold_open.wav", C)
        hook_txt = str(plan.get("title") or "").strip()
        words_ = hook_txt.split()
        lines = [" ".join(words_[:(len(words_) + 1) // 2]), " ".join(words_[(len(words_) + 1) // 2:])] if len(words_) > 3 else [hook_txt]
        gr = [{"at": 0.4, "g": {"kind": "hook", "lines": [x for x in lines if x], "accent": len([x for x in lines if x]) - 1}}] if hook_txt else []
        beats.append({"id": "cold_open", "start": 0.0, "dur": C, "words": [], "bgs": cbgs, "graphics": gr, "icons": [],
                      "hits": [round(x["from"], 3) for x in cbgs]})
        audio_parts.append((sil, C, 0.0)); t += C
    quotes = _quotes(job, plan, cfg, log, stop)
    for si, s in enumerate(secs):
        if stop(): raise RuntimeError("cancelled")
        progress(job, si + 1, len(secs))
        if si and s["id"] in quotes:   # the source says it (its own sound, in its portal), then this section delivers the take
            qb, qa, qd = _quote_beat(job, pub, quotes[s["id"]], t)
            beats.append(qb); audio_parts.append((qa, qd, 0.0)); t += qd
        vo = job / "voice" / f"{s['id']}.wav"
        wt, groups = section_words(cfg, job, s, log)
        vd = spoken_dur(vo, wt)
        pause = float(cfg.get("explainer_pause_secs", 1.35)) if si < len(secs) - 1 else 0.0   # a pause: picture holds, music comes up
        if si < len(secs) - 1 and secs[si + 1]["id"] in quotes: pause = min(pause, 0.5)   # straight into the quote
        D = LEAD + vd + TAIL + pause
        vis = list(s["visuals"])
        if si == 0: vis = [{"id": "_title", "type": "chart", **({"card": title_card} if title_card else {})}] + vis
        bnd = slot_bounds(wt, vis, D, first=si == 0, log=log, sid=s.get("id"))
        # 2026-12-04 (Katt explainer s1): each source clip got only its own length and pushed the freed time onto the visuals
        # AFTER it, so after five clips the last one (a 6 s STAGE clip) had to cover 57 s - slowed, frozen, then a text card.
        # Now every visual has a playable length (a clip: its length at the slowest allowed rate; a still or graphic: no
        # limit) and the section's time is shared evenly up to those limits (fill_slots); boundaries snap to word starts.
        lo = 1 if (si == 0 and len(vis) > 1) else 0
        caps = [playable(job, v) for v in vis[lo:]]
        if any(c is not None for c in caps) and len(vis) - lo >= 2:
            a0 = bnd[lo]
            lens, short = fill_slots(D - a0, caps)
            if short > 0.5: log(f"  {s['id']}: its pictures can fill only {D - a0 - short:.0f} of {D - a0:.0f}s; the rest is shared as holds")
            starts = [LEAD + x for _, x, _ in wt]
            nb, acc = bnd[:lo + 1], a0
            for L in lens[:-1]:
                acc += L
                near = min(starts, key=lambda x: abs(x - acc)) if starts else acc
                nb.append(max(nb[-1] + 0.8, near if abs(near - acc) <= 0.6 else acc))
            bnd = nb + [D]
        bgs = []
        for vi, v in enumerate(vis):
            slot = bnd[vi + 1] - bnd[vi]
            if v.get("edit_bgs"):   # replaced in the post-render editor (edit.py): the same backgrounds, in the same slot
                k = slot / max(0.1, float(v.get("edit_slot") or slot))   # offsets scale if the slot's length changed
                for eb in v["edit_bgs"]:
                    bg = dict(eb); bg["from"] = round(bnd[vi] + min(slot - 0.05, eb.get("from", 0) * k), 3); bg["slot"] = vi; bgs.append(bg)
                continue
            bg = _visual_bg(job, pub, v, slot, s, log); bg["from"] = round(bnd[vi], 3)
            if v.get("illustration"): bg["tag"] = "ILLUSTRATION" if v["illustration"] == "illustration" else "SILHOUETTE"
            bgs.append(bg)
        words = [[w, round(LEAD + a, 3), round(LEAD + e, 3)] for w, a, e in wt]
        icons = [{"at": round(LEAD + g["start"], 3), "dur": round(max(0.8, g["end"] - g["start"]), 3), "e": g["emoji"]} for g in groups if g.get("emoji")]
        beats.append({"id": s["id"], "start": round(t, 3), "dur": round(D, 3), "words": words, "bgs": bgs, "graphics": [], "icons": icons})
        audio_parts.append((vo, D, LEAD)); t += D
    # end card: its own beat after the narration - no captions, no icons
    endp = job / end_card if end_card and (job / end_card).is_file() else job / "charts" / "_end.png"
    end_bg = {"type": "image", "src": _link(endp, pub, "charts"), "fit": "still", "from": 0} if endp.exists() else dict(_card("Thanks for watching"), **{"from": 0})
    beats.append({"id": "end", "start": round(t, 3), "dur": END_SECS, "words": [], "bgs": [end_bg], "graphics": [], "icons": []})
    total = t + END_SECS
    # audio: every section's narration with the same LEAD / TAIL padding, then silence under the end card; loudness-normalised
    ins, fl = [], []
    for i, (vo, D, lead) in enumerate(audio_parts):
        ins += ["-i", str(vo)]
        fl.append(f"[{i}:a]aresample=48000,adelay={int(lead * 1000)}:all=1,apad,atrim=duration={D:.3f}[a{i}]")
    fl.append("".join(f"[a{i}]" for i in range(len(audio_parts))) + f"concat=n={len(audio_parts)}:v=0:a=1,apad,atrim=duration={total:.3f},"
              + media.VOICE_FX + "[out]")
    media.ff(*ins, "-filter_complex", ";".join(fl), "-map", "[out]", "-ar", 48000, pub / "voice.wav")
    data = {"audio": "voice.wav", "total": round(total, 3), "tag": "", "beats": beats, "w": W, "h": H, "progress": False,
            "seams": "varied" if cfg.get("seam_variety", True) else "dissolve"}   # owner 2026-12-10 "add variety"
    if cfg.get("shot_cuts", True):   # owner 2026-11-29: stills cut into sub-shots with different moves; clips at real speed
        from . import cutting
        cutting.split(data, float(cfg.get("shot_secs_long", 4.0)), lambda src: media.dur(pub / src) or 0, log,
                      last_frame=cutting.last_frame_maker(pub), clip_cuts=cutting.cuts_maker(pub),
                      faces=cutting.faces_maker(pub))
        if cfg.get("source_face_punch", True): cutting.face_punches(data, pub, log)
    from .render_media import sanitize_timeline
    sanitize_timeline(data, pub, log, stop)
    if cfg.get("open_fill_on", True):   # owner 2026-12-08: round 2 - public-domain / CC media spliced in between the shots
        from . import open_fill; open_fill.fill(cfg, job, data, pub, "explainer", log)
    try:   # owner 2026-12-05: every beat checked against the catalog of bugs already fixed (beat_smoke.CATALOG)
        from . import beat_smoke; beat_smoke.guard(data, pub, log)
    except Exception as e: log(f"  smoke guard skipped ({str(e)[:120]})")
    (pub / "teaser.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    try:   # the roadmap's last check: what the viewer will see (a picture under 2.5 s, the same shot twice in a row)
        from . import roadmap; roadmap.check_timeline(job, data, log)
    except Exception as e:
        log(f"Roadmap timeline check skipped ({str(e)[:80]})")
    log(f"Explainer timeline: {total:.1f}s ({len(secs)} sections from the narration + {END_SECS:.0f}s end card)")
    return total


def _render_props(job, cfg, log, stop):
    """teaser.json, or with framed camera moves the copy whose stills are pre-rendered moves (studio/camera_moves.py)."""
    from . import camera_moves
    pub = job / "build" / "public"
    return camera_moves.render_props(pub, cfg, log, stop) if camera_moves.mode(cfg) == "framed" else pub / "teaser.json"


def drawn_setup(job, cfg, log, stop=lambda: False):
    """The explainer's drawn pieces: -> (timeline for the join, Remotion props without captions / label / bar, total,
    render(ranges) -> {(a, b): mp4} that draws them with Remotion - called in the PLAN stage only)."""
    from . import short
    job = Path(job); pf = Path(_render_props(job, cfg, log, stop))
    data = json.loads(pf.read_text(encoding="utf-8")); total = float(data["total"])
    nocap = pf.with_name("teaser_render_nocap.json")
    nocap.write_text(json.dumps(dict(data, captions=False, tag="", progress=False), ensure_ascii=False), encoding="utf-8")
    def render(ranges):
        rdir = short._ensure_remotion(log); tmp = job / "build" / "_predrawn" / "_drawing.mp4"; tmp.parent.mkdir(parents=True, exist_ok=True)
        cmd = [short._npx(), "remotion", "render", "src/Root.tsx", "Teaser", str(tmp), f"--public-dir={job / 'build' / 'public'}",
               f"--props={nocap}", *short.render_flags(cfg, log, job), f"--jpeg-quality={int(cfg.get('remotion_jpeg_quality', 90))}",
               f"--x264-preset={cfg.get('remotion_x264_preset', 'veryfast')}", "--crf=16", "--log=info", f"--gl={short._gl(cfg)}"]
        return _render_chunked(job, cfg, log, stop, rdir, tmp, total, max(1, parallel_parts(cfg, 9999)), cmd,
                               cdir=job / "build" / "_chunks_drawn", only=ranges)
    return data, nocap, total, render


def camera_moves_mode(cfg):
    from . import camera_moves
    return camera_moves.mode(cfg)


def render(job, plan, cfg, meta, log, stop=lambda: False, out_name=None):
    from . import short, premake
    before = premake.files(job)
    log("Timeline walk: pulling the planned files")
    total = build(job, plan, cfg, log, stop)
    if camera_moves_mode(cfg) == "framed": _render_props(job, cfg, log, stop)   # the camera moves (pre-made in the plan)
    premake.check(job, before, log)
    rdir = short._ensure_remotion(log)
    o = job / "output"; o.mkdir(exist_ok=True)
    slug = re.sub(r"[^A-Za-z0-9]+", "_", plan["title"])[:60].strip("_") or "explainer"
    final = o / (out_name or f"{slug}_explainer_1080p.mp4"); tmp = o / "_explainer_rendering.mp4"
    cmd = [short._npx(), "remotion", "render", "src/Root.tsx", "Teaser", str(tmp), f"--public-dir={job / 'build' / 'public'}",
           f"--props={_render_props(job, cfg, log, stop)}", *short.render_flags(cfg, log, job),
           # owner 2026-12-02 (assembly speed): JPEG 90 + x264 veryfast measured 16% faster than JPEG 100 + medium on the
           # same 600 frames (126 s -> 106 s); 6 workers instead of 4 gained nothing (108 s)
           f"--jpeg-quality={int(cfg.get('remotion_jpeg_quality', 90))}", f"--x264-preset={cfg.get('remotion_x264_preset', 'veryfast')}",
           "--crf=16", "--log=info", f"--gl={short._gl(cfg)}"]
    if cfg.get("long_assembly", "ffmpeg") == "ffmpeg":
        # owner 2026-12-10 (plan items 16-20): FFmpeg cuts the plain stretches, Remotion only draws what must be drawn
        # owner 2026-12-11: "Do not let Remotion touch the timeline during Assembly. FFmpeg should just be gluing pre-made
        # clips." The drawn pieces were rendered at the end of planning (premake.run_long -> ffassembly.predraw); here they
        # are only read from disk, and a missing one is cut by FFmpeg from its pictures. Remotion is not started.
        try:
            from . import ffassembly
            t_a = time.time()
            data, nocap, _, _ = drawn_setup(job, cfg, log, stop)
            from . import ffroute
            if not ffroute.remotion_on(cfg): ffroute.flatten(data, job / "build" / "public", log, (W, H), cfg, stop)   # cached in planning
            joined = ffassembly.assemble(job, data, nocap, total, ffassembly.from_plan(data, job / "build" / "_predrawn", log),
                                         log, stop, frame=(W, H))
            if final.exists(): final.unlink()
            media.ff("-i", joined, "-c", "copy", "-movflags", "+faststart", final)
            if not out_name: _srt_and_description(job, plan, meta, o, slug, log)
            log(f"FINAL: {final} ({media.dur(final) / 60:.1f} min, assembled in {(time.time() - t_a) / 60:.1f} min)")
            return final
        except Exception as e:
            if "cancelled" in str(e): raise
            why = f"{type(e).__name__}: {' '.join(str(e).split())[:240]}"
            if not cfg.get("assembly_remotion_fallback", False):   # owner 2026-12-11: no Remotion at assembly
                log(f"  FFmpeg assembly failed ({why}); Remotion is not used at assembly - the job stops here for a postmortem")
                raise RuntimeError(f"FFmpeg assembly failed: {why}")
            log(f"  FFmpeg assembly failed ({why}); Remotion renders the whole video (assembly_remotion_fallback)")
    log(f"Rendering the explainer with Remotion ({total / 60:.1f} min of video)...")
    t_render = time.time()
    k = parallel_parts(cfg, total)
    if k > 1:
        try:
            _render_chunked(job, cfg, log, stop, rdir, tmp, total, k, cmd)
            if final.exists(): final.unlink()
            media.ff("-i", tmp, "-c", "copy", "-movflags", "+faststart", final); tmp.unlink(missing_ok=True)
            if not out_name: _srt_and_description(job, plan, meta, o, slug, log)
            log(f"FINAL: {final} ({media.dur(final) / 60:.1f} min)")
            return final
        except RuntimeError:
            # Owner 2026-11-29: never fall back to re-rendering everything in one piece. The pieces already retried what was
            # recoverable, and every finished piece stays on disk for Resume.
            raise
    for attempt in range(3):
        p = subprocess.Popen(cmd, cwd=rdir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
        last, t0, tail = "", time.time(), []
        for line in p.stdout:
            line = line.strip()
            if line: last = line; tail = (tail + [line])[-40:]
            if "VS-MEDIA-ERROR" in line: log("  Remotion media error: " + line[line.index("VS-MEDIA-ERROR") + 15:][:300])
            if time.time() - t0 > 60 and last: log("  " + last[:160]); t0 = time.time()
            if stop(): p.kill(); raise RuntimeError("cancelled")
        if p.wait() == 0: break
        if attempt < 2 and any(short.BROWSER_FLAKE in l for l in tail):
            log(f"  Remotion couldn't connect to its browser in time; retrying ({attempt + 2} of 3)"); time.sleep(10); continue
        for l in tail[-15:]: log("  | " + l[:200])
        raise RuntimeError("Remotion explainer render failed: " + " / ".join(x for x in tail[-4:] if x)[:400])
    if final.exists(): final.unlink()
    media.ff("-i", tmp, "-c", "copy", "-movflags", "+faststart", final); tmp.unlink(missing_ok=True)
    cleanup_remotion_temp(t_render - 120, log)
    if not out_name: _srt_and_description(job, plan, meta, o, slug, log)
    log(f"FINAL: {final} ({media.dur(final) / 60:.1f} min)")
    return final


# ---------------------------------------------------------------- parallel pieces (owner, 2026-11-19; reworked 2026-11-29)
# One Remotion render = one Chrome browser, and that browser turns out frames essentially one at a time: 2, 4 or 8 workers all
# gave ~300-360 frames/min with the PC 65% idle. Separate renders DO scale (~780 frames/min with three side by side). So a long
# video is bundled ONCE, cut into pieces of at most SEG_SECS, and up to `render_parallel` pieces render at the same time; each
# piece writes its video and its own uncompressed audio (exact to the sample, so the joins never click), and ffmpeg joins them
# without re-encoding.
# Owner 2026-11-29 (Bait job: one crash threw away a finished third of the video and re-rendered all 19 min in one piece):
#   - a finished piece is NEVER thrown away. Each piece is named by a hash of its own slice of the timeline, so a change in one
#     beat (a clip swapped for a card after a media error) re-renders only the pieces that show that beat;
#   - a failed piece is retried on its own: media error -> that clip is recovered (Chrome decoding, then a card); a crash ->
#     one fewer piece at a time (usually RAM); a piece whose frame count stops moving for SEG_STALL_SECS is killed and retried;
#   - only a piece that fails SEG_TRIES times is non-recoverable: the job stops with the real error and Resume keeps every
#     finished piece.
CHUNK_MIN_SECS = 240          # shorter videos render in one piece (bundling costs ~3 min)
FPS = 30
SEG_SECS = 120                # a crash costs at most this much video
SEG_TRIES = 3
BROWSER_EXTRA_TRIES = 2   # owner 2027-01-01: a browser-start flake gets two more tries, one piece at a time, after a pause
BROWSER_PAUSE_S = 30
SEG_STALL_SECS = 600
def link_public(bundle, pub):
    """owner 2027-01-01 postmortem: Remotion's bundle copied the whole public folder (the nickel Short: 906 s for 195 MB; the
    code alone bundles in ~90 s). The bundle is made with an empty public folder and its public/ becomes a junction (a
    symlink off Windows) to the job's media, so the renders read the files in place."""
    import os
    dst = Path(bundle) / "public"
    if dst.exists() or os.path.islink(dst):
        if _is_link(dst): os.rmdir(dst) if os.name == "nt" else os.unlink(dst)
        else: shutil.rmtree(dst)
    if os.name == "nt":
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(dst), str(Path(pub).resolve())], capture_output=True, text=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0: raise RuntimeError(f"could not link the bundle's media folder: {(r.stdout + r.stderr)[-200:]}")
    else:
        os.symlink(Path(pub).resolve(), dst, target_is_directory=True)


def _is_link(p):
    import os
    p = Path(p)
    try: return os.path.islink(p) or bool(getattr(os.path, "isjunction", lambda x: False)(p))
    except OSError: return False


def drop_bundle(bundle):
    """Delete a bundle folder WITHOUT following its public/ link into the job's media."""
    import os
    dst = Path(bundle) / "public"
    if _is_link(dst):
        os.rmdir(dst) if os.name == "nt" else os.unlink(dst)
    shutil.rmtree(bundle, ignore_errors=True)


LAUNCH_GAP_S = 20   # 01-01: seconds a new piece waits for the previous piece's browser to come up
RAM_GATE_GB = 3.0             # another piece starts only while this much RAM is free (one piece always runs)
ERR_LINE = re.compile(r"(error|exception|failed|crash|target closed|out of memory|timed? ?out|ENOMEM|ENOSPC|killed)", re.I)


def parallel_parts(cfg, total_secs):
    k = int(cfg.get("render_parallel", 3) or 1)
    return k if k > 1 and total_secs >= CHUNK_MIN_SECS else 1


def segments(nframes, k, seg_frames=None):
    """[(first, last)] frame ranges: at least k pieces, none longer than SEG_SECS."""
    import math
    seg_frames = seg_frames or SEG_SECS * FPS
    n = max(k, math.ceil(nframes / seg_frames))
    edges = [round(i * nframes / n) for i in range(n + 1)]
    return [(edges[i], edges[i + 1] - 1) for i in range(n) if edges[i + 1] > edges[i]]


PIECE_MIN_SECS = 8            # owner 2026-12-08 ("beat clips"): a piece is whole shots, at least this long (a Remotion start ~3-5 s)
SIG_MARGIN = 1.5              # a shot's dissolve reaches ~1 s into its neighbours: they are part of the piece's look


def shot_segments(data, nframes, k, seg_frames=None):
    """owner 2026-12-08: "make each beat a finished clip ... the stitch just joins the clips". [(first, last)] frame ranges cut
    ONLY where a shot starts (a beat's start or one of its backgrounds' starts), whole shots per piece, at least
    PIECE_MIN_SECS (or SEG_SECS when shorter) and at most SEG_SECS; a single shot longer than that is split evenly. Every frame
    is still rendered from the whole timeline, so a dissolve across a cut looks exactly as in one render. Falls back to
    segments() when the timeline has no shot starts or gives fewer than k pieces."""
    seg_frames = seg_frames or SEG_SECS * FPS
    lo = min(PIECE_MIN_SECS * FPS, seg_frames)
    cuts = {0, nframes}
    for bt in data.get("beats") or []:
        st = float(bt.get("start", 0))
        cuts.add(int(round(st * FPS)))
        for bg in bt.get("bgs") or []:
            cuts.add(int(round((st + float(bg.get("from", 0) or 0)) * FPS)))
    cuts = sorted(c for c in cuts if 0 <= c <= nframes)
    out, a = [], 0
    for c in cuts[1:]:
        if c - a < lo and c != nframes: continue
        if c - a > seg_frames:   # one long shot (or the tail): even parts no longer than seg_frames
            n = -(-(c - a) // seg_frames)
            edges = [a + round(i * (c - a) / n) for i in range(n + 1)]
            out += [(edges[i], edges[i + 1] - 1) for i in range(n)]
        else:
            out.append((a, c - 1))
        a = c
    if len(out) > 1 and out[-1][1] - out[-1][0] + 1 < lo // 2:   # a scrap at the end joins the piece before it
        out[-2:] = [(out[-2][0], out[-1][1])]
    return out if len(out) >= k else segments(nframes, k, seg_frames)


def _slice(bt, t0, t1):
    """What a beat shows between t0 and t1 (seconds in the timeline, with SIG_MARGIN): its own fields plus the backgrounds,
    words, emoji and graphics that can be on screen then - so a change to another shot of the same beat leaves this piece."""
    st = float(bt.get("start", 0)); a, b = t0 - st - SIG_MARGIN, t1 - st + SIG_MARGIN
    bgs = bt.get("bgs") or []
    keep = []
    for i, bg in enumerate(bgs):
        f = float(bg.get("from", 0) or 0)
        e = float(bgs[i + 1].get("from", 0) or 0) if i + 1 < len(bgs) else float(bt.get("dur", 0))
        if f < b and e > a: keep.append(bg)
    out = {k: v for k, v in bt.items() if k not in ("bgs", "words", "icons", "graphics")}
    out["bgs"] = keep
    out["words"] = [w for w in bt.get("words") or [] if isinstance(w, (list, tuple)) and len(w) >= 3 and w[1] < b and w[2] > a]
    out["icons"] = [x for x in bt.get("icons") or [] if float(x.get("at", 0)) < b and float(x.get("at", 0)) + float(x.get("dur", 0)) > a]
    out["graphics"] = [g for g in bt.get("graphics") or [] if float(g.get("at", 0)) < b]   # a graphic may stay on: all up to here
    return out


def _strip(x):
    """The timeline without keys that change how a frame is decoded but not what it shows."""
    if isinstance(x, dict): return {k: _strip(v) for k, v in x.items() if k != "decoder"}
    if isinstance(x, list): return [_strip(v) for v in x]
    return x


def segment_sigs(props_data, audio_sig, parts):
    """{(a, b): hash of everything the piece shows}: the timeline's global fields, the audio, and the beats that overlap it."""
    import hashlib
    data = _strip(props_data)
    glob = json.dumps({k: v for k, v in data.items() if k != "beats"}, sort_keys=True, ensure_ascii=False)
    beats = data.get("beats") or []
    out = {}
    for a, b in parts:
        t0, t1 = a / FPS, (b + 1) / FPS
        sl = [_slice(bt, t0, t1) for bt in beats
              if float(bt.get("start", 0)) < t1 + SIG_MARGIN and float(bt.get("start", 0)) + float(bt.get("dur", 0)) > t0 - SIG_MARGIN]
        h = hashlib.sha1(f"{a}-{b}|{audio_sig}|{glob}|".encode("utf-8")
                         + json.dumps(sl, sort_keys=True, ensure_ascii=False).encode("utf-8"))
        out[(a, b)] = h.hexdigest()[:12]
    return out


def first_error(tail):
    """The line that says what went wrong (not the stack frames under it)."""
    lines = [l for l in tail if l and not l.lstrip().startswith("at ") and "node_modules" not in l]
    hits = [l for l in lines if ERR_LINE.search(l)]
    return (hits[0] if hits else (lines[-1] if lines else "no output"))[:300]


def _kill_tree(p):
    if p.poll() is not None: return
    try:
        if os.name == "nt": subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, timeout=30)
        else: p.kill()
    except Exception:
        try: p.kill()
        except Exception: pass


def _file_sig(p):
    import hashlib
    h = hashlib.sha1()
    with open(p, "rb") as f:
        for blk in iter(lambda: f.read(1 << 22), b""): h.update(blk)
    return h.hexdigest()[:12]


def _public_stamp(pub, props):
    """Changes when a media file the bundle copies changes (the timeline itself is passed as --props, not bundled)."""
    import hashlib
    h = hashlib.sha1()
    skip = {Path(props).resolve()}
    for f in sorted(Path(pub).rglob("*")):
        if f.is_file() and f.resolve() not in skip and f.name not in ("teaser.json", "voice.wav"):
            st = f.stat(); h.update(f"{f.relative_to(pub)}|{st.st_size}|{int(st.st_mtime)}\n".encode("utf-8"))
    return h.hexdigest()[:16]


def _free_gb():
    try:
        from . import tts
        return float(tts.memory_headroom()[0])
    except Exception:
        return 99.0


SLOW_FPM = 150      # owner 2027-01-01: idle PC draws the nickel pieces at 470 frames/min; the job got 60 (51 min)
_SLOW = {"got": 0, "t": 0.0, "said": 0.0}


def busiest(n=5):
    """-> "name CPU%" of the n busiest processes, and the GPU load (nvidia-smi), for the slow-render note."""
    import psutil
    from collections import Counter
    procs = list(psutil.process_iter(["name"]))
    for p in procs:
        try: p.cpu_percent(None)
        except Exception: pass
    time.sleep(1.0)
    use = []
    for p in procs:
        try: use.append((p.cpu_percent(None), p.info["name"] or "?"))
        except Exception: pass
    agg = Counter()
    for c, nm in use: agg[nm] += c
    top = ", ".join(f"{nm} {c:.0f}%" for nm, c in agg.most_common(n) if c >= 1)
    gpu = ""
    try:
        o = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
        u, mu, mt = (x.strip() for x in o.split("\n")[0].split(","))
        gpu = f"; GPU {u}% busy, {int(mu) / 1024:.1f}/{int(mt) / 1024:.0f} GB"
    except Exception: pass
    return (top or "nothing busy") + gpu


def slow_probe(got, running, cfg, log):
    """Called once a minute while pieces render: below render_slow_fpm frames/min (with a piece running) the log names what
    else is using the PC, at most every 5 min, so a slow render says why instead of just taking 51 min."""
    now = time.time(); last_got, last_t = _SLOW["got"], _SLOW["t"]; _SLOW["got"], _SLOW["t"] = got, now
    if not running or not last_t or got < last_got or now - last_t > 600: return None
    fpm = (got - last_got) / max(1.0, now - last_t) * 60
    if fpm >= float(cfg.get("render_slow_fpm", SLOW_FPM)) or now - _SLOW["said"] < 300: return None
    _SLOW["said"] = now
    try: who = busiest()
    except Exception as e: who = f"(could not read the process list: {str(e)[:80]})"
    log(f"  SLOW RENDER: {fpm:.0f} frames/min in the last minute (an idle PC draws ~470); busiest: {who}")
    return fpm


PIECE_GB = 2.5   # free RAM one running piece (its headless Chrome + frame cache share) needs to start without thrashing


def split_workers(total, k, free_gb=None):
    """-> (pieces at once, --concurrency per piece) with pieces x per <= total (Dot's spec #2, 2026-12-30: 3 pieces x 4 workers
    = 12 on 6 GB free took 2292 s for 84 s of cards). total is the render's own RAM-aware worker count (short.render_concurrency)."""
    total = max(1, int(total or 1)); k = max(1, int(k or 1))
    if free_gb is None: free_gb = _free_gb()
    pieces = min(k, max(1, total // 2), max(1, int(float(free_gb) // PIECE_GB)))
    return pieces, max(1, total // pieces)


def _concurrency(flags):
    for a in flags:
        if a.startswith("--concurrency="):
            try: return int(a.split("=", 1)[1])
            except ValueError: return None
    return None


def piece_flags(flags, cfg, k_now):
    """The frame cache is one budget for the whole render (render_frame_cache_gb, default 2 GB), split across the pieces running
    at once: at 3 pieces each had its own 2 GB and the render held ~14 GB with 1.7 GB left free (owner 2026-11-29)."""
    from . import short
    per = max(0.5, short.frame_cache_gb(cfg) / max(1, k_now))
    key = "--offthreadvideo-cache-size-in-bytes="
    out = [a for a in flags if not a.startswith(key)]
    total = _concurrency(out)
    if total and k_now > 1:   # one worker budget for the whole render, split across the pieces running at once
        out = [a for a in out if not a.startswith("--concurrency=")] + [f"--concurrency={max(1, total // k_now)}"]
    # job 20261210_010852: the explainer's pieces ran with Remotion's 30 s default (only the Short's browser flags carried
    # 2 min); under load a clip frame took longer and the whole piece died, three times over. Every piece gets 2 min.
    if not any(a.startswith("--timeout=") for a in out): out.append(f"--timeout={int(cfg.get('remotion_timeout_ms', 120000))}")
    return out + [f"{key}{int(per * 2**30)}"]


def _render_chunked(job, cfg, log, stop, rdir, tmp, total, k, cmd, pub=None, cdir=None, only=None):
    """`pub` / `cdir`: the public folder and the pieces folder (default: the explainer's; the Short passes its own).
    only: [(first, last)] frame ranges to render (ffassembly's drawn pieces); then nothing is joined and the result is
    {(first, last): piece mp4}."""
    from . import llm
    llm.release_ollama(cfg, log)   # 2026-12-10: a vision model left loaded starved the first pieces (VRAM + RAM)
    import shutil, threading
    from collections import Counter
    from . import short
    from .render_media import fallback_failed_video
    nframes = int(round(total * FPS))
    pub = Path(pub) if pub else job / "build" / "public"
    cdir = Path(cdir) if cdir else job / "build" / "_chunks"; cdir.mkdir(parents=True, exist_ok=True)
    props = Path(next(a.split("=", 1)[1] for a in cmd if a.startswith("--props=")))
    if only:
        parts = []
        for a0, b0 in only:   # long drawn stretches still render as parallel pieces of at most SEG_SECS
            n_ = max(1, -(-(b0 - a0 + 1) // (SEG_SECS * FPS)))
            e_ = [a0 + round(i * (b0 - a0 + 1) / n_) for i in range(n_ + 1)]
            parts += [(e_[i], e_[i + 1] - 1) for i in range(n_)]
    else:
        parts = (shot_segments(json.loads(props.read_text(encoding="utf-8")), nframes, k) if cfg.get("beat_clips", True)
                 else segments(nframes, k))
    audio_sig = _file_sig(pub / "voice.wav") if (pub / "voice.wav").exists() else ""

    def sigs():
        return segment_sigs(json.loads(props.read_text(encoding="utf-8")), audio_sig, parts)

    def files(a, sig):
        return cdir / f"p{a:06}_{sig}.mp4", cdir / f"p{a:06}_{sig}.wav"

    def done(a, b, sig):
        v, w = files(a, sig)
        return media.ok(v) and media.ok(w, 0.1) and abs(media.dur(v) - (b - a + 1) / FPS) < 0.5

    cur = sigs()
    keep = {f.name for a, b in parts for f in files(a, cur[(a, b)])} | {"bundle.stamp"}
    for f in cdir.glob("*"):   # pieces of an older timeline or the older layout (c00.mp4, manifest.json)
        if f.is_file() and f.name not in keep: f.unlink(missing_ok=True)
    kept = sum(done(a, b, cur[(a, b)]) for a, b in parts)
    if kept: log(f"  {kept} of {len(parts)} piece(s) already rendered (kept)")
    t_start = time.time(); tries = Counter(); rendered = 0
    # owner 2027-01-01 (render speed): one piece left to draw still got half the workers (the split assumed k pieces at once)
    n_todo = sum(not done(a, b, cur[(a, b)]) for a, b in parts)
    k_eff, _per = split_workers(_concurrency(cmd) or 4, min(k, max(1, n_todo)))
    if k_eff < k: log(f"  render workers: {k_eff} piece(s) at a time x {_per} worker(s) (one budget of {_concurrency(cmd) or 4}; free RAM {_free_gb():.1f} GB)")
    flags = [a for a in cmd[6:] if not a.startswith(("--public-dir=", "--log="))]
    bundle = cdir / "bundle"; stamp = cdir / "bundle.stamp"
    while True:
        cur = sigs()
        todo = [(a, b) for a, b in parts if not done(a, b, cur[(a, b)])]
        if not todo: break
        want_stamp = _public_stamp(pub, props)
        if not (bundle / "index.html").exists() or (stamp.read_text() if stamp.exists() else "") != want_stamp:
            drop_bundle(bundle)
            log(f"  bundling once for {len(todo)} piece(s)...")
            # C1 12-30: the bundle copies the whole public folder (1-12 min measured) and had no deadline; past it the node
            # tree it started is killed (procs.run_tree) and the stage fails over like any render error
            from . import procs
            bt = float(cfg.get("remotion_bundle_timeout_s", 1500)); tb = time.time()
            try:
                with gpu_lock.off_gpu("render", log, "the pieces are bundled"):   # a folder copy: the other cut may use the GPU
                    linked = cfg.get("bundle_link_public", True)
                    if linked: (cdir / "_empty_public").mkdir(exist_ok=True)
                    r = procs.run_tree([short._npx(), "remotion", "bundle", "src/Root.tsx",
                                        f"--public-dir={(cdir / '_empty_public') if linked else pub}", f"--out-dir={bundle}"],
                                       bt, cwd=rdir, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except subprocess.TimeoutExpired:
                raise RuntimeError(f"bundle timed out after {bt:.0f}s (its processes were stopped)")
            if r.returncode != 0: raise RuntimeError("bundle failed: " + ((r.stdout or "") + (r.stderr or ""))[-300:])
            if linked: link_public(bundle, pub)
            log(f"  bundled in {time.time() - tb:.0f}s" + (" (media linked, not copied)" if linked else ""))
            stamp.write_text(want_stamp)
        log(f"  rendering {len(todo)} piece(s), up to {k_eff} at a time: " + ", ".join(f"{a}-{b}" for a, b in todo[:6])
            + (" ..." if len(todo) > 6 else ""))
        pending = list(todo); running = {}; t_log = time.time(); ram_note = 0.0
        # owner 2027-01-01 postmortem (nickel Short pre-render: 1979 frames in 51 min): pieces started together, three Chrome
        # launches missed Remotion's fixed 25 s wait, and the render dropped to ONE piece for good. Now a piece starts only
        # when the last one's browser is up (its first frame, or LAUNCH_GAP_S), and after a flake the count climbs back one
        # piece per clean finish.
        k_max = k_eff; clean = 0
        _SLOW.update(got=0, t=0.0, said=0.0)
        rendered = 0; t_start = time.time()   # progress counts THIS round (2026-11-30: a second round logged 39138/7131)
        while pending or running:
            if stop():
                for r in running.values(): _kill_tree(r["p"])
                raise RuntimeError("cancelled")
            while pending and len(running) < k_eff:
                if any(x["n"] == 0 and time.time() - x["t0"] < LAUNCH_GAP_S for x in running.values()):
                    break   # the previous piece's browser is still starting
                if running and _free_gb() < RAM_GATE_GB:   # wait for a piece to finish instead of crashing one
                    if time.time() - ram_note > 300:
                        log(f"  only {_free_gb():.1f} GB RAM free: waiting for a running piece before starting another"); ram_note = time.time()
                    break
                a, b = pending.pop(0); sig = sigs()[(a, b)]; v, w = files(a, sig)
                c = [short._npx(), "remotion", "render", str(bundle), "Teaser", str(v), *piece_flags(flags, cfg, k_eff), f"--frames={a}-{b}",
                     f"--separate-audio-to={w}", "--log=info"]
                p = subprocess.Popen(c, cwd=rdir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                     errors="replace")
                r = {"p": p, "a": a, "b": b, "sig": sig, "tail": [], "n": 0, "moved": time.time(), "hung": False, "t0": time.time()}

                def pump(r=r):
                    for line in r["p"].stdout:
                        line = line.strip()
                        if not line: continue
                        r["tail"] = (r["tail"] + [line])[-80:]
                        m = re.search(r"Rendered (\d+)/", line)
                        if m and int(m.group(1)) != r["n"]: r["n"] = int(m.group(1)); r["moved"] = time.time()
                        if "VS-MEDIA-ERROR" in line:
                            log("  Remotion media error: " + line[line.index("VS-MEDIA-ERROR") + 15:][:300])
                r["th"] = threading.Thread(target=pump, daemon=True); r["th"].start()
                running[(a, b)] = r
            for key, r in list(running.items()):
                if r["p"].poll() is None and time.time() - r["moved"] > SEG_STALL_SECS:
                    log(f"  piece {r['a']}-{r['b']}: no new frame for {SEG_STALL_SECS // 60} min (stuck at {r['n']}); killing it")
                    r["hung"] = True; _kill_tree(r["p"])
                if r["p"].poll() is None: continue
                r["th"].join(timeout=10); del running[key]
                a, b = key
                if r["p"].returncode == 0 and done(a, b, r["sig"]):
                    rendered += b - a + 1; clean += 1
                    if k_eff < k_max and clean >= 1:
                        k_eff += 1; clean = 0; log(f"  piece {a}-{b} finished cleanly: now {k_eff} at a time again")
                    continue
                clean = 0
                tries[key] += 1
                err = f"no new frame for {SEG_STALL_SECS // 60} min" if r["hung"] else first_error(r["tail"])
                for f in files(a, r["sig"]): f.unlink(missing_ok=True)
                flake = short.BROWSER_FLAKE in (err + "\n" + "\n".join(r["tail"]))
                if tries[key] >= SEG_TRIES + (BROWSER_EXTRA_TRIES if flake else 0):
                    for x in running.values(): _kill_tree(x["p"])
                    for l in r["tail"][-8:]: log(f"  | {l[:200]}")
                    raise RuntimeError(f"frames {a}-{b} failed {tries[key]} times: {err} "
                                       "(finished pieces are kept; Resume renders the rest)")
                text = err + "\n" + "\n".join(r["tail"])
                if fallback_failed_video(props, pub, text, log): how = "media recovered"
                elif flake:   # Chrome did not come up in 25 s (Remotion's fixed launch wait): less at once, and a pause
                    k_eff = 1; how = f"browser start flake; now 1 at a time after a {BROWSER_PAUSE_S:.0f}s pause"
                    time.sleep(BROWSER_PAUSE_S)
                elif k_eff > 1 and (tries[key] >= 2 or "Timeout" not in text):   # 2026-12-06: one load timeout is not overload
                    k_eff -= 1; how = f"now {k_eff} at a time"
                else: how = "retrying as is"
                log(f"  piece {a}-{b} failed ({err[:160]}); {how}; retry {tries[key] + 1} of {SEG_TRIES}")
                pending.insert(0, key)
            if time.time() - t_log > 60:
                got = rendered + sum(r["n"] for r in running.values()); want = sum(b - a + 1 for a, b in todo)
                slow_probe(got, running, cfg, log)
                el = time.time() - t_start; rate = got / el * 60 if el > 0 else 0
                log(f"  Rendered {got}/{want} frames ({len(running)} piece(s) running), {rate:.0f} frames/min"
                    + (f", about {(want - got) / rate:.0f} min left" if rate > 0 else ""))
                t_log = time.time()
            time.sleep(2)
    cur = sigs()
    if only:
        out = {}
        for a0, b0 in only:
            mine = [(a, b) for a, b in parts if a0 <= a and b <= b0]
            if len(mine) == 1: out[(a0, b0)] = files(*mine[0][:1], cur[mine[0]])[0]; continue
            lst = cdir / f"only_{a0}.txt"
            lst.write_text("".join(f"file '{files(a, cur[(a, b)])[0].name}'\n" for a, b in mine), encoding="utf-8")
            o = cdir / f"only_{a0:06}_{b0:06}.mp4"
            media.ff("-f", "concat", "-safe", 0, "-i", lst, "-c", "copy", o, timeout=1800); lst.unlink(missing_ok=True)
            out[(a0, b0)] = o
        drop_bundle(cdir / "bundle"); stamp.unlink(missing_ok=True)
        cleanup_remotion_temp(t_start - 120, log)
        return out
    vl, al = cdir / "v.txt", cdir / "a.txt"
    vl.write_text("".join(f"file '{files(a, cur[(a, b)])[0].name}'\n" for a, b in parts), encoding="utf-8")
    al.write_text("".join(f"file '{files(a, cur[(a, b)])[1].name}'\n" for a, b in parts), encoding="utf-8")
    media.ff("-f", "concat", "-safe", 0, "-i", vl, "-f", "concat", "-safe", 0, "-i", al, "-map", "0:v", "-map", "1:a", "-c:v", "copy",
             "-c:a", "aac", "-b:a", "320k", "-movflags", "+faststart", tmp, timeout=3600)
    if abs(media.dur(tmp) - total) > 1.0: raise RuntimeError(f"joined video is {media.dur(tmp):.1f}s, expected {total:.1f}s")
    el = max(1, time.time() - t_start)
    log(f"  joined {len(parts)} beat clip(s) with FFmpeg: {media.dur(tmp) / 60:.1f} min"
        + (f" (rendered at {rendered / el * 60:.0f} frames/min)" if rendered else ""))
    # owner 2026-12-08: the beat clips stay (a repair re-renders only the clips whose shots changed, then joins again); the
    # bundle (a copy of every media file) goes
    drop_bundle(cdir / "bundle"); stamp.unlink(missing_ok=True)
    for f in (vl, al): f.unlink(missing_ok=True)
    cleanup_remotion_temp(t_start - 120, log)


def cleanup_remotion_temp(since, log=print):
    """Remotion leaves a copy of every render's media in %TEMP% (remotion-webpack-bundle-*, up to 5 GB each, never removed when a
    render is killed: 31 GB found 2026-11-19). Remove ours (made since `since`); anything still in use simply fails to delete."""
    import shutil, tempfile
    freed = 0
    for d in Path(tempfile.gettempdir()).glob("remotion-*"):
        try:
            if d.is_dir() and d.stat().st_mtime >= since:
                sz = sum(f.stat().st_size for f in d.rglob("*") if f.is_file()); shutil.rmtree(d); freed += sz
        except Exception: pass
    if freed: log(f"  freed {freed / 2**30:.1f} GB of Remotion temporary files")
    sweep_render_leftovers(log=log)


LEFTOVERS = ("remotion-*", "puppeteer_dev_chrome_profile-*", "react-motion-render*")


def sweep_render_leftovers(max_age_h=6, log=print):
    """owner 2026-12-05 (C: filled up): every render's headless Chrome leaves a profile in %TEMP% when it is killed or times
    out (puppeteer_dev_chrome_profile-*, up to 1.9 GB each: 1,202 of them, ~37 GB, found 2026-12-05), and the motion/edit
    renders leave react-motion-render* (9.8 GB). Remove every such folder older than max_age_h hours (no render runs that long,
    so nothing live is touched; anything still open simply fails to delete). Runs at every job start and after each render."""
    import shutil, tempfile
    cut = time.time() - max_age_h * 3600; freed = n = 0
    roots = {Path(tempfile.gettempdir())}
    for k in ("LOCALAPPDATA",):                       # the system temp too: temp moved off C: (2026-12-05), old leftovers stay there
        if os.environ.get(k): roots.add(Path(os.environ[k]) / "Temp")
    for pat in LEFTOVERS:
        for d in (x for r in roots if r.is_dir() for x in r.glob(pat)):
            try:
                if not d.is_dir() or d.stat().st_mtime >= cut: continue
                sz = sum(f.stat().st_size for f in d.rglob("*") if f.is_file()); shutil.rmtree(d); freed += sz; n += 1
            except Exception: pass
    if n: log(f"  removed {n} stale render temp folder(s), {freed / 2**30:.1f} GB")
    return freed


def _srt_and_description(job, plan, meta, o, slug, log):
    """SRT from the real word times (the same timeline as the video) + YouTube description with chapters."""
    tl = json.loads((job / "build" / "public" / "teaser.json").read_text(encoding="utf-8"))
    def ts(x): h = int(x // 3600); m = int(x % 3600 // 60); s = x % 60; return f"{h:02}:{m:02}:{s:06.3f}".replace(".", ",")
    srt = []
    for bt in tl["beats"]:
        ws = bt["words"]
        for i in range(0, len(ws), 12):
            g = ws[i:i + 12]; srt.append((bt["start"] + g[0][1], bt["start"] + g[-1][2], " ".join(w[0] for w in g)))
    (o / f"{slug}.srt").write_text("".join(f"{i + 1}\n{ts(a)} --> {ts(b)}\n{x}\n\n" for i, (a, b, x) in enumerate(srt)), encoding="utf-8")
    def mmss(x): return f"{int(x // 60)}:{int(x % 60):02}"
    by_id = {bt["id"]: bt["start"] for bt in tl["beats"]}   # by section id: a cold open beat comes before the first section
    chap = [(by_id[s["id"]], s["title"]) for s in plan["sections"] if s["id"] in by_id]
    if chap: chap[0] = (0.0, chap[0][1])   # YouTube needs the first chapter at 0:00 (the cold open belongs to it)
    desc = (plan.get("youtube_description") or "") + "\n\n" + "\n".join(f"{mmss(a)} {n}" for a, n in chap)
    from .source_visuals import source_block
    desc += source_block(meta)   # Grok 12-16: no Source block without a real external source
    creds = sorted({v["credit"] for s in plan["sections"] for v in s["visuals"] if v.get("credit")})
    if creds: desc += "\n" + "\n".join(creds) + "\n"
    (o / "youtube_description.txt").write_text(desc, encoding="utf-8")
