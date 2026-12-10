"""Render gate (owner, 2026-11-30): a rendition that fired is looked at before the walk accepts it.

The Flydubai video kept renditions nobody would choose: an Unreal T_DataWall that was a blow-up of a few cut-off words on a
still, an image-to-video of a four-panel collage, a crashed airliner for a plane that landed safely. The rung said "fired" and
the walk moved on. Now every rendered rung's output is checked, cheaply, before it counts:
  1. it decodes (ffmpeg reads it end to end; a broken file is an ffmpeg error the guard may retry once);
  2. its frames are not blank (a near-uniform frame);
  3. the local vision model (the one that vets stock clips) looks at a middle frame: big words covering the frame or cut off at
     its edges, a collage of several pictures, or a picture that contradicts the story facts (story_facts.py) -> rejected.
A rejected rendition is a failure: the walk goes on to the next rung. When the vision model is not available the gate passes
(it never blocks a job on its own outage)."""
import json
import re
import subprocess
from pathlib import Path

# rungs whose output is a rendition the gate checks (source and stock have their own checks; the card is the floor)
RENDERED = {"unreal", "blender", "motion", "hyperframes", "threejs", "studio3d", "physics", "video", "cloud", "ai_image",
            "chatgpt_chain", "meta_chain", "flow_batch", "wangp", "local_i2v_own_frame", "static_image", "marble"}

ASK = """You check one frame of a rendered shot for a news video before it is used.
Narration over it: "{vo}"
{facts}
Answer with JSON only:
{{"mostly_text": true if large words or letters fill most of the frame (a blown-up headline, sign, page or title) instead of a
  scene, a person, an object or a chart. A chart, map or diagram with labels is NOT mostly text.,
 "cut_text": true if big words run off the frame's edges, cut in the middle (a zoomed-in fragment of a sentence),
 "collage": true if the frame is several separate pictures stacked or in a grid (panels, a comic page, a contact sheet),
 "seen": "one or two sentences: what the frame shows - the people (how many, men or women, apparent origin or ethnicity,
  clothing, uniforms, flags or badges), vehicles (airliner or military/fighter jet, airline colours, make if visible), damage,
  wreckage, fire, hospital, the place",
 "why": "a few words"}}"""

# the small vision model describes; the script AI (better at meaning) compares the description with the story facts
JUDGE = """Story facts of a news video: "{facts}"
A rendered shot for one of its lines shows: "{seen}"
Line: "{vo}"
Does the shot CLEARLY contradict the facts? Only these count:
 - it shows an EVENT or object listed under "Never show" (a crash, wreckage, fire, a weapon...);
 - it shows the story's own people (the ones under "People"/"Looks", e.g. the two pilots) as a different sex, number or
   origin or look ("looks like": skin tone, hair, age, build) than the facts give (e.g. European-looking men or Ukrainian/Russian flags when the facts say an Indian and an
   Omani pilot), or in the wrong uniform (military flight suits for airline pilots);
 - it shows a different kind or make of vehicle than the facts name (a fighter jet or another airline's livery for a
   flydubai Boeing 737), or something that did not happen (a hospital stretcher when nobody was hospitalised, a crash).
Anything the line itself says happened (e.g. "both were hospitalized") does NOT contradict.
Other people (passengers, controllers, officials, crowds) may be anyone. Angles and generic scenes the facts don't rule out
do NOT contradict. When unsure, answer false. Reply with JSON only: {{"contradicts": true or false, "why": "a few words"}}"""
_JUDGED = {}

# graphic rungs draw designed cards with headlines on purpose: only a cut-off text fragment is a fault there
GRAPHIC = {"motion", "hyperframes", "threejs", "blender", "physics"}

# 2026-12-09 (Taylor s1_4: a melted cut-out pillar and an invented "16" screen passed as "a stone temple floor"): a 3D rendition
# is also asked whether its geometry is there at all, whether it makes sense, and whether it shows the visual idea
THREE_D = {"blender", "physics", "physics_react", "threejs", "studio3d", "unreal", "marble"}
ASK_3D = """You check one frame of a rendered 3D scene before it is used in a video.
It was meant to show: "{idea}"
Answer with JSON only:
{{"empty": true ONLY if there is almost nothing to see: a bare floor or backdrop with no objects, or everything too small,
  dark or invisible. A scene with clear objects that are simply the WRONG things is NOT empty - score that in "match",
 "broken": true if the geometry is nonsensical: melted or warped shapes, things floating in mid-air for no reason, objects
  sunk into or cutting through each other, a flat cut-out picture pasted into the 3D scene, a random screen or number that
  has nothing to do with the scene,
 "match": 0-10, how much of the MAIN subject or place it was meant to show is there (0 = none of it, 10 = all of it).
  Judge only the main thing (a floor, a room, a ship, a building); lighting, camera angle, photorealism and small details do
  not count, and a stylised or simplified version counts as there,
 "why": "a few words"}}"""


def _ffmpeg():
    try:
        from . import media
        return media._bin("ffmpeg")
    except Exception:
        return "ffmpeg"


def _decodes(path):
    """-> "" when ffmpeg reads the whole file, else its first error line."""
    try:
        r = subprocess.run([_ffmpeg(), "-v", "error", "-nostdin", "-i", str(path), "-f", "null", "-"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=120,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return "ffmpeg took over 2 min to read it"
    except Exception:
        return ""   # can't run ffmpeg here: not a proven fault
    err = [ln for ln in (r.stderr or "").splitlines() if ln.strip()]
    if r.returncode != 0:
        return (err[0] if err else f"exit {r.returncode}")[:160]
    bad = [ln for ln in err if re.search(r"(?i)invalid|corrupt|error while decoding|moov atom|truncat|missing picture", ln)]
    return bad[0][:160] if len(bad) >= 3 else ""


def _frame(path, at, dest):
    try:
        subprocess.run([_ffmpeg(), "-v", "error", "-nostdin", "-y", "-ss", f"{at:.2f}", "-i", str(path), "-frames:v", "1",
                        "-vf", "scale=768:-2", str(dest)], capture_output=True, timeout=60,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        return None
    return dest if Path(dest).is_file() else None


def _blank(img):
    try:
        from PIL import Image, ImageStat
        with Image.open(img) as im:
            return ImageStat.Stat(im.convert("L")).stddev[0] < 6
    except Exception:
        return False


def _yes(v):
    return str(v).strip().lower() in ("true", "yes", "1")


def check(cfg, path, vo, name="", work=None, log=print, idea=""):
    """-> (ok, why). `path` = the rendition (mp4 or still); `idea` = the beat's visual prompt (3D scenes are checked against it)."""
    cfg = cfg or {}
    if not cfg.get("render_gate_on", True) or name not in RENDERED:
        return True, ""
    p = Path(str(path or ""))
    if not p.is_file():
        return False, "bad render: the file is missing"
    work = Path(work) if work else p.parent
    still = p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")
    frames = []
    if still:
        frames = [p]
    else:
        err = _decodes(p)
        if err:
            return False, f"bad render: ffmpeg can't read it ({err})"
        try:
            from . import media
            d = float(media.dur(p, tries=1) or 0)
        except Exception:
            d = 0.0
        if d and d < 0.4:
            return False, f"bad render: only {d:.2f}s long"
        for k, frac in enumerate((0.5, 0.15, 0.85)):
            f = _frame(p, max(0.0, (d or 2.0) * frac), work / f"_gate_{p.stem}_{k}.jpg")
            if f: frames.append(f)
    if frames and all(_blank(f) for f in frames):
        return False, "bad render: blank frames"
    if not frames or not cfg.get("render_gate_vision", True):
        return True, ""
    facts = cfg.get("story_facts") or ""
    # the describer never sees the facts: shown them, it repeated them back ("an Indian and an Omani pilot") over a picture of
    # two European men in flight suits; only the judge compares
    ask = ASK.format(vo=str(vo or "")[:500].replace('"', "'"), facts="")
    try:
        from . import footage
        from .llm import parse_json
        vp = cfg.get("vet_provider")
        c = dict(cfg, vet_provider=vp if vp not in (None, "", "off") else "local")
        j = parse_json(footage._vision(c, str(frames[0]), ask)) or {}
    except Exception as e:
        log(f"  render gate: vision check unavailable ({str(e)[:80]}); rendition kept")
        return True, ""
    why = re.sub(r"\s+", " ", str(j.get("why") or "")).strip()[:80]
    if _yes(j.get("cut_text")):
        return False, f"bad render: zoomed text cut off at the edges ({why})"
    if _yes(j.get("mostly_text")) and name not in GRAPHIC:
        return False, f"bad render: mostly big text, no scene ({why})"
    if _yes(j.get("collage")):
        return False, f"bad render: a collage of several pictures ({why})"
    if name in THREE_D and cfg.get("render_gate_3d", True):
        bad = scene_3d(c, frames, idea or vo, log)
        if bad:
            return False, bad
    seen = re.sub(r"\s+", " ", str(j.get("seen") or "")).strip()[:300]
    if facts and seen and name not in GRAPHIC:
        bad = contradiction(cfg, facts, seen, vo, log)
        if bad:
            return False, f"contradicts the story facts ({bad}; shows: {seen[:90]})"
    return True, ""


def scene_3d(cfg, frames, idea, log=print):
    """The 3D check: the middle frame (and the late one, when there is one) must show real, sensible geometry of the idea.
    -> the reason it fails, or "" (also when the vision model can't tell)."""
    from . import footage
    from .llm import parse_json
    q = ASK_3D.format(idea=re.sub(r"\s+", " ", str(idea or ""))[:400].replace('"', "'"))
    for f in [frames[0]] + ([frames[2]] if len(frames) > 2 else []):
        try:
            j = parse_json(footage._vision(cfg, str(f), q)) or {}
        except Exception as e:
            log(f"  render gate: 3D check unavailable ({str(e)[:80]}); rendition kept"); return ""
        why = re.sub(r"\s+", " ", str(j.get("why") or "")).strip()[:80]
        try: m = float(j.get("match"))
        except (TypeError, ValueError): m = 10.0
        # 2026-12-09 (job 20261209_164758): off-topic three.js scenes ("a road, trees and a labelled structure") were reported
        # as "nothing clear to see". Empty is kept for a frame the model also describes as bare; visible-but-wrong is a mismatch.
        seen_things = bool(re.search(r"\b(depicts|shows|showing|with|labell?ed|objects?|structures?|trees?|road|screen|scene with)\b",
                                     why, re.I)) and not re.search(r"\b(bare|empty|nothing|blank|no (clear )?(subject|objects?))\b", why, re.I)
        if _yes(j.get("empty")) and not seen_things: return f"bad 3D render: nothing clear to see ({why})"
        if _yes(j.get("broken")): return f"bad 3D render: nonsensical geometry ({why})"
        if m < 4 or _yes(j.get("empty")): return f"bad 3D render: doesn't match the idea ({m:.0f}/10: {why})"
    return ""


def contradiction(cfg, facts, seen, vo="", log=print):
    """-> a few words when the description clearly contradicts the facts, else "" (also when it can't tell)."""
    key = (facts[:300], seen[:300])
    if key not in _JUDGED:
        try:
            from .llm import LLM
            with LLM(cfg, log, lambda: False) as llm:
                j = llm.chat_json("You are a careful fact checker. Reply with JSON only.",
                                  JUDGE.format(facts=facts[:900].replace('"', "'"), seen=seen.replace('"', "'"),
                                               vo=str(vo or "")[:300].replace('"', "'")), max_tokens=80)
            _JUDGED[key] = (str(j.get("why") or "contradicts")[:70]) if _yes(j.get("contradicts")) else ""
        except Exception:
            _JUDGED[key] = ""
    return _JUDGED[key]


def path_of(payload):
    if not isinstance(payload, dict): return None
    for k in ("clip", "video", "image", "path"):
        v = payload.get(k)
        if v and Path(str(v)).is_file(): return Path(str(v))
    return None
