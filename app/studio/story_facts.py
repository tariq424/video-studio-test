"""Story facts (owner, 2026-11-30): every picture the ladder makes or picks has to stay true to the story.

The Flydubai video showed a crashed airliner (the plane landed safely), a woman pilot (the story has two men), European faces and
an Airbus flight deck (a Boeing 737-800). Each prompt only saw its own line, so "the crash team must determine" became wreckage.

Once per job the script AI reads the script and the source notes and writes a short fact sheet (job/story_facts.json):
  cast     - the people of the story: role, sex, origin/look as the source states it (never guessed)
  vehicles - the exact make/model/livery of every vehicle, aircraft or vessel, and its interior when one is shown
  places   - where it happens
  outcome  - what happened in the end
  never    - things a picture must never show because they did NOT happen (a crash, wreckage, a fire, a death...)
The sheet is editable: change the file and every later beat (and a Resume) uses it.

`line(cfg, job)` is the one-paragraph form that goes into every AI picture prompt (ChatGPT, Gemini, Flow batch), the stock
relevance judge and the render gate's vision check."""
import json
import re
from pathlib import Path

ASK = """You write a FACT SHEET for the picture team of a news video. Every picture they make must stay true to it.
Order of trust (owner, 2026-11-30: the first video said the pilots were Ukrainian and Russian; later reporting and our own
fact-checked script said Indian and Omani, from Muscat - the pictures must follow the later, checked facts):
  1. the LATEST verified reporting on this story (search the web for it: the people's nationality / origin, the exact
     vehicle or aircraft model and livery, what happened in the end);
  2. our script (already fact-checked against later reporting);
  3. the story's subjects list;
  4. the original source video, which may be early, wrong or a rough machine transcript.
When they disagree, the higher one wins. Never guess a nationality, sex or model nobody states (he/his = a man).

Story: {title}

Script:
{script}

Story subjects (names, vehicles, places): {subjects}

Source notes (the original video's transcript, possibly a rough machine transcript in another language):
{source}

Reply with JSON only:
{{"cast": [{{"role": "captain", "sex": "man|woman|unknown", "origin": "nationality or ethnicity as the source states it, else ''",
            "look": "age, uniform or clothing if stated, else ''",
            "appearance": "for a NAMED real person (a public figure): how they are known to look - skin tone, hair, age,
                           build, typical dress (e.g. 'white man in his late 70s, blond swept-back hair, heavy build, dark
                           suit and long red tie'); else ''"}}],
  "count_people": "how many people are central to the story, e.g. 'two pilots' (or '')",
  "looks": "one line for a picture maker on how the central people look, from their origin, e.g. 'the captain is an Indian
            man and the first officer an Omani man, both in flydubai pilot uniforms' (or '')",
  "vehicles": ["exact make, model and livery (e.g. 'flydubai Boeing 737-800, white with a blue and orange tail')"],
  "interiors": ["what the inside looks like when shown (e.g. 'a Boeing 737 flight deck: two control yokes, not side-sticks')"],
  "places": ["where it happens"],
  "outcome": "what happened in the end, one sentence",
  "never": ["short phrases for EVENTS or objects a picture must NEVER show because they did not happen, e.g. for a plane
            story 'plane crash', 'wreckage' or 'a woman pilot' when both pilots are men; 'a knife' when no weapon was confirmed.
            Only things THIS story could wrongly be shown with: nothing from another kind of story. An empty list is fine.
            Never a place, building, product or object the story TALKS ABOUT (a data center, a server rack, a factory, a
            phone): pictures that illustrate what the narration discusses are wanted. Never style rules (faces, uniforms,
            angles) and never opinions or unconfirmed claims"]}}"""

_CACHE = {}


def _script(job):
    job = Path(job)
    for f in ("plan.json", "short/plan.json"):
        p = job / f
        try:
            plan = json.loads(p.read_text(encoding="utf-8"))
            return " ".join(str(s.get("vo") or "") for s in plan.get("sections", []))[:6000]
        except (OSError, ValueError, AttributeError):
            continue
    return ""


def _source(job):
    src = Path(job) / "src"
    parts = []
    for f in ("notes.txt", "transcript.txt"):
        try: parts.append((src / f).read_text(encoding="utf-8", errors="ignore")[:4000])
        except OSError: pass
    try:
        meta = json.loads((src / "meta.json").read_text(encoding="utf-8"))
        parts.insert(0, f"Title: {meta.get('title', '')}. {str(meta.get('description') or '')[:800]}")
    except (OSError, ValueError):
        pass
    return "\n".join(parts)[:7000]


def _title(job):
    try: return str(json.loads((Path(job) / "state.json").read_text(encoding="utf-8")).get("title") or "")
    except (OSError, ValueError): return ""


def _subjects(job):
    try:
        ents = json.loads((Path(job) / "entities.json").read_text(encoding="utf-8")) or []
        return "; ".join(f"{e.get('name')} ({e.get('kind')})" for e in ents if e.get("name"))[:800]
    except (OSError, ValueError, AttributeError):
        return ""


def _clean(j):
    if not isinstance(j, dict): return {}
    out = {}
    cast = []
    for c in j.get("cast") or []:
        if not isinstance(c, dict): continue
        cast.append({k: re.sub(r"\s+", " ", str(c.get(k) or "")).strip()[:(160 if k == "appearance" else 80)]
                     for k in ("role", "sex", "origin", "look", "appearance")})
    out["cast"] = cast[:8]
    for k in ("vehicles", "interiors", "places", "never"):
        v = j.get(k) or []
        if isinstance(v, str): v = [v]
        out[k] = [re.sub(r"\s+", " ", str(x)).strip()[:140] for x in v if str(x).strip()][:8]
    for k in ("outcome", "count_people", "looks"):
        out[k] = re.sub(r"\s+", " ", str(j.get(k) or "")).strip()[:320]
    return out


def load(cfg, job, log=print):
    """-> the fact sheet dict ({} when it can't be made). Made once per job, kept in job/story_facts.json."""
    if not job or not (cfg or {}).get("story_facts_on", True): return {}
    f = Path(job) / "story_facts.json"
    key = str(f)
    try:
        mt = f.stat().st_mtime_ns
        if key in _CACHE and _CACHE[key][0] == mt: return _CACHE[key][1]
        facts = _clean(json.loads(f.read_text(encoding="utf-8")))
        _CACHE[key] = (mt, facts)
        return facts
    except (OSError, ValueError):
        pass
    script, source = _script(job), _source(job)
    if not script and not source: return {}
    try:
        from .llm import LLM
        ask = ASK.format(script=script or "(not written yet)", source=source or "(none)", title=_title(job) or "(untitled)",
                         subjects=_subjects(job) or "(none)")
        with LLM(cfg, log, lambda: False) as llm:
            try:   # the latest reporting first (DeepSeek's own web search); without it, the script and source alone
                j = llm.chat_json("You are a careful fact checker. Reply with JSON only.", ask, max_tokens=1200,
                                  web=(cfg or {}).get("story_facts_web", True) and llm.provider == "deepseek")
            except Exception as e:
                log(f"  story facts: web check unavailable ({str(e)[:80]}); from the script and source only")
                j = llm.chat_json("You are a careful fact checker. Reply with JSON only.", ask, max_tokens=1200)
        facts = _clean(j)
        facts["never"] = never_events(facts.get("never"), script, about=" ".join(
            [str(source or ""), str(_title(job) or ""), json.dumps({k: v for k, v in facts.items() if k != "never"}, ensure_ascii=False)]))
        facts = real_looks(cfg, facts, log)
    except Exception as e:
        log(f"  story facts: not made ({str(e)[:100]}); pictures use their own line only")
        return {}
    if not facts: return {}
    try:
        f.write_text(json.dumps(facts, indent=1, ensure_ascii=False), encoding="utf-8")
        _CACHE[key] = (f.stat().st_mtime_ns, facts)
    except OSError:
        pass
    log(f"  story facts: {line_of(facts)[:300]}")
    return facts


EVENT = re.compile(r"\b(sign\w*|summit|meeting|crash\w*|wreck\w*|fire|burn\w*|explo\w*|attack\w*|death|dead|killed|"
                   r"arrest\w*|protest\w*|riot\w*|war|weapon|gun|knife|blood|injur\w*|collaps\w*|flood\w*|woman|women|man|"
                   r"men|child\w*|handshake|ceremony|launch\w*|announc\w*|depiction|being)\b", re.I)
_STOP = {"a", "an", "the", "any", "of", "or", "and", "its", "their", "with", "for", "in", "on", "at", "site", "sites",
         "facility", "facilities", "construction", "scene", "shot", "image", "picture"}


_WHO = re.compile(r"\b(woman|women|man|men|child\w*|girl|boy|person|people|face)\b", re.I)
_NEVER_GLUE = {"named", "not", "listed", "any", "other", "real", "wrong", "member", "members", "country", "countries", "one", "two"}


def _stem(w):
    return w[:-1] if len(w) > 4 and w.endswith("s") else w


def never_events(items, script, about=""):
    """owner 2026-12-29 (job 20261229_013352, "did it have to come down to CARD?"): the sheet listed "Stargate data center
    facilities", "a data center construction site" and "a DeepSeek R1 server rack" under Never show - the very subjects of
    a video about the Stargate data center deal - and 8 good pictures (Flow's among them) were thrown away for showing a data
    center. 'Never' is for events that did not happen and wrong people; an item with no such word whose subject the narration
    talks about is dropped."""
    out, low = [], str(script or "").lower()
    ctx = (low + " " + str(about or "").lower()) if (script or about) else ""
    for it in items or []:
        # owner 2027-01-01 (nickel job): the sheet's examples are all from a plane story, so a mining video got "an aircraft
        # or airline livery", "a plane crash" and "a named pilot" under Never show, and every picture prompt carried them.
        # An item about something the story never mentions (no word of its own, besides the event word, anywhere in the
        # script, source or the rest of the sheet) is off-topic noise: dropped.
        own = [w for w in re.findall(r"[a-z0-9$]+", it.lower()) if w not in _STOP and len(w) > 2 and not EVENT.fullmatch(w)
               and w not in _NEVER_GLUE]
        who = _WHO.search(it)   # who appears (a woman where both were men) is always the story's business
        if ctx and own and not who and not any(_stem(w) in ctx for w in own): continue
        if EVENT.search(it): out.append(it); continue
        words = [w for w in re.findall(r"[a-z0-9$-]+", it.lower()) if w not in _STOP and len(w) > 2]
        if words and any(w in low for w in words): continue   # the story is about it: illustrating it is fine
        out.append(it)
    return out


LOOK_ASK = ("This is a photo of {name}. Describe only how this person looks, for a picture maker: hair (say 'bald' or "
            "'shaved head' if so, else colour and length), facial hair, glasses, skin tone, approximate age, build. One short "
            "sentence. Reply with JSON only: {{\"looks\": \"...\"}}")


def _wiki_photo(name, dest):
    """-> path of the Wikipedia lead photo of a named person, or None. Never under pytest (tests never reach the web)."""
    import os
    if os.environ.get("PYTEST_CURRENT_TEST"): return None
    try:
        import requests
        j = requests.get(f"https://en.wikipedia.org/api/rest_v1/page/summary/{name.replace(' ', '_')}", timeout=15,
                         headers={"User-Agent": "VideoStudio/1.0 (fact sheet)"}).json()
        if j.get("type") == "disambiguation": return None
        url = (j.get("originalimage") or j.get("thumbnail") or {}).get("source")
        if not url: return None
        r = requests.get(url, timeout=30, headers={"User-Agent": "VideoStudio/1.0 (fact sheet)"})
        if r.status_code != 200 or len(r.content) < 2000: return None
        Path(dest).write_bytes(r.content); return Path(dest)
    except Exception:
        return None


def real_looks(cfg, facts, log=print, photo=None, vision=None):
    """owner 2026-12-29: "if it was Mo Gawdat, he is bald - this man has a full head of hair". The sheet's appearance came from
    the script AI's memory ("short dark hair"). A named person's look now comes from a real photo (their Wikipedia lead
    image) described by the vision model; the clothing part of the old line is kept. No photo -> the hair claim is removed."""
    photo = photo or _wiki_photo
    if vision is None:
        from . import footage
        vision = lambda img, prompt: footage._vision(cfg, img, prompt)
    import tempfile
    for c in facts.get("cast") or []:
        ap = str(c.get("appearance") or "")
        m = re.match(r"\s*([A-Z][\w.'-]+(?:\s+[A-Z][\w.'-]+){1,3})\s+(?:is|:)", ap)
        if not m: continue
        name = m.group(1)
        dress = "; ".join(x.strip() for x in re.findall(r"(?:typically |often |usually )?(?:wears|wearing)[^.;]*", ap))
        looks = ""
        img = photo(name, Path(tempfile.gettempdir()) / f"look_{re.sub(r'\W+', '_', name)}.jpg")
        if img:
            try:
                raw = str(vision(img, LOOK_ASK.format(name=name)) or "")
                mm = re.search(r'"looks"\s*:\s*"([^"]+)"', raw)
                looks = (mm.group(1) if mm else raw.strip().strip("`{}"))[:160]
            except Exception:
                looks = ""
        if looks:
            c["appearance"] = f"{name}: {looks}" + (f"; {dress}" if dress else "")
            log(f"  story facts: {name} looks (from a real photo): {looks}")
        else:   # no photo: never pass on a guessed hair colour
            c["appearance"] = re.sub(r",?\s*(?:with\s+)?[^,;.]*\bhair\b[^,;.]*", "", ap).strip()
    return facts


def _names(c):
    """The words a line would use for this cast member: the name before the appearance's colon, and the role."""
    name = str(c.get("appearance") or "").split(":", 1)[0] if ":" in str(c.get("appearance") or "") else ""
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z'-]{2,}", f"{name} {c.get('role') or ''}")
             if w.lower() not in {"the", "and", "former", "host", "commentator", "member"}]
    return words


def named_in(c, text):
    t = str(text or "").lower()
    return any(re.search(rf"\b{re.escape(w.lower())}", t) for w in _names(c))


def line_of(facts, vo=None, appearance=False):
    """One paragraph for a prompt. vo given (a picture prompt): only the cast members that line names (2026-12-10: the
    whole cast in every prompt drew Jensen Huang and Donald Trump into a beat about a LinkedIn inbox). appearance: the
    "looks like" of a named real person - never in a picture prompt (a real person is never a photo-real look-alike)."""
    if not facts: return ""
    bits = []
    who = []
    for c in facts.get("cast") or []:
        if vo is not None and not named_in(c, vo): continue
        sex = c.get("sex", "")
        sex = sex if sex in ("man", "woman") else ""
        desc = " ".join(x for x in (c.get("origin", ""), sex) if x).strip()
        look = (f", {c['look']}" if c.get("look") else "") + (f"; looks like: {c['appearance']}" if appearance and c.get("appearance") else "")
        if c.get("role"): who.append(f"{c['role']}: {desc or 'as the source shows'}{look}")
    if appearance and facts.get("looks") and (vo is None or who): bits.append("Looks: " + facts["looks"].rstrip(".") + ".")
    if vo is None and facts.get("count_people"): bits.append(f"People: {facts['count_people']}" + (f" ({'; '.join(who)})" if who else "") + ".")
    elif who: bits.append("People: " + "; ".join(who) + ".")
    if facts.get("vehicles"): bits.append("Vehicle: " + "; ".join(facts["vehicles"]) + ".")
    if facts.get("interiors"): bits.append("Inside: " + "; ".join(facts["interiors"]) + ".")
    if facts.get("places"): bits.append("Places: " + "; ".join(facts["places"]) + ".")
    if facts.get("outcome") and (vo is None or who): bits.append("Outcome: " + facts["outcome"].rstrip(".") + ".")
    if facts.get("never"): bits.append("Never show: " + ", ".join(facts["never"]) + ".")
    return " ".join(bits)


def line(cfg, job, log=print):
    return line_of(load(cfg, job, log))


def prompt_tail(cfg_or_line):
    """What an AI picture prompt ends with: the facts it must not contradict."""
    s = cfg_or_line.get("story_facts", "") if isinstance(cfg_or_line, dict) else str(cfg_or_line or "")
    return f" Stay true to these story facts: {s}" if s else ""


def with_facts(cfg, job, log=print):
    """cfg with "story_facts" set (the line), for the walks to hand down to every rung."""
    if (cfg or {}).get("story_facts"): return cfg
    f = load(cfg, job, log)
    try:   # owner 12-10 (AI renditions of real people allowed) + 12-29 ("he is bald"): the batch and the rungs get the real looks
        from . import people
        look = bool(people.renditions_ok(cfg))
    except Exception:
        look = False
    s = line_of(f, appearance=look)
    return dict(cfg, story_facts=s, story_facts_obj=f) if s else cfg


# owner 2026-12-06: no overhead shots and no camera going round people, unlike the Video factory's "The Visitor". The factory's
# prompt guideline (DeepSeek + the owner's Google Doc): start with the named place or subject, concrete
# things, light and time of day, the camera framing written in, then "photorealistic". The framing is chosen by what the line is
# about and never repeats on neighbouring beats.
ANGLES = {
    "aerial": "aerial view from high above - places, cities, scale, crowds, journeys",
    "overhead": "straight-down overhead shot - a table, a desk of papers, a square, a car park, a pattern of things",
    "low": "low angle looking up - institutions, buildings, power, authority, monuments",
    "wide": "wide establishing shot at eye level - a setting and what happens in it",
    "eye": "eye-level medium shot - people at work or talking (from behind, side-on or at a distance)",
    "close": "close-up detail - an object, a document, hands, a screen, a mechanism",
    "tracking": "tracking or dolly shot alongside a moving subject - vehicles, people walking, a production line",
}
SHOT = """Write the prompt for ONE photorealistic picture that plays under this line of a news video.
Line: "{vo}"
Story facts (the picture must obey them): {facts}
Rules:
- Show the concrete, literal thing the line is about, in the story's real setting (e.g. the flydubai Boeing 737 on the
  tarmac at Tabuk, the two pilots in flydubai uniforms on the 737 flight deck). For an opinion or a joke, show the real thing
  it is about, never a metaphor, a stand-in prop or a symbolic scene.
- The setting is WHERE THE THING HAPPENS, never the studio, podcast or interview where it is being discussed: a line about
  a missile base in Europe shows that base, not two men at microphones (owner 2026-12-04). Show the speakers only when the
  line is about the conversation itself.
- Never a named real person (an AI face is a stranger): show the place, the object or the event the line names instead.
- People of the story look exactly as the facts say (origin, sex, uniform, and for a named person every detail under
  "looks like": skin tone, hair, age, build, dress - write those details into the prompt in full); vehicles are the exact
  model and livery named.
- Nothing listed under "Never show". No text, letters, logos, flags or brand names in the picture.
- Choose the camera framing that suits the line best, one of:
{angles}
  {avoid}Write the framing into the prompt in plain words.
- Order: start with the named place or subject; then the concrete things in view; the light and time of day; the camera
  framing; the mood; end with "photorealistic". 40 to 70 words.
Reply with JSON only: {{"prompt": "...", "angle": "<one of: {names}>"}}"""
_SHOTS = {}
_LAST = {"angle": None}   # the framing of the previous beat's shot (beats are written in order)


def shot_prompt(cfg, vo, log=print, avoid=None):
    """owner 2026-11-30: "Narrative to prompt translation needs better context ... keep the narration but make better prompts
    for accurate media". The raw narration (cut mid-sentence) was pasted into the image prompt; the picture service guessed.
    -> a written shot description from the line and the story facts, or "" (the caller then uses the line itself).
    avoid: a framing not to use (default: the previous shot's), so neighbouring beats never share one (owner 2026-12-06)."""
    facts = (cfg or {}).get("story_facts") or ""
    vo = " ".join(str(vo or "").split())[:900]
    if not facts or not vo or not (cfg or {}).get("shot_prompts_on", True):
        return ""
    avoid = avoid if avoid is not None else _LAST["angle"]
    key = (vo, facts[:300], avoid)
    if key not in _SHOTS:
        _SHOTS[key] = ("", None)
        try:
            from .llm import LLM
            ask = SHOT.format(vo=vo.replace('"', "'"), facts=facts[:1200], names=", ".join(ANGLES),
                              angles="\n".join(f"  {k}: {v}" for k, v in ANGLES.items()),
                              avoid=f"Not {avoid}: the picture before this one was {avoid}. " if avoid in ANGLES else "")
            with LLM(cfg, log, lambda: False) as llm:
                for _ in range(2):
                    j = llm.chat_json("You write precise prompts for a photo generator. Reply with JSON only.", ask, max_tokens=350)
                    p = " ".join(str(j.get("prompt") or "").split())
                    ang = str(j.get("angle") or "").strip().lower()
                    if ang != avoid or avoid not in ANGLES: break
                    ask += f"\nYour last answer used {avoid} again. Choose a DIFFERENT framing."
                if ang == avoid and avoid in ANGLES:
                    log(f"  shot prompt: framing {ang} repeats the previous beat's")
            _SHOTS[key] = (p, ang if ang in ANGLES else None) if len(p.split()) >= 12 else ("", None)
        except Exception as e:
            log(f"  shot prompt: not written ({str(e)[:80]}); the line itself is used")
    p, ang = _SHOTS[key]
    if p: _LAST["angle"] = ang
    return p


def shot_angle(prompt):
    """The framing a written shot uses (for the Flow batch's Veo choice), or None."""
    for k, v in _SHOTS.items():
        if v[0] and v[0] == prompt: return v[1]
    return None
