"""Shorts get the explainer's visual variety (owner 2026-12-06, AI reckoning Short: "duplicate rendering in the Short ... Shorts
must use the same Asset Bible and depth-mesh variety as the Explainers. If a Short has to show the same picture twice, it must
use a different camera move (orbit, dolly, crane) so it doesn't look like a duplicate").

What went wrong: a Short beat runs 10-32 s, and a beat the director gave to the source played ONE source clip for all of it
(cutting.py leaves source clips whole), so 3 minutes were the same two podcast angles, beat after beat. An explainer covers the
same narration with a new picture every few seconds, and the job already HAS those pictures.

cutaways(): a source shot longer than MAX_RUN is broken up. The source keeps playing at its real moment (it is the evidence);
every few seconds a CUTAWAY of what is being said at that moment comes in over it, picked by the words spoken there from
  1. the job's Asset Bible pictures (the entity the line names, each of its angles), then
  2. the explainer's own pictures and clips for the same story (job/build/public), never another source clip,
and the source comes back from where it would be by then (no jump back, no repeat). Stills get camera_moves' designed depth
moves; a picture already used gets a move it has not had (camera_moves.framed_copy, repeat rule). Runs inside
beat_smoke.guard, so every Short render and beat splice gets it."""
import json
import re
import shutil
from pathlib import Path

MAX_RUN = 9.0      # a source shot longer than this gets cutaways
FIRST = 5.0        # the source moment plays this long first
SRC_SEG = 4.0      # then source segments of about this long ...
CUT = 3.5          # ... between cutaways of about this long
MIN_TAIL = 2.0     # never a source segment shorter than this at the end
CARD = re.compile(r"(title|end|subscribe|outro|intro)_?card", re.I)
STOP = set("that this with from they their there have been were what when where which will would about into than then them "
           "just like your more most also only even over some such very much many because while still here being does doing".split())


def _words(ws):
    return [w for w in (re.sub(r"[^a-z0-9]", "", str(x).lower()) for x in ws) if len(w) > 3 and w not in STOP]


def _stem(w):
    return w[:6]


def _source(bg):
    return str(bg.get("tag") or "").upper().startswith("SOURCE")


OPEN_CREDIT = re.compile(r"DVIDS|Wikimedia|NASA|Library of Congress|Internet Archive|National Archives|Public domain|CC0|CC BY",
                         re.I)


def _open(bg):
    """owner 2026-12-09: a picture from free media (DVIDS, Commons, NASA...: public domain / CC, credited on screen) may show
    a face - the face rule is about AI pictures and other people's footage, not the public-domain record."""
    if _source(bg) or bg.get("quote"): return False
    # owner 2026-12-10: faces in licensed free stock (Pexels / Pixabay / Coverr, commercial licence) are fine too - the
    # no-faces rule is for AI pictures and unlicensed footage. A stock person stays a stand-in: never captioned as the named one.
    if str(bg.get("tag") or "").upper().startswith("STOCK"): return True
    return bool(OPEN_CREDIT.search(str(bg.get("side_credit") or bg.get("credit") or "")))


def _has_face(path):
    """True when a picture (or a clip's frames) shows a person's face. owner 2026-12-04 (source-first, real people): a named
    person is shown from the source, never as an AI lookalike - 2026-12-06 the first cutaways put the explainer's generated
    'J.P. Morgan office' trio beside lines about Cembalest. A Short's people come from its source shots, so a cutaway never
    shows a face."""
    try:
        from . import reframe
        import cv2
        p = Path(path)
        frames = [cv2.imread(str(p))] if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp") else reframe._frames(p, k=3, width=640)
        return any(f is not None and reframe.faces(f, min_frac=0.03) for f in frames)
    except Exception:
        return True   # unsure: not a cutaway


def _pool(job, pub):
    """[{src (under the explainer's or the job's folder), type, tag, words, root, kind}] - every picture this job already has."""
    out = []
    try:
        from . import asset_bible
        bible = asset_bible.load(job) or {}
    except Exception:
        bible = {}
    for e in bible.get("entities") or []:
        files = [e.get("file")] + [a.get("file") if isinstance(a, dict) else a for a in (e.get("angles") or {}).values()]
        if e.get("kind") == "character": continue   # a person: the source shows them, never their reference picture
        for f in files:
            if f and (job / f).is_file():
                out.append({"src": f, "root": job, "type": "image", "tag": "GENERATED · ASSET BIBLE", "kind": "bible",
                            "words": {_stem(w) for x in (e.get("words") or []) + [e.get("name") or ""] for w in _words(str(x).split())}})
    ep = job / "build" / "public"; faced = {}
    from . import lookalike
    drawn = lookalike.flagged(job)
    try: ex = json.loads((ep / "teaser.json").read_text(encoding="utf-8"))
    except (OSError, ValueError): ex = {}
    for b in ex.get("beats") or []:
        bgs = b.get("bgs") or []
        for i, bg in enumerate(bgs):
            if bg.get("type") not in ("image", "video") or _source(bg) or bg.get("user") or bg.get("quote") or not bg.get("src"): continue
            if not (ep / bg["src"]).is_file(): continue
            if "/xa/" in str(bg["src"]): continue   # a copy this module / the legal gate placed: its original is in the pool
            if CARD.search(Path(bg["src"]).name) or "CARD" in str(bg.get("tag") or "").upper(): continue   # the explainer's own title / end card
            if lookalike._bid(bg["src"]) in drawn: continue   # a Flow picture of a real person (lookalike.py)
            if bg["src"] not in faced: faced[bg["src"]] = False if _open(bg) else _has_face(ep / bg["src"])
            if faced[bg["src"]]: continue
            a = float(bg.get("from") or 0); e_ = float(bgs[i + 1].get("from") or b.get("dur") or 0) if i + 1 < len(bgs) else float(b.get("dur") or 0)
            said = [w[0] for w in b.get("words") or [] if a - 1.0 <= float(w[1]) <= e_ + 1.0]
            ws = {_stem(w) for w in _words(said)}
            if ws:
                out.append({"src": bg["src"], "root": ep, "type": bg["type"], "tag": bg.get("tag") or "ILLUSTRATIVE", "kind": "explainer",
                            "words": ws, "start": bg.get("start"), "aspect": bg.get("aspect"),
                            **({"side_credit": bg["side_credit"]} if bg.get("side_credit") else {})})
    return out


def _segments(a, L):
    """[(from, length, is_source)] covering [a, a + L): source first, then cutaway / source alternating, source last."""
    segs, t, end = [], a, a + L
    segs.append((t, FIRST, True)); t += FIRST
    while end - t > MIN_TAIL + 2.5:   # room for a cutaway (2.5 s or more) and a source tail
        c = min(CUT, end - t - MIN_TAIL)
        segs.append((t, c, False)); t += c
        n = min(SRC_SEG, end - t)
        if end - (t + n) < MIN_TAIL + 2.5: n = end - t   # too little left for another cutaway: the source runs to the end
        segs.append((t, n, True)); t += n
    if t < end:   # fold the remainder into the last segment
        f, n, s = segs[-1]; segs[-1] = (f, n + (end - t), s)
    return segs


def _place(item, pub):
    """Copy the picture into the Short's public folder (media/xa/) -> its src there."""
    src = Path(item["root"]) / item["src"]
    try:   # 2026-12-09: already in this public folder (the explainer's own pictures): used where it is, never copied again
        return str(src.resolve().relative_to(Path(pub).resolve())).replace("\\", "/")
    except ValueError: pass
    dest = pub / "media" / "xa" / (item["kind"] + "_" + src.name)
    if not dest.is_file():
        dest.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(src, dest)
    return str(dest.relative_to(pub)).replace("\\", "/")


def _uncut(b):
    """Undo this module's cutaways in a beat: the cutaways and the source's continuation pieces go, the source shot they cut
    runs whole again (the next cutaways() pass cuts it afresh). -> cutaways removed."""
    out, n, last = [], 0, None
    for bg in b.get("bgs") or []:
        if "/xa/" in str(bg.get("src")):
            n += 1
            # owner 2026-12-10 ("make sure the background picture never gets deleted by the face rule again"): with no source
            # shot running under it, taking a cutaway out left the beat with NO picture ($40 Trillion Short 1:12-1:36). The
            # slot stays as a hole that legal_gate.fill_empty fills with one of our own pictures before the render.
            if last is None and not (out and out[-1].get("type") == "hole"):
                out.append({"type": "hole", "from": bg.get("from") or 0.0})
            continue
        if last is not None and bg.get("cut") and bg.get("src") == last.get("src") and _source(bg):
            continue   # the source carrying on after a cutaway
        out.append(bg); last = bg if _source(bg) and bg.get("type") == "video" else None
    b["bgs"] = out
    return n


def cutaways(data, pub, job, log=print, done=None, probe=None):
    """Break up long source shots in a Short with cutaways of what is said (see the module note). -> number of cutaways added."""
    pub, job = Path(pub), Path(job)
    done = done if done is not None else []
    if not ((data.get("h") or 1920) > (data.get("w") or 1080)) or pub.parent.name != "short": return 0
    pool = None
    from . import lookalike
    drawn = lookalike.flagged(job)
    for b in data.get("beats") or []:   # a cutaway made before the face rule: the beat is cut again from its source shot
        if any("/xa/" in str(bg.get("src")) and (lookalike._bid(bg["src"]) in drawn or (not _open(bg) and _has_face(pub / bg["src"])))
               for bg in b.get("bgs") or []):
            n = _uncut(b)
            done.append((b.get("id"), "source-run", f"{n} cutaway(s) with a face taken out (real people come from the source)"))
    used = {bg.get("src") for b in data.get("beats") or [] for bg in b.get("bgs") or [] if "/xa/" in str(bg.get("src"))}
    added = 0
    for b in data.get("beats") or []:
        bgs = b.get("bgs") or []
        out, changed = [], 0
        for i, bg in enumerate(bgs):
            a = float(bg.get("from") or 0)
            e = float(bgs[i + 1].get("from") or 0) if i + 1 < len(bgs) else float(b.get("dur") or 0)
            L = e - a
            if not (bg.get("type") == "video" and _source(bg) and not bg.get("quote") and not bg.get("user") and L > MAX_RUN):
                out.append(bg); continue
            if pool is None: pool = _pool(job, pub)
            if not pool:
                out.append(bg); continue
            st0 = float(bg.get("start") or 0)
            for f, n, is_src in _segments(a, L):
                if is_src:
                    sb = dict(bg, **{"from": round(f, 3)})
                    if f > a:
                        sb["start"] = round(st0 + (f - a), 3); sb["cut"] = True   # where the clip would be by now
                    if probe:
                        d = probe(bg["src"])
                        if d and sb.get("start", 0) + n + 0.5 > d: sb["freezeAt"] = round(max(0.1, d - sb.get("start", 0) - 0.12), 2)
                        elif d: sb.pop("freezeAt", None)
                    out.append(sb); continue
                said = {_stem(w) for w in _words([w[0] for w in b.get("words") or [] if f - 1.5 <= float(w[1]) <= f + n + 0.5])}
                def score(it):
                    s = len(it["words"] & said)
                    return (s >= 1, it["type"] == "image", s, it["kind"] == "bible", -len(it["words"]))
                fresh = [it for it in pool if _dest(it, pub) not in used]
                best = max(fresh, key=score) if fresh else None
                if best is None or not (best["words"] & said):
                    reuse = [it for it in pool if it["words"] & said]   # a repeat of a fitting picture (it gets a new move)
                    best = max(reuse, key=score) if reuse else best
                if best is None:   # nothing at all: the source just carries on
                    out.append(dict(bg, **{"from": round(f, 3), "start": round(st0 + (f - a), 3), "cut": True})); continue
                src = _place(best, pub); used.add(src)
                cb = {"type": best["type"], "src": src, "from": round(f, 3), "tag": best["tag"], "cut": True}
                if best.get("side_credit"): cb["side_credit"] = best["side_credit"]   # a free-licence clip keeps its credit
                if best["type"] == "video":
                    cb["rate"] = 1.0
                    if best.get("start"): cb["start"] = best["start"]
                    if (best.get("aspect") or 1.78) > 1.05: cb["fit"] = "frame"   # a 16:9 clip in a 9:16 Short: whole, not a sliver
                    if probe:
                        d = probe(src)
                        if d and (cb.get("start") or 0) + n + 0.5 > d: cb["freezeAt"] = round(max(0.1, d - (cb.get("start") or 0) - 0.12), 2)
                out.append(cb); changed += 1
        if changed:
            b["bgs"] = out; added += changed
            done.append((b.get("id"), "source-run", f"{changed} cutaway(s) of what is said over the long source shot"))
    if added: log(f"  Short variety: {added} cutaway(s) from the Asset Bible / explainer pictures over long source shots")
    return added


def _dest(item, pub):
    try: return str((Path(item["root"]) / item["src"]).resolve().relative_to(Path(pub).resolve())).replace("\\", "/")
    except ValueError: return "media/xa/" + item["kind"] + "_" + Path(item["src"]).name
