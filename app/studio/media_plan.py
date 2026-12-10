"""The media plan: what each beat's picture should BE, decided once in the plan stage (owner 2026-12-10).

  "everything must be done in the planned stage and stock should be on top ... the only exception is fallback down the rung
  if stock failed ... don't blindly ask for stock ... if you want to show [a plane] dropping suddenly, use public data and
  show the trajectory in STAGE/atlas ... anything like a physics phenomenon, a germ spread, charts, graphics which can be
  animated don't go to koda. you be the judge"

Every beat of the Short and the explainer gets one use:
  source   - the plan's own source moment (the clip itself); stock only after it
  stock    - a real-world scene a free stock library is likely to have: stock is the FIRST rung, searched in the plan,
             asked of Muse; if it fails the walk goes down the rungs
  animate  - figures, charts, maps, trajectories, physics, spread / growth, a mechanism: STAGE / Atlas / physics first,
             never stock, never Muse
  ai       - a specific scene stock will not have and an animation would not explain: Flow / AI pictures; no stock search
One DeepSeek call judges every beat (with a stock search term for the stock beats); the hard signals (figures, physics,
process words, map / trajectory words) always win, and a beat the model could not judge gets the rule-based answer.
Written to build/media_plan.json: {"long": {bid: {...}}, "short": {bid: {...}}}."""
import json
import re
from pathlib import Path

FILE = "media_plan.json"
USES = ("source", "stock", "animate", "ai")
ANIMATE_WORDS = re.compile(
    r"\b(trajector(y|ies)|altitude|plunge[sd]?|nosedive[sd]?|free ?fall|dropp(ed|ing) \w+ (feet|metres|meters)|flight path|"
    r"route|map(s|ped)?|timeline|diagram|chart(s|ed)?|graph(s|ed)?|curve|axis|mechanism|how (it|they|this) works|"
    r"orbit(s|ing)?|gravity|momentum|velocity|acceleration|shock ?wave|chain reaction|cascade|domino|"
    r"molecule(s)?|atom(s)?|cell(s)?|germ(s)?|pathogen(s)?|epidemic|pandemic|contagio\w*|transmission)\b", re.I)
AI_RUNGS = ("asset_bible", "flow_batch", "ai_image", "grok", "meta_chain", "chatgpt_chain", "static_image", "video", "cloud",
            "marble", "local_i2v_own_frame", "wangp")
ANIM_RUNGS = ("physics_react", "blender", "threejs", "motion", "hyperframes", "studio3d", "physics", "unreal")

SYSTEM = """You plan the pictures of a narrated video, beat by beat, BEFORE anything is rendered. For every beat choose ONE use:
- "stock": a real-world scene a FREE stock-video library (Pexels, Pixabay, Archive.org, public-domain footage) very likely
  has: places, cities, buildings from outside, nature, weather, offices, devices, screens, hands, crowds, traffic, ships,
  factories, everyday actions by unnamed people. Give "query": 3-8 plain words a person would type into a stock site
  (no style words, no names of real people, no brand logos as the subject).
- "animate": the point is a process, a quantity or a movement an animation explains better than footage: figures, charts,
  comparisons, maps, routes, timelines, trajectories (a plane suddenly dropping), physics (forces, collisions, falling),
  spread or growth (a germ spreading, a market spreading), a mechanism (how a chip or a weapon works).
- "ai": a specific scene stock will not have and an animation would not explain: a particular moment, a symbolic or
  imagined image, a scene that needs the story's own setting.
Do not pick stock for a beat that needs a NAMED person (stock would put a stranger in their place) - pick "ai".
Reply with ONLY JSON: {"beats": [{"id": "...", "use": "stock|animate|ai", "query": "...", "why": "a few words"}]}"""


def hard(vo, shot=""):
    """The rule-based signals that always mean animate: figures, a physical process, physics, maps / trajectories / charts."""
    t = f"{vo or ''} {shot or ''}"
    try:
        from . import atlas_beats, physics_react
        if atlas_beats.kind(vo) or physics_react.triggered(vo): return True
    except Exception:
        pass
    return bool(ANIMATE_WORDS.search(t))


def rule(vo, shot="", named=False):
    """The answer without the model: animate on the hard signals, ai for a named person, else stock."""
    if hard(vo, shot): return "animate"
    return "ai" if named else "stock"


def _named(vo):
    try:
        from . import footage
        return bool(footage._people_from_prose(vo))
    except Exception:
        return False


def beats_of(job):
    """-> [{"id", "kind" (short|long), "vo", "shot", "queries", "source"}] for every picture beat of the job's plans."""
    job = Path(job); out = []
    try:
        sp = json.loads((job / "short" / "plan.json").read_text(encoding="utf-8"))
        for s in sp.get("sections") or []:
            if s.get("cta"): continue
            out.append({"id": s.get("id"), "kind": "short", "vo": s.get("vo") or "",
                        "shot": s.get("template_prompt") or s.get("still_prompt") or "", "queries": list(s.get("queries") or []),
                        "source": bool(s.get("source_visual"))})
    except (OSError, ValueError):
        pass
    try:
        lp = json.loads((job / "plan.json").read_text(encoding="utf-8"))
        for s in lp.get("sections") or []:
            for v in s.get("visuals") or []:
                d = v.get("director") or {}
                out.append({"id": v.get("id"), "kind": "long", "vo": d.get("vo") or v.get("vo") or "",
                            "shot": v.get("template_prompt") or v.get("prompt") or "", "queries": [],
                            "source": bool(d.get("source_allowed") and v.get("source_visual"))})
    except (OSError, ValueError):
        pass
    return [b for b in out if b["id"]]


def judge(cfg, beats, log=print):
    """-> {(kind, id): {"use", "query", "why", "by"}} for every beat. One model call; rules for whatever it misses."""
    from . import stock_exchange
    asked = [b for b in beats if not b["source"]]
    got = {}
    if asked and (cfg or {}).get("media_plan_model", True):
        user = "Beats:\n" + "\n".join(f'{b["kind"][0]}:{b["id"]} | line: {b["vo"][:220]} | shot: {b["shot"][:220]}' for b in asked)
        try:
            from .llm import LLM
            with LLM(cfg, log) as llm:
                j = llm.chat_json(SYSTEM, user + '\n\nUse the ids exactly as written before the "|" (e.g. "l:s1_4").',
                                  max_tokens=min(8000, 120 * len(asked) + 400),
                                  check=lambda j: j["beats"][0]["use"])
            for x in j.get("beats") or []:
                k = str(x.get("id") or "")
                if ":" in k and str(x.get("use")) in ("stock", "animate", "ai"):
                    kk, bid = k.split(":", 1)
                    got[("short" if kk.strip().lower().startswith("s") else "long", bid.strip())] = x
        except Exception as e:
            if str(e) in ("stopped", "cancelled"): raise
            log(f"  media plan: the model could not judge the beats ({' '.join(str(e).split())[:100]}); rules decide")
    out = {}
    for b in beats:
        key = (b["kind"], b["id"])
        if b["source"]:
            out[key] = {"use": "source", "why": "the plan's source moment", "by": "plan"}; continue
        m = got.get(key) or {}
        use, by = (str(m.get("use")), "model") if m else (rule(b["vo"], b["shot"], _named(b["vo"])), "rules")
        if hard(b["vo"], b["shot"]) and use != "animate":
            use, by = "animate", "rules (figures / physics / process)"   # the hard signals always win
        if use == "stock" and _named(b["vo"]) and not m:
            use = "ai"
        q = stock_exchange.compact(str(m.get("query") or "")) if use == "stock" else ""
        if use == "stock" and not q:
            q = stock_exchange.compact(b["queries"][0] if b["queries"] else b["shot"]) or stock_exchange.compact(b["vo"])
        out[key] = {"use": use, "query": q, "why": str(m.get("why") or "")[:120], "by": by}
    return out


FRAMINGS = ["Close-up detail of", "Low angle looking up at", "Aerial view from high above of", "Tracking shot alongside",
            "Eye-level medium shot of", "Wide establishing shot of"]
LEAD = re.compile(r"^\s*((establishing|extreme|wide|medium|close|tight|tracking|dolly|aerial|overhead|low|high|eye)[\w -]{0,30}?"
                  r"(shot|view|angle|close-up|closeup)( from [\w ]{1,20}?)?( of| at| alongside| on)?|close-?up( detail)?( of| on)?)\s+", re.I)


def _norm(t):
    return " ".join(re.findall(r"[a-z0-9]+", LEAD.sub("", str(t or "").lower())))[:160]


def dedupe_shots(job, log=print):
    """2026-12-10 Nvidia Short b8 / b10: the script gave two beats the same shot prompt word for word, so Grok drew one harbor
    twice. A shot that repeats an earlier beat's (same words once the framing is set aside) gets another framing. -> rewrites"""
    from .pipeline import Job
    j = Job(job); n = 0
    for kind, load, save in (("short", j.short_plan, j.save_short_plan), ("long", j.plan, j.save_plan)):
        try: p = load()
        except Exception: continue
        seen, changed = {}, False
        items = ([s for s in p.get("sections") or [] if not s.get("cta")] if kind == "short"
                 else [v for s in p.get("sections") or [] for v in s.get("visuals") or []])
        for it in items:
            for field in ("template_prompt", "still_prompt", "prompt"):
                t = it.get(field)
                if not t: continue
                k = (field, _norm(t))
                if k[1] and k in seen:
                    used = LEAD.match(t).group(0).strip().lower() if LEAD.match(t) else ""
                    alt = next(f for f in FRAMINGS[seen[k] % len(FRAMINGS):] + FRAMINGS if f.lower() not in used)
                    body = LEAD.sub("", t, count=1).strip()
                    it[field] = f"{alt} {body[0].lower() + body[1:] if body else body}"
                    seen[k] += 1; changed = True; n += 1
                    log(f"  media plan: {it.get('id')} had the same shot as an earlier beat - now '{it[field][:70]}'")
                else:
                    seen.setdefault(k, 1)
        if changed: save(p)
    return n


def route(cfg, job, log=print):
    """The director's routing (which beats are the source moment, each slot's own line) done in the plan, for both plans; the
    walks later get the same answers from its cache (director_routes.json, same narration -> same fingerprint)."""
    from . import director
    from .pipeline import Job
    j = Job(job)
    for kind, load, save in (("short", j.short_plan, j.save_short_plan), ("long", j.plan, j.save_plan)):
        try:
            p = load()
        except Exception:
            continue
        try:
            director.route_plan(job, p, cfg, log, kind=kind); save(p)
        except Exception as e:
            if str(e) in ("stopped", "cancelled"): raise
            log(f"  media plan: {kind} routing not done ({str(e)[:100]}); beats judged without it")


def plan(cfg, job, log=print):
    """Judge every beat once and write build/media_plan.json. -> {"long": {...}, "short": {...}} (kept on a resume)."""
    job = Path(job); p = job / "build" / FILE
    try:
        have = json.loads(p.read_text(encoding="utf-8"))
        if have.get("long") or have.get("short"): return have
    except (OSError, ValueError):
        pass
    route(cfg, job, log)
    dedupe_shots(job, log)
    beats = beats_of(job)
    if not beats: return {}
    j = judge(cfg, beats, log)
    mp = {"long": {}, "short": {}}
    for (kind, bid), e in j.items(): mp[kind][bid] = e
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(mp, indent=1, ensure_ascii=False), encoding="utf-8")
    from collections import Counter
    for kind in ("short", "long"):
        c = Counter(e["use"] for e in mp[kind].values())
        if c: log(f"Media plan ({'Short' if kind == 'short' else 'explainer'}): " + ", ".join(f"{n} {u}" for u, n in c.most_common()))
    return mp


def use(job, kind, bid):
    """-> the beat's planned entry {"use", "query", ...} or None (no media plan: the older order applies)."""
    try:
        mp = json.loads((Path(job) / "build" / FILE).read_text(encoding="utf-8"))
        return (mp.get("short" if kind == "short" else "long") or {}).get(bid)
    except (OSError, ValueError):
        return None


def order(names, text=None, entry=None):
    """A beat's rung chain in the planned order. stock: stock FIRST. animate: the
    animation rungs before every AI picture, no stock. ai: no stock. source: stock right after the source. No plan: the
    older rule (rung_walk.stock_early)."""
    from . import rung_walk
    names = list(names)
    u = (entry or {}).get("use")
    if not u: return rung_walk.stock_early(names, text)
    if u in ("animate", "ai"):
        names = [n for n in names if n != "stock"]
        if u == "animate":
            anim = [n for n in names if n in ANIM_RUNGS]
            ai_at = [i for i, n in enumerate(names) if n in AI_RUNGS]
            if anim and ai_at and names.index(anim[0]) > ai_at[0]:
                rest = [n for n in names if n not in anim]
                at = ai_at[0]
                names = rest[:at] + anim + rest[at:]
        return names
    names = [n for n in names if n != "stock"]
    at = 0
    if u == "source":   # the source moment first, stock right after it
        while at < len(names) and names[at] in ("source", "snapshot"): at += 1
    names.insert(at, "stock")   # a stock beat: stock on top
    return names
