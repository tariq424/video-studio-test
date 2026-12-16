"""The Blender rung's scene maker, on the STAGE kit, as FILL-IN TEMPLATES (owner, 2026-11-29).

A style is a template (stage_kit/templates/<template>.js) that owns the look AND the framing for 16:9 and 9:16: book,
table, lamp, card, camera, grade, sound. The script AI only fills in a small content block for the beat (a caption,
1-4 pieces from the template's icon library, when each rises and folds away). Python validates and repairs that block,
so a slightly off answer is fixed, not failed, and the scene always looks like the style.

    beat -> style card -> template -> DeepSeek writes STAGE_CONTENT (JSON) -> validated -> 2 stills checked -> MP4

Guards (as for the Unreal rung, after the 2026-11-25 broll stall): ONE try per slot (a failure is remembered in
<work>/stage/<key>.failed and never retried), a hard wall-clock timeout (stage_timeout_s, 600), a clean None on any error
so the ladder climbs at once, and the shared GPU lock while Chrome renders.
Settings: stage_on (true), stage_style ("" = pick by card), stage_samples (24).

(2026-11-28 first version: the AI rewrote a whole 300-line style per beat. It changed the objects but never the camera:
subjects small and cut by the frame, the reference's own story left in, portrait framed like landscape, ~40% code errors.)
"""
import hashlib
import json
import re
import shutil
import subprocess
from . import procs
import time
from pathlib import Path

KIT = Path(__file__).resolve().parent / "stage_kit"

CARDS = {
    "glass-and-light": {
        "template": "glass-beat",
        "best_for": "flows, transformations and mixing: data or money moving, chemistry, energy, how a system processes something, technology",
        # owner 2026-11-30: only beats really about liquids and mixing - "hijack signal" became labelled beakers
        "words": r"\b(pour(s|ed|ing)?|mix(es|ed|ing)?|liquid|chemical|chemistry|fluid|lab|laboratory|acid|solution|dissolv\w*|blood|beaker)\b",
    },
    "paper-popup": {
        "template": "paper-beat",
        "best_for": "steps and stories: how something is made, a sequence of stages, history, places, everyday things",
        "words": r"\b(step|stage|first|then|finally|history|journey|made|grow|build|recipe|story|map|city|farm|factory|book|year|century)\b",
    },
}
DEFAULT_STYLE = "paper-popup"
FALLBACK_TEMPLATE = "paper-beat"
COLORS = ["ink", "red", "green", "dgreen", "sun", "orange", "teal", "brick", "cream", "blue", "brown", "burlap", "grey", "purple"]
BACKDROPS = ["plain", "field", "tiles", "sky", "grid"]



import threading as _sthreading
import contextlib as _ctx
_SLOTS = {"n": 0, "sem": None}
_SLOTS_LOCK = _sthreading.Lock()


@_ctx.contextmanager
def _stage_slot(cfg, slot=""):
    """One of stage_parallel (2) concurrent STAGE renders; waits at most stage_slot_wait_s (5) for one, then gives up."""
    n = max(1, int((cfg or {}).get("stage_parallel", 2)))
    with _SLOTS_LOCK:
        if _SLOTS["sem"] is None or _SLOTS["n"] != n:
            _SLOTS["sem"], _SLOTS["n"] = _sthreading.BoundedSemaphore(n), n
        sem = _SLOTS["sem"]
    if not sem.acquire(timeout=float((cfg or {}).get("stage_slot_wait_s", 5))):
        raise RuntimeError(f"STAGE busy: {n} render(s) already running; next rung")
    try:
        yield
    finally:
        sem.release()

def template_for(style):
    t = CARDS.get(style, {}).get("template", FALLBACK_TEMPLATE)
    return t if (KIT / "templates" / f"{t}.js").exists() else FALLBACK_TEMPLATE


def context_block(cfg):
    """owner 2026-11-30: "use proper context template for .js" - every scene the AI fills in knows what the story is about
    and draws the story's own things, never a stand-in."""
    facts = (cfg or {}).get("story_facts") or ""
    if not facts:
        return ("\nCONTEXT: draw what the line MEANS in its story - the real things it is about - never a figure of speech "
                "taken literally, a generic object, or stand-in props (beakers, jars, books) for an event.")
    # owner 2026-12-07: "build a 3D scene based on the context of the script, not just the literal noun" ('crown jewels'
    # became 'a cinematic shot of a phone')
    return (f"\nCONTEXT (the story's facts; every card, icon and label must fit them): {facts[:900]}\n"
            "Draw what the line MEANS in this story: the story's OWN things (its vehicle, weapon, places, people, documents, "
            "route, timeline) and what is at stake, never the literal noun of a figure of speech, a generic object, stand-in "
            "props or metaphors (beakers, jars, scales, books) for an event, and never a different vehicle than the facts name.")


def pick_style(prompt, cfg=None):
    """The setting stage_style if set, else the card whose words match the beat most (default paper-popup)."""
    want = str((cfg or {}).get("stage_style") or "").strip()
    if want in CARDS:
        return want
    scores = {k: len(re.findall(c["words"], prompt or "", re.I)) for k, c in CARDS.items()}
    best = max(scores, key=lambda k: (scores[k], k == DEFAULT_STYLE))
    return best if scores[best] else DEFAULT_STYLE


def icons(template):
    """The icon names a template can draw (its ICONS table)."""
    src = (KIT / "templates" / f"{template}.js").read_text(encoding="utf-8")
    return re.findall(r"^    (\w+): \(g, s\) =>", src, re.M)


def _system(icon_names, duration):
    return f"""You fill in ONE beat of an explainer video for a fixed animated scene: a pop-up book where die-cut cards rise
from the page. The look, camera and layout are fixed; you only choose the words and the cards. Reply with ONLY JSON:
{{"kicker": "<2-4 words, the topic, max 24 chars>",
  "title": ["<line 1, max 14 chars>", "<optional line 2, max 14 chars>"],
  "line": "<one short sentence, max 48 chars>",
  "backdrop": one of {BACKDROPS},
  "pieces": [{{"icon": <one of the icons>, "label": "<1-2 words, max 12 chars>", "color": <one of the colors>,
              "at": [<seconds it rises>, <seconds it folds away, or 99 to stay>], "slot": <0-3>}}],
  "flow": <true to draw arrows between neighbouring slots, for a sequence>}}
Icons: {", ".join(icon_names)}
Colors: {", ".join(COLORS)}
Rules:
- Use 2 to 4 pieces: one per thing or step the narration names (a single piece only when it is about one object).
- The beat lasts {duration:.1f} s. Pieces: the first rises by 0.6 s; by {max(1.0, duration - 1.5):.1f} s everything
  that stays is up; leave the last second still.
- Show what the narration says with things happening: a sequence (slots 0,1,2 with flow), or a change (two pieces in the
  SAME slot: the first folds away as the second rises a moment later), or a comparison.
- Pick icons that literally show the narration's things. Words come only from the narration: no new facts or numbers.
- Titles and labels are short and plain, for a phone screen."""


GLASS_COLORS = ["amber", "blue", "teal", "red", "green", "violet", "pink", "gold", "cyan", "grey"]


def _glass_system(duration):
    return f"""You fill in ONE beat of an explainer video for a fixed animated scene: back-lit glassware on a dark table.
A big jar stands in the middle; 1 or 2 labelled bottles pour coloured liquids into it, in order; optionally a lid goes on
and it is shaken so the layers turn milky; optionally it then clears into a result colour and the jar's label changes to
the result. The look, camera and timing are fixed; you only choose the words, labels and colours. Reply with ONLY JSON:
{{"kicker": "<2-4 words, the topic, max 24 chars>", "title": "<max 34 chars>", "line": "<one short sentence, max 52 chars>",
  "jar": {{"label": "<what does the work, max 12 chars>"}},
  "pours": [{{"label": "<an input, max 12 chars>", "color": <a color>}}],
  "mix": <true when the inputs are combined or processed>,
  "result": {{"label": "<the output, max 12 chars>", "color": <a color>}} or null}}
Colors: {", ".join(GLASS_COLORS)}
Rules: the beat lasts {duration:.1f} s. Use it as a metaphor: the inputs the narration names are the bottles, what
processes them is the jar, what comes out is the result. Words come only from the narration: no new facts or numbers.
Labels are 1-2 plain words for a phone screen."""


def clean_glass(content, duration):
    c = content if isinstance(content, dict) else {}
    s = cut
    pours = [{"label": s(p.get("label"), 12).upper(), "color": p.get("color") if p.get("color") in GLASS_COLORS else ["amber", "blue"][i]}
             for i, p in enumerate((c.get("pours") or [])[:2]) if isinstance(p, dict)]
    if not pours:
        raise ValueError("nothing to pour")
    res = c.get("result") if isinstance(c.get("result"), dict) else None
    title = c.get("title"); title = " ".join(title) if isinstance(title, list) else title
    return {"kicker": s(c.get("kicker"), 24).upper(), "title": s(title, 40), "line": s(c.get("line"), 60),
            "jar": {"label": s((c.get("jar") or {}).get("label") if isinstance(c.get("jar"), dict) else "", 12).upper()},
            "pours": pours, "mix": bool(c.get("mix")),
            "result": {"label": s(res.get("label"), 12).upper(), "color": res.get("color") if res.get("color") in GLASS_COLORS else "teal"} if res else None}


def cut(v, n):
    """Text at most n characters, cut at a word boundary (never mid-word: "along the publish")."""
    t = " ".join(str(v or "").split())
    if len(t) <= n:
        return t
    head = t[:n + 1].rsplit(" ", 1)[0] if " " in t[:n + 1] else t[:n]
    return head.rstrip(",;:-–—")


def parse_json(t):
    t = re.sub(r"^```(?:json)?|```$", "", str(t).strip(), flags=re.M).strip()
    i, j = t.find("{"), t.rfind("}")
    return json.loads(t[i:j + 1] if i >= 0 else t)


def clean(content, icon_names, duration):
    """Repair the AI's block into one the template can always draw. Raises only when there is nothing to show."""
    c = content if isinstance(content, dict) else {}
    s = cut
    title = c.get("title") if isinstance(c.get("title"), list) else [c.get("title")]
    out = {"kicker": s(c.get("kicker"), 24).upper(), "title": [s(t, 16) for t in title if s(t, 16)][:2] or ["—"],
           "line": s(c.get("line"), 56), "backdrop": c.get("backdrop") if c.get("backdrop") in BACKDROPS else "plain",
           "flow": bool(c.get("flow")), "pieces": []}
    for i, p in enumerate((c.get("pieces") or [])[:4]):
        if not isinstance(p, dict):
            continue
        icon = p.get("icon") if p.get("icon") in icon_names else None
        if not icon:
            continue   # an icon the template can't draw: drop the piece rather than draw a wrong thing
        at = p.get("at") if isinstance(p.get("at"), list) and len(p.get("at")) == 2 else [0.4 + i * 0.8, 99]
        a0 = min(max(0.2, float(at[0] or 0)), max(0.4, duration - 1.6))
        a1 = float(at[1] or 99)
        a1 = 99 if a1 >= duration - 0.6 else max(a0 + 0.8, a1)
        slot = p.get("slot") if isinstance(p.get("slot"), int) and 0 <= p.get("slot") <= 3 else i
        out["pieces"].append({"icon": icon, "label": s(p.get("label"), 12).upper(),
                              "color": p.get("color") if p.get("color") in COLORS else ["blue", "red", "green", "teal"][i % 4],
                              "at": [round(a0, 2), round(a1, 2)], "slot": slot})
    if not out["pieces"]:
        raise ValueError("no piece the template can draw")
    # each slot shows its latest piece: an earlier piece in a slot folds as the next one rises, and the last one stays up,
    # so arrows never point at an empty spot and the beat ends on something (2026-11-29: a payment beat ended on one card)
    for sl in {p["slot"] for p in out["pieces"]}:
        row = sorted((p for p in out["pieces"] if p["slot"] == sl), key=lambda p: p["at"][0])
        for a, b in zip(row, row[1:]):
            a["at"][1] = round(max(a["at"][0] + 0.6, b["at"][0] - 0.15), 2)
        row[-1]["at"][1] = 99
    return out


def _blank(img_or_mp4, ffmpeg="ffmpeg"):
    """True when a still / clip is (nearly) one dark flat colour: a scene that failed to draw."""
    try:
        r = subprocess.run([ffmpeg, "-v", "error", "-i", str(img_or_mp4), "-vf", "fps=1,scale=64:-1,signalstats,metadata=print:key=lavfi.signalstats.YAVG",
                            "-f", "null", "-"], capture_output=True, text=True, timeout=120)
        ys = [float(x) for x in re.findall(r"YAVG=([\d.]+)", r.stderr + r.stdout)]
        return bool(ys) and max(ys) < 8
    except Exception:
        return False


def render(cfg, prompt, narration, out_mp4, width=1920, height=1080, duration=6.0, log=print, slot="beat", work=None, plate=None, plate_kind=None, backdrop=None):
    from .made_with import note as _made; _made("STAGE scene", prompt if prompt == narration else f"{prompt} (narration: {narration})")
    """-> out_mp4 (Path) or None. Never raises."""
    t0 = time.time(); failed = None; gen = None; plate_path = back_path = None
    if plate_kind == "location":   # a place is the backdrop, never a board in the scene
        backdrop, plate, plate_kind = backdrop or plate, None, None
    if backdrop and plate and Path(backdrop).resolve() == Path(plate).resolve():
        backdrop = None
    try:
        if not cfg.get("stage_on", True):
            return None
        node = shutil.which("node")
        if not node or not (KIT / "tools" / "render.mjs").exists():
            log(f"  {slot}: STAGE kit unavailable (Node or the kit is missing)"); return None
        duration = round(max(3.0, min(12.0, float(duration or 6.0))), 1)
        from . import flight_path   # a flight's descent: the chart of its published readings, no AI writing (owner, 2026-11-29)
        profile = flight_path.profile_for(f"{prompt}\n{narration}")
        style = pick_style(f"{prompt}\n{narration}", cfg); tpl = "profile-beat" if profile else template_for(style)
        key = hashlib.sha256(json.dumps([tpl, prompt, narration, width, height, duration, str(plate or ""), str(backdrop or "")], sort_keys=True).encode()).hexdigest()[:12]
        wd = Path(work or Path(out_mp4).parent) / "stage"; wd.mkdir(parents=True, exist_ok=True)
        out_mp4 = Path(out_mp4)
        if out_mp4.exists() and out_mp4.stat().st_size > 10000:
            return out_mp4
        failed = wd / f"{key}.failed"
        if failed.exists():   # one try per slot: a remembered failure climbs at once
            log(f"  {slot}: STAGE scene already failed for this beat ({failed.read_text(encoding='utf-8')[:100]}); next rung"); return None
        atlas = None
        if not profile:   # owner 2026-11-30: a beat about figures is drawn by an atlas style (stage_kit/atlas), out of band
            from . import atlas_beats
            akind, filler = atlas_beats.filler_for(f"{prompt}\n{narration}", int(width), int(height))
            if filler:
                try:
                    from .llm import LLM
                    with LLM(cfg, log) as llm:
                        acontent = filler["clean"](parse_json(llm.chat(filler["system"], f"Narration: {narration}\nVisual idea: {prompt}" + context_block(cfg),
                                                                       max_tokens=1200)), f"{prompt}\n{narration}")
                    atlas = (filler, acontent); tpl = "atlas:" + filler["style"]
                except Exception as e:
                    log(f"  {slot}: atlas {filler['style']} doesn't fit ({' '.join(str(e).split())[:120]}); a STAGE template instead")
        if atlas:
            content = atlas[1]
        elif profile:
            content = dict(profile)
        else:
            from .llm import LLM
            user = f"Visual idea: {prompt}\nNarration heard over it: {narration}" + context_block(cfg)
            content = None
            if cfg.get("stage_scene_on", True):
                # owner 2026-11-30: the style card is a visual grammar, not a set design. The AI writes the SCENE for this
                # beat (the story's own objects) and picks the look by context; scene-beat.js builds it. The fill-in sets
                # (pop-up book, glassware) remain only as the fallback when no scene can be drawn.
                from . import scene_beats
                jobkey = Path(work or Path(out_mp4).parent).parent
                portrait = int(height) > int(width)
                try:
                    with LLM(cfg, log) as llm:
                        raw = parse_json(llm.chat(scene_beats.system(duration, portrait, scene_beats.last_look(jobkey)), user, max_tokens=1600))
                    content = scene_beats.clean(raw, duration, prompt + " " + narration, portrait,
                                                idea=(re.search(r"\(Original idea: (.*)\)\s*$", prompt, re.S) or [None, prompt])[1])
                    if cfg.get("stage_look") in scene_beats.LOOKS: content["look"] = cfg["stage_look"]
                    scene_beats.remember(jobkey, content["look"]); tpl = "scene-beat"
                    log(f"  {slot}: STAGE scene in the {content['look']} look: " + ", ".join(
                        o["kind"] + (f" ({o['label']})" if o.get("label") else "") for o in content["objects"]))
                except Exception as e:
                    log(f"  {slot}: no scene could be written ({' '.join(str(e).split())[:120]}); a fill-in template instead")
                    content = None
            if content is None:
                with LLM(cfg, log) as llm:
                    if tpl == "glass-beat":
                        content = clean_glass(parse_json(llm.chat(_glass_system(duration), user, max_tokens=1200)), duration)
                    else:
                        names = icons(tpl)
                        content = clean(parse_json(llm.chat(_system(names, duration), user, max_tokens=1500)), names, duration)
        slug = f"_gen_{key}"
        page = []
        if atlas:
            src = atlas[0]["source"](content, slug, duration)
            duration = max(duration, 8.5)   # the atlas style's own timing; the caller cuts the clip to the beat
            gen = KIT / "atlas" / "styles" / f"{slug}.js"
            page = ["--page", "atlas/player.html", "--w", str(int(width)), "--h", str(int(height))]
        elif tpl == "scene-beat" and cfg.get("stage_scene_atlas", True):
            # owner 2026-11-30: each look is its reference atlas style's own rig (lights, materials, bloom, tone), so the scene
            # renders on the atlas runtime (templates/scene-atlas.js); the STAGE-runtime scene-beat.js stays as the fallback
            content.update(name=slug, duration=duration, width=int(width), height=int(height))
            skinned = None
            if any(o.get("kind") == "room" for o in content.get("objects") or []) and (plate or backdrop):
                # 2026-12-09 (Taylor s1_4): a cut-out pillar on a mesh stood where the temple floor should have been. A scene set
                # in a place is that place: no Asset Bible skin, photo board or backdrop plate pasted over it
                log(f"  {slot}: the scene is a place (room): no Asset Bible cut-out or backdrop over it"); plate = backdrop = None
            if plate and (plate_kind or "character") == "character" and not cfg.get("stage_people_cutouts", False):
                # owner 2026-12-04: "he seems like a flat cutout zooming in like a poster ... look at the elbow, it seems cut out":
                # a person is never cut out onto a STAGE scene (board or skin); people beats show a real clip of them instead
                log(f"  {slot}: no cut-out person in the scene (stage_people_cutouts off); objects and place only")
                plate = None
            if plate and Path(plate).is_file() and cfg.get("stage_skins", True):
                # owner 2026-12-02: "use the Flow images as materials on the 3D geometry" - the bible subject is cut out and
                # wrapped on a bending mesh (a person: a curved billboard turning slowly; an object: a turn), not a flat board
                try:
                    skinned = cutout(plate, key + "_skin")
                except Exception as e:
                    log(f"  {slot}: cut-out failed ({str(e)[:100]}); the photo board instead")
                if skinned:
                    plate_path = skinned[2]
                    content["skins"] = {"subject": {"src": skinned[0], "aspect": round(skinned[1], 3)}}
                    from . import scene_beats as _sb
                    kind_ = plate_kind or "character"
                    mo = "sway" if kind_ == "character" else ("float" if _sb.floats(f"{prompt} {narration}") else "turn")
                    content.update(with_skin(content, {"name": "subject", "motion": mo}))
                    log(f"  {slot}: Asset Bible picture wrapped on a 3D mesh ({plate_kind or 'character'})")
            if not skinned and plate and Path(plate).is_file() and cfg.get("atlas_bible_photo", True):
                # owner 2026-12-01: the beat's Asset Bible character/object stands in the scene as a lit photo board
                psrc, pasp, plate_path = _plate_file(plate, key)
                content["photo"] = {"src": psrc, "aspect": pasp, "kind": plate_kind or "character"}
                content["objects"] = [{"kind": "photo", "at": [-0.75, -0.3], "motion": "rise"}] + list(content.get("objects") or [])[:6]
                log(f"  {slot}: Asset Bible picture in the scene ({plate_kind or 'character'})")
            if backdrop and Path(backdrop).is_file() and cfg.get("atlas_bible_photo", True):
                # ... and the Asset Bible location stands behind the whole scene as the backdrop plate
                bsrc, basp, back_path = _plate_file(backdrop, key + "_bg")
                content["backdrop"] = {"src": bsrc, "aspect": basp}
                content["objects"] = [{"kind": "backdrop", "at": [0, -1], "motion": "fade"}] + list(content.get("objects") or [])[:7]
                log(f"  {slot}: Asset Bible location behind the scene (backdrop plate)")
            src = "window.STAGE_CONTENT = " + json.dumps(content, ensure_ascii=False) + ";\n" + (KIT / "templates" / "scene-atlas.js").read_text(encoding="utf-8")
            gen = KIT / "atlas" / "styles" / f"{slug}.js"
            page = ["--page", "atlas/player.html", "--w", str(int(width)), "--h", str(int(height))]
        else:
            content.update(name=slug, duration=duration, width=int(width), height=int(height))
            src = "window.STAGE_CONTENT = " + json.dumps(content, ensure_ascii=False) + ";\n" + (KIT / "templates" / f"{tpl}.js").read_text(encoding="utf-8")
            gen = KIT / "styles" / f"{slug}.js"
        (wd / f"{slug}.json").write_text(json.dumps(content, indent=1, ensure_ascii=False), encoding="utf-8")   # kept for review
        gen.write_text(src, encoding="utf-8")
        timeout = int(cfg.get("stage_timeout_s", 600))
        # owner 2026-12-16: STAGE renders 2-3 at a time (stage_parallel), never waits on the GPU lock, and a render that runs
        # past its deadline is killed with its whole process tree (procs.run_tree). No free slot -> this try is skipped.
        with _stage_slot(cfg, slot):
            # picture check first: two stills (mid-beat, end) must draw something before the full render is spent
            sd = wd / f"{slug}_stills"
            r = procs.run_tree([node, "tools/render.mjs", *page, "--style", slug, "--stills", f"{duration * 0.5:.2f},{duration - 0.3:.2f}",
                                "--out", str(sd)], cwd=str(KIT), capture_output=True, text=True, timeout=min(180, timeout))
            stills = sorted(sd.glob("*.jpg")) if sd.exists() else []
            if (r.returncode != 0 or len(stills) < 2) and not (r.stdout or "").strip() and not (r.stderr or "").strip():
                log(f"  {slot}: the STAGE renderer quit with no output; one retry")   # a clash with a render still shutting down
                time.sleep(3)
                r = procs.run_tree([node, "tools/render.mjs", *page, "--style", slug, "--stills", f"{duration * 0.5:.2f},{duration - 0.3:.2f}",
                                    "--out", str(sd)], cwd=str(KIT), capture_output=True, text=True, timeout=min(180, timeout))
                stills = sorted(sd.glob("*.jpg")) if sd.exists() else []
            if r.returncode != 0 or len(stills) < 2:
                raise RuntimeError("stills failed: " + " ".join(((r.stdout or "") + (r.stderr or "")).split()[-30:])[:240])
            if any(_blank(p) for p in stills):
                raise RuntimeError("the stills are blank")
            left = timeout - (time.time() - t0)
            if left < 60:
                raise subprocess.TimeoutExpired("render.mjs", timeout)
            vcmd = [node, "tools/render.mjs", *page, "--style", slug, "--video", str(out_mp4.resolve()),
                    "--samples", str(int(cfg.get("stage_samples", 24)))]
            r = procs.run_tree(vcmd, cwd=str(KIT), capture_output=True, text=True, timeout=left)
            if (r.returncode != 0 or not out_mp4.exists()) and not (r.stdout or "").strip() and not (r.stderr or "").strip() \
                    and timeout - (time.time() - t0) > 60:
                # 2026-12-11 "render failed:" with nothing after it: the renderer quit silently, like the stills step
                # above (a clash with a render still shutting down). One retry before the next rung.
                log(f"  {slot}: the STAGE renderer quit with no output (exit {r.returncode}); one retry")
                time.sleep(3)
                r = procs.run_tree(vcmd, cwd=str(KIT), capture_output=True, text=True, timeout=timeout - (time.time() - t0))
        if r.returncode != 0 or not out_mp4.exists():
            raise RuntimeError("render failed: " + (" ".join(((r.stdout or "") + (r.stderr or "")).split()[-30:])[:240]
                                                    or f"the renderer quit with exit code {r.returncode} and no output"))
        from . import media
        got = media.dur(out_mp4)
        if got < duration - 0.5:
            raise RuntimeError(f"the clip is {got:.1f}s, wanted {duration:.1f}s")
        what = (f"{len(content['data'])} value(s) in {content.get('unit') or 'units'}" if "data" in content else f"{content.get('story')}, {content.get('main')}") if atlas else f"{len(content['points'])} published readings" if "points" in content else f"{content['look']} look, {len(content['objects'])} object(s)" if "objects" in content else f"{len(content['pieces'])} piece(s)" if "pieces" in content else f"{len(content['pours'])} pour(s)" + (", mix" if content.get("mix") else "") + (" -> " + content["result"]["label"] if content.get("result") else "")
        log(f"  {slot}: STAGE scene ({tpl}: {what}) rendered {got:.1f}s in {time.time() - t0:.0f}s")
        return out_mp4
    except subprocess.TimeoutExpired:
        why = f"timed out after {int(time.time() - t0)}s"
    except Exception as e:
        why = f"{type(e).__name__}: {' '.join(str(e).split())[:240]}"
        if type(e).__name__ == "GpuBusy" or str(e) == "cancelled":
            failed = None   # 2026-12-14 (review VS-002): a busy GPU or a stop is not a failed scene - the revisit renders it
    finally:
        if gen is not None:
            gen.unlink(missing_ok=True)
        for pp in (plate_path, back_path):
            if pp is not None: pp.unlink(missing_ok=True)
    try:
        Path(out_mp4).unlink(missing_ok=True)
        if failed is not None:
            failed.write_text(why, encoding="utf-8")
    except Exception:
        pass
    log(f"  {slot}: STAGE scene failed ({why}); next rung")
    return None


PLATE_MOVES = ("dolly", "pan", "crane", "orbit", "pull", "close", "overhead")
SHOWCASE_MOVES = ("orbit", "crane", "overhead")   # owner 2026-12-07: the Video Factory's moves for filled gaps and generated stills


def _plate_file(image, key):
    """The picture copied (at most 2400 px wide) under the kit, where the render server can serve it. -> (src, aspect, path)."""
    from PIL import Image
    d = KIT / "atlas" / "styles" / "_plates"; d.mkdir(parents=True, exist_ok=True)
    p = d / f"{key}.jpg"
    im = Image.open(image).convert("RGB")
    if im.width > 2400: im = im.resize((2400, round(im.height * 2400 / im.width)), Image.LANCZOS)
    im.save(p, quality=93)
    return f"styles/_plates/{p.name}", im.width / im.height, p


import threading as _th
_DEPTH_LOCK = _th.Lock()   # camera_moves renders 3 sub-shots at once; the depth model runs one picture at a time


def _depth_file(image, key, log=print):
    """A smoothed greyscale depth map of the picture (white = near) under the kit. -> (src, path) or None."""
    try:
        import numpy as np
        from PIL import Image, ImageFilter
        from . import depth
        im = Image.open(image).convert("RGB")
        with _DEPTH_LOCK:
            d = depth.depth_map(im, log)
        d = (d - d.min()) / max(1e-6, float(d.max() - d.min()))
        dm = Image.fromarray((d * 255).astype("uint8")).resize((512, max(2, round(512 * im.height / im.width))), Image.BICUBIC)
        dm = dm.filter(ImageFilter.GaussianBlur(4))   # soft edges: the mesh stretches a little at a contour instead of tearing
        out = KIT / "atlas" / "styles" / "_plates" / f"{key}_depth.png"; out.parent.mkdir(parents=True, exist_ok=True); dm.save(out)
        return f"styles/_plates/{out.name}", out
    except Exception as e:
        log(f"  depth map failed ({str(e)[:100]}); a flat plate instead")
        return None


def _plate_timeout(cfg, duration):
    """owner 2026-12-08: a fixed 240 s timed out the long one-path stills (India: 3 of 9 plates). ~2.5 s of render a second
    of shot measured (8 s in 14-24 s), so the limit grows with the shot: atlas_plate_timeout_s at least, 12 s a shot second."""
    return int(max(float(cfg.get("atlas_plate_timeout_s", 240)), 12 * float(duration or 0)))


def render_plate(cfg, image, out_mp4, width=1920, height=1080, duration=6.0, move=None, log=print, slot="beat", deep=False):
    """Owner 2026-12-01: an Asset Bible picture as a flat plane in 3D under an Atlas camera move (dolly, pan, crane, orbit),
    rendered by headless Chrome - not the CPU depth parallax. -> out_mp4 or None. Never raises."""
    t0 = time.time(); gen = plate = dep = None
    if not cfg.get("plate_stills", False):   # owner 2026-12-08 (final rule): no Atlas plate / depth mesh on a still - it warped the truck ('flexed paper'). Stills get only the rigid factory moves; true 3D comes from Unreal or Blender
        log(f"  {slot}: rigid camera move instead of an Atlas plate (plate_stills off)"); return None
    try:
        node = shutil.which("node")
        if not node or not (KIT / "tools" / "render.mjs").exists():
            log(f"  {slot}: Atlas plate unavailable (Node or the kit is missing)"); return None
        out_mp4 = Path(out_mp4)
        if out_mp4.exists() and out_mp4.stat().st_size > 10000: return out_mp4
        key = hashlib.sha256(json.dumps([str(image), Path(image).stat().st_size, move, width, height, duration, slot]).encode()).hexdigest()[:12]   # slot: each beat its own move
        move = move if move in PLATE_MOVES else PLATE_MOVES[int(key, 16) % len(PLATE_MOVES)]
        src, aspect, plate = _plate_file(image, key)
        if deep and cfg.get("plate_depth_on_faces", False) is not True:
            # owner 2026-12-04 ("look at the long noses"): the depth mesh pushes each pixel toward the camera by its depth, so a
            # nose juts out and stretches as the camera moves. A picture with a face gets the flat plane (a real 3D move, no warp).
            from . import faces as _faces
            if _faces.has_face(image):
                deep = False; log(f"  {slot}: a face in the picture - flat plane, no depth mesh")
        dep = _depth_file(image, key, log) if deep else None
        # owner 2026-12-04: a 1376 px picture was pushed in 2.4x and looked smeared. The closest a move may get is set by the
        # picture's own resolution (1.35x its pixels per output pixel, at least 1.15x, at most 2x).
        try:
            from PIL import Image as _I
            with _I.open(image) as _im: iw = min(2400, _im.width)
        except Exception: iw = int(width)
        maxz = max(1.15, min(2.0, 1.35 * iw / float(width)))
        slug = f"_plate_{key}"
        content = {"name": slug, "src": src, "aspect": aspect, "move": move, "duration": round(float(duration), 2),
                   "width": int(width), "height": int(height), "maxzoom": round(maxz, 3)}
        if dep: content["depth"] = dep[0]
        gen = KIT / "atlas" / "styles" / f"{slug}.js"
        gen.write_text("window.STAGE_CONTENT = " + json.dumps(content) + ";" + chr(10) + (KIT / "templates" / "plate-atlas.js").read_text(encoding="utf-8"),
                       encoding="utf-8")
        r = procs.run_tree([node, "tools/render.mjs", "--page", "atlas/player.html", "--w", str(int(width)), "--h", str(int(height)),
                            "--style", slug, "--video", str(out_mp4.resolve()), "--samples", "1"],
                           cwd=str(KIT), capture_output=True, text=True, timeout=_plate_timeout(cfg, duration))
        if r.returncode != 0 or not out_mp4.exists() or out_mp4.stat().st_size < 10000:
            raise RuntimeError(" ".join(((r.stdout or "") + (r.stderr or "")).split()[-30:])[:240])
        log(f"  {slot}: Atlas plate ({move}{', depth mesh' if dep else ''}) rendered in {time.time() - t0:.0f}s")
        return out_mp4
    except subprocess.TimeoutExpired as e:   # owner 2026-12-08: the reason, not the start of the command line
        log(f"  {slot}: Atlas plate failed (timed out after {int(e.timeout)} s for a {float(duration):.0f} s shot)")
        return None
    except Exception as e:
        log(f"  {slot}: Atlas plate failed ({' '.join(str(e).split())[-160:]})")
        return None
    finally:
        for f in (gen, plate, dep[1] if dep else None):
            try:
                if f: f.unlink(missing_ok=True)
            except OSError:
                pass


def sentences(text):
    """The narration split into sentences (a very short one joins the next)."""
    import re as _re
    parts = [p.strip() for p in _re.split(r"(?<=[.!?])\s+", str(text or "").strip()) if p.strip()]
    out = []
    for p in parts:
        if out and len(out[-1].split()) < 5:
            out[-1] = out[-1] + " " + p
        else:
            out.append(p)
    return out


def timed_sentences(text, total):
    """[(sentence, start, end)] spread over `total` seconds by word count (speech runs at an even pace)."""
    ss = sentences(text)
    words = [max(1, len(s.split())) for s in ss]
    acc, out = 0, []
    for s, w in zip(ss, words):
        a = total * acc / sum(words); acc += w
        out.append((s, round(a, 3), round(total * acc / sum(words), 3)))
    return out


def render_sequence(cfg, parts, out_mp4, width=1920, height=1080, look=None, title="", kicker="", log=print, slot="sequence",
                    context="", plate=None, plate_kind=None, backdrop=None, scenes=None, skins=None):
    """Owner 2026-12-02: "scene per sentence". parts = [(sentence, start, end)]. The AI writes one 3D scene for EACH sentence
    (its own objects, layout and camera); the atlas player shows each while its sentence is spoken, in ONE render (one video,
    nothing stitched). look: one of scene_beats.LOOKS for every scene, else the AI's choice for the first one, kept after.
    scenes: already-written scene dicts to reuse (the same scenes in several looks). -> (out_mp4 or None, scenes)."""
    from . import scene_beats
    from .llm import LLM
    t0 = time.time(); gens = []; tmp = []
    try:
        node = shutil.which("node")
        if not node or not (KIT / "tools" / "render.mjs").exists():
            log(f"  {slot}: STAGE kit unavailable (Node or the kit is missing)"); return None, scenes
        portrait = int(height) > int(width)
        if scenes is None:
            scenes, last = [], ""
            with LLM(cfg, log) as llm:
                for k, (text, a, b) in enumerate(parts):
                    dur = max(3.0, b - a)
                    user = (f"Visual idea: show exactly what this sentence describes, as a 3D scene: {text}\n"
                            f"Narration heard over it: {text}\nThe whole narration (context only): {context[:900]}" + context_block(cfg))
                    try:
                        raw = parse_json(llm.chat(scene_beats.system(dur, portrait, last), user, max_tokens=1600))
                        sc = scene_beats.clean(raw, dur, text, portrait)
                    except Exception as e:
                        log(f"  {slot}: sentence {k + 1} has no scene ({' '.join(str(e).split())[:100]}); the one before holds")
                        sc = None
                    scenes.append(sc); last = (sc or {}).get("look", last)
                    if sc: log(f"  {slot}: sentence {k + 1}: " + ", ".join(o["kind"] + (f" ({o['label']})" if o.get("label") else "") for o in sc["objects"]))
        # a sentence with no scene keeps the previous scene on screen longer
        keep = [(sc, a, b) for sc, (_, a, b) in zip(scenes, parts)]
        merged = []
        for sc, a, b in keep:
            if sc is None and merged: merged[-1] = (merged[-1][0], merged[-1][1], b)
            elif sc is not None: merged.append((sc, a, b))
        if not merged:
            raise RuntimeError("no sentence got a scene")
        merged[0] = (merged[0][0], 0.0, merged[0][2])
        key = hashlib.sha256(json.dumps([merged, look, title, kicker, width, height, str(plate or ""), str(backdrop or "")], sort_keys=True, default=str).encode()).hexdigest()[:12]
        slug = f"_seq_{key}"
        first_look = look if look in scene_beats.LOOKS else merged[0][0].get("look")
        photo = back = None
        if plate and Path(plate).is_file():
            psrc, pasp, pp = _plate_file(plate, key); tmp.append(pp); photo = {"src": psrc, "aspect": pasp, "kind": plate_kind or "character"}
        if backdrop and Path(backdrop).is_file():
            bsrc, basp, bp = _plate_file(backdrop, key + "_bg"); tmp.append(bp); back = {"src": bsrc, "aspect": basp}
        tpl = (KIT / "templates" / "scene-atlas.js").read_text(encoding="utf-8")
        # skins: [{"name", "path", "words", "motion"}] - Flow pictures cut out and wrapped on bending meshes
        sk_ok, sk_src = [], {}
        for s_ in skins or []:
            got = cutout(s_["path"], f"{key}_{s_['name']}")
            if got:
                tmp.append(got[2]); sk_src[s_["name"]] = {"src": got[0], "aspect": round(got[1], 3)}
                s_ = dict(s_, split=shoulders(got[2]) if s_.get("rig", True) else None)
                if s_["split"]: log(f"  {slot}: {s_['name']} rigged: body {s_['split'][0]:.2f}-{s_['split'][1]:.2f} of its width, a wing each side")
                sk_ok.append(s_)
            else:
                log(f"  {slot}: no clear subject in the {s_['name']} picture; not used as a skin")
        src, seq, prev = [], [], None
        for i, (sc, a, b) in enumerate(merged):
            sk = skin_for(sk_ok, next((t for t, a2, _ in parts if abs(a2 - a) < 1e-6), ""), prev) if sk_ok else None
            if sk: prev = sk; sc = with_skin(sc, sk)
            c = json.loads(json.dumps(sc))
            if sk_src: c["skins"] = sk_src
            c.update(name=f"{slug}_{i}", duration=round(b - a, 3), width=int(width), height=int(height), look=first_look)
            if title or kicker: c.update(title=title, kicker=kicker)
            if i: c["steady"] = True   # the label stays put across sentences (no fade-in flash at each one)
            objs = list(c.get("objects") or [])
            in_room = any(o.get("kind") == "room" for o in objs)   # a place is never covered by a board or a plate
            if photo and not in_room: c["photo"] = photo; objs = [{"kind": "photo", "at": [-0.75, -0.3], "motion": "rise"}] + objs[:6]
            if back and not in_room: c["backdrop"] = back; objs = [{"kind": "backdrop", "at": [0, -1], "motion": "fade"}] + objs[:7]
            c["objects"] = objs
            src.append("window.STAGE_CONTENT = " + json.dumps(c, ensure_ascii=False) + ";\n" + tpl)
            seq.append({"start": round(a, 3), "end": round(b, 3)})
        src.append("window.STAGE_SEQUENCE = " + json.dumps(seq) + ";")
        gen = KIT / "atlas" / "styles" / f"{slug}.js"; gens.append(gen)
        gen.write_text("\n".join(src), encoding="utf-8")
        out_mp4 = Path(out_mp4)
        r = procs.run_tree([node, "tools/render.mjs", "--page", "atlas/player.html", "--w", str(int(width)), "--h", str(int(height)),
                            "--style", slug, "--video", str(out_mp4.resolve()), "--samples", str(int(cfg.get("stage_samples", 24)))],
                           cwd=str(KIT), capture_output=True, text=True, timeout=int(cfg.get("stage_sequence_timeout_s", 1800)))
        if r.returncode != 0 or not out_mp4.exists():
            raise RuntimeError("render failed: " + (" ".join(((r.stdout or "") + (r.stderr or "")).split()[-30:])[:240]
                                                    or f"the renderer quit with exit code {r.returncode} and no output"))
        log(f"  {slot}: STAGE sequence ({first_look} look, {len(merged)} scene(s)) rendered in {time.time() - t0:.0f}s")
        return out_mp4, scenes
    except subprocess.TimeoutExpired:
        log(f"  {slot}: STAGE sequence timed out after {int(time.time() - t0)}s"); return None, scenes
    except Exception as e:
        log(f"  {slot}: STAGE sequence failed ({type(e).__name__}: {' '.join(str(e).split())[:200]})"); return None, scenes
    finally:
        for f in gens + tmp:
            try: f.unlink(missing_ok=True)
            except OSError: pass


# owner 2026-12-02: "use the Flow images as materials on the 3D geometry". A skin is a cut-out Flow picture (alpha) that the
# scene template wraps on a bending mesh; the drawn stand-ins (extruded polygons, lathes, shards, the airliner) give way to it
STANDINS = ("extrude", "lathe", "fragments", "airliner", "box", "cylinder", "sphere", "person", "photo")
# owner 2026-12-02: "drop the arrows - the motion should explain the physics": no arrows, paths, rings or pointers beside a Flow
# subject; only props that carry information of their own (a figure on a screen, bars, a gauge, a clock, racks, buildings)
KEEP_WITH_SKIN = ("screen", "bars", "gauge", "clock", "rack", "building")


def cutout(image, key):
    """The subject of a Flow picture with its background removed, cropped to it (PNG with alpha, under the kit).
    -> (src, aspect, path) or None when no clear subject is found."""
    import os
    from PIL import Image
    from . import config
    os.environ.setdefault("U2NET_HOME", str(config.ROOT / "models" / "u2net"))
    from rembg import remove, new_session
    d = KIT / "atlas" / "styles" / "_plates"; d.mkdir(parents=True, exist_ok=True)
    p = d / f"{key}.png"
    im = Image.open(image).convert("RGB")
    if im.width > 1600: im = im.resize((1600, round(im.height * 1600 / im.width)), Image.LANCZOS)
    fg = remove(im, session=new_session("u2net"))
    box = fg.split()[-1].point(lambda v: 255 if v > 40 else 0).getbbox()
    if not box or (box[2] - box[0]) * (box[3] - box[1]) < 0.02 * im.width * im.height:
        return None
    fg = fg.crop(box); fg.save(p)
    return f"styles/_plates/{p.name}", fg.width / fg.height, p


def shoulders(png):
    """Where a spread-wing bird's body ends and each wing starts, as fractions of the cut-out's width: the body is the run of
    columns around the tallest one (head to tail) that stay at least 55% of its height. None when the outline is not a bird
    with a wing to each side (a side view, a perched bird, a bone)."""
    import numpy as np
    from PIL import Image
    a = np.asarray(Image.open(png).split()[-1], dtype=np.float32) / 255
    h, w = a.shape
    if w < 1.4 * h:
        return None
    col = (a > 0.4).sum(0).astype(np.float32)
    col = np.convolve(col, np.ones(9) / 9, mode="same")
    c = int(np.argmax(col[w // 4: 3 * w // 4])) + w // 4
    thr = 0.55 * col[c]
    l = c
    while l > 0 and col[l - 1] >= thr: l -= 1
    r = c
    while r < w - 1 and col[r + 1] >= thr: r += 1
    fl, fr = l / w, (r + 1) / w
    if not (0.15 <= fl <= 0.48 and 0.52 <= fr <= 0.85) or (fr - fl) > 0.45:
        return None
    left_mass, right_mass = col[:l].sum(), col[r + 1:].sum()
    if min(left_mass, right_mass) < 0.5 * max(left_mass, right_mass):
        return None
    return [round(fl, 4), round(fr, 4)]


def skin_for(skins, text, prev=None):
    """The skin whose words the sentence says most (else the one before, else the first)."""
    t = str(text or "").lower()
    best = max(skins, key=lambda s: sum(1 for w in s.get("words", []) if w.lower() in t), default=None)
    if best and any(w.lower() in t for w in best.get("words", [])):
        return best
    return prev or (skins[0] if skins else None)


def with_skin(scene, skin):
    """A scene whose drawn stand-ins give way to the skin (centre, large); at most two simple props stay, unlabelled, aside."""
    c = json.loads(json.dumps(scene))
    setting = [o for o in c.get("objects") or [] if o.get("kind") in ("water", "walls", "room")]   # the stage itself, not props
    keep = [o for o in c.get("objects") or [] if o.get("kind") in KEEP_WITH_SKIN][:2]
    for i, o in enumerate(keep):
        o["label"] = ""
        if abs(o["at"][0]) < 0.5: o["at"][0] = 0.62 if i % 2 == 0 else -0.62
    if skin.get("split"):   # a spread-wing bird: rigged (body + two jointed wings), never a bending card
        c["objects"] = [{"kind": "rig", "skin": skin["name"], "split": skin["split"], "label": "", "color": "", "at": [0.0, 0.0],
                         "size": "m", "enter": 0.0, "motion": "fade", "motion2": "glide" if skin.get("motion") == "glide" else "flap",
                         "hz": skin.get("hz")}] + keep
        return c
    c["objects"] = setting + [{"kind": "skin", "skin": skin["name"], "label": "", "color": "", "at": [0.0, 0.0], "size": "l",
                               "enter": 0.0, "motion": "fade", "motion2": skin.get("motion") or "sway"}] + keep
    return c


def render_pattern(cfg, out_mp4, width=1920, height=1080, duration=6.0, look=None, log=print, slot="pattern"):
    """Owner 2026-12-03: when no rung fires, "just make a random pattern on STAGE and narrate over it". Rings, spheres and
    pulses drift in the video's look; no model call, no words. -> out_mp4 or None."""
    import random
    from . import scene_beats
    rnd = random.Random(str(slot))
    look = look if look in scene_beats.LOOKS else rnd.choice(sorted(scene_beats.LOOKS))
    colors = ["teal", "amber", "blue", "violet", "cyan", "gold"]
    objs = []
    for i, kind in enumerate(rnd.sample(["ring", "sphere", "signal", "ring", "sphere"], 4)):
        objs.append({"kind": kind, "label": "", "color": rnd.choice(colors), "at": [round(rnd.uniform(-0.8, 0.8), 2), round(rnd.uniform(-0.5, 0.5), 2)],
                     "size": rnd.choice(["s", "m", "l"]), "enter": round(0.2 + i * 0.5, 2), "motion": rnd.choice(["grow", "rise", "fade"])})
    content = {"look": look, "kicker": "", "title": "", "line": "", "camera": rnd.choice(["orbit", "dolly", "crane"]), "objects": objs}
    try:
        content = scene_beats.clean(content, float(duration), "", int(height) > int(width))
        content.update(look=look, kicker="", title="")
    except Exception as e:
        log(f"  {slot}: pattern not built ({str(e)[:80]})"); return None
    clip, _ = render_sequence(cfg, [("", 0.0, float(duration))], out_mp4, width, height, look=look, log=log, slot=slot, scenes=[content])
    return clip
