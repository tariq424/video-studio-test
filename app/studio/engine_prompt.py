"""The Director's engine brief (owner 2026-12-09).

DeepSeek writes one visual prompt per beat for every rung ("A stone temple floor with an inlaid geometric pattern"). A 3D
engine cannot build that sentence as it stands: the STAGE writer improvised props (a cut-out pillar, a "16" screen), the
three.js diorama only knows ten island props, Rapier only knows its preset throws. Right before a beat goes to one of them,
the Director - which holds the full context - rewrites the prompt into a literal build list for THAT engine ("a large flat
grey plane for the floor, a textured cylinder for the pillar, a glowing box for the screen"). When the 3D check rejects the
render, the check's reason goes back in and the brief is rewritten once more (rung_walk.climb); a second rejection drops to
the next rung.

    rewrite(cfg, engine, idea, vo, feedback="", log=print) -> brief ("" when no brief could be written: the caller keeps the
    original prompt)
    place_is_subject(idea) -> True only when the shot IS a place ("a stone temple floor"), not a thing in one ("a monitor in a
    dim editing room") - the STAGE room is built only then.
"""
import hashlib
import re

ENGINES = ("stage", "threejs", "physics_react")
PLACE = re.compile(r"\b(temple|hall|room|chamber|church|cathedral|mosque|shrine|street|alley|square|plaza|courtyard|office|"
                   r"studio|lab|laboratory|warehouse|hangar|cockpit|cabin|corridor|hallway|tunnel|cave|library|classroom|"
                   r"kitchen|bedroom|arena|stadium|market|bazaar|palace|castle|vault|bunker|museum|gallery|station|terminal|"
                   r"platform|floor|interior|courtroom|throne)\b", re.I)
_SETTING = re.compile(r"\b(in|inside|at|on|under|over|within|across|beside|near|behind|from)\b.*$", re.I | re.S)
_CLAUSE = re.compile(r"\b(showing|with|where|while|that|which|displaying|featuring|seen|lit)\b|[,.;:(]", re.I)


def place_is_subject(idea):
    """The subject of the shot is its first noun phrase, before 'showing / with / in a ...'. A place named only as the setting
    ("a monitor ... in a dim editing room") does not make the shot a place."""
    head = _CLAUSE.split(str(idea or ""), 1)[0]
    head = _SETTING.sub("", head)
    return bool(PLACE.search(head))


GUIDE = {
    "stage": """The engine is STAGE: a three.js kit that builds a scene from simple 3D parts - planes, boxes, cylinders, spheres,
rings, flat panels, arrows, paths and a room shell (floor, walls, columns, torches) - in one of a few lit looks.
Write the build list:
- MAIN: the one subject, big and in the centre, as 1-3 primitives with shape, size, colour/material (e.g. "a tall glowing
  blue box for the monitor, a thin dark plane in front of it for its screen").
- SUPPORT: at most 3 smaller parts that make the idea readable, each a primitive with a place (left, right, back, floor).
- PLACE: {place}
- No text, letters, numbers, logos, people or faces anywhere. No screens or charts unless the idea names one.""",
    "threejs": """The engine is a low-poly floating-island diorama that can ONLY place these props: house, factory, tree, car,
truck, tower, person, box, windmill, tank. Write the build list: which 2-5 props stand for the idea, the first one the most
important, and a 1-3 word label (words from the narration) for the 2 or 3 that carry the point. If no prop can honestly stand
for the idea, write exactly: NO FIT.""",
    "physics_react": """The engine is a Rapier physics scene: rigid bodies (boxes, balls, planks, a wall or a tower of blocks)
thrown, dropped, stacked or knocked down under real gravity. Write the build list: which bodies, how many, what hits what and
how it ends, all literal. If the idea is not a physical event, write exactly: NO FIT.""",
}

SYSTEM = """You are the Director of an explainer video. A writer gave a beat a visual prompt meant for a photo or AI image.
You turn it into a literal build list that a specific 3D engine can actually build. Keep the idea's meaning; describe only
geometry, materials, colours, sizes and placement. 2-6 short lines, plain text, no JSON, no preamble."""

_CACHE = {}


def rewrite(cfg, engine, idea, vo, feedback="", log=print):
    """-> the engine brief, or "" (no model, NO FIT, or a failure: the caller keeps the original prompt). Never raises."""
    if engine not in ENGINES or not (cfg or {}).get("engine_brief_on", True):
        return ""
    idea = re.sub(r"\s+", " ", str(idea or "")).strip()
    if not idea:
        return ""
    key = hashlib.sha1(f"{engine}|{idea}|{vo}|{feedback}".encode("utf-8")).hexdigest()
    if key in _CACHE:
        return _CACHE[key]
    place = ("the shot IS this place: build it as a room shell (floor material and pattern, walls, columns, light) and put the "
             "MAIN subject in it") if place_is_subject(idea) else \
            ("NO room, floor pattern, walls or columns - the shot is a thing, not a place: a plain dark stage under the parts")
    guide = GUIDE[engine].format(place=place)
    user = f"{guide}\n\nVisual prompt: {idea}\nNarration over it: {str(vo or '')[:400]}"
    if feedback:
        user += (f"\n\nThe last render of this beat was REJECTED by the vision check: {feedback}\n"
                 "Fix exactly that: if nothing clear was visible, make the MAIN subject bigger, brighter and centred; if it "
                 "showed the wrong thing, build the idea's own subject literally; if the geometry was broken, use fewer, "
                 "simpler parts that sit on the floor.")
    out = ""
    try:
        from .llm import LLM
        with LLM(cfg, log) as llm:
            out = str(llm.chat(SYSTEM, user, max_tokens=400) or "").strip()
    except Exception as e:
        if str(e) in ("stopped", "cancelled"):
            raise
        log(f"  engine brief ({engine}) not written ({' '.join(str(e).split())[:100]}); the original prompt goes in")
        out = ""
    out = re.sub(r"^```\w*|```$", "", out).strip()[:700]
    if re.search(r"\bNO FIT\b", out, re.I):
        out = ""
    _CACHE[key] = out
    return out
