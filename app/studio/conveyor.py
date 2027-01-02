"""The conveyor belt (owner 2026-12-12): one-and-done picture making, in the PLAN.

    "Move the entire visual generation to the Planning Stage. The loop must be strictly sequential per beat:
     1. Try the top rung (Koda/Flow/Atlas).
     2. Run the local vision check. If it fails, drop to the next rung immediately. Do not mull about. Hard timeout of 2 minutes
        per rung.
     3. If it passes, render the camera move right then and there.
     4. Lock the final .mp4 clip in the assets folder. Move to the next beat immediately.
     By the time Planning ends, every beat is a finished .mp4. The B-roll stage should take 0 minutes (just a file check), and
     Assembly is just FFmpeg gluing them together."

Two parts:

  POOL (start(), a side thread from the voice stage on - bulk, never per beat): the director's source decisions (cached for the
  walk), ONE planning call for every beat's stock searches / "similar" search / gallery prompts, Koda's one stock batch, the
  Flow pictures as whole messages (flow_batch, never prompt by prompt) and the stock API candidates.

  CONVEYOR (run(), the "conveyor" stage after captions): beat by beat, in order, down the chain
        source -> koda -> gallery (scene_lib template) -> flow -> stock -> cloud -> stock_similar -> card
  Every rung gets RUNG_CAP seconds, wall clock, for fetch + vision check + render together; past it the rung is abandoned and the
  next one starts. The first rung that passes renders the beat to build/conveyor/clips/<beat>.mp4 at the beat's own length and
  the beat is LOCKED (state.json): a resumed job never walks it again. A beat no rung fills gets the card (cards never black).

Stock is always legal (Pexels / Pixabay API, Koda's licence-checked clips) and is ADAPTED to the beat, never waited on: a clip
of another shape is fitted whole over a blurred copy of itself, a short one plays at real speed and then its last frame carries on
with a slow rigid push (no slowed-down judder). Settings: conveyor_on, conveyor_rung_secs (120), conveyor_rungs,
conveyor_gallery_max (6), conveyor_pool_wait_secs (300).
"""
import contextvars, copy, json, re, shutil, threading, time
from pathlib import Path

from . import media

RUNG_CAP = 120          # seconds a rung may take, fetch + check + render together
W, H, FPS = 1920, 1080, 30
OVERLAP = 1.2           # a clip plays on under the next one (Teaser OVERLAP_S) - rendered a little longer than its slot
CHAIN = ["source", "koda", "gallery", "flow", "stock", "cloud", "stock_similar"]   # (conveyor_rungs override; kept for old pools)
# owner 2026-12-13 (CapCut job: 72 of 79 beats keyword stock "may match a keyword but not the actual scene or context"): a made
# picture by default; real media only where the line needs a SPECIFIC thing (Mount Fuji, a jetliner, a man in glasses and a dark
# suit, JFK at a forum). Generic "similar" stock is gone from both chains: it is what read as random.
# owner 2026-12-13 (later): "if flow limits you can always use grok, cloudflare, bing, .js videos, unreal engine, stage atlas" -
# "makers" walks the shared picture ladder (rungs.picture_walk); a seed picture becomes a Three.js scene-library move (seed_scene)
# owner 2026-12-14 ("keep trying different visual mediums before giving up to a card"): after the STAGE scene, a STYLIZED
# picture (stylized.py: woodcut for a historical scene, courtroom sketch for people, editorial illustration otherwise); a
# historical beat tries the stylized picture before STAGE (chain()).
# Grok Bot review 2026-12-15 (owner: use the .js / atlas STAGE rungs much more): a made beat tries the STAGE atlas scene right
# after the picture makers, before Koda's or the keyword stock clip.
# owner 2026-12-16 (decisions relayed by Grok Bot, confirmed "yes go"): made beats walk source, stock, gallery, makers, stage,
# flow, stylized - Flow runs in the background only and is used when it is there; specific beats keep Koda stock right after source.
# 2026-12-22 spec (custom_code last before the card) superseded 2026-12-26 by the owner-approved fastest-first order: code-drawn
# (53 s per landed picture) now comes before the slow makers (ChatGPT ~200 s); stylized is the last rung before the card.
# (was: code-drawn last, so it only ran on hard beats where stock and the templates failed)
# owner 2026-12-26: Flow below the makers ("it times out so much"); ImageBot does what Flow does, first when it answers
# owner 2026-12-26 ("best rung order with fastest render in mind"; 14 jobs measured, s per landed asset): stock 21, landed
# picture + camera move 6-16, Cloudflare (ai_image) 15, code-drawn 53, STAGE 60, ChatGPT ~200, Unreal 93 by hand. The fast
# makers (a landed ImageBot picture/clip, Cloudflare) come first; the slow ones (makers_late) only after STAGE and code-drawn.
CHAINS = {"made": ["source", "stock", "stockfinder", "animated_still", "gallery", "makers", "animated_still_late", "stage", "custom_code",
                   "makers_late", "flow", "stylized"],
          "specific": ["source", "koda", "stock", "stockfinder", "animated_still", "gallery", "makers", "animated_still_late", "stage",
                       "custom_code", "makers_late", "flow", "stylized"]}
MAKERS_ORDER = ("imagebot", "ai_image")   # fast: a landed webhook picture, Cloudflare 15 s ("cloud" reads an empty provider list here)
MAKERS_LATE_ORDER = ("chatgpt_chain", "grok", "meta_chain", "unreal")   # slow (ChatGPT ~200 s); after STAGE and code-drawn
NAMES_MORE = {"makers": "picture makers (shared ladder)", "makers_late": "slow picture makers (ChatGPT, Grok, Meta, Unreal)", "stage": "STAGE atlas scene", "stylized": "stylized picture (sketch / woodcut)",
              "animated_still_late": "animated still after makers (eased zoom on landed picture)", "custom_code": "code-drawn scene"}
NAMES = {"source": "source clip", "koda": "Koda stock", "gallery": "scene library (3D template)", "flow": "Flow picture",
         "stock": "stock clip", "cloud": "Cloudflare still", "stock_similar": "similar stock (adapted)", "card": "headline card",
         "animated_still": "animated still (eased zoom on landed picture)",
         "animated_still_late": "animated still after makers (eased zoom on landed picture)"}
PROV = {"source": "source", "koda": "stock_exchange", "gallery": "threejs", "flow": "flow_batch", "stock": "stock",
        "cloud": "cloud", "stock_similar": "stock", "card": "card", "animated_still": "animated_still",
        "animated_still_late": "animated_still"}

REAL_ORIGIN = {"source", "koda", "stock", "stock_similar", "stockfinder"}   # licensed / own real footage


def origin_of(rung, why=""):
    """'real' (filmed: source, Koda's delivered stock, stock) or 'ai' (anything made: makers, Flow, STAGE, gallery, Koda's
    generated pictures), stamped on each beat when it is locked (Grok 12-16); the video inspector's people rule keys off it."""
    if rung in (None, "card", "none"): return None
    w = str(why or "").lower()
    if rung in ("animated_still", "animated_still_late"):
        return "real" if "from stock" in w or w.startswith("animated still") and " stock" in w else "ai"
    return "real" if rung in REAL_ORIGIN and not any(k in w for k in ("generated", "kodagen", "_gen")) else "ai"


_RUN = {}               # job dir -> pool state
NAME = re.compile(r"\b(?!The |A |An )[A-Z][a-z]+(?: [A-Z][a-z]+)+\b")   # "Xi Jinping", "Donald Trump" in a prompt
_LOCK = threading.Lock()


def on(cfg):
    return bool((cfg or {}).get("conveyor_on", False))


def _dir(job, *sub):
    d = Path(job) / "build" / "conveyor"
    for s in sub: d = d / s
    d.mkdir(parents=True, exist_ok=True)
    return d


def _read(p, default):
    try: return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError): return default


BEAT_STATES = ("pending", "running", "revisit", "done", "failed")   # harness rule 3 (Tariq 2026-12-22)


def beat_state(rec):
    """pending -> running -> revisit -> done | failed, from a beat's conveyor record. A timeout or a park is a timeslice
    (revisit, with its reason), never a failure; a locked rung (the card included: it is a visual rung) is done; a technical
    error is failed."""
    if not isinstance(rec, dict) or not rec: return "pending"
    if rec.get("state") == "running" and not rec.get("rung"): return "running"
    if rec.get("rung") in ("error",) or (not rec.get("rung") and str(rec.get("why") or "").startswith("error")): return "failed"
    if rec.get("revisit"): return "revisit"
    return "done" if rec.get("rung") else "pending"


def _write(p, v):
    if Path(p).name == "state.json" and Path(p).parent.name == "conveyor" and isinstance(v, dict):
        for r in v.values():   # every beat record carries its explicit state
            if isinstance(r, dict) and not (r.get("state") == "running" and not r.get("rung")): r["state"] = beat_state(r)
    tmp = Path(p).with_suffix(".tmp")
    tmp.write_text(json.dumps(v, indent=1, ensure_ascii=False), encoding="utf-8"); tmp.replace(p)


# ------------------------------------------------------------------ which beats ride the belt
def conveyable(v):
    """A picture beat. Charts, designed cards, drawn graphics, the owner's own clips and post-render edits keep their own makers."""
    if v.get("type") == "chart" or v.get("g") or v.get("card") or v.get("own") or v.get("edit_bgs") or v.get("edit_clip"):
        return False
    return v.get("stock_src") != "yours"


_NUMS = {"zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8",
         "nine": "9", "ten": "10", "percent": "", "per": ""}


def _norm_words(text):
    """Words for matching a line in its narration: lower case, no punctuation, number words as digits ('1%' = 'one percent')."""
    import re
    out = []
    for w in str(text or "").replace("%", " percent").replace("-", " ").split():
        w = re.sub(r"[^a-z0-9]", "", w.lower())
        w = _NUMS.get(w, w)
        if w: out.append(w)
    return out


def line_starts(words, vis, log=None, sid=""):
    """[fraction of the section's words where visual i's own line starts]. Each line (director.vo, else vo) is found in order in
    the narration by its first 6 words, else its first 4 (Grok 12-16). A visual whose line isn't found - or that has none (a
    chart, a card) - sits between its found neighbours; only when no line is found at all does every visual get i / n."""
    n0 = max(1, len(vis)); share = [i / n0 for i in range(len(vis))]
    nw = _norm_words(" ".join(words)); N = len(nw)
    if not N: return share
    out, pos = [], 0
    for v in vis:
        d = v.get("director") if isinstance(v.get("director"), dict) else {}
        line = _norm_words(d.get("vo_line") or d.get("vo") or v.get("vo") or "")
        if not line: out.append(None); continue
        k = None
        for h in (6, 4):
            head = line[:h]
            k = next((x for x in range(pos, N - len(head) + 1) if nw[x:x + len(head)] == head), None)
            if k is not None: break
        if k is None:
            if log: log(f"  conveyor: LINE NOT FOUND {v.get('id')} in {sid or 'its section'} - placed between its neighbours")
            out.append(None); continue
        out.append(k / N); pos = k + 1
    if all(x is None for x in out):
        if log and any(isinstance(v.get("director"), dict) for v in vis):
            log(f"  conveyor: no line of {sid or 'the section'} found in its narration - equal shares")
        return share
    out[0] = 0.0
    for i, x in enumerate(out):
        if x is None:
            j = next((k for k in range(i + 1, len(out)) if out[k] is not None), None)
            hi, at = (out[j], j) if j is not None else (1.0, len(out))
            out[i] = out[i - 1] + (hi - out[i - 1]) / (at - i + 1)
    return out


def vo_slices(cfg, job, plan, log=print, least=0.5):
    """Grok 12-16 smoke check: a picture is judged against director.vo_line (the line it was planned for); the slot it plays in
    must still say that line. -> {beat id: share of the line's words heard in its slot} for the beats under `least`."""
    from . import explainer as X
    job = Path(job); bad = {}
    for si, s in enumerate(plan.get("sections", [])):
        vis = list(s.get("visuals") or [])
        if not any(isinstance(v.get("director"), dict) and v["director"].get("vo_line") for v in vis): continue
        try:
            wt, _ = X.section_words(cfg, job, s, log)
            vd = X.spoken_dur(job / "voice" / f"{s['id']}.wav", wt)
        except Exception as e:
            log(f"  smoke: [vo-slice] {s.get('id')} skipped ({str(e)[:80]})"); continue
        pause = float(cfg.get("explainer_pause_secs", 1.35)) if si < len(plan["sections"]) - 1 else 0.0
        D = X.LEAD + vd + X.TAIL + pause
        full = ([{"id": "_title"}] if si == 0 else []) + vis
        bnd = X.slot_bounds(wt, full, D, first=si == 0)
        for i, v in enumerate(full):
            line = (v.get("director") or {}).get("vo_line") if isinstance(v.get("director"), dict) else None
            if not line: continue
            heard = {w for w0, a, _ in wt if bnd[i] - 0.3 <= X.LEAD + float(a) < bnd[i + 1] for w in _norm_words(w0)}
            want = [w for w in _norm_words(line) if len(w) > 3]
            if not want: continue
            got = sum(1 for w in want if w in heard) / len(want)
            if got < least: bad[v["id"]] = round(got, 2)
    log("  smoke: [vo-slice] " + ", ".join(f"{k} hears {v:.0%} of its line" for k, v in bad.items()) if bad
        else "  smoke: every thinned picture plays under its own line")
    return bad


def thin(cfg, plan, log=print):
    """owner 2026-12-13: "cut down on number of stills and vids and do camera moves with narration on top". Each section keeps
    about one picture beat per conveyor_beat_secs (22 s) of narration - evenly spread, charts and cards untouched - so every
    picture holds longer under a slow camera move. Deterministic (the pool plans the same beats the belt walks) and done once
    per section (s["thinned"]); a section the belt already worked on is left as it is. -> picture beats dropped."""
    per = float(cfg.get("conveyor_beat_secs", 22) or 0)
    if per <= 0: return 0
    dropped = 0
    for s in plan.get("sections", []):
        if s.get("cta") or s.get("thinned"): continue
        vis = list(s.get("visuals") or [])
        if any(v.get("director_rung") == "conveyor" for v in vis): s["thinned"] = True; continue
        pics = [i for i, v in enumerate(vis) if conveyable(v)]
        want = max(1, round(len(str(s.get("vo") or "").split()) / 2.6 / per) - (len(vis) - len(pics)))
        s["thinned"] = True
        if len(pics) <= want: continue
        # owner 12-29 (job 20261229_013352 s7: "dusty fitness bands" played over "Ramona AI screened 100,000 job offers"): the
        # first picture always stays - it is the one planned nearest the section's opening lines; the rest spread evenly
        rest = pics[1:]
        keep = {pics[0]} | {rest[int((k + 0.5) * len(rest) / (want - 1))] for k in range(want - 1)} if want > 1 and rest else {pics[0]}
        s["visuals_thinned"] = [vis[i]["id"] for i in pics if i not in keep]
        # Grok 12-16 (job 141425 s3): a kept picture keeps ITS OWN place in the narration - it runs from the start of its own line
        # to the start of the next kept one (explainer.slot_bounds), and is judged against that whole span
        kept = [i for i in range(len(vis)) if i not in pics or i in keep]
        words = str(s.get("vo") or "").split(); n0 = len(vis); N = len(words)
        at = line_starts(words, vis, log, s.get("id"))   # where each picture's own line starts (fraction of the words), else its index share
        for j, i in enumerate(kept):
            a = 0.0 if j == 0 else at[i]
            b = at[kept[j + 1]] if j + 1 < len(kept) else 1.0
            vis[i]["span"] = [round(a, 4), round(b, 4)]
            if words and conveyable(vis[i]):
                d = vis[i].get("director")
                if not isinstance(d, dict): d = vis[i]["director"] = {}
                d["vo_line"] = d.get("vo") or ""   # the line it was first planned for (kept for the smoke check)
                ra, rb = vis[i]["span"]   # the stored (rounded) span, as explainer.slot_bounds reads it
                w0 = int(round(ra * N)); w1 = max(w0 + 1, int(round(rb * N)))   # the same rounding as explainer.slot_bounds
                d["vo"] = " ".join(words[w0:w1])
        # Grok spec 12-16: a folded beat's parent (the nearest kept picture) - its Koda delivery is offered there
        s["visuals_folded"] = {vis[i]["id"]: vis[min(keep, key=lambda k: (abs(k - i), k))]["id"] for i in pics if i not in keep}
        s["visuals"] = [v for i, v in enumerate(vis) if i not in pics or i in keep]
        dropped += len(s["visuals_thinned"])
    if dropped: log(f"  conveyor: {dropped} picture beat(s) merged into their neighbours (about one picture per {per:.0f} s of narration)")
    return dropped


def folded(cfg, plan):
    """-> {folded beat id: parent picture beat id} - the beats thin() merges (already thinned sections keep theirs; others are
    thinned on a copy, the same deterministic way the belt will). Grok spec 12-16: Koda is asked only for picture beats."""
    import copy as _c
    p = _c.deepcopy(plan or {})
    thin(cfg or {}, p, lambda m: None)
    out = {}
    for s in p.get("sections", []): out.update(s.get("visuals_folded") or {})
    return out


def children_of(job, bid):
    """The beats thin() folded into this picture beat (their Koda deliveries are offered to it)."""
    try: plan = json.loads((Path(job) / "plan.json").read_text(encoding="utf-8"))
    except (OSError, ValueError): return []
    return [k for s in plan.get("sections", []) for k, v in (s.get("visuals_folded") or {}).items() if v == bid]


def beats(plan):
    return [(s, v) for s in plan.get("sections", []) if not s.get("cta") for v in s.get("visuals", []) if conveyable(v)]


def vo_of(plan, s, v):
    d = (v.get("director") or {}).get("vo")
    if d: return str(d)
    from . import render
    return render.vo_slice(plan, s, v, pad=0)


def shot_of(v, vo):
    return " ".join(str(v.get("template_prompt") or v.get("prompt") or vo).split())


def slot_secs(cfg, job, plan, log=print):
    """{beat id: seconds on screen} - the explainer's own split (explainer._bounds over the section's narration and word times)."""
    from . import explainer as X
    job = Path(job); out = {}
    for si, s in enumerate(plan.get("sections", [])):
        try:
            wt, _ = X.section_words(cfg, job, s, log)
            vd = X.spoken_dur(job / "voice" / f"{s['id']}.wav", wt)
            pause = float(cfg.get("explainer_pause_secs", 1.35)) if si < len(plan["sections"]) - 1 else 0.0
            D = X.LEAD + vd + X.TAIL + pause
            vis = list(s.get("visuals") or [])
            if si == 0: vis = [{"id": "_title"}] + vis
            bnd = X.slot_bounds(wt, vis, D, first=si == 0)
            for i, v in enumerate(vis):
                if v["id"] != "_title": out[v["id"]] = max(1.5, bnd[i + 1] - bnd[i])
        except Exception as e:
            log(f"  conveyor: {s.get('id')} lengths estimated ({str(e)[:80]})")
            n = max(1, len(s.get("visuals") or []))
            for v in s.get("visuals") or []: out[v["id"]] = max(3.0, len(str(s.get("vo") or "").split()) / 2.6 / n)
    return out


# ------------------------------------------------------------------ the pool: everything fetched in bulk, beside the narration
POOL_SYS = "You plan the pictures of a news explainer. Reply with JSON only."
POOL_ASK = """You plan the pictures of one news explainer the way a film editor would. For each beat you get its section, its id,
its narration and the shot the writer first wanted. Reply {{"beats": [{{
 "id": "...",
 "look": "specific" when the picture must show a particular real thing a viewer would recognise or check: a known person the
   line names or is about (Donald Trump, Xi Jinping, the guest), a named place, city or landmark (Mount Fuji, the Pentagon), a
   named product, app, company or vehicle (a jetliner, the Concat editor's timeline), a specifically described person (a man in
   glasses and a dark suit), a real event's scene (JFK speaking at a forum), a historical scene, era or past event (a 1950s port, dockworkers in 1956, the
   first container ship), a news event or current affairs (a summit, a protest, a disaster, an election night) - real or
   archival footage, even grainy old film, beats a made picture there. "made" for everything else: ideas, claims, moods,
   situations, ordinary unnamed people - a made picture shows those better than a keyword search. Most lines that name a
   person, place or product ARE specific; expect roughly a third to a half of a news video's beats to be specific,
 "subject": for "specific": the thing the picture must show, 2-6 words ("Mount Fuji", "Xi Jinping at a podium", "a jetliner in
   flight"); for "made": "",
 "queries": three stock footage searches, most specific first, each starting with the subject and its main action
   ("hummingbird torpor night", "hummingbird hovering feeder") - never a pose, angle or mood word alone ("hanging upside
   down", "silhouette"), which pulls the wrong clips; then two broader phrasings or synonyms that still show
   the same thing (a stock library matches words, so cast a wide net): ["black cat green eyes sitting on sofa", "black cat
   on couch indoors", "cat resting living room"]; 2-5 short subject words each, the subject first (spec 12-19: short terms
   find more licence-free clips); things, places, actions - never a person's name,
 "shot": "the picture for this beat as ONE photorealistic 16:9 shot, 60-100 words of flowing description, because the picture
   maker knows nothing of this story and you do: the subject and its exact look (colour, age, build, clothes, material,
   brand-free details), what it is doing, the place and era it belongs to, time of day, light, camera angle and lens, mood.
   Spell out anything a maker could misread (a construction crane, not the bird; a 1960s mainframe room, not a modern data
   centre). No text, captions or logos in it. FIRST it must show what THIS beat's narration says - its concrete subject
   (a line about Belarus and Poland losing a fifth of their people in World War Two -> a bombed-out 1940s Eastern European
   street, not a control room; a line about a date or a person's age -> that person, place or moment, not a mood). Only
   then keep the section flowing: a wide establishing shot first, closer details after, the same era and light where the
   lines share them",
 "avoid": "what a search or a picture maker could wrongly show for this beat, a few words (the bird, a modern car, a
   cartoon), or an empty string",
 "gallery": null, or ONLY for a beat whose narration lists or compares several separate things (products, places, roles, options,
   steps, eras): 3 or 4 short photo prompts, one per thing, each a single photorealistic 16:9 shot with no text or logos
}}, ...]}}
Choose the {gmax} beats of this list that best name several separate things (people's roles, places, products, eras, examples,
options) and give each of them a gallery - they become 3D picture galleries; every other beat gets null. Show only what the
narration says; invent nothing.
{facts}
Beats:
{rows}"""


def _fallback_row(vo, shot):
    words = [w for w in re.findall(r"[A-Za-z]{4,}", shot or vo) if w.lower() not in ("photorealistic", "cinematic", "lighting", "shot", "with")]
    return {"q": " ".join(words[:3]) or "city street", "similar": " ".join(words[:2]) or "city", "look": "made", "subject": "",
            "gallery": None}


def look_of(row):
    """'specific' or 'made' (pools planned before 2026-12-13 said stock / ai: both read as made, the safer default)."""
    return "specific" if (row or {}).get("look") == "specific" and str((row or {}).get("subject") or "").strip() else "made"


def plan_pool(cfg, job, items, log=print, stop=lambda: False):
    """items [(bid, vo, shot)] -> {bid: {look, subject, q, shot, gallery}} (cached in build/conveyor/pool.json)."""
    pf = _dir(job) / "pool.json"; have = _read(pf, {})
    todo = [it for it in items if it[0] not in have]
    if todo:
        from .llm import LLM
        facts = str(cfg.get("story_facts") or "")[:1200]
        from . import limits
        gc = limits.cap(cfg, "conveyor_gallery_max")   # owner 2026-12-16: no count cap; the one-in-nine variety share stays
        gmax = max(1, round(len(items) / 9)) if gc is None else min(gc, max(1, round(len(items) / 9)))
        gleft = max(0, gmax - sum(1 for r in have.values() if r.get("gallery")))
        try:
            with LLM(cfg, log, stop) as llm:
                for k in range(0, len(todo), 15):   # 15 a call: the long shot descriptions need the room
                    part = todo[k:k + 15]
                    rows = "\n".join(json.dumps({"section": b.rsplit("_", 1)[0], "id": b, "narration": vo[:500], "shot": sh[:300]},
                                                   ensure_ascii=False) for b, vo, sh in part)
                    want = min(gleft, max(1 if gleft else 0, round(gmax * len(part) / max(1, len(items)))))
                    try:
                        j = llm.trace("conveyor pool").chat_json(POOL_SYS, POOL_ASK.format(gmax=want, rows=rows, facts=(
                            "Story facts (never contradict them): " + facts) if facts else ""), max_tokens=max(2500, 420 * len(part) + 600))
                    except Exception as e:
                        if str(e) in ("cancelled", "stopped"): raise
                        log(f"  conveyor pool: planning call failed ({str(e)[:120]}); plain searches for {len(part)} beat(s)"); j = {}
                    got = {str(r.get("id")): r for r in (j.get("beats") or []) if isinstance(r, dict)} if isinstance(j, dict) else {}
                    miss = [b for b, _, _ in part if b not in got]
                    if miss: log(f"  conveyor pool: the planner left out {len(miss)} of {len(part)} beat(s) ({', '.join(miss[:6])}); plain rows for them")
                    for b, vo, sh in part:
                        r = got.get(b) or {}
                        row = _fallback_row(vo, sh)
                        qs = [" ".join(str(x).split())[:80] for x in (r.get("queries") or []) if str(x or "").strip()][:3]
                        if not qs and str(r.get("q") or "").strip(): qs = [str(r["q"]).strip()[:80]]
                        if qs: row["q"] = qs[0]; row["queries"] = qs
                        row["avoid"] = " ".join(str(r.get("avoid") or "").split())[:80]
                        if str(r.get("similar") or "").strip(): row["similar"] = str(r["similar"]).strip()[:50]
                        if r.get("look") in ("specific", "made"): row["look"] = r["look"]
                        row["subject"] = " ".join(str(r.get("subject") or "").split())[:80] if row["look"] == "specific" else ""
                        if row["look"] == "specific" and not row["subject"]: row["look"] = "made"
                        if len(str(r.get("shot") or "").split()) >= 6: row["shot"] = " ".join(str(r["shot"]).split())[:760]
                        g = r.get("gallery")
                        if isinstance(g, list) and gleft > 0:
                            g = [" ".join(str(x).split())[:300] for x in g if str(x or "").strip()][:4]
                            if len(g) >= 3: row["gallery"] = g; gleft -= 1
                        have[b] = row
        except Exception as e:
            if str(e) in ("cancelled", "stopped"): raise
            log(f"  conveyor pool: no planning model ({str(e)[:120]}); plain searches")
            for b, vo, sh in todo: have.setdefault(b, _fallback_row(vo, sh))
        _write(pf, have)
        log(f"  conveyor pool: {len(have)} beat(s) planned, {sum(1 for r in have.values() if r.get('gallery'))} gallery beat(s), "
            f"{sum(1 for r in have.values() if look_of(r) == 'made')} made picture(s), "
            f"{sum(1 for r in have.values() if look_of(r) == 'specific')} specific subject(s) for real media")
    return have


def _flow_beats(cfg, items, pool, source_ids, bible=None, labels=None):
    """Up to flow_batch_max pictures for Flow, chosen gallery first, then the made beats, then the specific ones (Flow is their
    backup) - sent in BEAT ORDER. Each prompt is the planner's sequenced shot, with the Asset Bible's look of the people and
    places the line names, and those reference pictures as ingredients (refs)."""
    from . import asset_bible
    cap = int(cfg.get("flow_batch_max", 60)); pos = {b: i for i, (b, _, _) in enumerate(items)}
    gal, made, rest = [], [], []
    for b, vo, sh in items:
        r = pool.get(b) or {}
        for k, p in enumerate(r.get("gallery") or []):
            gal.append({"id": f"{b}__g{k}", "prompt": p, "narration": vo, "_b": b})
        if b in source_ids: continue
        pr = asset_bible.with_look(bible, vo, r.get("shot") or sh)
        if r.get("avoid"): pr += f" Not: {r['avoid']}."
        x = {"id": b, "prompt": pr, "narration": vo, "_b": b}
        if labels:
            refs = asset_bible.refs_for(bible, vo, labels)
            if refs: x["refs"] = refs
        (made if look_of(r) == "made" else rest).append(x)
    chosen = (gal + made + rest)[:cap]
    chosen.sort(key=lambda x: (pos.get(x["_b"], 0), x["id"]))
    return [{k: v for k, v in x.items() if k != "_b"} for x in chosen]


def _flow_thread(cfg, job, fb, log, stop, st, project=None, first_n=1):
    try:
        from . import flow_batch
        got = flow_batch.run(cfg, job, fb, log, stop, sub="conveyor_flow", project=project, first_n=first_n)
        log(f"  conveyor pool: Flow brought {len(got)} of {len(fb)} picture(s)")
    except Exception as e:
        log(f"  conveyor pool: Flow batch failed ({type(e).__name__}: {str(e)[:120]}); the belt goes on without it")
    finally:
        st["flow_done"].set()


WIDE_STOCK = {"commons": True}   # tests switch it off; cfg commons_on sets it per job


def api_search(q, vo, log, k=4):
    """Pexels + Pixabay, interleaved (owner 2026-12-12: legal stock from the two APIs; they answer in seconds - no browser search,
    no slow archive). A query naming a person is not sent (footage.queries_for_stock)."""
    from . import footage
    qs = footage.queries_for_stock([q], vo) if q else []
    if not qs: return []
    lists = []
    from . import extra_footage
    # spec 12-19 item 1: the best licence-free clip from wherever - Commons (PD / CC, credited) beside the two stock APIs
    wide = WIDE_STOCK.get("commons", True) and not __import__("os").environ.get("PYTEST_CURRENT_TEST")   # tests stay offline
    fns = (footage.pexels, footage.pixabay) + ((extra_footage.commons,) if wide else ())
    for fn in fns:
        try: lists.append(fn(qs[0], "landscape", log, 1920)[:k])
        except Exception as e: log(f"    {fn.__name__} '{qs[0]}' failed ({str(e)[:60]})")
    return [x for pair in __import__("itertools").zip_longest(*lists) for x in pair if x]


def queries_of(row, sh=""):
    r = row or {}
    return [q for q in (r.get("queries") or [r.get("q") or r.get("subject") or " ".join(str(sh).split()[:4])]) if q]


def wide_search(qs, vo, log, want=8, k=4):
    """owner 2026-12-13 ("cast a wider net"): the most specific search first, the broader phrasings after, until `want`
    candidates; duplicates dropped. -> candidates, most specific query's first."""
    out, seen = [], set()
    for q in qs:
        for x in api_search(q, vo, log, k):
            key = (x.get("src"), x.get("id"))
            if key not in seen: seen.add(key); out.append(x)
        if len(out) >= want: break
    return out[:want]


def _stock_cands(cfg, job, items, pool, source_ids, log, stop):
    """Stock candidates searched in the pool for every beat over all its queries (spec 12-19 item 1: stock first wherever
    moving footage fits; specific beats searched first). The stock prefetch budget still bounds it."""
    only_specific = not cfg.get("own_stock_search", False)
    if only_specific and not cfg.get("own_stock_specific", True):   # Tariq 2026-12-21: all stock comes from Koda
        log("  conveyor pool: no stock search of our own (all stock requests go to Koda)"); return
    if only_specific:   # owner 2026-12-26: people, news, history and current affairs search real/archival footage too
        items = [it for it in items if look_of(pool.get(it[0])) == "specific"]
        log(f"  conveyor pool: own stock search for the {len(items)} specific beat(s) (people, events, history); Koda still first")
    cf = _dir(job) / "stock_cands.json"; have = _read(cf, {})
    n = 0
    WIDE_STOCK["commons"] = bool(cfg.get("commons_on", True))
    until = time.time() + 60 * float(cfg.get("stock_prefetch_min", 20) or 20)
    for b, vo, sh in sorted(items, key=lambda it: look_of(pool.get(it[0])) != "specific"):
        if stop(): return
        if time.time() > until:   # bounded: the rest search on demand in the stock rung (seconds a beat)
            log(f"  conveyor pool: stock prefetch budget spent; {len(items) - len(have)} beat(s) search when the belt reaches them"); break
        if b in have or b in source_ids: continue
        r = pool.get(b) or {}
        qs = queries_of(r, sh)
        have[b] = wide_search(qs, vo, log)   # spec 12-19 item 1: every beat over all its queries (stock is the default)
        n += 1
        if n % 10 == 0: _write(cf, have)
    _write(cf, have)
    log(f"  conveyor pool: stock candidates for {len(have)} beat(s)")


def _items(job, plan):
    return [(v["id"], vo_of(plan, s, v), shot_of(v, vo_of(plan, s, v))) for s, v in beats(plan)]


def _imagebot_items(items, pool, src=(), job=None):
    """[(bid, vo, shot)] + the pool -> ImageBot webhook items; a source beat uses the source video, never a made picture.
    clip (owner 12-29): the beat needs motion, has no usable stock / archive / source clip and names no real person."""
    from . import rung_walk
    try: from . import open_sources
    except Exception: open_sources = None
    out = []
    for bid, vo, shot in items:
        if bid in src: continue
        row = pool.get(bid) or {}
        sh = row.get("shot") or shot
        ppl = ["named person"] if (NAME.search(str(sh or "")) or NAME.search(str(vo or ""))) else []
        archive = bool(job and open_sources and open_sources.stock_candidates(job, bid))
        it = {"id": bid, "shot": sh, "people": ppl,
              "clip": bool(pool) and look_of(row) == "made" and not ppl and not archive and rung_walk.motion_needed(vo)}
        if job:
            seed = (Path(job) / "build" / "conveyor_flow" / f"{bid}.jpg")
            it["seed"] = str(seed) if seed.is_file() else None
        out.append(it)
    return out


def start(cfg, job, plan, log=print, stop=lambda: False):
    """Start the bulk pool beside the narration (idempotent). Never raises."""
    if not on(cfg): return None
    key = str(Path(job))
    with _LOCK:
        st = _RUN.get(key)
        if st and st["thread"].is_alive(): return st
        st = {"planned": threading.Event(), "flow_done": threading.Event(), "stock_done": threading.Event(), "flow_ids": set(),
              "standin_done": threading.Event(), "standin_stop": threading.Event(), "t0": time.time()}
        _RUN[key] = st
    pc = copy.deepcopy(plan)
    thin(cfg, pc, lambda m: None)   # the same beats the belt will walk (run() thins the job's own plan the same way)

    def run():
        try:
            from . import director, story_facts
            c = story_facts.with_facts(cfg, job, log)
            try: director.route_plan(job, pc, c, log, stop, kind="long")   # warms build/director_routes.json for the belt
            except Exception as e:
                if str(e) == "cancelled": raise
                log(f"  conveyor pool: source decisions not pre-made ({str(e)[:100]})")
            items = _items(job, pc)
            src = {v["id"] for _, v in beats(pc) if v.get("source_visual") and (v.get("director") or {}).get("source_allowed")}
            if legal_budget(c, job, 1.0): src = set()   # another creator's video: a source beat still needs our own picture
            try:   # owner 12-29: the stills as soon as the shots are written (one call); nothing waits for them
                from . import imagebot_rung
                imagebot_rung.send_batch(c, job, _imagebot_items(items, {}, src, job), log, phase="stills", output="long")
            except Exception as e: log(f"  conveyor pool: ImageBot stills not sent ({str(e)[:80]})")
            pool = plan_pool(c, job, items, log, stop)
            st["planned"].set()
            try:
                from . import stock_exchange
                from . import flow_batch as _fbm
                fids = {b["id"] for b in _flow_beats(c, items, pool, src)} if _fbm.enabled(c)[0] else set()
                threading.Thread(target=stock_exchange.send_plan, args=(c, job, log, fids), daemon=True).start()   # Koda: ONE batch
            except Exception as e: log(f"  conveyor pool: Koda batch not sent ({str(e)[:80]})")
            try:   # owner 12-29: the clips once the planning-stage stock search is done (one call, capped per job)
                from . import imagebot_rung
                imagebot_rung.send_batch(c, job, _imagebot_items(items, pool, src, job), log, phase="clips", output="long")
            except Exception as e: log(f"  conveyor pool: ImageBot clips not sent ({str(e)[:80]})")
            bible, project, labels = {}, None, {}
            try:   # owner 2026-12-13: one look per video - the recurring people / places / objects first (one Flow message)
                from . import flow_batch, asset_bible
                if flow_batch.enabled(c)[0] and c.get("conveyor_bible", True):
                    bible = asset_bible.build(dict(c, asset_bible_angles=1, asset_bible_max=c.get("conveyor_bible_max")),
                                              Path(job), pc, log, stop) or {}
                    project, labels = asset_bible.flow_refs(job, bible)
            except Exception as e:
                if str(e) == "cancelled": raise
                log(f"  conveyor pool: no reference sheets ({str(e)[:100]}); scenes made without them")
            fb = _flow_beats(c, items, pool, src, bible, labels)
            st["flow_ids"] = {b["id"] for b in fb}
            threading.Thread(target=_flow_thread, args=(c, job, fb, log, stop, st, project, len(labels) + 1 if labels else 1),
                             daemon=True).start()
            if fb and c.get("flow_standins", False):   # owner 2026-12-16: no STAGE stand-ins for Flow shots
                import contextvars
                st["standin_thread"] = threading.Thread(target=contextvars.copy_context().run,
                                                        args=(_standin_thread, c, job, fb, log, stop, st), daemon=True,
                                                        name=f"conveyor-standin-{Path(job).name}")
                st["standin_thread"].start()
            else: st["standin_done"].set()
            _stock_cands(c, job, items, pool, src, log, stop)
        except Exception as e:
            log(f"  conveyor pool stopped ({type(e).__name__}: {str(e)[:120]})")
        finally:
            st["planned"].set(); st["stock_done"].set()
            if not st["flow_ids"]: st["flow_done"].set(); st["standin_done"].set()
            log(f"  conveyor pool: bulk fetch planned and searched in {(time.time() - st['t0']) / 60:.1f} min")
    import contextvars   # the pool runs in the caller's context: started while another job holds the GPU, its vision checks defer
    st["thread"] = threading.Thread(target=contextvars.copy_context().run, args=(run,), daemon=True, name=f"conveyor-pool-{Path(job).name}")
    st["thread"].start()
    log("Conveyor pool: source decisions, picture plan, Koda batch, Flow batch and stock search started beside the narration")
    return st


def _state_of(job):
    return _RUN.get(str(Path(job)))


# ------------------------------------------------------------------ the local vision check
CHECK = """You check one picture before it is used as B-roll in a news video.
Narration over it: "{vo}"
The shot wanted: "{shot}"
B-roll rarely shows every detail of a line; judge it the way a film editor would.
Judge the SUBJECT, not the styling: lens, framing, camera angle, light, time of day, colour grade, mood and other cinematic
wording in the shot wanted are never a reason to lower the score - the right subject shot differently still fits.
If the shot wanted says NOT something and the picture shows that thing, score 0.
If the narration names a real person, a close-up or portrait of one stranger scores 0 (viewers would take him or her for
that person); crowds, places, hands and objects are fine.
Answer with JSON only:
{{"score": 3 if it shows what the line is about, 2 if it shows the right kind of subject, place or activity (fair generic B-roll
  for the line), 1 if it only shares the line's setting or mood, 0 if it is unrelated or would confuse a viewer,
 "mostly_text": true if big words or letters fill most of the frame,
 "collage": true if it is several separate pictures in a grid or stacked,
 "broken": true if it is blank, garbled, badly distorted, or has a big watermark across it,
 "seen": "one sentence: what the picture shows"}}"""


BLIND = """Describe this picture in one plain sentence: what it shows, where, doing what. Answer with JSON only: {"seen": "..."}"""
REJUDGE = """
Someone who saw only the picture (not the shot wanted) described it as: "{blind}". Judge the picture by that description."""


def echoed(seen, shot):
    """Grok 12-16 (job 141425: 8 of 88 stock checks returned the shot text itself as "seen" - three different clips all 'A telephoto
    shot of a hummingbird in full hover at a clear glass nectar feeder'): the 7B vision model sometimes parrots the prompt."""
    import difflib
    a = " ".join(str(seen or "").lower().split())[:140]; b = " ".join(str(shot or "").lower().split())[:140]
    if len(a) < 30 or not b: return False
    return a in b or difflib.SequenceMatcher(None, a, b[:len(a) + 20]).ratio() > 0.8


def _vision(cfg, image, prompt, timeout):
    import base64, requests
    from .footage import vet_ctx
    if cfg.get("vet_provider", "local") not in ("local", "", None, "off"):
        from . import footage
        return footage._vision(cfg, image, prompt)
    from . import gpu_lock
    gpu_lock.local_model_or_defer("vision check")
    url = cfg.get("ollama_url", "http://127.0.0.1:11434").rstrip("/")
    r = requests.post(url + "/api/chat", timeout=max(5, timeout), json={"model": cfg.get("vet_model", "qwen2.5vl:7b"), "stream": False,
        "keep_alive": "10m", "messages": [{"role": "user", "content": prompt, "images": [base64.b64encode(Path(image).read_bytes()).decode()]}],
        "options": {"temperature": 0.1, "num_predict": 160, "num_ctx": vet_ctx(cfg)}})
    if r.status_code != 200: raise RuntimeError(f"Ollama {r.status_code}")
    return r.json()["message"]["content"]


SUBJECT = """
This beat needs one specific subject: "{subject}". Add "subject_shown": true if the picture shows that subject recognisably - that
place, that kind of object or vehicle, a good-enough instance of it (spec 12-19: a fair match passes; framing, angle, light or
styling never matter). For a named real person it must be that person, not a look-alike stranger. False only when it shows
something else, or merely the same setting without the subject."""


def judge_version(cfg):
    """Grok 12-16: a changed judge (prompt or model) never reuses old verdicts."""
    import hashlib
    raw = "|".join((CHECK, SUBJECT, BLIND, REJUDGE, str(cfg.get("vet_model", "qwen2.5vl:7b"))))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]


def check(cfg, image, vo, shot, deadline, strict=True, log=print, subject="", need=None, meta=None, avoid=""):
    """The vision check, cached in the job's inventory (Grok spec 12-16: one judge call per candidate, no second opinions)."""
    from . import inventory
    key = inventory.judge_key(image, f"{vo}|{avoid}|{judge_version(cfg)}", shot, need, subject, strict)
    hit = None if cfg.get("judge_cache_off") else inventory.cached(image, key)
    if hit is not None:
        if meta is not None and hit.get("score") is not None: meta.update(score=hit["score"], seen=hit.get("seen") or "")
        log(f"    judged before: {hit.get('why', '')[:100]} (cached)")
        return bool(hit.get("ok")), str(hit.get("why") or "")
    m = meta if meta is not None else {}
    ok, why = _check(cfg, image, vo, shot, deadline, strict, log, subject, need, m, avoid)
    if not m.get("unverified") and why not in ("no time left for the vision check",):
        try: inventory.remember(image, key, ok, why, m)
        except Exception: pass
    return ok, why


def _check(cfg, image, vo, shot, deadline, strict=True, log=print, subject="", need=None, meta=None, avoid=""):
    """-> (ok, why). The local vision model looks at the picture (or a clip's middle frame); `strict` wants a fit, the similar
    rung only a related picture. When the model is down the picture passes (a check outage never stops the belt).
    subject: a specific beat's subject - real media must clearly show it (owner 2026-12-13); need: the score wanted (made
    beats' stock fallback wants 3, the line itself); meta: filled with {"score", "seen"} (the report's coherence column)."""
    from .llm import parse_json
    if avoid: shot = f"{shot} (NOT {avoid})"
    left = deadline - time.time()
    if left < 6: return False, "no time left for the vision check"
    try:
        ask = CHECK.format(vo=str(vo)[:450].replace('"', "'"), shot=str(shot)[:300].replace('"', "'"))
        if subject: ask = ask.replace("\nAnswer with JSON only:", SUBJECT.format(subject=str(subject)[:80].replace('"', "'")) + "\nAnswer with JSON only:")
        j = parse_json(_vision(cfg, image, ask, left - 2)) or {}
        if echoed(j.get("seen"), shot) and deadline - time.time() > 14:   # re-asked once blind, then judged on that description
            blind = " ".join(str((parse_json(_vision(cfg, image, BLIND, (deadline - time.time()) / 2 - 1)) or {}).get("seen") or "").split())[:200]
            if blind:
                log(f"    vision echoed the shot text; re-asked blind: {blind[:100]}")
                j2 = parse_json(_vision(cfg, image, ask.replace("\nAnswer with JSON only:", REJUDGE.format(blind=blind.replace('"', "'"))
                                                                + "\nAnswer with JSON only:"), deadline - time.time() - 2)) or {}
                if j2: j = dict(j2, seen=blind)
    except Exception as e:
        # owner: a check outage never stops the belt - but the picture is recorded as unverified and checked again once the job
        # has the GPU (review VS-001 / VS-R02); GPU-light mode defers the check instead of loading the model beside another job
        if meta is not None: meta.update(unverified=True, deferred=type(e).__name__ == "GpuDeferred")
        if type(e).__name__ == "GpuDeferred":
            log("    vision check deferred (another job has the GPU); picture kept for now, checked again later"); return True, "vision check deferred"
        log(f"    vision check unavailable ({str(e)[:80]}); picture kept, unverified"); return True, "vision check unavailable"
    yes = lambda k: str(j.get(k)).strip().lower() in ("true", "yes", "1")
    seen = " ".join(str(j.get("seen") or "").split())[:140]
    if yes("broken"): return False, f"broken or watermarked ({seen})"
    if yes("mostly_text"): return False, f"mostly text ({seen})"
    if yes("collage"): return False, f"a collage ({seen})"
    try: score = int(float(j.get("score")))
    except (TypeError, ValueError): score = 2 if yes("fits") else (1 if yes("related") else 0)
    if meta is not None: meta.update(score=score, seen=seen)
    need = need or (2 if strict else 1)   # an exact rung wants the right subject; the similar rung the same setting or mood
    if score < need: return False, f"fit {score}/3, needs {need} ({seen})"
    if subject and not yes("subject_shown"): return False, f"does not clearly show {subject} ({seen})"
    facts = cfg.get("story_facts") or ""
    if facts and seen and deadline - time.time() > 8:
        try:
            from . import render_gate
            bad = render_gate.contradiction(cfg, facts, seen, vo, log)
            if bad: return False, f"contradicts the story facts ({bad})"
        except Exception: pass
    return True, seen


def _mid_frame(clip, dest):
    d = media.dur(clip, tries=1) or 2.0
    media.ff("-ss", f"{d * 0.5:.2f}", "-i", clip, "-frames:v", "1", "-q:v", "3", dest, timeout=60)
    return dest


# ------------------------------------------------------------------ renders: every beat leaves as an .mp4 of its own length
MOVES = ["wide", "dolly", "orbit-r", "close", "crane-down", "pull", "low-angle", "orbit-l", "push", "pedestal-up", "hero", "pan-lr",
         "tilt-down", "pan-rl"]


def render_still(still, secs, out, idx, prev=None):
    """A still -> its rigid camera move (camera_moves.render_path, rigid: nothing bends), focused on the faces when it has any."""
    import cv2
    from . import camera_moves
    move = MOVES[idx % len(MOVES)]
    if move == prev: move = MOVES[(idx + 1) % len(MOVES)]
    box = None
    try:
        img = cv2.imread(str(still), cv2.IMREAD_COLOR)
        if img is not None: box = camera_moves.faces_box(img)
    except Exception: box = None
    if box and move in ("pan-lr", "pan-rl", "crane-down", "tilt-down"): move = "close"   # a face: stay on it
    camera_moves.render_path(still, [(move, float(secs))], out, box=box, size=(W, H), rigid=True)
    if not media.ok(out, 0.5): raise RuntimeError("camera move render failed")
    return move


def flow_ready_first(ch, job, bid, cfg=None):
    """Grok 12-16 (job 141425: Flow had 28 of 32 pictures on disk, yet made beats spent ~140 s each in the makers): a Flow
    picture ALREADY on disk costs no wait, so the flow rung moves to just before the makers. It still has to pass the
    beat's picture check; a miss goes on to the makers. Beats Flow did not cover keep the owner's order. -> chain."""
    if not (cfg or {}).get("flow_ready_first", True) or "flow" not in ch or "makers" not in ch: return list(ch)
    if ch.index("flow") < ch.index("makers"): return list(ch)
    if not (Path(job) / "build" / "conveyor_flow" / f"{bid}.jpg").is_file(): return list(ch)
    out = [x for x in ch if x != "flow"]; out.insert(out.index("makers"), "flow")
    return out


_SCENE_CAPPED = {}   # job -> times a makers scene move hit its cap and fell back to the camera move
_SCENE_TIMES = {}    # job -> seconds of each finished seed-scene render (the median is logged)


def scene_median(job):
    t = sorted(_SCENE_TIMES.get(str(job)) or [])
    return t[len(t) // 2] if t else None


def animate_beat(c):
    """The media plan marked this beat "animate" (its picture should move as a scene, not a camera move)."""
    try:
        from . import media_plan
        return media_plan.planned_use(c.get("job"), "long", c.get("bid")) == "animate"
    except Exception:
        return False


def move_picture(c, pic, label):
    """A checked still -> the beat's clip. owner 2026-12-13: ".js renditions because they are quicker ... Flow could just make seed
    images and used for other renditions" - two beats in three become a Three.js scene-library move (seed_fill / seed_float),
    the third a rigid camera move (variety); a scene render that fails falls back to the camera move. -> (out, how)"""
    share = float(c["cfg"].get("conveyor_seed_scene_share", 0.67))
    k = str(c.get("job"))
    if c["cfg"].get("seed_scene_animate_only", True) and not animate_beat(c):
        share = 0   # Grok spec 12-16: the ~78 s seed scene runs only for a beat the media plan marked "animate"
    if c.get("scene_cap") and _SCENE_CAPPED.get(k, 0) >= int(c["cfg"].get("makers_scene_skip_after", 2)):
        share = 0   # Grok 12-16: after 2 timeouts in a job, the rest of the makers' beats go straight to the rigid move
    if share > 0 and (c["idx"] * share) % 1.0 < share - 1e-9 or share >= 1:
        try:
            from . import scene_lib
            t = scene_lib.pick(c["vo"], 1, c["idx"], c.get("prev_tpl"))
            cap = float(c.get("scene_cap") or 120)   # makers: 30 s (Grok 12-16: a 75 s scene render per beat was the sink)
            t0 = time.time()
            out, why = scene_lib.render(t, [pic], c["secs"], W, H, c["out"], c["log"], seed=c["idx"],
                                        timeout=max(20, min(cap, c["deadline"] - time.time())), cfg=c["cfg"])
            if out:
                c["tpl"] = t
                _SCENE_TIMES.setdefault(k, []).append(round(time.time() - t0, 1))
                return out, f"{label}, Three.js {why}"
            if c.get("scene_cap") and "time" in str(why).lower():
                _SCENE_CAPPED[k] = _SCENE_CAPPED.get(k, 0) + 1
                n = int(c["cfg"].get("makers_scene_skip_after", 2))
                c["log"](f"    seed scene over its {cap:.0f} s cap; camera move instead ({_SCENE_CAPPED[k]} this job"
                         + (f"; the makers' seed scenes are off for the rest of the job" if _SCENE_CAPPED[k] >= n else "") + ")")
            else:
                c["log"](f"    seed scene failed ({why}); camera move instead")
        except Exception as e:
            c["log"](f"    seed scene failed ({str(e)[:80]}); camera move instead")
    move = render_still(pic, c["secs"], c["out"], c["idx"], c.get("prev_move"))
    c["move"] = move
    return c["out"], f"{label}, {move} camera move"


def _probe(src):
    import subprocess
    from .media import _bin
    try:
        r = subprocess.run([_bin("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                            "-of", "csv=p=0", str(src)], capture_output=True, text=True, timeout=30)
        w, h = [int(x) for x in r.stdout.strip().split(",")[:2]]
        return w, h
    except Exception:
        return 0, 0


def motion(src, secs=8.0):
    """Mean absolute frame-to-frame difference (0-255) of the clip's first seconds at 160x90, 5 fps. Calibrated 2026-12-12 on the
    Weinstein preview: clips that read as a frozen picture measured 0.06-0.16, ordinary footage 0.8-3.5. None = unmeasurable."""
    import subprocess
    try:
        import numpy as np
        r = subprocess.run(["ffmpeg", "-v", "error", "-t", f"{secs:.2f}", "-i", str(src), "-vf", "fps=5,scale=160:90,format=gray",
                            "-f", "rawvideo", "-"], capture_output=True, timeout=60)
        a = np.frombuffer(r.stdout, dtype=np.uint8)
        n = a.size // (160 * 90)
        if n < 3: return None
        f = a[: n * 160 * 90].reshape(n, 90, 160).astype(np.int16)
        return float(np.abs(np.diff(f, axis=0)).mean())
    except Exception:
        return None


def still_clip(cfg, src):
    """'near-still clip (motion 0.12)' when the clip barely moves (it reads as a freeze on screen), else ''."""
    m = motion(src)
    lo = float((cfg or {}).get("conveyor_min_motion", 0.35))
    return f"near-still clip (motion {m:.2f} < {lo})" if m is not None and m < lo else ""


TAIL_PUSH_MAX = 4.0   # 12-31: a clip's last frame is pushed for at most this long; a longer gap loops the clip


def adapt_clip(src, secs, out, log=print):
    """Fit any legal clip to the beat (owner 2026-12-12: "use FFmpeg ... to crop or adapt it to fit the beat"):
      - near 16:9: cover-cropped to the frame; any other shape: the whole clip over a blurred, darker copy of itself (no heads cut);
      - longer than the beat: its first `secs`; shorter: it plays ONCE at real speed, then its last frame carries on with a slow
        rigid push (a slowed clip judders) - one continuous shot."""
    src, out = Path(src), Path(out)
    d = media.dur(src) or 0.0
    if d <= 0.3: raise RuntimeError("clip has no length")
    w, h = _probe(src); ar = (w / h) if w and h else 16 / 9
    if 1.6 <= ar <= 1.95:
        vf = f"scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H},setsar=1,fps={FPS},format=yuv420p"
        fc = None
    else:
        fc = (f"[0:v]split[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},gblur=sigma=28,eq=brightness=-0.10[bg];"
              f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease:flags=lanczos[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,fps={FPS},format=yuv420p[v]")
    play = min(d, float(secs))
    first = out.with_name(out.stem + "_a.mp4") if d < secs - 0.7 else out
    args = ["-i", src, "-t", f"{play:.3f}", "-an"]
    args += (["-filter_complex", fc, "-map", "[v]"] if fc else ["-vf", vf])
    media.ff(*args, "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", first, timeout=300)
    if first == out:
        if d < secs:   # a short gap: hold the last frame
            held = out.with_name(out.stem + "_h.mp4")
            media.ff("-i", out, "-vf", f"tpad=stop_mode=clone:stop_duration={secs - d:.3f}", "-an", "-c:v", "libx264", "-preset",
                     "veryfast", "-crf", "16", held, timeout=120); held.replace(out)
        return out, f"{w}x{h} clip {'cropped' if not fc else 'fitted whole over a blurred fill'}, {play:.1f}s"
    if secs - play > float(TAIL_PUSH_MAX):
        # 12-31 (job 20261231_155900: code-drawn scenes of 12 s "then its last frame pushed in for 22.7s"; the smoke scan
        # flagged them as held pictures): a long gap plays the clip again instead of pushing one frozen frame
        n = int(-(-float(secs) // play)) + 1
        lst = out.with_name(out.stem + "_list.txt")
        lst.write_text("".join(f"file '{first.name}'\n" for _ in range(n)), encoding="utf-8")
        media.ff("-f", "concat", "-safe", "0", "-i", lst, "-t", f"{float(secs):.3f}", "-c:v", "libx264", "-preset", "veryfast",
                 "-crf", "16", "-pix_fmt", "yuv420p", "-r", str(FPS), out, timeout=300, cwd=str(out.parent))
        for f in (first, lst): Path(f).unlink(missing_ok=True)
        return out, f"{w}x{h} clip, {play:.1f}s at real speed, looped to {float(secs):.1f}s"
    # the last frame carries the rest of the beat with a rigid push that starts on the very same framing (no visible join)
    last = out.with_name(out.stem + "_last.jpg")
    media.ff("-sseof", "-0.08", "-i", first, "-frames:v", "1", "-q:v", "2", last, timeout=60)
    from . import camera_moves
    tail = out.with_name(out.stem + "_b.mp4")
    camera_moves.render_path(str(last), [("push", float(secs) - play + 0.1)], tail, size=(W, H), rigid=True)
    lst = out.with_name(out.stem + "_list.txt")
    lst.write_text(f"file '{first.name}'\nfile '{tail.name}'\n", encoding="utf-8")
    media.ff("-f", "concat", "-safe", "0", "-i", lst, "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p",
             "-r", str(FPS), out, timeout=300, cwd=str(out.parent))
    for f in (first, tail, last, lst): Path(f).unlink(missing_ok=True)
    return out, f"{w}x{h} clip, {play:.1f}s at real speed then its last frame pushed in for {secs - play:.1f}s"


# ------------------------------------------------------------------ the rungs. Each: ctx -> (out mp4 | "source" | None, why)
def _r_source(c):
    v = c["v"]
    if not (v.get("source_visual") and (v.get("director") or {}).get("source_allowed")):
        return None, "no source moment planned for this line"
    from . import source_visuals
    item = source_visuals.make(c["cfg"], c["job"], c["job"] / "build", {**v, "vo": c["vo"]}, c["log"])
    if not item: return None, "no source clip cut"
    c["source_item"] = item
    return "source", f"source clip at {float((v.get('source_visual') or {}).get('start') or 0):.0f}s"


def _r_koda(c):
    from . import stock_exchange
    c["koda_tried"] = True
    got = stock_exchange.ready(c["cfg"], c["job"], "long", c["bid"], c["log"])
    for child in ([] if got else children_of(c["job"], c["bid"])):   # Grok spec 12-16: a folded beat's clip is already paid for
        got = stock_exchange.ready(c["cfg"], c["job"], "long", child, c["log"])
        if got: c["log"](f"    Koda clip of folded beat {child} offered to {c['bid']}"); break
    made = False
    if not got:   # Tariq 2026-12-21: her follow-up media for a not_found stock ask (stock_exchange.chase)
        got = stock_exchange.ready_media(c["cfg"], c["job"], "long", c["bid"], c["log"])
        made = bool(got) and (str(got[1].get("licence") or "").strip().lower() in ("generated", "made", "ai", "")
                              or bool(got[1].get("generated")))
    if got and not made and stock_exchange.synthetic(got[1].get("licence")):   # 01-01: "AI-generated by Koda - no third-party licence"
        made = True
    if not got: return None, "no Koda clip delivered for this beat (yet)"
    src, res = got
    # Phase A 2026-12-19 (owner): Koda searches, judges and overrides - her delivered clip is used on HER verdict. Our own
    # vision judge no longer rejects it (job 20261219_131139 s0_2: a Coverr clip Koda delivered was thrown away here and
    # the beat fell to a generic man). Only her explicit REJECT, or a technically broken (frozen) clip, is refused.
    # Tariq 2026-12-22 (directive): stock is an ABSTRACT rung - a delivered result is a valid asset, used as delivered. No
    # re-judging and no QC gate of ours (frozen-clip check, spot-check, frame check, video QC all removed for it). Only her own
    # answer decides: a REJECT / failure from her is a failure, and the beat falls to the next rung.
    kv = str(res.get("verdict") or "").strip().upper()
    if kv == "REJECT": return None, f"Koda reported a failure for this clip: {str(res.get('reason') or '')[:100]}"
    if not made and not stock_exchange.may_modify(res.get("licence")):   # made media is ours to fit
        out = stock_exchange._framed(src, c["out"], W, H, c["secs"])
        if not out: return None, "Koda clip could not be framed"
        how = "shown unchanged in a framed window (licence)"
    else:
        _, how = adapt_clip(src, c["secs"], c["out"], c["log"])
    if made:   # made behind the curtain: labelled like every made picture
        c["ai"] = True; c["onscreen_label"] = "AI ILLUSTRATION"
    c["credit"] = "" if made else stock_exchange.credit(res)
    c["prov"] = {"provider": f"koda:{'made' if made else (res.get('source') or '?')}", "page": res.get("page_url") or res.get("url") or "", "licence": res.get("licence") or "unknown",
                 "author": res.get("attribution") or "", "koda_verdict": kv or "none"}
    return c["out"], (f"Koda made media ({res.get('source') or 'behind the curtain'}; AI ILLUSTRATION): {how}" if made
                      else f"Koda clip ({res.get('source')}, {res.get('licence')}): {how}")


def _flow_pic(c, fid):
    wd = c["job"] / "build" / "conveyor_flow"; p = wd / f"{fid}.jpg"
    st = _state_of(c["job"])
    wait = float(c["cfg"].get("conveyor_flow_wait_secs", 0) or 0) > 0   # owner 2026-12-16: Flow is never waited for (0)
    while wait and not p.is_file() and st and fid in st.get("flow_ids", set()) and not st["flow_done"].is_set() and time.time() < c["deadline"] - 45:
        if standin_of(c["job"], fid): break   # owner 2026-12-14 "don't pend": the local stand-in is ready, Flow is not awaited
        time.sleep(3)
    return p if p.is_file() else None


def standin_of(job, bid):
    p = Path(job) / "build" / "conveyor_standin" / f"{bid}.mp4"
    return p if p.is_file() and p.stat().st_size > 1000 else None


def _standin_thread(cfg, job, fb, log, stop, st):
    """Owner 2026-12-14: "if flow fails to deliver, do local render that does it with .js like atlas/stage or three.js. minimize
    processing time. don't pend." While the Flow batch runs, every shot sent to Flow gets a STAGE (three.js atlas) stand-in
    drawn here, in beat order. A Flow shot that never comes back (failed, blocked, stopped, late) takes its stand-in at once.
    The GPU is only borrowed when free: in GPU-light mode a busy GPU (narration, another job) skips the shot for now and
    it is tried again a little later; drawing stops when Flow is done and every shot is delivered or stood in for."""
    from . import gpu_lock, stage_rung
    gpu_lock.set_yield(float(cfg.get("standin_gpu_wait_s", 5)))
    wd = Path(job) / "build" / "conveyor_standin"; wd.mkdir(parents=True, exist_ok=True)
    fdir = Path(job) / "build" / "conveyor_flow"
    todo = [b for b in fb if "__g" not in b["id"]]
    tries = {}
    t0, made = time.time(), 0
    try:
        halt = lambda: stop() or (st.get("standin_stop") is not None and st["standin_stop"].is_set())
        while todo and not halt():
            nxt = []
            for b in todo:
                if halt(): return
                bid = b["id"]
                if (fdir / f"{bid}.jpg").is_file() or standin_of(job, bid): continue   # Flow delivered, or already drawn
                if tries.get(bid, 0) >= 2: continue
                try:
                    out = stage_rung.render(cfg, b["prompt"], b.get("narration") or "", wd / f"{bid}.mp4", W, H, duration=12.0,
                                            log=lambda m: None, slot=f"standin_{bid}", work=wd / f"{bid}_work")
                    if out and Path(out).is_file(): made += 1; continue
                    tries[bid] = tries.get(bid, 0) + 1
                except Exception as e:
                    if str(e) == "cancelled": return
                    if type(e).__name__ != "GpuBusy": tries[bid] = tries.get(bid, 0) + 1
                nxt.append(b)
            todo = [b for b in nxt if tries.get(b["id"], 0) < 2]
            if todo:
                if st["flow_done"].is_set() and all((fdir / f"{b['id']}.jpg").is_file() for b in todo): break
                time.sleep(10)   # the GPU was busy: try the rest again shortly
    finally:
        gpu_lock.set_yield(None)
        st["standin_done"].set()
        log(f"  conveyor pool: {made} STAGE stand-in(s) drawn for the Flow shots in {(time.time() - t0) / 60:.1f} min")


def standins_cover(job, st):
    """True when every Flow shot is delivered or has a stand-in: nothing left to wait for."""
    ids = [b for b in (st or {}).get("flow_ids", set()) if "__g" not in b]
    fdir = Path(job) / "build" / "conveyor_flow"
    return bool(ids) and all((fdir / f"{b}.jpg").is_file() or standin_of(job, b) for b in ids)


def _use_standin(c, why):
    """A Flow shot that didn't come back -> its pre-drawn STAGE stand-in, else a STAGE scene drawn now (not the web makers)."""
    p = standin_of(c["job"], c["bid"])
    if p:
        ok, why2 = check(c["cfg"], _mid_frame(p, c["tmp"] / "standin.jpg"), c["vo"], c["shot"], c["deadline"], False, c["log"],
                         meta=c.setdefault("meta", {}), avoid=_avoid(c))
        if ok:
            _, how = adapt_clip(p, c["secs"], c["out"], c["log"])
            return c["out"], f"STAGE stand-in ({why}): {how}"
        why = f"{why}; stand-in rejected: {why2}"
    if c.get("stage_tried"): return None, why
    c["stage_tried"] = True
    out, why3 = _r_stage(c, force=True)
    return (out, f"{why3} ({why})") if out else (None, f"{why}; STAGE now: {why3}")


def _r_flow(c):
    st = _state_of(c["job"])
    if not (c["job"] / "build" / "conveyor_flow" / f"{c['bid']}.jpg").is_file() and not (st and c["bid"] in st.get("flow_ids", set())):
        return None, "not in this video's Flow batch"
    pic = _flow_pic(c, c["bid"])
    if not pic:
        # owner 2026-12-16: a missed Flow shot is no longer a STAGE stand-in - Flow runs in the background and the ladder goes on
        if c["cfg"].get("flow_standins", False): return _use_standin(c, "Flow didn't deliver")
        return None, "Flow hasn't delivered this shot (background only; never waited for)"
    from . import flow_batch
    clip = flow_batch.clip_for(pic)
    if clip:
        ok, why = check(c["cfg"], _mid_frame(clip, c["tmp"] / "veo.jpg"), c["vo"], c["shot"], c["deadline"], True, c["log"], meta=c.setdefault("meta", {}), avoid=_avoid(c))
        if ok:
            _, how = adapt_clip(clip, c["secs"], c["out"], c["log"])
            c["ai"] = True
            return c["out"], f"Flow Veo clip: {how}"
    ok, why = check(c["cfg"], pic, c["vo"], c["shot"], c["deadline"], True, c["log"], meta=c.setdefault("meta", {}), avoid=_avoid(c))
    if not ok: return _use_standin(c, f"Flow picture rejected: {why}")
    out, ast_why = _run_animated_still(c, pic, "flow", late=False)
    if out:
        c["as_animated"] = True
        return out, ast_why
    c["ai"] = True
    out2, how = move_picture(c, pic, "Flow picture")
    if out2:
        return out2, f"{how} (animated still failed: {ast_why})"
    if c["cfg"].get("flow_standins", False):
        return _use_standin(c, f"Flow animated still failed: {ast_why}")
    return None, f"Flow picture: animated still failed ({ast_why})"


def _r_gallery(c):
    g = (c["pool"] or {}).get("gallery") or []
    if not g: return None, "not a gallery beat"
    from . import scene_lib
    pics = []   # (picture, the prompt it was made from)
    main = c["job"] / "build" / "conveyor_flow" / f"{c['bid']}.jpg"
    if main.is_file(): pics.append((main, c["shot"]))
    for k in range(len(g)):
        p = _flow_pic(c, f"{c['bid']}__g{k}")
        if p: pics.append((p, g[k]))
    good = []
    for p, want in pics:   # each picture against its OWN prompt, as strictly as any picture rung
        if time.time() > c["deadline"] - 40: break
        ok, why = check(c["cfg"], p, c["vo"], want, c["deadline"] - 30, True, c["log"], meta=c.setdefault("meta", {}), avoid=_avoid(c))
        if ok: good.append(p)
        else: c["log"](f"    gallery picture {p.name} rejected: {why}")
    t = scene_lib.pick(c["vo"], len(good), c["idx"], c.get("prev_tpl"))
    if not t: return None, f"only {len(good)} gallery picture(s) passed (3+ needed)"
    out, why = scene_lib.render(t, good, c["secs"], W, H, c["out"], c["log"], seed=c["idx"],
                                timeout=max(20, c["deadline"] - time.time()), cfg=c["cfg"])
    if not out: return None, f"scene library: {why}"
    c["tpl"] = t; c["ai"] = True
    return c["out"], f"scene library: {why}"


_STYLE_WORDS = re.compile(r"\b(shot on|\d+ ?mm|lens|cinematic|photorealistic|shallow depth of field|depth of field|bokeh|"
                          r"wide (?:framing|shot|angle)|close-up|medium shot|tracking shot|aerial|low angle|high angle|"
                          r"golden hour|tungsten|daylight|lighting|lit|mood|moody|documentary[- ]style|style|16:9|"
                          r"no text|no logos|film grain|color grade|colour grade)\b", re.I)


def fit_shot(c):
    """Spec 12-19 item 4: real footage is judged on its SUBJECT - the planner's subject / first search, else the shot with its
    cinematic wording (lens, light, angle, mood) removed - so a right-subject clip is never rejected for its styling."""
    row = c.get("pool") or {}
    subj = str(row.get("subject") or "").strip()
    qs = queries_of(row, "")
    lead = subj or (qs[0] if qs else "")
    first = re.split(r"(?<=[.;])\s", str(c.get("shot") or ""))[0]
    plain = " ".join(_STYLE_WORDS.sub(" ", first).replace(",", " ").split())[:200]
    return f"{lead}: {plain}" if lead and plain else (lead or plain or str(c.get("shot") or "")[:200])


def _koda_decides(c, why):
    """Spec 12-19 item 4: Koda is the final judge. A real clip our local check found good-enough-but-not-exact (the right kind
    of subject, fit 2 of 3, or subject_shown missing with fit 2+) goes on to Koda's video QC instead of being dropped here -
    only while that QC is alive (otherwise our check stands). Faces / stand-ins / quality / contradictions never pass."""
    try:
        from . import video_qc
        if not video_qc.enforce_on(c["cfg"]) or video_qc.job_disabled(c["job"]): return False
    except Exception:
        return False
    if reject_class(why) != "subject" or "contradicts" in str(why): return False
    sc = (c.get("meta") or {}).get("score")
    return isinstance(sc, int) and sc >= 2


def reject_class(why):
    """Spec 12-19 item 8: one fit/QC/rung rejection -> licence | faces | stand_in | subject | provenance | quality | other."""
    w = str(why or "").lower().split("(")[0]   # the reason, not the vision model's description in brackets
    if "qc absent" in w or "qc unavailable" in w: return "qc_absent"
    if "off at planning" in w or "stock off for this job" in w or "unavailable" in w or "service absent" in w: return "unavailable"
    if any(x in w for x in ("not a gallery beat", "not in this video's flow batch", "landed a still", "hasn't delivered",
                            "no koda clip delivered", "skipped:", "already fired", "no landed still")): return "not_applicable"
    if "primary-source" in w or "third-party budget" in w: return "licence"   # the legal gate on another creator's footage
    if "licen" in w: return "licence"
    if "provenance" in w: return "provenance"
    if "stand-in" in w or "stand in" in w or "look-alike" in w or "lookalike" in w or "stranger" in w: return "stand_in"
    if "face" in w or "people" in w or "person" in w or "portrait" in w: return "faces"
    if any(x in w for x in ("fit ", "subject", "does not clearly show", "wrong", "contradicts", "none of", "rejected")): return "subject"
    if any(x in w for x in ("broken", "watermark", "mostly text", "collage", "black", "still", "frame edge", "words touch")): return "quality"
    return "other"


_STOP = set("this that with from into over under about their there they them what when where which while have has been were "
             "will would could should very more most some such than then also just like only even each other after before".split())


def query_drifted(query, vo):
    """A stock search term that shares no content word with the narration line (the planner / search rewrote the beat)."""
    q = {w for w in re.findall(r"[a-z]{4,}", str(query or "").lower()) if w not in _STOP}
    if not q: return False
    said = set(re.findall(r"[a-z]{4,}", str(vo or "").lower()))
    stem = lambda w: w[:5]
    return not ({stem(w) for w in q} & {stem(w) for w in said})


def _stock_try(c, cands, strict, label):
    from . import footage
    d = _dir(c["job"], "stock")
    for cand in cands[:3]:
        if time.time() > c["deadline"] - 25: return None, f"{label}: out of time"
        try:
            footage.sheet(cand, d)
            frame = d / f"{cand['id']}_f1.jpg"
            if not frame.is_file(): frame = d / f"{cand['id']}.jpg"
        except Exception as e:
            c["log"](f"    {label} {cand.get('id')}: preview failed ({str(e)[:60]})"); continue
        ok, why = check(c["cfg"], frame, c["vo"], fit_shot(c), c["deadline"] - 20, strict, c["log"], **(_real_media(c) if strict else {"meta": c.setdefault("meta", {}), "avoid": _avoid(c)}))
        if not ok and strict and _koda_decides(c, why):
            c["log"](f"    {label} {cand.get('src', '')} {cand.get('id')}: borderline ({why[:80]}); kept for Koda's QC - Koda is the final judge")
            c["borderline"] = True; ok = True
        if not ok: c.setdefault("rejects", []).append(reject_class(why))
        if not ok:
            c["log"](f"    {label} {cand.get('src', '')} {cand.get('id')}: {why}"); continue
        if c["cfg"].get("query_drift_check", True) and query_drifted(cand.get("query"), c["vo"]):
            # Tariq 2026-12-20 (s2_7: storyboards asked, "smartphone notification" searched and fired): the search drifted away
            # from the line - the clip must still show something the NARRATION says, else it is not shoehorned in
            ok2, why2 = check(c["cfg"], frame, c["vo"], c["vo"], c["deadline"] - 20, False, c["log"], need=1, meta={})
            if not ok2:
                c.setdefault("rejects", []).append("subject")
                c["log"](f"    {label} {cand.get('src', '')} {cand.get('id')}: query drift ('{cand.get('query')}' vs the line) and "
                         f"the clip shows nothing the narration says ({why2[:80]})"); continue
        try:
            src = footage.fetch(cand, d / f"{cand['id']}.mp4", max(4.0, c["secs"] + 0.5))
        except Exception as e:
            c["log"](f"    {label} {cand.get('id')}: download failed ({str(e)[:60]})"); continue
        still = still_clip(c["cfg"], src)
        if still:
            c["log"](f"    {label} {cand.get('src', '')} {cand.get('id')}: {still}"); continue
        _, how = adapt_clip(src, c["secs"], c["out"], c["log"])
        c["clip"] = cand
        c["prov"] = {"provider": cand.get("src") or "stock", "id": cand.get("id"), "page": cand.get("page") or "", "media_url": cand.get("file") or "",
                     "author": cand.get("author") or "", "licence": STOCK_LICENCE.get(cand.get("src"), cand.get("licence") or cand.get("license") or "unknown"), "query": cand.get("query") or ""}
        return c["out"], f"{label} {cand.get('src', '')} {cand.get('id')}: {how}"
    return None, f"{label}: none of {min(3, len(cands))} candidate(s) passed"


def _r_stock(c):
    # Grok Bot review 2026-12-16 (owner: stock comes from Koda): Koda's delivered clip first, then keyword stock - the made chain
    # has no separate koda rung any more; a beat whose chain already tried Koda (specific) does not ask twice
    if not c.get("koda_tried"):
        out, why = _r_koda(c)
        if out:
            c["via_koda"] = True   # Tariq 2026-12-21: Koda's clip is labelled Koda's (stock_exchange), not keyword stock
            return out, why
        c.setdefault("meta", {}).setdefault("sub", []).append(f"koda: {str(why)[:80]}")
        if "rejected" in str(why): c["log"](f"    {why}")   # Grok 12-16: a judged Muse/Koda clip shows in the log, not only in meta
    if not (c["cfg"].get("own_stock_search", False) or (c["cfg"].get("own_stock_specific", True) and look_of(c.get("pool")) == "specific")):
        # Tariq 2026-12-21: all stock comes from Koda; owner 2026-12-26: specific beats (people, events, history) also search ours
        return None, ("Koda's clip is not here yet (stock comes from Koda only)" if c.get("koda_tried") else "no Koda clip")
    k = str(c["job"]); n = int(c["cfg"].get("stock_breaker_misses", 12) or 0)
    if n and _STOCK_MISSES.get(k, 0) >= n:
        return None, f"stock off for this job ({_STOCK_MISSES[k]} misses in a row, no hit)"
    cands = (_read(_dir(c["job"]) / "stock_cands.json", {}) or {}).get(c["bid"])
    if cands is None:   # not searched in the pool (a source beat, or the pool was late): the APIs answer in seconds
        cands = wide_search(queries_of(c["pool"], c["shot"]), c["vo"], c["log"])
    out, why = _stock_try(c, cands, True, "stock") if cands else (None, "no stock candidates")
    if out: _STOCK_MISSES[k] = 0   # a hit resets the count: a source that dies later in the job still trips it (Grok 12-16)
    elif cands:
        pass   # spec 12-19: candidates came back but none fit - the stock source works; only EMPTY answers trip the breaker
               # (job 20261219_131139: six fit rejections switched stock off for 34 beats)
    else:
        _STOCK_MISSES[k] = _STOCK_MISSES.get(k, 0) + 1
        if n and _STOCK_MISSES[k] == n:   # Grok 12-16: loudly, so a broken stock source shows instead of hiding
            c["log"](f"  STOCK BREAKER: {n} stock misses in a row and no hit this job - stock is off for the rest of it "
                     "(check the stock APIs and the fit scores above if this was not expected)")
    return out, why


_STOCK_MISSES = {}   # job -> stock misses in a row (Grok 12-16 safety net)

STOCK_LICENCE = {"Pexels": "Pexels License", "Pixabay": "Pixabay Content License"}
_PROV_LOCK = __import__("threading").Lock()


def provenance_of(c, rung, why):
    """Phase B (2026-12-19): the exact provider of a locked beat - who made or supplied it, where from, under what licence."""
    p = dict(c.get("prov") or {})
    if not p:
        p = {"provider": rung, "licence": "generated" if c.get("ai") else "own/source", "detail": str(why)[:200]}
        if c.get("ai") and c.get("shot"): p["prompt"] = str(c["shot"])[:300]
    if c.get("animated_still_source"): p["animated_still_from"] = c["animated_still_source"]
    p["rung"] = rung
    return p


def _trace_provenance(job, bid, prov, log=lambda *_: None):
    """build/provenance_trace.json[bid] = provenance (latest lock wins). Never raises."""
    try:
        import json as _j
        f = Path(job) / "build" / "provenance_trace.json"
        with _PROV_LOCK:
            d = _j.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
            d[bid] = dict(prov, t=time.strftime("%Y-%m-%d %H:%M:%S"))
            f.parent.mkdir(parents=True, exist_ok=True); f.write_text(_j.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
        if str(prov.get("licence", "")).lower() in ("unknown", ""): log(f"  {bid}: provenance - licence unknown ({prov.get('provider')})")
    except Exception as e:
        log(f"  {bid}: provenance not written ({str(e)[:80]})")


def _r_stockfinder(c):
    """owner 2026-12-30: Stock Finder (licensed open media) for a beat stock left empty. Its clip is unreviewed, so it gets the
    same frame check as real stock; its licence and creator stay with the beat and show on screen."""
    from . import stockfinder
    row = c.get("pool") or {}
    prompt = stockfinder.phrase_for(c["job"], c.get("kind") or "long", c["bid"], row.get("subject"), c["shot"], c["vo"],
                                    queries_of(row, c["shot"]))
    src, asset = stockfinder.find(c["cfg"], c["job"], c["bid"], prompt, _dir(c["job"], "stockfinder"), c["log"])
    if not src: return None, asset
    frame = _dir(c["job"], "stockfinder") / f"{c['bid']}_f1.jpg"
    try:
        media.ff("-ss", max(0.0, min(2.0, (media.dur(src) or 2.0) / 2)), "-i", src, "-frames:v", 1, frame, timeout=60)
    except Exception as e:
        return None, f"Stock Finder clip has no readable frame ({str(e)[:80]})"
    ok, why = check(c["cfg"], frame, c["vo"], fit_shot(c), c["deadline"] - 20, True, c["log"], **_real_media(c))
    if not ok: return None, f"Stock Finder clip rejected: {why}"
    still = still_clip(c["cfg"], src)
    if still: return None, f"Stock Finder clip: {still}"
    _, how = adapt_clip(src, c["secs"], c["out"], c["log"])
    c["credit"] = stockfinder.credit(asset); c["short_credit"] = c["credit"]
    c["prov"] = {"provider": "stockfinder", "page": asset.get("source_url") or "", "author": asset.get("creator") or "",
                 "licence": asset.get("license_label") or asset.get("license") or "unknown", "query": prompt,
                 "licence_status": asset.get("license_status") or ""}
    stockfinder.note_used(c["job"], c["bid"])
    return c["out"], f"Stock Finder clip ({asset.get('license_label') or '?'}; {str(asset.get('title') or '')[:60]}): {how}"


def _r_cloud(c):
    from . import cloudgen
    pic = c["tmp"] / "cloud.jpg"
    r = cloudgen.generate(c["cfg"], c["shot"], pic, "16:9", c["log"], tag=f"{c['bid']} cloud", job=c["job"])
    if not r.get("ok") or not pic.is_file(): return None, f"no cloud still ({str(r.get('why'))[:100]})"
    ok, why = check(c["cfg"], pic, c["vo"], c["shot"], c["deadline"], True, c["log"], meta=c.setdefault("meta", {}), avoid=_avoid(c))
    if not ok: return None, f"cloud still rejected: {why}"
    keep = _dir(c["job"], "pictures") / f"{c['bid']}_cloud.jpg"; keep.write_bytes(pic.read_bytes())
    c["ai"] = True
    c["prov"] = {"provider": f"cloudflare:{r.get('provider') or '?'}", "licence": "generated", "prompt": c["shot"][:300]}
    return move_picture(c, keep, f"Cloudflare still ({r.get('provider')})")


def _r_stock_similar(c):
    """owner 2026-12-12: "If Koda fails to find the exact match, search for a similar clip on Pexels/Pixabay and use FFmpeg ... to
    crop or adapt it to fit the beat. Do not get stuck waiting for a perfect match." Keyword APIs only (seconds), a related clip
    is enough."""
    q = (c["pool"] or {}).get("similar") or " ".join(c["shot"].split()[:2])
    cands = api_search(q, c["vo"], c["log"], k=3)
    if not cands: return None, f"no similar stock for '{q}'"
    return _stock_try(c, cands, False, f"similar stock '{q}'")


def _avoid(c):
    return str((c.get("pool") or {}).get("avoid") or "")


def _real_media(c):
    """The check for real footage (Koda, stock): a specific beat's clip must clearly show its subject; a made beat's stock is a
    last resort and must show what the line itself is about (fit 3) - keyword B-roll is what read as random (2026-12-13)."""
    row = c.get("pool") or {}
    if look_of(row) == "specific": return {"subject": row.get("subject") or "", "meta": c.setdefault("meta", {}), "avoid": _avoid(c)}
    # Grok spec 12-16 ("speed over polish", replaces need=3): 2 of 3 = right subject, fits the line, nothing contradicting it
    return {"need": int(c["cfg"].get("made_real_media_need", 2)), "meta": c.setdefault("meta", {}), "avoid": _avoid(c)}


MAKERS_SKIP = ("wangp", "local_i2v_own_frame", "marble", "video", "physics_react", "blender")   # Meta back in (owner 2026-12-16)


def _r_makers_late(c):
    """The slow makers, after STAGE and code-drawn: the same walk with MAKERS_LATE_ORDER; a still it lands is moved at once."""
    late = dict(c, cfg=dict(c["cfg"], conveyor_makers_order=list(c["cfg"].get("conveyor_makers_late_order") or MAKERS_LATE_ORDER)),
                late_makers=True)
    out, why = _r_makers(late)
    c.update({k: v for k, v in late.items() if k in ("ai", "skip_revisit", "meta")})
    if out is None and "animated_still takes it" in str(why):
        return _r_animated_still_late(c)
    return out, why


def _r_makers(c):
    """The shared picture ladder (rungs.picture_walk: Grok, Bing / ChatGPT image chains, Unreal, Cloudflare, a static picture ...),
    each maker isolated and locked out when it fails repeatedly; its clip is checked like any other."""
    from . import rungs
    skip = tuple(c["cfg"].get("conveyor_makers_skip") or MAKERS_SKIP)
    trail = c.setdefault("meta", {}).setdefault("sub", [])
    from . import imagebot_rung
    ready = None if c.get("late_makers") else imagebot_rung.ready_clip(c["job"], c["bid"], c["cfg"], c["log"])   # background pass / webhook batch (imagebot_rung.clip_pass); never waited for
    if ready:
        ok, why0 = check(c["cfg"], _mid_frame(ready, c["tmp"] / "imagebot_clip.jpg"), c["vo"], c["shot"], c["deadline"], True, c["log"],
                         meta=c.setdefault("meta", {}), avoid=_avoid(c))
        trail.append(f"imagebot clip {'ok' if ok else 'rejected'}")
        if ok:
            _, how = adapt_clip(ready, c["secs"], c["out"], c["log"])
            c["ai"] = True
            from . import imagebot_hook
            imagebot_hook.note_used(c["job"], "clips", c["bid"])
            return c["out"], f"ImageBot clip: {how}"
        c["log"](f"  {c['bid']}: the ImageBot clip was rejected ({str(why0)[:100]}); the makers walk on")
    info = {}
    order = tuple(c["cfg"].get("conveyor_makers_order") or MAKERS_ORDER)
    # 12-26: each makers rung tries ONLY its own list (fast now, slow in makers_late after STAGE / code-drawn), never "the rest"
    skip = tuple(skip) + tuple(n for n in rungs.PICTURE_RUNGS if n not in order and n not in skip)
    clip, name, why = rungs.picture_walk(c["cfg"], c["shot"], c["tmp"] / "makers", c["job"], W, H, c["secs"], c["log"], skip=skip,
                                         key=f"conv_{c['bid']}", trail=trail, order=order,
                                         extra={"koda_image": lambda ctx: _koda_image(c, ctx)}, info=info)
    if not clip: return None, f"no maker gave a picture ({str(why)[:160]})"
    ok, why2 = check(c["cfg"], _mid_frame(clip, c["tmp"] / "maker.jpg"), c["vo"], c["shot"], c["deadline"], True, c["log"],
                     meta=c.setdefault("meta", {}), avoid=_avoid(c))
    still = info.get("still")
    if still and Path(still).is_file():
        ok2, why3 = check(c["cfg"], Path(still), c["vo"], c["shot"], c["deadline"], True, c["log"],
                          meta=c.setdefault("meta", {}), avoid=_avoid(c))
        if not ok2:
            return None, f"{name} still rejected: {why3}"
        c["ai"] = True
        c["skip_revisit"] = True
        try:
            (Path(c["tmp"]) / "maker_name.txt").write_text(str(name or ""), encoding="utf-8")   # 12-29: credit names the maker
            (Path(c["tmp"]) / "landed_still.txt").write_text(str(still), encoding="utf-8")   # 12-31: the exact file, never a guess
        except OSError: pass
        return None, f"makers landed a still ({name}); animated_still takes it"
    if not ok: return None, f"{name} picture rejected: {why2}"
    c["ai"] = True
    _, how = adapt_clip(clip, c["secs"], c["out"], c["log"])
    return c["out"], f"{name}: {how}"


def _koda_image(c, ctx):
    """Koda's generated still for this beat (asked at planning time, stock_exchange._gen_entry), if it is already here.
    Never waits. -> (clip, still, why) like the shared rungs."""
    from . import stock_exchange
    got = stock_exchange.ready_generated(c["cfg"], c["job"], "long", c["bid"], c["log"])
    if not got: return None, None, "Koda's generated picture is not here (asked at planning; never waited for)"
    pic = Path(got[0])
    out = c["tmp"] / "koda_image.mp4"
    render_still(pic, c["secs"], out, c["idx"], c.get("prev_move"))
    return out, pic, "Koda's generated picture"


def _r_stage(c, force=False):
    """The STAGE atlas scene (drawn, .js): the last picture before the card."""
    if c.get("stage_tried") and not force: return None, "STAGE already tried right after Flow"
    c["stage_tried"] = True
    from . import stage_rung
    out = stage_rung.render(c["cfg"], c["shot"], c["vo"], c["tmp"] / "stage_raw.mp4", W, H, duration=min(12.0, c["secs"]), log=c["log"],
                            slot=c["bid"], work=c["tmp"] / "stage")
    if not out or not Path(out).is_file(): return None, "no STAGE scene"
    ok, why = check(c["cfg"], _mid_frame(out, c["tmp"] / "stage.jpg"), c["vo"], c["shot"], c["deadline"], False, c["log"],
                    meta=c.setdefault("meta", {}), avoid=_avoid(c))
    if not ok: return None, f"STAGE scene rejected: {why}"
    _, how = adapt_clip(out, c["secs"], c["out"], c["log"])
    return c["out"], f"STAGE atlas scene: {how}"


def _animated_still_key(pic):
    return str(Path(pic).resolve())


def _person_photo(c):
    """owner 12-29 (s0_1): the Asset Bible's openly licensed photo of a real person this beat's shot names. -> (path, entity)"""
    try:
        from . import asset_bible
        shot = str(c.get("shot") or "")
        for e in (asset_bible.load(c["job"]) or {}).get("entities") or []:
            if e.get("kind") != "character" or e.get("real") != "photo" or not e.get("file"): continue
            name = str(e.get("name") or "").strip()
            if name and re.search(r"(?<![\w])" + re.escape(name) + r"(?![\w])", shot, re.I):
                p = Path(c["job"]) / e["file"]
                if p.is_file(): return p, e
    except Exception:
        pass
    return None


# owner 2026-12-31 ("knock on different rungs and if the door is open make them in parallel"): beats are walked
# conveyor_workers at a time; each rung ("door") serves DOORS[rung] beats at once (default 1: one signed-in browser, one
# ImageBot / Cloudflare walk, one code-drawn render), so the parallel beats spread over different doors.
DOORS = {"source": 2, "stock": 2, "koda": 4, "flow": 4, "animated_still": 2, "animated_still_late": 2, "stage": 2, "gallery": 2,
         "card": 4}
_DOOR_SEMS = {}; _DOOR_LOCK = threading.Lock()


def _door(cfg, rung):
    n = max(1, int(dict(DOORS, **((cfg or {}).get("conveyor_doors") or {})).get(rung, 1)))
    with _DOOR_LOCK:
        sem = _DOOR_SEMS.get(rung)
        if sem is None or sem[0] != n:
            sem = _DOOR_SEMS[rung] = (n, threading.BoundedSemaphore(n))
    return sem[1]


_LAST_MOTION = {}   # job -> the move the last animated still used


def _run_animated_still(c, pic, source, *, late=False, check=True):
    from . import animated_still as ast
    key = _animated_still_key(pic)
    if late and c.get("animated_still_tried_image") == key:
        return None, "animated still already tried this picture"
    c["animated_still_tried_image"] = key
    ok, why = (globals()["check"](c["cfg"], pic, c["vo"], c["shot"], c["deadline"], True, c["log"], meta=c.setdefault("meta", {}),
                                  avoid=_avoid(c)) if check else (True, "a licensed photo of the person the shot names"))
    if not ok:
        return None, f"landed still rejected: {why}"
    motion = ast.pick_motion(f"{c['shot']} {c['vo']}", seed=c["bid"], avoid=_LAST_MOTION.get(str(c["job"])))
    _LAST_MOTION[str(c["job"])] = motion   # 12-31: the next beat gets a different move
    try:
        ast.render(pic, c["secs"], c["out"], motion)
    except Exception as e:
        return None, f"animated still render failed ({' '.join(str(e).split())[:120]})"
    if not media.ok(c["out"], 0.5):
        return None, "animated still render produced no clip"
    try:   # Phase B: length = slot, 1280x720, visible motion, not black - recorded in the trace either way
        vok, vinfo = ast.verify(c["out"], c["secs"])
    except Exception as e:
        vok, vinfo = True, {"why": f"verify skipped ({str(e)[:80]})"}
    c.setdefault("meta", {})["animated_still_verify"] = vinfo
    if not vok:
        return None, f"animated still failed verification: {vinfo.get('why')}"
    c["ai"] = source not in ("stock", "photo")
    c["animated_still_source"] = source
    c["animated_still_prompt"] = c["shot"]
    label = "stock still" if source == "stock" else source
    return c["out"], f"animated still ({motion}) from {label} [{Path(pic).name}]"   # 12-31: the file it moved, for the breadcrumbs


def _r_animated_still(c):
    """Eased zoompan on one landed still — never generates a picture."""
    from . import animated_still as ast, imagebot_rung
    if imagebot_rung.batch_clip(c["cfg"], c["job"], c["bid"]) or imagebot_rung.ready_clip(c["job"], c["bid"]):
        return None, "ImageBot clip is here; the makers rung takes it (a moving clip beats a still)"
    ph = _person_photo(c)   # a real person's licensed photo beats any AI picture of them
    if ph:
        out, why = _run_animated_still(c, ph[0], "photo", late=False, check=False)
        if out:
            c["credit"] = ph[1].get("credit") or ""; c["short_credit"] = ph[1].get("tag") or ""; c["ai"] = False
            return out, f"{why} (licensed photo of {ph[1]['name']})"
    pic, source = ast.find_landed_image(c["job"], c["bid"], c["cfg"], c["log"])
    if not pic:
        return None, "no landed still on disk for this beat"
    return _run_animated_still(c, pic, source, late=False)


def _r_animated_still_late(c):
    """Second chance after picture makers land a still (same render path as animated_still)."""
    from . import animated_still as ast
    pic, source = ast.find_landed_image(c["job"], c["bid"], c["cfg"], c["log"])
    if not pic:
        return None, "no landed still on disk for this beat"
    return _run_animated_still(c, pic, source, late=True)


def _r_stylized(c):
    """The court-artist / stylized fallback (stylized.py): the same shot as a woodcut, courtroom sketch or editorial illustration,
    checked for its subject only (it need not look like a photograph), then a rigid camera move. Carries the GENERATED tag."""
    from . import stylized
    pic = _dir(c["job"], "pictures") / f"{c['bid']}_stylized.jpg"
    img, style, why = stylized.make(c["cfg"], c["shot"], c["vo"], pic, f"conv_{c['bid']}_sty", c["log"])
    if not img: return None, why
    ok, why2 = check(c["cfg"], img, c["vo"], c["shot"], c["deadline"], False, c["log"], meta=c.setdefault("meta", {}), avoid=_avoid(c))
    if not ok: return None, f"stylized ({style}) picture rejected: {why2}"
    c["ai"] = True
    move = render_still(img, c["secs"], c["out"], c["idx"], c.get("prev_move"))
    c["move"] = move
    return c["out"], f"stylized {style} picture ({why}), {move} camera move"


def _r_recon(c):
    """Tariq 2026-12-20: Koda's behind-the-curtain AI RECONSTRUCTION of the event (asked at planning, whole arc)."""
    if (c.get("planned") or {}).get("use") != "reconstruct": return None, "n/a: not a reconstruction beat"
    from . import stock_exchange
    got = stock_exchange.ready_recon(c["cfg"], c["job"], "long", c["bid"], c["log"])
    if not got: return None, "Koda's reconstruction is not here (yet)"
    src, res = got
    if str(res.get("verdict") or "").strip().upper() == "REJECT": return None, f"Koda rejected her reconstruction: {str(res.get('reason') or '')[:100]}"
    still = still_clip(c["cfg"], src)
    if still: return None, f"reconstruction rejected: {still}"
    _, how = adapt_clip(src, c["secs"], c["out"], c["log"])
    c["ai"] = True; c["onscreen_label"] = "AI RECONSTRUCTION"
    c["prov"] = {"provider": "koda:reconstruction" + (f":{res.get('source')}" if res.get("source") else ""), "licence": "generated",
                 "prompt": str((c.get("planned") or {}).get("prompt") or c["shot"])[:400], "label": "AI RECONSTRUCTION",
                 "koda_verdict": str(res.get("verdict") or "none")}
    return c["out"], f"Koda reconstruction ({res.get('source') or 'behind the curtain'}): {how}"


def _r_custom_code(c):
    """Tariq 2026-12-22 (via Koda): a small code-drawn scene (Canvas 2D, about 20-40 lines) of the beat's own words and numbers.
    Up to two model attempts (the second told why the first was refused), cached by prompt hash, 30 s render cap; then the card. Labelled 'code-drawn' on screen."""
    from . import custom_code
    raw = c["tmp"] / "custom_code_raw.mp4"
    out, why = custom_code.make(c["cfg"], c["shot"], c["vo"], raw, min(12.0, c["secs"]), c["log"], slot=c["bid"])
    if not out: return None, why
    # canary 3 (12-22): judged against the PHOTOGRAPHIC shot ("dolly down a server aisle") a good diagram of the line scored 0/3;
    # the scene is a flat diagram of what the line says - judge it as that (broken / mostly text / collage still refuse it)
    intent = "a flat, code-drawn diagram (simple shapes, a chart or labels) of this line's point"
    ok, why2 = check(c["cfg"], _mid_frame(out, c["tmp"] / "custom_code.jpg"), c["vo"], intent, c["deadline"], False, c["log"],
                     meta=c.setdefault("meta", {}))
    if not ok and int(c["cfg"].get("custom_code_attempts", 2)) > 1:
        # 2026-12-25: the picture check refused the drawn scene (a collage, mostly text): one more attempt WITH that reason
        c["log"](f"    custom_code: picture rejected ({str(why2)[:80]}); asking once more with the reason")
        out = custom_code.make(dict(c["cfg"], custom_code_attempts=1), c["shot"], c["vo"], raw, min(12.0, c["secs"]), c["log"],
                               slot=c["bid"], hint=f"the picture check rejected the drawn scene: {why2}. Draw ONE clear diagram that fills the frame, not a collage of labels")[0]
        if out:
            ok, why2 = check(c["cfg"], _mid_frame(out, c["tmp"] / "custom_code2.jpg"), c["vo"], intent, c["deadline"], False, c["log"],
                             meta=c.setdefault("meta", {}))
    if not ok or not out: return None, f"code-drawn scene rejected: {why2}"
    _, how = adapt_clip(out, c["secs"], c["out"], c["log"])
    c["ai"] = True; c["onscreen_label"] = "code-drawn"
    c["prov"] = {"provider": "custom_code", "licence": "generated", "prompt": str(c["shot"])[:400], "label": "code-drawn"}
    return c["out"], f"{why}: {how}"


RUNGS = {"source": _r_source, "koda": _r_koda, "stockfinder": _r_stockfinder, "recon": _r_recon, "gallery": _r_gallery, "flow": _r_flow, "stock": _r_stock, "cloud": _r_cloud,
         "stock_similar": _r_stock_similar, "makers": _r_makers, "makers_late": _r_makers_late, "stage": _r_stage, "stylized": _r_stylized,
         "animated_still": _r_animated_still, "animated_still_late": _r_animated_still_late, "custom_code": _r_custom_code}
NAMES.update(NAMES_MORE)
NAMES["stockfinder"] = "Stock Finder clip (licensed open media)"
PROV.update({"stockfinder": "stockfinder", "makers": "picture_walk", "makers_late": "picture_walk", "stage": "stage_atlas", "stylized": "stylized", "custom_code": "custom_code"})
CAPS = {"makers": "conveyor_makers_secs", "stylized": "conveyor_stylized_secs", "stockfinder": "conveyor_stockfinder_secs"}   # rungs with their own cap (the shared ladder walks several makers)


# Dot's spec C4 breaker (2026-12-30): the walk had no per-job breaker - in job 20261229_013352 STAGE and makers_late timed out
# again and again (120-264 s each) while custom_code fired right after them. A rung that times out TB_STREAK times since its
# last success is off for the rest of the job (logged; never a pause). Rungs that must always be tried are exempt.
TB_STREAK = 2
TB_EXEMPT = {"source", "koda", "stock", "stockfinder", "stock_similar", "animated_still", "animated_still_late", "card"}
_TB = {}; _TB_LOCK = threading.Lock()


def _tb(job):
    return _TB.setdefault(str(job), {"streak": {}, "off": {}})


def tb_off(job, rung):
    with _TB_LOCK: return _tb(job)["off"].get(rung)


def tb_record(job, rung, ok, why, log=print, streak=None):
    """-> the switch-off reason when this result switches the rung off for the job, else None."""
    if rung in TB_EXEMPT: return None
    n_off = TB_STREAK if streak is None else int(streak)
    with _TB_LOCK:
        st = _tb(job)
        if ok: st["streak"][rung] = 0; return None
        if not re.search(r"timed out after \d+ ?s", str(why or "")): return None
        st["streak"][rung] = st["streak"].get(rung, 0) + 1
        if st["streak"][rung] < n_off or rung in st["off"]: return None
        st["off"][rung] = f"{st['streak'][rung]} timeouts since its last success"
    log(f"  RUNG OFF (conveyor): {rung} -> {st['off'][rung]}; the next rungs take over for the rest of this job")
    return st["off"][rung]


def _timed(fn, c, cap, name="rung"):
    """Run one rung with a hard wall-clock cap. -> (result, why). 2026-12-14 (review VS-003): supervised by rung_guard.timed -
    a rung past its cap has its child processes (STAGE's node, ffmpeg, Blender) killed and its late result thrown away; the
    worker borrows the job's GPU hold and sees the beat's context (GPU-light mode, give-up list) only while it lives."""
    from . import rung_guard
    log = c.get("log") if isinstance(c, dict) and callable(c.get("log")) else print
    try:
        res, runaway = rung_guard.timed(lambda: fn(c), cap, name, log, "  conveyor ")
    except Exception as e:
        if str(e) == "cancelled": raise
        return None, f"error ({type(e).__name__}: {' '.join(str(e).split())[:120]})"
    if runaway: return None, f"timed out after {cap:.0f} s (its processes were stopped)"
    return res or (None, "nothing")


def _plant_beat_revisit(job, beat_id, rung, why):
    """Dec 18 ruling part 4: a conveyor rung that did not lock an accepted clip plants one revisit flag and the walk continues."""
    try:
        from . import revisit
        revisit.plant(job, beat_id=beat_id, stage="conveyor", rung=rung,
                      failure_class=revisit.classify_failure(str(why or "")), reason=str(why or "")[:240])
    except Exception:
        pass


# ------------------------------------------------------------------ another creator's footage: a short evidence snippet only
EVIDENCE = ("evidence", "reaction")
_SRC_AVAIL = {}


def _source_available(job):
    """(ok, why) of source_visuals.availability, once per job (the planning preflight logs it loudly)."""
    k = str(job)
    if k not in _SRC_AVAIL:
        try:
            from . import source_visuals
            _SRC_AVAIL[k] = source_visuals.availability(job)
        except Exception as e:
            _SRC_AVAIL[k] = (True, f"availability unknown ({str(e)[:80]})")
    return _SRC_AVAIL[k]


def legal_budget(cfg, job, total_secs):
    """owner 2026-12-07 legal rules (legal_gate.py): another creator's clip only as primary-source evidence - at most
    legal_clip_max s, picture-in-picture, muted, credited - and all of them under legal_third_party_share of the runtime.
    -> {"cap", "used", "clip_max"}, or None when exempt (the owner's own footage, or legal_sources off)."""
    from . import source_visuals
    if not cfg.get("legal_sources", True) or source_visuals.own(job): return None
    return {"cap": float(cfg.get("legal_third_party_share", 0.15)) * float(total_secs), "used": 0.0,
            "clip_max": float(cfg.get("legal_clip_max", 4.0))}


def portal_snippet(src, secs, out, credit=""):
    """The evidence snippet as the legal gate frames it: the clip in the portal window over a blurred, darker copy of itself,
    the credit chip at the window's lower left, no sound. -> out"""
    from . import ffassembly as F
    bw, bh, l, t = F.portal_box(16 / 9)
    chip = F._chip_png(credit, Path(out).parent) if credit else None
    fc = (f"[0:v]split[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},gblur=sigma=30,eq=brightness=-0.18[bg];"
          f"[b]scale={bw}:{bh}:force_original_aspect_ratio=decrease,pad={bw}:{bh}:(ow-iw)/2:(oh-ih)/2:color=black[fg];"
          f"[bg][fg]overlay={l}:{t}[v0]")
    args = ["-i", src]
    if chip:
        args += ["-i", chip]; fc += f";[v0][1:v]overlay={l + 16}:{t + bh}-h-16[v1]"; last = "[v1]"
    else: last = "[v0]"
    fc += f";{last}fps={FPS},setsar=1,format=yuv420p[v]"
    media.ff(*args, "-t", f"{secs:.3f}", "-filter_complex", fc, "-map", "[v]", "-an", "-c:v", "libx264", "-preset", "veryfast",
             "-crf", "16", out, timeout=300)
    if not media.ok(out, 0.5): raise RuntimeError("evidence snippet render failed")
    return out


def join(a, b, out):
    lst = Path(out).with_suffix(".txt")
    lst.write_text(f"file '{Path(a).as_posix()}'\nfile '{Path(b).as_posix()}'\n", encoding="utf-8")
    media.ff("-f", "concat", "-safe", "0", "-i", lst, "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
             "-pix_fmt", "yuv420p", "-an", out, timeout=300)
    lst.unlink(missing_ok=True)
    return out


# ------------------------------------------------------------------ locking a beat
def _lock(c, rung, res, why):
    job, v, bid = c["job"], c["v"], c["bid"]
    if rung == "source":
        item = c["source_item"]
        rel = str(Path(item["path"]).relative_to(job)).replace("\\", "/")
        for k in ("g", "chart", "illustration", "picture", "layers"): v.pop(k, None)
        v.update(type="motion" if item["type"] == "video" else "still", stock=rel, stock_src="source", no_stock=True,
                 tag=item.get("tag", ""), credit=item.get("credit", ""), short_credit=item.get("short_credit", ""))
    elif rung == "card":
        for k in ("stock", "stock_src", "picture", "layers", "illustration", "tag", "credit", "short_credit"): v.pop(k, None)
        v["type"] = "motion"; rel = None
    else:
        final = _dir(job, "clips") / f"{bid}.mp4"
        Path(res).replace(final)
        rel = str(final.relative_to(job)).replace("\\", "/")
        for k in ("g", "illustration", "picture", "layers", "tag", "credit", "short_credit", "no_stock", "timestamp", "onscreen_label"): v.pop(k, None)
        v.update(type="motion", stock=rel, stock_src="conveyor")
        if c.get("clip"):
            from . import footage
            try: footage.apply_credit(v, c["clip"])
            except Exception: pass
        if c.get("credit"): v["credit"] = c["credit"]
        if c.get("short_credit"): v["short_credit"] = c["short_credit"]
        if c.get("ai") and c.get("named"): v["tag"] = "GENERATED · AI picture"
        # Tariq 2026-12-20: a factual-event reconstruction says so on screen; an AI picture of a named real person too (not
        # deceptive: it is an illustration, never passed off as real footage)
        if c.get("onscreen_label"): v["onscreen_label"] = c["onscreen_label"]
        elif c.get("ai") and c.get("named") and c["cfg"].get("label_ai_people", True): v["onscreen_label"] = "AI ILLUSTRATION"
        if c.get("snippet"):   # the credited evidence snippet at the head of this clip (licenses / description credit)
            v["credit"] = c["snippet"]["credit"]; v["short_credit"] = c["snippet"]["credit"]
            v["third_party_secs"] = round(c["snippet"]["secs"], 2)
    lock_rung = "animated_still" if rung in ("animated_still_late",) or (rung == "flow" and c.get("as_animated")) else rung
    v["director_rung"] = "conveyor"; v["conveyor_rung"] = lock_rung
    if lock_rung == "animated_still":
        v["media"] = "animated_still"
        if c.get("animated_still_source"):
            v["animated_still_source"] = c["animated_still_source"]
        if c.get("animated_still_prompt"):
            v["animated_still_prompt"] = c["animated_still_prompt"]
    try:
        from . import director
        director.provenance(job, "long", bid, (v.get("director") or {}).get("role") or "context", PROV.get(lock_rung, lock_rung),
                            [rel] if rel else [], c["log"], made=f"[conveyor {NAMES.get(lock_rung, lock_rung)}] {why}"[:900])
    except Exception: pass
    return rel


REAL_RUNGS = ("source", "koda", "stock", "stock_similar", "stock_exchange")


def koda_swap(cfg, job, plan, log=print, save=None):
    """owner 2027-01-01 postmortem (nickel job): the conveyor locked s1_0 with an animated still at 07:36, Koda's clip for it
    landed at 07:49, the walk ended at 07:50 and assembly ran at 08:29 - 14 of her clips sat on disk unused and had to be
    spliced after the drop. Right before assembly, a beat the conveyor locked with one of OUR made pictures takes her
    delivered clip instead (a real-footage lock is kept). -> beats swapped."""
    from . import stock_exchange
    job = Path(job); sf = _dir(job) / "state.json"; state = _read(sf, {}) or {}
    n = 0
    for _, v in beats(plan):
        bid = v["id"]; r = state.get(bid) or {}
        if not locked(job, v, state) or r.get("rung") in REAL_RUNGS or r.get("rung") == "card": continue
        secs = float(media_dur(job / v["stock"]) or 0)
        if secs < 1.0: continue
        tmp = _dir(job, "work", bid); out = tmp / "koda_late.mp4"
        c = {"cfg": cfg, "job": job, "bid": bid, "v": v, "log": log, "out": out, "secs": secs, "vo": ""}
        try:
            res, why = _r_koda(c)
        except Exception as e:
            log(f"  {bid}: late Koda clip could not be fitted ({type(e).__name__}: {str(e)[:80]}); our picture stays"); continue
        if not res: continue
        old = r.get("rung")
        _lock(c, "koda", res, why)
        r.update(rung="koda", why=f"late Koda clip before assembly (replaced {old}): {why}"[:300], replaced=old)
        state[bid] = r; n += 1
        log(f"  {bid}: Koda's clip landed after the walk - it replaces our {NAMES.get(old, old)} before assembly")
    if n:
        _write(sf, state)
        if save: save(plan)
        log(f"Conveyor: {n} beat(s) took Koda's late clips before assembly")
    return n


def media_dur(p):
    from . import media
    try: return media.dur(p)
    except Exception: return 0.0


def locked(job, v, state):
    r = state.get(v["id"]) or {}
    if not r.get("rung") or v.get("director_rung") != "conveyor": return False
    if r["rung"] == "card": return True
    return bool(v.get("stock")) and (Path(job) / v["stock"]).is_file()


def _ensure_animated_still(ch):
    """Insert animated_still before the first drawn rung, and animated_still_late after makers, when overrides omit them."""
    ch = list(ch)
    if "animated_still" not in ch:
        for name in ("gallery", "stage", "stylized"):
            if name in ch:
                ch.insert(ch.index(name), "animated_still")
                break
    if "animated_still_late" not in ch and "makers" in ch:
        at = ch.index("makers") + 1
        for name in ("stage", "stylized", "flow"):
            if name in ch and ch.index(name) >= at:
                at = ch.index(name)
                break
        ch.insert(at, "animated_still_late")
    return ch


def chain(cfg, pool_row):
    if cfg.get("conveyor_exact") and cfg.get("conveyor_rungs"):   # the timeout come-back: exactly these rungs, nothing inserted
        return [x for x in cfg["conveyor_rungs"] if x in RUNGS]
    ch = [x for x in (cfg.get("conveyor_rungs") or CHAINS[look_of(pool_row)]) if x in RUNGS]
    if not (pool_row or {}).get("gallery"): ch = [x for x in ch if x != "gallery"]
    row = pool_row or {}
    if "stylized" in ch and "stage" in ch and ch.index("stylized") > ch.index("stage"):
        from . import stylized
        if stylized.historical(row.get("shot"), row.get("vo"), row.get("subject")):   # a woodcut of 1850 before a 3D blueprint
            ch.remove("stylized"); ch.insert(ch.index("stage"), "stylized")
    return [x for x in _ensure_animated_still(ch) if x in RUNGS]


def _planned(job, bid):
    try:
        from . import media_plan
        return media_plan.use(job, "long", bid) or {}
    except Exception:
        return {}


def _walk_order(cfg, pool_row, job, bid, planned):
    """The beat's rungs. Tariq 2026-12-20: a reconstruction beat (media plan use=reconstruct) asks Koda's conjured clip first,
    then the AI makers / Flow, then the usual chain (stock as backup)."""
    ch = flow_ready_first(chain(cfg, pool_row), job, bid, cfg)
    if (planned or {}).get("use") != "reconstruct": return ch
    first = ["recon"] + [x for x in ("makers", "flow") if x in ch]
    return first + [x for x in ch if x not in first]


PEND_RUNGS = {"koda": "", "recon": "_recon"}
REAL_WHILE_PENDING = ("source", "stock", "gallery", "stock_similar")   # our own licence-free real footage may still land a parked beat


def _pend(cfg, job, bid, rung, now=None):
    """Tariq 2026-12-20 (pend and come back): -> seconds Koda has been working on this beat's request when it is still open
    and under the hard cap (koda_pend_hard_cap_min), else None (not pending, or past the cap)."""
    if not cfg.get("koda_pend_on", True) or (rung not in PEND_RUNGS and rung != "stock"): return None
    from . import stock_exchange
    # Tariq 2026-12-21: a follow-up media ask (Koda found no stock; stock_exchange.chase) is pended like any open Koda ask -
    # on the Koda rung, and on the made chain's stock rung (which tries Koda first)
    sufs = ([PEND_RUNGS[rung]] if rung in PEND_RUNGS else []) + (["_media"] if rung in ("koda", "stock") else [])
    cap = float(cfg.get("koda_pend_hard_cap_min", 90)) * 60
    for suf in sufs:
        secs = stock_exchange.pending(cfg, job, "long", bid, suf, now=now)
        if secs is not None and secs < cap: return secs
    return None


STOCK_RUNGS = ("source", "koda", "stock", "stock_similar", "animated_still")   # Loop A: real footage found and judged, no drawing


class FailedStockQueue:
    """The failed-stock queue between the stock loop and the rung loop, kept on disk (owner 2026-12-25: "queue may live on disk
    also but pointer must"). conveyor/failed_stock_queue.json = {"items": [{bid, tries, t}], "head": next item the rung loop
    takes, "stock_done": beats the stock loop has finished}. The rung loop moves head only after a beat is saved, so a crash
    mid-rung walks that beat again (the walk is idempotent: a locked beat is skipped); a resume picks up items[head:]."""

    def __init__(self, job):
        import queue as _q
        self.f = _dir(job) / "failed_stock_queue.json"
        self.lock = threading.Lock(); self.q = _q.Queue()
        d = _read(self.f, {}) or {}
        self.d = {"items": list(d.get("items") or []), "head": int(d.get("head") or 0), "stock_done": list(d.get("stock_done") or [])}
        self.head = self.d["head"]

    def _save(self):
        _write(self.f, self.d)

    def pending(self):
        """Items queued in an earlier run that the rung loop had not finished: they are owed to the rung loop first."""
        return [it for it in self.d["items"][self.d["head"]:]]

    def push(self, bid, tries, new=True):
        with self.lock:
            if new:
                self.d["items"].append({"bid": bid, "tries": list(tries or []), "t": round(time.time(), 1)}); self._save()
            self.q.put(bid)

    def stock_finished(self, bid):
        with self.lock:
            if bid not in self.d["stock_done"]: self.d["stock_done"].append(bid); self._save()

    def done(self, bid):
        """The rung loop saved bid: the head pointer passes every leading item that is done."""
        with self.lock:
            its = self.d["items"]
            for it in its[self.d["head"]:]:
                if it["bid"] == bid: it["done"] = True
            while self.d["head"] < len(its) and its[self.d["head"]].get("done"): self.d["head"] += 1
            self._save()

    def end(self):
        self.q.put(None)


def split_chain(ch):
    """2026-12-24 (owner: two loops): a beat's rungs -> (stock part, rung part). The stock part is the chain's leading run of
    real-footage rungs (Loop A); the rest - Flow, makers, STAGE, drawn scenes, the later real rungs - is Loop B's."""
    n = 0
    while n < len(ch) and ch[n] in STOCK_RUNGS: n += 1
    return list(ch[:n]), list(ch[n:])


def beat(cfg, job, plan, s, v, secs, pool_row, idx, prev, log, stop, named=(), legal=None, allow_pend=True, rungs=None, floor=True):
    """One beat down the belt. -> state record {rung, why, secs, tries}. legal: the third-party budget (legal_budget) - under it
    the source rung makes only a short muted evidence snippet and the rest of the beat walks on for our own picture."""
    job = Path(job); bid = v["id"]; t_b = time.time()
    from . import gpu_lock
    gave = gpu_lock.watch_give_ups() if gpu_lock.yield_wait() is not None else None   # GPU-light: who skipped the busy GPU
    vo = vo_of(plan, s, v); shot = (pool_row or {}).get("shot") or shot_of(v, vo)
    planned = _planned(job, bid)
    if planned.get("use") == "reconstruct" and planned.get("prompt"): shot = planned["prompt"]   # the whole-arc reconstruction
    tmp = _dir(job, "work", bid)
    cap = float(cfg.get("conveyor_rung_secs", RUNG_CAP))
    tries = []; snippet = None; rest = float(secs)
    qc_retry_armed = False
    edge_keep = None   # a drawn picture refused only for words at the frame edge - used instead of a card
    parked = None
    walk = ([v["canary_rung"]] if v.get("canary_rung") in RUNGS else
            list(rungs) if rungs is not None else _walk_order(cfg, pool_row, job, bid, planned))   # canary (12-22); rungs: Loop A / B
    for rung in walk:
        if stop(): raise RuntimeError("cancelled")
        if parked and rung not in REAL_WHILE_PENDING:   # parked for Koda: no generated / stand-in fallback fires meanwhile
            tries.append({"rung": rung, "ok": False, "secs": 0.0, "why": f"held: waiting for Koda ({parked})", "skipped": True}); continue
        t0 = time.time()
        if rung == "source":
            s_ok, s_why = _source_available(job)
            if not s_ok:
                tries.append({"rung": rung, "ok": False, "secs": 0.0, "why": f"rung off at planning: {s_why}", "reject": "unavailable"})
                log(f"  {bid}: source: skipped: rung off at planning ({s_why})"); continue
        if rung == "source" and legal is not None:
            dirx = v.get("director") or {}
            role = dirx.get("role") or "context"
            # Spec 12-19 item 2: the owner's legal rule (2026-12-07) stands - another creator's footage only as primary-source
            # evidence. source_snippet_director_ok (default OFF) would also take the Director's context / quote / follow-on
            # picks; the yield report counts these skips as "licence" so a zero is never silent.
            approved = role in EVIDENCE or (bool(cfg.get("source_snippet_director_ok", False)) and bool(dirx.get("source_allowed")))
            piece = min(legal["clip_max"], float(secs) - OVERLAP - 1.5)
            why = ("not primary-source evidence (role " + role + "): another creator's footage only as evidence" if not approved
                   else f"third-party budget spent ({legal['used']:.0f} of {legal['cap']:.0f} s)" if legal["used"] + piece > legal["cap"]
                   else "beat too short for a snippet plus our own picture" if piece < 1.5 else "")
            if why:
                tries.append({"rung": rung, "ok": False, "secs": 0.0, "why": why}); log(f"  {bid}: source: skipped: {why}"); continue
            c = {"cfg": cfg, "job": job, "v": v, "bid": bid, "vo": vo, "log": log}
            res, why = _timed(RUNGS["source"], c, cap, "source")
            if res and c.get("source_item", {}).get("type") == "video":
                try:
                    item = c["source_item"]
                    credit = item.get("short_credit") or item.get("credit") or str(item.get("tag") or "").replace("SOURCE · ", "")
                    portal_snippet(item["path"], piece, tmp / "snippet.mp4", credit)
                    snippet = {"path": tmp / "snippet.mp4", "secs": piece, "credit": credit}
                    legal["used"] += piece; rest = float(secs) - piece
                    why = f"{piece:.1f}s muted evidence snippet in the portal window ({credit}); our own picture fills the other {rest:.1f}s"
                except Exception as e:
                    res, why = None, f"snippet failed ({str(e)[:80]})"
            elif res: res, why = None, "the source moment is a still, not a clip"
            dt = round(time.time() - t0, 1)
            tries.append({"rung": rung, "ok": bool(snippet), "secs": dt, "why": str(why)[:200]})
            log(f"  {bid}: source: {'snippet' if snippet else 'failed'} ({dt:.0f}s): {why}")
            if not snippet:
                _plant_beat_revisit(job, bid, rung, why)
            continue
        c = {"cfg": cfg, "job": job, "v": v, "s": s, "bid": bid, "vo": vo, "shot": shot, "secs": rest, "pool": pool_row,
             "idx": idx, "prev_move": prev.get("move"), "prev_tpl": prev.get("tpl"), "log": log, "tmp": tmp,
             "deadline": t0 + (float(cfg.get(CAPS[rung], 300)) if rung in CAPS else cap),
             "out": tmp / f"{rung}.mp4", "meta": {}, "planned": planned,
             # owner: AI renditions of real people carry the GENERATED tag - a cast name in the line, or a person's name in the shot
             "named": any(n.lower() in vo.lower() for n in named) or bool(NAME.search(" ".join([shot] + list((pool_row or {}).get("gallery") or []))))}
        _tbo = tb_off(job, rung) if cfg.get("conveyor_timeout_breaker", True) else None
        if _tbo:
            tries.append({"rung": rung, "ok": False, "secs": 0.0, "why": f"off for this job ({_tbo})", "skipped": True}); continue
        with _door(cfg, rung):   # 12-31: one worker per door - beats walked side by side never share a maker at once
            res, why = _timed(RUNGS[rung], c, float(cfg.get(CAPS[rung], 300)) if rung in CAPS else cap, rung)
        if cfg.get("conveyor_timeout_breaker", True): tb_record(job, rung, bool(res), why, log)
        dt = round(time.time() - t0, 1)
        tries.append({"rung": rung, "ok": bool(res), "secs": dt, "why": str(why)[:200],
                      **({"sub": c["meta"]["sub"]} if c.get("meta", {}).get("sub") else {}),
                      **({"rejects": c["rejects"][:12]} if c.get("rejects") else {}),
                      **({"provider": (c.get("prov") or {}).get("provider")} if res and c.get("prov") else {})})
        log(f"  {bid}: {rung}: {'fired' if res else 'failed'} ({dt:.0f}s): {why}")
        if not res and allow_pend and not parked:
            out_s = _pend(cfg, job, bid, rung)
            if out_s is not None:   # Tariq 2026-12-20: Koda is still working - no generated / stand-in fallback; come back
                tries[-1].update(why=f"PENDING: Koda still working ({out_s / 60:.0f} min); collected on come-back before assembly",
                                 reject="pending")
                parked = rung
                log(f"  {bid}: {rung}: PENDING - Koda still working ({out_s / 60:.0f} min); "
                    + ("only real footage may still land it now" if rung == "koda" else "the beat is parked")
                    + f", else it is collected before assembly (hard cap {float(cfg.get('koda_pend_hard_cap_min', 90)):.0f} min)")
                if rung == "recon": break
        if res and (c.get("planned") or {}).get("use") == "reconstruct" and c.get("ai") and not c.get("onscreen_label"):
            c["onscreen_label"] = "AI RECONSTRUCTION"   # a conjured / drawn picture of the real event is labelled on screen
        qc_dropped = False
        koda_asset = rung == "koda" or (rung == "stock" and c.get("via_koda"))   # abstract stock rung: no gate of ours (12-22)
        if res and res != "source" and rung != "source" and not koda_asset and cfg.get("frame_check_on", True):
            bad = frame_problem(res, rung, tmp)
            if bad:
                tries[-1].update(ok=False, why=f"{bad} - next rung"); log(f"  {bid}: {rung}: {bad}; next rung")
                if bad.startswith("words") and edge_keep is None:   # owner 12-29 (s0_6): kept - it beats a card
                    try:
                        keep = Path(tmp) / f"{rung}_edge_keep{Path(str(res)).suffix or '.mp4'}"; shutil.copy2(res, keep)
                        edge_keep = (rung, keep, f"{why} (words near the frame edge; kept over a card)", dict(c))
                    except Exception:
                        pass
                res = None
        if res and snippet and res != "source":
            try:
                res = join(snippet["path"], res, tmp / f"{rung}_joined.mp4"); c["snippet"] = snippet
                why = f"{snippet['secs']:.1f}s evidence snippet, then {why}"
            except Exception as e:
                log(f"  {bid}: snippet not joined ({str(e)[:80]}); our own picture alone")
                legal["used"] -= snippet["secs"]
        if res and str(res).endswith(".mp4") and not koda_asset:
            from . import video_qc
            if video_qc.enforce_on(cfg):
                ch = flow_ready_first(chain(cfg, pool_row), job, bid, cfg)
                more = ch[ch.index(rung) + 1:] if rung in ch else []
                qc_rung = "animated_still" if rung == "animated_still_late" else rung
                action, _q = video_qc.gate_beat(cfg, job, bid=bid, clip=res, prompt=shot, vo=vo,
                                                real=(origin_of(rung, why) == "real"), people=named, rung=qc_rung,
                                                more_rungs=more, log=log, stop=stop)
                if action == "allow":
                    if qc_retry_armed:
                        try:
                            from . import revisit
                            revisit.plant(job, beat_id=bid, stage="video_qc", rung="video_qc", failure_class="deterministic",
                                          reason="QC soft reject; kept next rung clip")
                        except Exception:
                            pass
                        qc_retry_armed = False
                elif action == "floor":
                    tries[-1].update(ok=False, why="video QC REJECT (wrong subject) - floor")
                    log(f"  {bid}: {rung}: video QC wrong subject; floor")
                    res = None
                    break
                elif action == "absent":
                    # Spec 12-19 item 3: an absent QC service never discards a landed clip - keep it, flag it, and the
                    # pre-assembly QC pass (video_qc.pending_gate) checks it if QC comes back
                    video_qc.mark_pending(job, bid=bid, rung=qc_rung, clip=res, prompt=shot, vo=vo,
                                          real=(origin_of(rung, why) == "real"), people=named)
                    tries[-1].update(qc="absent_kept")
                    log(f"  {bid}: {rung}: video QC absent; clip KEPT, flagged for the pre-assembly QC pass")
                elif action in ("reject_soft", "reject_hard"):
                    if action == "reject_soft" and qc_retry_armed:
                        tries[-1].update(ok=True, why=f"video QC {action} - flagged, continuing")
                        log(f"  {bid}: {rung}: video QC soft reject on retry; flagged, continuing")
                        try:
                            from . import revisit
                            revisit.plant(job, beat_id=bid, stage="video_qc", rung="video_qc", failure_class="deterministic",
                                          reason="QC soft reject on retry; flagged and continuing")
                        except Exception:
                            pass
                    else:
                        tries[-1].update(ok=False, why=f"video QC {action} - next rung")
                        log(f"  {bid}: {rung}: video QC {action}; next rung")
                        if action == "reject_soft":
                            qc_retry_armed = True
                        res = None
                        qc_dropped = True
        if not res and not qc_dropped and not c.get("skip_revisit"):
            flag_why = tries[-1].get("why") if tries else str(why or "")
            _plant_beat_revisit(job, bid, rung, flag_why)
        if res:
            if rung == "stock" and c.get("via_koda"): rung = "koda"   # provenance names Koda as the supplier
            rel = _lock(c, rung, res, why)
            prev.update(move=c.get("move"), tpl=c.get("tpl"))
            lock_rung = "animated_still" if rung in ("animated_still_late",) or (rung == "flow" and c.get("as_animated")) else rung
            origin_rung = "animated_still" if lock_rung == "animated_still" else rung
            rec = {"rung": lock_rung, "file": rel, "why": str(why)[:300], "origin": origin_of(origin_rung, why), "secs": round(time.time() - t_b, 1), "tries": tries, "slot": round(secs, 2),
                   "look": look_of(pool_row), "fit": c.get("meta", {}).get("score")}
            if c.get("meta", {}).get("unverified"): rec["revisit"] = "check"   # looked at again once the job has the GPU
            rec["provenance"] = provenance_of(c, lock_rung, why)
            _trace_provenance(job, bid, rec["provenance"], log)
            return rec
    if parked:   # Tariq 2026-12-20: nothing real landed and Koda is still working - park the beat (no card), come back for it
        if snippet: legal["used"] -= snippet["secs"]
        log(f"  {bid}: parked - waiting for Koda ({parked}); collected before assembly")
        return {"rung": "pending", "file": None, "why": f"pending Koda ({parked})", "secs": round(time.time() - t_b, 1), "tries": tries,
                "slot": round(secs, 2), "revisit": "koda", "pend_rung": parked, "look": look_of(pool_row), "fit": None}
    if snippet: legal["used"] -= snippet["secs"]   # the card alone; the snippet is not shown
    if not floor:   # Loop A: no real footage passed - the beat goes to the failed-stock queue for the rungs (never a card here)
        log(f"  {bid}: no stock passed in {time.time() - t_b:.0f}s; to the rung queue")
        return {"rung": "stock_failed", "file": None, "why": "no stock passed", "secs": round(time.time() - t_b, 1), "tries": tries,
                "slot": round(secs, 2), "look": look_of(pool_row), "fit": None}
    if edge_keep is not None:   # owner 12-29 (job 20261229_013352 s0_6): a code-drawn scene and a woodcut both fired and the
        # beat still ended on a card - their only flaw was words near the frame edge
        rung, res, why, c = edge_keep
        rel = _lock(c, rung, res, why)
        log(f"  {bid}: {rung}: used over a card ({why})")
        rec = {"rung": rung, "file": rel, "why": str(why)[:300], "origin": origin_of(rung, why), "secs": round(time.time() - t_b, 1),
               "tries": tries, "slot": round(secs, 2), "look": look_of(pool_row), "fit": c.get("meta", {}).get("score")}
        rec["provenance"] = provenance_of(c, rung, why)
        _trace_provenance(job, bid, rec["provenance"], log)
        return rec
    _lock({"job": job, "v": v, "bid": bid, "log": log}, "card", None, "no rung passed")
    log(f"  {bid}: card (no rung passed in {time.time() - t_b:.0f}s)")
    try:   # ABSTRACT-MEDIA-DELIVERY: a floor is never silent - flagged; the beat's Koda media ask (stock_exchange.note) collects it later
        from . import revisit as _rv
        _rv.plant(job, beat_id=bid, stage="conveyor", rung="card", failure_class="floor_awaiting_koda_media",
                  reason="no local rung passed its checks; headline card until Koda delivers finished media")
    except Exception:
        pass
    rec = {"rung": "card", "file": None, "why": "no rung passed", "secs": round(time.time() - t_b, 1), "tries": tries, "slot": round(secs, 2),
           "look": look_of(pool_row), "fit": None}
    if gave:   # owner 2026-12-14: a GPU rung was skipped because another job held the GPU - walk this beat again once it is free
        rec["revisit"] = "gpu"
        log(f"  {bid}: marked for a revisit when the GPU is free (skipped: {', '.join(sorted(set(gave)))[:120]})")
    return rec


def run(cfg, job, plan, log=print, stop=lambda: False, save=None):
    """The belt (see _run). Grok 12-16: the inventory watcher stops when the walk ends OR raises - a crashed job never leaves a
    scanner touching its folder."""
    inv_done = threading.Event()
    try:
        return _run(cfg, job, plan, log, stop, save, inv_done)
    finally:
        inv_done.set()


def _run(cfg, job, plan, log=print, stop=lambda: False, save=None, inv_done=None):
    """The conveyor stage: every picture beat leaves as a locked, finished .mp4 (or the card). Resumable beat by beat."""
    job = Path(job); t_all = time.time()
    from . import director, story_facts, footage
    cfg = story_facts.with_facts(cfg, job, log)
    if thin(cfg, plan, log) and save: save(plan)
    from . import inventory   # Grok spec 12-16: one inventory per job; deliveries land in it within seconds
    try: n_inv = inventory.sync(job); inventory.watch(job, lambda: inv_done.is_set() or stop(), every=float(cfg.get("inventory_scan_secs", 5)))
    except Exception as e: n_inv = 0; log(f"  inventory not started ({str(e)[:80]})")
    if n_inv: log(f"  inventory: {n_inv} ready asset(s) on disk at the start of the walk")
    st = start(cfg, job, plan, log, stop)   # no-op while the pool already runs (it starts with the narration)
    if st and not st["planned"].wait(float(cfg.get("conveyor_pool_wait_secs", 300))):
        log("  conveyor: the picture plan is late; beats without it use plain searches")
    director.route_plan(job, plan, cfg, log, stop, kind="long")   # the source decisions (pre-made by the pool: cached)
    pool = _read(_dir(job) / "pool.json", {})
    secs_of = slot_secs(cfg, job, plan, log)
    sf = _dir(job) / "state.json"; state = _read(sf, {})
    try: footage.ensure_vet_model(cfg, log)
    except Exception as e: log(f"  conveyor: vision model not ready ({str(e)[:80]}); pictures pass unchecked while it is down")
    if beats(plan):   # galleries and the seed scenes (built once; reused while the templates are unchanged)
        try:
            from . import scene_lib
            scene_lib.bundle(log)
        except Exception as e: log(f"  conveyor: scene library unavailable ({str(e)[:100]})")
    try: named = director._cast_names(job)
    except Exception: named = []
    todo = beats(plan); prev = {}; n_new = 0
    legal = legal_budget(cfg, job, sum(secs_of.values()))
    if legal:
        legal["used"] = sum(float(v.get("third_party_secs") or 0) for _, v in todo if locked(job, v, state))
        log(f"  conveyor: another creator's video - evidence snippets only, {legal['clip_max']:.0f}s each, {legal['cap']:.0f}s in all "
            f"({float(cfg.get('legal_third_party_share', 0.15)) * 100:.0f}% of the runtime)")
    log(f"Conveyor: {len(todo)} picture beat(s), {sum(1 for _, v in todo if locked(job, v, state))} already locked; "
        f"rungs {' -> '.join(chain(cfg, {'gallery': 1}))} -> card, {float(cfg.get('conveyor_rung_secs', RUNG_CAP)):.0f}s cap each")
    try:   # owner 2026-12-15: a few ImageBot clips in the background for made beats Flow does not cover (never waited on)
        from . import imagebot_rung
        flow = (st or {}).get("flow_ids") or set()
        cands = [{"id": v["id"], "shot": (pool.get(v["id"]) or {}).get("shot") or shot_of(v, vo_of(plan, s, v)),
                  "people": ["named person"] if NAME.search(str((pool.get(v["id"]) or {}).get("shot") or "")) else []}
                 for s, v in todo if not locked(job, v, state) and look_of(pool.get(v["id"])) == "made" and v["id"] not in flow
                 # Grok review 12-15: clips drift more than stills - no clip for a beat about a named real person at all
                 and not any(n.lower() in vo_of(plan, s, v).lower() for n in named)]
        cands = [c for c in cands if not c["people"]]
        imagebot_rung.start_clips(cfg, job, cands, log, stop)
    except Exception as e: log(f"  conveyor: ImageBot clips not started ({str(e)[:100]})")
    try:   # owner 12-29: the planning calls, if the pool did not make them (a resume, the pool off); each is one call per job,
        from . import imagebot_rung   # kept on disk, so nothing is asked twice
        rows = [(v["id"], vo_of(plan, s, v), shot_of(v, vo_of(plan, s, v))) for s, v in todo if not locked(job, v, state)]
        its = _imagebot_items(rows, pool, (), job)
        vo_by = {bid: vo for bid, vo, _ in rows}
        for it in its:
            if any(n.lower() in vo_by[it["id"]].lower() for n in named):
                it["people"] = ["named person"]; it["clip"] = False
        imagebot_rung.send_batch(cfg, job, its, log, phase="stills", output="long")
        if pool: imagebot_rung.send_batch(cfg, job, its, log, phase="clips", output="long")
    except Exception as e: log(f"  conveyor: ImageBot webhook not sent ({str(e)[:100]})")
    # specific beats first (real media, no Flow needed), then the made ones - by then the Flow batch has had its time
    order = sorted(range(len(todo)), key=lambda i: (look_of(pool.get(todo[i][1]["id"])) != "specific", i))
    waited = False
    def flow_wait(v):
        nonlocal waited
        if (not waited and float(cfg.get("conveyor_flow_wait_secs", 0) or 0) > 0   # owner 2026-12-16: 0 = never wait for Flow
                and look_of(pool.get(v["id"])) == "made" and st and st.get("flow_ids") and not st["flow_done"].is_set()):
            waited = True; w0 = time.time()
            log(f"  conveyor: waiting for the Flow batch before the made beats (up to {float(cfg.get('conveyor_flow_wait_secs', 900)) / 60:.0f} min)")
            from . import gpu_lock   # 2026-12-14 (review VS-005): a web batch needs no GPU - hand it back while we wait
            held = gpu_lock.release_all() if gpu_lock.yield_wait() is None else 0
            if held: log("  conveyor: the GPU is free for other jobs while the Flow batch runs")
            end = time.time() + float(cfg.get("conveyor_flow_wait_secs", 900))
            try:
                while not st["flow_done"].wait(5):
                    if stop(): raise RuntimeError("cancelled")
                    if time.time() >= end: break
                    if standins_cover(job, st):   # owner 2026-12-14 "don't pend": every Flow shot is back or has its stand-in
                        log("  conveyor: every Flow shot is back or has a STAGE stand-in; not waiting for the rest of the batch"); break
            finally:
                t = st.get("standin_thread")
                if held and t and t.is_alive():   # let the stand-in render in hand finish (it holds the GPU), then take it back
                    st["standin_stop"].set(); t.join(float(cfg.get("standin_join_s", 240)))
                st["standin_stop"].set()   # the belt draws any missing stand-in itself now (_use_standin)
                if held:
                    w = float(cfg.get("gpu_light_wait_s", 20))
                    if not gpu_lock.reacquire(held, "conveyor", timeout=w):
                        b = gpu_lock.busy_elsewhere() or {}
                        log(f"  conveyor: another job took the GPU ({b.get('desc') or 'unknown'}); the made beats go on GPU-light")
                        gpu_lock.set_yield(w)
            log(f"  conveyor: Flow batch {'done' if st['flow_done'].is_set() else 'still running'} after {(time.time() - w0) / 60:.1f} min")

    slock = threading.Lock()   # the two loops share the state file and the plan

    def put(bid, rec):
        nonlocal n_new
        with slock:
            state[bid] = rec; _write(sf, state); n_new += 1
            if save:
                for _i in range(5):   # the other loop may be locking a beat into the plan right now
                    try: save(plan); break
                    except RuntimeError: time.sleep(0.05)
            if n_new % 10 == 0:
                done = sum(1 for _, x in todo if locked(job, x, state))
                log(f"Conveyor: {done} of {len(todo)} beats locked ({(time.time() - t_all) / 60:.1f} min)")

    def running(bid):
        with slock:
            state[bid] = {**(state.get(bid) or {}), "state": "running", "since": round(time.time(), 1)}; _write(sf, state)

    def secs_for(v):
        return round(secs_of.get(v["id"], 6.0) * 1.08 + OVERLAP, 2)

    # 2026-12-25: "and legal is None" kept the two loops off in EVERY real job (legal_budget is set unless the footage is the
    # owner's own) - tests faked it away. Only the source rung spends the evidence budget, and it runs only in Loop A, so one
    # thread touches it; Loop B's chain never carries source.
    two = bool(cfg.get("conveyor_two_loops", True))
    if not two:
        for idx in order:
            s, v = todo[idx]
            if stop(): raise RuntimeError("cancelled")
            if locked(job, v, state): continue
            pause_between_beats(job, v["id"])
            flow_wait(v)
            running(v["id"])
            put(v["id"], beat(cfg, job, plan, s, v, secs_for(v), pool.get(v["id"]) or {}, idx, prev, log, stop, named, legal))
    else:
        # 2026-12-24 (owner: "decouple stock and rungs work and a separate queue for failed stocks"): Loop A finds and judges
        # real footage for every beat (network + the vision check on the walk's GPU hold, never a drawing); a beat it cannot
        # serve goes on the failed-stock queue (durable: its state record says stock_failed, a resume sends it straight to the
        # rungs). Loop B - this thread, with the GPU - takes beats off that queue and walks the rest of the ladder, the card
        # the final floor. Neither loop waits on the other's beats; passed stock and rung renders meet in the state file.
        import queue as _q
        fsq = FailedStockQueue(job); fq = fsq.q; a_list = []; prior = {}; ways = {}
        owed = {it["bid"]: it for it in fsq.pending()}   # queued in an earlier run, not yet walked by the rung loop
        for idx in order:
            s, v = todo[idx]
            if locked(job, v, state): continue
            bid = v["id"]; row = pool.get(bid) or {}
            ch = [v["canary_rung"]] if v.get("canary_rung") in RUNGS else _walk_order(cfg, row, job, bid, _planned(job, bid))
            pre, rest = split_chain(ch) if not v.get("canary_rung") else ([], ch)
            rest = [r for r in rest if r != "source"]   # the evidence budget (legal) is spent by Loop A alone
            ways[bid] = (idx, s, v, row, pre, rest)
            rec0 = state.get(bid) or {}
            if bid in owed:   # the on-disk pointer: this beat is owed to the rung loop from an earlier run
                prior[bid] = list(owed[bid].get("tries") or rec0.get("tries") or []); fsq.push(bid, prior[bid], new=False)
            elif rec0.get("rung") == "stock_failed" or not pre:   # failed stock before (state record), or no stock rung leads
                prior[bid] = list(rec0.get("tries") or []); fsq.push(bid, prior[bid])
            else:
                a_list.append(bid)
        for bid in owed:   # owed but already locked (or no longer a beat): the pointer passes it
            if bid not in ways: fsq.done(bid)
        log(f"Conveyor: two loops - {len(a_list)} beat(s) to the stock loop, {fq.qsize()} straight to the rung loop"
            + (f" ({len([b for b in owed if b in ways])} owed from the on-disk queue)" if owed else ""))
        a_err = []
        from . import gpu_lock as _gl, stock_exchange
        owner = threading.get_ident() if _gl.held_by_me() else None

        def stock_try(bid, allow_pend=True):
            """One stock attempt for bid -> 'done' (locked or queued for the rungs) or 'wait' (Koda still working on it)."""
            idx, s, v, row, pre, rest = ways[bid]
            running(bid)
            rec = beat(cfg, job, plan, s, v, secs_for(v), row, idx, prev, log, stop, named, legal, allow_pend=allow_pend,
                       rungs=pre, floor=False)
            if rec.get("rung") == "pending" and allow_pend:
                prior[bid] = list(rec.get("tries") or []); return "wait"
            put(bid, rec)
            if rec.get("rung") == "stock_failed":
                prior[bid] = list(rec.get("tries") or []); fsq.push(bid, prior[bid])
            fsq.stock_finished(bid)
            return "done"

        def loop_a():
            # owner 2026-12-25: "the loop should run multiple times before adding to the failed queue" - a beat whose Koda ask is
            # still open is not failed on the first look: it is deferred and looked at again every stock_loop_retry_s, while the
            # rung loop keeps working its own queue; past stock_loop_wait_s it goes to the failed-stock queue (never a card here).
            if owner is not None: _gl.lend_to_me(owner)   # the vision check shares the walk's GPU hold (no GPU of its own)
            try:
                deferred = {}
                for bid in a_list:
                    if stop(): break
                    pause_between_beats(job, bid)
                    if stock_try(bid) == "wait": deferred[bid] = time.time()
                if deferred:
                    log(f"Conveyor stock loop: {len(deferred)} beat(s) wait for Koda ({', '.join(list(deferred)[:8])}); looked at "
                        f"again every {int(cfg.get('stock_loop_retry_s', 30))} s, at most {int(cfg.get('stock_loop_wait_s', 900)) // 60} min after her batch went out")
                rounds = 0
                while deferred and not stop():
                    time.sleep(float(cfg.get("stock_loop_retry_s", 30))); rounds += 1
                    try: stock_exchange.roll(cfg, job, log)   # 12-31: Koda's next batch the moment this one is answered
                    except Exception: pass
                    for bid in list(deferred):
                        if stop(): break
                        # 12-31: the wait counts from when HER batch went out (a beat queued for her next batch is still
                        # hers), not from our first look
                        age = stock_exchange.pending(cfg, job, "long", bid)
                        late = (age is None and time.time() - deferred[bid] >= float(cfg.get("stock_loop_wait_s", 900))) \
                            or (age is not None and age >= float(cfg.get("stock_loop_wait_s", 900)))
                        if stock_try(bid, allow_pend=not late) == "done":
                            deferred.pop(bid)
                            if late: log(f"  {bid}: no Koda clip after {int(cfg.get('stock_loop_wait_s', 900)) // 60} min - to the rung loop")
            except BaseException as e:
                a_err.append(e)
            finally:
                _gl.unlend(); fsq.end()

        ta = threading.Thread(target=contextvars.copy_context().run, args=(loop_a,), daemon=True, name=f"stock-loop-{job.name}")
        ta.start()
        nw = max(1, int(cfg.get("conveyor_workers", 3) or 1))
        owner_b = threading.get_ident() if _gl.held_by_me() else None
        b_err, inflight = [], set()
        from concurrent.futures import ThreadPoolExecutor, wait as _fwait, FIRST_COMPLETED

        def walk_b(bid):
            idx, s, v, row, pre, rest = ways[bid]
            flow_wait(v)
            running(bid)
            rec = beat(cfg, job, plan, s, v, secs_for(v), row, idx, prev, log, stop, named, legal, rungs=rest, floor=True)
            rec["tries"] = prior.get(bid, []) + list(rec.get("tries") or [])
            put(bid, rec)
            fsq.done(bid)

        def worker_b(bid):
            if owner_b is not None: _gl.lend_to_me(owner_b)   # the beat shares the walk's GPU hold, like a rung worker
            try:
                if not b_err: walk_b(bid)
            except BaseException as e_:
                b_err.append(e_)
            finally:
                _gl.unlend()

        pool_b = ThreadPoolExecutor(max_workers=nw, thread_name_prefix=f"conveyor-beat-{Path(job).name}") if nw > 1 else None
        if pool_b: log(f"Conveyor: made beats walked {nw} at a time (one worker per open door)")
        try:
            while True:
                if stop(): raise RuntimeError("cancelled")
                if b_err: raise b_err[0]
                try: bid = fq.get(timeout=5)
                except _q.Empty: continue
                if bid is None:   # the stock loop is done: whatever is still queued goes now, then the rung loop ends
                    left = []
                    while True:
                        try: x = fq.get_nowait()
                        except _q.Empty: break
                        if x is not None: left.append(x)
                    for x in left: fq.put(x)
                    if not left: break
                    fq.put(None); continue
                idx, s, v, row, pre, rest = ways[bid]
                if locked(job, v, state): fsq.done(bid); continue
                pause_between_beats(job, bid)
                if cfg.get("conveyor_hand_over", True) and (_gl.LOCAL_WANT - {threading.get_ident()}) and _gl.held_by_me():
                    # 12-31: the job's other cut waits for the GPU - the beats in flight finish (they share our hold), then its turn
                    if inflight: _fwait(inflight); inflight.clear()
                    _gl.hand_over(f"conveyor before {bid}", log)
                if pool_b is None:
                    walk_b(bid); continue
                while len(inflight) >= nw:
                    done_, _ = _fwait(inflight, return_when=FIRST_COMPLETED); inflight.difference_update(done_)
                inflight.add(pool_b.submit(contextvars.copy_context().run, worker_b, bid))
            if inflight: _fwait(inflight)
            if b_err: raise b_err[0]
        finally:
            if pool_b: pool_b.shutdown(wait=True)
            ta.join()
        if a_err: raise a_err[0]
    try:   # Tariq 2026-12-20: parked beats (Koda still working) are collected now - every other beat is already walked
        if come_back(cfg, job, plan, log, stop, save):
            state.update(_read(sf, {}))
        if qc_come_back(cfg, job, plan, log, stop, save):   # late QC verdicts: a REJECT never reaches assembly
            state.update(_read(sf, {}))
        if timeout_come_back(cfg, job, plan, log, stop, save):   # owner 2026-12-21: rungs that timed out get one more try
            state.update(_read(sf, {}))
    except RuntimeError:
        raise
    # harness rule 4 (12-22): a technical error in the come-back (late Koda clips, QC verdicts, timed-out rungs) is no longer
    # swallowed with a log line - it raises and fails the job with its stage, so late clips are never silently lost
    if chart_pictures(cfg, job, plan, state, log, stop):
        _write(sf, state)
        if save: save(plan)
    waiting = [v["id"] for _, v in todo if (state.get(v["id"]) or {}).get("revisit")]
    if waiting:
        log(f"Conveyor: {len(waiting)} beat(s) wait for the GPU ({', '.join(waiting[:12])}); they are walked again as soon as "
            "this job gets the GPU, before assembly")
    from . import gpu_lock
    if gpu_lock.yield_wait() is None:   # unload only the model session this job used (never under another job's GPU hold)
        try: footage.unload_vet_model(cfg)
        except Exception: pass
    tally = {}
    for _, v in todo:
        r = (state.get(v["id"]) or {}).get("rung") or "?"; tally[r] = tally.get(r, 0) + 1
    log(f"Conveyor: done in {(time.time() - t_all) / 60:.1f} min, {n_new} beat(s) walked: "
        + ", ".join(f"{NAMES.get(k, k)} {n}" for k, n in sorted(tally.items(), key=lambda x: -x[1])))
    try:   # the summary is a report: it never stops a finished walk (job 20261221_173541 lost 23 min of locked beats)
        report(job, plan)
        log("  " + coherence(state))
    except Exception as e:
        log(f"  conveyor report skipped ({type(e).__name__}: {str(e)[:120]})")
    med = scene_median(job)
    if med is not None or _SCENE_CAPPED.get(str(job)):
        log(f"  seed scenes: {len(_SCENE_TIMES.get(str(job)) or [])} rendered, median {med or 0:.0f} s; "
            f"{_SCENE_CAPPED.get(str(job), 0)} over the makers' cap (rigid move instead)")
    return state


def _gpu_taken():
    try:
        from . import gpu_lock
        return bool(gpu_lock.busy_elsewhere())
    except Exception:
        return False


def _landed_still(tmp):
    """-> the still a maker landed for this walk (landed_still.txt, written by _r_makers), or None."""
    try:
        f = Path((Path(tmp) / "landed_still.txt").read_text(encoding="utf-8").strip())
        return f if f.is_file() else None
    except OSError:
        return None


def _still_jpg(src, dst):
    from PIL import Image
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    Image.open(src).convert("RGB").save(dst, quality=92)


def chart_beats(plan):
    return [(s, v) for s in plan.get("sections", []) if not s.get("cta") for v in s.get("visuals", [])
            if v.get("type") == "chart" and v.get("chart")]


CHART_RUNGS = ("stock", "gallery", "makers", "flow", "stage")


def near_black(img, mean=8, p999=24):
    """A truly black frame - the Factory's #43 test (Grok 12-16: proven on 447 real stills; a dusk shot is not black): mean
    luminance <= `mean` AND the 99.9th percentile <= `p999`. Never raises."""
    try:
        import numpy as np
        from PIL import Image
        a = np.asarray(Image.open(img).convert("L"), dtype=np.float32)
        return float(a.mean()) <= mean and float(np.percentile(a, 99.9)) <= p999
    except Exception:
        return False


TEXT_RUNGS = ("gallery", "stylized", "custom_code")   # rungs that draw words into the picture


def text_at_edge(img, border=0.025):
    """Words cut off by the frame edge: a row of 3+ letter/word-sized, high-contrast blobs (similar height, on one line) of which
    one touches the outer `border` of the frame. A heuristic for drawn pictures only (gallery, stylized). Never raises."""
    try:
        import cv2
        import numpy as np
        g = cv2.imread(str(img), cv2.IMREAD_GRAYSCALE)
        if g is None: return False
        H, W = g.shape
        k = cv2.getStructuringElement(cv2.MORPH_RECT, (max(3, W // 160), max(3, H // 90)))
        m = cv2.max(cv2.morphologyEx(g, cv2.MORPH_TOPHAT, k), cv2.morphologyEx(g, cv2.MORPH_BLACKHAT, k))
        _, m = cv2.threshold(m, 60, 255, cv2.THRESH_BINARY)
        n, _, st, _ = cv2.connectedComponentsWithStats(m)
        boxes = [tuple(st[i][:4]) for i in range(1, n)
                 if 0.015 * H <= st[i][3] <= 0.09 * H and 0.08 <= st[i][2] / max(1, st[i][3]) <= 8 and st[i][4] > 12]
        bx, by = int(W * border), int(H * border)
        for x, y, w, h in boxes:
            if not (x <= bx or y <= by or x + w >= W - bx or y + h >= H - by): continue
            row = [b for b in boxes if abs((b[1] + b[3] / 2) - (y + h / 2)) < h * 0.5 and 0.6 < b[3] / h < 1.6]
            if len(row) >= 3: return True
        return False
    except Exception:
        return False


def frame_problem(clip, rung, tmp):
    """Grok 12-16: a rung's result goes back up the ladder when its frame is mostly black, or (drawn rungs) words touch the
    frame edge. -> why, or "" when the frame is fine. Never raises."""
    try:
        f = _mid_frame(clip, Path(tmp) / f"{rung}_qa.jpg")
    except Exception:
        return ""
    if near_black(f): return "mostly black frame"
    if rung in TEXT_RUNGS and text_at_edge(f): return "words touch the frame edge"
    return ""


def chart_pictures(cfg, job, plan, state, log=print, stop=lambda: False):
    """Grok Bot review 2026-12-15: a chart beat gets ITS OWN picture - the STAGE atlas scene, then the picture makers (Grok,
    ImageBot, Bing...); the chart is laid over it at assembly (explainer._lit_chart), never on a bare dark page. The beat
    stays a chart: the picture goes to v["chart_bg"] (a still in build/conveyor/chart_bg). No picture -> the previous picture
    or a lit gradient, as before. Every try is logged in state["<beat>#chart_bg"]. -> how many beats were walked."""
    if not cfg.get("chart_pictures_on", True): return 0
    # Grok 12-16 (Tariq's review of job 20261215_232549): the backdrop climbs the normal ladder - stock, gallery, makers, Flow
    # stills, then STAGE - about 90 s per chart within the job's chart budget; no "2 empty charts in a row" cutoff any more,
    # and a near-black frame never counts as a picture.
    per, budget = float(cfg.get("chart_picture_secs", 90)), float(cfg.get("chart_picture_budget_secs", 600))
    job = Path(job); n = 0; t_all = time.time()
    for s, v in chart_beats(plan):
        bid = v["id"]; key = f"{bid}#chart_bg"
        if v.get("chart_bg") and (job / v["chart_bg"]).is_file(): continue
        if (state.get(key) or {}).get("done"): continue
        if stop(): raise RuntimeError("cancelled")
        left = budget - (time.time() - t_all)
        if left < 20:
            why = "the job's chart-picture time is spent"
            log(f"  {bid} (chart picture): skipped ({why}); the chart goes over the previous picture or a gradient")
            state[key] = {"rung": "none", "done": True, "file": None, "secs": 0.0, "tries": [], "why": why}
            continue
        ch = v["chart"]; vo = vo_of(plan, s, v)
        subject = " ".join(str(x) for x in (ch.get("title"), ch.get("caption"), ch.get("subtitle")) if x)
        shot = (f"{subject}: " if subject else "") + " ".join(vo.split()[:40])
        tmp = _dir(job, "work", f"{bid}_chart"); t_b = time.time(); tries = []
        c = {"cfg": cfg, "job": job, "v": v, "s": s, "bid": f"{bid}_chart", "vo": vo, "shot": shot, "secs": 6.0, "pool": {},
             "idx": 0, "prev_move": None, "prev_tpl": None, "log": log, "tmp": tmp, "deadline": time.time() + 300,
             "out": tmp / "pic.mp4", "meta": {}, "named": bool(NAME.search(shot))}
        pic = None
        end = time.time() + min(per, left)
        for rung in [r for r in (cfg.get("chart_picture_rungs") or CHART_RUNGS) if r in RUNGS]:
            cap = end - time.time()
            if cap < 10: break
            if rung == "stage" and _gpu_taken():   # never wait for the GPU for a backdrop: the web makers need none
                why_skip = "GPU held by another job; skipped"
                tries.append({"rung": rung, "ok": False, "secs": 0.0, "why": why_skip, "skipped": True})
                log(f"  {bid} (chart picture): stage: skipped (the GPU is busy elsewhere)")
                _plant_beat_revisit(job, bid, rung, why_skip)
                continue
            c["out"] = tmp / f"{rung}.mp4"; c["meta"] = {}; c["deadline"] = end; t0 = time.time()
            res, why = _timed(RUNGS[rung], c, cap, rung)
            if not res and "animated_still takes it" in str(why):   # owner 2027-01-02: a still the makers landed IS the chart's picture
                res = _landed_still(c["tmp"])
                if res: why = f"{why} -> used as the chart's picture"
            tries.append({"rung": rung, "ok": bool(res), "secs": round(time.time() - t0, 1), "why": str(why)[:200],
                          **({"sub": c["meta"]["sub"]} if c["meta"].get("sub") else {})})
            log(f"  {bid} (chart picture): {rung}: {'fired' if res else 'failed'} ({time.time() - t0:.0f}s): {why}")
            if res:
                pic = _dir(job, "chart_bg") / f"{bid}.jpg"
                try:
                    if Path(res).suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"): _still_jpg(res, pic)
                    else: _mid_frame(res, pic)
                except Exception as e: log(f"  {bid} (chart picture): no frame from the {rung} clip ({str(e)[:80]})")
                if pic.is_file() and pic.stat().st_size > 5000 and not near_black(pic): break
                if pic.is_file() and near_black(pic):
                    tries[-1].update(ok=False, why="near-black frame"); log(f"  {bid} (chart picture): {rung} gave a near-black frame")
                pic = None
                _plant_beat_revisit(job, bid, rung, tries[-1].get("why", why))
            else:
                _plant_beat_revisit(job, bid, rung, why)
        if pic:
            v["chart_bg"] = str(pic.relative_to(job)).replace("\\", "/")
            if c.get("named"): v["chart_bg_tag"] = "GENERATED · AI picture"
        state[key] = {"rung": tries[-1]["rung"] if pic else "none", "done": True, "file": v.get("chart_bg"),
                      "secs": round(time.time() - t_b, 1), "tries": tries}
        n += 1
    if n: log(f"Conveyor: {n} chart beat(s) walked for their own picture, "
              f"{sum(1 for _, v in chart_beats(plan) if v.get('chart_bg'))} have one")
    return n


def come_back(cfg, job, plan, log=print, stop=lambda: False, save=None, sleep=time.sleep, now=time.time):
    """Tariq 2026-12-20 ("pend and come back"): beats parked while Koda was still working are collected here, after every
    other beat, before assembly. Each is walked again as soon as Koda's result is in (it fires first) or its request is closed;
    past koda_pend_hard_cap_min it walks the full ladder and is FLAGGED (koda_pend_timeout) - never a silent pass.
    -> how many beats came back."""
    job = Path(job)
    sf = _dir(job) / "state.json"; state = _read(sf, {})
    todo = beats(plan)
    want = [(i, s, v) for i, (s, v) in enumerate(todo) if (state.get(v["id"]) or {}).get("revisit") == "koda"]
    if not want: return 0
    from . import stock_exchange
    cap_min = float(cfg.get("koda_pend_hard_cap_min", 90)); poll = float(cfg.get("koda_pend_poll_secs", 30))
    log(f"Conveyor: come-back - {len(want)} beat(s) parked while Koda works ({', '.join(v['id'] for _, _, v in want[:12])}); "
        f"collected as each lands (hard cap {cap_min:.0f} min from the ask)")
    pool = _read(_dir(job) / "pool.json", {})
    secs_of = slot_secs(cfg, job, plan, log)
    try:
        from . import director
        named = director._cast_names(job)
    except Exception:
        named = []
    legal = legal_budget(cfg, job, sum(secs_of.values()))
    if legal: legal["used"] = sum(float(v.get("third_party_secs") or 0) for _, v in todo if locked(job, v, state))
    # harness rule 5 (canary 2, 12-22: the job sat 80 min in the come-back doing nothing): hold at most koda_pend_wait_min,
    # with a heartbeat line, then the ladder fills the beat; Koda's clip landing later is spliced by the late queue
    wait_min = min(cap_min, float(cfg.get("koda_pend_wait_min", 10)))
    beat_every = float(cfg.get("koda_pend_heartbeat_min", 5)) * 60; said = now()
    left = list(want)
    while left:
        if stop(): raise RuntimeError("cancelled")
        nxt = []
        for idx, s, v in left:
            rung = (state.get(v["id"]) or {}).get("pend_rung") or "koda"
            open_for = _pend(cfg, job, v["id"], rung, now=now())
            if open_for is not None and open_for < wait_min * 60:
                nxt.append((idx, s, v)); continue
            late = open_for
            if late is None: late = stock_exchange.pending(cfg, job, "long", v["id"], PEND_RUNGS.get(rung, ""), now=now())
            if late is None and rung in ("koda", "stock"):
                late = stock_exchange.pending(cfg, job, "long", v["id"], "_media", now=now())
            if late is not None:   # still open past the wait: the ladder takes over, loudly; her clip is spliced if it lands
                log(f"  {v['id']}: PEND TIMEOUT - Koda still working after {late / 60:.0f} min (wait {wait_min:.0f} min); "
                    "the ladder takes over, flagged; her clip is spliced in if it lands later")
                try:
                    from . import revisit as _rv
                    _rv.plant(job, beat_id=v["id"], stage="conveyor", rung=rung, failure_class="koda_pend_timeout",
                              reason=f"Koda request open {late / 60:.0f} min > cap {cap_min:.0f} min")
                except Exception:
                    pass
            secs = round(secs_of.get(v["id"], 6.0) * 1.08 + OVERLAP, 2)
            rec = beat(cfg, job, plan, s, v, secs, pool.get(v["id"]) or {}, idx, {}, log, stop, named, legal, allow_pend=False)
            rec["came_back"] = True
            if late is not None: rec["pend_timeout"] = True
            state[v["id"]] = rec; _write(sf, state)
            if save: save(plan)
            log(f"  {v['id']}: came back - {rec.get('rung')}")
        left = nxt
        if left:
            from . import scheduler as _sch
            ctx = _sch.current()
            if ctx is not None and cfg.get("scheduler_on") and ctx.others_ready():
                # W-010 pend and come back: another job waits for the slot - let it run; this one is delivered when a parked
                # beat can be collected (come_back_ready, on a timer). Collected beats are already saved.
                from .debug import Paused
                raise Paused({"kind": "blocked", "reason": "koda stock", "check": "koda", "check_every": poll,
                              "stage": "conveyor", "where": "conveyor come-back",
                              "label": f"Waiting for Koda: {len(left)} parked beat(s); the next job runs meanwhile and this one "
                                       "resumes by itself when her media lands"})
            if now() - said >= beat_every:   # heartbeat: a bounded wait is progress, never a silent stall
                said = now()
                log(f"Conveyor: come-back - still waiting for Koda on {', '.join(v['id'] for _, _, v in left[:12])} "
                    f"(at most {wait_min:.0f} min from the ask)")
            _sch.heartbeat()
            sleep(poll)
    return len(want)


def pause_between_beats(job, bid):
    """2026-12-23: "Stop video" / "Pause now" take effect between beats. The conveyor only checked the hard Abort, so a stop
    asked during the picture stage waited for EVERY beat to be walked (a 5-min video: 20+ min). Each walked beat is already
    saved, so the resume starts at the next one. Raises debug.Paused (manual) - the pipeline ends it as stopped or paused."""
    try: asked = bool(json.loads((Path(job) / "state.json").read_text(encoding="utf-8")).get("pause_req"))
    except (OSError, ValueError): return
    if asked:
        from .debug import Paused
        raise Paused({"kind": "manual", "label": "Paused: manual", "where": "conveyor", "beat": bid, "n": None,
                      "t": time.strftime("%H:%M:%S")})


def come_back_ready(cfg, job, plan):
    """W-010: True when the come-back has something to do - a parked beat's Koda ask closed or delivered, or past the hard
    cap - or nothing is parked. Cheap (reads the exchange state); run on a timer for a blocked job."""
    job = Path(job); state = _read(_dir(job) / "state.json", {})
    want = [v for _, v in beats(plan) if (state.get(v["id"]) or {}).get("revisit") == "koda"]
    if not want: return True
    # same bound as come_back (harness rule 5): an ask open past koda_pend_wait_min is ready too - the ladder takes it
    wait_s = min(float(cfg.get("koda_pend_hard_cap_min", 90)), float(cfg.get("koda_pend_wait_min", 10))) * 60
    for v in want:
        open_for = _pend(cfg, job, v["id"], (state.get(v["id"]) or {}).get("pend_rung") or "koda")
        if open_for is None or open_for >= wait_s: return True
    return False


def qc_come_back(cfg, job, plan, log=print, stop=lambda: False, save=None, sleep=time.sleep, now=time.time):
    """Tariq 2026-12-20 ("don't shoehorn. when in doubt shoot one out"): the QC verdicts that came back late are read now;
    a REJECTED clip never reaches assembly - its beat walks again without the rejected rung (Koda's own conjure / the makers
    take it). -> beats re-walked."""
    from . import video_qc
    if not video_qc.enforce_on(cfg): return 0
    got = video_qc.collect(cfg, job, log, stop, sleep=sleep, now=now)
    bad = [b for b, v in got.items() if v == "REJECT"]
    if not bad: return 0
    job = Path(job); sf = _dir(job) / "state.json"; state = _read(sf, {})
    pend = video_qc.load_pending(job)
    pool = _read(_dir(job) / "pool.json", {})
    secs_of = slot_secs(cfg, job, plan, log)
    try:
        from . import director
        named = director._cast_names(job)
    except Exception:
        named = []
    n = 0
    for idx, (s, v) in enumerate(beats(plan)):
        if v["id"] not in bad: continue
        if stop(): raise RuntimeError("cancelled")
        rej = str((pend.get(v["id"]) or {}).get("rung") or (state.get(v["id"]) or {}).get("rung") or "")
        drop = {rej, "animated_still" if rej == "animated_still_late" else rej}
        if rej in ("stock", "koda"): drop |= {"stock", "koda", "stock_similar"}   # a wrong real clip: shoot our own instead
        ch = [x for x in chain(cfg, pool.get(v["id"]) or {}) if x not in drop]
        log(f"  {v['id']}: QC REJECTED its {rej} clip - walking again without {', '.join(sorted(drop))} (shoot our own)")
        # 2026-12-20 (job 20261220_122552): the re-walked picture was gated under the SAME qc_ id and read Koda's OLD reject as
        # its verdict - 9 beats fell to cards unseen. A re-walked beat is never sent through the QC ferry again.
        rec = beat(dict(cfg, conveyor_rungs=ch, koda_qc_ferry=False), job, plan, s, v, round(secs_of.get(v["id"], 6.0) * 1.08 + OVERLAP, 2),
                   pool.get(v["id"]) or {}, idx, {}, log, stop, named, None, allow_pend=False)
        rec.update(qc_rewalk=True, qc_rejected_rung=rej)
        state[v["id"]] = rec; _write(sf, state); n += 1
        if save: save(plan)
    return n


TIMED_OUT = re.compile(r"timed? ?out|timeout|passed the \d+ ?s cap", re.I)


def timeout_come_back(cfg, job, plan, log=print, stop=lambda: False, save=None):
    """owner 2026-12-21 ("it timed out then you could have moved on to the next beat and revisited"): a rung that timed out on a
    beat never held up the walk; once every beat is walked, each beat that settled on a rung BELOW the one that timed out gets
    that rung once more, with twice the time. Only a fired retry of that very rung replaces the locked picture; anything else
    puts the beat back exactly as it was. Total time is capped (conveyor_timeout_revisit_min, default 15). -> beats improved."""
    job = Path(job); sf = _dir(job) / "state.json"; state = _read(sf, {})
    pool = _read(_dir(job) / "pool.json", {})
    todo = []
    for idx, (s, v) in enumerate(beats(plan)):
        rec = state.get(v["id"]) or {}
        if not rec.get("rung") or rec.get("timeout_revisited"): continue
        order = _walk_order(cfg, pool.get(v["id"]) or {}, job, v["id"], _planned(job, v["id"]))
        final = rec["rung"]; at = order.index(final) if final in order else len(order)
        timed = [t["rung"] for t in rec.get("tries") or [] if not t.get("ok") and t.get("rung") in order
                 and TIMED_OUT.search(str(t.get("why") or "")) and order.index(t["rung"]) < at]
        if timed: todo.append((idx, s, v, timed[0]))
    if not todo: return 0
    budget = float(cfg.get("conveyor_timeout_revisit_min", 15)) * 60; t0 = time.time()
    cap = float(cfg.get("conveyor_rung_secs", RUNG_CAP)) * 2
    log(f"Conveyor: timeout come-back - {len(todo)} beat(s) settled below a rung that timed out; one more try each "
        f"({cap:.0f} s per try, {budget / 60:.0f} min in all)")
    secs_of = slot_secs(cfg, job, plan, log)
    try:
        from . import director
        named = director._cast_names(job)
    except Exception:
        named = []
    better = 0
    for idx, s, v, rung in todo:
        if stop(): raise RuntimeError("cancelled")
        if time.time() - t0 > budget:
            log(f"  timeout come-back: {budget / 60:.0f} min used; the rest keep their pictures"); break
        old_v = copy.deepcopy(v); old_rec = copy.deepcopy(state.get(v["id"]) or {})
        clip = job / str(old_v.get("stock") or "") if old_v.get("stock") else None
        bak = clip.with_suffix(".revisit_bak") if clip and clip.is_file() else None
        if bak: bak.write_bytes(clip.read_bytes())
        try:
            rec = beat(dict(cfg, conveyor_rungs=[rung], conveyor_exact=True, conveyor_rung_secs=cap, koda_qc_ferry=False, koda_pend_on=False), job, plan, s, v,
                       round(secs_of.get(v["id"], 6.0) * 1.08 + OVERLAP, 2), pool.get(v["id"]) or {}, idx, {}, log, stop, named, None,
                       allow_pend=False)
        except RuntimeError:
            raise
        except Exception as e:
            rec = {"rung": "", "why": f"error: {type(e).__name__}: {str(e)[:100]}"}
        if rec.get("rung") == rung:
            rec.update(timeout_revisited=True, revisited_from=old_rec.get("rung")); state[v["id"]] = rec; better += 1
            log(f"  {v['id']}: timeout come-back - {rung} fired this time (was {old_rec.get('rung')})")
            if bak: bak.unlink(missing_ok=True)
        else:   # the retry did not land: the beat is put back exactly as it was
            v.clear(); v.update(old_v); old_rec["timeout_revisited"] = True; state[v["id"]] = old_rec
            if bak: bak.replace(clip)
            log(f"  {v['id']}: timeout come-back - {rung} did not land ({str(rec.get('why') or '')[:90]}); keeps its {old_rec.get('rung')}")
        _write(sf, state)
        if save: save(plan)
    log(f"Conveyor: timeout come-back done in {(time.time() - t0) / 60:.1f} min - {better} of {len(todo)} beat(s) improved")
    return better


def pending_revisits(job):
    return [k for k, r in _read(_dir(job) / "state.json", {}).items() if isinstance(r, dict) and r.get("revisit")]


def revisit(cfg, job, plan, log=print, stop=lambda: False, save=None):
    """owner 2026-12-14: beats that fell to the card only because another job held the GPU walk their full chain again now
    (the caller holds the GPU). -> how many were walked."""
    job = Path(job)
    sf = _dir(job) / "state.json"; state = _read(sf, {})
    todo = beats(plan)
    want = [(i, s, v) for i, (s, v) in enumerate(todo) if (state.get(v["id"]) or {}).get("revisit") not in (None, "", "koda")]
    if not want: return 0
    from . import director, story_facts, footage, gpu_lock
    gpu_lock.set_yield(None)
    cfg = story_facts.with_facts(cfg, job, log)
    t0 = time.time()
    log(f"Conveyor: the GPU is free - revisiting {len(want)} beat(s) that skipped it or kept a picture unchecked")
    pool = _read(_dir(job) / "pool.json", {})
    secs_of = slot_secs(cfg, job, plan, log)
    try: footage.ensure_vet_model(cfg, log)
    except Exception: pass
    try: named = director._cast_names(job)
    except Exception: named = []
    legal = legal_budget(cfg, job, sum(secs_of.values()))
    if legal: legal["used"] = sum(float(v.get("third_party_secs") or 0) for _, v in todo if locked(job, v, state))
    prev = {}; better = 0
    for idx, s, v in want:
        if stop(): raise RuntimeError("cancelled")
        old = state.get(v["id"]) or {}
        if old.get("revisit") == "check" and locked(job, v, state) and v.get("stock"):
            # the picture was kept without its vision check (GPU busy / check down): check the locked clip now; walk again only
            # when it fails
            vo = vo_of(plan, s, v); row = pool.get(v["id"]) or {}; shot = row.get("shot") or shot_of(v, vo); m = {}
            ok, why = check(cfg, _mid_frame(job / v["stock"], _dir(job, "work", v["id"]) / "revisit.jpg"), vo, shot, time.time() + 120,
                            old.get("rung") not in ("stage", "stylized", "stock_similar"), log, meta=m)
            if ok and not m.get("unverified"):
                old.pop("revisit", None); old.update(fit=m.get("score"), revisited=True); state[v["id"]] = old; _write(sf, state)
                log(f"  {v['id']}: checked now - kept ({str(why)[:100]})"); better += 1; continue
            if ok:   # still no vision model: the owner's rule keeps the picture; it stays marked unverified in the report
                old.pop("revisit", None); old.update(unverified=True); state[v["id"]] = old; _write(sf, state); continue
            log(f"  {v['id']}: the kept picture fails its check now ({str(why)[:100]}); the beat walks again")
        secs = round(secs_of.get(v["id"], 6.0) * 1.08 + OVERLAP, 2)
        rec = beat(cfg, job, plan, s, v, secs, pool.get(v["id"]) or {}, idx, prev, log, stop, named, legal)
        rec["revisited"] = True; rec.pop("revisit", None)
        state[v["id"]] = rec; better += rec["rung"] != "card"
        _write(sf, state)
        if save: save(plan)
    try: footage.unload_vet_model(cfg)
    except Exception: pass
    log(f"Conveyor: revisit done in {(time.time() - t0) / 60:.1f} min - {better} of {len(want)} beat(s) now have a checked picture")
    return len(want)


UPGRADE_FROM = ("stylized", "custom_code", "card")   # rungs below Flow in the made chain
STILL_RUNGS = ("animated_still", "animated_still_late", "flow", "gallery")   # a still or camera-move still: a late clip replaces it


def flow_upgrade(cfg, job, plan, log=print, stop=lambda: False, save=None):
    """Grok 12-16: Flow runs only in the background, so a shot can land after its beat was locked. At end of planning (premake), a
    beat that ended BELOW Flow in the chain (stylized, card) and whose Flow picture is now on disk walks the Flow rung alone;
    when it passes, it replaces the beat, else the beat keeps what it had (plan entry restored). Never waits. -> beats upgraded."""
    from . import plan_manifest
    if plan_manifest.assemble_only():
        raise RuntimeError("flow_upgrade during assemble (plan-first: run at end of premake only)")
    if not cfg.get("flow_late_upgrade", True): return 0
    job = Path(job); sf = _dir(job) / "state.json"; state = _read(sf, {})
    fdir = job / "build" / "conveyor_flow"
    from . import imagebot_rung   # owner 12-26 ("allow more time for imagebot"): a late ImageBot picture upgrades the same way
    late_ib = lambda bid: imagebot_rung.batch_picture(cfg, job, bid) or imagebot_rung.batch_clip(cfg, job, bid)
    def _still(rec):   # owner 12-29: a landed clip that passes QC beats a still or a camera-move still
        r, why = rec.get("rung"), str(rec.get("why") or "")
        return r in STILL_RUNGS or (r in ("makers", "makers_late") and "clip" not in why.lower())
    want = [(i, s, v) for i, (s, v) in enumerate(beats(plan))
            if ((state.get(v["id"]) or {}).get("rung") in UPGRADE_FROM
                and ((fdir / f"{v['id']}.jpg").is_file() or late_ib(v["id"])))
            or (_still(state.get(v["id"]) or {}) and imagebot_rung.batch_clip(cfg, job, v["id"]))]
    if not want: return 0
    from . import story_facts
    cfg = story_facts.with_facts(cfg, job, log)
    pool = _read(_dir(job) / "pool.json", {}); secs_of = slot_secs(cfg, job, plan, log)
    log(f"Conveyor: {len(want)} late Flow / ImageBot picture(s) arrived for beats that ended on {'/'.join(UPGRADE_FROM)} - trying them")
    up, prev = 0, {}
    for idx, s, v in want:
        if stop(): raise RuntimeError("cancelled")
        old = state[v["id"]]; keep = json.loads(json.dumps(v))
        secs = round(secs_of.get(v["id"], 6.0) * 1.08 + OVERLAP, 2)
        try:
            clip_only = bool(imagebot_rung.batch_clip(cfg, job, v["id"])) and old.get("rung") not in UPGRADE_FROM
            rungs_ = (["makers"] if imagebot_rung.batch_clip(cfg, job, v["id"]) else
                      ["flow"] if (fdir / f"{v['id']}.jpg").is_file() else ["animated_still"])
            # a still / camera-move still is replaced only by the clip itself: no picture maker walks, no card is drawn
            rec = beat(dict(cfg, conveyor_rungs=rungs_, conveyor_makers_order=["imagebot_clip_only"] if clip_only else ["imagebot"]),
                       job, plan, s, v, secs, pool.get(v["id"]) or {}, idx, prev, log, stop, floor=not clip_only)
        except Exception as e:
            if str(e) == "cancelled": raise
            rec = {"rung": "error", "why": f"{type(e).__name__}: {str(e)[:120]}"}
        if rec.get("rung") in ("flow", "animated_still", "makers") and (not clip_only or str(rec.get("why") or "").startswith("ImageBot clip")):
            rec.update(upgraded_from=old.get("rung")); rec.pop("revisit", None); state[v["id"]] = rec; up += 1
            log(f"  {v['id']}: upgraded {old.get('rung')} -> {rec.get('rung')}")
        else:
            v.clear(); v.update(keep)
            log(f"  {v['id']}: late picture not used ({str(rec.get('why'))[:100]}); keeps its {old.get('rung')}")
        _write(sf, state)
    if up and save: save(plan)
    return up


def check_files(job, plan, log=print):
    """The B-roll stage under the conveyor: a file check, nothing made. -> beats whose locked file is missing."""
    job = Path(job); state = _read(_dir(job) / "state.json", {})
    todo = beats(plan); miss = [v["id"] for _, v in todo if not locked(job, v, state)]
    log(f"B-roll: file check - {len(todo) - len(miss)} of {len(todo)} picture beat(s) locked by the conveyor"
        + (f"; {len(miss)} missing ({', '.join(miss[:10])}) show the card" if miss else ""))
    return miss


def _try_text(t):
    """'makers x 300s [grok x 40s, imagebot ok 61s]': a rung's try, with the makers it walked inside it."""
    sub = t.get("sub") or []
    # job 20261221_173541: the stock rung's sub list also holds plain notes ("koda: no Koda clip ...") - a string here
    # raised TypeError in report() and threw away a whole finished conveyor walk
    inner = ", ".join(f"{u.get('rung', '?')} {'skip' if u.get('skipped') else 'ok' if u.get('ok') else 'x'} {float(u.get('secs') or 0):.0f}s"
                      if isinstance(u, dict) else str(u)[:60] for u in sub)
    return f"{t['rung']} {'ok' if t['ok'] else 'x'} {t.get('secs', 0):.0f}s" + (f" [{inner}]" if inner else "")


def report(job, plan=None):
    """build/conveyor/report.md: every beat's rung, its tries and its time."""
    job = Path(job); state = _read(_dir(job) / "state.json", {})
    rows = ["| beat | look | rung | fit | secs | slot | tries |", "|---|---|---|---|---|---|---|"]
    for bid, r in state.items():
        tr = "; ".join(_try_text(t) for t in r.get("tries") or [])
        fit = r.get("fit"); fit = "-" if fit is None else f"{fit}/3"
        rows.append(f"| {bid} | {r.get('look', '-')} | {NAMES.get(r.get('rung'), r.get('rung'))} | {fit} | {r.get('secs', 0):.0f} | {r.get('slot', 0):.1f} | {tr} |")
    (_dir(job) / "report.md").write_text("# Conveyor report\n\n" + coherence(state) + "\n\n" + "\n".join(rows) + "\n", encoding="utf-8")


def coherence(state):
    """One line: how well the pictures fit their lines, from the vision check at lock time (3 = shows what is said)."""
    fits = [r.get("fit") for r in state.values() if isinstance(r.get("fit"), int)]
    if not fits: return "Coherence: no scores recorded."
    return (f"Coherence: {sum(1 for f in fits if f >= 3)} of {len(fits)} picture(s) show what the line says, "
            f"{sum(1 for f in fits if f == 2)} the right kind of subject, {sum(1 for f in fits if f < 2)} only the mood; "
            f"average fit {sum(fits) / len(fits):.1f}/3; {sum(1 for r in state.values() if r.get('rung') == 'card')} card(s)")



# ------------------------------------------------------------------ spec 12-19 item 8: yield accounting per rung
REJECT_KEYS = ("licence", "faces", "stand_in", "subject", "provenance", "quality", "qc_absent", "unavailable", "not_applicable", "other")


def rung_yield(job):
    """Per rung over every beat's tries: attempts, fired, yield %, seconds, and why it failed split licence / faces / stand-in /
    subject / provenance / quality / unavailable / other (candidate rejections inside a try count too). Written to
    build/rung_yield.json. -> {rung: {...}}"""
    st = _read(_dir(job) / "state.json", {})
    out = {}
    for bid, rec in st.items():
        if not isinstance(rec, dict): continue
        for t in rec.get("tries") or []:
            r = out.setdefault(t.get("rung") or "?", {"attempts": 0, "fired": 0, "secs": 0.0, "landed": 0,
                                                       "rejects": {k: 0 for k in REJECT_KEYS}, "providers": {}})
            if t.get("skipped"): continue
            r["attempts"] += 1; r["secs"] += float(t.get("secs") or 0)
            if t.get("ok"):
                r["fired"] += 1
                if t.get("provider"): r["providers"][t["provider"]] = r["providers"].get(t["provider"], 0) + 1
            else:
                k = t.get("reject") or reject_class(t.get("why"))
                r["rejects"][k if k in REJECT_KEYS else "other"] += 1
            for k in t.get("rejects") or []:
                r["rejects"][k if k in REJECT_KEYS else "other"] += 1
        if rec.get("rung") in out: out[rec["rung"]]["landed"] += 1
    for r in out.values():
        r["secs"] = round(r["secs"], 1)
        r["yield_pct"] = round(100.0 * r["fired"] / r["attempts"], 1) if r["attempts"] else 0.0
        r["avg_secs"] = round(r["secs"] / r["attempts"], 1) if r["attempts"] else 0.0
    try: _write(Path(job) / "build" / "rung_yield.json", out)
    except Exception: pass
    return out


def log_yield(job, log=print):
    y = rung_yield(job)
    if not y: return y
    log("Rung yield (attempts / fired / yield / seconds / rejects licence-faces-stand_in-subject-provenance):")
    for name, r in sorted(y.items(), key=lambda kv: -kv[1]["attempts"]):
        rj = r["rejects"]
        log(f"  {name}: {r['attempts']} / {r['fired']} / {r['yield_pct']}% / {r['secs']:.0f}s (avg {r['avg_secs']}s), landed {r['landed']}; "
            f"rejects {rj['licence']}-{rj['faces']}-{rj['stand_in']}-{rj['subject']}-{rj['provenance']}"
            f" (quality {rj['quality']}, QC absent {rj['qc_absent']}, unavailable {rj['unavailable']}, n/a {rj['not_applicable']}, other {rj['other']})")
    return y
