"""Legal gate (owner 2026-12-07): "some of our content is not legally sourced ... we must avoid other party videos which could put
the channel in jeopardy". Criteria from the owner's doc "Copyright-Free & Legal Video Sources for gvideo-studio Pipeline":
80-90% of a video's visuals are public domain / CC / royalty-free stock / our own; another creator's clip appears only as
primary-source evidence - 2-4 s, picture-in-picture, a visual callout, our analytical narration over it, its audio muted -
and every clip's license is archived next to the job.

enforce(data, pub, job, cfg, ...) runs inside beat_smoke.guard, so every render and every beat splice passes it:
  * a third-party clip (the source video's excerpts: tag SOURCE ..., rung source) plays at most legal_clip_max seconds, in the
    portal window (fit=portal: framed over its blurred self, with the credit chip as its callout), muted (backgrounds are);
  * all third-party seconds together stay under legal_third_party_share of the runtime - once spent, a source shot gives
    way entirely;
  * the rest of its slot gets a new picture every FILL_MAX seconds or sooner, each of what is said there from this job's own pool (Asset Bible, the explainer's own
    generated / stock pictures - short_variety._pool: never a face, never another source clip), else a headline card of the
    line itself;
  * a quote with its own sound is never made (config: legal_sources forces source_quotes off); an old one is left alone and
    logged.
The owner's own footage (source_visuals.own) is exempt. manifest(...) writes <job>/licenses.json: every shot's source, its
license or why it is safe, and the third-party clips with their seconds.
Settings: legal_sources (true), legal_clip_max (4.0), legal_third_party_share (0.15)."""
import json
import math
import re
import time
from pathlib import Path

FILL_MAX = 5.0    # the gap a source shot leaves is filled with a new picture at least this often
MIN_PIECE = 1.5   # a source piece shorter than this is not worth showing: the fill takes the whole slot
MIN_FILL = 1.5    # a fill shorter than this would blink on screen: the leftover joins a neighbouring own shot instead


def third_party(bg):
    if bg.get("user") or bg.get("type") not in ("video", "image"): return False
    return bg.get("rung") == "source" or str(bg.get("tag") or "").upper().startswith("SOURCE")


def _said(b, a, e):
    return [w for w in b.get("words") or [] if a - 0.5 <= float(w[1]) <= e + 0.5]


def _headline(b, a, e):
    words = " ".join(str(w[0]) for w in _said(b, a, e)).strip()
    text = re.sub(r"\s+", " ", words)[:90] or str(b.get("title") or b.get("vo") or "")[:90]
    return {"type": "graphic", "g": {"kind": "headline", "text": text, "kicker": "", "sub": ""}, "tag": "GENERATED · CARD"}


def _extra_pool(data, job, pub):
    """2026-12-07 (India Short, owner: "the Card must be the absolute last resort"): the explainer-only pool left a Short
    with nothing, so every gap became a card. Also offered: this job's Google Flow pictures (each tied to its beat) and the
    render's own non-source pictures - never a source shot, a card, a person's face or a Flow drawing of a real person."""
    from . import short_variety as sv, lookalike
    out, job, pub = [], Path(job), Path(pub)
    try: drawn = lookalike.flagged(job)
    except Exception: drawn = set()
    for sub in ("flow_batch_short", "flow_batch"):
        d = job / "build" / sub
        try: told = {x["id"]: x for x in json.loads((d / "batch.json").read_text(encoding="utf-8")).get("beats") or []}
        except (OSError, ValueError, AttributeError): told = {}
        for f in sorted(d.glob("*.jpg")) if d.is_dir() else []:
            if f.stem not in told or f.stem in drawn or sv._has_face(f): continue
            t = told[f.stem]
            out.append({"src": f.name, "root": d, "type": "image", "tag": "GENERATED · FLOW", "kind": sub, "beat": f.stem,
                        "words": {sv._stem(w) for w in sv._words(f"{t.get('narration') or ''} {t.get('prompt') or ''}".split())}})
    for b in data.get("beats") or []:
        bgs = b.get("bgs") or []
        for i, bg in enumerate(bgs):
            if bg.get("type") not in ("image", "video") or third_party(bg) or bg.get("legal_fill") or bg.get("user") or not bg.get("src"):
                continue
            if static_bg(bg) or not (pub / bg["src"]).is_file():
                continue
            a = float(bg.get("from") or 0)
            e = float(bgs[i + 1].get("from") or 0) if i + 1 < len(bgs) else float(b.get("dur") or 0)
            out.append({"src": bg["src"], "root": pub, "type": bg["type"], "tag": bg.get("tag") or "GENERATED", "kind": "own",
                        "beat": b.get("id"), "start": bg.get("start"),
                        "words": {sv._stem(w) for w in sv._words([w[0] for w in _said(b, a, e)])}})
    return out


def _atlas(cfg, pub, log):
    """-> fn(cb, b, n) that turns a still fill into an Atlas depth-mesh plate (10-20 s, a flat plane when it shows a face),
    or, for a card, an abstract STAGE pattern in one of the looks (owner 2026-12-07: "The .js renders ... should be doing
    the heavy lifting"). The still / card stays when Atlas can't render. Setting: legal_fill_atlas (true)."""
    if not cfg.get("legal_fill_atlas", True): return None
    pub = Path(pub); tall = "short" in [x.lower() for x in pub.parts]
    W, H = (1080, 1920) if tall else (1920, 1080)
    def go(cb, b, n):
        from . import stage_rung
        import hashlib
        try:
            if cb.get("type") == "image":
                img = pub / cb["src"]
                key = hashlib.sha1(f"{cb['src']}|{b.get('id')}|{cb['from']}|{n:.2f}".encode()).hexdigest()[:10]
                out = pub / "media" / "xa" / f"plate_{img.stem}_{key}.mp4"
                # owner 2026-12-07: "orbit, crane, overhead ... exactly like the Video Factory does"
                move = stage_rung.SHOWCASE_MOVES[int(key, 16) % len(stage_rung.SHOWCASE_MOVES)]
                clip = out if out.is_file() and out.stat().st_size > 10000 else stage_rung.render_plate(
                    cfg, img, out, W, H, max(2.0, n + 0.3), move, log, f"{b.get('id')} fill", deep=True)
                if clip:
                    return {**cb, "type": "video", "src": str(Path(clip).relative_to(pub)).replace("\\", "/"), "rate": 1.0,
                            "tag": cb.get("tag", "GENERATED") + " · ATLAS", "still": cb["src"]}
            elif cb.get("type") == "graphic":
                key = hashlib.sha1(f"{b.get('id')}|{cb['from']}|{n:.2f}".encode()).hexdigest()[:10]
                out = pub / "media" / "xa" / f"pattern_{key}.mp4"
                clip = out if out.is_file() and out.stat().st_size > 10000 else stage_rung.render_pattern(
                    cfg, out, W, H, max(2.0, n + 0.3), None, log, f"{b.get('id')}_{key}")
                if clip:
                    return {"type": "video", "src": str(Path(clip).relative_to(pub)).replace("\\", "/"), "rate": 1.0,
                            "tag": "GENERATED · PATTERN", "from": cb["from"], "legal_fill": True, "cut": True}
        except Exception as x:
            log(f"  legal gate: Atlas fill skipped ({str(x)[:100]})")
        return cb
    return go


def _on_screen(data):
    """Every picture the timeline already shows (a beat's own shots and earlier fills). A fill must not bring one back."""
    out = set()
    for b in data.get("beats") or []:
        for bg in b.get("bgs") or []:
            for x in (bg.get("src"), bg.get("still")):
                if x: out.add(str(x))
    return out


def _fill(b, a, n, pool, used, pub, probe, atlas=None):
    """A picture from the pool for [a, a+n) of beat b, else (only with nothing at all to show) a headline card.
    Order: this beat's own unused picture (its Flow picture first) -> an unused picture matching what is said -> any unused
    picture -> this beat's own picture again. Never a picture another beat already shows (2026-12-16). A card is the absolute
    last resort (owner 2026-12-07)."""
    from . import short_variety as sv
    said = {sv._stem(w) for w in sv._words([w[0] for w in _said(b, a, a + n)])}
    fresh = lambda it: sv._dest(it, pub) not in used
    def score(it): return (it.get("beat") == b.get("id"), it["type"] == "image", len(it["words"] & said), it["kind"] == "bible")
    fits = [it for it in pool if it["words"] & said]
    mine = [it for it in pool if it.get("beat") is not None and it.get("beat") == b.get("id")]
    best = None
    # 2026-12-16 (job 20261215_232549, smoke "same-picture" on Short b2-b5): another beat's picture is used only while it is
    # fresh. A picture already on screen elsewhere is never pulled in again - this beat's own picture repeats (it gets a new
    # move), else a STAGE pattern / headline. Old order also tried `fits` and `pool` again with no freshness check.
    # a picture already placed on THIS beat may go on (an 18 s empty beat cut into 4 pieces of one picture: the pieces fold
    # into one camera path); `used` holds (beat id, src) pairs for that next to the plain srcs
    here = [it for it in pool if (b.get("id"), sv._dest(it, pub)) in used]
    for group in ([it for it in mine if fresh(it)], [it for it in fits if fresh(it)], [it for it in pool if fresh(it)], here, mine):
        if group:
            best = max(group, key=score); break
    if best is None:
        cb = _headline(b, a, a + n)
    else:
        src = sv._place(best, pub); used.add(src); used.add((b.get("id"), src))
        cb = {"type": best["type"], "src": src, "tag": best["tag"], "cut": True}
        if best["type"] == "video":
            cb["rate"] = 1.0
            if best.get("start"): cb["start"] = best["start"]
            if probe:
                d = probe(src)
                if d and (cb.get("start") or 0) + n + 0.5 > d: cb["freezeAt"] = round(max(0.1, d - (cb.get("start") or 0) - 0.12), 2)
    cb["from"] = round(a, 3); cb["legal_fill"] = True
    return atlas(cb, b, n) if atlas else cb


# The Flow factory's still shots (Video_Factory_Spec: "establishing wide, dolly-in, tracking pan, telephoto zoom, top view, low
# angle, crane, hero push", <= 14 s each; the Visitor's approved framed moves). Rigid: the whole picture moves, nothing bends.
def static_bg(bg):
    """Grok 12-16 (Tariq's review of job 20261215_232549: chart text cropped by close/spin zooms): charts, slides, title and
    end cards never get a camera move and are never pooled as filler pictures - fit "still", a CARD tag or file name, or a
    file from the job's charts/ folder."""
    src = str(bg.get("src") or "").replace("\\", "/")
    from . import short_variety as sv
    return (bg.get("fit") == "still" or "CARD" in str(bg.get("tag") or "").upper() or bool(sv.CARD.search(Path(src).name))
            or "charts/" in src or Path(src).name.startswith(("_lit_", "_card_bg_")))


FACTORY_MOVES = ("wide", "dolly", "pan-lr", "push", "tilt-down", "low-angle", "pull", "spin", "crane-down", "pan-rl", "hero", "close")
# 2026-12-10 (owner: "in this video you only do zooms. what happened to other camera moves?"): most stills now show people,
# and this pool was four zooms. Faces get the whole shot list except spin/overhead; the subject box keeps every head in frame.
FACE_MOVES = ("push", "pan-lr", "low-angle", "pull", "tilt-down", "dolly", "pan-rl", "hero", "close", "crane-down")
ZOOMS = {"push", "close", "hold", "dolly", "pull", "wide"}
SUB_SHOT = 7.0   # owner 2026-12-08 "more spice": a new move every ~7 s, one continuous path (was 14)                                        # the factory's longest sub-shot


def _framed(cfg, pub, log):
    """-> fn(cb, b, n, moves) that renders a still as the factory's rigid framed move(s) (CPU, a few seconds), or None."""
    pub = Path(pub); tall = "short" in [x.lower() for x in pub.parts]
    size = (1080, 1920) if tall else (1920, 1080)
    def go(cb, b, n, moves):
        from . import camera_moves
        import hashlib
        try:
            if cb.get("tail_of"):
                # 2026-12-10 ($40 Trillion explainer 0:20): the last frame of a short clip continued as a still got pan moves -
                # on a stat card that zoomed in 2x and cut the text off. A continued last frame stays whole and only eases in.
                moves = ["whole"]   # the full frame, a 6% ease in
            img = pub / cb["src"]; secs = max(2.0, n + 0.3)
            segs = [(m, secs / len(moves)) for m in moves]
            key = hashlib.sha1(f"{cb['src']}|{b.get('id')}|{cb.get('from')}|{n:.2f}|{','.join(moves)}|v4".encode()).hexdigest()[:10]
            out = pub / "media" / "xa" / f"framed_{img.stem}_{key}.mp4"
            box = None
            try:
                import cv2
                im = cv2.imread(str(img))
                if im is not None and float(im.std()) < 4.0:   # 2026-12-10: a blank (all-black) picture is never framed
                    log(f"  camera move skipped for {cb.get('src')}: the picture is one flat colour"); return cb
                box = camera_moves.faces_box(im) if im is not None else None   # every head stays in frame, the move centres on them
            except Exception: pass
            clip = out if out.is_file() and out.stat().st_size > 10000 else camera_moves.render_path(img, segs, out, size=size, rigid=True, box=box)
            if clip:
                return {**cb, "type": "video", "src": str(Path(clip).relative_to(pub)).replace("\\", "/"), "rate": 1.0,
                        "tag": cb.get("tag", "GENERATED") + " · CAMERA", "still": cb["src"], "moves": list(moves)}
        except Exception as x:
            log(f"  camera move skipped for {cb.get('src')} ({str(x)[:100]})")
        return cb
    return go


def _one_shot_per_picture(bgs):
    """owner 2026-12-08 ("every image seems like a disjointed pop up ... no smooth transition"): the cutter (cutting.split)
    chops a still into 4 s pieces ("cut"), and each piece got its own move - the same picture restarted its move every 4 s
    and dissolved into itself. The pieces of one picture fold back into ONE shot; render_path then moves through several
    moves as one continuous camera path (each move starts where the last ended). The slot keeps its first bg, so the
    editor's slot frames do not change. -> (new bgs, pieces folded) or None."""
    out, folded = [], 0
    for bg in bgs:
        prev = out[-1] if out else None
        if (prev is not None and bg.get("cut") and bg.get("type") == "image" == prev.get("type") and bg.get("src")
                and bg.get("src") == prev.get("src") and bg.get("slot", prev.get("slot")) == prev.get("slot")
                and not bg.get("user") and not third_party(bg)):
            folded += 1; continue
        out.append(bg)
    return (out, folded) if folded else None


def atlas_stills(data, pub, job, cfg, log=print, done=None):
    """Owner 2026-12-07 (India explainer review): "The Flow pictures are sitting there as static wallpapers" ... "borrow from
    the factory ... static images sometimes need more spice". Every generated still in the timeline (Flow, Grok, AI image,
    Asset Bible, a gap fill) gets the Flow factory's camera work: a rigid framed move from its shot list (a new move every
    time, never the same twice in a row; a long still is cut into <= 14 s sub-shots, each its own move), and every
    still_spice_every-th one without a face an Atlas depth-mesh orbit / crane / overhead instead. Never a source shot, a card
    or the owner's own picture; the still stays if nothing renders. Settings: atlas_stills (true), still_spice_every (3).
    -> how many were converted."""
    done = done if done is not None else []
    if not cfg.get("atlas_stills", True): return 0
    atlas = _atlas(dict(cfg, legal_fill_atlas=True), pub, log)
    framed = _framed(cfg, pub, log)
    every = int(cfg.get("still_spice_every", 3) or 0) if cfg.get("plate_stills", False) else 0   # owner 2026-12-08: rigid only
    from . import short_variety as sv
    pub = Path(pub); n, k, last, beats, spice, fk = 0, 0, None, [], 0, 0
    for b in data.get("beats") or []:
        bgs = b.get("bgs") or []
        merged = _one_shot_per_picture(bgs)
        if merged: b["bgs"] = bgs = merged[0]; folded = merged[1]
        else: folded = 0
        if folded: done.append((b.get("id"), "atlas-still", f"{folded} sub-shot(s) of the same picture folded into one camera path"))
        for i, bg in enumerate(bgs):
            if bg.get("type") != "image" or third_party(bg) or bg.get("user") or not bg.get("src"): continue
            if static_bg(bg) or not (pub / bg["src"]).is_file(): continue
            a = float(bg.get("from") or 0)
            e = float(bgs[i + 1].get("from") or 0) if i + 1 < len(bgs) else float(b.get("dur") or 0)
            if e - a < 0.5: continue
            try: face = bool(sv._has_face(pub / bg["src"]))
            except Exception: face = False
            nb = dict(bg)
            # owner 2026-12-08 ("still not seeing any overhead, dolly or orbit"): counted over face-free stills only - counting
            # every still lost the turn whenever the third one had a face (India: 6 of 37). A failed plate passes its turn on.
            if every and not face:
                fk += 1
                if fk >= every:
                    nb = atlas(dict(bg), b, e - a)
                    if nb.get("type") == "video": spice += 1; fk = 0
            if nb.get("type") != "video":
                pool = FACE_MOVES if face else FACTORY_MOVES
                subs = max(1, int(-(-(e - a) // SUB_SHOT)))
                moves = []
                for j in range(subs):
                    m = pool[(k + j * 5) % len(pool)]
                    p_ = moves[-1] if moves else last
                    step = 1
                    while (m == p_ or (m in ZOOMS and p_ in ZOOMS)) and step < len(pool):   # never two zooms in a row
                        m = pool[(k + j * 5 + step) % len(pool)]; step += 1
                    moves.append(m)
                nb = framed(dict(bg), b, e - a, moves)
                if nb.get("type") == "video": last = moves[-1]
            k += 1
            if nb.get("type") == "video":
                bgs[i] = nb; n += 1
                if b.get("id") not in beats: beats.append(b.get("id"))
    for bid in beats:
        done.append((bid, "atlas-still", "generated still given the factory's camera move"))
    if n: log(f"  Camera: {n} generated still(s) moved like the Flow factory ({spice} of them Atlas depth-mesh spice)")
    return n


def refill_cards(data, pub, job, log=print, done=None, probe=None, pool=None, atlas=None):
    """2026-12-07 card-last: a headline card an earlier gate put in (its pool was empty) gives way to a picture now that the
    job's own pictures are pooled. -> how many cards were replaced. Runs inside every guard, so a re-splice repairs old renders."""
    done = done if done is not None else []
    cards = [(b, i) for b in data.get("beats") or [] for i, bg in enumerate(b.get("bgs") or [])
             if bg.get("legal_fill") and bg.get("type") == "graphic"]
    if not cards: return 0
    pub, job = Path(pub), Path(job)
    if pool is None:
        from . import short_variety
        try: pool = short_variety._pool(job, pub)
        except Exception: pool = []
        try: pool += _extra_pool(data, job, pub)
        except Exception as x: log(f"  legal gate: own pictures not pooled ({str(x)[:100]})")
    if not pool and not atlas: return 0
    used = _on_screen(data)
    n, beats = 0, []
    for b, i in cards:
        bgs = b["bgs"]; a = float(bgs[i].get("from") or 0)
        e = float(bgs[i + 1].get("from") or 0) if i + 1 < len(bgs) else float(b.get("dur") or 0)
        cb = _fill(b, a, max(0.1, e - a), pool, used, pub, probe, atlas)
        if cb.get("type") == "graphic": continue
        bgs[i] = cb; n += 1
        if b.get("id") not in beats: beats.append(b.get("id"))
    for bid in beats:
        done.append((bid, "card-fill", "text card from the legal gate replaced by this job's own picture"))
    if n: log(f"  legal gate: {n} text card(s) replaced by the job's own pictures (beats {', '.join(map(str, beats))})")
    return n


def _drop_blinks(bgs, b):
    """Gap fills (legal_fill, not a card) shorter than MIN_FILL, made by the gate before 2026-12-09 -> (bgs without them, n)
    or None. The slot's first bg is never dropped (the editor's slot frames hang on it)."""
    keep, n = [], 0
    for i, bg in enumerate(bgs):
        a = float(bg.get("from") or 0)
        e = float(bgs[i + 1].get("from") or 0) if i + 1 < len(bgs) else float(b.get("dur") or 0)
        if (bg.get("legal_fill") and bg.get("type") != "graphic" and 0 < e - a < MIN_FILL and keep and "slot" not in bg):
            n += 1; continue
        keep.append(bg)
    return (keep, n) if n else None


def enforce(data, pub, job, cfg, log=print, done=None, probe=None):
    """Cap third-party clips (see the module note). -> seconds of third-party footage taken out."""
    done = done if done is not None else []
    if not cfg.get("legal_sources", True): return 0.0
    from . import source_visuals
    if source_visuals.own(job): return 0.0
    pub, job = Path(pub), Path(job)
    atlas = _atlas(cfg, pub, log)
    try: refill_cards(data, pub, job, log, done, probe, atlas=atlas)
    except Exception as x: log(f"  legal gate: card refill skipped ({str(x)[:100]})")
    cap = float(cfg.get("legal_clip_max") or 4.0)
    runtime = sum(float(b.get("dur") or 0) for b in data.get("beats") or [])
    budget = float(cfg.get("legal_third_party_share") or 0.15) * runtime
    pool, cut, used = None, 0.0, _on_screen(data)
    for b in data.get("beats") or []:
        bgs = b.get("bgs") or []
        blinks = _drop_blinks(bgs, b)
        if blinks:   # an older gate's blink fill: removed here, so the cap below hands its time to a neighbour
            b["bgs"] = bgs = blinks[0]
            done.append((b.get("id"), "legal-source", f"{blinks[1]} blink fill(s) under {MIN_FILL:g}s folded into a neighbour"))
        out, changed = [], []
        for i, bg in enumerate(bgs):
            a = float(bg.get("from") or 0)
            e = float(bgs[i + 1].get("from") or 0) if i + 1 < len(bgs) else float(b.get("dur") or 0)
            L = max(0.0, e - a)
            if not third_party(bg) or L <= 0:
                out.append(bg); continue
            if bg.get("quote"):   # an old quote (own sound): left alone, never made again (legal_sources)
                log(f"  legal gate {b.get('id')}: a source quote with its own sound is still in this beat (made before the rule)")
                out.append(bg); budget -= L; continue
            keep = min(cap, L, max(0.0, budget))
            if keep < MIN_PIECE: keep = 0.0
            if keep >= L - 0.05:
                if bg.get("type") == "video" and bg.get("fit") != "portal" and not bg.get("seq"):
                    bg["fit"] = "portal"; changed.append("shown in the portal window")
                out.append(bg); budget -= L; continue
            if keep and L - keep < MIN_FILL:
                # job 20261209_164758 smoke [flash]: a 4.6 s slot became 4.0 s evidence + a 0.6 s blink of another picture.
                # The leftover goes to a neighbouring shot of our own instead: the one before runs longer (the source shot
                # starts later), else the next one starts earlier; with neither, the evidence gives up time for a real fill.
                prev = out[-1] if out else None
                nxt = bgs[i + 1] if i + 1 < len(bgs) else None
                own = lambda x: x is not None and not third_party(x) and not x.get("user")
                if own(prev) or own(nxt):
                    sb = dict(bg)
                    if sb.get("type") == "video" and not sb.get("seq"): sb["fit"] = "portal"
                    if own(prev): sb["from"] = round(a + L - keep, 3)
                    else: nxt["from"] = round(a + keep, 3)
                    out.append(sb); budget -= keep; cut += L - keep
                    changed.append(f"{L:.1f}s source shot -> {keep:.1f}s evidence; the {L - keep:.1f}s left joins the "
                                   f"{'shot before' if own(prev) else 'next shot'}")
                    continue
                keep = L - MIN_FILL if L - MIN_FILL >= MIN_PIECE else 0.0
            if keep:
                sb = dict(bg)
                if sb.get("type") == "video" and not sb.get("seq"): sb["fit"] = "portal"
                out.append(sb); budget -= keep
            if pool is None:
                from . import short_variety
                try: pool = short_variety._pool(job, pub)
                except Exception: pool = []
                try: pool += _extra_pool(data, job, pub)
                except Exception as x: log(f"  legal gate: own pictures not pooled ({str(x)[:100]})")
            rest = L - keep; k = max(1, math.ceil(rest / FILL_MAX)); step = rest / k
            for j in range(k):   # a new picture every few seconds, each fitting what is said in its own stretch
                out.append(_fill(b, a + keep + j * step, step, pool, used, pub, probe, atlas))
            cut += rest
            changed.append(f"{L:.1f}s source shot -> {keep:.1f}s evidence + {L - keep:.1f}s of our own")
        if changed:
            b["bgs"] = out
            done.append((b.get("id"), "legal-source", "; ".join(changed)))
    cards = sum(1 for b in data.get("beats") or [] for bg in b.get("bgs") or [] if bg.get("legal_fill") and bg.get("type") == "graphic")
    if cards: log(f"  legal gate: {cards} stretch(es) got a headline card - nothing else in this job to show there")
    if cut: log(f"  legal gate: {cut:.0f}s of another creator's footage replaced (clips <= {cap:g}s, "
                f"<= {100 * float(cfg.get('legal_third_party_share') or 0.15):.0f}% of the runtime)")
    return cut


def fill_empty(data, pub, job, cfg, log=print, done=None, probe=None):
    """2026-12-10 owner, Joe Kent Short 2:15 ("black screen showing source fired"): b9's source shot had no legal budget left
    (0.0 s evidence + 18.2 s of our own), then short_variety._uncut took out those fills as face cutaways - the beat had
    no picture at all and rendered 18 s of dark backdrop under its captions. A beat is never left empty: it gets our own
    pictures (a new one every FILL_MAX s), a card only with nothing at all to show. -> beats filled."""
    done = done if done is not None else []
    pub, job = Path(pub), Path(job)
    pool, atlas, n = None, None, 0
    used = {bg.get("src") for b in data.get("beats") or [] for bg in b.get("bgs") or []}
    for b in data.get("beats") or []:
        dur = float(b.get("dur") or 0)
        if b.get("id") == "end" or dur <= 0: continue
        bgs = b.get("bgs") or []
        holes = [i for i, bg in enumerate(bgs) if bg.get("type") == "hole"]
        if holes:   # 2026-12-10: slots the face rule emptied (short_variety._uncut) get our own pictures, never nothing
            if pool is None:
                from . import short_variety
                try: pool = short_variety._pool(job, pub)
                except Exception: pool = []
                try: pool += _extra_pool(data, job, pub)
                except Exception as x: log(f"  empty beat: own pictures not pooled ({str(x)[:100]})")
                atlas = _atlas(cfg, pub, log)
            new = []
            for i, bg in enumerate(bgs):
                if bg.get("type") != "hole": new.append(bg); continue
                a = float(bg.get("from") or 0); e = float(bgs[i + 1].get("from") or dur) if i + 1 < len(bgs) else dur
                if e - a < 0.05: continue
                k = max(1, math.ceil((e - a) / FILL_MAX)); step = (e - a) / k
                new += [_fill(b, a + j * step, step, pool, used, pub, probe, atlas) for j in range(k)]
                done.append((b.get("id"), "empty-beat", f"{e - a:.1f}s the face rule emptied: {k} of our own filled it"))
            b["bgs"] = bgs = new; n += 1
            if bgs: bgs[0]["from"] = 0.0 if float(bgs[0].get("from") or 0) <= 0.3 else bgs[0]["from"]
        lead = float(bgs[0].get("from") or 0) if bgs else dur
        if bgs and lead <= 0.3: continue
        if pool is None:
            from . import short_variety
            try: pool = short_variety._pool(job, pub)
            except Exception: pool = []
            try: pool += _extra_pool(data, job, pub)
            except Exception as x: log(f"  empty beat: own pictures not pooled ({str(x)[:100]})")
            atlas = _atlas(cfg, pub, log)
        # 2026-12-10 ($40 Trillion Short 1:12-1:36): the face rule took out a beat's FIRST pictures but a later one stayed, so
        # the beat opened on 23 s of dark backdrop; a leading gap is filled the same way as an empty beat
        k = max(1, math.ceil(lead / FILL_MAX)); step = lead / k
        b["bgs"] = [_fill(b, j * step, step, pool, used, pub, probe, atlas) for j in range(k)] + bgs
        b["bgs"][0]["from"] = 0.0; b["bgs"][0].pop("cut", None)
        n += 1
        done.append((b.get("id"), "empty-beat", f"no picture left in a {dur:.1f}s beat: {k} of our own filled it" if not bgs else
                     f"the first {lead:.1f}s of the beat had no picture: {k} of our own filled it"))
    return n


def _stock_licenses(job):
    """{file name: {license, page, credit, author, src}} from the stock picks (footage.fill's footage.json files)."""
    out = {}
    for f in Path(job).rglob("footage.json"):
        try: st = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError): continue
        for picks in (st.get("picked") or {}).values():
            for c in picks or []:
                name = Path(str(c.get("file") or "")).name or f"{c.get('src')}_{c.get('id')}"
                out[name] = {k: c.get(k) for k in ("src", "license", "page", "credit", "author", "id")}
    return out


def _kind(bg):
    tag = str(bg.get("tag") or "").upper()
    if bg.get("user"): return "own footage", "the owner's own video"
    if third_party(bg): return "third-party evidence", "primary-source evidence: <= 4 s, picture-in-picture, credited, muted, under our commentary"
    if "GENERATED" in tag or "CARD" in tag or bg.get("type") == "graphic": return "own (generated)", "made by this pipeline (AI picture, chart, card, 3D)"
    if any(s in tag for s in ("PEXELS", "PIXABAY", "STOCK", "COMMONS", "PRELINGER", "ARCHIVE", "NASA", "DVIDS", "OPENVERSE")):
        return "stock / public domain", "see license"
    return "own (generated)", "made by this pipeline"


def manifest(data, pub, job, kind="explainer"):
    """<job>/licenses.json[kind] = every shot with its source and license; returns the record."""
    job = Path(job); stock = _stock_licenses(job)
    rows, third = [], 0.0
    for b in data.get("beats") or []:
        bgs = b.get("bgs") or []
        for i, bg in enumerate(bgs):
            a = float(bg.get("from") or 0)
            e = float(bgs[i + 1].get("from") or 0) if i + 1 < len(bgs) else float(b.get("dur") or 0)
            k, why = _kind(bg)
            r = {"beat": b.get("id"), "from": round(a, 2), "secs": round(max(0.0, e - a), 2), "src": bg.get("src") or bg.get("type"),
                 "tag": bg.get("tag"), "kind": k, "basis": why}
            lic = stock.get(Path(str(bg.get("src") or "")).name)
            if lic: r.update(kind="stock / public domain", license=lic)
            if bg.get("side_credit"): r["credit"] = bg["side_credit"]
            if k == "third-party evidence": third += r["secs"]
            rows.append(r)
    runtime = sum(float(b.get("dur") or 0) for b in data.get("beats") or []) or 1.0
    rec = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "runtime": round(runtime, 1), "third_party_secs": round(third, 1),
           "third_party_share": round(third / runtime, 3), "shots": rows}
    f = job / "licenses.json"
    try: allr = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError): allr = {}
    allr[kind] = rec
    f.write_text(json.dumps(allr, indent=1, ensure_ascii=False), encoding="utf-8")
    return rec
