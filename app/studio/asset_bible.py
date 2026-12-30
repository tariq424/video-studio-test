"""Asset Bible (owner 2026-12-01): pre-production for a whole video, before the director walks a single beat.

1. Read the whole script (every beat's narration) plus the fact sheet (story_facts: who is who, what they look like).
2. Pick the RECURRING entities - characters, locations, objects - that appear in two or more beats.
3. Make ONE reference picture of each in a single Google Flow message (whole batch, never prompt by prompt).
4. Save them tagged in <job>/assets/ (character_steve_eisman.jpg, location_data_center.jpg) with assets/bible.json.

The beat walk then reuses them: a beat that names an entity is offered its reference picture (the "asset_bible" rung)
and the video rung animates that picture (the seed), so the same man is the same man in every shot.
Real people (owner 2026-12-04, Iran explainer: the AI "Scott Ritter" was a stranger): a named person the source video shows
is a STILL OF THEM FROM THE SOURCE (face-matched, tagged SOURCE); a named person it does not show gets an openly licensed
photo, else no picture at all (never an AI lookalike). The narrator is never a character ("our take" made up a "host").
A place's picture is a beat's picture only when the line is ABOUT the place ("strikes in Iran"), not when it names it.
"""
import json
import re
import shutil
from pathlib import Path

KINDS = ("character", "location", "object")
NARRATOR = re.compile(r"\b(our take|narrator|the host|host|presenter|the channel|viewers?)\b", re.I)   # never "US"
VAGUE = re.compile(r"\b(not (visually )?(defined|described|specified)|unknown|unspecified|n/a|no description)\b", re.I)
# a place named as an actor ("Iran has set conditions", "Washington's position"): its picture is not this line's picture
ACTOR_VERB = re.compile(r"\s+(now\s+|also\s+|still\s+|then\s+)?(has|have|had|is|was|says?|said|wants?|wanted|will|would|can|could|"
                        r"insists?|insisted|believes?|believed|sets?|agreed|refuses?|refused|threaten\w*|demand\w*|claims?|"
                        r"claimed|accomplished|got|gets|needs?|needed|must|should|may|might|did|does|knows?|knew|thinks?|"
                        r"thought|warned|warns|denies|denied|launched|responded|hopes?|plans?|planned|struck|strikes)\b")
ACTOR_POSS = re.compile(r"['’]s\s+(position|government|leaders?|leadership|regime|strategy|response|demands?|terms|"
                        r"conditions|military|navy|army|officials?|president|deal|plans?|nuclear|program+e?|stance|policy|"
                        r"allies|enemies|leverage|side|view|negotiators?)\b")
PROPER = re.compile(r"^[A-Z][a-z'’.-]+(\s+[A-Z][a-z'’.-]+)+$")   # "Scott Ritter": a real, named person
# the words that make an "object" a place: it is then a location (a backdrop), not a board in the scene
PLACE = re.compile(r"\b(data cent(?:er|re)s?|building|facility|facilities|factory|plant|campus|warehouse|office|headquarters|"
                   r"site|city|town|street|port|airport|station|mine|refinery|farm|hospital|school|prison|stadium|mall|"
                   r"skyline|district|neighbou?rhood|village|harbou?r|base|fab)\b", re.I)

ASK = """Below is the full narration of a video, beat by beat, and its fact sheet.
List the RECURRING visual entities: the characters (people), locations and specific objects that the narration refers to
in TWO OR MORE beats and that a viewer should recognise as the same one each time. At most {n}. Skip abstract ideas
(the economy, AI in general), companies as such (a logo is not an entity) and anything shown only once.

For each give:
- "kind": "character" | "location" | "object" (a building, facility, site, city or any place is a LOCATION: "the data center",
  "the factory", "Wall Street"; an object is a thing you could hold or park: a chip, a car, a document)
- "name": what the narration calls it ("Steve Eisman", "the data center")
- "words": the words or short phrases in the narration that refer to it, lower case (names, surnames, roles, pronoun-free
  aliases such as "eisman", "the investor"); each must actually occur in the narration
- "look": one sentence describing how it LOOKS, from the fact sheet when it has the person: age, build, hair, clothes,
  setting. Never the person's name, never a celebrity comparison. For a country, city or region: one concrete, recognisable
  real view of it (a named landmark, skyline or landscape that is really there), never a generic landscape.
Never list the narrator, the channel, "we", "our take", "the host" of THIS video or the viewer.
- "beats": the beat ids that refer to it

FACT SHEET:
{facts}

NARRATION:
{beats}

Reply with JSON only: {{"entities": [...]}}"""


def slug(s):
    return re.sub(r"[^a-z0-9]+", "_", str(s).lower()).strip("_")[:40] or "x"


def _beats(plan):
    out = []
    for sec in plan.get("sections", []):
        for v in sec.get("visuals", []):
            vo = ((v.get("director") or {}).get("vo") or v.get("vo") or "").strip()
            if vo: out.append((v["id"], vo))
    return out


def _clean(j, beats, n):
    text = " \n".join(vo.lower() for _, vo in beats)
    ids = {b for b, _ in beats}
    out, seen = [], set()
    for e in (j or {}).get("entities", []) if isinstance(j, dict) else []:
        if not isinstance(e, dict): continue
        kind = str(e.get("kind") or "").lower()
        name = " ".join(str(e.get("name") or "").split())[:60]
        look = " ".join(str(e.get("look") or "").split())[:300]
        words = [w for w in (" ".join(str(x).lower().split()) for x in e.get("words") or []) if len(w) >= 3 and w in text]
        if kind not in KINDS or not name or not look or not words: continue
        if kind == "object" and PLACE.search(name): kind = "location"   # test 2026-12-01: "the data center" came back an object
        if kind == "character" and (NARRATOR.search(name) or all(NARRATOR.search(w) or w in ("we", "our", "i", "you") for w in words)):
            continue   # owner 2026-12-04: "our take" became an invented bearded "host" on a faceless channel
        if kind == "location" and VAGUE.search(look):
            continue   # "Not visually defined": Iran became a Scottish valley
        hit = [b for b, vo in beats if any(_has(vo, w) for w in words)]
        if len(hit) < 2: continue   # recurring only
        sid = f"{kind}_{slug(name)}"
        if sid in seen: continue
        seen.add(sid)
        out.append({"id": sid, "kind": kind, "name": name, "words": words[:8], "look": look,
                    "beats": [b for b in hit if b in ids]})
    return out[:n]


def _has(vo, w):
    return re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", vo.lower()) is not None


def shot_names(e, shot):
    """True when a beat's written shot is about this bible entity (or there is no written shot). People pass: their beats
    are about them whatever the shot says (and real people only ever show as source stills)."""
    if e.get("kind") == "character" or not str(shot or "").strip(): return True
    words = list(e.get("words") or []) + [str(e.get("name") or "")]
    return any(_has(shot, w) for w in words if w and len(w) >= 3)


def _renditions_ok():
    from . import people
    return people.renditions_ok()


def with_look(bible, vo, prompt):
    """A scene prompt with the look of the bible person/place its line names, so a Flow picture matches the bible."""
    out, seen = str(prompt or "").strip(), set()
    for e in (bible or {}).get("looks") or (bible or {}).get("entities", []):
        if e["id"] in seen or not e.get("look") or not any(_has(vo or "", w) for w in e.get("words", [])):
            continue
        seen.add(e["id"])
        if e.get("kind") == "character" and not e.get("file") and not _renditions_ok():
            # a real person with no picture: their age / build / clothes so the stand-in fits the story, never their name
            # (a name asks Flow for a likeness - owner 2026-12-04: real people are never AI lookalikes)
            out += f" The person in frame (not a likeness of anyone real): {e['look']}"
        else:
            out += f" {e.get('name') or e['id']}: {e['look']}"
    return out


def flow_refs(job, bible):
    """-> (the Asset Bible's Flow project URL, {entity id: its title there, "S01" ...}) or (None, {}). The bible batch
    titles its pictures S01, S02 ... in the order it sent them."""
    wd = Path(job) / "build" / "asset_bible"
    try:
        sent = json.loads((wd / "batch.json").read_text(encoding="utf-8"))["beats"]
        res = json.loads((wd / "result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError):
        return None, {}
    have = {e["id"] for e in (bible or {}).get("entities", []) if e.get("file")}
    labels = {b["id"]: f"S{i:02d}" for i, b in enumerate(sent, 1) if b["id"] in have and b["id"] in (res.get("saved") or [])}
    return (res.get("project") if labels else None), labels


def refs_for(bible, vo, labels):
    """-> [{"label", "name"}] for the bible pictures this line names (at most two: a person and a place)."""
    out = []
    for e in (bible or {}).get("entities", []):
        if e["id"] in labels and any(_has(vo or "", w) for w in e.get("words", [])):
            out.append({"label": labels[e["id"]], "name": e.get("name") or e["id"]})
    return out[:2]


# owner 2026-12-04: "an asset bible for characters and objects ... stitching on demand and from various angles/shots" - each
# entity is made from several angles in the SAME single Flow message (the first angle is its main reference picture)
ANGLES = {
    "character": (("front", "Medium shot, eye level, the person centred and in sharp focus, neutral expression"),
                  ("profile", "Three-quarter profile, head and shoulders, soft side light, the same person"),
                  ("wide", "Full-body wide shot of the same person in a natural setting, small in the frame")),
    "location": (("wide", "Wide establishing shot, no people in the foreground"),
                 ("overhead", "High aerial view looking straight down on the same place"),
                 ("detail", "Close view of one typical feature of the same place")),
    "object": (("hero", "Clean product-style shot, the object centred and whole"),
               ("detail", "Extreme close-up of one detail of the same object"),
               ("context", "The same object in use in its usual setting, medium shot")),
}


def angles_of(cfg, kind):
    n = max(1, int((cfg or {}).get("asset_bible_angles", 3) or 1))
    return ANGLES[kind][:n]


def prompt_of(e, angle=None):
    frame = dict(ANGLES[e["kind"]]).get(angle) or ANGLES[e["kind"]][0][1]
    return (f"Reference picture. {e['look']} {frame}. Photorealistic, 16:9, natural light, cinematic, "
            f"no text, no captions, no logos, no watermark.")


def angle_file(job, e, angle=None):
    """-> the picture of entity e from that angle (its main picture when that angle wasn't made)."""
    f = (e.get("angles") or {}).get(angle) if angle else None
    return Path(job) / (f if f and (Path(job) / f).is_file() else e["file"])


def load(job):
    """-> the bible dict ({"entities": [...]}) with only the entities whose picture exists; {} when there is none."""
    f = Path(job) / "assets" / "bible.json"
    try:
        b = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    # 2026-12-10 (Joe Kent s1_4: Flow drew an elderly woman for Heather, "late 30s to early 40s"): real people never get a
    # picture, so dropping pictureless entities also dropped their looks - with_look reads every entity's look from "looks"
    b["looks"] = [e for e in b.get("entities", []) if e.get("look")]
    b["entities"] = [e for e in b.get("entities", []) if e.get("file") and (Path(job) / e["file"]).is_file()]
    return b


def build(cfg, job, plan, log=print, stop=lambda: False):
    """Pre-production: make the Asset Bible for this job (kept in <job>/assets/, made once). -> the bible dict."""
    job = Path(job)
    if not cfg.get("asset_bible_on", True):
        return {}
    have = load(job)
    if have.get("done"):
        log(f"Asset Bible: {len(have['entities'])} reference picture(s) already made for this job"); return have
    beats = _beats(plan)
    if len(beats) < 2:
        return {}
    from . import story_facts, flow_batch
    from .llm import LLM
    facts = story_facts.line(cfg, job, log) or "(none)"
    from . import limits
    n = limits.cap(cfg, "asset_bible_max")   # owner 2026-12-16: no count cap -> as many as the story has (one per beat at most)
    if n is None: n = max(8, len(beats))
    ask = ASK.format(n=n, facts=facts[:3000], beats="\n".join(f"[{b}] {vo}" for b, vo in beats)[:24000])
    try:
        with LLM(cfg, log, stop) as llm:
            ents = _clean(llm.chat_json("You plan the recurring visuals of a video. Reply with JSON only.", ask, max_tokens=2500),
                          beats, n)
    except RuntimeError:
        raise
    except Exception as e:
        log(f"Asset Bible: entities not found ({str(e)[:100]}); beats make their own pictures"); return {}
    adir = job / "assets"; adir.mkdir(parents=True, exist_ok=True)
    if not ents:
        log("Asset Bible: no recurring character, place or object in this script")
        (adir / "bible.json").write_text(json.dumps({"done": True, "entities": []}, indent=1), encoding="utf-8")
        return {"done": True, "entities": []}
    log("Asset Bible: " + "; ".join(f"{e['id']} ({len(e['beats'])} beats)" for e in ents))
    sheet = []   # every angle of every entity, ONE Flow message; the main angle keeps the entity's own id
    # owner 2026-12-07 (India explainer): the people of a true story are real people - named or only by role ("the Wing
    # Commander") - and never AI lookalikes. Flow got 15 portraits of the accused officers in uniform and made nothing;
    # characters now come only from the source (stills of them) or a licensed photo (real_people), places/objects from Flow.
    # owner 2026-12-10: AI renditions of real people are allowed within YouTube rules (ai_renditions_of_people) - a
    # character with no source still / licensed photo gets an AI reference sheet, its prompt made policy-safe
    ai_people = cfg.get("bible_ai_characters", False) or cfg.get("ai_renditions_of_people", _renditions_ok())
    skipped = [e["name"] for e in ents if e["kind"] == "character" and not ai_people]
    if skipped:
        log("Asset Bible: no AI reference pictures of people (real people, never lookalikes): " + "; ".join(skipped))
    for e in ents:
        if e["kind"] == "character" and not ai_people: continue
        for k, (a, _) in enumerate(angles_of(cfg, e["kind"])):
            pr = prompt_of(e, a)
            if e["kind"] == "character":
                from . import people
                pr = people.policy_safe(pr)
            sheet.append({"id": e["id"] if k == 0 else f"{e['id']}__{a}", "prompt": pr, "narration": e["look"]})
    pics = flow_batch.run(dict(cfg, flow_batch_min=1), job, sheet, log, stop, sub="asset_bible") if sheet else {}
    for e in ents:
        for k, (a, _) in enumerate(angles_of(cfg, e["kind"])):
            p = pics.get(e["id"] if k == 0 else f"{e['id']}__{a}")
            if not (p and Path(p).is_file()): continue
            dst = adir / f"{e['id'] if k == 0 else e['id'] + '__' + a}{Path(p).suffix or '.jpg'}"
            shutil.copyfile(p, dst)
            rel = str(dst.relative_to(job)).replace("\\", "/")
            e.setdefault("angles", {})[a] = rel
            if k == 0: e["file"] = rel
        if not e.get("file") and e.get("angles"): e["file"] = next(iter(e["angles"].values()))   # main angle missing: another one
    real_people(cfg, job, ents, log)
    made = [e for e in ents if e.get("file")]
    log(f"Asset Bible: {len(made)} of {len(ents)} reference picture(s) made in assets/"
        + ("" if made else " (Flow made none; beats make their own pictures)"))
    bible = {"done": bool(pics) or not sheet, "entities": ents}
    (adir / "bible.json").write_text(json.dumps(bible, indent=1, ensure_ascii=False), encoding="utf-8")
    return load(job)


def real_people(cfg, job, ents, log=print):
    """owner 2026-12-04: a named real person is never an AI lookalike. In the source -> stills of them from it (SOURCE);
    else an openly licensed photo (credited); else no picture (their beats use the source clip or other rungs)."""
    if not cfg.get("bible_real_people", True): return
    job = Path(job); adir = job / "assets"
    ai_people = cfg.get("bible_ai_characters", False) or cfg.get("ai_renditions_of_people", _renditions_ok())
    for e in ents:
        if e["kind"] != "character": continue
        if not PROPER.match(e.get("name") or ""):   # known only by role: no photo search by name, and no AI picture of them
            if not ai_people:
                e.pop("file", None); e.pop("angles", None)
                log(f"Asset Bible: {e['name']}: a real person known by role - no reference picture; their beats use the source")
            continue
        ai = (job / e["file"]) if e.get("file") else None
        photo = None
        other = False   # owner 12-29: another creator's video shows its speaker only in short evidence snippets
        try:
            from . import media_plan, source_visuals
            if media_plan.is_source_speaker(e["name"], media_plan.source_speakers(job)):
                other = bool(cfg.get("legal_sources", True)) and not source_visuals.own(job)
                if not other:
                    # 2026-12-16: 18 photos of the source's own guest were vetted for 25 min beside the narration
                    log(f"Asset Bible: {e['name']}: the source video's own speaker - their real footage is the source; no photo search")
                    continue
                # job 20261229_013352: every beat showing Mo Gawdat outside the snippets fell to an AI maker (with hair)
                log(f"Asset Bible: {e['name']}: the source is another creator's video (evidence snippets only) - an openly "
                    f"licensed photo for the beats that show them")
        except Exception as ex:
            log(f"Asset Bible: speaker check failed for {e['name']} ({ex}); searching as usual")
        try:
            from . import photos
            got = photos.find(cfg, {"name": e["name"], "kind": "person"}, job / "build" / "bible_photos", log, want=1)
            photo = got[0] if got else None
        except Exception as x:
            log(f"Asset Bible: {e['name']}: no openly licensed photo ({str(x)[:80]})")
        shots = []
        try:
            if other: raise LookupError("no frames of another creator's video as their picture")
            from . import faces
            ref = Path(photo["path"]) if photo else ai
            p = faces.who(job, ref, log) if ref and ref.is_file() else None
            # a real photo must clear the same-person threshold; an AI lookalike only picks among the source's people
            sure = p is not None and (p.get("sim", 0) >= faces.SAME or (photo is None and p.get("margin", 0) >= 0.15 and p.get("sim", 0) >= 0.3))
            if sure:
                shots = faces.snapshots(job, p["feat"], adir, e["id"], n=3, log=log)
        except LookupError:
            pass
        except Exception as x:
            log(f"Asset Bible: {e['name']}: source stills failed ({str(x)[:80]})")
        if shots:
            rels = [str(s.relative_to(job)).replace("\\", "/") for s in shots]
            e["file"] = rels[0]; e["angles"] = {a: r for a, r in zip(("front", "profile", "wide"), rels)}
            e["real"] = "source"; e["tag"] = "SOURCE"
            log(f"Asset Bible: {e['name']} = {len(rels)} still(s) of them from the source video (not an AI lookalike)")
        elif photo:
            dst = adir / f"{e['id']}.jpg"; shutil.copyfile(photo["path"], dst)
            rel = str(dst.relative_to(job)).replace("\\", "/")
            e["file"] = rel; e["angles"] = {"front": rel}; e["real"] = "photo"
            try:
                from . import photos
                e["credit"] = photos.credit(photo); e["tag"] = photos.short_credit(photo)
            except Exception: pass
            log(f"Asset Bible: {e['name']} = an openly licensed photo ({e.get('tag', '')})")
        else:
            e.pop("file", None); e.pop("angles", None)
            log(f"Asset Bible: {e['name']}: not in the source and no licensed photo - no picture (never an AI lookalike)")


def about_place(vo, words):
    """True when the line is ABOUT the place (it happens there: "strikes in Iran", "across Tehran", "Iran's coast"), not
    merely naming its government as an actor ("Iran has set seven conditions", "Washington's position")."""
    v = (vo or "").lower()
    for w in words:
        w = re.escape(w)
        for m in re.finditer(r"(?<![a-z0-9])" + w + r"(?![a-z0-9])", v):
            after = v[m.end():m.end() + 40]
            if ACTOR_VERB.match(after) or ACTOR_POSS.match(after):
                continue   # the country/city as a government or a side, not as a place
            return True
    return False


def match(bible, vo):
    """-> the entity this line names (characters first, then the one with the most mentions), or None. A location only
    when the line is about the place (owner 2026-12-04: every mention of Iran showed the same valley)."""
    best = None
    for e in (bible or {}).get("entities", []):
        k = sum(1 for w in e.get("words", []) if _has(vo or "", w))
        if not k: continue
        if e.get("kind") == "location" and not about_place(vo, e.get("words", [])): continue
        rank = (e["kind"] == "character", k)
        if best is None or rank > best[0]: best = (rank, e)
    return best[1] if best else None


def main_location(bible, least=3):
    """-> the video's main place: the location named in the most beats, when it is named in at least `least` of them."""
    locs = [e for e in (bible or {}).get("entities", []) if e.get("kind") == "location" and len(e.get("beats") or []) >= least]
    return max(locs, key=lambda e: len(e.get("beats") or []), default=None)


def backdrop(bible, vo):
    """-> the LOCATION this line names (most mentions), or None. Shown behind a STAGE scene while a character stands in it."""
    best = None
    for e in (bible or {}).get("entities", []):
        if e.get("kind") != "location": continue
        k = sum(1 for w in e.get("words", []) if _has(vo or "", w))
        if k and (best is None or k > best[0]): best = (k, e)
    return best[1] if best else None
