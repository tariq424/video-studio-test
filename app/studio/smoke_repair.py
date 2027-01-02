"""Smoke-flag auto-splice (2026-12-16, job 20261215_232549: the Short shipped with smoke flags on b1-b5 and the explainer with a
1.2 s held frame on s2; the scan only listed them for the beat editor).

After the smoke scan, each flagged beat whose bug is about the PICTURE (a repeat, a flash, a held frame, a black or empty
stretch) is re-made from media already on disk: a picture from this job's pool that nothing on screen shows yet, given a
rigid camera move, spliced through the beat editor (edit.apply_batch: one pass, one undo step). No new fetches, no AI calls.
A short budget; then only the repaired beats are scanned again. Beats it cannot fix stay in smoke_open for the editor.
Settings: smoke_repair_on (true), smoke_repair_max (None = every flagged beat), smoke_repair_budget_s (600)."""
import json
import time
from pathlib import Path

# bugs a different picture fixes; the rest (audio, crops, cards, source cuts) are left for the editor
REPAIRABLE = {"same-picture", "empty-beat", "held-frame", "still-as-clip", "camera-hold", "flash", "black-hole",
              "dark-stretch", "held-clip", "recovered-still"}
MOVES = (["push", "pan-lr"], ["pull", "tilt-down"], ["dolly", "pan-rl"], ["low-angle", "push"])


def repairable(flags):
    """{beat: [bug or (bug, detail) or {"bug": ...}]} -> [beat ids with at least one picture bug], in order."""
    out = []
    for bid, fs in (flags or {}).items():
        codes = {f[0] if isinstance(f, (list, tuple)) else (f.get("bug") if isinstance(f, dict) else f) for f in fs or []}
        if codes & REPAIRABLE and bid != "end": out.append(bid)
    return out


def _said_words(b):
    from . import short_variety as sv
    return {sv._stem(w) for w in sv._words(str(b.get("vo") or b.get("text") or "").split())}


def _long_enough(it, secs):
    """A still can't freeze (it gets a camera move); a clip must cover its slot or the layout freezes its last frame."""
    if it["type"] == "image" or not secs: return True
    from . import beat_smoke
    d = beat_smoke._probe(Path(it["root"]) / it["src"])[2] - float(it.get("start") or 0)
    return d >= secs


def _koda_spares(job):
    """Grok Bot review 2026-12-16: a Koda picture that arrived after its beat was filled is a spare for the repair."""
    out = []
    for f in sorted((Path(job) / "assets").glob("*_kodagen.jpg")):
        bid = f.stem[:-len("_kodagen")].replace("short_", "", 1)
        out.append({"src": f.name, "root": f.parent, "type": "image", "tag": "GENERATED · KODA", "kind": "koda", "beat": bid,
                    "words": set()})
    return out


def pick(data, job, pub, bid, used, secs=None):
    """A pool picture that no beat shows yet, best word match with the beat; a clip only when it covers `secs`. -> item or None."""
    from . import legal_gate, short_variety as sv
    b = next((x for x in data.get("beats") or [] if x.get("id") == bid), None)
    if b is None: return None
    said = _said_words(b)
    pool = []
    for grab in (lambda: sv._pool(job, pub), lambda: legal_gate._extra_pool(data, job, pub), lambda: _koda_spares(job)):
        try: pool += grab()   # as legal_gate.fill_empty, plus Koda's generated pictures that came after their beat was filled
        except Exception: pass
    pool = [it for it in pool if sv._dest(it, pub) not in used and (Path(it["root"]) / it["src"]).is_file() and _long_enough(it, secs)]
    if not pool: return None
    # show what is said first (owner rule), then a still (it gets a camera move), then the beat's own Flow picture
    return max(pool, key=lambda it: (bool(it["words"] & said), it["type"] == "image", it.get("beat") == bid, len(it["words"] & said)))


def _moving(cfg, pub, item, b, secs, k, log):
    """The picture as a rigid camera-move clip (absolute path), or the picture itself when no move renders."""
    from . import legal_gate, short_variety as sv
    src = sv._place(item, pub)
    if item["type"] != "image": return Path(pub) / src
    cb = legal_gate._framed(cfg, pub, log)({"type": "image", "src": src, "tag": item.get("tag") or "GENERATED", "from": 0},
                                           b, secs, MOVES[k % len(MOVES)])
    return Path(pub) / cb["src"]


def _edit_ids(job, k, b, details):
    """Smoke beat (timeline) -> [beat-editor ids] to re-make. Shorts: the beat itself. Explainer: the editor slots holding the
    flagged shots ("shot 3: ..." -> bg 3 -> its slot); a beat-wide flag with one slot -> that slot. [] when it can't tell."""
    if k == "short": return [b["id"]]
    import re
    from . import edit
    lay = [x for x in edit.long_layout(job) if x.get("beat") == b["id"]]
    shots = {int(m.group(1)) for d in details for m in [re.match(r"shot (\d+):", str(d))] if m}
    if not shots: return [lay[0]["id"]] if len(lay) == 1 else []
    slot_of = {i: sl for sl, ix in edit._slots(b) for i in ix}
    want = {slot_of.get(i) for i in shots}
    return [x["id"] for x in lay if x.get("vi") in want]


CARD_BUG = "card-text-edge"
CARD_BUGS = {CARD_BUG, "card-words"}   # text off the frame, or a title word missing from the card


def _codes(fs):
    return {f[0] if isinstance(f, (list, tuple)) else (f.get("bug") if isinstance(f, dict) else f) for f in fs or []}


def card_beats(flags):
    """{beat: flags} -> [beats with card text off the frame] (Grok 12-16: repaired here, never with a pool picture)."""
    return [bid for bid, fs in (flags or {}).items() if CARD_BUGS & _codes(fs)]


def _card_fixes(job, k, pub, b, step):
    """One repair step on beat b's card shots, in the timeline. step "still": a framed card clip back on its own still (fit
    still, no camera move). step "smaller": the card drawn again with smaller text inside the safe margins (explainer only).
    -> [shot indexes changed]"""
    from . import beat_smoke
    changed = []
    for i, bg in enumerate(b.get("bgs") or []):
        which = beat_smoke.card_shot(b, bg)
        if not which: continue
        if step == "still":
            still = str(bg.get("still") or "")
            if bg.get("type") == "video" and still and (Path(pub) / still).is_file():
                nb = {x: bg[x] for x in ("from", "slot", "credit", "side_credit") if x in bg}
                nb.update(type="image", src=still, fit="still", tag=str(bg.get("tag") or "GENERATED").replace(" · CAMERA", ""))
                b["bgs"][i] = nb; changed.append(i)
        elif step in ("redraw", "smaller") and k == "long":
            from . import explainer
            from .pipeline import Job
            sc = 1.0 if step == "redraw" else 0.8   # redraw: the same size, every word fitted (cards._fit)
            rel = f"charts/_{which}_card_{'fit' if step == 'redraw' else 's80'}.jpg"
            explainer.remake_card(job, Job(job).plan(), which, Path(pub) / rel, scale=sc)
            nb = {x: bg[x] for x in ("from", "slot", "credit", "side_credit") if x in bg}
            nb.update(type="image", src=rel, fit="still", tag="GENERATED · CARD")
            b["bgs"][i] = nb; changed.append(i)
    return changed


def _resplice(job, k, mp4, data, units, cfg, log, fade_end=False):
    """Render the timeline's frames [a, e) of each unit and splice them into the output (the editor's own splice); the old
    frames are kept in edit/card_old_<a>.mp4. The last unit of a video with an end beat fades out as ffassembly does."""
    from . import edit, media, ffassembly
    job = Path(job); ed = job / "edit"; ed.mkdir(exist_ok=True)
    k = "short" if k == "short" else "explainer"   # edit.TL's timeline keys (keyframes are prepared by the caller, off the GPU lock)
    total = edit.tl_frames(job, k)[1]
    for a, e in units:
        raw, seg = ed / "card_raw.mp4", ed / "card_seg.mp4"
        n = e - a
        from . import ffroute
        if not ffroute.remotion_on(cfg):   # owner 2027-01-02 FFmpeg-first: the unit's frames cut by FFmpeg, no Remotion
            ffroute.segment(data, edit._tl_pub(job, k), a, e, raw, ed / "ff_card", edit._tl_size(data, "short" if k == "short" else "explainer"), log)
        else:
            import copy
            props = copy.deepcopy(data)   # media served over http from Video Studio, as every editor render (edit._urlify_props)
            edit._urlify_props(props, edit._tl_pub(job, k), k)
            edit._render(job, "Teaser", props, raw, cfg, log, frames=(a, e - 1), scale=1.0, audio=False)
        vf = (["-vf", f"fade=t=out:st={max(0.0, n / edit.FPS_S - ffassembly.END_FADE_S):.3f}:d={ffassembly.END_FADE_S}"]
              if fade_end and e >= total else [])
        media.ff("-i", raw, "-an", *vf, *edit.ENC_S, "-frames:v", n, "-force_key_frames", edit._seg_kf(job, k, a, e),
                 "-forced-idr", 1, seg)
        if edit._nframes(seg) != n: raise RuntimeError(f"rendered {edit._nframes(seg)} frames for the card, expected {n}")
        edit._splice(job, k, Path(mp4), a, e, seg, log, keep_old=ed / f"card_old_{a}.mp4")
        for x in (raw, seg): Path(x).unlink(missing_ok=True)
    edit._stamp_keyframes(job, k)


def repair_cards(job, k, pub, tj, mp4, bids, cfg, log, wait=300):
    """Grok 12-16 (job 141425's end card spun off the frame): each card beat is put back on its own still and scanned again;
    as a last step the card is drawn again with smaller text. -> [beats fixed]. A beat still failing stays flagged."""
    from . import beat_smoke, edit, gpu_lock
    job = Path(job); fixed = []
    for bid in bids:
        for step in ("still", "redraw", "smaller"):
            data = json.loads(Path(tj).read_text(encoding="utf-8"))
            b = next((x for x in data.get("beats") or [] if x.get("id") == bid), None)
            if b is None: break
            idx = _card_fixes(job, k, pub, b, step)
            if not idx:
                log(f"  card repair {bid}: nothing to do for step '{step}'"); continue
            shots = [(fa, fe) for x, i, _, fa, fe in beat_smoke._shots(data) if x == bid and i in idx]
            tk = "short" if k == "short" else "explainer"
            units = sorted({(a, e) for u, a, e in edit.tl_frames(job, tk)[0] for fa, fe in shots if a <= fa < e})
            if not units:
                log(f"  card repair {bid}: no frame range for the card; left flagged"); break
            try:
                # Factory trial 2 (12-16): the one-time keyframe prep (~5 min of CPU ffmpeg) ran under the GPU lock and held a
                # live job's judge for 397 s - it runs before the lock now; only the Remotion render holds it
                edit.ensure_keyframes(job, log, tk)
                with gpu_lock.holder(desc=f"card-repair:{job.name}:{bid}", timeout=wait):
                    _resplice(job, k, mp4, data, units, cfg, log, fade_end=any(x.get("id") == "end" for x in data["beats"]))
                    Path(tj).write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
            except Exception as e:
                if str(e) == "cancelled" or type(e).__name__ == "Paused": raise
                log(f"  card repair {bid} ({step}) failed ({type(e).__name__}: {str(e)[:160]})"); break
            left = beat_smoke.scan(mp4, data, log, only={bid}, report=False)
            if not CARD_BUGS & _codes(left.get(bid)):
                log(f"  card repair {bid}: fixed ({step})"); fixed.append(bid); break
            log(f"  card repair {bid}: card text still cut or missing after '{step}'")
    return fixed


def repair(job, cfg, log=print, stop=lambda: False):
    """Re-splice the picture-bug beats of every output video. -> {video name: [beats still flagged]} (the new smoke_open)."""
    from . import edit, review, gpu_lock, beat_smoke, short_variety as sv
    from .pipeline import Job
    job = Path(job); st = Job(job).state
    smoke = dict(st.get("smoke_open") or {})
    if not cfg.get("smoke_repair_on", True) or not smoke: return smoke
    deadline = time.monotonic() + float(cfg.get("smoke_repair_budget_s", 600))
    from . import limits
    cap = limits.cap(cfg, "smoke_repair_max")   # owner 2026-12-16: None = every flagged beat; the time budget stays
    before = st.get("edit_target")
    for name, flagged in sorted(smoke.items(), key=lambda kv: "short" not in kv[0].lower()):   # the Short first (Grok 12-16)
        # owner 2027-01-01 postmortem (nickel): 7 s before the budget ran out the explainer was re-scanned (2.5 min) only to
        # stop with "budget spent" - no re-scan unless the time left covers at least one re-render
        if stop() or time.monotonic() + float(cfg.get("smoke_repair_secs_per_beat", 200)) > deadline:
            log(f"  smoke repair: budget spent before {name}; {len(flagged)} beat(s) left for the beat editor"); continue
        k = "short" if "short" in name.lower() else "long"
        pub = job / ("short" if k == "short" else "build") / "public"
        tj = pub / "teaser.json"; mp4 = job / "output" / name
        flags = flagged if isinstance(flagged, dict) else {bid: [] for bid in flagged}
        bids = repairable(flags) if isinstance(flagged, dict) else list(flagged)
        details = {b: [f[1] if isinstance(f, (list, tuple)) and len(f) > 1 else "" for f in v] for b, v in flags.items()}
        full = None
        try:
            if not isinstance(flagged, dict):   # pipeline keeps only beat ids: measure again to know which bugs
                full = beat_smoke.scan(mp4, json.loads(tj.read_text(encoding="utf-8")), log, only=set(bids), report=False)
                bids = repairable(full)
                details = {b: [d for _, d in v] for b, v in full.items()}
        except Exception as e:
            log(f"  smoke repair {name}: re-scan failed ({str(e)[:120]}); trying every flagged beat")
        try:   # Grok 12-16: card text off the frame is repaired on its own (still first, then smaller text), never a pool picture
            cflags = full if isinstance(full, dict) else flags
            cb = card_beats(cflags)
            if cb and tj.exists() and mp4.exists() and not stop():
                fixed = repair_cards(job, k, pub, tj, mp4, cb, cfg, log, float(cfg.get("smoke_repair_gpu_wait_s", 300)))
                still_bad = [b for b in cb if b not in fixed]
                if isinstance(smoke[name], dict): smoke[name] = {b: v for b, v in smoke[name].items() if b not in fixed}
                else: smoke[name] = [b for b in smoke[name] if b not in fixed]
                if still_bad: log(f"  smoke repair {name}: card text still at the edge on {', '.join(still_bad)}; left flagged")
        except Exception as e:
            if str(e) == "cancelled" or type(e).__name__ == "Paused": raise
            log(f"  card repair {name} skipped ({type(e).__name__}: {str(e)[:160]})")
        bids = bids[:cap]
        if not bids or not tj.exists() or not mp4.exists(): continue
        try:
            Job(job).save(edit_target="short" if k == "short" else "long")
            ek = edit.kind(job)
            if (ek == "short") != (k == "short"):
                log(f"  smoke repair {name}: the editor has no {k} here; left for the beat editor"); continue
            data = json.loads(tj.read_text(encoding="utf-8"))
            from . import legal_gate
            used = legal_gate._on_screen(data)
            ws = edit.workspace(job, ek); batch, done, owner = [], [], {}
            n = 0
            for bid in bids:
                if stop() or time.monotonic() > deadline: log("  smoke repair: budget spent"); break
                # 2026-12-25 (job 20261225_214614: 11 replacements picked at ~37 s each, then time for none of them): stop
                # picking once the batch already fills the render time that is left
                _per = float(cfg.get("smoke_repair_secs_per_beat", 200))
                if _per > 0 and batch and len(batch) >= (deadline - time.monotonic()) // _per:
                    log(f"  smoke repair: the batch fills the time left ({len(batch)} re-render(s)); the rest stay for the beat editor"); break
                b = next((x for x in data["beats"] if x.get("id") == bid), None)
                eids = _edit_ids(job, k, b, details.get(bid) or []) if b else []
                if not eids:
                    log(f"  smoke repair {bid}: no editor slot found for the flagged shot; left for the beat editor"); continue
                had = len(batch)
                for eid in eids:
                    rv = edit.open_beat(job, eid, cfg, log)
                    secs = float((((rv or {}).get("beats") or {}).get(eid) or {}).get("secs") or b.get("dur") or 4.0)
                    _t0 = time.monotonic()
                    item = pick(data, job, pub, bid, used, secs)
                    if not item:
                        log(f"  smoke repair {bid}: no unused picture on disk; left for the beat editor"); break
                    clip = _moving(cfg, pub, item, b, secs, n, log); n += 1
                    used.add(sv._dest(item, pub))
                    from . import made_ledger   # owner 2026-12-21: the scrubber says what really made it and how long it took
                    made = f"{made_ledger.words(item['kind'])} ({Path(item['src']).name}) with a camera move, smoke repair"
                    batch.append((eid, [review.supply(ws, eid, str(clip), "GENERATED", cfg, log, made=made, took=time.monotonic() - _t0)], "auto"))
                    owner[eid] = bid
                    log(f"  smoke repair {bid} ({eid}): {Path(item['src']).name} ({item['kind']}) with a camera move")
                if len(batch) > had: done.append(bid)
            if batch:
                # 2026-12-25 (job 20261225_182203: 8 beats re-rendered in 1568 s on a 1500 s budget, the stall guard stopped the
                # job): the batch takes only as many beats as the time left can render (smoke_repair_secs_per_beat, ~200 s each
                # measured); the rest stay flagged for the beat editor.
                per = float(cfg.get("smoke_repair_secs_per_beat", 200))
                fit = max(0, int((deadline - time.monotonic()) // per)) if per > 0 else len(batch)
                if fit < len(batch):
                    cut = batch[fit:]; batch = batch[:fit]
                    gone = {owner.get(e) for e, _, _ in cut}
                    done = [d for d in done if d not in gone or any(owner.get(e) == d for e, _, _ in batch)]
                    log(f"  smoke repair: time for {fit} of {fit + len(cut)} beat re-render(s) (~{per:.0f}s each); "
                        f"{', '.join(sorted(x for x in gone if x))} left for the beat editor")
            if batch:
                wait = float(cfg.get("smoke_repair_gpu_wait_s", 300))   # Grok 12-16: on the job's critical path - a short wait only
                with gpu_lock.holder(desc=f"smoke-repair:{job.name}:{len(batch)} beat(s)", timeout=wait):
                    edit.apply_batch(job, batch, cfg, log)
                left = beat_smoke.scan(mp4, json.loads(tj.read_text(encoding="utf-8")), log, only=set(done))
                was = full if isinstance(full, dict) else flags
                # 2026-12-24: undo only a beat the splice made WORSE (a bug it did not have). A beat that merely kept one of its
                # old bugs is better than before; undoing it re-rendered every clean beat of the pass (508 s, budget overrun).
                worse = {b for b, fs in left.items() if _codes(fs) - _codes((was or {}).get(b))}
                if left and not worse:
                    log(f"  smoke repair {name}: {', '.join(sorted(left))} still flagged, but no worse than before the splice; kept")
                if worse:
                    # Grok 12-16: a repair never leaves a beat worse - undo the pass, re-apply only the beats that came out clean
                    keep = [x for x in batch if owner[x[0]] not in worse]
                    late = time.monotonic() > deadline   # past the budget: undo only, never a second render pass
                    log(f"  smoke repair {name}: {', '.join(sorted(worse))} worse after the splice; undoing the pass"
                        + (f" and re-applying the {len(keep)} clean beat(s)" if keep and not late else
                           " (budget spent: the clean beats are not re-rendered)" if keep else ""))
                    with gpu_lock.holder(desc=f"smoke-repair-undo:{job.name}", timeout=wait):
                        edit.undo(job, log)
                        if keep and not late: edit.apply_batch(job, keep, cfg, log)
                    done = [d for d in done if d not in worse and not (late and keep)]
                rest = [x for x in (flags if isinstance(flagged, dict) else flagged) if x not in done]
                smoke[name] = sorted(set(rest) | set(left))
                log(f"  smoke repair {name}: {len(done)} beat(s) re-spliced, {len(left)} still flagged after the re-scan")
        except Exception as e:
            if str(e) == "cancelled" or type(e).__name__ == "Paused": raise
            log(f"  smoke repair {name} skipped ({type(e).__name__}: {str(e)[:200]})")
        finally:
            Job(job).save(edit_target=before or "short")
    smoke = {k2: v for k2, v in smoke.items() if v}
    Job(job).save(smoke_open=smoke)
    return smoke
