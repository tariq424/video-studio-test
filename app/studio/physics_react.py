"""physics_react rung (owner 2026-12-04): real physics (Rapier) as its own clip.

A line that literally describes a physical event (a wall smashed, a tower collapsing, things toppling, debris falling and
bouncing) gets a short Remotion composition (remotion/src/physics/PhysicsReact.tsx) rendered headless to its OWN .mp4; the
timeline slots that file like any clip (a Meta clip, an Atlas plate). It never runs physics in the main timeline.

Place: just below Atlas/STAGE (the blender rung), above the flat fallbacks (snapshot, pattern, the drawn floor, the card).
Trigger: only when the script demands real physics: a physics word in the line AND the script model confirming the event
is literal ("the market crashed" is not a crash). Never a default.
Look: one of the six STAGE looks; the beat's Asset Bible picture, when there is one, is printed across the wall / tower so
the picture itself breaks.
"""
import hashlib
import json
import re
import subprocess
import time
from pathlib import Path

SCENES = {
    "shatter": "a heavy ball smashes through a brick wall (smash, break through, shatter, impact, crash into)",
    "collapse": "a tower of blocks is knocked out at the base and comes down (collapse, cave in, demolish, crumble, fall down)",
    "dominoes": "a row of slabs topples one after another (a chain reaction, a domino effect, one failure toppling the next)",
    "debris": "a rain of pieces drops and bounces, piling up (falling debris, rubble, hail, things raining down, scattering)",
}
LOOKS = ("glass", "paper", "clay", "neon", "model")   # no flat blueprint line-work (owner 2026-12-04)
TRIGGER = re.compile(
    r"\b(smash(es|ed|ing)?|shatter(s|ed|ing)?|crash(es|ed|ing)?|collaps(e|es|ed|ing)|collid(e|es|ed|ing)|collision|"
    r"topple(s|d)?|toppling|domino(es)?|chain reaction|demolish(es|ed|ing)?|demolition|crumbl(e|es|ed|ing)|cave(s|d)? in|"
    r"slam(s|med|ming)? (into|onto|against)|(broke|break(s|ing)?|snapp(ed|ing)) off|debris|rubble|wreck(s|ed|age)?|explod(e|es|ed|ing)|explosion|blast(s|ed)?|bounc(e|es|ed|ing)|tumbl(e|es|ed|ing)|"
    r"knock(s|ed|ing)? (down|over)|broke (through|apart)|break(s|ing)? (through|apart)|fell apart|falls? apart|"
    r"impact(s|ed)?|struck|hurl(s|ed|ing)?|avalanche|landslide|rockfall|hail)\b", re.I)
NOT_HERE = "not a physics line"   # a line without real physics: the rung is SKIPPED (never a failure: no guard streak)
MIN_SECS, MAX_SECS = 3.0, 8.0     # the action fits in ~3 s; a longer beat holds the settled last frame
TIME_CAP = 240                    # one render, hard cap (the smoke test took 40-80 s for 10 s at 1080p)

PROMPT = """Narration line of an explainer video:
"{vo}"

Does this line describe a LITERAL physical event that real physics would show (objects colliding, smashing, collapsing,
toppling, falling and bouncing)? Figures of speech are NO: "the market crashed", "prices collapsed", "a domino effect in
banking", "sales exploded", "the deal fell apart" do not show anything physical. A literal event is YES: a building
collapsing, a car smashing into a wall, rocks falling, a bridge giving way, debris raining down.

If yes, pick the scene that shows it best:
{scenes}
and the look that suits the video's topic:
{looks}

Reply with JSON only: {{"physical": true|false, "scene": "<one of {names}>", "look": "<one of {looknames}>", "why": "<short>"}}"""


def triggered(vo):
    """The cheap first gate: a physics word in the line (the model then checks it is literal)."""
    return bool(TRIGGER.search(vo or ""))


def _check(j):
    if j.get("physical") is not True:
        return
    if j.get("scene") not in SCENES:
        raise ValueError(f"scene must be one of {list(SCENES)}")
    if j.get("look") not in LOOKS:
        raise ValueError(f"look must be one of {list(LOOKS)}")


def plan(cfg, vo, log=print, llm=None, key="physics", brief=""):
    """-> ({scene, look, seed} | None, why). The word gate, then the script model's literal-or-figurative check."""
    if not triggered(vo):
        return None, f"{NOT_HERE} (no physical event named)"
    from .scene_beats import LOOKS as LOOK_WORDS
    own = llm is None
    if own:
        from .llm import LLM
        llm = LLM(cfg, log, lambda: False).__enter__()
    try:
        j = llm.trace(f"physics_react {key}").chat_json(
            "You decide whether a narration line shows real physics. Reply with JSON only.",
            PROMPT.format(vo=vo.replace('"', "'")[:600], scenes="\n".join(f"  {k}: {v}" for k, v in SCENES.items()),
                          looks="\n".join(f"  {k}: {v}" for k, v in LOOK_WORDS.items() if k in LOOKS),
                          names="|".join(SCENES), looknames="|".join(LOOKS))
            + (f"\nThe Director's build list for this beat (use it to pick the scene): {brief[:500]}" if brief else ""),
            max_tokens=300, check=_check)
    except RuntimeError as e:
        if str(e) == "stopped": raise
        return None, f"no answer from the script model ({str(e)[:80]})"
    finally:
        if own:
            try: llm.__exit__(None, None, None)
            except Exception: pass
    if j.get("physical") is not True:
        return None, f"{NOT_HERE} (figurative, not literal: {str(j.get('why') or '')[:80]})"
    seed = int(hashlib.sha1((vo or "").encode("utf-8")).hexdigest()[:6], 16) % 997 + 1   # the same line, the same throw
    return {"scene": j["scene"], "look": j["look"], "seed": seed}, str(j.get("why") or "")[:100]


def _data_url(picture, side=1024):
    """The picture as a small JPEG data URL (at most `side` px wide: the pieces only show slices of it)."""
    import base64, io
    from PIL import Image
    im = Image.open(picture).convert("RGB"); im.thumbnail((side, side))
    buf = io.BytesIO(); im.save(buf, "JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def render(spec, secs, w, h, out, log=print, picture=None):
    """-> (clip | None, why). One headless Remotion render of the PhysicsReact composition to its own .mp4."""
    from . import short, media, review
    out = Path(out); out.unlink(missing_ok=True); out.parent.mkdir(parents=True, exist_ok=True)
    rsecs = max(MIN_SECS, min(float(secs or 6.0), MAX_SECS))
    props = {"scene": spec["scene"], "look": spec["look"], "seed": spec.get("seed", 1), "secs": rsecs, "w": w, "h": h}
    t0 = time.time()
    if picture and Path(picture).is_file():
        props["picture"] = _data_url(picture)   # inside the props: a pre-built bundle takes no per-render public folder
    pf = out.with_suffix(".props.json"); pf.write_text(json.dumps(props), encoding="utf-8")
    # owner 2026-12-04 "every second counts": render from the ONE shared pre-built bundle (rebuilt only when remotion/src
    # changes) instead of bundling src/Root.tsx on every clip (~10 s of a 13 s render)
    rdir, bundle = review._bundle(log)
    cmd = [short._npx(), "remotion", "render", str(bundle), "PhysicsReact", str(out), f"--props={pf}", "--gl=angle",
           "--concurrency=4", "--crf=16", "--timeout=120000", "--log=error"]   # a loaded machine: 2 min for the setup (30 s default timed out once)
    try:
        p = subprocess.run(cmd, cwd=rdir, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=TIME_CAP)
    except subprocess.TimeoutExpired:
        out.unlink(missing_ok=True)
        return None, f"timed out (render passed the {TIME_CAP} s cap)"
    if p.returncode != 0 or not out.exists() or out.stat().st_size < 10000:
        tail = " ".join((p.stdout + p.stderr).split())[-140:]
        return None, f"failed to render (exit {p.returncode}: {tail})"
    if secs and secs > rsecs + 0.05:   # a long beat holds the settled last frame
        held = out.with_name(out.stem + "_held.mp4")
        media.ff("-i", out, "-vf", f"tpad=stop_mode=clone:stop_duration={secs - rsecs:.2f}", "-an", "-c:v", "libx264", "-preset",
                 "veryfast", "-crf", "16", held, timeout=120)
        held.replace(out)
    return out, f"physics {spec['scene']} ({spec['look']} look{', the beat picture' if props.get('picture') else ''}), rendered in {time.time() - t0:.0f} s"


def make(cfg, vo, secs, w, h, work, log=print, llm=None, key="physics", picture=None, brief=""):
    from .made_with import note as _made; _made("Rapier physics", f"brief: {brief}" if brief else f"narration: {vo}")
    """The rung: -> (clip | None, why). Off with physics_react_on: false."""
    if not cfg.get("physics_react_on", True):
        return None, "skipped (physics_react_on off)"
    if not (vo or "").strip():
        return None, "no narration for the span"
    if brief:
        key = f"{key}_{hashlib.sha1(brief.encode('utf-8')).hexdigest()[:6]}"
    spec, why = plan(cfg, vo, log, llm, key, brief)
    if not spec:
        return None, why
    d = Path(work) / "physics_react"; d.mkdir(parents=True, exist_ok=True)
    clip, rwhy = render(spec, secs, w, h, d / f"{key}.mp4", log, picture=picture)
    if clip:
        (d / f"{key}.spec.json").write_text(json.dumps({**spec, "why": why}, indent=1), encoding="utf-8")
    return clip, rwhy
