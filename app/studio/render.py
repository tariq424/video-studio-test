"""Rendering stages: narration, presenter, motion clips, stills (with automatic QA + rerolls)."""
import os, re, json, math, shutil
from .llm import qa_available
from pathlib import Path
from . import media, qa, charts
STYLE = ", cinematic photorealistic, natural dramatic lighting, 35mm film look, highly detailed, no text, no watermark"

def chunks(text, limit=85):
    # owner, 2026-11-20: "$3.5 billion" was split at its decimal point and read "three dollars ... five billion"
    text = re.sub(r"(?<=\d)\.(?=\d)", "\u2024", text)   # protect decimals while splitting into sentences
    sents = [x.replace("\u2024", ".") for x in re.findall(r"[^.?!]+[.?!]+[\"')\]]*|[^.?!]+$", text)]; out, cur, n = [], [], 0
    for s in (x.strip() for x in sents if x.strip()):
        w = len(s.split())
        if n + w > limit and cur: out.append(" ".join(cur)); cur, n = [], 0
        cur.append(s); n += w
    if cur: out.append(" ".join(cur))
    return out

_NUM = re.compile(r"\d+(?:[.,]\d+)?")


def _nums(x):
    """Numbers in a chart spec or a line, normalised ("1,200" -> "1200", "2.50" -> "2.5"); years and 0/1 kept."""
    out = set()
    for t in _NUM.findall(json.dumps(x, ensure_ascii=False) if not isinstance(x, str) else x):
        t = t.replace(",", "")
        try: f = float(t)
        except ValueError: continue
        out.add(str(int(f)) if f == int(f) else str(f))
    return out


def align_charts(plan, log=print):
    """Grok 12-16 (Tariq's review of job 20261215_232549: s7_0 showed s7_1's 260/300 numbers): a chart goes on the beat whose
    narration speaks its numbers. When another beat of the same section says more of the chart's numbers than the chart's
    own beat (which says none), the chart moves there and the beat it leaves becomes a picture beat. -> charts moved."""
    moved = 0
    for s in plan.get("sections", []):
        vis = s.get("visuals") or []
        for i, v in enumerate(vis):
            if v.get("type") != "chart" or not v.get("chart") or v.get("keep_chart"): continue
            want = {n for n in _nums({k: v["chart"].get(k) for k in ("values", "y", "big", "items", "series", "points", "stats")}) if len(n) > 1}
            if not want: continue
            def said(x): return len(want & _nums(str((x.get("director") or {}).get("vo") or vo_slice(plan, s, x, pad=0))))
            own = said(v)
            if own: continue
            best = max(((said(x), j) for j, x in enumerate(vis) if j != i and x.get("type") not in ("chart", "graphic") and not x.get("source_visual")), default=(0, None))
            if not best[0] or best[1] is None: continue
            t = vis[best[1]]
            t.update(type="chart", chart=v.pop("chart"), chart_moved_from=v["id"])
            for k in ("chart_bg", "chart_bg_tag"):
                if k in v: t[k] = v.pop(k)
            v.update(type="still", chart_moved_to=t["id"],
                     prompt=v.get("prompt") or f"{s.get('title', '')}: a real, specific scene. Cinematic photograph, 16:9.")
            log(f"  {v['id']}: its chart's numbers are spoken on {t['id']} ({best[0]} of {len(want)}) - the chart moves there")
            moved += 1
    return moved


def do_charts(job, plan, cfg, log):
    d = job / "charts"; d.mkdir(exist_ok=True)
    meta = json.loads((job / "src" / "meta.json").read_text(encoding="utf-8")) if (job / "src" / "meta.json").exists() else {}
    credit = "" if meta.get("own_footage") else f"Based on \"{meta.get('title', '')}\" — {meta.get('channel') or meta.get('uploader') or ''}".strip(" —")
    charts.render({"kind": "title", "title": plan["title"], "subtitle": plan.get("subtitle", ""), "credit": credit}, d / "_title.png")
    # owner, 2026-11-18: the end card never says where the video came from (the description credits the source)
    charts.render({"kind": "end", "text": plan.get("end_text") or "Thanks for watching", "credit": ""}, d / "_end.png")
    n = 0; moved = 0
    aligned = align_charts(plan, log) if cfg.get("chart_align", True) else 0
    for s in plan["sections"]:
        for v in s["visuals"]:
            why = charts.weak(v.get("chart")) if v["type"] == "chart" and not v.get("keep_chart") else ""
            if why.startswith("its numbers are made up"):
                fixed = charts.salvage(v.get("chart"), s.get("vo") or "")
                if fixed:   # owner 2026-12-05: the points the narration states are drawn; the invented ones go
                    log(f"  {v['id']}: chart kept with the {len(fixed.get('values') or fixed.get('y') or [])} value(s) the narration states")
                    v["chart"] = fixed; why = charts.weak(fixed)
            if why:   # owner, 2026-11-19: an empty chart becomes a picture slot (the picture ladder takes it)
                c = v.get("chart") or {}
                subj = c.get("title") or c.get("caption") or s.get("title") or ""
                heads = [str((i or {}).get("head") or "") for i in c.get("items") or []]
                if any(heads): subj += " (" + ", ".join(h for h in heads if h) + ")"
                v.update(type="still", chart_rejected=why,
                         prompt=v.get("prompt") or f"{subj}: a real, specific scene that shows it - {s.get('title', '')}. Cinematic photograph, 16:9.")
                log(f"  {v['id']}: chart dropped ({why}); the picture ladder takes this slot")
                moved += 1; continue
            if v["type"] == "chart":
                p = d / f"{v['id']}.png"
                if not p.exists():
                    try: charts.render(v["chart"], p)
                    except Exception as e:
                        log(f"  chart {v['id']} failed ({e}); using a text card"); charts.render({"kind": "cards", "title": s["title"], "items": []}, p)
                n += 1
    if moved or aligned:
        from .pipeline import Job
        Job(job).save_plan(plan)
    log(f"Charts: {n} rendered" + (f", {moved} empty one(s) turned into pictures" if moved else ""))

def do_voice(job, plan, cfg, wg, log, stop):
    """WanGP (when needed at all) is started on demand and stopped as soon as this batch is done (wangp.py)."""
    with wg.hold():
        return _do_voice_inner(job, plan, cfg, wg, log, stop)


def _do_voice_inner(job, plan, cfg, wg, log, stop):
    from .writer import place_commentary_before_the_joke, drop_repeated_lines
    moved = place_commentary_before_the_joke(plan) + drop_repeated_lines(plan, log, window=1)   # 2026-12-04: never a line twice
    if moved:
        log(f"  research narration, then the beat, then the joke; no line said twice ({moved} change(s))")
        (job / "plan.json").write_text(json.dumps(plan, indent=1), encoding="utf-8")
    d = job / "voice"; d.mkdir(exist_ok=True)
    gap = d / "_gap.wav"; media.ff("-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", float(cfg.get("narration_gap_secs", 0.9)), gap)
    seed = 9000
    from .pipeline import progress
    from . import tts
    if tts.is_local(cfg):   # all chunks in one Kokoro run; the per-section concat below is unchanged
        import unicodedata
        items = [(text, d / f"{s['id']}_{ci}.wav") for s in plan["sections"] if not media.ok(d / f"{s['id']}.wav")
                 for ci, text in enumerate(chunks(tts.speakable(s["vo"], cfg)))]
        if not tts.try_kokoro(cfg, items, log, "Narration", stop) and not wg.alive():
            raise RuntimeError("Kokoro narration failed and WanGP (the fallback) is not running. Start Wan2GP in Pinokio, then press Resume.")
    for si, s in enumerate(plan["sections"]):
        progress(job, si + 1, len(plan["sections"]))
        out = d / f"{s['id']}.wav"
        if media.ok(out): continue
        parts = []
        import unicodedata
        vo_ascii = tts.speakable(s["vo"], cfg)  # WanGP mangles non-ASCII in output filenames; dashes kept as pauses (2026-11-20)
        for ci, text in enumerate(chunks(vo_ascii)):
            seed += 1; p = d / f"{s['id']}_{ci}.wav"
            if not media.ok(p):
                for attempt in range(3):
                    r = wg.gen({"model_type": cfg["tts_model"], "prompt": text, "audio_prompt_type": "A", "audio_guide": cfg["voice_ref_wav"],
                                "alt_prompt": cfg["voice_ref_text"], "model_mode": "english", "duration_seconds": 60,
                                "temperature": 0.7, "top_k": 50, "seed": seed + attempt * 77}, log, f"voice {s['id']}_{ci}", stop=stop)
                    if not r["ok"]: raise RuntimeError(f"narration failed: {r['err']}")
                    try: wps = len(text.split()) / max(media.dur(r["file"]), 0.1)
                    except Exception as e:
                        log(f"  voice {s['id']}_{ci}: unreadable output ({e}), re-rendering"); r["ok"] = False; continue
                    if 1.7 <= wps <= 3.8: break
                    log(f"  voice {s['id']}_{ci}: odd pace ({wps:.1f} words/s), re-rendering")
                if not r["ok"]: raise RuntimeError(f"narration {s['id']}_{ci} failed 3 times")
                media.ff("-i", r["file"], "-ar", 48000, "-ac", 2, p)
            parts.append(p)
        lst = d / f"{s['id']}.txt"; lst.write_text("".join(f"file '{p.as_posix()}'\nfile '{gap.as_posix()}'\n" for p in parts), encoding="utf-8")
        media.ff("-f", "concat", "-safe", 0, "-i", lst, "-c", "copy", out)
        log(f"Narration {s['id']}: {media.dur(out):.1f}s")

def presenter_segments(job, plan):
    segs = []
    for si, s in enumerate(plan["sections"]):
        vo = job / "voice" / f"{s['id']}.wav"; D = media.dur(vo); sil = media.silences(vo)
        c = [a for a, b in sil if 7 <= a <= 11.5]; end = c[0] if c else min(10.0, D - 0.3)
        segs.append({"sid": s["id"], "kind": "open", "start": 0.0, "end": round(end + 0.15, 2)})
        if si == len(plan["sections"]) - 1 and D > 25:
            c2 = [b for a, b in sil if D - 13 <= b <= D - 6]; st = c2[0] if c2 else D - 10
            segs.append({"sid": s["id"], "kind": "close", "start": round(st - 0.1, 2), "end": round(D - 0.25, 2)})
    for g in segs: g["dur"] = round(g["end"] - g["start"], 2); g["frames"] = int(math.ceil(g["dur"] * 24 / 8)) * 8 + 1
    return segs

def do_presenter(job, plan, cfg, wg, log, stop):
    """WanGP (when needed at all) is started on demand and stopped as soon as this batch is done (wangp.py)."""
    with wg.hold():
        return _do_presenter_inner(job, plan, cfg, wg, log, stop)


def _do_presenter_inner(job, plan, cfg, wg, log, stop):
    d = job / "presenter"; d.mkdir(exist_ok=True)
    segs = presenter_segments(job, plan); (d / "segments.json").write_text(json.dumps(segs, indent=1))
    seed = 7000
    for g in segs:
        key = f"{g['sid']}_{g['kind']}"; out = d / f"{key}.mp4"; seed += 10
        if media.ok(out): continue
        wav = d / f"{key}.wav"
        media.ff("-ss", g["start"], "-t", g["dur"], "-i", job / "voice" / f"{g['sid']}.wav", "-ac", 1, "-ar", 16000, wav)
        best, best_s = None, -1
        for t in range(3):
            r = wg.gen({"model_type": cfg["video_model"], "prompt": cfg["presenter_prompt"], "image_prompt_type": "S",
                        "image_start": cfg["presenter_image"], "audio_prompt_type": "A", "audio_scale": 1, "audio_guide": str(wav),
                        "resolution": "832x480", "video_length": g["frames"], "num_inference_steps": 8, "seed": seed + t}, log, f"presenter {key}", stop=stop)
            if not r["ok"]: continue
            sc = media.mouth_score(r["file"])
            if sc > best_s: best, best_s = r["file"], sc
            if sc >= 10: break
            log(f"  presenter {key}: mouth barely moves (score {sc:.1f}), re-rendering")
        if best: shutil.copy(best, out); log(f"Presenter {key}: {g['dur']}s, mouth score {best_s:.1f}")
        else: log(f"Presenter {key}: failed, section will run without presenter")

def _still(cfg, wg, log, prompt, out, seed, stop, tag):
    from .made_with import note as _made; _made("WanGP still", prompt)
    last_issue = ""
    for t in range(3):
        r = wg.gen({"model_type": cfg["still_model"], "prompt": prompt + STYLE, "resolution": "1920x1088",
                    "num_inference_steps": 4, "seed": seed + t * 31}, log, tag, stop=stop)
        if not r["ok"]: continue
        if not qa_available(cfg):
            shutil.copy(r["file"], out); return True
        good, issue = qa.check(cfg, r["file"], prompt)
        if issue.startswith("qa-"): log(f"  {tag}: image check unavailable ({issue[:120]})")
        if good: shutil.copy(r["file"], out); return True
        last_issue = issue; log(f"  {tag}: QA rejected ({issue}), re-rendering")
        if t == 1: prompt = prompt + ", simple uncluttered composition, fewer people"
    if r.get("ok"): shutil.copy(r["file"], out); log(f"  {tag}: kept last attempt despite QA ({last_issue})")
    return r.get("ok", False)

def _ents(job):
    f = job / "entities.json"
    try: return json.loads(f.read_text(encoding="utf-8")) if f.exists() else []
    except Exception: return []

def badge(src, dst, text="GENERATED · CLOUD"):
    """Was: burn the label into the still. Rung labels are no longer drawn on the video (2026-10-21): a plain copy."""
    import shutil as _sh
    if str(src) != str(dst): _sh.copy(src, dst)
    return
    """(old body kept below for reference)"""
    from PIL import Image, ImageDraw, ImageFont
    im = Image.open(src).convert("RGB"); W, H = im.size; fs = max(14, int(W * 0.018))
    font = None
    for f in ("arialbd.ttf", "C:/Windows/Fonts/arialbd.ttf", "DejaVuSans-Bold.ttf"):
        try: font = ImageFont.truetype(f, fs); break
        except Exception: pass
    if font is None: font = ImageFont.load_default()
    d = ImageDraw.Draw(im); x, y = int(W * 0.11), int(H * 0.11)
    l, t, r, b = d.textbbox((x, y), text, font=font); p = int(fs * 0.5)
    d.rounded_rectangle((l - p, t - p, r + p, b + p), radius=int(fs * 0.35), fill=(255, 200, 61))
    d.text((x, y), text, font=font, fill=(17, 17, 17))
    im.save(dst, quality=93)

def cloud_still(cfg, job, v, vo, log):
    """Long videos: a 16:9 cloud still (Gemini -> ChatGPT) for visual v -> stills/<id>.jpg with the GENERATED · CLOUD label.
    Skipped for narration naming a real person; a still the image check rejects isn't used. -> True if made."""
    from . import cloudgen
    if not cfg.get("cloud_on", True) or not v.get("prompt") or not cloudgen.providers_of(cfg): return False
    if cloudgen.has_person(vo, _ents(job)): log(f"  cloud {v['id']}: narration names a real person, cloud skipped"); return False
    d = job / "stills"; d.mkdir(exist_ok=True); png = d / f"cloud_{v['id']}.png"
    res = cloudgen.generate(cfg, v["prompt"], png, "16:9", log, f"cloud {v['id']}", job=job)
    if not res["ok"]: return False
    if qa_available(cfg):
        good, issue = qa.check(cfg, png, v["prompt"])
        if not good and not issue.startswith("qa-"): log(f"  cloud {v['id']}: image check rejected it ({issue[:100]}); WanGP next"); return False
    badge(png, d / f"{v['id']}.jpg"); v["cloud"] = res["provider"]
    return True

def _paint_illustration(cfg, job, v, item, log):
    """Render one illustration item to motion/<id>.mp4. Does not decide whether the item matches the prompt."""
    from . import review
    d = job / "stills"; d.mkdir(exist_ok=True); ws = d / "_illus"; ws.mkdir(exist_ok=True)
    (ws / "space.json").write_text(json.dumps({"orient": "landscape", "still_res": "1920x1088", "i2v_res": "1280x720", "w": 1920, "h": 1080}), encoding="utf-8")
    bg = {k: item[k] for k in ("type", "g")}
    if item.get("tag"): bg["tag"] = item["tag"]
    md = job / "motion"; md.mkdir(exist_ok=True); clip = md / f"{v['id']}.mp4"
    raw = ws / f"{v['id']}_raw.mp4"
    try:
        review._remotion(ws, bg, 6, raw, cfg, log, frames=(0, 179), scale=1, crf=16)
        # Remotion writes full-range (yuvj420p) video; mixed with limited-range clips in one concat it corrupted a whole section
        # (job 20261011_082753: 39 s frozen on one blended frame). Normalise to limited range like every other clip.
        media.ff("-i", raw, "-an", "-vf", "scale=in_range=pc:out_range=tv,format=yuv420p", "-color_range", "tv", "-c:v", "libx264",
                 "-preset", "veryfast", "-crf", 16, clip); raw.unlink(missing_ok=True)
    except Exception as e:
        log(f"  {v['id']}: illustration: failed: render error ({str(e)[:100]})")
        return False
    v["illustration"] = item.get("rung") or "illustration"; v["type"] = "motion"; v["g"] = item["g"]
    return True


def illustration_still(cfg, job, v, vo, log):
    """A 16:9 illustration, only when it matches the slot prompt. An interior prompt does not accept an exterior cartoon.
    -> rung name, or None."""
    from . import illustrate
    from .rung_walk import fmt, picture_matches
    prompt = v.get("prompt") or ""
    sec = {"id": v["id"], "vo": prompt or vo, "still_prompt": prompt}
    ents = _ents(job); opts = illustrate.options(sec, ents)
    if not opts:
        log(fmt(v["id"], "illustration", "failed", "no illustration fits this prompt"))
        return None
    item = opts[0]
    ok, why = picture_matches(prompt, item)
    if not ok:
        log(fmt(v["id"], item.get("rung") or "illustration", "failed", why))
        return None
    if not _paint_illustration(cfg, job, v, item, log):
        return None
    scene = (item.get("g") or {}).get("scene") or (item.get("g") or {}).get("shape") or item["rung"]
    log(fmt(v["id"], item["rung"], "fired", f"scene {scene}"))
    return item["rung"]


def climb_explainer(cfg, job, v, section_vo, log, wg=None, stop=lambda: False):
    """Walk every shared rung by name for one explainer slot. The slot prompt is the subject; the section is only
    how a descent shot finds the flight path."""
    from .rung_walk import climb, production_attempt, walk_names
    from . import story_facts
    cfg = story_facts.with_facts(cfg, job, log)   # owner 2026-11-30: cast, vehicle, outcome in every prompt and check
    prompt = v.get("prompt") or section_vo or ""
    work = job / "stills" / "_climb" / str(v.get("id") or "slot")
    work.mkdir(parents=True, exist_ok=True)
    ctx = {
        "cfg": cfg, "job": job, "visual": v, "prompt": prompt, "section_vo": section_vo or "",
        "log": log, "wg": wg, "stop": stop, "ents": _ents(job), "slot_id": v.get("id"), "work": work,
        "render_unreal": _climb_unreal, "src_mp4": _source_video(job),
        "render_illustration": lambda c, item: _paint_illustration(cfg, job, v, item, log),
    }
    try:   # owner 2026-12-07: public-domain photos the PLANNER gathered (open_sources) wait in the walk's picture list; the
        from . import open_sources   # still rung holds one when the walk reaches it - no rung fires differently
        ctx["images"] = open_sources.images(job, v.get("id"))
    except Exception:
        pass
    from . import rung_guard
    return climb(v["id"], prompt, section_vo or "", lambda name: production_attempt(name, ctx), log, stop=stop, names=walk_names(prompt),
                 guard=rung_guard.for_job(job))


def _source_video(job):
    """The job's own source video (for the Meta chain snapshot and the own-frame rung), or None."""
    src = Path(job) / "src"
    vids = sorted((p for p in src.glob("*") if p.suffix.lower() in (".mp4", ".mkv", ".webm", ".mov")), key=lambda p: -p.stat().st_size) if src.is_dir() else []
    return str(vids[0]) if vids else None


def _climb_unreal(ctx):
    """T_DataWall for a descent / flight-path slot. The caller has already decided this slot is one."""
    from . import flight_path, unreal_mrq
    v = ctx["visual"]
    path = flight_path.for_narration(ctx.get("prompt") or "") or flight_path.for_narration(ctx.get("section_vo") or "")
    if not path:
        return None, "no published flight path for this beat"
    out = Path(ctx["job"]) / "motion" / f"{v['id']}_unreal.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    spec = {"template": "T_DataWall", "title": (ctx.get("prompt") or ctx.get("section_vo") or "")[:40],
            "subtitle": v["id"], "vo": ctx.get("prompt") or ctx.get("section_vo") or "", "path": path,
            "width": 1920, "height": 1080, "fps": 30, "duration_s": 6.0, "job_name": v["id"]}
    clip = unreal_mrq.render_beat(spec, out, cfg=ctx.get("cfg") or {}, log=ctx.get("log"))
    if not clip:
        return None, "Unreal MRQ produced nothing"
    return clip, f"T_DataWall ({len(path)} published points)"

def _ws(job):
    """The landscape workspace for explainer clips made with Remotion (illustrations, GRAPHICS)."""
    ws = job / "stills" / "_illus"; ws.mkdir(parents=True, exist_ok=True)
    (ws / "space.json").write_text(json.dumps({"orient": "landscape", "still_res": "1920x1088", "i2v_res": "1280x720", "w": 1920, "h": 1080}), encoding="utf-8")
    return ws

def vo_slice(plan, s, v, pad=6):
    """The narration this visual plays over: explainer visuals get equal time slots across the section (explainer._bounds; the
    first section's slot 0 is the title card), so visual i of n covers about the i-th n-th of the words, padded a few words
    each side for context. Gives each visual its own graphic / illustration instead of n copies of one for the whole section."""
    words = s.get("vo", "").split()
    vis = list(s.get("visuals") or []); first = bool(plan.get("sections")) and plan["sections"][0] is s
    try: i = vis.index(v)
    except ValueError: return s.get("vo", "")
    n = len(vis) + (1 if first else 0); i += 1 if first else 0
    if not words or n <= 1: return s.get("vo", "")
    a, b = int(len(words) * i / n), int(len(words) * (i + 1) / n)
    return " ".join(words[max(0, a - pad):min(len(words), b + pad)])

def v2_after_wangp(cfg, job, v, vo, log):
    """-> rung name. Never raises (cancel aside): any failure is logged and the beat gets the headline card (2026-11-06)."""
    try:
        return _v2_after_wangp(cfg, job, v, vo, log)
    except Exception as e:
        if str(e) == "cancelled": raise
        log(f"  {v.get('id', '?')}: ladder failed ({type(e).__name__}: {str(e)[:120]}); headline card")
        v["type"] = "motion"; v["g"] = {"kind": "headline", "kicker": "", "text": " ".join(str(vo).split()[:12]), "sub": ""}
        v["tag"] = v.get("tag") or "HEADLINE"
        return "headline"


def _v2_after_wangp(cfg, job, v, vo, log):
    """Visual ladder v2 for an explainer visual that the cloud and WanGP didn't cover (WanGP draws atmospheric beats only):
    5 Remotion graphics (motion/<id>.mp4, GRAPHICS burned in) -> 6 physics module (drawn live by the explainer, SIMULATION) ->
    headline card (the illustration rung was removed 2026-10-21). CapCut is Shorts-only for now.
    -> rung name (always succeeds: the headline card is the floor)."""
    from . import graphics, physics
    sec = {"id": v["id"], "vo": vo, "still_prompt": v.get("prompt", ""), "visuals": [x for x in [v.get("chart") and {"chart": v["chart"]}] if x]}
    md = job / "motion"; md.mkdir(exist_ok=True)
    sec["subject"] = v.get("subject")
    if cfg.get("studio3d_on", True):   # owner, 2026-11-13: a real 3D model in the studio, ahead of the drawings
        from . import studio3d
        try: clip, how = studio3d.clip(cfg, _ws(job) / "studio3d", vo, "L_" + v["id"], 1920, 1080, float(cfg.get("graphics_secs", 8)), log)
        except Exception as e:
            if str(e) == "cancelled": raise
            clip, how = None, f"crash ({str(e)[:100]})"
        if clip:
            shutil.copy(clip, md / f"{v['id']}.mp4"); v["type"] = "motion"; v["tag"] = studio3d.tag(how); v.pop("g", None)
            log(f"  {v['id']}: {how}"); return "studio3d"
        log(f"  {v['id']}: studio3d: {how}")
    verb, amod = physics.action(sec) if cfg.get("physics_auto", True) else ("", None)
    if amod:   # action (2026-10-13): the module that animates it before graphics
        from . import liveries
        g6 = physics.run(amod, physics.fill(cfg, amod, {**sec, "_story": liveries.story_text(_ents(job))}, log), cfg)
        if g6:
            v["type"] = "motion"; v["g"] = g6; v["tag"] = "SIMULATION"; log(f"  {v['id']}: simulation ({amod}, action: {verb})"); return "simulation"
        log(f"  {v['id']}: simulation {amod} had no usable data")
    motion = physics.synthetic_motion(sec, cfg, log)
    if motion:
        v["type"] = "motion"; v["g"] = motion; v["tag"] = "SYNTHETIC"
        log(f"  {v['id']}: synthetic motion ({motion['module']})")
        return "simulation"
    try: g5 = graphics.make(cfg, _ws(job), sec, v["id"], log, tag="GRAPHICS")
    except Exception as e: g5 = {"ok": False, "why": f"crash ({str(e)[:100]})"}
    if g5.get("ok"):
        shutil.copy(g5["path"], md / f"{v['id']}.mp4"); v["type"] = "motion"; v["graphics"] = g5.get("how"); v.pop("g", None)
        log(f"  {v['id']}: graphics ({g5.get('how')})"); return "graphics"
    log(f"  {v['id']}: graphics failed ({str(g5.get('why'))[:100]})")
    if cfg.get("physics_auto", True) and not amod:   # (amod was already tried above; no other module fits this visual's narration)
        mod = None
        g6 = None
        if g6:
            v["type"] = "motion"; v["g"] = g6; v["tag"] = "SIMULATION"; log(f"  {v['id']}: simulation ({mod})"); return "simulation"
    v["type"] = "motion"; v["g"] = {"kind": "headline", "kicker": "", "text": " ".join(vo.split()[:12]), "sub": ""}
    log(f"  {v['id']}: headline card"); return "headline"

def refresh_fallbacks(job, plan, cfg, log, stop=lambda: False):
    """Explainer shots that ended on the headline text card (the floor of the ladder, e.g. while the script AI was out of credit)
    go down the v2 ladder again; shots replaced in the editor (edit_bgs) are left alone. Caption groups whose emoji pick failed
    (icons_<sec>.json without a single emoji) are picked again by the explainer render. -> {rung: count}"""
    out = {}; n = 0
    for s in plan["sections"]:
        for v in s["visuals"]:
            if not isinstance(v, dict) or v.get("edit_bgs") or (v.get("g") or {}).get("kind") != "headline": continue
            if stop(): raise RuntimeError("cancelled")
            n += 1; v.pop("g", None)
            (job / "motion" / f"{v['id']}.mp4").unlink(missing_ok=True)
            r = v2_after_wangp(cfg, job, v, vo_slice(plan, s, v), log); out[r] = out.get(r, 0) + 1
    icons = 0
    for f in (job / "captions").glob("icons_*.json"):
        try:
            if not any(g.get("emoji") for g in json.loads(f.read_text(encoding="utf-8"))): f.unlink(); icons += 1
        except Exception: pass
    log(f"Rebuilt {n} text-card shot(s): " + (", ".join(f"{k} {c}" for k, c in sorted(out.items())) or "none") + f"; emoji re-picked for {icons} section(s)")
    return out

def do_motion(job, plan, cfg, wg, log, stop):
    """WanGP (when needed at all) is started on demand and stopped as soon as this batch is done (wangp.py)."""
    with wg.hold():
        return _do_motion_inner(job, plan, cfg, wg, log, stop)


def _do_motion_inner(job, plan, cfg, wg, log, stop):
    d = job / "motion"; d.mkdir(exist_ok=True); seed = 3000
    for s in plan["sections"]:
        for v in s["visuals"]:
            if v.get("director_rung"): continue
            if v["type"] != "motion" or v.get("stock") or v.get("g") or v.get("v2"): continue   # g / v2: drawn live or decided in B-roll
            seed += 1; out = d / f"{v['id']}.mp4"
            if media.ok(out): continue
            # Named walk (always, owner 2026-11-29): stock through the card, Unreal before motion on a flight-path slot.
            # Cloud and illustration are rungs inside that walk, not a shortcut in front of it.
            climb_explainer(cfg, job, v, s.get("vo") or "", log, wg=wg, stop=stop)
            continue
            if (job / "stills" / f"{v['id']}.jpg").exists() or cloud_still(cfg, job, v, s.get("vo", ""), log):   # cloud still
                v["type"] = "still"; log(f"Motion {v['id']}: cloud still instead of WanGP motion"); continue
            if cfg.get("ladder_v2"):   # v2: WanGP motion only for atmospheric beats; everything else goes down the v2 ladder
                from . import illustrate
                vs = vo_slice(plan, s, v)
                from . import physics
                lock = illustrate.wangp_lock({"id": v["id"], "vo": s.get("vo", ""), "still_prompt": v.get("prompt", "")}, _ents(job)) \
                    or ("action" if physics.action({"vo": vs, "subject": v.get("subject")})[0] else "")
                if lock:
                    try: v2_after_wangp(cfg, job, v, vs, log)
                    except Exception as e:   # a rung never stops the job: log it, the headline card is the floor
                        if str(e) == "cancelled": raise
                        log(f"  {v['id']}: ladder failed ({type(e).__name__}: {str(e)[:120]}); headline card")
                        v["type"] = "motion"; v["g"] = {"kind": "headline", "kicker": "", "text": " ".join(vs.split()[:12]), "sub": ""}
                    continue
                # Owner, 2026-11-07: WanGP is the last resort. A motion shot no rung has covered yet goes down the stills ladder
                # (image services -> Blender -> Meta video -> Flow -> cloud -> WanGP still -> graphics / physics -> headline)
                # instead of a WanGP video straight after the cloud still
                v["type"] = "still"; log(f"Motion {v['id']}: down the image ladder (WanGP only as the last resort)"); continue

def do_stills(job, plan, cfg, wg, log, stop):
    d = job / "stills"; d.mkdir(exist_ok=True); seed = 1000; n = 0
    todo = [(v, vo_slice(plan, s, v) if cfg.get("ladder_v2") else s.get("vo", "")) for s in plan["sections"] for v in s["visuals"] if v["type"] == "still" and not v.get("stock") and not v.get("director_rung")]
    from .pipeline import progress
    for i, (v, vo) in enumerate(todo):
        progress(job, i + 1, len(todo))
        seed += 1; out = d / f"{v['id']}.jpg"
        if out.exists(): continue
        if stop(): raise RuntimeError("cancelled")
        # owner, 2026-11-29: one shared ladder for explainers and Shorts - every rung by name in SHARED_RUNG_NAMES order
        # (rung_walk), the drawn floor only after every picture rung failed
        climb_explainer(cfg, job, v, vo, log, wg=wg, stop=stop)
        n += 1
        if n % 10 == 0: log(f"Stills: {i+1}/{len(todo)}")
    log(f"Stills done: {len(todo)}")
