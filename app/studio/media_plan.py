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
AI_RUNGS = ("asset_bible", "flow_batch", "ai_image", "grok", "imagebot", "meta_chain", "chatgpt_chain", "static_image", "video", "cloud",
            "marble", "local_i2v_own_frame", "wangp")
ANIM_RUNGS = ("physics_react", "blender", "threejs", "motion", "hyperframes", "studio3d", "physics", "unreal")

SYSTEM = """You plan the pictures of a narrated video, beat by beat, BEFORE anything is rendered. Real moving footage is the
first choice (Tariq, 2026-12-19: stock video first; an AI still only where stock does not fit). For every beat choose ONE use:
- "stock" (the DEFAULT, most beats): any beat that real moving footage could show - places, buildings, rooms, offices,
  devices, screens, objects, landscapes, animals, ships, factories, vehicles, weather, water, real people doing real things,
  news-type events, a person's small action or emotion. Licence-free footage from ANY source counts (the licence is
  checked, not the site); licensed footage of real people is fine.
  Give "query": 2-5 plain SUBJECT words a person would type into a stock site ("mule mountain trail", "empty congress
  chamber") - the subject, not a cinematic shot description: no camera words, no style or mood words, no logos.
- "ai": ONLY where stock will not have it: an imagined or symbolic image, a specific invented scene, something never
  filmed (history before film, the inside of a body, the future), or a picture that must show an exact detail of THIS
  story that generic footage cannot. (Stock stays its backup if the picture fails.)
- "animate": the point is a process, a quantity or a movement an animation explains better than footage: figures, charts,
  comparisons, maps, routes, timelines, trajectories (a plane suddenly dropping), physics (forces, collisions, falling),
  spread or growth (a germ spreading, a market spreading), a mechanism (how a chip or a weapon works).
A beat whose picture should SHOW a known real person (they act or speak in this line; not a figures beat, not a line that
merely mentions them): "stock" with "person": their full name and a query of the name plus the context ("Jensen Huang
speaking at a keynote") - real free / public-domain footage of them, never a drawn lookalike. Otherwise "person": "".
Reply with ONLY JSON: {"beats": [{"id": "...", "use": "stock|animate|ai", "query": "...", "person": "", "why": "a few words"}]}"""


def hard(vo, shot=""):
    """The rule-based signals that always mean animate: figures, a physical process, physics, maps / trajectories / charts."""
    t = f"{vo or ''} {shot or ''}"
    try:
        from . import atlas_beats, physics_react
        if atlas_beats.kind(vo) or physics_react.triggered(vo): return True
    except Exception:
        pass
    return bool(ANIMATE_WORDS.search(t))


# owner 2026-12-10 ("a lot of media could easily be gotten with google flow batch. make stock calls only if it makes sense.
# like people, news, not easily animatable"): what real footage does better than a generated picture
STOCK_WORDS = re.compile(r"\b(crowds?|protest\w*|rall(?:y|ies)|demonstrat\w*|march(?:es|ers)?|workers?|traders?|trading floor|"
                         r"commuters?|shoppers?|passengers?|soldiers?|troops|police|firefighters?|rescue\w*|refugees?|voters?|"
                         r"press (?:pack|conference)|reporters?|hearing|riot\w*|strike|disaster|flood\w*|earthquake|wildfire|"
                         r"fire|storm\w*|hurricane|tornado|traffic|sports?|stadium|launch(?:es|ed)?|evacuat\w*|"
                         r"cough\w*|sneez\w*|cry(?:ing)?|cries|tears|laugh\w*|hug\w*|yawn\w*|exhausted|patients?)\b", re.I)


PEOPLE = re.compile(r"\b(man|men|woman|women|person|people|child(?:ren)?|kids?|boy|girl|family|couple|journalists?|"
                    r"businessm[ae]n|businesswom[ae]n|businesspeople|executives?|politicians?|officials?|doctors?|nurses?|"
                    r"students?|teachers?|engineers?|farmers?|drivers?|pilots?|speakers?|audience|staff|employees?|face|hands?)\b", re.I)


def needs_real(text):
    """owner 2026-12-10: real footage beats a Flow picture only for people, news / real events or hard-to-generate motion."""
    return bool(STOCK_WORDS.search(text or "") or PEOPLE.search(text or ""))


def rule(vo, shot="", named=False, stock_first=True):
    """The answer without the model: animate on the hard signals; otherwise stock (Tariq 2026-12-19: stock video first) -
    with stock_first off, the older rule: stock only for real people / news / hard-to-generate motion, else ai."""
    if hard(vo, shot): return "animate"
    if named or stock_first: return "stock"   # owner 2026-12-10: a known person shown -> real free footage of them
    return "stock" if STOCK_WORDS.search(f"{vo or ''} {shot or ''}") else "ai"


def subject_query(q, words=5):
    """A stock query is the subject in a few plain words, never a cinematic description (the fit gate's main reject)."""
    from . import stock_exchange
    q = stock_exchange.compact(q or "")
    q = re.sub(r"\b(cinematic|shot|footage|video|clip|close[- ]?up|wide|aerial|drone|slow motion|4k|hd|golden hour|moody|"
               r"dramatic|establishing|tracking|low angle|high angle|bokeh|shallow depth of field)\b", " ", q, flags=re.I)
    return " ".join(q.split()[:words])


_NOT_NAME = re.compile(r"^(the|a|an|but|and|or|so|if|when|then|even|our|his|her|their|this|that|these|those|host|mr|mrs|ms|"
                       r"after|before|while|since|now|here|there|why|how|what|who|in|on|at|of|for|by|with|from)$", re.I)
_ORG_WORD = re.compile(r"\b(united|states|times|journal|street|ministry|house|union|nations|government|bank|inc|corp|"
                       r"october|november|december|january|february|march|april|june|july|august|september|dutch|chinese|"
                       r"american|european|financial|wall|congress|senate|white|county|city|university|act|control|controls|"
                       r"reform|export|bill|law|committee|agency|department|administration|council|court|party|news|post|"
                       r"media)\b", re.I)
# Grok 12-16 (job 20261216_141425 took "South America, Formula One, Nine Gs, Gulf Coast" for people): places, compass words,
# geography and number words are never part of a person's name
_PLACE_WORD = re.compile(r"^(?:north|south|east|west|central|northern|southern|eastern|western|upper|lower|new|gulf|coast|"
                         r"ocean|sea|bay|river|lake|mountains?|island|islands|valley|desert|forest|park|canyon|peninsula|"
                         r"america|americas|africa|asia|europe|australia|antarctica|arctic|atlantic|pacific|caribbean|"
                         r"mexico|canada|andes|amazon|formula|grand|prix|cup|league|world|one|two|three|four|five|six|"
                         r"seven|eight|nine|ten|hundred|thousand|million|g|gs|mph|km)$", re.I)


_TITLE = re.compile(r"^(?:(?:former|then|us|u\.s\.|vice|deputy)\s+)*(?:president|senator|sen|congressman|congresswoman|"
                    r"representative|rep|governor|gov|secretary|minister|ceo|chairman|chair|founder|dr|prof|professor|judge|"
                    r"justice|general|gen|ambassador|mr|mrs|ms|host)\b\.?\s*", re.I)


def strip_title(name):
    """'Senator Raphael Warnock' -> 'Raphael Warnock'; 'Congressman Meeks' -> 'Meeks' (then too short to be a name)."""
    n = (name or "").replace(".", " ").strip()
    while True:
        m = _TITLE.match(n)
        if not m or not m.group(0): return " ".join(n.split())
        n = n[m.end():]


def real_name(name, vo=""):
    """A person's name, not a capitalised phrase: 2-4 capitalised words, no sentence-opening word ("The Wall", "Even
    China", "When Huang"), no institution / month / nationality, and the surname is in the line."""
    w = strip_title(name).split()
    if not 2 <= len(w) <= 4 or not all(x[:1].isupper() for x in w): return False
    if _NOT_NAME.match(w[0]) or any(_ORG_WORD.search(x) for x in w): return False
    if any(_PLACE_WORD.match(x.strip(",.;:'\u2019s")) or _PLACE_WORD.match(x) for x in w): return False
    return not vo or w[-1].lower() in vo.lower()


def _names(vo):
    try:
        from . import footage
        return list(dict.fromkeys(footage._people_from_prose(vo or "")))
    except Exception:
        return []


def _named(vo):
    try:
        from . import footage
        return any(real_name(n, vo) for n in footage._people_from_prose(vo))   # a place is not a person (Grok 12-16)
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
        stock_first = bool((cfg or {}).get("stock_first", True))
        use, by = (str(m.get("use")), "model") if m else (rule(b["vo"], b["shot"], _named(b["vo"]), stock_first), "rules")
        if hard(b["vo"], b["shot"]) and use != "animate":
            use, by = "animate", "rules (figures / physics / process)"   # the hard signals always win
        # owner 2026-12-10: "for known persons especially use stock requests ... we DO want real person provided it is in
        # context, uses free media and we don't modify it" - a named person's beat asks for real free footage of them
        # the model says whether the beat SHOWS a known person (a name merely mentioned is not enough); rules only without it
        person = str(m.get("person") or "").strip() if m else next(iter(_names(b["vo"])), "")
        if not real_name(person, b["vo"]): person = ""
        if person and use != "animate":
            use = "stock"
        else:
            person = ""
        q = subject_query(str(m.get("query") or "")) if use == "stock" else ""
        if use == "stock" and not q:
            q = subject_query(b["queries"][0] if b["queries"] else b["shot"]) or subject_query(b["vo"])
        if person and person.split()[-1].lower() not in q.lower():
            q = f"{person} {stock_exchange.compact(b['vo'])}".strip()   # the person in the line's own context
        if use == "stock" and not person and not stock_first and not needs_real(f"{q} {b['shot']}"):   # older rule (stock_first off)
            use, q, by = "ai", "", by + "; no people / news / hard motion -> Flow"
        out[key] = {"use": use, "query": q, "why": str(m.get("why") or "")[:120], "by": by}
        if person: out[key]["person"] = person
    return out


FRAMINGS = ["Close-up detail of", "Low angle looking up at", "Aerial view from high above of", "Tracking shot alongside",
            "Eye-level medium shot of", "Wide establishing shot of"]
LEAD = re.compile(r"^\s*(?:an? )?((establishing|extreme|wide|medium|close|tight|tracking|dolly|aerial|overhead|low|high|eye)[\w -]{0,30}?"
                  r"(shot|view|angle|close-up|closeup)( (shot|view))?( from [\w ]{1,20}?)?( looking (up|down))?( of| at| alongside| on)?"
                  r"|close-?up( detail)?( of| on)?|close(?:-?up)? detail( of| on)?"
                  r"|(?:extreme )?macro(?: photograph| photo| shot| view)?( of)?)\s+", re.I)   # 12-16: "close detail of" stacked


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
            said = False   # 12-16: one log line per beat, not one per prompt field
            for field in ("template_prompt", "still_prompt", "prompt"):
                t = it.get(field)
                if not t: continue
                k = (field, _norm(t))
                if k[1] and k in seen:
                    used = LEAD.match(t).group(0).strip().lower() if LEAD.match(t) else ""
                    # 2026-12-10 ($40 Trillion Short): every repeat became "Low angle looking up at" (always index 1) - a
                    # wide-angle lean on five Treasury shots, and "low angle looking up at view of" where the old framing was
                    # only half stripped. The framing now rotates by beat and never repeats the shot's own angle.
                    free = [f for f in FRAMINGS if f.lower().split()[0] not in used] or FRAMINGS
                    alt = free[(seen[k] - 1) % len(free)]   # 1st repeat, 2nd repeat ... each its own framing
                    body = LEAD.sub("", t, count=1).strip()
                    it[field] = f"{alt} {body[0].lower() + body[1:] if body else body}"
                    seen[k] += 1; changed = True; n += 1
                    if not said: log(f"  media plan: {it.get('id')} had the same shot as an earlier beat - now '{it[field][:70]}'")
                    said = True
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


PEOPLE_SYSTEM = """A narrated video wants REAL free / public-domain footage of the known people it is about (never drawn
lookalikes). For each beat below decide whether its picture should SHOW one of the listed people: yes when that person acts,
speaks, is quoted or is the subject of this line; no when they are only mentioned in passing or the line is about something
else. For a yes give "person" (exactly as listed) and "query": the name plus the context of this line ("Jensen Huang
speaking at a keynote", "Donald Trump at a White House press event"). Reply with ONLY JSON:
{"beats": [{"id": "...", "person": "" , "query": ""}]}"""


SPEAKER_ROLE = re.compile(r"\b(host|guest|interviewee|co-?host)\b"
                          r"|\b(speaker|presenter|narrator)\b.*\b(this|the) (video|episode|show|podcast|interview)\b", re.I)


def source_speakers(job):
    """2026-12-16 (job 20261215_232549 asked Koda for, and vetted 18 photos of, the source's own guest): the people the
    SOURCE video shows - the fact sheet's host / guest, and the names in the source title ("... | Dr Jeremiah Johnston").
    Their real footage is the source itself; never search, request or draw them. -> set of names (titles stripped)."""
    job = Path(job); out = set()
    try:
        facts = json.loads((job / "story_facts.json").read_text(encoding="utf-8"))
        for c in facts.get("cast") or []:
            if not SPEAKER_ROLE.search(str(c.get("role") or "")): continue
            a = strip_title(str(c.get("appearance") or "").split(":", 1)[0])
            m = re.match(r"((?:[A-Z][a-z]+\s+){1,3}[A-Z][a-z]+)", a)
            if m: out.add(m.group(1))
    except (OSError, ValueError):
        pass
    try:
        title = str(json.loads((job / "state.json").read_text(encoding="utf-8")).get("title") or "")
        for part in re.split(r"[|–—:]| - | with | ft\.? | feat\.? ", title):
            n = strip_title(part.strip())
            if real_name(n): out.add(n)
    except (OSError, ValueError):
        pass
    return out


def is_source_speaker(name, speakers):
    """Same person: surnames match and, when both have a first name, the first initials agree (Jeremy ~ Jeremiah);
    a bare surname ("Johnston said") matches on the surname. A cited scholar sharing the guest's surname is kept."""
    w = strip_title(name or "").split()
    if not w: return False
    for s in speakers:
        sw = s.split()
        if not sw or w[-1].lower() != sw[-1].lower(): continue
        if len(w) == 1 or len(sw) == 1 or w[0][0].lower() == sw[0][0].lower(): return True
    return False


def cast_names(job, beats):
    """The known people of the story: the fact sheet's named cast, plus full names the lines use (checked as names)."""
    names = []
    try:
        facts = json.loads((Path(job) / "story_facts.json").read_text(encoding="utf-8"))
        for c in facts.get("cast") or []:
            a = str(c.get("appearance") or "")
            if ":" in a and "host" not in str(c.get("role") or "").lower(): names.append(strip_title(a.split(":", 1)[0]))
    except (OSError, ValueError):
        pass
    for b in beats:
        names += [strip_title(n) for n in _names(b["vo"]) if real_name(n, b["vo"])]
    # the source's own speaker ("Host Cyrus Janssen", "on his show"): the source video IS their real footage
    allvo = " ".join(b["vo"] for b in beats).lower()
    hosts = {n for n in names if re.search(rf"\bhost\s+{re.escape(n.lower())}|{re.escape(n.split()[-1].lower())}'s (?:show|channel|video)", allvo)}
    hosts |= source_speakers(job)
    return [n for n in dict.fromkeys(strip_title(x) for x in names) if real_name(n) and not is_source_speaker(n, hosts)]


def people_pass(cfg, job, beats, j, log=print):
    """owner 2026-12-10 ("for known persons especially use stock requests ... we DO want real person provided it is in
    context, uses free media and we don't modify it"): the one-call judge follows each beat's (people-free) shot prompt, so
    a second, small call looks only at the beats that mention a known person. Changes j in place. Never raises."""
    try:
        names = cast_names(job, beats)
        if not names or not (cfg or {}).get("media_plan_model", True): return
        surn = {n: n.split()[-1].lower() for n in names}
        cand = [b for b in beats if not b["source"] and (j.get((b["kind"], b["id"])) or {}).get("use") != "animate"
                and any(re.search(rf"\b{re.escape(sn)}", b["vo"].lower()) for sn in surn.values())]
        if not cand: return
        user = ("People: " + "; ".join(names) + "\nBeats:\n" +
                "\n".join(f'{b["kind"][0]}:{b["id"]} | {b["vo"][:260]}' for b in cand))
        from .llm import LLM
        with LLM(cfg, log) as llm:
            ans = llm.chat_json(PEOPLE_SYSTEM, user, max_tokens=min(4000, 60 * len(cand) + 300))
        n = 0
        for x in ans.get("beats") or []:
            k = str(x.get("id") or ""); who = str(x.get("person") or "").strip()
            who = strip_title(who)
            if ":" not in k or who not in names: continue
            kk, bid = k.split(":", 1); key = ("short" if kk.strip().lower().startswith("s") else "long", bid.strip())
            b = next((b for b in cand if (b["kind"], b["id"]) == key), None)
            if not b or surn[who] not in b["vo"].lower(): continue
            from . import stock_exchange
            q = stock_exchange.compact(str(x.get("query") or "")) or who
            if surn[who] not in q.lower(): q = f"{who} {q}"
            j[key] = dict(j.get(key) or {}, use="stock", person=who, query=q, by="people pass")
            n += 1
        log(f"  media plan: {n} beat(s) show a known person" + (f" - real free footage asked by name ({', '.join(names)[:120]})" if n
            else f" (name candidates, none confirmed: {', '.join(names)[:120]})"))
    except Exception as e:
        if str(e) in ("stopped", "cancelled"): raise
        log(f"  media plan: people pass skipped ({' '.join(str(e).split())[:100]})")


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
    source_preflight(cfg, job, beats, log)
    j = judge(cfg, beats, log)
    people_pass(cfg, job, beats, j, log)
    mp = {"long": {}, "short": {}}
    for (kind, bid), e in j.items(): mp[kind][bid] = e
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(mp, indent=1, ensure_ascii=False), encoding="utf-8")
    from collections import Counter
    for kind in ("short", "long"):
        c = Counter(e["use"] for e in mp[kind].values())
        if c: log(f"Media plan ({'Short' if kind == 'short' else 'explainer'}): " + ", ".join(f"{n} {u}" for u, n in c.most_common()))
    return mp


PREFLIGHT = "rung_preflight.json"


def source_preflight(cfg, job, beats=None, log=print):
    """Tariq 2026-12-19 (Dec 15-19: the source rung landed 0 of 32 with no word why): decide at planning whether the source
    rung can land anything, and say so - "RUNG OFF at planning: source (reason)" - never a silent zero at render time.
    Writes build/rung_preflight.json {"source": {"on", "planned", "beats", "reason"}} and plants a revisit flag when off."""
    job = Path(job)
    beats = beats if beats is not None else beats_of(job)
    try: meta = json.loads((job / "src" / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError): meta = {}
    planned = sum(1 for b in beats if b.get("source"))
    try:
        from . import source_visuals as sv
        own = sv.own(job); budget = sv.max_uses(dict(cfg or {}, **({"_own_footage": True} if own else {})), job=job)
    except Exception:
        own, budget = False, 1
    reason = ""
    if not (cfg or {}).get("source_visuals", True): reason = "source_visuals is off in settings"
    elif not own and not str(meta.get("webpage_url") or meta.get("url") or "").strip() and not any((job / "src").glob("*.mp4")):
        reason = "this job has no source video (topic/text job)"
    elif not budget: reason = "source excerpt budget is 0"
    elif not planned:
        held = 0
        for p in ("plan.json",):
            try:
                for s in json.loads((job / p).read_text(encoding="utf-8")).get("sections") or []:
                    held += sum(1 for v in s.get("visuals") or [] if v.get("source_visual")
                                and not (v.get("director") or {}).get("source_allowed"))
            except (OSError, ValueError):
                pass
        reason = (f"the director kept 0 source moments ({held} cued moments held back by the evidence-only rule)" if held
                  else "no beat has a source moment cued in the plan")
    rec = {"on": not reason, "planned": planned, "beats": len(beats), "reason": reason}
    try:
        p = job / "build" / PREFLIGHT
        have = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
        have["source"] = rec
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(have, indent=1, ensure_ascii=False), encoding="utf-8")
    except (OSError, ValueError):
        pass
    if reason:
        log(f"RUNG OFF at planning: source ({reason}) - its beats go straight to stock; not counted as source failures")
        try:
            from . import revisit
            revisit.plant(job, stage="plan", rung="source", failure_class="rung_off_at_planning", reason=reason)
        except Exception:
            pass
    else:
        log(f"Source rung on at planning: {planned} of {len(beats)} beats have a source moment")
    return rec


def rung_off(job, rung):
    """-> the planning preflight's reason the rung is off for this job, or ""."""
    try: return str((json.loads((Path(job) / "build" / PREFLIGHT).read_text(encoding="utf-8")).get(rung) or {}).get("reason") or "")
    except (OSError, ValueError): return ""


def planned_use(job, kind, bid):
    """-> the beat's planned use as a string ("stock", "animate", "ai", ...) or None. Grok 12-16: compare THIS to a string, never
    use() itself (director compared the dict to "animate", so the check was always True)."""
    return (use(job, kind, bid) or {}).get("use")


def use(job, kind, bid):
    """-> the beat's planned entry {"use", "query", ...} or None (no media plan: the older order applies)."""
    try:
        mp = json.loads((Path(job) / "build" / FILE).read_text(encoding="utf-8"))
        return (mp.get("short" if kind == "short" else "long") or {}).get(bid)
    except (OSError, ValueError):
        return None


def order(names, text=None, entry=None):
    """A beat's rung chain in the planned order. stock: stock FIRST. animate: the
    animation rungs before every AI picture, no stock. ai: the AI picture rungs (Flow batch) first, stock right after them
    as their backup. source: stock right after the source. No plan: the
    older rule (rung_walk.stock_early)."""
    from . import rung_walk
    names = list(names)
    u = (entry or {}).get("use")
    if not u: return rung_walk.stock_early(names, text)
    if u == "ai":   # owner 2026-12-10: the Flow batch / AI pictures first; stock only as their backup, before cards
        had = "stock" in names
        names = [n for n in names if n != "stock"]
        if had:
            ai_at = [i for i, n in enumerate(names) if n in AI_RUNGS]
            at = ai_at[-1] + 1 if ai_at else next((i for i, n in enumerate(names) if n in ("motion", "pattern", "card")), len(names))
            names.insert(at, "stock")
        return names
    if u == "animate":
        names = [n for n in names if n != "stock"]
        if True:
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
