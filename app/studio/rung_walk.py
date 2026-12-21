"""Explainer picture walk. Every rung logs `  {id}: {name}: failed|skipped|fired: {reason}`.

The shared order is SHARED_RUNG_NAMES. Illustration is a terminal floor, logged
after three.js and before the card. A flight-path slot calls Unreal (T_DataWall)
before motion. A cabin prompt does not. Motion, three.js, and illustration fail
when the picture is the wrong side of the subject (an interior prompt does not
accept an exterior cartoon).
"""
import re
import shutil
from pathlib import Path

from . import coherence
from .rungs import SHARED_RUNG_NAMES

# A shot of the flight itself, inside a narration that already names the diversion.
FLIGHTISH = re.compile(
    r"\b(descent|descended|dive|dived|diving|aerial|in flight|flying|sky|cruise|approach|"
    r"runway|airliner|aircraft|jet|plane|altitude|flight path)\b",
    re.I,
)
EXTERIOR_SCENES = {"sky", "airport", "sea", "city"}
INTERIOR_SCENES = {"cockpit", "cabin"}
PATHISH = re.compile(r"\b(T_DataWall|flight[- ]path|route|descent path)\b", re.I)
OFF_REASON = re.compile(r"\b(off|not set up|not configured|not on)\b", re.I)


def fmt(slot_id, name, status, why):
    why = re.sub(r"\s+", " ", str(why or "").strip())
    return f"  {slot_id}: {name}: {status}: {why}"


def motion_needed(text):
    """owner 2026-12-07 ("Grok should only be used if a moving clip is absolutely necessary"): the line calls for movement -
    a physical action, figures that build, a physics trigger (the same tests that put .js / Rapier first)."""
    if not text: return False
    try:
        from . import atlas_beats, physics_react
        return bool(atlas_beats.kind(text) or atlas_beats.action(text) or physics_react.triggered(text))
    except Exception:
        return False


def narrative(text):
    """A sentence, not a hard number: no figure the Atlas data looks would draw (atlas_beats.kind)."""
    if not text: return False
    try:
        from . import atlas_beats
        return not atlas_beats.kind(text)
    except Exception:
        return True


def atlas_first(names, text):
    """Owner 2026-12-07 (India Short beat 2, a text card on black): "If a beat is narrative ... the Director must send the
    DeepSeek Visual Prompt to the Atlas .js engine first ... If Atlas doesn't fit, use the pictures from the Flow batch."
    A narrative beat's STAGE scene ("blender", the Atlas kit, 10-20 s) goes right after the archive / source evidence and
    before the Flow picture; an abstract STAGE pattern stands right before the card (the card is the very last resort).
    Setting: narrative_atlas_first (true)."""
    names = list(names)
    try:
        from . import config
        on = config.load().get("narrative_atlas_first", True)
    except Exception:
        on = True
    if not on or not text:
        return names
    if narrative(text) and not motion_needed(text):   # a movement beat already leads with Rapier / .js / STAGE
        if "blender" in names: names.remove("blender")
        if "flow_batch" in names:
            at = names.index("flow_batch")
        else:
            lead = [n for n in ("archive", "source", "asset_bible") if n in names]
            at = max(names.index(n) for n in lead) + 1 if lead else 0
        names.insert(at, "blender")
    if "card" in names:
        if "animated_still" in names:
            names.remove("animated_still")
        names.insert(names.index("card"), "animated_still")
    return names


def static_first(names, text):
    """A beat that needs no movement takes the fast static AI image (Cloudflare FLUX first, ~9 s) before Grok (~75 s a
    still, longer for a clip): Grok only where a moving clip is needed (owner 2026-12-07, India explainer: 19 Grok stills
    in 23.7 min)."""
    names = list(names)
    if "grok" in names and "ai_image" in names and names.index("ai_image") > names.index("grok") and not motion_needed(text):
        names.remove("ai_image"); names.insert(names.index("grok"), "ai_image")
    return names


def stock_early(names, text=None):
    """owner 2026-12-10 ("maybe you should try stock video first, if you find the prompt did not give you exactly what you
    were looking for"): real stock footage (web_stock: a private-window search, Pexels / Pixabay in turn) is tried right
    after the source moment, before STAGE, Flow and the AI pictures; a clip still has to pass the fit check, else the ladder
    goes on. A beat about figures keeps its chart first (stock cannot draw numbers). Setting stock_early (default on)."""
    names = list(names)
    try:
        from . import config
        if not config.load().get("stock_early", True): return names
    except Exception:
        pass
    if "stock" not in names: return names
    if text:
        try:
            from . import atlas_beats
            if atlas_beats.kind(text): return names
        except Exception:
            pass
    names.remove("stock")
    at = 0
    while at < len(names) and names[at] in ("source", "snapshot"): at += 1   # the source moment (or its evidence) stays first
    names.insert(at, "stock")
    return names


def walk_names(text=None):
    """Shared rungs, with illustration logged once, immediately before the card.
    Owner 2026-11-30: a beat about figures (statistics, a ranking, a table, a series) is rendered out of band: the Blender
    rung (STAGE kit, atlas Data Skyline) goes first, before stock search and AI pictures. If it can't draw the beat, the
    usual order follows."""
    names = list(SHARED_RUNG_NAMES)
    if "illustration" not in names:
        names.insert(names.index("card"), "illustration")
    # owner 2026-11-30: "since stock media is the first rung, maybe it should be demoted". Seaweed job: 131 stock searches
    # failed (~23 s each, 49 min) for 32 hits, while the AI picture rungs fired 47 of 50 times. Stock now comes after them.
    # owner 2026-12-07: stock is a true last resort - below Unreal and Rapier too (stock_after may list several rungs:
    # stock goes right after the LAST of them that is in the walk)
    after = [a for a in _stock_after() if a in names]
    if after and "stock" in names:
        names.remove("stock")
        names.insert(max(names.index(a) for a in after) + 1, "stock")
    if text and "blender" in names:
        from . import atlas_beats
        if atlas_beats.kind(text) or atlas_beats.action(text):   # figures, and (owner 2026-12-02) physical actions
            # owner 2026-12-04 eve: "no need to pull blender first. Use .js and rapier first because it makes the fastest videos"
            # ("blender" is the atlas STAGE kit - a three.js scene for the beat; real Blender templates are off): .js too
            front = [n for n in ("physics_react", "blender", "threejs") if n in names]   # (never "motion": the floor, 2026-12-10)
            for n in front: names.remove(n)
            names[0:0] = front
        else:   # owner 2026-12-04 eve: "used judiciously when context calls for it ... if nothing fits, don't force it" -
            names.remove("blender")   # never a fall-through for a beat that doesn't ask for it: a static picture instead
    from .rungs import physics_after_stage
    names = physics_after_stage(names)
    if text: names = static_first(names, text)
    if text and "stylized" in names and "threejs" in names and names.index("stylized") > names.index("threejs"):
        from . import stylized   # owner 2026-12-14: a historical beat tries the woodcut / sketch before the three.js scene
        if stylized.historical(text):
            names.remove("stylized"); names.insert(names.index("threejs"), "stylized")
    try:   # owner 2026-12-07: rungs the idle postmortem found failing most of the time move down to just above the floor
        from . import postmortem
        names = postmortem.apply(names)
    except Exception:
        pass
    return names


STOCK_AFTER = "chatgpt_chain,unreal,physics_react"


def _stock_after():
    """The rungs stock footage follows (setting stock_after, comma-separated; "" = stock first)."""
    try:
        from . import config
        v = config.load().get("stock_after", STOCK_AFTER)
    except Exception:
        v = STOCK_AFTER
    if v is None: v = STOCK_AFTER
    return [a.strip() for a in str(v).split(",") if a.strip()]


def asked_place(text):
    """'interior' or 'exterior' when the prompt names one side and not the other."""
    blob = text or ""
    inside = bool(coherence.INTERIOR.search(blob))
    outside = bool(coherence.EXTERIOR.search(blob))
    if inside and not outside:
        return "interior"
    if outside and not inside:
        return "exterior"
    return None


def is_flight_path(prompt, section_vo=""):
    """A descent / flight-path shot. A cabin (or any interior) prompt is not one."""
    if asked_place(prompt) == "interior":
        return False
    from . import flight_path
    if flight_path.for_narration(prompt or ""):
        return True
    if not flight_path.for_narration(section_vo or ""):
        return False
    return bool(FLIGHTISH.search(prompt or ""))


def _picture_bits(picture):
    if picture is None:
        return {}, ""
    if isinstance(picture, dict):
        g = picture.get("g") if isinstance(picture.get("g"), dict) else picture
        text = " ".join(str(picture.get(k) or "") for k in ("how", "template", "why", "kind"))
        text += " " + " ".join(str(g.get(k) or "") for k in ("scene", "kind", "shape", "aircraft", "template"))
        return g, text
    return {}, str(picture)


def _exterior_picture(picture):
    g, text = _picture_bits(picture)
    scene = str(g.get("scene") or "")
    if scene in EXTERIOR_SCENES:
        return True
    if g.get("kind") == "silhouette" and str(g.get("shape") or "") in ("airliner", "jet", "aircraft"):
        return True
    if PATHISH.search(text):
        return True
    return bool(coherence.EXTERIOR.search(text) and not coherence.INTERIOR.search(text))


def _interior_picture(picture):
    g, text = _picture_bits(picture)
    scene = str(g.get("scene") or "")
    if scene in INTERIOR_SCENES:
        return True
    if g.get("kind") in ("cabin",) or g.get("shape") in ("cabin",):
        return True
    return bool(coherence.INTERIOR.search(text) and not coherence.EXTERIOR.search(text) and not PATHISH.search(text))


def picture_matches(prompt, picture):
    """(ok, why). An interior prompt rejects an exterior cartoon. An unseen picture fails closed."""
    want = asked_place(prompt)
    if not want:
        return True, ""
    g, text = _picture_bits(picture)
    scene = str(g.get("scene") or g.get("shape") or "")
    if want == "interior" and _exterior_picture(picture):
        return False, f"interior prompt, exterior cartoon (scene {scene or 'exterior'})"
    if want == "exterior" and _interior_picture(picture):
        return False, f"exterior prompt, interior picture (scene {scene or 'interior'})"
    if isinstance(picture, dict) and picture.get("subject_ok") and not (
        (want == "interior" and _exterior_picture(picture)) or (want == "exterior" and _interior_picture(picture))
    ):
        return True, ""
    if want == "interior" and _interior_picture(picture):
        return True, ""
    if want == "exterior" and _exterior_picture(picture):
        return True, ""
    return False, "picture was not checked against the subject"


def slot_illustration(ctx):
    """The illustration for this slot. The slot prompt decides the scene, not the whole section."""
    if "illustration" in ctx:
        return ctx.get("illustration")
    from . import illustrate
    prompt = ctx.get("prompt") or ""
    sec = {"id": str(ctx.get("slot_id") or ""), "vo": prompt, "still_prompt": prompt}
    opts = illustrate.options(sec, ctx.get("ents") or [])
    return opts[0] if opts else None


from . import made_with

REBRIEF = {"blender", "threejs", "physics_react"}   # the 3D rungs the Director writes an engine brief for (engine_prompt)


def climb(slot_id, prompt, section_vo, attempt, log, stop=None, names=None, guard=None):
    """Try each rung. After one fires, the rest are logged skipped by name. -> the name that fired, or None.
    `guard` (rung_guard.for_job(job)): a passing failure is retried once; a rung that keeps failing is off for the job."""
    from . import rung_guard
    stop = stop or (lambda: False)
    if guard is not None:
        guard.beat_id = slot_id
    fired = None
    deferred = []   # owner 2026-12-21: rungs that timed out - the walk moved on; they get one more try before the floor
    order = list(names or walk_names())
    i = 0
    while i < len(order):
        name = order[i]; i += 1
        if stop():
            raise RuntimeError("cancelled")
        if fired:
            log(fmt(slot_id, name[1] if isinstance(name, tuple) else name, "skipped", f"{fired} already fired"))
            continue
        if deferred and name in REVISIT_BEFORE:   # every other picture rung had its turn: revisit the timed-out ones first
            back = deferred[:]; deferred.clear()
            log(f"  {slot_id}: revisiting {', '.join(back)} (timed out earlier) before {name}")
            order[i - 1:i - 1] = [("revisit", n) for n in back]
            name = order[i - 1]
        revisit_try = isinstance(name, tuple)
        if revisit_try:
            name = name[1]

        def one(name=name):
            made_with.begin()   # owner 2026-12-11: the exact prompt that made the picture, under the beat
            try:
                status, why, payload = attempt(name)
            except Exception as e:
                if str(e) == "cancelled" or type(e).__name__ == "Paused":
                    raise
                status, why, payload = "failed", f"{type(e).__name__}: {str(e)[:120]}", None
            if status not in ("failed", "skipped", "fired"):
                status, why = "failed", why or "no result"
            if status == "fired" and name in ("illustration", "motion", "threejs"):
                ok, reason = picture_matches(prompt, payload if payload is not None else {"how": why})
                if not ok:
                    status, why = "failed", reason
            ctx = payload.pop("_ctx", None) if isinstance(payload, dict) else None
            if status == "fired":
                from . import render_gate
                clip = render_gate.path_of(payload)
                if clip and ctx is not None:
                    idea = str((ctx.get("visual") or {}).get("prompt") or "") if isinstance(ctx.get("visual"), dict) else ""
                    ok, reason = render_gate.check(ctx.get("cfg") or {}, clip, prompt, name, ctx.get("work"), log, idea=idea)
                    if not ok:
                        status, why = "failed", reason
                        v = ctx.get("visual")
                        if v is not None:
                            v.pop("picture", None)
            if ctx is not None:
                ctx.pop("engine_feedback", None)
            made = made_with.take()
            if status == "fired":
                if not made and isinstance(payload, dict):
                    made = " ".join(str(payload.get("prompt") or payload.get("brief") or "").split())
                    made = f"[{name}] {made}" if made else ""
                made_with.keep(slot_id, made or f"[{name}] {why} (no prompt: not generated from text)")
                log(f"  {slot_id}: {name}: made with: {made or why + ' (no prompt: not generated from text)'}")
            return status, why, payload
        res, off = rung_guard.run(guard, name, one, lambda r: r[0], lambda r: r[1], log, f"  {slot_id}: ", stop)
        if off:
            log(fmt(slot_id, name, "skipped", off))
            continue
        status, why, payload = res
        log(fmt(slot_id, name, status, why) + (" (revisit)" if revisit_try else ""))
        if status == "fired":
            fired = name
        elif status == "failed" and not revisit_try and rung_guard.TIMED_OUT.search(str(why or "")):
            deferred.append(name)
    return fired


# the floor of the ladder: a rung that timed out earlier is tried once more before the walk settles on one of these
REVISIT_BEFORE = {"stylized", "animated_still", "motion", "hyperframes", "card", "whiteboard"}


def _apply_motion(ctx, clip, tag):
    from . import rung_guard
    rung_guard.check_live()
    v = ctx.get("visual")
    job = ctx.get("job")
    if job and clip and v is not None:
        dest = Path(job) / "motion" / f"{v['id']}.mp4"
        dest.parent.mkdir(parents=True, exist_ok=True)
        src = Path(clip)
        if src.resolve() != dest.resolve():
            shutil.copy(src, dest)
    if v is not None:
        v["type"] = "motion"
        v.pop("g", None)
        v.pop("picture", None)   # a still kept by an earlier attempt or run is not this rung's picture (s5_2, 2026-11-30)
        v["tag"] = tag


def _apply_card(ctx):
    from . import rung_guard
    rung_guard.check_live()
    v = ctx.get("visual")
    if v is None:
        return
    text = " ".join((ctx.get("prompt") or ctx.get("section_vo") or "").split()[:12]) or "..."
    v["type"] = "motion"
    v.pop("picture", None)
    v["g"] = {"kind": "headline", "kicker": "", "text": text, "sub": ""}
    v["tag"] = "HEADLINE"


def _repair_ctx(ctx):
    work = Path(ctx["work"])
    work.mkdir(parents=True, exist_ok=True)
    return {
        "cfg": ctx.get("cfg") or {}, "log": ctx.get("log") or (lambda _m: None),
        "vo": ctx.get("prompt") or "", "job": ctx.get("job") or work, "work": work,
        "mp4": Path(ctx["src_mp4"]) if ctx.get("src_mp4") else work / "none.mp4", "vert": ctx.get("height", 1080) > ctx.get("width", 1920), "W": ctx.get("width", 1920), "H": ctx.get("height", 1080),
        "a": 0.0, "b": 6.0, "need": 6.0, "key": str(ctx.get("slot_id") or "slot"),
        "images": ctx.setdefault("images", []),
        "seed": ctx.get("seed"),   # the Asset Bible picture the video rung animates
        "seed_kind": ctx.get("seed_kind"),
        "backdrop": ctx.get("backdrop"),   # the Asset Bible location behind a STAGE scene
    }


def _qa_image(ctx, img):
    from . import qa
    from .llm import qa_available
    cfg = ctx.get("cfg") or {}
    if img and not qa_available(cfg) and cfg.get("image_qa", True) is not False and cfg.get("vet_provider", "local") == "local":
        # owner 2026-11-30: with no cloud checker set, every AI picture asking for a place was made and then thrown away
        # (~28 min a video). The local Ollama vision model that vets stock clips checks it instead.
        cfg = dict(cfg, qa_provider="local", image_qa=True)
    if not img or not qa_available(cfg):
        return False, "picture was not checked against the subject" + ("" if img else " (no picture)")
    good, issue = qa.check(cfg, img, ctx.get("prompt") or "")
    if str(issue or "").startswith("qa-"):   # 12-16: say WHY the check failed (job 141425 b1 lost 1 min with no reason)
        return False, f"picture was not checked against the subject ({str(issue)[:100]})"
    if not good:
        return False, issue or "picture does not match the subject"
    return True, ""


def _try_wangp(ctx):
    """WanGP still for this slot's prompt. The held worker is reused. A place prompt that was not checked does not pass."""
    from .illustrate import wangp_lock
    prompt = ctx.get("prompt") or ""
    lock = wangp_lock({"vo": prompt, "still_prompt": prompt}, ctx.get("ents") or [])
    if lock:
        return "skipped", lock, None
    from . import gpu_lock
    if gpu_lock.light_skip("WanGP still"):
        return "skipped", gpu_lock.BUSY, None
    wg = ctx.get("wg")
    if wg is None:
        return "failed", "WanGP is not running", None
    from .render import _still
    work = Path(ctx["work"])
    work.mkdir(parents=True, exist_ok=True)
    png = work / "wangp.png"
    try:
        ok = _still(ctx.get("cfg") or {}, wg, ctx.get("log") or (lambda _m: None), prompt, png, 4242,
                    ctx.get("stop") or (lambda: False), f"WanGP {ctx.get('slot_id')}")
    except Exception as e:
        if str(e) == "cancelled":
            raise
        return "failed", f"WanGP unavailable ({str(e)[:80]})", None
    if not ok or not png.exists():
        return "failed", "WanGP made no usable still", None
    if asked_place(prompt):
        ok_pic, reason = _qa_image(ctx, png)
        if not ok_pic:
            return "failed", reason, {"image": str(png)}
    v = ctx.get("visual")
    job = ctx.get("job")
    from . import rung_guard
    rung_guard.check_live()
    if job and v is not None:
        dest = Path(job) / "stills" / f"{v['id']}.jpg"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(png, dest)
        v["type"] = "still"
        v.pop("g", None)
        v["tag"] = "GENERATED"
    return "fired", "WanGP still", {"how": "WanGP still", "subject_ok": bool(asked_place(prompt)), "image": str(png), "_ctx": ctx}


def _qc_handler(name, ctx):
    """Call the shared rung. The slot prompt is the narration, so a cabin is not drawn from the section's jet."""
    from . import qc_repair
    fn = dict(qc_repair.RUNGS).get(name)
    if fn is None:
        return "failed", f"{name} is not on the shared ladder", None
    rctx = _repair_ctx(ctx)
    if name in ("threejs", "physics_react"):
        rctx["brief"] = engine_brief(ctx, name)
    clip, img, why = fn(rctx)
    return _fire_picture(ctx, name, clip, img, why)


def engine_brief(ctx, engine):
    """The Director's build list for a 3D engine (engine_prompt), from the beat's visual prompt and, after a rejected render,
    the 3D check's reason. -> "" when none (the engine gets the original prompt)."""
    from . import engine_prompt
    v = ctx.get("visual") if isinstance(ctx.get("visual"), dict) else {}
    idea = v.get("template_prompt") or v.get("prompt") or ctx.get("stage_prompt") or ctx.get("prompt") or ""
    brief = engine_prompt.rewrite(ctx.get("cfg") or {}, engine, idea, ctx.get("prompt") or "", ctx.get("engine_feedback") or "",
                                  ctx.get("log") or print)
    if brief:
        (ctx.get("log") or print)(f"  {ctx.get('slot_id')}: Director's {engine} brief{' (after the check)' if ctx.get('engine_feedback') else ''}: "
                                  + " / ".join(x.strip() for x in brief.splitlines() if x.strip())[:220])
    return brief


def picture_attempt(ctx, img, label, name="flow_batch"):
    """A picture made elsewhere (the Flow batch) offered to this beat like any picture rung: image-to-video, frame check,
    subject check, the kept still for the camera-move sub-shots. -> (status, why, payload)."""
    from . import qc_repair
    clip, img2, why = qc_repair._img_rung(_repair_ctx(ctx), Path(img), label)
    return _fire_picture(ctx, name, clip, img2 or img, why)


TAGS = {"grok": "GENERATED · GROK", "imagebot": "GENERATED · GROK"}   # the on-screen tag (and the altered-content disclosure) a rung's picture carries


def _fire_picture(ctx, name, clip, img, why):
    from . import rung_guard
    rung_guard.check_live()
    if not clip:
        from .rungs import not_here
        why = why or "nothing produced"
        status = "skipped" if OFF_REASON.search(str(why)) or not_here(why) else "failed"
        return status, why, None
    payload = {"how": why or name, "image": str(img) if img else "", "clip": str(clip), "_ctx": ctx}
    ok, reason = picture_matches(ctx.get("prompt") or "", payload)
    if not ok and str(reason).startswith("picture was not checked") and img:
        ok, reason = _qa_image(ctx, img)
        if ok:
            payload["subject_ok"] = True
    if not ok:
        return "failed", reason, payload
    _apply_motion(ctx, clip, TAGS.get(name, str(name).upper()))
    v, job = ctx.get("visual"), ctx.get("job")
    if img and v is not None and job and Path(img).is_file():   # keep the still: the explainer cuts it into camera-move sub-shots
        dest = Path(job) / "stills" / f"{v['id']}_pic{Path(img).suffix or '.jpg'}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        if Path(img).resolve() != dest.resolve(): shutil.copy(img, dest)
        v["picture"] = str(dest.relative_to(job)).replace("\\", "/")
    return "fired", why or name, payload


def _switched_off(name, cfg):
    """(skipped, reason) when this rung's switch is off. None when it should be called."""
    flags = {
        "chatgpt_chain": ("chatgpt_chain_on", True, "ChatGPT chain is off"),
        "cloud": ("cloud_on", True, "cloud generation is off"),
        "meta_chain": ("meta_chain_on", True, "Meta image chain is not on"),
        "ai_image": ("imagegen_on", True, "image generation is off"),
        "blender": ("blender_on", True, "blender is off"),
        "marble": ("marble_on", False, "World Labs Marble not set up (marble_on is off)"),
        "studio3d": ("studio3d_on", True, "studio3d is off"),
        "motion": ("motion_rung", True, "motion graphics are off"),
        "hyperframes": ("hyperframes_on", True, "hyperframes is off"),
        "threejs": ("threejs_on", True, "threejs is off"),
        "physics_react": ("physics_react_on", True, "physics_react is off"),
        "grok": ("grok_rung_on", True, "the Grok rung is off"),
        "imagebot": ("imagebot_enabled", True, "the ImageBot rung is off"),
    }
    if name == "video" and not cfg.get("meta_video_on", True) and not cfg.get("flow_on", False):
        return "skipped", "no video provider is on"
    row = flags.get(name)
    if row and not cfg.get(row[0], row[1]):
        return "skipped", row[2]
    return None


def physics_picture(ctx):
    """The Asset Bible picture printed across the physics wall/tower: the beat's object or place, never a person's face
    (a face smashed to pieces reads as violence, not explanation)."""
    if ctx.get("seed") and ctx.get("seed_kind") != "character" and Path(str(ctx["seed"])).is_file():
        return ctx["seed"]
    return ctx.get("backdrop") if ctx.get("backdrop") and Path(str(ctx["backdrop"])).is_file() else None


def physics_attempt(ctx):
    """physics_react (owner 2026-12-04): a line with real physics -> its own Rapier .mp4, slotted like any clip."""
    from . import physics_react
    from .rungs import not_here
    cfg = ctx.get("cfg") or {}
    clip, why = physics_react.make(cfg, ctx.get("prompt") or "", float(ctx.get("duration") or 6.0), ctx.get("width", 1920),
                                   ctx.get("height", 1080), ctx["work"], ctx.get("log") or print,
                                   key=f"phys_{ctx.get('slot_id') or 'slot'}", picture=physics_picture(ctx),
                                   brief=engine_brief(ctx, "physics_react") if physics_react.triggered(ctx.get("prompt") or "") else "")
    if not clip:
        return ("skipped" if not_here(why) or OFF_REASON.search(str(why)) else "failed"), why, None
    _apply_motion(ctx, clip, "GENERATED · PHYSICS")
    return "fired", why, {"clip": str(clip), "how": why, "_ctx": ctx}


def production_attempt(name, ctx):
    """One rung of the explainer walk. -> (status, why, payload)."""
    cfg = ctx.get("cfg") or {}
    prompt = ctx.get("prompt") or ""
    section = ctx.get("section_vo") or ""
    if name == "stock":
        return "failed", ctx.get("stock_why") or "nothing suitable", None
    if name == "archive":   # the planner's public-domain / CC picks: only the director walks fetch them
        return "skipped", "no planned archive media here", None
    if name == "unreal":
        if not cfg.get("unreal_on", True):
            return "skipped", "unreal is off", None
        if not ctx.get("director") and not is_flight_path(prompt, section):
            return "skipped", "not a route or flight-path beat", None
        fn = ctx.get("render_unreal")
        if not fn:
            return "failed", "Unreal was not called", None
        clip, why = fn(ctx)
        if not clip:
            return "failed", why or "Unreal MRQ produced nothing", None
        if not Path(clip).is_file():
            return "failed", "Unreal output missing", None
        payload = {"template": "T_DataWall", "how": why or "T_DataWall", "clip": str(clip), "subject_ok": bool(ctx.get("director")),
                   "_ctx": ctx}
        ok, reason = picture_matches(prompt, payload)
        if not ok:
            return "failed", reason, payload
        _apply_motion(ctx, clip, "UNREAL")
        return "fired", why or "T_DataWall", payload
    if name == "illustration":
        item = slot_illustration(ctx)
        if not item:
            return "failed", "no illustration fits this prompt", None
        ok, why = picture_matches(prompt, item)
        if not ok:
            return "failed", why, item
        paint = ctx.get("render_illustration")
        if not paint:
            return "failed", "illustration was not rendered", None
        if not paint(ctx, item):
            return "failed", "illustration render failed", item
        scene = (item.get("g") or {}).get("scene") or (item.get("g") or {}).get("shape") or item.get("rung") or "illustration"
        return "fired", f"scene {scene}", item
    if name == "animated_still":
        from . import qc_repair
        clip, img, why = qc_repair._rung_animated_still(_repair_ctx(ctx))
        return _fire_picture(ctx, name, clip, img, why)
    if name == "card":
        _apply_card(ctx)
        return "fired", "headline card", {"how": "headline card", "kind": "headline"}
    if name == "physics_react":
        return physics_attempt(ctx)
    custom = (ctx.get("handlers") or {}).get(name)
    if custom:
        return custom(ctx)
    if name == "wangp":
        return _try_wangp(ctx)
    off = _switched_off(name, cfg)
    if off:
        return off[0], off[1], None
    try:
        return _qc_handler(name, ctx)
    except Exception as e:
        if str(e) == "cancelled":
            raise
        return "failed", f"{type(e).__name__}: {str(e)[:120]}", None
