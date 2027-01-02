"""Post-render editing: replace one beat's visual in a finished video and splice it into the MP4 in place.

Shorts (Remotion): the beat's frame range of the Teaser composition is rendered again (same captions, graphics, narration) and
spliced into the MP4 between keyframes that sit exactly on the beat boundaries (added once per video, after the render or on the
first edit), so only that range is encoded. Explainers rendered with Remotion (the default since Oct 2026) work the same way: each
visual slot of the explainer's Teaser timeline (build/public/teaser.json) is a beat, its frame range is rendered again and spliced
in between keyframes on the slot boundaries. Older long videos (FFmpeg stitcher, presenter on): the visual slot clip is rendered
again, its section is rebuilt (captions/presenter are drawn over it) and the sections are joined again without re-encoding.

A job with both a Short and an explainer edits one at a time (state "edit_target": short | long; set from the job page).
Undo is a stack (edit/history/NNN): every applied edit keeps what it replaced (the old frames of that range, the timeline JSON,
the beat's review state), so edits can be undone one by one, newest first.

The new visual is fitted to the beat's slot automatically (or with the fit you pick):
  direct  - lengths match (or pictures/cards, which stretch to any length)
  trim    - longer footage: the middle segment of it
  speed   - longer footage: played up to 1.25x faster (then trimmed)
  slow    - shorter footage: slow motion up to 1.3x, then the last frame holds
  freeze  - shorter footage: plays, then the last frame holds
  loop    - shorter footage: plays again from the start
  still   - shorter footage: plays, then the beat's AI still / card fills the rest
Auto: trim when longer; when shorter, 'still' for beats that carry information, 'slow' for atmospheric beats."""
import hashlib
import json, math, re, shutil, subprocess, threading, time
from pathlib import Path
from . import media

FPS_S = 30                     # Remotion (Shorts)
BASE_RATE = 0.85               # footage plays slightly slowed everywhere
ENC_S = ["-c:v", "libx264", "-preset", "fast", "-crf", 18, "-pix_fmt", "yuv420p", "-profile:v", "high", "-r", FPS_S]
FITS = ("auto", "direct", "trim", "speed", "slow", "freeze", "loop", "still", "segment")
FIT_NAME = {"direct": "direct splice", "trim": "trimmed to a segment", "speed": "sped up", "slow": "slow motion, then hold",
            "freeze": "last frame held", "loop": "looped", "still": "footage, then a still fills the rest",
            "segment": "chunks of it, hard cuts", "hold": "picture held for the beat"}
USER_MAX = 1.5                 # fit-and-render: your footage plays 1/1.5x .. 1.5x at most

ATMOS = re.compile(r"\b(storm|rain|clouds?|sky|skies|night|dawn|dusk|sunset|sunrise|fog|mist|snow|wind|sea|ocean|waves?|desert|"
                   r"mountains?|forest|skyline|city lights|quiet|calm|silence|silent|darkness|landscape|horizon|weather|scenery)\b", re.I)
INFO = re.compile(r"\d|\b(hundred|thousand|million|billion|percent|said|says|told|according|announced|confirmed|reported|"
                  r"revealed|claims?|admitted|denied|because|minutes?|hours?|feet|miles|kilometres?|kilometers?)\b", re.I)

def atmospheric(vo):
    """True for mood/scenery beats (slow motion is fine there); False for beats that carry information."""
    names = len(re.findall(r"(?<![.!?]\s)(?<!^)\b[A-Z][a-z]{2,}", vo or ""))
    return bool(ATMOS.search(vo or "")) and not INFO.search(vo or "") and names < 2

# ---------------------------------------------------------------- fitting
def src_path(sd, item):
    t = item["type"]
    if t == "stock": return Path(sd) / "stock" / "clips" / f"{item['clip']['id']}.mp4"
    if t == "video": return Path(sd) / item["src"]
    return None

def is_user(item):
    """Your own file (supplied to a beat, or one of your clips): fit-and-render, no interpretation."""
    return bool(item.get("user") or item.get("own_n") or (item.get("clip") or {}).get("own"))

PINGPONG_MAX_S = 12.0           # longer clips are not reversed (ffmpeg's reverse holds the whole clip in memory)

def pingpong(sd, item):
    """-> (relative path, usable seconds) of the clip played forward then backward, made once next to the clip; None if it
    can't be made. Its last frame is its first, so a Loop over it never jumps."""
    src = src_path(sd, item)
    if not src or not src.is_file(): return None
    try:
        if media.dur(src) > PINGPONG_MAX_S: return None
        out = src.with_name(src.stem + "_pp.mp4")
        if not out.exists() or out.stat().st_mtime < src.stat().st_mtime:
            tmp = out.with_name(out.stem + ".part.mp4")
            media.ff("-i", src, "-filter_complex", "[0:v]split[a][b];[b]reverse[r];[a][r]concat=n=2:v=1:a=0,format=yuv420p[v]",
                     "-map", "[v]", "-an", "-c:v", "libx264", "-crf", 18, "-bf", 0, "-g", 30, tmp, timeout=600)
            tmp.replace(out)
        return str(out.relative_to(Path(sd))).replace("\\", "/"), round(max(0.2, media.dur(out) - 0.1), 3)
    except Exception:
        return None

def user_layout(sd, items, d, mode="auto"):
    """Fit-and-render for your own media: mechanical fitting only, never a substitute or an AI still.
    Footage plays at real speed (1.0x), sped up or slowed by up to 1.5x, trimmed, cut into 2-3 chunks (hard cuts), looped or held
    on its last frame; pictures are held for their share of the beat (no pan / zoom). Several files: hard cuts in your order."""
    lens = []
    for it in items:
        pth = src_path(sd, it)
        try: lens.append(max(0.2, media.dur(pth) - 0.1) if pth else None)   # a frame's margin: never ask for a time past the last frame
        except Exception: lens.append(None)
    vids = [i for i, L in enumerate(lens) if L]; out = []
    def emit(i, props, length): out.append((items[i], props, round(sum(x[3] for x in out), 3), length))
    if not vids:
        for i in range(len(items)): emit(i, {}, d / len(items))
        return out, "hold", "your picture(s) held for the beat, no motion added"
    if len(vids) < len(items):   # footage at real speed (trimmed if it doesn't fit), pictures share the rest (1.5 s each at least)
        rest = len(items) - len(vids); room = max(0.5, d - 1.5 * rest); nat = sum(lens[i] for i in vids); k = min(1.0, room / nat)
        left = max(0.0, d - nat * k)
        for i in range(len(items)):
            if i in vids: emit(i, {"rate": 1.0, **({"start": round(lens[i] * (1 - k) / 2, 3)} if k < 1 else {})}, lens[i] * k)
            else: emit(i, {}, left / rest)
        return out, "direct", "your footage at real speed, your pictures fill the rest"
    total = sum(lens); r = total / d; delta = d - total; why = ""
    if mode in ("auto", "direct") and abs(delta) <= 0.3: mode, why = "direct", "your footage is as long as the beat"
    elif mode == "auto":
        if delta < 0: mode = "speed" if r <= USER_MAX else ("trim" if r <= 2.5 else "segment")
        else: mode = "slow" if r >= 1 / USER_MAX else ("loop" if total >= 2.0 else "freeze")
        why = f"your footage is {abs(delta):.1f}s {'longer' if delta < 0 else 'shorter'} than the beat"
    if mode == "still": mode = "freeze"   # never fill with an AI still: the last frame of your footage holds
    if delta < -0.3 and mode in ("slow", "freeze", "loop", "direct"): mode = "trim"
    if delta > 0.3 and mode in ("trim", "speed", "segment", "direct"): mode = "freeze"
    last = len(items) - 1
    if mode == "direct":
        f = r   # within 0.3 s: a hair faster / slower so it ends with the beat
        for i in range(len(items)): emit(i, {"rate": round(f, 4)}, lens[i] / f)
    elif mode == "speed":
        f = min(USER_MAX, r); k = min(1.0, d / (total / f))
        for i in range(len(items)): emit(i, {"rate": round(f, 4), **({"start": round(lens[i] * (1 - k) / 2, 3)} if k < 1 else {})}, lens[i] / f * k)
    elif mode == "trim":
        for i in range(len(items)): a = lens[i] * d / total; emit(i, {"rate": 1.0, "start": round((lens[i] - a) / 2, 3)}, a)
    elif mode == "segment":   # 2-3 evenly spaced chunks of each file, hard cut together (more of the footage than one trimmed piece)
        n = 2 if r < 4 else 3
        for i in range(len(items)):
            a = lens[i] * d / total; c = a / n
            for j in range(n): emit(i, {"rate": 1.0, "start": round(max(0.0, lens[i] - c - 0.05) * j / (n - 1), 3)}, c)
    elif mode == "slow":
        f = max(1 / USER_MAX, r); alloc = [L / f for L in lens]; extra = max(0.0, d - sum(alloc))
        for i in range(len(items)):
            pr = {"rate": round(f, 4)}
            if i == last and extra > 0.05: pr["freezeAt"] = round(alloc[i] - 0.05, 3)
            emit(i, pr, alloc[i] + (extra if i == last else 0))
    elif mode == "loop":
        # owner 2027-01-01 ("a jerky snap each time a video with camera moves is replayed"): a plain loop restarts at frame 0,
        # so a camera move jumps from its end back to its start. The last clip slows to 1/1.5x and plays forward-and-back
        # (ping-pong) - the picture never jumps; a clip too long to reverse in memory holds its last frame (with drift) instead.
        for i in range(len(items)):
            pr = {"rate": 1.0}
            if i == last:
                pp = pingpong(sd, items[i])
                if pp:
                    k = round(1 / USER_MAX, 4); pr = {"rate": k, "pingpong": pp[0], "loop": round(pp[1] / k, 3)}
                else: pr["freezeAt"] = round(lens[i] - 0.05, 3)
            emit(i, pr, lens[i] + (max(0.0, delta) if i == last else 0))
    else:   # freeze
        mode = "freeze"
        for i in range(len(items)):
            pr = {"rate": 1.0}
            if i == last: pr["freezeAt"] = round(lens[i] - 0.05, 3)
            emit(i, pr, lens[i] + (max(0.0, delta) if i == last else 0))
    # each shot keeps playing 0.4 s under the next one (Teaser), so footage that is used to its end would run past its last
    # frame there (Remotion: "No frame found"): hold the last frame instead
    for it, pr, st, ln in out:
        if src_path(sd, it) and "loop" not in pr and "freezeAt" not in pr: pr["freezeAt"] = round(max(0.05, ln - 0.05), 3)
    return out, mode, why or FIT_NAME.get(mode, mode)

def layout(sd, items, d, mode="auto", vo="", filler=None):
    """-> (list of (item, props, start, length), mode used, why). props: rate / start / freezeAt / loop for videos.
    Your own files (fit-and-render) go to user_layout: mechanical fitting only."""
    if items and all(is_user(it) for it in items): return user_layout(sd, items, d, mode)
    lens = []
    for it in items:
        p = src_path(sd, it)
        try: lens.append(media.dur(p) if p else None)
        except Exception: lens.append(None)
    vids = [i for i, L in enumerate(lens) if L]
    out = []
    def place(alloc, props):
        t = 0.0
        for i, it in enumerate(items):
            out.append((it, props.get(i, {}), round(t, 3), alloc[i])); t += alloc[i]
    if not vids:   # pictures and cards: share the slot
        place([d / len(items)] * len(items), {}); return out, "direct", "pictures and cards stretch to any length"
    if len(vids) < len(items):   # footage at its own length, pictures/cards share the rest (at least 1.5 s each)
        nat = {i: lens[i] / items[i].get("rate", BASE_RATE) for i in vids}; rest = len(items) - len(vids)
        room = max(0.5, d - 1.5 * rest); k = min(1.0, room / sum(nat.values()))
        alloc = [nat[i] * k if i in nat else 0 for i in range(len(items))]
        left = max(0.0, d - sum(alloc))
        alloc = [a if i in nat else left / rest for i, a in enumerate(alloc)]
        props = {i: {"rate": items[i].get("rate", BASE_RATE), **({"start": round(lens[i] * (1 - k) / 2, 3)} if k < 1 else {})} for i in vids}
        place(alloc, props); return out, "direct", "footage at its own length, pictures fill the rest"
    rt = [it.get("rate", BASE_RATE) for it in items]   # each item's normal playback speed
    nat = [L / r for L, r in zip(lens, rt)]; total = sum(nat); delta = d - total
    why = ""
    if mode == "auto":
        if abs(delta) <= 0.3: mode, why = "direct", "the footage is as long as the beat"
        elif delta < 0: mode, why = "trim", f"the footage is {-delta:.1f}s longer than the beat"
        elif atmospheric(vo): mode, why = "slow", f"atmospheric beat, footage {delta:.1f}s short"
        else: mode, why = "still", f"the narration carries information; footage {delta:.1f}s short"
    if mode == "segment": mode = "trim"   # chunking is for your own footage (user_layout)
    if delta < -0.3 and mode in ("slow", "freeze", "loop", "still"): mode = "trim"
    if delta > 0.3 and mode in ("trim",): mode = "freeze"
    if delta > 0.3 and mode == "speed": mode = "slow"
    props = {i: {"rate": rt[i]} for i in range(len(items))}
    last = len(items) - 1
    if mode == "direct":
        alloc = [d * x / total for x in nat]
        if delta > 0: props[last]["freezeAt"] = round(nat[-1] - 0.05, 3)
    elif mode == "trim":
        alloc = [x * d / total for x in nat]
        for i in range(len(items)): props[i]["start"] = round((nat[i] - alloc[i]) * rt[i] / 2, 3)
    elif mode == "speed":
        f = min(1.25, total / d)
        alloc = [x / f for x in nat]; k = min(1.0, d / sum(alloc))
        for i in range(len(items)):
            props[i]["rate"] = round(rt[i] * f, 4)
            if k < 1: props[i]["start"] = round(lens[i] * (1 - k) / 2, 3)
        alloc = [a * k for a in alloc]
    elif mode == "slow":
        f = max(1 / 1.3, total / d)
        alloc = [x / f for x in nat]; extra = max(0.0, d - sum(alloc))
        for i in range(len(items)): props[i]["rate"] = round(rt[i] * f, 4)
        if extra > 0.05: props[last]["freezeAt"] = round(alloc[-1] - 0.05, 3); alloc[-1] += extra
    elif mode == "freeze":
        alloc = list(nat); props[last]["freezeAt"] = round(nat[-1] - 0.05, 3); alloc[-1] += max(0.0, delta)
    elif mode == "loop":
        alloc = list(nat); props[last]["loop"] = round(nat[-1], 3); alloc[-1] += max(0.0, delta)
    elif mode == "still":
        if filler is None or delta < 1.0:
            alloc = list(nat); props[last]["freezeAt"] = round(nat[-1] - 0.05, 3); alloc[-1] += max(0.0, delta)
            if filler is None and delta >= 1.0: why = (why + "; no still for this beat, so the last frame holds").lstrip("; ")
        else:
            items = list(items) + [filler]; alloc = list(nat) + [delta]
    place(alloc, props)
    return out, mode, why or FIT_NAME.get(mode, mode)

def filler_for(rv, bid):
    """The beat's best AI still / parallax / photo, else its headline card (for the 'still' fit)."""
    if not rv or bid not in rv.get("beats", {}): return None
    b = rv["beats"][bid]
    for rung in ("parallax", "still", "photo", "current", "supplied"):
        for cid in b["cands"]:
            c = rv["cands"][cid]
            if c["rung"] == rung and c.get("ok") and c["item"]["type"] in ("layers", "image") and not c.get("missing"): return c["item"]
    return b.get("skip_item")

# ---------------------------------------------------------------- items -> Remotion backgrounds
def to_bg(sd, item, props, start, story_subjects=False, dest=None, used=None):
    """A Remotion background for an item. dest = public dir to copy media into (Short timeline); else paths stay relative to sd."""
    sd = Path(sd); t = item["type"]
    def media_path(rel, sub):
        if dest is None: return rel
        dst = Path(dest) / "media" / sub / Path(rel).name; dst.parent.mkdir(parents=True, exist_ok=True)
        src_ = sd / rel
        # owner 2026-12-05: a re-made file with the same name (a redrawn scene) was never copied again - the splice showed the
        # OLD picture. The public copy is refreshed whenever the source differs (size or newer).
        if not dst.exists() or (src_.exists() and (src_.stat().st_size != dst.stat().st_size or src_.stat().st_mtime > dst.stat().st_mtime + 1)):
            shutil.copy2(src_, dst)
        if used is not None: used.append(rel)
        return f"media/{sub}/{Path(rel).name}"
    if t == "stock":
        c = item["clip"]; bg = {"type": "video", "src": media_path(f"stock/clips/{c['id']}.mp4", "stock")}
        tag = item.get("tag", "ILLUSTRATIVE" if story_subjects else "")
        if tag: bg["tag"] = tag
        if c.get("orient") == "landscape" and _tall(sd): bg["fit"] = "frame"
    elif t == "video": bg = {"type": "video", "src": media_path(item["src"], "fb")}; bg.update({"tag": item["tag"]} if item.get("tag") else {})
    elif t == "image":
        bg = {"type": "image", "src": media_path(item["src"], "fb"), "fit": item.get("fit", "frame"), "credit": item.get("short_credit", "")}
        if item.get("tag", "FILE"): bg["tag"] = item.get("tag", "FILE")
    elif t == "layers":
        bg = {"type": "layers", "layers": [media_path(x, "fb") for x in item["layers"]]}
        if item.get("tag"): bg["tag"] = item["tag"]
    else:
        bg = {"type": "graphic", "g": item["g"]}
        if item.get("tag"): bg["tag"] = item["tag"]   # ILLUSTRATION / SILHOUETTE
    if is_user(item):   # fit-and-render: no motion added (unless you asked for it), labelled as yours (dissolves in since 2027-01-01)
        bg["user"] = True
        if item.get("move"): bg["still"] = False
        if t in ("video", "stock"): bg["tag"] = item.get("tag") or "YOUR FOOTAGE"; bg.setdefault("rate", 1.0)
        elif t == "image": bg["tag"] = item.get("tag") or "FILE"
    props = dict(props)
    if props.get("pingpong") and t == "video": bg["src"] = media_path(props.pop("pingpong"), "fb")   # the forward-and-back copy
    props.pop("pingpong", None)
    bg.update(props); bg["from"] = round(start, 3)
    return bg

def _tall(sd):
    from .ladder import space
    sp = space(sd); return sp["h"] > sp["w"]

# ---------------------------------------------------------------- job kinds and timelines
def outputs(job):
    """Finished outputs the editor can open: ["short", "long"] (either or both)."""
    if _iv(job): return _ie().outputs(job)
    from .pipeline import Job
    s = Job(job).state; out = []
    if s.get("short_output") and (Path(job) / "short" / "public" / "teaser.json").exists(): out.append("short")
    if s.get("output") and Path(s["output"]).exists() and _long_kind(job): out.append("long")
    return out

def v2():
    """config post_edit_v2: explainer slot editing, the Short/Explainer switch and the extra chat actions (off = editor as before)."""
    from . import config
    return bool(config.load().get("post_edit_v2", False))

def _long_kind(job):
    """'explainer' (Remotion timeline: build/public/teaser.json newer than any FFmpeg section) | 'long' (FFmpeg sections) | None."""
    b = Path(job) / "build"; tj = b / "public" / "teaser.json"; secs = list(b.glob("sec_*.mp4"))
    if not v2(): return "long" if secs else None   # as before: only FFmpeg-stitched long videos have editable slots
    if tj.exists() and (not secs or tj.stat().st_mtime >= max(p.stat().st_mtime for p in secs)): return "explainer"
    return "long" if secs else None

def kind(job):
    """short | explainer | long | None. A job with both outputs edits the one in state 'edit_target' (default: the Short)."""
    if _iv(job): return _ie().kind(job)
    from .pipeline import Job
    s = Job(job).state; outs = outputs(job)
    if "short" in outs and (s.get("edit_target") != "long" or "long" not in outs or not v2()): return "short"
    if "long" in outs: return _long_kind(job)
    return None

def set_target(job, target):
    if _iv(job): return _ie().set_target(job, target)
    from .pipeline import Job
    if not v2(): raise ValueError("switching between the Short and the explainer is off (setting post_edit_v2)")
    if target not in ("short", "long"): raise ValueError("target must be short or long")
    if target not in outputs(job): raise ValueError(f"this job has no finished {'Short' if target == 'short' else 'long video'}")
    Job(job).save(edit_target=target)

TL = {"short": ("short/public", "short_output"), "explainer": ("build/public", "output")}   # Remotion timelines: public dir, state key

def _tl_pub(job, k): return Path(job) / TL[k][0]
def _tl_out(job, k):
    from .pipeline import Job
    return Path(Job(job).state[TL[k][1]])
def _tl_json(job, k): return json.loads((_tl_pub(job, k) / "teaser.json").read_text(encoding="utf-8"))

def _fr(x): return max(1, math.floor(x * FPS_S + 0.5))   # Math.round in the Teaser composition (halves round up)

def _slots(beat):
    """[(slot, [bg indexes])] of a Teaser beat: bgs that replaced one visual slot carry its number ("slot"); a sub-shot the
    camera-move cutter made ("cut": a new angle on the same picture, cutting.py) belongs to the slot before it; every other
    bg is the next slot. (2026-12-01: sub-shots counted as slots of their own, so "s1_8" had no ladder and read "Nothing
    fired", and every later shot was matched to the wrong visual.)"""
    out, nxt = [], 0
    for i, bg in enumerate(beat["bgs"]):
        if "slot" in bg: sl = bg["slot"]
        elif bg.get("cut") and out: sl = out[-1][0]
        else: sl = nxt
        if not isinstance(sl, int) or sl >= nxt: nxt = (sl + 1) if isinstance(sl, int) else nxt + 1
        if out and out[-1][0] == sl: out[-1][1].append(i)
        else: out.append((sl, [i]))
    return out

def explainer_layout(job):
    """Visual slots of a Remotion explainer: [{id, sid, si, vi, start, dur, label, vo, editable, visual, beat}] (seconds of the output)."""
    from .pipeline import Job
    tz = _tl_json(job, "explainer"); plan = Job(job).plan(); secs = plan["sections"]; out = []
    # owner 2026-12-04: matched by SECTION ID, not position - the cold open (and the source quotes) are beats of their own
    # before a section, so by position every label read one section late ("s8_5 Source clip" over s7_5's STAGE scene)
    at = {sec["id"]: k for k, sec in enumerate(secs)}
    beats = [b for b in tz["beats"] if b["id"] in at and not b.get("insert")]   # your inserts (insert.py) are not sections
    for b in beats:
        si = at[b["id"]]; sec = secs[si]; vis = ([{"id": "_title", "type": "chart"}] if si == 0 else []) + list(sec["visuals"])
        gs = _slots(b)
        for gi, (slot, idx) in enumerate(gs):
            f0 = b["bgs"][idx[0]]["from"]; f1 = b["bgs"][gs[gi + 1][1][0]]["from"] if gi + 1 < len(gs) else b["dur"]
            v = vis[slot] if slot < len(vis) else {}
            vo = " ".join(w[0] for w in b["words"] if f0 <= w[1] < f1)
            out.append({"id": f"{sec['id']}_{slot}", "sid": sec["id"], "si": si, "vi": slot, "start": round(b["start"] + f0, 3), "dur": round(f1 - f0, 3),
                        "label": sec["title"], "vo": (vo or sec["vo"])[:600], "editable": not str(v.get("id", "")).startswith("_"), "visual": v,
                        "beat": b["id"], "f0": f0, "f1": f1})
    return out

def tl_frames(job, k):
    """Frame ranges [a, e) of every editable unit of a Remotion timeline (Short beats; explainer slots + end card), and the total."""
    tz = _tl_json(job, k)
    return short_frames(tz) if k == "short" else _frames_of(tz)

def _teaser(job):
    return json.loads((Path(job) / "short" / "public" / "teaser.json").read_text(encoding="utf-8"))

def short_frames(tz):
    """Frame range [a, b) of each beat, as the Teaser composition places them."""
    import math
    fr = lambda s: max(1, math.floor(s * FPS_S + 0.5))   # Math.round in the Teaser composition (halves round up)
    total = int(-(-tz["total"] * FPS_S // 1))
    out = []
    for i, b in enumerate(tz["beats"]):
        a = fr(b["start"]) if b["start"] > 0 else 0
        e = fr(tz["beats"][i + 1]["start"]) if i + 1 < len(tz["beats"]) else total
        out.append((b["id"], a, e))
    return out, total

def slot_for(job, bid, k=None):
    """owner 2027-01-01 (job 20270101_063244): the editor slot that shows a beat a maker worked on. Shorts: the beat itself.
    Explainers: the conveyor / plan shot id (s1_11) -> the slot whose picture came from that shot (vid/s1_11.mp4,
    vid/s1_11_loop.mp4, or the lit card charts/_lit_s1_11.jpg drawn where it failed) -> e.g. "s1_4"; a slot id is returned as
    it is. None when the shot is not in the finished cut."""
    k = k or kind(job)
    if k == "short": return bid
    try: tz = _tl_json(job, "explainer")
    except (OSError, ValueError): return None
    sec = str(bid).split("_")[0]
    rx = re.compile(rf"(?:^|_lit_){re.escape(str(bid))}(?:_loop|_\d+)?$")
    for b in tz.get("beats") or []:
        if b.get("id") != sec or b.get("insert"): continue
        for sl, idx in _slots(b):
            for i in idx:
                stem = re.sub(r"\.\w+$", "", str(b["bgs"][i].get("src") or "").split("/")[-1])
                if rx.search(stem): return f"{sec}_{sl}"
    try:   # a conveyor shot with no picture in the cut is NOT the editor slot of the same name (another picture)
        cs = json.loads((Path(job) / "build" / "conveyor" / "state.json").read_text(encoding="utf-8"))
        if any(x == bid or str(x).startswith(f"{bid}#") for x in cs): return None
    except (OSError, ValueError):
        pass
    try:
        if any(x["id"] == bid for x in long_layout(job)): return bid
    except Exception:
        pass
    return None

def long_layout(job):
    """Sections and visual slots of a long video: [{id, sid, vi, start, dur, label, vo}] (start/dur in seconds of the output)."""
    if _long_kind(job) == "explainer": return explainer_layout(job)
    from .pipeline import Job
    from . import assemble
    j = Job(job); plan = j.plan(); s = j.state
    out, t = [], 0.0
    secs = plan["sections"]
    for si, sec in enumerate(secs):
        p = Path(job) / "build" / f"sec_{sec['id']}.mp4"
        if not p.exists(): break
        vis, bounds, slots, D, caps = assemble.layout(Path(job), si, sec, secs, s.get("captions", True))
        for vi, v in enumerate(vis):
            vo = " ".join(" ".join(c["words"]) for c in caps if bounds[vi] <= assemble.LEAD + c["start"] < bounds[vi + 1]) or sec["vo"]
            out.append({"id": f"{sec['id']}_{vi}", "sid": sec["id"], "si": si, "vi": vi, "start": round(t + bounds[vi], 3), "dur": round(slots[vi], 3),
                        "label": sec["title"], "vo": vo[:600], "editable": not str(v.get("id", "")).startswith("_"), "visual": v})
        t += media.dur(p)
    return out

def _is_own(bg):
    """A timeline background that is your own footage (clips.py): media/stock/own<N>_<beat>.mp4, own/own<N>.mp4, broll/own/..."""
    return bool(re.search(r"(^|/)own\d+(_|\.)|/own/", str(bg.get("src") or "")))

def _vis_source(v):
    """Editor-only note: where a long/explainer slot's picture came from (type, prompt, file, credit)."""
    if not v:
        return ""
    v = _stock_plain(v)
    if v.get("stock") and v.get("made_with"):
        return _planned({"stock": v["stock"]}) + " · made with: " + str(v["made_with"])[:400]
    if v.get("stock"):   # owner 2026-11-29: a stock / source clip won; the plan's AI prompt was only its search
        return _planned({"stock": v["stock"]}) + (f" · searched for: {str(v['prompt'])[:100]}" if v.get("prompt") else "")
    t = str(v.get("type") or v.get("kind") or "")
    lab = {"photo": "Photo", "image": "Image", "video": "Video", "chart": "Chart", "graphic": "Graphic",
           "generated": "AI image", "still": "AI image", "layers": "Layered image"}.get(t, t or "Picture")
    bits = [lab]
    if v.get("made_with"):   # owner 2026-12-11: what actually made the picture, not the plan's idea for it
        bits.append("made with: " + str(v["made_with"])[:400])
    elif v.get("prompt"):
        bits.append("planned prompt: " + str(v["prompt"])[:120])
    src = v.get("src") or v.get("file") or v.get("img") or ""
    if src:
        bits.append(Path(str(src)).name)
    if v.get("credit"):
        bits.append(str(v["credit"]))
    return " · ".join(bits)


RUNG_NAMES = {"own": "Your footage", "stock": "Stock footage", "photo": "Real photo", "source": "Source clip", "imagegen": "AI image",
              "meta chain": "Meta image → video (from a snapshot)", "meta video": "Meta video", "flow": "Google Flow video",
              "unreal": "Unreal MRQ", "blender": "Blender scene", "studio3d": "3D studio render", "still": "WanGP still", "animate": "WanGP animation", "parallax": "AI still + parallax",
              "simulation": "Physics simulation", "graphics": "Remotion graphics", "hyperframes": "HyperFrames motion graphic", "headline": "Headline card", "map": "Map",
              "cloud": "Cloud still", "reconstruction": "3D reconstruction", "illustration": "Illustration", "silhouette": "Silhouette"}
SITES = {"cloudflare": "Cloudflare", "hf": "Hugging Face", "chatgpt": "ChatGPT", "bing": "Bing", "meta": "Meta", "gemini": "Gemini"}


def rung_label(it):
    """Which ladder rung made this picture, in plain words (scrubber, editor, Newsroom), from what a timeline keeps:
    the item's rung/site when present, else its on-screen tag and file path. "" when unknown."""
    if not isinstance(it, dict): return ""
    tag = str(it.get("tag") or "").upper().replace("·", "·")
    src = str(it.get("src") or (it.get("layers") or [""])[0] or it.get("stock") or "").replace("\\", "/").lower()
    name = src.split("/")[-1]
    rung = str(it.get("rung") or ""); g = it.get("g") or {}
    if it.get("user") or it.get("own_n") or rung in ("own", "supplied"): return "Your footage"
    if rung == "meta chain" or "chain/" in src or re.search(r"_chain\.mp4$", name): return "Meta image → video (from a snapshot)"
    if rung == "imagegen" and it.get("site"): return f"{SITES.get(it['site'], it['site'])} image" + (" + parallax" if it.get("type") == "layers" else "")
    if rung == "source" or tag.startswith("SOURCE") or "source_excerpts/" in src: return "Source clip"
    if rung == "unreal" or "UNREAL" in tag: return "Unreal MRQ"
    if "ATLAS" in tag: return "Atlas scene (.js)"
    if rung == "blender" or "BLENDER" in tag: return "Blender scene"
    if rung == "studio3d" or tag in ("3D RENDER", "GENERATED · 3D") or "studio3d" in src: return "3D studio render"
    if rung == "flow" or "FLOW" in tag: return "Google Flow video"
    if rung == "meta video" or (tag.endswith("· META") and it.get("type") == "video"): return "Meta video"
    if rung == "simulation" or tag in ("SIMULATION", "SYNTHETIC") or src.endswith("_physics.mp4"):
        return "Physics simulation" + (" (synthetic data)" if tag == "SYNTHETIC" or g.get("synthetic") else "")
    if rung == "hyperframes" or "hyperframes_" in src: return "HyperFrames motion graphic"
    if rung == "graphics" or tag == "GRAPHICS" or "graphics/" in src: return "Remotion graphics"
    if rung == "headline" or g.get("kind") == "headline": return "Headline card"
    if rung == "map" or g.get("kind") in ("map", "route", "simmap"): return "Map"
    m = re.match(r"GENERATED · (\w+)", tag)
    if m and m.group(1).lower() in SITES: return f"{SITES[m.group(1).lower()]} image" + (" + parallax" if it.get("type") == "layers" else "")
    if "PARALLAX" in tag or rung == "parallax": return "AI still + parallax"
    if rung in ("still", "animate") or (tag == "GENERATED" and re.search(r"wangp|wan2|/stills/", src)):
        return "WanGP " + ("animation" if rung == "animate" else "still")
    if tag == "GENERATED": return "AI-made picture"   # owner 2026-12-21: a bare GENERATED tag said "WanGP still" for a Flow repair
    if "CLOUD" in tag or rung == "cloud": return "Cloud still"
    if rung == "photo" or it.get("credit") or "photo" in src: return "Real photo"
    if rung == "stock" or "stock/" in src or tag == "ILLUSTRATIVE":
        return "Stock footage" + (" (Pexels)" if name.startswith("px") else " (Pixabay)" if name.startswith("pb") else "")
    if rung == "reconstruction": return "3D reconstruction"
    if rung in ("illustration", "silhouette"): return rung.capitalize()
    return ""


def _beat_rungs(items):
    out = []
    for it in items:
        lab = rung_label(it)
        if lab and lab not in out: out.append(lab)
    return out


def _bg_source(bgs, sec):
    """Editor-only note for a Short beat: its timeline backgrounds (type, tag/credit, file), plus the
    plan section's AI-image prompt when the picture was generated."""
    notes = []
    for bg in bgs or []:
        it = _bg_item(bg)
        if not it:
            continue
        lab = {"video": "Video", "image": "Image", "layers": "Layered image", "graphic": "Graphic"}.get(it["type"], it["type"])
        det = it.get("tag") or it.get("short_credit") or ""
        src = it.get("src") or (it.get("layers") or [""])[0]
        n = lab + (f" · {det}" if det else "") + (f" · {Path(src).name}" if src else "")
        if n not in notes:
            notes.append(n)
    for v in (sec or {}).get("visuals") or []:
        if v.get("prompt"):
            n = "AI image · prompt: " + str(v["prompt"])[:120]
            if n not in notes:
                notes.append(n)
    return "; ".join(notes)


# ---------------------------------------------------------------- the ladder panel (owner, 2026-11-17)
# "at the top show which rung failed and how. For example Failed: stock: not found, Failed: AI image: rate limited. This way it will
# show which rung fired. show all this in a side panel next to scrubber."
_ANSI = re.compile(r"\x1b\[?[0-9;]*m?")
_FAILWORD = re.compile(r"(?i)\b(fail\w*|skipp\w*|nothing|rejected|timed? ?out|blocked|error|crash\w*|refused|limit|cooling|"
                       r"unavailable|couldn.t|can.t)\b|\bno (usable|coherent|image|service|photo|stock)")


def _clean(t, n=160):
    t = _ANSI.sub("", str(t or "")); t = re.sub(r"\s+", " ", t).strip()
    return t if len(t) <= n else t[:n - 1] + "\u2026"


def _split_why(why):
    """'stock: no coherent stock; graphics: crash (...)' -> [(rung, reason)]."""
    out = []
    for part in re.split(r";\s+(?=[A-Za-z][\w /-]{0,30}:\s)", why):
        m = re.match(r"\s*([A-Za-z][\w /-]{0,30}?):\s*(.*)$", part, re.S)
        if m: out.append((m.group(1).strip(), _clean(m.group(2))))
        elif part.strip(): out.append(("", _clean(part)))
    return out


def _stock_plain(v):
    """2026-12-10 (owner screenshot "Source: {'rung': 'archive', 'status': 'failed', ...}"): a slot's stock record can be a
    rung's result dict; a failed one is no stock at all, a found one is its file."""
    st = v.get("stock")
    if isinstance(st, dict):
        v = dict(v)
        v["stock"] = "" if st.get("status") in ("failed", "skipped", None) and not st.get("file") else str(st.get("file") or st.get("src") or "")
    return v


def _planned(v):
    """What a slot shows when no rung ran for it (planned by the script, or a source/stock match): one plain line."""
    if not v: return ""
    v = _stock_plain(v)
    if v.get("id") == "_title": return "Title card (designed from the video's title and first picture)"
    t = str(v.get("type") or "")
    if t == "chart":
        c = v.get("chart") or {}
        return f"Chart planned by the script ({c.get('kind', 'cards')}: {str(c.get('title') or c.get('caption') or c.get('text') or '')[:60]})"
    st = str(v.get("stock") or "").replace("\\", "/")
    if "source_excerpts/" in st: return "Source clip (the video's own footage)"
    if st: return f"{'Pixabay' if '/pb' in st else 'Pexels' if '/px' in st else 'Stock'} clip {Path(st).stem}"
    if t == "motion": return "Motion clip"
    if t == "still": return "AI picture"
    return t.capitalize() or "Picture"


def _vid(b):
    """The id the job log uses for a long-video slot: the plan visual's id (section 0's slots are one on from it: the title
    card comes first), else the layout id."""
    v = b.get("visual") or {}
    return v["id"] if v.get("id") else b["id"]   # "_title" for the title card (it used to borrow the first visual's ladder)


def _bubble(slots):
    """owner 2026-11-29: the winning rung first, then every rung that failed or was skipped ABOVE it, nearest first (bubbling up
    to the top rung); the "X already fired" skips below the winner are dropped."""
    for sl in slots:
        sl["failed"] = [f for f in sl.get("failed") or [] if "already fired" not in str(f[1])][::-1]
    return slots


def ladder(job, bid, k=None, visual=None):
    """What the visual ladder tried for a beat: [{"slot", "used", "failed": [[rung, reason], ...]}] (Shorts: from the fallback
    chains; explainers: from the job log)."""
    job = Path(job); k = k or kind(job)
    out = []
    if k == "short":
        f = job / "short" / "fallback" / "chains.json"
        try: ch = (json.loads(f.read_text(encoding="utf-8")) or {}).get(bid) or {}
        except (OSError, ValueError): ch = {}
        rows = ch.get("chain") or []
        if rows and all(isinstance(x, dict) for x in rows):   # 2026-12 format: one record per rung tried (was printed raw)
            fired = [x for x in rows if x.get("status") == "fired"]
            won = fired[-1] if fired else None
            def st(x): return "rejected after it rendered" if x.get("status") == "fired" else x.get("status")
            failed = [[str(x.get("rung") or ""), _clean(f"{st(x)}: {x.get('reason') or ''}" + (f" ({x['secs']:.0f}s)" if x.get("secs") else ""), 160)]
                      for x in rows if x is not won and not (x.get("status") == "skipped" and "already fired" in str(x.get("reason") or ""))]
            used = _clean(f"{won.get('rung')}: {won.get('reason') or ''}", 90) if won else None
            pv = (won.get("provider") or provider_of(won.get("reason"))) if won else ""
            return _bubble([{"slot": "#1", "used": used, "failed": failed, **({"rung": won.get("rung")} if won else {}),
                             **({"provider": pv} if pv else {})}])
        for i, line in enumerate(rows):
            line = _ANSI.sub("", str(line))
            m = re.match(r"^(.*?)  \((.*)\)$", line, re.S)
            head, why = (m.group(1), m.group(2)) if m else (line, "")
            used = head.split(" -> ")[-1].strip() if " -> " in head else re.sub(r"\s*\(.*$", "", head).strip()
            out.append({"slot": f"#{i + 1}", "used": _clean(used, 90), "failed": [list(x) for x in _split_why(why)]})
        return _bubble(out)
    lf = job / "log.txt"
    try: lines = lf.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError: return out
    rx = re.compile(rf"^\[[\d:]+\]\s+(?:still |graphics )?({re.escape(bid)}(?:_\d+)?)(?:#\d+)?:\s*(.*)$")
    slots = {}
    for ln in lines:
        m = rx.match(ln)
        if not m: continue
        sl = slots.setdefault(m.group(1), {"slot": m.group(1), "used": None, "failed": [], "_walk": set()})
        msg = _clean(m.group(2))
        named = re.match(r"^([A-Za-z][\w_]*): (failed|skipped|fired): (.*)$", _clean(m.group(2), 4000))
        if named:
            rung, status, why = named.group(1), named.group(2), named.group(3)
            if rung in sl["_walk"]:   # owner 2026-11-29: the ladder ran again (a resume): show only the latest walk
                sl.update(used=None, failed=[], _walk=set(), _won=None, rung=None, used_full=None)
            sl["_walk"].add(rung)
            if status == "fired":
                sl["used"] = _clean(f"{rung}: {why}", 90); sl["_won"] = sl["used"]; sl["rung"] = rung; sl["used_full"] = _clean(why, 2000)
                sl["provider"] = "Koda" if rung == "koda" else provider_of(why)
            else: sl["failed"].append([rung, _clean(f"{status}: {why}"), _clean(f"{status}: {why}", 2000)])
        elif _FAILWORD.search(msg): sl["failed"].append(["", msg, _clean(m.group(2), 2000)])
        else: sl["used"] = (sl["_won"] + " · " if sl.get("_won") else "") + _clean(msg, 90)   # the rung first, then where it was placed
    # owner, 2026-11-19: every picture says where it came from, even when no rung ran for it (a planned chart, a source or
    # stock match) - "No ladder record" left the viewer guessing whether everything had failed
    if visual is not None:
        sl = slots.setdefault(bid, {"slot": bid, "used": None, "failed": [], "_walk": set()})
        if visual.get("chart_rejected"): sl["failed"].insert(0, ["chart", str(visual["chart_rejected"])])
        if not sl["used"]: sl["used"] = _planned(visual) or None
    for sl in slots.values(): sl.pop("_walk", None); sl.pop("_won", None)
    return _bubble(list(slots.values()))


# owner 2027-01-01 ("Source: AI image. from what grok, cloudflare, flow, three.js, atlas? why no detail?"): the ladder names
# the exact maker, read from the fired record ("AI image (cloudflare) -> image-to-video").
PROVIDERS = [("cloudflare", "Cloudflare FLUX"), ("imagebot", "ImageBot"), ("grok", "Grok"), ("flow", "Google Flow"),
             ("bing", "Bing Image Creator"), ("chatgpt", "ChatGPT"), ("meta", "Meta AI"), ("gemini", "Gemini"),
             ("koda", "Koda"), ("pexels", "Pexels"), ("pixabay", "Pixabay"), ("openverse", "Openverse"),
             ("wikimedia", "Wikimedia Commons"), ("commons", "Wikimedia Commons"), ("archive.org", "Internet Archive"),
             ("stock finder", "Stock Finder"), ("stockfinder", "Stock Finder"), ("atlas", "Atlas STAGE (three.js)"),
             ("three.js", "STAGE (three.js)"), ("stage", "STAGE (three.js)"), ("blender", "Blender"), ("unreal", "Unreal"),
             ("rapier", "Rapier physics"), ("hyperframes", "HyperFrames"), ("remotion", "Remotion graphics"), ("wangp", "WanGP"),
             ("flux", "FLUX"), ("dvids", "DVIDS")]


def provider_of(why):
    """The maker named in a ladder record's reason (first one it mentions), else ""."""
    t = str(why or "").lower()
    best = None
    for key, name in PROVIDERS:
        m = re.search(rf"(?<![a-z]){re.escape(key)}(?![a-z])", t)
        if m and (best is None or m.start() < best[0]): best = (m.start(), name)
    return best[1] if best else ""


def _prompt_of(P, bid):
    """owner 2026-12-10: the prompt that made this beat's picture, shown over the scrubber."""
    r = P.get(bid) or {}
    return {"prompt": r.get("prompt", ""), "prompt_by": r.get("by", "")}


def _prov_maps(job):
    """build/provenance_trace.json (provider, licence, id, page - conveyor locks) and build/provenance.json (rung per beat)."""
    out = []
    for name in ("provenance_trace.json", "provenance.json"):
        try: out.append(json.loads((Path(job) / "build" / name).read_text(encoding="utf-8")))
        except (OSError, ValueError): out.append({})
    return out


def provenance_label(trace, prov, bid):
    """Spec 12-19 item 6: the exact rung and provider of one beat, for the job page. -> (label, record) or ("", None)."""
    t = trace.get(bid) or {}; p = prov.get(bid) or {}
    if not t and not p: return "", None
    rung = t.get("rung") or p.get("rung") or "?"
    provider = t.get("provider") or ""
    if not provider:
        m = re.match(r"\[([^\]]+)\]", str(p.get("made_with") or ""))
        provider = m.group(1) if m else ""
    bits = [f"rung {rung}"] + ([f"provider {provider}"] if provider else [])
    if t.get("licence"): bits.append(f"licence {t['licence']}")
    if t.get("id"): bits.append(f"id {t['id']}")
    if t.get("animated_still_from"): bits.append(f"animated from {t['animated_still_from']}")
    rec = {"rung": rung, "provider": provider, **{k: t[k] for k in ("licence", "id", "page", "author", "query") if t.get(k)}}
    return "Made by: " + " · ".join(bits), rec


def beats(job, want=None):
    """Timeline plus, per beat, `provenance` {rung, provider, licence, ...} and a "Made by:" line in its source note."""
    r = _beats_raw(job, want)
    try:
        trace, prov = _prov_maps(job)
        if trace or prov:
            for b in r.get("beats") or []:
                lab, rec = provenance_label(trace, prov, b.get("id"))
                if rec:
                    b["provenance"] = rec
                    b["source"] = f"{b['source']}; {lab}" if b.get("source") else lab
    except Exception:
        pass
    try: repaired(job, r, want)
    except Exception: pass
    return r


def repaired(job, r, want=None):
    """owner 2026-12-29 (s1_0: the panel said "chart" while a terminal clip played): a span the QC repair replaced after
    assembly says so in the beat's info - what plays now, which rung put it there and how - ahead of the planned source."""
    vert = (r or {}).get("kind") == "short" or want == "short"
    tl = Path(job) / ("short" if vert else "build") / "public" / "teaser.json"
    try: data = json.loads(tl.read_text(encoding="utf-8"))
    except (OSError, ValueError): return 0
    reps = {}
    for bt in data.get("beats") or []:
        for g in bt.get("bgs") or []:
            q = g.get("qc_repair") or {}
            if q.get("span"): reps[tuple(q["span"])] = q
    n = 0
    for b in (r or {}).get("beats") or []:
        a0 = float(b.get("start") or 0); a1 = a0 + float(b.get("dur") or 0)
        hit = [q for (x0, x1), q in reps.items() if min(a1, x1) - max(a0, x0) > 0.5]
        if not hit: continue
        q = hit[0]
        note = f"REPLACED after assembly by QC repair - {q.get('rung')}: {q.get('how') or ''}".strip()
        b["source"] = note + (f"; was: {b['source']}" if b.get("source") else "")
        b["prompt"], b["prompt_by"] = str(q.get("how") or ""), f"QC repair ({q.get('rung')})"
        n += 1
    return n


def _beats_raw(job, want=None):
    """The timeline for the job page: {kind, beats: [{id, start, dur, label, editable, rungs}]}. want: "short" / "long" to read
    that output's timeline without changing the editor's target (Newsroom's rung strip)."""
    if _iv(job): return _ie().beats(job)
    k = kind(job)
    if want == "short": k = "short"
    elif want == "long" and "long" in outputs(job): k = _long_kind(job)
    try:
        from . import beat_prompts
        P = beat_prompts.lookup(job, "short" if k == "short" else "long")
    except Exception: P = {}
    if k == "short":
        tz = _teaser(job)
        from .pipeline import Job
        plan = Job(job).short_plan() or {"sections": []}
        vo = {s["id"]: s["vo"] for s in plan["sections"]}; cta = {s["id"] for s in plan["sections"] if s.get("cta")}
        secs = {s["id"]: s for s in plan["sections"]}
        n = {}; c = 0
        for b in tz["beats"]:
            if not b.get("insert"): c += 1; n[b["id"]] = c
        return {"kind": "short", "beats": [{"id": b["id"], "start": b["start"], "dur": b["dur"], "vo": vo.get(b["id"], ""),
                                             "label": "Your insert" if b.get("insert") else f"Beat {n[b['id']]}",
                                             "editable": b["id"] not in cta and not b.get("insert"), "insert": bool(b.get("insert")),
                                             "own": bool(b.get("insert")) or any(_is_own(g) for g in b["bgs"]),
                                             "source": _bg_source(b["bgs"], secs.get(b["id"])),
                                             **_made(job, "short", b["id"], _beat_rungs([_bg_item(g) or g for g in b["bgs"]])),
                                             "ladder": ladder(job, b["id"], "short"),
                                             **_prompt_of(P, b["id"])} for b in tz["beats"]]}
    if k in ("long", "explainer"):
        tz = _tl_json(job, "explainer") if k == "explainer" else None
        def own(b):
            if b["visual"].get("own"): return True
            if not tz: return False
            tb = next((x for x in tz["beats"] if x["id"] == b.get("beat")), None)
            idx = next((ix for sl, ix in _slots(tb) if sl == b["vi"]), []) if tb else []
            return any(_is_own(tb["bgs"][i]) for i in idx)
        out = [dict({k2: b[k2] for k2 in ("id", "start", "dur", "label", "vo", "editable")}, own=own(b), source=_vis_source(b.get("visual")),
                    n=b.get("si", 0) + 1, pic=_vid(b),
                    **_made(job, k, b["id"], _beat_rungs([b.get("visual") or {}]), conv=_vid(b)),
                    ladder=ladder(job, _vid(b), k, visual=b.get("visual") or {}),
                    **_prompt_of(P, _vid(b))) for b in long_layout(job)]
        if tz:   # your inserts (insert.py): shown in the strip, taken out with undo
            out += [{"id": f"{b['id']}_0", "start": b["start"], "dur": b["dur"], "label": "Your insert", "vo": "", "editable": False,
                     "insert": True, "own": True, "source": None, "rungs": []} for b in tz["beats"] if b.get("insert")]
            out.sort(key=lambda x: x["start"])
        return {"kind": k, "beats": out}
    return {"kind": None, "beats": []}

# ---------------------------------------------------------------- workspaces (where a beat's candidates live)
def workspace(job, k=None):
    """Shorts: the job itself (short/review). Long videos: job/longedit, a Short-like workspace in 16:9."""
    k = k or kind(job)
    return Path(job) if k == "short" else Path(job) / "longedit"

def open_beat(job, bid, cfg, log):
    """Make sure the beat has a review entry with its current visual among the candidates, and thumbnails. -> rv"""
    if _iv(job): return _ie().open_beat(job, bid, cfg, log)
    from . import review
    job = Path(job); k = kind(job); ws = workspace(job, k); sd, rd = review._p(ws); rd.mkdir(parents=True, exist_ok=True)
    with review._lock(ws):
        rv = review.load(ws) or {"mode": "edit", "status": "closed", "next": 1, "beats": {}, "cands": {}}
        if k == "short":
            tz = _teaser(job); tb = next(b for b in tz["beats"] if b["id"] == bid)
            from .pipeline import Job
            sec = next(s for s in Job(job).short_plan()["sections"] if s["id"] == bid)
            b = rv["beats"].setdefault(bid, {"vo": sec["vo"], "secs": tb["dur"], "auto": [], "cands": [], "decision": "auto", "chosen": [],
                                             "uncertain": False, "why": "", "history": [], "busy": "", "msg": "", "notes": []})
            b["skip_item"] = review._skip_item(sec); b["secs"] = tb["dur"]
            if not b.get("current") and (b.get("chosen") if b.get("decision") == "chosen" else b.get("auto")):
                b["current"] = list(b["chosen"] if b.get("decision") == "chosen" else b["auto"])   # reviewed job: its pick is what the video shows
            if not b.get("current"):   # what the video shows now (older jobs have no candidates at all)
                cur = []
                for bg in tb["bgs"]:
                    it = _bg_item(bg)
                    if it: cur.append(review._add(rv, bid, it, "current", True, "in the video now"))
                b["current"] = cur
                if not b["auto"]: b["auto"] = cur
        else:
            _long_workspace(job, cfg)
            lb = next((x for x in long_layout(job) if x["id"] == bid), None)
            if lb is None: raise KeyError(f"no picture slot {bid} in this video's timeline")
            sec = {"id": bid, "vo": lb["vo"], "backdrop": {"kind": "headline", "kicker": "", "text": lb["label"][:60], "sub": ""}}
            b = rv["beats"].setdefault(bid, {"vo": lb["vo"], "secs": lb["dur"], "auto": [], "cands": [], "decision": "auto", "chosen": [],
                                             "uncertain": False, "why": "", "history": [], "busy": "", "msg": "", "notes": []})
            b["skip_item"] = review._skip_item(sec); b["secs"] = lb["dur"]
            if not b.get("current") and k == "explainer":   # what the video shows now: the slot's backgrounds from the timeline
                tz = _tl_json(job, "explainer"); tb = next(x for x in tz["beats"] if x["id"] == lb["beat"])
                idx = next(ix for sl, ix in _slots(tb) if sl == lb["vi"])
                cur = [review._add(rv, bid, it, "current", True, "in the video now")
                       for it in (_bg_item_from(tb["bgs"][i], _tl_pub(job, "explainer"), sd, f"{bid}_{n}") for n, i in enumerate(idx)) if it]
                b["current"] = cur; b["auto"] = cur
                review._add(rv, bid, b["skip_item"], "headline", True, "text card summing up the beat")
            if not b.get("current"):
                src = job / "build" / f"v_{lb['sid']}_{lb['vi']}.mp4"; dst = sd / "current" / f"{bid}.mp4"; dst.parent.mkdir(parents=True, exist_ok=True)
                if src.exists() and not dst.exists(): shutil.copy2(src, dst)
                cur = [review._add(rv, bid, {"type": "video", "src": f"current/{bid}.mp4", "tag": "", "rate": 1.0}, "current", True, "in the video now")] if dst.exists() else []
                b["current"] = cur; b["auto"] = cur
                review._add(rv, bid, b["skip_item"], "headline", True, "text card summing up the beat")
        try:   # your own clips (own_clips) as one-click candidates on every beat
            from . import clips as _clips
            _clips.offer(job, sd, rv, bid, cfg, log)
        except Exception as e: log(f"  your clips not offered for {bid} ({str(e)[:80]})")
        for cid in b["cands"]:   # files of unused treatments may have been cleaned up
            rv["cands"][cid]["missing"] = not _item_exists(sd, rv["cands"][cid]["item"])
        review.save(ws, rv)
    review.thumbs(ws, cfg, log, [c for c in rv["beats"][bid]["cands"] if not rv["cands"][c].get("missing")])
    return review.load(ws)

def _bg_item_from(bg, pub, sd, name):
    """An explainer timeline background -> a candidate item in the edit workspace (media copied to <sd>/current/)."""
    t = bg.get("type"); cur = Path(sd) / "current"; cur.mkdir(parents=True, exist_ok=True)
    def take(rel):
        src = Path(pub) / rel; dst = cur / f"{name}{src.suffix.lower()}"
        if src.exists() and not dst.exists(): shutil.copy2(src, dst)
        return f"current/{dst.name}" if dst.exists() else None
    if t == "video":
        p = take(bg["src"]); return p and {"type": "video", "src": p, "tag": bg.get("tag", ""), "rate": bg.get("rate", 1.0)}
    if t == "image":
        p = take(bg["src"]); return p and {"type": "image", "src": p, "fit": bg.get("fit", "frame"), "tag": bg.get("tag", ""), "short_credit": bg.get("credit", "")}
    if t == "graphic": return {"type": "graphic", "g": bg["g"], **({"tag": bg["tag"]} if bg.get("tag") else {})}
    if t == "layers":
        ls = []
        for i, x in enumerate(bg["layers"]):
            src = Path(pub) / x; dst = cur / f"{name}_L{i}{src.suffix.lower()}"
            if src.exists() and not dst.exists(): shutil.copy2(src, dst)
            if not dst.exists(): return None
            ls.append(f"current/{dst.name}")
        return {"type": "layers", "layers": ls, **({"tag": bg["tag"]} if bg.get("tag") else {})}
    return None

def _made(job, k, bid, rungs, conv=None):
    """owner 2026-12-21 ("Made by: WanGP still; took 30 secs"): the beat's "Made by" words and the seconds its picture took.
    The ledger (made_ledger: Short director, smoke repair, editor splices) wins; explainers fall back to the conveyor's record."""
    from . import made_ledger
    rec = made_ledger.get(job, k, bid) or (made_ledger.get(job, k, conv) if conv else None)
    out = {"rungs": [rec["by"]] if rec and rec.get("by") else rungs}
    if rec and rec.get("took") is not None:
        out["took"] = rec["took"]
    elif conv:
        st = _conv_state(job).get(conv) or {}
        tries = [t for t in st.get("tries") or [] if isinstance(t, dict)]
        hit = next((t for t in reversed(tries) if t.get("ok") and t.get("rung") == st.get("rung")), None)
        if hit and hit.get("secs") is not None:
            out["took"] = round(float(hit["secs"]), 1)
            whole = sum(float(t.get("secs") or 0) for t in tries)
            if whole - out["took"] > 5: out["took_all"] = round(whole, 1)
    return out


_CONV = {}
def _conv_state(job):
    f = Path(job) / "build" / "conveyor" / "state.json"
    try: m = f.stat().st_mtime
    except OSError: return {}
    hit = _CONV.get(str(f))
    if hit and hit[0] == m: return hit[1]
    try: d = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError): d = {}
    _CONV[str(f)] = (m, d if isinstance(d, dict) else {}); return _CONV[str(f)][1]


def _bg_item(bg):
    """A timeline background back to a candidate item (paths relative to the short folder)."""
    t = bg.get("type")
    if t == "video": return {"type": "video", "src": "public/" + bg["src"], "tag": bg.get("tag", ""), **({"rate": bg["rate"]} if bg.get("rate") else {})}
    if t == "image": return {"type": "image", "src": "public/" + bg["src"], "fit": bg.get("fit", "frame"), "tag": bg.get("tag", ""), "short_credit": bg.get("credit", "")}
    if t == "layers": return {"type": "layers", "layers": ["public/" + x for x in bg["layers"]], "tag": bg.get("tag", "")}
    if t == "graphic": return {"type": "graphic", "g": bg["g"], **({"tag": bg["tag"]} if bg.get("tag") else {})}
    return None

def _item_exists(sd, it):
    t = it["type"]
    if t == "stock": return (Path(sd) / "stock" / "clips" / f"{it['clip']['id']}.mp4").exists()
    if t == "stock_rejected": return True
    if t in ("video", "image"): return (Path(sd) / it["src"]).exists()
    if t == "layers": return all((Path(sd) / x).exists() for x in it["layers"])
    return True

def _long_workspace(job, cfg):
    """job/longedit/short: plan (one section per visual slot), 16:9 space, entities, so the review tools work unchanged."""
    ws = Path(job) / "longedit"; sd = ws / "short"; sd.mkdir(parents=True, exist_ok=True)
    (sd / "space.json").write_text(json.dumps({"orient": "landscape", "still_res": "1920x1088", "i2v_res": "1280x720", "w": 1920, "h": 1080}), encoding="utf-8")
    if (Path(job) / "entities.json").exists() and not (ws / "entities.json").exists(): shutil.copy2(Path(job) / "entities.json", ws / "entities.json")
    pf = sd / "plan.json"
    old = {s["id"]: s for s in json.loads(pf.read_text(encoding="utf-8"))["sections"]} if pf.exists() else {}
    secs = []
    for b in long_layout(job):
        if not b["editable"]: continue
        v = b["visual"]; o = old.get(b["id"], {})
        prompt = o.get("still_prompt") or v.get("prompt") or f"Cinematic documentary shot illustrating: {b['label']}"
        secs.append({"id": b["id"], "title": b["label"], "vo": b["vo"], "still_prompt": prompt, "motion": o.get("motion", ""),
                     "queries": o.get("queries") or v.get("queries") or [" ".join(prompt.split()[:5])], "subject": o.get("subject"),
                     "backdrop": {"kind": "headline", "kicker": "", "text": b["label"][:60], "sub": ""}, "visuals": []})
    pf.write_text(json.dumps({"title": "long edit", "sections": secs}, indent=1), encoding="utf-8")
    return ws

# ---------------------------------------------------------------- preview and apply
_busy, _lk = {}, threading.Lock()


def _iv(job):
    """An interview job (interview_edit.py) - its own pieces, candidates and re-assembly."""
    try:
        from .interview_edit import is_interview
        return is_interview(job)
    except Exception: return False


def _ie():
    from . import interview_edit
    return interview_edit

def _plan_beat(job, bid, cids, fit, cfg):
    """Items for the chosen candidates, fitted to the beat. -> (k, ws, sd, rv, beat-info, fitted list, mode, why)"""
    from . import review
    job = Path(job); k = kind(job); ws = workspace(job, k); sd, _ = review._p(ws); rv = review.load(ws)
    if not cids: raise ValueError("pick at least one treatment")
    for cid in cids:
        if rv["cands"][cid]["item"]["type"] == "stock_rejected": review._ensure_clip(ws, cid, cfg, print); rv = review.load(ws)
    items = [rv["cands"][c]["item"] for c in cids]
    if k == "short":
        tz = _teaser(job); tb = next(b for b in tz["beats"] if b["id"] == bid); d = tb["dur"]; vo = rv["beats"][bid]["vo"]
    else:
        lb = next(x for x in long_layout(job) if x["id"] == bid); d = lb["dur"]; vo = lb["vo"]
    fit = fit if fit in FITS else "auto"
    lay, mode, why = layout(sd, items, d, fit, vo, filler_for(rv, bid))
    return k, ws, sd, rv, d, lay, mode, why

def _story(job):
    ef = Path(job) / "entities.json"
    return any(e.get("kind") != "person" for e in (json.loads(ef.read_text(encoding="utf-8")) if ef.exists() else []))

def preview(job, bid, cids, fit, cfg, log):
    """Half-resolution preview of the beat as it will look in the video (narration included). -> {video, fit, why}"""
    if _iv(job): return _ie().preview(job, bid, cids, fit, cfg, log)
    from . import review
    k, ws, sd, rv, d, lay, mode, why = _plan_beat(job, bid, cids, fit, cfg)
    pd = Path(job) / "edit" / "previews"; pd.mkdir(parents=True, exist_ok=True)
    out = pd / f"{bid}_{int(time.time())}.mp4"
    if k in TL:
        tz, (a, e) = _tl_props(job, k, sd, bid, lay, dest=None)
        _render(job, "Teaser", tz, out, cfg, log, frames=(a, e - 1), scale=0.5, audio=True)
    else:
        lb = next(x for x in long_layout(job) if x["id"] == bid)
        bgs = [review._urlify(to_bg(sd, it, p, s0, _story(job)), sd) for it, p, s0, _ in lay]
        tmp = out.with_name(out.stem + "_v.mp4")
        _render(job, "BeatClip", {"bgs": bgs, "dur": d, "w": 960, "h": 540}, tmp, cfg, log, audio=False)
        from .pipeline import Job
        outp = Path(Job(job).state["output"])
        media.ff("-i", tmp, "-ss", f"{lb['start']:.3f}", "-t", f"{d:.3f}", "-i", outp, "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-shortest", out)
        tmp.unlink(missing_ok=True)
    rel = out.resolve().relative_to(Path(job).resolve()).as_posix()
    return {"video": rel, "fit": mode, "why": why}

def _short_props(job, sd, bid, lay, dest):
    return _tl_props(job, "short", sd, bid, lay, dest)

def _tl_props(job, k, sd, bid, lay, dest, tz=None, swap_only=False):
    """Teaser props with this beat's (Short) / visual slot's (explainer) backgrounds replaced (media as http URLs for the preview
    renderer). -> (props, (a, e)), or with dest (the real splice) (props, (a, e), timeline to save).
    tz: a timeline already in memory, changed in place (apply_many swaps several slots into one timeline)."""
    from . import review
    tz = _tl_json(job, k) if tz is None else tz; pub = _tl_pub(job, k)
    story = _story(job)
    bgs = [to_bg(sd, it, p, s0, story, dest=dest) for it, p, s0, _ in lay]
    if k == "short":
        try:   # the speaker inset survives an edit (people.py)
            from . import people, config
            tb = next(b for b in tz["beats"] if b["id"] == bid)
            people.add_insets(sd, pub, {"id": bid, "vo": " ".join(str(w[0]) for w in tb.get("words", []))}, bgs,
                              people.ents_for(job), cfg=config.load(), log=lambda *_: None)
        except Exception:
            pass
        for b in tz["beats"]:
            if b["id"] == bid: b["bgs"] = bgs
        changed = bid
    else:   # explainer: replace one slot inside its section beat; the new bgs keep the slot number so the layout stays stable
        lb = next(x for x in explainer_layout(job) if x["id"] == bid); b = next(x for x in tz["beats"] if x["id"] == lb["beat"])
        # owner 2026-12-04: numbered by the beat's SLOTS, not list positions - since shot cuts (2026-11-29) a slot can hold several
        # sub-shots, so "slot = position" swapped the wrong picture and gave the edited slot no frames ("--frames" 22926-22925)
        for sl, ix in _slots(b):
            for i in ix: b["bgs"][i].setdefault("slot", sl)
        idx = next(ix for sl, ix in _slots(b) if sl == lb["vi"])
        for bg in bgs: bg["from"] = round(lb["f0"] + bg["from"], 3); bg["slot"] = lb["vi"]
        b["bgs"] = b["bgs"][:idx[0]] + bgs + b["bgs"][idx[-1] + 1:]
        changed = lb["beat"]
    frames = short_frames(tz)[0] if k == "short" else _frames_of(tz)[0]
    a, e = next((x[1], x[2]) for x in frames if x[0] == bid)
    if swap_only: return None, (a, e), tz   # apply_many: the camera-move pass runs once for the whole batch
    bid = changed
    from . import camera_moves, config as _cfg
    ccfg = _cfg.load()   # framed camera moves: stills pre-rendered for Remotion; the saved timeline only remembers each still's move
    props = camera_moves.framed_copy(tz, pub, ccfg, log=lambda *_: None, roots=None if dest is not None else {bid: sd})
    starts = dissolve_starts(props, camera_moves.first_framed_at(props) if camera_moves.mode(ccfg) == "framed" else set())
    if starts:   # a shot right after the edit dissolves over it (owner 2026-12-04: the OLD picture flashed at 13:10/13:39): render it too
        # ONE slot further: the edited shot plays only 0.4 s under the next slot, never under the one after it. Since beats
        # dissolve too (2026-12-05) a chain ran on to the end of the section (5,375 frames rendered for one slot).
        if e in starts:
            nxt = next((x[2] for x in frames if x[1] == e), None)
            if nxt is not None and nxt > e: e = nxt
    base = review.files_url(pub) + "/"; sdbase = review.files_url(sd) + "/"
    if k == "explainer": props["progress"] = False
    props["audio"] = base + props["audio"]
    for b in props["beats"]:
        for g in b["bgs"]:
            pre = base if (b["id"] != bid or dest is not None) else sdbase
            # 2026-12-14 (beat-editor smoke): an explainer section beat holds several slots; a slot spliced earlier has its
            # media in the timeline folder (pub), not the editor's workspace (sd) - previewing its neighbour asked sd for it
            # (404) and the preview render failed. Each file is served from where it is.
            def _root(rel, pre=pre):
                if pre is sdbase and not (Path(sd) / rel).exists() and (Path(pub) / rel).exists(): return base
                return pre
            if g.get("src") and not g["src"].startswith("http"): g["src"] = _root(g["src"]) + g["src"]
            if g.get("layers"): g["layers"] = [x if x.startswith("http") else _root(x) + x for x in g["layers"]]
            if (g.get("inset") or {}).get("src") and not g["inset"]["src"].startswith("http"): g["inset"]["src"] = base + g["inset"]["src"]
        for gr in b.get("graphics", []):
            th = gr.get("g", {}).get("thumb")
            if th and not str(th).startswith("http"): gr["g"]["thumb"] = base + th
    return (props, (a, e)) if dest is None else (props, (a, e), tz)

def dissolve_starts(props, framed=()):
    """Frames at which a shot crossfades over the one before it (Background.tsx / Teaser.tsx SeamIn: every shot but the very
    first (user files and cuts too, 2027-01-01) fades in over 0.9 s - a beat's first shot too, since 2026-12-05), plus framed shots. A splice ending there must also re-render that shot, or its first frames
    still dissolve from the OLD picture - which then flashes on screen for a moment."""
    from .camera_moves import _shots
    out = set(framed)
    for b, bg, st, _ in _shots(props):
        # owner 2026-12-05: a beat's first shot now dissolves in too (Teaser.tsx SeamIn), so it counts as well
        if st > 0:   # every shot change is a double exposure now (cuts too 2026-12-05; supplied clips too 2027-01-01)
            out.add(max(1, math.floor(st * FPS_S + 0.5)))
    return out


def _frames_of(tz):
    """tl_frames for an explainer timeline already in memory."""
    total = int(-(-tz["total"] * FPS_S // 1)); out = []
    for i, b in enumerate(tz["beats"]):
        gs = _slots(b) if b["id"] != "end" else [(0, list(range(len(b["bgs"]))))]
        nxt = _fr(tz["beats"][i + 1]["start"]) if i + 1 < len(tz["beats"]) else total
        for gi, (slot, idx) in enumerate(gs):
            st = b["start"] + b["bgs"][idx[0]]["from"] if b["bgs"] else b["start"]
            a = _fr(st) if st > 0 else 0
            e = _fr(b["start"] + b["bgs"][gs[gi + 1][1][0]]["from"]) if gi + 1 < len(gs) else nxt
            out.append((b["id"] if b["id"] == "end" else f"{b['id']}_{slot}", a, e))
    return out, total

def _render(job, comp, props, out, cfg, log, frames=None, scale=1.0, audio=True):
    from . import review, short
    rdir, bundle = review._bundle(log); out = Path(out); out.parent.mkdir(parents=True, exist_ok=True)
    if comp == "Teaser" and isinstance(props, dict) and props.get("beats"):
        try:   # owner 2026-12-05: a spliced beat passes the same bug catalog as a full render (beat_smoke.CATALOG)
            from . import beat_smoke
            tall = not (props.get("w") and props.get("h")) or float(props["h"]) > float(props["w"])
            beat_smoke.guard(props, Path(job) / ("short" if tall else "build") / "public", log)
        except Exception as e: log(f"  smoke guard skipped ({str(e)[:120]})")
    pf = out.with_name(out.stem + "_props.json"); pf.write_text(json.dumps(props), encoding="utf-8")
    cmd = [short._npx(), "remotion", "render", str(bundle), comp, str(out), f"--props={pf}", f"--gl={short._gl(cfg)}", f"--scale={scale}",
           "--log=error", *short.render_flags(cfg), "--crf=12" if scale >= 1 else "--crf=24", *short.render_browser_args(cfg, log)]
    if frames: cmd.append(f"--frames={frames[0]}-{frames[1]}")
    if not audio: cmd.append("--muted")
    p = None
    switched = False
    for attempt in range(4):
        p = subprocess.run(cmd, cwd=rdir, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800)
        blob = p.stdout + p.stderr
        if p.returncode == 0 and out.exists(): break
        if not switched and any("chrome-headless-shell" in a for a in cmd):
            switched = True
            cmd = short.pin_installed_chrome(cmd, cfg)
            log("  the render failed in Remotion's headless Chrome; trying again with the installed Chrome")
            continue
        if short.BROWSER_FLAKE not in blob: break
        time.sleep(5)
    pf.unlink(missing_ok=True)
    if p.returncode != 0 or not out.exists():
        err = next((l for l in (p.stdout + p.stderr).splitlines() if re.search(r"Error|error:", l) and "│" not in l), "")
        raise RuntimeError("render failed: " + re.sub(r"\x1b\[[0-9;]*m", "", err or (p.stdout + p.stderr).strip()[-300:])[:300])
    return out

def _fit_frames(seg, n, kf, log, tol=2):
    """owner 2027-01-01 (job 20261231_213933: an FFmpeg segment one frame short sent a 0.3 s flash fix to a full Remotion render
    and a whole-video re-encode - 16 min): a segment within `tol` frames of the slot is padded with its last frame (or trimmed)
    by FFmpeg. -> True when the segment now has exactly n frames."""
    got = _nframes(seg)
    if got == n: return True
    if got <= 0 or abs(got - n) > tol: return False
    tmp = Path(seg).with_name(Path(seg).stem + "_fit.mp4")
    try:
        vf = f"tpad=stop_mode=clone:stop={n - got}" if got < n else "null"
        media.ff("-i", seg, "-an", "-vf", vf, *ENC_S, "-frames:v", n, "-force_key_frames", kf, "-forced-idr", 1, tmp)
        if _nframes(tmp) != n: return False
        Path(tmp).replace(seg)
        log(f"  ffmpeg segment had {got} frames, expected {n}; {'padded with its last frame' if got < n else 'trimmed'} by FFmpeg")
        return True
    except Exception as ex:
        log(f"  frame fit failed ({str(ex)[:120]})"); return False


def _nframes(p):
    o = subprocess.run([media._bin("ffprobe"), "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries", "stream=nb_read_packets",
                        "-of", "csv=p=0", str(p)], capture_output=True, text=True).stdout.strip()
    m = re.search(r"\d+", o or "")   # some ffprobe builds print "412," here
    return int(m.group()) if m else 0

def ensure_keyframes(job, log, k="short"):
    """Remotion timelines (Short, explainer): one re-encode that puts a keyframe exactly on every beat / slot boundary, so a beat can
    be swapped without re-encoding the rest. Done on the first edit of a video (Shorts rendered before this existed, every explainer)."""
    job = Path(job); outp = _tl_out(job, k); kf = job / "edit" / ("keyframes.json" if k == "short" else f"keyframes_{k}.json")
    frames, total = tl_frames(job, k)
    stamp = {"size": outp.stat().st_size, "mtime": int(outp.stat().st_mtime), "frames": [a for _, a, _ in frames], "kfv": 2}
    if kf.exists() and json.loads(kf.read_text(encoding="utf-8")) == stamp: return
    log(f"Preparing the {'Short' if k == 'short' else 'explainer'} for editing (keyframes on beat boundaries, one time)...")
    t0 = time.time(); tmp = outp.with_name("_kf_" + outp.name)
    times = _kf_times(a for _, a, _ in frames)
    media.ff("-i", outp, "-map", "0:v", "-map", "0:a?", *ENC_S, "-force_key_frames", times, "-forced-idr", 1, "-c:a", "copy", "-movflags", "+faststart", tmp, timeout=7200)
    replace_file(tmp, outp, log)
    _stamp_keyframes(job, k)
    log(f"  done in {time.time() - t0:.0f}s")

def _kf_times(frames):
    """-force_key_frames times for these frame numbers: half a frame early, so a time like 29.566667 (frame 887 = 29.5666...)
    doesn't round past the frame and put the keyframe on the next one (then every splice fell back to a full re-encode)."""
    return ",".join(f"{(a - 0.5) / FPS_S:.6f}" for a in frames if a > 0)

DISSOLVE_TAIL = 15   # frames of the next shot re-rendered after an edited one: its 0.35 s dissolve (11 frames) + margin

def _seg_kf(job, k, a, e):
    """-force_key_frames for a segment of frames [a, e): its first frame and every slot boundary inside it (2026-12-14)."""
    try: inner = [x[1] - a for x in tl_frames(job, k)[0] if a < x[1] < e]
    except Exception: inner = []
    return "0" + ("," + _kf_times(inner) if inner else "")

def _stamp_keyframes(job, k):
    job = Path(job); outp = _tl_out(job, k); kf = job / "edit" / ("keyframes.json" if k == "short" else f"keyframes_{k}.json")
    kf.parent.mkdir(parents=True, exist_ok=True)
    kf.write_text(json.dumps({"size": outp.stat().st_size, "mtime": int(outp.stat().st_mtime), "frames": [a for _, a, _ in tl_frames(job, k)[0]],
                              "kfv": 2}), encoding="utf-8")   # kfv 2: keyframes placed half a frame early (exact on the boundary)

def _clear_prev(job):
    for p in list(Path(job).glob("output/*.prev")) + list(Path(job).glob("short/public/*.prev")) + list(Path(job).glob("build/*.prev")):
        p.unlink(missing_ok=True)

def _vstats(p, decode=True, window=None):
    """Frame count, audio fingerprint/duration and decode errors of a video (for checking a splice). decode=False skips the decode
    check (the 'before' stats never use it); window=(t0, t1) decodes only that stretch - a splice copies everything else bit for
    bit, so only the new beat and its two joins can break (2026-12-14: a 16-min explainer decoded twice cost ~56 s per edit)."""
    import hashlib
    a = subprocess.run([media._bin("ffmpeg"), "-v", "error", "-i", str(p), "-map", "0:a:0", "-c", "copy", "-f", "data", "-"], capture_output=True).stdout
    try: ad = float(subprocess.run([media._bin("ffprobe"), "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=duration", "-of", "csv=p=0", str(p)],
                                   capture_output=True, text=True).stdout.strip().strip(",") or 0)
    except ValueError: ad = 0.0
    win = ["-ss", f"{max(0.0, window[0]):.3f}"] if window else []
    dur = ["-t", f"{max(0.5, window[1] - max(0.0, window[0])):.3f}"] if window else []
    errs = subprocess.run([media._bin("ffmpeg"), "-v", "error", *win, "-i", str(p), *dur, "-f", "null", "-"], capture_output=True,
                          text=True).stderr.strip() if decode else ""
    return {"frames": _nframes(p), "audio_md5": hashlib.md5(a).hexdigest(), "audio_dur": ad, "decode_errors": len([l for l in errs.splitlines() if l.strip()])}

def _ostamp(p): p = Path(p); return {"size": p.stat().st_size, "mtime": int(p.stat().st_mtime)}

# ---------------------------------------------------------------- replacing the output file safely (Windows file locks)
LOCKED_MSG = "Can't replace the video file — it's open in another app. Close the player and retry."

class FileLocked(RuntimeError):
    pass

def locked(p):
    """True when another program holds the file open (Windows: an exclusive open fails with a sharing violation). Elsewhere False."""
    import os
    p = Path(p)
    if os.name != "nt" or not p.exists(): return False
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        h = k32.CreateFileW(str(p), 0x80000000 | 0x40000000 | 0x00010000, 0, None, 3, 0x80, None)   # read|write|DELETE, no sharing, OPEN_EXISTING
        if h in (None, wintypes.HANDLE(-1).value, -1, 0xFFFFFFFFFFFFFFFF):
            return ctypes.get_last_error() in (32, 33, 5)   # sharing / lock violation, access denied
        k32.CloseHandle(h); return False
    except Exception:
        return False

def replace_file(tmp, dst, log=print, wait=12.0):
    """Put tmp in place of dst. Never leaves a stray _edit_ / _kf_ file and never reports success unless dst really changed.
    1. dst locked by another app (player, Explorer preview, the page's own video stream): wait up to `wait` s for it to close,
       without trying the rename. 2. rename (atomic), retried a few times. 3. copy over dst in place (works while a reader shares
       the file for writing), with a backup copied back if that fails half-way. Fails with FileLocked (LOCKED_MSG)."""
    import os
    tmp, dst = Path(tmp), Path(dst); t0 = time.time(); said = False
    while locked(dst) and time.time() - t0 < wait:
        if not said: log(f"  {dst.name} is open in another app; waiting for it to close..."); said = True
        time.sleep(0.5)
    last = None
    if not locked(dst):
        for i in range(6):
            try: os.replace(tmp, dst); return "renamed"
            except PermissionError as e: last = e; time.sleep(0.4 * (i + 1))
    try:   # copy-over-write (a reader that shares write access, e.g. the server streaming the preview, doesn't block this)
        bak = dst.with_name("_bak_" + dst.name); shutil.copyfile(dst, bak)
        try:
            shutil.copyfile(tmp, dst)
            if dst.stat().st_size != tmp.stat().st_size: raise OSError("size mismatch after copy")
        except Exception:
            try: shutil.copyfile(bak, dst)
            except Exception: pass
            raise
        finally: bak.unlink(missing_ok=True)
        tmp.unlink(missing_ok=True); return "copied"
    except Exception as e:
        last = last or e
    tmp.unlink(missing_ok=True)   # no stray file next to the original; the original is unchanged
    log(f"  replace failed ({type(last).__name__}: {str(last)[:120]})")
    raise FileLocked(LOCKED_MSG)

def clean_leftovers(job):
    """Stray _edit_ / _kf_ / _bak_ files from older failed replaces."""
    for pat in ("_edit_*.mp4", "_kf_*.mp4", "_bak_*.mp4"):
        for d in (Path(job) / "output", Path(job) / "build"):
            for q in d.glob(pat) if d.exists() else []:
                try: q.unlink()
                except Exception: pass

# ---------------------------------------------------------------- undo stack (edit/history/NNN)
def _hroot(job): return Path(job) / "edit" / "history"

def history(job):
    """Applied edits that can be undone, oldest first: [{n, beat, kind, t, label}]."""
    if _iv(job): return []
    r = _hroot(job); out = []
    for d in sorted(r.glob("[0-9][0-9][0-9]")) if r.exists() else []:
        try: m = json.loads((d / "meta.json").read_text(encoding="utf-8")); out.append({"n": int(d.name), **{x: m.get(x) for x in ("beat", "kind", "t", "label")}})
        except Exception: pass
    return out

def _hnew(job):
    r = _hroot(job); r.mkdir(parents=True, exist_ok=True)
    n = max([int(d.name) for d in r.glob("[0-9][0-9][0-9]")] or [0]) + 1
    d = r / f"{n:03d}"; d.mkdir(); return d

def can_undo(job): return _ie().can_undo(job) if _iv(job) else (bool(history(job)) or any(Path(job).glob("output/*.prev")))

def status(job): return _busy.get(str(Path(job)), "")

_pending = {}   # job dir -> {beat id: (cids, fit)}: applies sent while one was running (go in together, apply_many)


def start_apply(job, bid, cids, fit, cfg, log):
    if _iv(job): return _ie().start_apply(job, bid, cids, fit, cfg, log)
    key = str(Path(job))
    with _lk:
        if _busy.get(key):
            # owner 2026-12-04: a beat applied while another is being spliced waits, and every waiting beat then goes into the
            # video in ONE pass (apply_many) instead of one full pass each
            _pending.setdefault(key, {})[bid] = (list(cids), fit)
            log(f"Edit {bid}: queued - it goes into the video together with the other waiting beats when the current splice ends")
            _busy[key] = _busy[key].split(" (+")[0] + f" (+{len(_pending[key])} queued)"
            return ""
        _busy[key] = f"Applying the new visual to {bid}..."
    def run():
        from .pipeline import Job
        from . import gpu_lock, editor_session
        jid = Path(job).name
        editor_session.apply_started(jid)   # the 15-min idle release never fires mid-apply
        try:
            with gpu_lock.holder(desc=f"editor-apply:{jid}:{bid}"):
                apply(job, bid, cids, fit, cfg, log)
                while True:   # the beats queued meanwhile, all in one pass
                    with _lk:
                        more = _pending.pop(key, {})
                        if more: _busy[key] = f"Applying {len(more)} queued beat(s) in one pass..."
                    if not more: break
                    apply_batch(job, [(b_, c_, f_) for b_, (c_, f_) in more.items()], cfg, log)
        except Exception as e:
            import traceback
            msg = LOCKED_MSG if isinstance(e, FileLocked) or "WinError 5" in str(e) or "WinError 32" in str(e) else str(e)[:300]
            log(f"Edit {bid} NOT applied: {msg} The video is unchanged.")
            if not isinstance(e, FileLocked): log(traceback.format_exc()[-800:])
            _busy[key + ":err"] = msg
            try: Job(job).save(edit_last={"beat": bid, "ok": False, "msg": msg, "t": time.time()})
            except Exception: pass
            try:
                from . import review
                ws = workspace(job)
                with review._lock(ws):
                    rv = review.load(ws)
                    if rv and bid in rv.get("beats", {}): rv["beats"][bid]["msg"] = f"Not applied: {msg}"; review.save(ws, rv)
            except Exception: pass
        finally:
            with _lk:
                _busy[key] = ""; left = _pending.pop(key, {})
            editor_session.apply_finished(jid)
            for b_, (c_, f_) in left.items():   # queued behind an edit that failed: never dropped - they run now (batched)
                start_apply(job, b_, c_, f_, cfg, log)
    _busy.pop(key + ":err", None)
    threading.Thread(target=run, daemon=True).start(); return ""

def apply_batch(job, items, cfg, log):
    """Several beats from the editor at once: items = [(bid, cids, fit)]. One beat -> apply(); more -> apply_many (one pass)."""
    from . import review
    if len(items) == 1: return apply(job, *items[0], cfg, log)
    job = Path(job); planned = []
    for bid, cids, fit in items:
        k, ws, sd, rv, d, lay, mode, why = _plan_beat(job, bid, cids, fit, cfg)
        planned.append((bid, cids, sd, lay, mode, why, ws))
        log(f"Edit {bid}: {', '.join(RUNG(rv, c) for c in cids)} -> {FIT_NAME.get(mode, mode)} ({why})")
    apply_many(job, [(bid, sd, lay) for bid, _, sd, lay, _, _, _ in planned], cfg, log,
               label=f"{len(planned)} beats: " + ", ".join(x[0] for x in planned))
    ws = planned[0][6]
    with review._lock(ws):
        rv = review.load(ws)
        for bid, cids, _, _, mode, why, _ in planned:
            b = rv["beats"].get(bid)
            if not b: continue
            b["edit"] = {"cands": list(cids), "fit": mode, "why": why, "t": time.strftime("%H:%M")}
            b["decision"], b["chosen"] = "chosen", list(cids); b["current"] = list(cids)
            b["msg"] = f"Applied ({FIT_NAME.get(mode, mode)}, with {len(planned) - 1} other beat(s) in one pass)."
            _ledger(job, kind(job), bid, rv, cids)
        review.save(ws, rv)


def apply(job, bid, cids, fit, cfg, log):
    """Render the beat with its new visual and splice it into the output MP4 in place (no re-render of other beats).
    What it replaces goes on the undo stack."""
    from . import review
    from .pipeline import Job
    job = Path(job); t0 = time.time()
    k, ws, sd, rv, d, lay, mode, why = _plan_beat(job, bid, cids, fit, cfg)
    user = all(is_user(rv["cands"][c]["item"]) for c in cids)
    log(f"Edit {bid}: {', '.join(RUNG(rv, c) for c in cids)} -> {'fit-and-render (your file, no AI): ' if user else ''}{FIT_NAME.get(mode, mode)} ({why})")
    clean_leftovers(job)
    _clear_prev(job)   # older single-step undo files: the stack replaces them
    outp = _tl_out(job, k) if k in TL else Path(Job(job).state["output"])
    pre = _vstats(outp, decode=False)
    try:
        bt = next(x for x in beats(job).get("beats", []) if x["id"] == bid); win = (float(bt["start"]) - 2.0, float(bt["start"]) + float(bt["dur"]) + 2.0)
    except Exception: win = None
    if not v2():   # as before: only the last edit can be undone (post_edit_v2 keeps every step)
        for h in history(job): shutil.rmtree(_hroot(job) / f"{h['n']:03d}", ignore_errors=True)
    hd = _hnew(job)
    try:
        b0 = (rv.get("beats", {}).get(bid) or {})
        meta = {"beat": bid, "kind": k, "t": time.strftime("%Y-%m-%d %H:%M"), "label": f"{bid}: {', '.join(RUNG(rv, c) for c in cids)}",
                "rv_state": {k2: b0.get(k2) for k2 in ("edit", "decision", "chosen", "current", "msg")}}
        if k in TL: meta.update(_apply_timeline(job, k, bid, sd, lay, cfg, log, hd))
        else: meta.update(_apply_long(job, bid, sd, lay, d, cfg, log, hd))
        meta["after"] = _ostamp(outp); meta["out"] = str(outp)
        (hd / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    except Exception:
        shutil.rmtree(hd, ignore_errors=True); raise
    with review._lock(ws):
        rv = review.load(ws); b = rv["beats"][bid]
        b["edit"] = {"cands": list(cids), "fit": mode, "why": why, "t": time.strftime("%H:%M")}
        b["decision"], b["chosen"] = "chosen", list(cids); b["current"] = list(cids)
        b["msg"] = f"Applied ({FIT_NAME.get(mode, mode)})."
        _ledger(job, k, bid, rv, cids)
        review.save(ws, rv)
    post = _vstats(outp, window=win if k in TL else None)   # the long (non-timeline) path re-joins sections: decode it all
    ver = {"frames_same": pre["frames"] == post["frames"], "decode_ok": post["decode_errors"] == 0,
           "audio_same": (pre["audio_md5"] == post["audio_md5"]) if k in TL else abs(pre["audio_dur"] - post["audio_dur"]) < 0.05,
           "frames": post["frames"]}
    j = Job(job); edits = j.state.get("edits", []); edits.append({"beat": bid, "fit": mode, "t": time.time(), "verify": ver, "kind": k, "h": int(hd.name), "user": user})
    fv = meta.get("frames_verified", True)
    ver["frames_verified"] = fv; ver["renderer"] = meta.get("renderer")
    msg = f"Spliced ({FIT_NAME.get(mode, mode)}, {meta.get('renderer') or 'ffmpeg'})." if fv else f"Applied, but the frame check failed: {meta.get('frames_check')}"
    j.save(edits=edits, edit_last={"beat": bid, "ok": bool(fv), "msg": msg, "t": time.time(), "bust": int(time.time())})
    log(f"Edit {bid}: applied - spliced into the video in {time.time() - t0:.0f}s; check: frames {'same' if ver['frames_same'] else 'CHANGED'}, "
        f"audio {'unchanged' if ver['audio_same'] else 'CHANGED'}, decoding {'clean' if ver['decode_ok'] else 'ERRORS'} (undo step {int(hd.name)})")

def _ledger(job, k, bid, rv, cids):
    """owner 2026-12-21: what made the spliced picture and how long it took, for the scrubber's "Made by" line."""
    try:
        from . import made_ledger
        cs = [rv["cands"][c] for c in cids if c in rv.get("cands", {})]
        if not cs: return
        by = " + ".join(c.get("made") or ("Your file" if is_user(c.get("item") or {}) else RUNG(rv, c["id"])) for c in cs)
        tk = [c["took"] for c in cs if c.get("took") is not None]
        made_ledger.note(job, k, bid, by, sum(tk) if tk else None)
    except Exception:
        pass

def RUNG(rv, cid):
    from .review import RUNG as R
    return R.get(rv["cands"][cid]["rung"], rv["cands"][cid]["rung"])

def _splice(job, k, outp, a, e, seg, log, keep_old=None):
    """Swap frames [a, e) of the output's video track for seg (exactly e - a frames, keyframe first) without re-encoding the rest;
    the narration track is kept as it is. keep_old: where to save the frames that were there (for undo). Replaces outp."""
    ed = Path(job) / "edit"; ed.mkdir(exist_ok=True)
    n = e - a; total = tl_frames(job, k)[1]
    parts = ed / "parts"; shutil.rmtree(parts, ignore_errors=True); parts.mkdir()
    cuts = [x / FPS_S - 0.001 for x in (a, e) if 0 < x < total]
    # 2026-12-14 (smoke test, 16-min explainer on F: at ~20 MB/s): the video was written four times per splice (video copy,
    # segments, join, mux) - ~160 s of a 295 s edit. Now twice: segments straight from the output, then join + narration in one.
    vcopy = outp
    if cuts: media.ff("-i", outp, "-map", "0:v", "-c", "copy", "-f", "segment", "-segment_times", ",".join(f"{c:.6f}" for c in cuts), "-reset_timestamps", 1, parts / "p%03d.mp4")
    else: media.ff("-i", outp, "-map", "0:v", "-c", "copy", parts / "p000.mp4")
    ps = sorted(parts.glob("p*.mp4")); mid = 1 if a > 0 else 0
    total_before = _nframes(outp)
    ok = len(ps) == len(cuts) + 1 and _nframes(ps[mid]) == n
    if keep_old is not None:
        if ok: shutil.copy2(ps[mid], keep_old)   # bit-exact old frames
        else: media.ff("-ss", f"{a / FPS_S:.6f}", "-i", vcopy, "-an", *ENC_S, "-frames:v", n, "-force_key_frames", _seg_kf(job, k, a, e), "-forced-idr", 1, keep_old)
    newv = ed / "video_new.mp4"
    tmp = outp.with_name("_edit_" + outp.name)
    if ok:   # join the parts and put the narration back in ONE pass
        lst = ed / "join.txt"; lst.write_text("".join(f"file '{(Path(seg) if i == mid else p).resolve().as_posix()}'\n" for i, p in enumerate(ps)), encoding="utf-8")
        media.ff("-f", "concat", "-safe", 0, "-i", lst, "-i", outp, "-map", "0:v", "-map", "1:a?", "-c", "copy", "-movflags", "+faststart", tmp)
        ok = _nframes(tmp) == total_before
        if not ok: tmp.unlink(missing_ok=True)
    if not ok:   # keyframes not where expected: re-encode the video track with the segment overlaid (slower, always correct)
        log("  keyframes didn't line up; re-encoding the video track once (slower)")
        times = _kf_times(x for _, x, _ in tl_frames(job, k)[0])
        media.ff("-i", vcopy, "-i", seg, "-filter_complex", f"[1:v]setpts=PTS-STARTPTS+{a / FPS_S:.6f}/TB[s];[0:v][s]overlay=eof_action=pass:enable='between(n,{a},{e - 1})'[v]",
                 "-map", "[v]", *ENC_S, "-force_key_frames", times, "-forced-idr", 1, newv, timeout=7200)
        media.ff("-i", newv, "-i", outp, "-map", "0:v", "-map", "1:a?", "-c", "copy", "-movflags", "+faststart", tmp)
    if abs(_nframes(tmp) - total_before) > 0: tmp.unlink(missing_ok=True); raise RuntimeError("the edited video has a different length; the original is unchanged")
    try: how = replace_file(tmp, outp, log)
    finally:
        Path(newv).unlink(missing_ok=True)
        shutil.rmtree(parts, ignore_errors=True)
    if how == "copied": log("  (the video was open elsewhere: written over it in place)")
    try:   # owner, 2026-11-24: every finished render goes to the main channel; edits within 10 min make one drop
        from . import youtube_main
        youtube_main.queue(job, delay=600)
    except Exception:
        pass

def rebuild_once(vsrc, ranges, total, out, kf_times):
    """The whole video track in ONE encode: the untouched stretches of vsrc and every new segment, in order (concat filter).
    Each untouched stretch is its own input (seeked), so no frames pile up in memory waiting for their turn."""
    ranges = sorted(ranges, key=lambda r: r[0]); pieces, t = [], 0
    for a, e, seg, _ in ranges:
        if a > t: pieces.append(("old", t, a))
        pieces.append(("new", seg, e - a)); t = e
    if t < total: pieces.append(("old", t, total))
    args, chain = [], []
    for i, pc in enumerate(pieces):
        if pc[0] == "old":
            _, a, e = pc; pre = max(0, a - 60)   # seek a little early, then trim exactly by frame
            args += ["-ss", f"{pre / FPS_S:.6f}", "-i", vsrc]
            chain.append(f"[{i}:v]trim=start_frame={a - pre}:end_frame={e - pre},setpts=PTS-STARTPTS,fps={FPS_S}[p{i}]")
        else:
            args += ["-i", pc[1]]; chain.append(f"[{i}:v]setpts=PTS-STARTPTS,fps={FPS_S}[p{i}]")
    flt = ";".join(chain) + ";" + "".join(f"[p{i}]" for i in range(len(pieces))) + f"concat=n={len(pieces)}:v=1:a=0[v]"
    fs = Path(out).with_suffix(".filter.txt"); fs.write_text(flt, encoding="utf-8")
    try:
        media.ff(*args, "-/filter_complex", fs, "-map", "[v]", *ENC_S, "-force_key_frames", kf_times, "-forced-idr", 1,
                 "-frames:v", total, out, timeout=10800)
    finally: fs.unlink(missing_ok=True)
    n = _nframes(out)
    if n != total: raise RuntimeError(f"rebuilt video has {n} frames, expected {total}; the original is unchanged")


def _trim_overlaps(ranges, ed, log):
    """owner 2026-12-08 (India explainer re-splice crash): a slot re-rendered up to the end of the shot its dissolve runs into
    can reach into the next edited slot (close slots: 19 pairs in one batch). Every segment comes from the SAME timeline, so
    the shared frames are identical: a later segment loses the frames the one before it already covers (head trimmed, one
    quick re-encode), and one wholly covered is dropped. -> ranges that don't overlap."""
    out, end = [], -1
    for a, e, seg, keep in sorted(ranges, key=lambda r: r[0]):
        if e <= end:
            log(f"  frames {a}-{e} already covered by the segment before; dropped"); continue
        if a < end:
            k = end - a; cut = Path(seg).with_name(Path(seg).stem + "_t.mp4")
            media.ff("-i", seg, "-an", "-vf", f"trim=start_frame={k},setpts=PTS-STARTPTS", *ENC_S, "-frames:v", e - end,
                     "-force_key_frames", "0", "-forced-idr", 1, cut)
            if _nframes(cut) != e - end: raise RuntimeError(f"trimmed {_nframes(cut)} frames, expected {e - end}")
            a, seg = end, cut
        out.append((a, e, seg, keep)); end = e
    if len(out) != len(ranges): log(f"  {len(ranges) - len(out)} segment(s) wholly inside a neighbour")
    return out


def _rejoin_by_clips(job, k, cfg, log, outp, frames, stop=lambda: False):
    """The repair route of the beat clips (owner 2026-12-08): the timeline (teaser.json, already edited) goes through the same
    chunked renderer as the full render, which keeps every clip whose shots are unchanged and renders only the rest; FFmpeg
    joins them and the result replaces the video."""
    from . import explainer, short, camera_moves
    root = job / ("short" if k == "short" else "build"); pub = root / "public"
    rdir = short._ensure_remotion(log)
    props = camera_moves.render_props(pub, cfg, log, stop) if camera_moves.mode(cfg) == "framed" else pub / "teaser.json"
    tmp = outp.with_name("_repair_rejoin.mp4")
    if k == "short":
        cmd = [short._npx(), "remotion", "render", "src/Root.tsx", "Teaser", str(tmp), f"--public-dir={pub}", f"--props={props}",
               *short.render_flags(cfg, log, job), "--jpeg-quality=95", "--crf=16", "--log=info", f"--gl={short._gl(cfg)}"]
    else:
        cmd = [short._npx(), "remotion", "render", "src/Root.tsx", "Teaser", str(tmp), f"--public-dir={pub}", f"--props={props}",
               *short.render_flags(cfg, log, job), f"--jpeg-quality={int(cfg.get('remotion_jpeg_quality', 90))}",
               f"--x264-preset={cfg.get('remotion_x264_preset', 'veryfast')}", "--crf=16", "--log=info", f"--gl={short._gl(cfg)}"]
    k_par = max(1, int(cfg.get("render_parallel", 3) or 1))
    t0 = time.time()
    explainer._render_chunked(job, cfg, log, stop, rdir, tmp, frames / explainer.FPS, k_par, cmd, pub=pub, cdir=root / "_chunks")
    media.ff("-i", tmp, "-c", "copy", "-movflags", "+faststart", outp); tmp.unlink(missing_ok=True)
    log(f"  repaired by beat clips: changed clips re-rendered and every clip joined again in {time.time() - t0:.0f}s")


def _splice_many(job, k, outp, ranges, log):
    """Several beats' frames swapped in ONE pass over the file (apply_many): ranges = [(a, e, seg, keep_old)], frame ranges that
    don't overlap. One copy of the video track, one cut at every boundary, one join, one remux - instead of all of that per beat.
    Falls back to one _splice per range when the keyframes don't line up."""
    ranges = sorted(ranges, key=lambda r: r[0])
    if any(r1[0] < r0[1] for r0, r1 in zip(ranges, ranges[1:])): raise ValueError("edited ranges overlap")
    ed = Path(job) / "edit"; ed.mkdir(exist_ok=True)
    total = tl_frames(job, k)[1]
    parts = ed / "parts"; shutil.rmtree(parts, ignore_errors=True); parts.mkdir()
    bounds = sorted({x for a, e, _, _ in ranges for x in (a, e) if 0 < x < total})
    vcopy = ed / "video_only.mp4"; media.ff("-i", outp, "-map", "0:v", "-c", "copy", vcopy)
    total_before = _nframes(vcopy)
    if bounds:
        media.ff("-i", vcopy, "-c", "copy", "-f", "segment", "-segment_times", ",".join(f"{x / FPS_S - 0.001:.6f}" for x in bounds),
                 "-reset_timestamps", 1, parts / "p%03d.mp4")
    else:
        shutil.copy2(vcopy, parts / "p000.mp4")
    ps = sorted(parts.glob("p*.mp4")); starts = [0] + bounds
    ok = len(ps) == len(starts)
    swap = {}
    if ok:
        for a, e, seg, keep in ranges:
            i = starts.index(a)
            if _nframes(ps[i]) != e - a: ok = False; break
            swap[i] = seg
            if keep is not None: shutil.copy2(ps[i], keep)
    newv = ed / "video_new.mp4"
    if ok:
        lst = ed / "join.txt"
        lst.write_text("".join(f"file '{Path(swap.get(i, q)).resolve().as_posix()}'\n" for i, q in enumerate(ps)), encoding="utf-8")
        media.ff("-f", "concat", "-safe", 0, "-i", lst, "-c", "copy", newv)
        ok = _nframes(newv) == total_before
    if not ok:
        # 2026-12-05: the old fallback spliced the ranges one at a time and every one re-encoded the whole video (44 min for a
        # 19-min explainer, x106 slots = days). Now: ONE re-encode with every new segment in place, keyframes forced at every
        # slot start so the next splice is a plain copy again.
        log(f"  keyframes didn't line up for a one-pass splice; rebuilding the video track once with all {len(ranges)} segment(s)")
        for a, e, seg, keep in ranges:
            if keep is not None and not Path(keep).exists():
                pre = max(0, a - 60)   # the undo copy of this range (seek near it, then trim exactly by frame)
                media.ff("-ss", f"{pre / FPS_S:.6f}", "-i", vcopy, "-vf", f"trim=start_frame={a - pre}:end_frame={e - pre},setpts=PTS-STARTPTS",
                         "-an", *ENC_S, keep, timeout=1800)
        Path(newv).unlink(missing_ok=True)
        rebuild_once(vcopy, ranges, total_before, newv, _kf_times(x for _, x, _ in tl_frames(job, k)[0]))
        shutil.rmtree(parts, ignore_errors=True)
    tmp = outp.with_name("_edit_" + outp.name)
    media.ff("-i", newv, "-i", outp, "-map", "0:v", "-map", "1:a?", "-c", "copy", "-movflags", "+faststart", tmp)
    if abs(_nframes(tmp) - total_before) > 0: tmp.unlink(missing_ok=True); raise RuntimeError("the edited video has a different length; the original is unchanged")
    try: how = replace_file(tmp, outp, log)
    finally:
        for q in (vcopy, newv): Path(q).unlink(missing_ok=True)
        shutil.rmtree(parts, ignore_errors=True)
    if how == "copied": log("  (the video was open elsewhere: written over it in place)")
    try:
        from . import youtube_main
        youtube_main.queue(job, delay=600)
    except Exception:
        pass


def _urlify_props(props, pub, k):
    from . import review
    base = review.files_url(pub) + "/"
    if k == "explainer": props["progress"] = False
    props["audio"] = base + props["audio"]
    def ver(rel):   # owner 2026-12-05: a re-made file under its old name was served stale ("MEDIA_ELEMENT_ERROR: Format error")
        try: return f"{base}{rel}?v={int((Path(pub) / rel).stat().st_mtime)}"
        except OSError: return base + rel
    for b in props["beats"]:
        for g in b["bgs"]:
            if g.get("src") and not g["src"].startswith("http"): g["src"] = ver(g["src"])
            if g.get("layers"): g["layers"] = [x if x.startswith("http") else ver(x) for x in g["layers"]]
            if (g.get("inset") or {}).get("src") and not g["inset"]["src"].startswith("http"): g["inset"]["src"] = base + g["inset"]["src"]
        for gr in b.get("graphics", []):
            th = gr.get("g", {}).get("thumb")
            if th and not str(th).startswith("http"): gr["g"]["thumb"] = base + th
    return props


def drop_beat(job, bid, log=print, k="short"):
    """Take one whole beat out of a finished Remotion video (owner 2026-12-07, repeat-line: India Short b10 only repeated b9's
    last sentence). The beat's frames are cut from the video and its seconds from the narration track (the timeline's audio),
    later beats move up, the timeline's total shrinks. Frame-exact: the whole file is re-encoded once (ENC_S). The old video
    and timeline are kept as an undo step (history/NNN: old_video.mp4, teaser.json). -> seconds removed."""
    from .pipeline import Job
    job = Path(job); outp = _tl_out(job, k); pub = _tl_pub(job, k); tz = _tl_json(job, k)
    frames, total = short_frames(tz) if k == "short" else _frames_of(tz)
    row = next((x for x in frames if x[0] == bid), None)
    if row is None: raise ValueError(f"no beat {bid}")
    _, a, e = row; i = next(n for n, b in enumerate(tz["beats"]) if b["id"] == bid)
    if i == len(tz["beats"]) - 1: raise ValueError("the last beat (end card) is not dropped")
    d = round(tz["beats"][i + 1]["start"] - tz["beats"][i]["start"], 3)
    hd = _hnew(job); shutil.copy2(pub / "teaser.json", hd / "teaser.json"); shutil.copy2(outp, hd / "old_video.mp4")
    pre = _nframes(outp); t0, t1 = a / FPS_S, e / FPS_S
    tmp = outp.with_name(outp.stem + "_drop.mp4")
    media.ff("-i", outp, "-filter_complex",
             f"[0:v]trim=end_frame={a},setpts=PTS-STARTPTS[v0];[0:v]trim=start_frame={e},setpts=PTS-STARTPTS[v1];"
             f"[0:a]atrim=end={t0:.4f},asetpts=PTS-STARTPTS[a0];[0:a]atrim=start={t1:.4f},asetpts=PTS-STARTPTS[a1];"
             "[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]", "-map", "[v]", "-map", "[a]", *ENC_S, "-c:a", "aac", "-b:a", "192k",
             "-movflags", "+faststart", tmp, timeout=1800)
    if abs(_nframes(tmp) - (pre - (e - a))) > 1: raise RuntimeError(f"drop {bid}: {_nframes(tmp)} frames, expected {pre - (e - a)}")
    vo = pub / str(tz.get("audio") or "voice.wav")
    if vo.is_file():
        shutil.copy2(vo, hd / ("old_" + vo.name)); vt = vo.with_name(vo.stem + "_drop" + vo.suffix)
        media.ff("-i", vo, "-filter_complex", f"[0:a]atrim=end={t0:.4f},asetpts=PTS-STARTPTS[a0];"
                 f"[0:a]atrim=start={t1:.4f},asetpts=PTS-STARTPTS[a1];[a0][a1]concat=n=2:v=0:a=1[a]", "-map", "[a]", vt, timeout=600)
        replace_file(vt, vo, log)
    replace_file(tmp, outp, log)
    del tz["beats"][i]
    for b in tz["beats"][i:]: b["start"] = round(b["start"] - d, 3)
    tz["total"] = round(float(tz["total"]) - d, 3)
    (pub / "teaser.json").write_text(json.dumps(tz, indent=1, ensure_ascii=False), encoding="utf-8")
    meta = {"beat": bid, "beats": [bid], "kind": k, "type": "drop", "t": time.strftime("%Y-%m-%d %H:%M"),
            "label": f"Beat {bid} taken out ({d:.2f}s)", "range": [a, e], "after": _ostamp(outp), "out": str(outp)}
    (hd / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    j = Job(job); es = j.state.get("edits", [])
    es.append({"beat": bid, "fit": "drop", "t": time.time(), "kind": k, "h": int(hd.name), "user": False})
    j.save(edits=es, edit_last={"beat": bid, "ok": True, "msg": f"Beat {bid} taken out.", "t": time.time()})
    _stamp_keyframes(job, k)
    log(f"Drop: beat {bid} ({d:.2f}s, frames {a}-{e}) taken out; {pre} -> {_nframes(outp)} frames (undo step {int(hd.name)})")
    return d


def apply_many(job, edits, cfg, log, label="batch"):
    """owner 2026-12-04: "if doing several beats in one pass would be much faster, then please make that change". Several
    explainer slots / Short beats re-made at once: edits = [(bid, sd, lay)] (lay as layout() gives it). Each beat's frames are
    rendered on their own (a Remotion start is ~5 s), but the keyframe check, the camera-move pass, the before/after file
    check and the splice into the video happen ONCE for all of them. One undo step brings them all back. -> {bid: (a, e)}
    lay None: the slot / beat is re-spliced as it is (an old bug put right by the smoke guard, beat_smoke.py)."""
    from .pipeline import Job
    from . import camera_moves, config as _cfg
    job = Path(job); k = kind(job)
    if k not in TL: raise ValueError("batch edits work on Remotion timelines (explainer, Short)")
    if not edits: return {}
    t0 = time.time(); outp = _tl_out(job, k); ed = job / "edit"; ed.mkdir(exist_ok=True)
    ensure_keyframes(job, log, k)
    clean_leftovers(job); _clear_prev(job)
    pre = _vstats(outp, decode=False); pub = _tl_pub(job, k)   # the before-stats never use the decode check
    hd = _hnew(job); shutil.copy2(pub / "teaser.json", hd / "teaser.json")
    tz = _tl_json(job, k); got, ranges, plan_prev = {}, [], []
    try:
        for bid, sd, lay in edits:   # every swap into ONE timeline (no camera-move pass per beat: _tl_props' own is skipped below)
            if lay is None:   # owner 2026-12-05: re-spliced as it is - the smoke guard below puts right what an old bug left
                frames = short_frames(tz)[0] if k == "short" else _frames_of(tz)[0]
                got[bid] = next((x[1], x[2]) for x in frames if x[0] == bid); continue
            _, (a, e), tz = _tl_props(job, k, sd, bid, lay, dest=pub, tz=tz, swap_only=True)
            got[bid] = (a, e)
        try:   # the saved timeline gets the same corrections as the render (beat_smoke.CATALOG)
            from . import beat_smoke; beat_smoke.guard(tz, pub, log)
        except Exception as e_: log(f"  smoke guard skipped ({str(e_)[:120]})")
        ccfg = _cfg.load()
        props = _urlify_props(camera_moves.framed_copy(tz, pub, ccfg, log=lambda *_: None), pub, k)
        starts = dissolve_starts(props, camera_moves.first_framed_at(props) if camera_moves.mode(ccfg) == "framed" else set())
        if starts:   # a shot right after an edit dissolves over it (else the old picture flashes at the seam): render it too
            frames = short_frames(tz)[0] if k == "short" else _frames_of(tz)[0]
            edited = {a for a, _ in got.values()}
            for bid, (a, e) in list(got.items()):
                if e in starts and e not in edited:   # one slot further only (an edited neighbour is rendered anyway)
                    nxt = next((x[2] for x in frames if x[1] == e), None)
                    if nxt is not None and nxt > e: e = nxt
                got[bid] = (a, e)
        cdir = job / ("short" if k == "short" else "build") / "_chunks"
        from . import ffroute as _ffr
        if cfg.get("repair_by_clips", True) and _ffr.remotion_on(cfg) and any(cdir.glob("p*_*.mp4")):   # (Remotion clips only)
            # owner 2026-12-08: a repair swaps beat clips - only the clips whose shots changed are rendered again (the same
            # renderer and fingerprints as the full render), then FFmpeg joins every clip again. No splice.
            (pub / "teaser.json").write_text(json.dumps(tz, indent=1, ensure_ascii=False), encoding="utf-8")
            whole = hd / "old_whole.mp4"; shutil.copy2(outp, whole)
            _rejoin_by_clips(job, k, cfg, log, outp, pre["frames"])
            ranges = []; clip_route = True
        else:
            clip_route = False
        # 2026-12-05 resume: a batch stopped after its renders (106 slots, ~3 h) reuses every segment whose timeline is
        # unchanged - keyed on the props, the beat and its frames, recorded in edit/segs.json as each one is made
        man_p = ed / "segs.json"
        try: man = json.loads(man_p.read_text(encoding="utf-8"))
        except Exception: man = {}
        ph = hashlib.sha1(json.dumps(props, sort_keys=True, default=str).encode()).hexdigest()
        # owner 2026-12-08 ("3 hours is too much"): one Remotion process left the PC idle (CPU ~25 %, GPU ~4 %, 3.2 frames/s),
        # so slots render batch_parallel at a time, each with fewer workers and a smaller frame cache so RAM stays safe
        from . import ffroute
        ff_route = not ffroute.remotion_on(cfg)
        par = max(1, int(cfg.get("batch_parallel", 2))) if not clip_route else 0
        rcfg = dict(cfg, short_concurrency=cfg.get("batch_workers_each", 3), render_frame_cache_gb=cfg.get("batch_cache_gb_each", 1)) if par > 1 else cfg
        lock, done = threading.Lock(), {}

        def one(n, bid, a, e):
            raw, seg = ed / f"segraw_{n}.mp4", ed / f"segnew_{n}.mp4"
            tr = time.time(); key = f"{ph}:{bid}:{a}:{e}"
            if man.get(seg.name) == key and seg.exists() and _nframes(seg) == e - a:
                log(f"  {bid}: reused the {e - a} frames already rendered"); return n, (a, e, seg, hd / f"old_{n}.mp4")
            if ff_route:   # owner 2027-01-02 FFmpeg-first: the beat's frames cut by FFmpeg, no Remotion
                from . import ffroute
                ffroute.segment(tz, pub, a, e, raw, ed / f"ff_{n}", _tl_size(tz, k), log)
            else:
                _render(job, "Teaser", props, raw, rcfg, log, frames=(a, e - 1), scale=1.0, audio=False)
            media.ff("-i", raw, "-an", *ENC_S, "-frames:v", e - a, "-force_key_frames", _seg_kf(job, k, a, e), "-forced-idr", 1, seg)
            raw.unlink(missing_ok=True)
            if _nframes(seg) != e - a: raise RuntimeError(f"rendered {_nframes(seg)} frames for {bid}, expected {e - a}")
            with lock:
                man[seg.name] = key; man_p.write_text(json.dumps(man), encoding="utf-8")
            log(f"  {bid}: rendered {e - a} frames in {time.time() - tr:.0f}s ({'ffmpeg' if ff_route else 'remotion'})")
            return n, (a, e, seg, hd / f"old_{n}.mp4")

        if not clip_route:
            jobs_ = [(n, bid, a, e) for n, (bid, (a, e)) in enumerate(sorted(got.items(), key=lambda x: x[1][0]))]
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=par) as pool:
                for n, r in pool.map(lambda j_: one(*j_), jobs_): done[n] = r
            ranges += [done[n] for n in sorted(done)]
            ranges = _trim_overlaps(ranges, ed, log)
            _splice_many(job, k, outp, ranges, log)
    except Exception:
        shutil.rmtree(hd, ignore_errors=True)
        for q in ed.glob("segraw_*.mp4"): q.unlink(missing_ok=True)   # segnew_* stay: a re-run resumes from them (segs.json)
        raise
    (pub / "teaser.json").write_text(json.dumps(tz, indent=1, ensure_ascii=False), encoding="utf-8")
    if k != "short":   # remembered in the plan, so a full re-render keeps the edits (explainer.build reads edit_bgs)
        j = Job(job); plan = j.plan(); lays = {x["id"]: x for x in explainer_layout(job)}
        for bid, _, lay in edits:
            if lay is None: continue   # unchanged slot: the plan already makes it (a full render is guarded too)
            lb = lays[bid]; tb = next(x for x in tz["beats"] if x["id"] == lb["beat"])
            idx = next(ix for sl, ix in _slots(tb) if sl == lb["vi"])
            vi = lb["vi"] - (1 if lb["si"] == 0 else 0)
            if 0 <= vi < len(plan["sections"][lb["si"]]["visuals"]):
                v = plan["sections"][lb["si"]]["visuals"][vi]
                plan_prev.append({"si": lb["si"], "vi": vi, "edit_bgs": v.get("edit_bgs"), "edit_slot": v.get("edit_slot")})
                v["edit_bgs"] = [dict({x: y for x, y in tb["bgs"][i].items() if x != "slot"}, **{"from": round(tb["bgs"][i]["from"] - lb["f0"], 3)}) for i in idx]
                v["edit_slot"] = round(lb["f1"] - lb["f0"], 3)
        j.save_plan(plan)
    _stamp_keyframes(job, k)
    for _, _, seg, _ in ranges: Path(seg).unlink(missing_ok=True)
    for q in ed.glob("segnew_*.mp4"): q.unlink(missing_ok=True)   # a trimmed segment's untrimmed original
    (ed / "segs.json").unlink(missing_ok=True)
    post = _vstats(outp)
    ver = {"frames_same": pre["frames"] == post["frames"], "decode_ok": post["decode_errors"] == 0,
           "audio_same": pre["audio_md5"] == post["audio_md5"] or (clip_route and pre["frames"] == post["frames"]), "frames": post["frames"]}
    meta = {"beat": ",".join(b for b, _, _ in edits), "beats": [b for b, _, _ in edits], "kind": k, "type": "batch",
            "t": time.strftime("%Y-%m-%d %H:%M"), "label": label,
            "ranges": [[a, e, f"old_{n}.mp4"] for n, (a, e, _, _) in enumerate(ranges)],
            "plan_prev": plan_prev, "after": _ostamp(outp), "out": str(outp), **({"whole": "old_whole.mp4"} if clip_route else {})}
    (hd / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    j = Job(job); es = j.state.get("edits", [])
    es += [{"beat": b, "fit": "batch", "t": time.time(), "verify": ver, "kind": k, "h": int(hd.name), "user": False} for b, _, _ in edits]
    j.save(edits=es, edit_last={"beat": meta["beat"], "ok": True, "msg": f"Applied {len(edits)} beats in one pass.", "t": time.time()})
    log(f"Batch edit: {len(edits)} beat(s) {'re-joined from beat clips' if clip_route else 'spliced'} in {time.time() - t0:.0f}s; frames {'same' if ver['frames_same'] else 'CHANGED'}, "
        f"audio {'unchanged' if ver['audio_same'] else 'CHANGED'}, decoding {'clean' if ver['decode_ok'] else 'ERRORS'} (undo step {int(hd.name)})")
    try:   # owner 2026-12-05: the spliced beats are smoke-scanned like a fresh render
        from . import beat_smoke
        only = {re.sub(r"_\d+$", "", b) if re.match(r"^s\d+_\d+$", b) else b for b, _, _ in edits}
        beat_smoke.scan(outp, _tl_json(job, k), log, only=only)
    except Exception as e: log(f"  smoke scan skipped ({str(e)[:120]})")
    return got


def _apply_short(job, bid, sd, lay, cfg, log, hd=None):
    return _apply_timeline(job, "short", bid, sd, lay, cfg, log, hd)

def _tl_size(tz, k):
    """(w, h) of a Remotion timeline: its own w/h, else the Short is 1080x1920 and the explainer 1920x1080."""
    if tz.get("w") and tz.get("h"): return int(tz["w"]), int(tz["h"])
    return (1080, 1920) if k == "short" else (1920, 1080)


def _apply_timeline(job, k, bid, sd, lay, cfg, log, hd):
    """Short beat / explainer slot: render its frames with the new backgrounds, splice them in, save the timeline. -> undo meta"""
    from .pipeline import Job
    job = Path(job); outp = _tl_out(job, k); ed = job / "edit"; ed.mkdir(exist_ok=True)
    ensure_keyframes(job, log, k)
    pub = _tl_pub(job, k); used = []
    props, (a, e), tz = _tl_props(job, k, sd, bid, lay, dest=pub)
    n = e - a
    raw = ed / "seg_raw.mp4"; seg = ed / "seg.mp4"
    # 2026-12-14 (smoke test): a segment that spans two slots (the edited slot + the next one it dissolves into) keeps a keyframe
    # on the slot boundary inside it (_seg_kf), or the next edit of that slot can't cut there and re-encodes the whole video.
    # And only the next shot's first DISSOLVE_TAIL frames differ - the rest is copied from the video as it is, instead of
    # Remotion re-rendering the whole shot (553 frames -> ~300 for a 9 s beat: ~65 s less per edit).
    e0 = next((x[2] for x in tl_frames(job, k)[0] if x[0] == bid), e)
    cut = e0 + DISSOLVE_TAIL
    # Phase A3 (2026-12-19): a plain clip / still slot is made by FFmpeg alone; Remotion only for drawn/composited pieces
    renderer, fs_ok = "remotion", False
    try:
        from . import ffsplice
        sbgs = _slot_bgs(job, k, bid, tz)
        plain, why = ffsplice.plain_reason([g for _, g in sbgs])
        if not cfg.get("edit_ffmpeg_splice", True): plain, why = False, "edit_ffmpeg_splice off"
        if plain:
            log(f"  renderer: ffmpeg ({why})")
            t_ff = time.time()
            seg = ffsplice.build_segment(tz=tz, bgs_abs=sbgs, pub=pub, outp=outp, a=a, e0=min(e0, e), e=e, fps=FPS_S, enc=ENC_S,
                                         seg_kf=_seg_kf(job, k, a, e), ed=ed, log=log, head=not any(g.get("user") for _, g in sbgs))
            fs_ok = _fit_frames(seg, n, _seg_kf(job, k, a, e), log); renderer = "ffmpeg"
            if not fs_ok: log(f"  ffmpeg segment had {_nframes(seg)} frames, expected {n}; falling back to Remotion")
            else: log(f"  ffmpeg segment built in {time.time() - t_ff:.0f}s")
        else:
            log(f"  renderer: remotion ({why})")
    except Exception as ex:
        log(f"  ffmpeg splice failed ({str(ex)[:160]}); falling back to Remotion"); fs_ok = False
    if not fs_ok:
        from . import ffroute
        if not ffroute.remotion_on(cfg):   # owner 2027-01-02 FFmpeg-first: drawn beats too, never Remotion
            t_ff = time.time(); seg = ed / "seg.mp4"
            ffroute.segment(tz, pub, a, e, raw, ed / "ff", _tl_size(tz, k), log)
            media.ff("-i", raw, "-an", *ENC_S, "-frames:v", n, "-force_key_frames", _seg_kf(job, k, a, e), "-forced-idr", 1, seg)
            fs_ok = True; renderer = "ffmpeg-route"; log(f"  renderer: ffmpeg route (Remotion off), {time.time() - t_ff:.0f}s")
        else: renderer = "remotion"; seg = ed / "seg.mp4"
    if fs_ok: pass
    elif cfg.get("edit_reuse_next_shot", True) and e0 < cut < e:
        _render(job, "Teaser", props, raw, cfg, log, frames=(a, cut - 1), scale=1.0, audio=False)
        tail = ed / "seg_tail.mp4"
        media.ff("-ss", f"{cut / FPS_S:.6f}", "-i", outp, "-an", "-map", "0:v", "-frames:v", e - cut, *ENC_S, tail)
        if _nframes(raw) == cut - a and _nframes(tail) == e - cut:
            media.ff("-i", raw, "-i", tail, "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]", *ENC_S,
                     "-frames:v", n, "-force_key_frames", _seg_kf(job, k, a, e), "-forced-idr", 1, seg)
        Path(tail).unlink(missing_ok=True)
        if not (seg.exists() and _nframes(seg) == n):   # anything off: the whole range from Remotion, as before
            log("  the next shot couldn't be reused; rendering the whole range")
            seg.unlink(missing_ok=True); _render(job, "Teaser", props, raw, cfg, log, frames=(a, e - 1), scale=1.0, audio=False)
            media.ff("-i", raw, "-an", *ENC_S, "-frames:v", n, "-force_key_frames", _seg_kf(job, k, a, e), "-forced-idr", 1, seg)
    else:
        _render(job, "Teaser", props, raw, cfg, log, frames=(a, e - 1), scale=1.0, audio=False)
        media.ff("-i", raw, "-an", *ENC_S, "-frames:v", n, "-force_key_frames", _seg_kf(job, k, a, e), "-forced-idr", 1, seg)
    if _nframes(seg) != n: raise RuntimeError(f"rendered {_nframes(seg)} frames for the beat, expected {n}")
    shutil.copy2(pub / "teaser.json", hd / "teaser.json")
    _splice(job, k, outp, a, e, seg, log, keep_old=hd / "old.mp4")
    (pub / "teaser.json").write_text(json.dumps(tz, indent=1, ensure_ascii=False), encoding="utf-8")
    meta = {"a": a, "e": e, "renderer": renderer}
    try:   # Phase A3: the final video's start/middle/end frames of the range must be the new frames before "Spliced"
        from . import ffsplice
        vok, vwhy = ffsplice.verify_frames(outp, seg, a, n, FPS_S)
    except Exception as ex: vok, vwhy = False, f"frame check could not run ({str(ex)[:120]})"
    meta["frames_verified"], meta["frames_check"] = vok, vwhy
    log(f"  frame check: {'OK - ' if vok else 'FAILED - '}{vwhy}")
    if k == "short":
        uf = job / "short" / "used.json"; u = set(json.loads(uf.read_text(encoding="utf-8"))) if uf.exists() else set()
        uf.write_text(json.dumps(sorted(u | set(used)), indent=1), encoding="utf-8")
    else:   # remembered in the plan, so a full re-render of the explainer keeps the edit (explainer.build reads edit_bgs)
        j = Job(job); plan = j.plan(); lb = next(x for x in explainer_layout(job) if x["id"] == bid)
        tb = next(x for x in tz["beats"] if x["id"] == lb["beat"])
        idx = next(ix for sl, ix in _slots(tb) if sl == lb["vi"])
        vi = lb["vi"] - (1 if lb["si"] == 0 else 0)
        if 0 <= vi < len(plan["sections"][lb["si"]]["visuals"]):
            v = plan["sections"][lb["si"]]["visuals"][vi]
            meta["plan_prev"] = {"si": lb["si"], "vi": vi, "edit_bgs": v.get("edit_bgs"), "edit_slot": v.get("edit_slot")}
            v["edit_bgs"] = [dict({x: y for x, y in tb["bgs"][i].items() if x != "slot"}, **{"from": round(tb["bgs"][i]["from"] - lb["f0"], 3)}) for i in idx]
            v["edit_slot"] = round(lb["f1"] - lb["f0"], 3)
            j.save_plan(plan)
    _stamp_keyframes(job, k)
    for p in (raw, seg): Path(p).unlink(missing_ok=True)
    return meta

def _slot_bgs(job, k, bid, tz):
    """-> [(absolute start s, bg)] of the edited slot in the (already edited) timeline tz."""
    if k == "short":
        b = next(x for x in tz["beats"] if x["id"] == bid)
        return [(float(b["start"]) + float(g.get("from", 0)), g) for g in b.get("bgs", [])]
    lb = next(x for x in explainer_layout(job) if x["id"] == bid); b = next(x for x in tz["beats"] if x["id"] == lb["beat"])
    return [(float(b["start"]) + float(g.get("from", 0)), g) for g in b.get("bgs", []) if g.get("slot") == lb["vi"]]

def _apply_long(job, bid, sd, lay, d, cfg, log, hd=None):
    from . import review, assemble
    from .pipeline import Job
    j = Job(job); outp = Path(j.state["output"]); plan = j.plan()
    lb = next(x for x in long_layout(job) if x["id"] == bid)
    b = job / "build"; ed = job / "edit"; ed.mkdir(exist_ok=True)
    bgs = [review._urlify(to_bg(sd, it, p, s0, _story(job)), sd) for it, p, s0, _ in lay]
    raw = ed / "slot_raw.mp4"
    _render(job, "BeatClip", {"bgs": bgs, "dur": d, "w": assemble.W, "h": assemble.H}, raw, cfg, log, audio=False)
    nfr = int(round(lb["dur"] * assemble.FPS))
    vclip = b / f"v_{lb['sid']}_{lb['vi']}.mp4"; secf = b / f"sec_{lb['sid']}.mp4"
    meta = {"vclip": vclip.name, "secf": secf.name, "si": lb["si"], "vid": lb["visual"].get("id")}
    if hd is not None:
        for p in (vclip, secf):
            if p.exists(): shutil.copy2(p, hd / p.name)
    keep = ed / "clips" / f"{vclip.stem}_{int(time.time())}.mp4"; keep.parent.mkdir(exist_ok=True)
    media.ff("-i", raw, "-an", "-vf", f"fps={assemble.FPS},scale={assemble.W}:{assemble.H},setsar=1,tpad=stop_mode=clone:stop_duration=1,trim=duration={lb['dur']:.3f}",
             "-frames:v", nfr, *assemble.ENC, keep)
    shutil.copy2(keep, vclip)
    # remembered in the plan, so a full rebuild keeps the edit
    for v in plan["sections"][lb["si"]]["visuals"]:
        if v is not None and v.get("id") == lb["visual"].get("id"): meta["edit_clip_prev"] = v.get("edit_clip"); v["edit_clip"] = keep.relative_to(job).as_posix()
    j.save_plan(plan)
    secf.unlink(missing_ok=True)
    s = j.state
    segs = json.loads((job / "presenter" / "segments.json").read_text()) if s.get("presenter") and (job / "presenter" / "segments.json").exists() else []
    assemble.section(job, lb["si"], plan["sections"][lb["si"]], plan["sections"], segs, s.get("captions", True), log)
    _rejoin_long(job, plan, outp)
    raw.unlink(missing_ok=True)
    return meta

def _rejoin_long(job, plan, outp):
    b = Path(job) / "build"
    parts = [b / f"sec_{x['id']}.mp4" for x in plan["sections"]]
    lst = b / "final.txt"; lst.write_text("".join(f"file '{p.as_posix()}'\n" for p in parts), encoding="utf-8")
    media.ff("-f", "concat", "-safe", 0, "-i", lst, "-an", "-c:v", "copy", b / "final_video.mp4")
    tmp = outp.with_name("_edit_" + outp.name)
    media.ff("-i", b / "final_video.mp4", "-i", b / "final_audio.wav", "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
             "-shortest", "-movflags", "+faststart", tmp)
    replace_file(tmp, outp)

def undo(job, log):
    """Undo the newest edit still on the stack (repeat to go further back); older jobs fall back to their single .prev copy."""
    if _iv(job): return _ie().undo(job, log)
    job = Path(job)
    from .pipeline import Job
    from . import review
    j = Job(job); hs = history(job)
    if not hs: return _undo_prev(job, log)
    hd = _hroot(job) / f"{hs[-1]['n']:03d}"; m = json.loads((hd / "meta.json").read_text(encoding="utf-8")); k = m["kind"]
    outp = _tl_out(job, k) if k in TL else Path(j.state["output"])
    if _ostamp(outp) != m.get("after"):
        raise ValueError("the video changed since that edit (a full re-render, or a file was replaced), so it can't be undone step by step")
    if m.get("type") == "insert":   # your clip / still put in between beats (insert.py): the whole video from before it
        from . import insert as _ins
        _ins.undo(job, hd, m, log)
    elif m.get("type") == "batch":   # apply_many: every beat of the batch back in one pass
        if m.get("whole"): shutil.copy2(hd / m["whole"], outp)   # repaired by beat clips: the whole video from before it
        else:
            ensure_keyframes(job, log, k)
            _splice_many(job, k, outp, [(a, e, hd / f, None) for a, e, f in m["ranges"]], log)
        shutil.copy2(hd / "teaser.json", _tl_pub(job, k) / "teaser.json")
        if m.get("plan_prev"):
            plan = j.plan()
            for pp in m["plan_prev"]:
                v = plan["sections"][pp["si"]]["visuals"][pp["vi"]]
                for key in ("edit_bgs", "edit_slot"):
                    if pp.get(key) is None: v.pop(key, None)
                    else: v[key] = pp[key]
            j.save_plan(plan)
        _stamp_keyframes(job, k)
    elif k in TL:
        ensure_keyframes(job, log, k)   # no-op: the boundaries are still keyframes
        _splice(job, k, outp, m["a"], m["e"], hd / "old.mp4", log)
        shutil.copy2(hd / "teaser.json", _tl_pub(job, k) / "teaser.json")
        pp = m.get("plan_prev")
        if pp:
            plan = j.plan(); v = plan["sections"][pp["si"]]["visuals"][pp["vi"]]
            for key in ("edit_bgs", "edit_slot"):
                if pp.get(key) is None: v.pop(key, None)
                else: v[key] = pp[key]
            j.save_plan(plan)
        _stamp_keyframes(job, k)
    else:
        b = job / "build"; plan = j.plan()
        for nm in (m["vclip"], m["secf"]):
            if (hd / nm).exists(): shutil.copy2(hd / nm, b / nm)
        for v in plan["sections"][m["si"]]["visuals"]:
            if v is not None and v.get("id") == m.get("vid"):
                if m.get("edit_clip_prev"): v["edit_clip"] = m["edit_clip_prev"]
                else: v.pop("edit_clip", None)
        j.save_plan(plan); _rejoin_long(job, plan, outp)
    ws = workspace(job, k if k in ("short",) else "long")
    with review._lock(ws):   # the beat's record goes back too, so a full re-render doesn't bring the undone edit back
        rv = review.load(ws); b = (rv or {}).get("beats", {}).get(m["beat"])
        if b:
            for k2, v in (m.get("rv_state") or {}).items():
                if v is None: b.pop(k2, None)
                else: b[k2] = v
            b["msg"] = "Edit undone."
            review.save(ws, rv)
    edits = j.state.get("edits", [])
    if edits: edits.pop(); j.save(edits=edits)
    shutil.rmtree(hd, ignore_errors=True)
    for h in reversed(history(job)):   # the next step down on the same video: its content is back, under a new file stamp
        mf = _hroot(job) / f"{h['n']:03d}" / "meta.json"; m2 = json.loads(mf.read_text(encoding="utf-8"))
        if m2.get("out", str(outp)) == str(outp):
            m2["after"] = _ostamp(outp); mf.write_text(json.dumps(m2, indent=1), encoding="utf-8"); break
    log(f"Edit undone ({m.get('label', m['beat'])}); {len(hs) - 1} earlier edit(s) can still be undone")

def _undo_prev(job, log):
    """Edits made before the undo stack existed: one step back from the .prev copies."""
    k = kind(job)
    from .pipeline import Job
    j = Job(job)
    if k == "short": files = [Path(j.state["short_output"]), job / "short" / "public" / "teaser.json"]
    else: files = [Path(j.state["output"])] + list((job / "build").glob("v_*.mp4")) + list((job / "build").glob("sec_*.mp4"))
    done = 0
    for p in files:
        pv = p.with_name(p.name + ".prev")
        if pv.exists(): shutil.copy2(pv, p); pv.unlink(); done += 1
    if not done: raise ValueError("nothing to undo")
    if k == "short" and (job / "edit" / "keyframes.json").exists(): _stamp_keyframes(job, "short")
    edits = j.state.get("edits", [])
    if edits: edits.pop(); j.save(edits=edits)
    from . import review
    ws = workspace(job, k)
    with review._lock(ws):
        rv = review.load(ws)
        if rv and rv.get("undo"):
            u = rv.pop("undo"); b = rv["beats"].get(u["beat"])
            if b:
                for k2, v in u["state"].items():
                    if v is None: b.pop(k2, None)
                    else: b[k2] = v
                b["msg"] = "Last edit undone."
            review.save(ws, rv)
    log("Edit undone: the previous version of the video is back")
