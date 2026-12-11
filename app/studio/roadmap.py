"""Roadmap (owner 2026-12-04): "everything should be preplanned before execution".

Made ONCE per explainer, after the director's source decisions and the Asset Bible and before a single beat is walked:

  for every beat: the first choice, then its backups in order, then a still picture, then the card
  the source clips to cut from the original video and stitch in place (time + why)
  which Asset Bible picture, from which angle (angles rotate so the same person is not the same shot twice in a row)

The director then walks exactly that chain per beat (director.long_assets), after ALL the assets are made: the source clips
first, then one Flow message for every beat whose plan uses Flow. When Flow times out its beats simply have no picture, so
they go on to their plan B - Rapier (when the line names a physical event) or an atlas .js scene.

Dynamic rungs are planned only when the line calls for them (physics_react.triggered, atlas_beats.kind / action); a beat that
calls for nothing gets a static picture, as the video factory does. Written to build/roadmap.json and build/roadmap.md;
check() adds what actually happened, check_timeline() what the viewer will see (a picture on screen under 2.5 s, the same
shot twice in a row).
"""
import json
from pathlib import Path

RUNG = {"source": "source clip", "asset_bible": "Asset Bible picture", "flow_batch": "Flow picture", "grok": "Grok clip or still", "physics_react": "Rapier physics",
        "blender": "atlas .js scene", "threejs": "three.js scene", "motion": "motion graphics (.js)", "stock": "stock footage",
        "cloud": "cloud still", "static_image": "still picture", "snapshot": "still of the source", "card": "headline card"}
FLOOR = ("cloud", "static_image", "snapshot", "card")   # "punting to a still image and down to the card" (now inside shared_tail)
MIN_HOLD = 2.5


def _uniq(xs):
    out = []
    for x in xs:
        if x not in out: out.append(x)
    return out


def chain(vo, src=None, ent=None, person=False, has_source=False, job=None):
    """-> the rung names to try for one beat, first choice first. src: the planned source clip; ent: its Asset Bible entity;
    person: the line is about a person the source shows (the source rung finds a face-checked clip of them); has_source: the
    job has a source video (its own moment for this line is a backup on every beat)."""
    from . import atlas_beats, physics_react
    phys = physics_react.triggered(vo)
    atl = bool(atlas_beats.kind(vo) or atlas_beats.action(vo))
    # owner 2026-12-04 eve: Rapier and .js (atlas, three.js, motion) first for a beat that calls for movement - fastest
    # 2026-12-10 ($40 Trillion explainer: 11 of 25 beats ended as stat cards): "motion" (drawn cards) rode along here and
    # stood 4th, ahead of the source, the Flow picture and every AI picture. Drawn motion is the floor (owner: last resort,
    # just before the card) - shared_tail puts it there.
    dyn = (["physics_react"] if phys else []) + (["blender", "threejs"] if (atl or phys) else [])
    # "if flow times out then use atlas or rapier" - for a line that calls for movement; a plain line is never forced into a
    # drawn scene (owner 2026-12-04, Iran: flat blueprint sketches stood in for "60 ships attacked", "90% claim")
    plan_b = (["physics_react"] if phys else []) + (["blender"] if (atl or phys) else [])
    bible = ["asset_bible"] if ent else []
    # owner 2026-12-04: "source clip would have sufficed" - the source's own moment for this line comes before stock,
    # drawn scenes and AI stills on EVERY beat (the director cuts it at the cue where the line's point is discussed)
    src_b = ["source"] if has_source else []
    # owner 2026-12-06: Grok right after the Flow batch ("plenty of media ... better than failed stock video")
    if _legal(job):
        # owner 2026-12-07 (legal sources): another creator's clip is never the first choice. Legal stock / public domain is
        # hunted first; the source moment comes next only as short evidence (legal_gate caps it at 4 s, PIP, muted); else our
        # own content - the source is no longer a backup on every beat, and its snapshot is left out of the tail
        # owner 2026-12-07 eve: the planner's public-domain / CC archive picks lead ("archive"); commercial stock is a true last
        # resort, below Unreal and Rapier, in the shared tail like every other video
        # owner 2026-12-07 eve (two-step DeepSeek): Flow's one batch of template prompts is the primary B-roll; the archive
        # picks fill the gaps right after it (a beat with no Flow picture tries them before Grok)
        evid = ["source"] if (src or person) else []
        if dyn:
            names = dyn + evid + bible + ["flow_batch", "archive", "grok"]
        else:
            names = evid + bible + ["flow_batch", "archive", "grok"] + plan_b
        from .rung_walk import static_first, atlas_first, stock_early
        return stock_early([n for n in atlas_first(static_first(_uniq(names + shared_tail(vo, names)), vo), vo) if n != "snapshot"], vo)
    if src:
        names = ["source"] + bible + dyn + ["flow_batch", "grok"] + plan_b
    elif dyn:
        names = dyn + (["source"] if person else []) + bible + ["flow_batch", "grok"] + src_b
    else:
        names = (["source"] if person else []) + bible + ["flow_batch", "grok"] + src_b + plan_b
    from .rung_walk import static_first, atlas_first, stock_early
    return stock_early(atlas_first(static_first(_uniq(names + shared_tail(vo, names)), vo), vo), vo)


def legal_head(walk, job=None):
    """The director's ladder for a beat: the source moment first (as before), or under legal_sources (owner 2026-12-07) legal
    stock first, then the source only as capped evidence, then the shared ladder."""
    if not _legal(job): return ["source"] + list(walk)
    return ["archive", "source"] + [n for n in walk if n not in ("archive", "source")]   # stock stays where the walk put it


def _legal(job=None):
    """Legal mode for this job. owner 2026-12-09: the source rules never apply to the owner's own video ("This is my own
    video" checked, or his own channel): no cap, no PIP, no evidence-only - his footage is used freely."""
    try:
        if job is not None:
            from . import source_visuals
            if source_visuals.own(job): return False
        from . import config
        return bool(config.load().get("legal_sources", True))
    except Exception:
        return True


def shared_tail(vo, head):
    """owner 2026-12-06: "explainer beats must use shared ladder. all videos should. otherwise we have fewer options and more
    failures." After a beat's planned first choices: every picture rung of the SHARED ladder in its own order (Grok, Meta, AI
    image, ChatGPT, stock, video, cloud, Marble, local image-to-video, still ...), then the source still, then the drawn floor
    (last resort, owner 2026-12-02), then the card. Was: stock, cloud, still, source still, card - five options."""
    from . import rung_walk
    from .rungs import DRAWN_FLOOR
    walk = [n for n in rung_walk.walk_names(vo) if n not in head]
    pictures = [n for n in walk if n not in DRAWN_FLOOR and n not in ("illustration", "card")]
    drawn = [n for n in walk if n in DRAWN_FLOOR and n != "card"]
    return pictures + ["snapshot"] + drawn + ["card"]


def plan(cfg, job, plan_, bible, log=print):
    """-> the roadmap {beats: [...], extract: [...]}; also written to build/roadmap.json and .md."""
    from . import asset_bible
    job = Path(job)
    order = [v for s in plan_.get("sections", []) for v in s.get("visuals", [])]
    try:
        from . import render
        has_source = bool(cfg.get("source_visuals", True) and render._source_video(job))
    except Exception:
        has_source = False
    last_angle, beats, extract = {}, [], []
    for v in order:
        if v.get("edit_bgs") or v.get("edit_clip"): continue
        d = v.get("director") or {}
        vo = d.get("vo") or v.get("vo") or ""
        src = v.get("source_visual") if d.get("source_allowed") and v.get("source_visual") else None
        ent = asset_bible.match(bible, vo)
        person = bool(ent and ent["kind"] == "character" and cfg.get("source_people_first", True))
        angle = None
        if ent:
            angles = [a for a, _ in asset_bible.angles_of(cfg, ent["kind"]) if a in (ent.get("angles") or {})] or [None]
            prev = last_angle.get(ent["id"])
            angle = angles[(angles.index(prev) + 1) % len(angles)] if prev in angles else angles[0]
            last_angle[ent["id"]] = angle
        names = chain(vo, src, ent, person, has_source, job=job)
        from . import media_plan   # owner 2026-12-10: the plan's judgement - stock on top, or animate / AI without stock
        names = media_plan.order(names, vo, media_plan.use(job, "long", v["id"]))
        b = {"id": v["id"], "vo": vo[:160], "role": d.get("role"), "chain": names, "first": names[0]}
        if ent: b["bible"] = {"entity": ent["id"], "angle": angle}
        if src:
            b["source"] = {"start": src.get("start"), "secs": src.get("duration"), "why": str(src.get("purpose") or "")[:120]}
            extract.append({"beat": v["id"], **b["source"]})
        beats.append(b)
    rm = {"version": 1, "beats": beats, "extract": extract}
    d = job / "build"; d.mkdir(parents=True, exist_ok=True)
    (d / "roadmap.json").write_text(json.dumps(rm, indent=1, ensure_ascii=False), encoding="utf-8")
    write_md(job, rm)
    dyn = sum(1 for b in beats if b["first"] in ("physics_react", "blender", "threejs", "motion"))
    log(f"Roadmap: {len(beats)} beats planned - {len(extract)} source clip(s) to cut, "
        f"{sum(1 for b in beats if b.get('bible'))} Asset Bible shot(s), {dyn} dynamic (.js / Rapier), the rest pictures; "
        "every beat has backups down to a still and the card (build/roadmap.md)")
    return rm


def source_stills(cfg, job, items, workers=6):
    """items = [(bid, visual dict, vo, frac, dest jpg)] -> {bid: {rung, file (relative to job), t, credit}} for each still made.
    A still of the source at the moment the line is made (else the beat's point in the video); local ffmpeg, in parallel."""
    from concurrent.futures import ThreadPoolExecutor
    from . import source_visuals
    job = Path(job)

    def one(it):
        bid, v, vo, frac, pic = it
        Path(pic).parent.mkdir(parents=True, exist_ok=True)
        try: got = source_visuals.still_of_source(cfg, job, {**v, "vo": vo}, pic, lambda *_: None, frac=frac)
        except Exception: got = None
        if not got: return bid, None
        _, t, credit = got
        return bid, {"rung": "snapshot", "file": str(Path(pic).relative_to(job)).replace("\\", "/"), "t": t, "credit": credit}

    with ThreadPoolExecutor(max_workers=workers) as ex:
        return {b: r for b, r in ex.map(one, items) if r}


def prefetch_backups(cfg, job, rm, plan_, log=print, workers=6):
    """Owner 2026-12-05 ("have assets and backups in tow"): right after the plan, before any beat is walked, every beat gets
    its backup on disk - a still of the source at the moment its line is made (local ffmpeg: no network, no GPU, ~15 s for a
    whole explainer). The walk's "snapshot" rung uses it as is, and a beat over its time budget goes straight to it.
    Recorded as beat["backup"] = {rung, file, t, credit}. -> count made."""
    job = Path(job)
    if not rm or not rm.get("beats"): return 0
    vis = {v["id"]: v for s in plan_.get("sections", []) for v in s.get("visuals", [])}
    ids = [v["id"] for s in plan_.get("sections", []) for v in s.get("visuals", [])]
    frac = {b: (k + 0.5) / max(1, len(ids)) for k, b in enumerate(ids)}
    items = [(b["id"], vis[b["id"]], b.get("vo") or (vis[b["id"]].get("director") or {}).get("vo") or "", frac.get(b["id"]),
              job / "build" / "director" / b["id"] / "backup_snapshot.jpg") for b in rm["beats"] if b["id"] in vis]
    res = source_stills(cfg, job, items, workers)
    for b in rm["beats"]:
        if res.get(b["id"]): b["backup"] = res[b["id"]]
    (job / "build" / "roadmap.json").write_text(json.dumps(rm, indent=1, ensure_ascii=False), encoding="utf-8")
    log(f"Roadmap: backups in tow - {len(res)} of {len(rm['beats'])} beat(s) have a still of the source ready before the walk")
    return len(res)


def backup(rm, bid):
    """-> the beat's ready backup {rung, file, t, credit}, or None."""
    return next((b.get("backup") for b in (rm or {}).get("beats", []) if b["id"] == bid), None)


def budgeted(rm, bid, fn, spent, budget_s, clock=None):
    """A rung attempt that counts the time spent IN rungs for this beat (spent[bid]); past budget_s, every rung but the ready
    backup ("snapshot") and the card is skipped so the beat takes its backup at once (owner 2026-12-05)."""
    import time as _t
    clock = clock or _t.time
    def run(name):
        bk = backup(rm, bid)
        if bk and name not in ("snapshot", "card") and spent.get(bid, 0) > budget_s:
            return "skipped", f"beat over its {budget_s / 60:.0f} min budget ({spent[bid] / 60:.1f} min in rungs); its ready backup next", None
        t = clock()
        try: return fn(name)
        finally: spent[bid] = spent.get(bid, 0) + clock() - t
    return run


def load(job):
    try: return json.loads((Path(job) / "build" / "roadmap.json").read_text(encoding="utf-8"))
    except (OSError, ValueError): return None


def names(rm, bid):
    return next((b["chain"] for b in (rm or {}).get("beats", []) if b["id"] == bid), None)


def angle(rm, bid):
    return next(((b.get("bible") or {}).get("angle") for b in (rm or {}).get("beats", []) if b["id"] == bid), None)


def wants_flow(rm, bid):
    return "flow_batch" in (names(rm, bid) or ())


def write_md(job, rm, actual=None, notes=()):
    L = ["# Roadmap", "", "Planned before any media is made. Each beat: first choice -> backups -> still -> card.", ""]
    if rm.get("extract"):
        L += ["## Source clips to cut and stitch in", ""]
        L += [f"- {e['beat']}: {float(e.get('start') or 0):.1f}s for {e.get('secs') or '?'}s - {e.get('why', '')}" for e in rm["extract"]]
        L.append("")
    L += ["## Beats", "", "| beat | plan | backups | actual |", "|---|---|---|---|"]
    for b in rm.get("beats", []):
        first = RUNG.get(b["first"], b["first"])
        if b.get("bible"): first += f" ({b['bible']['entity']}, {b['bible']['angle'] or 'main'} angle)" if b["first"] == "asset_bible" else ""
        back = " → ".join(RUNG.get(n, n) for n in b["chain"][1:])
        act = (actual or {}).get(b["id"], "")
        L.append(f"| {b['id']} | {first} | {back} | {act} |")
    if notes:
        L += ["", "## Timeline check", ""] + [f"- {n}" for n in notes]
    (Path(job) / "build" / "roadmap.md").write_text("\n".join(L) + "\n", encoding="utf-8")


def check(job, plan_, log=print):
    """After the walk: what each beat actually got against its plan. -> {"as_planned", "backup", "still", "card"} counts."""
    rm = load(job)
    if not rm: return {}
    got = {v["id"]: v.get("director_rung") for s in plan_.get("sections", []) for v in s.get("visuals", [])}
    actual, n = {}, {"as_planned": 0, "backup": 0, "still": 0, "card": 0}
    for b in rm["beats"]:
        r = got.get(b["id"])
        if not r: continue
        if r == b["first"]: k, txt = "as_planned", "as planned"
        elif r == "card": k, txt = "card", "card"
        elif r in FLOOR: k, txt = "still", RUNG.get(r, r)
        else: k, txt = "backup", f"backup: {RUNG.get(r, r)}"
        n[k] += 1; actual[b["id"]] = txt
    write_md(job, rm, actual)
    rm["actual"] = actual; (Path(job) / "build" / "roadmap.json").write_text(json.dumps(rm, indent=1, ensure_ascii=False), encoding="utf-8")
    log(f"Roadmap check: {n['as_planned']} as planned, {n['backup']} on a backup, {n['still']} a still, {n['card']} a card")
    return n


def check_timeline(job, tz, log=print):
    """What the viewer sees (teaser.json): a picture on screen under MIN_HOLD s, the same shot twice in a row. -> notes"""
    notes, prev = [], None
    for b in tz.get("beats", []):
        bgs = b.get("bgs") or []
        for i, g in enumerate(bgs):
            end = bgs[i + 1]["from"] if i + 1 < len(bgs) else b.get("dur", 0)
            secs = end - g.get("from", 0); at = b.get("start", 0) + g.get("from", 0)
            if g.get("type") == "image" and secs < MIN_HOLD:
                notes.append(f"{at // 60:.0f}:{at % 60:04.1f} {b['id']}: a picture is on screen only {secs:.1f}s")
            if g.get("src") and g.get("src") == prev:
                notes.append(f"{at // 60:.0f}:{at % 60:04.1f} {b['id']}: the same shot as just before ({g['src']})")
            prev = g.get("src")
    if notes:
        log(f"Roadmap timeline check: {len(notes)} note(s): " + "; ".join(notes[:5]))
        rm = load(job)
        if rm: write_md(job, rm, rm.get("actual"), notes)
    else:
        log("Roadmap timeline check: every picture holds at least 2.5 s and no shot repeats back to back")
    return notes
