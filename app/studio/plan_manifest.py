"""Plan-first asset manifest (owner Tariq, 2026-12-19): every asset and QC verdict before splice-only assembly."""
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path

_MANIFEST = "build/asset_manifest.json"
_ASSEMBLE_ONLY = False


def assemble_only():
    return _ASSEMBLE_ONLY


@contextmanager
def splice_only_assembly():
    """Assembly must not run asset discovery (conveyor, stock, late Flow, music pick)."""
    global _ASSEMBLE_ONLY
    _ASSEMBLE_ONLY = True
    try:
        yield
    finally:
        _ASSEMBLE_ONLY = False


def _compact(am):
    n = len(am.get("beats") or [])
    ready = sum(1 for b in am.get("beats") or [] if b.get("ready"))
    floor = sum(1 for b in am.get("beats") or [] if b.get("rung") == "card" or b.get("qc_verdict") == "FLOOR")
    return {"complete": bool(am.get("complete")), "beats": n, "ready": ready, "floor": floor,
            "preflight_done": bool((am.get("preflight") or {}).get("done"))}


def _manifest_path(job):
    p = Path(job) / _MANIFEST
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _write_file(job, am):
    _manifest_path(job).write_text(json.dumps(am, indent=1, ensure_ascii=False), encoding="utf-8")


def _persist(job, am, log):
    from .pipeline import Job
    _write_file(job, am)
    Job(job).save(asset_manifest=_compact(am))


def _disable_rung(guard, name, reason, log):
    from . import rung_guard
    if name in rung_guard.NEVER_OFF:
        return
    with guard.lock:
        if name not in guard.off:
            guard.off[name] = f"off for this job (service absent: {str(reason)[:120]})"
            log(f"  RUNG OFF: {name} -> service absent ({str(reason)[:120]})")


def _qc_login_preflight(cfg, job, pf, log):
    """Spec 12-19 item 3: Koda's QC route checked before the first beat (no ChatGPT login, no interactive sign-in)."""
    from . import video_qc as vq
    if vq.mode_of(cfg) == "off":
        return
    try:
        r = vq.route_preflight(cfg, job, log)
    except Exception as e:
        r = {"ok": None, "why": f"preflight error ({type(e).__name__}: {str(e)[:120]}); asked per clip"}
    pf["qc_accounts"] = {"koda": r}
    log(f"  QC route (Koda): {'answering' if r['ok'] else 'ABSENT - clips kept + flagged, no per-beat wait' if r['ok'] is False else 'unknown - asked per clip'}"
        f" ({str(r['why'])[:160]})")


def preflight_services(cfg, job_dir, log=print, *, mode="long"):
    """Once per job before the explainer asset stages (charts+). Idempotent."""
    from .pipeline import Job
    job = Path(job_dir)
    j = Job(job)
    am = {}
    mf = job / _MANIFEST
    if mf.is_file():
        try:
            am = json.loads(mf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            am = {}
    if (am.get("preflight") or {}).get("done"):
        return am.get("preflight")
    log("== asset preflight (login / service availability) ==")
    pf = {"done": True, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "qc_accounts": {}, "services": {}, "disabled_rungs": []}
    from . import video_qc as vq, rung_guard, revisit

    # Phase A 2026-12-19 (owner): planning never checks a ChatGPT login and never turns QC off up front. QC is asked of
    # Koda directly, clip by clip; a clip with no verdict is never a silent pass (video_qc.gate_beat: next rung / floor).
    # Tariq 2026-12-20 (PORT-RUNG-YIELD-EXTRAS): a QC liveness check before the beats - Koda's PC-helper heartbeat, no ChatGPT
    # login probe. QC offline never turns QC off and never drops landed clips: it is flagged; clips are kept for the gate.
    try:
        from . import stock_exchange as _sx
        alive, awhy = _sx.helper_state(cfg)
    except Exception as e:
        alive, awhy = True, f"unknown ({str(e)[:80]})"
    pf["qc_alive"] = {"ok": bool(alive), "reason": str(awhy)[:200]}
    if not alive:
        log(f"  QC OFFLINE at preflight ({awhy}): landed clips are kept and flagged for QC before assembly")
        revisit.plant(job, stage="preflight", rung="koda_qc", failure_class="qc_offline", reason=str(awhy)[:200])
    guard = rung_guard.for_job(job)
    from . import wangp
    try:   # each check on its own: one broken probe never skips the source / QC checks below (job 20261220_093402)
        if not wangp.installed(cfg):
            wok, wwhy = False, "not installed"
        elif wangp.is_down() and not cfg.get("wangp_on_demand", True):
            wok, wwhy = False, wangp.UNREACHABLE
        else:
            wok, wwhy = wangp.quick_available(cfg)
            if not wok and cfg.get("wangp_on_demand", True) and wangp.installed(cfg):
                wok, wwhy = True, "on-demand (not running)"
    except Exception as e:
        wok, wwhy = False, f"probe error ({type(e).__name__}: {str(e)[:100]})"
        log(f"  preflight: WanGP check failed ({wwhy}); continuing with the other checks")
    pf["services"]["wangp"] = {"ok": wok, "reason": wwhy}
    if not wok:
        _disable_rung(guard, "wangp", wwhy, log)
        revisit.plant(job, stage="preflight", rung="wangp", failure_class="service_absent", reason=wwhy)
        pf["disabled_rungs"].append("wangp")
    from . import flow_batch as fb
    try: on, fwhy = fb.enabled(cfg)
    except Exception as e:
        on, fwhy = False, f"check error ({type(e).__name__}: {str(e)[:100]})"
        log(f"  preflight: Flow check failed ({fwhy}); continuing with the other checks")
    pf["services"]["flow_batch"] = {"ok": on, "reason": fwhy}
    if cfg.get("flow_batch_on", True) and not on:
        _disable_rung(guard, "flow", fwhy or "flow batch unavailable", log)
        revisit.plant(job, stage="preflight", rung="flow", failure_class="service_absent", reason=fwhy or "flow absent")
        pf["disabled_rungs"].append("flow")
    from . import source_visuals
    try: s_ok, s_why = source_visuals.availability(job)
    except Exception as e: s_ok, s_why = True, f"not checked ({type(e).__name__}: {str(e)[:100]})"
    pf["services"]["source"] = {"ok": s_ok, "reason": s_why}
    if not s_ok:
        log(f"  RUNG OFF: source -> {s_why} (source excerpts will be 0 for this job by design, not by failure)")
        revisit.plant(job, stage="preflight", rung="source", failure_class="service_absent", reason=s_why)
        pf["disabled_rungs"].append("source")
    _qc_login_preflight(cfg, job, pf, log)
    am["preflight"] = pf
    am.setdefault("beats", [])
    am.setdefault("assets", {})
    _persist(job, am, log)
    banner = "=" * 72
    def _qc_tag(v):
        if v.get("ok") is True:
            return "ok"
        if v.get("ok") is False:
            return "absent"
        return "per clip"
    qc_line = ", ".join(f"{k}={_qc_tag(v)}" for k, v in pf.get("qc_accounts", {}).items()) or "qc=off"
    log(f"{banner}\nAsset preflight done: {qc_line}; rungs off: {', '.join(pf['disabled_rungs']) or 'none'}\n{banner}")
    return pf


def _conv_state(job):
    from . import conveyor as conv
    return conv._read(conv._dir(job) / "state.json", {})


def _qc_by_bid(job):
    from . import video_qc as vq
    out = {}
    for r in (vq.load_store(job).get("records") or []):
        bid = str(r.get("bid") or "")
        if bid:
            out[bid] = r
    return out


def _flagged_ids(job):
    from .pipeline import Job
    q = Job(job).state.get("revisit_queue") or []
    return {str(e.get("id") or "") for e in q if e.get("id")}


def _visual_media(v):
    if v.get("media"):
        return v["media"]
    if v.get("type") == "chart":
        return "chart"
    if v.get("g"):
        return "graphic"
    if v.get("card"):
        return "card"
    if v.get("conveyor_rung"):
        return v.get("conveyor_rung")
    return v.get("type") or "visual"


def _beat_ready(job, v, cstate):
    bid = v["id"]
    rec = cstate.get(bid) or {}
    if rec.get("rung") == "card" or v.get("conveyor_rung") == "card":
        return True
    if v.get("g") or v.get("chart") or v.get("card"):
        return True
    if v.get("stock"):
        return (job / v["stock"]).is_file()
    from . import director
    try:
        files = director._long_assets_of(job, v)
    except Exception:
        files = []
    return bool(files) and all((job / f).is_file() for f in files)


_VID = (".mp4", ".mov", ".webm", ".mkv")
_IMG = (".jpg", ".jpeg", ".png", ".webp")


def accept_media(path, slot=None, *, min_luma=8.0, min_frac=0.5):
    """Phase B (2026-12-19) B-roll acceptance: the landed file decodes, is not black, and a clip covers at least half its slot
    (the assembler loops/holds the rest). -> (ok, why). Missing tools never fail a beat (ok, 'unchecked')."""
    import subprocess
    p = Path(path)
    try:
        if not p.is_file() or p.stat().st_size < 1024: return False, "file missing or empty"
        from . import media, ffsplice
        ext = p.suffix.lower()
        if ext in _VID:
            o = subprocess.run([media._bin("ffprobe"), "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                               capture_output=True, text=True, timeout=60).stdout.strip()
            try: d = float(o)
            except ValueError: return False, "clip does not decode"
            if slot and d < float(slot) * min_frac: return False, f"clip {d:.1f}s for a {float(slot):.1f}s slot"
            idx = max(0, int(d * 15))   # middle frame at 30 fps
        elif ext in _IMG: idx = 0
        else: return True, "unchecked type"
        fr = ffsplice.frame_rgb(p, idx)
        if fr is None: fr = ffsplice.frame_rgb(p, 0)
        if fr is None: return False, "no frame decodes"
        if float(fr.mean()) < min_luma: return False, f"black frame (mean {float(fr.mean()):.1f})"
        return True, "ok"
    except Exception as e:
        return True, f"unchecked ({type(e).__name__})"


def _beat_path(job, v, cstate):
    if v.get("stock"):
        return v["stock"]
    rec = cstate.get(v["id"]) or {}
    if rec.get("file"):
        return rec["file"]
    from . import director
    try:
        fs = director._long_assets_of(job, v)
    except Exception:
        fs = []
    return fs[0] if fs else None


def _qc_fields(job, rec, cfg, bid, flagged):
    from . import video_qc as vq
    if not vq.enforce_on(cfg):
        return "OFF", "", bool(bid in flagged)
    if vq.job_disabled(job):
        return "ABSENT", "", True
    if not rec:
        return "SKIP", "", bid in flagged
    v = rec.get("verdict")
    if v == "PASS":
        return "PASS", rec.get("account") or "", bid in flagged
    if v == "REJECT":
        return "REJECT", rec.get("account") or "", True
    return "ABSENT", rec.get("account") or "", True


def still_mp4(job, bid, image, secs, vo="", rung="", provider=""):
    """Spec 12-19 item 7: one landed still -> its own MP4: that single image, the beat's narration length, an eased camera
    move, NO overlay (no text, caption or chip), labelled in the file's metadata. -> rel path (from the job dir)."""
    from . import animated_still, media
    job = Path(job)
    d = job / "build" / "stills_mp4"; d.mkdir(parents=True, exist_ok=True)
    raw, out = d / f"{bid}_raw.mp4", d / f"{bid}.mp4"
    animated_still.render(image, max(1.0, float(secs or 5.0)), raw, animated_still.pick_motion(vo or ""))
    label = f"beat={bid}; rung={rung or '?'}; provider={provider or '?'}; still={Path(image).name}; made=still_own_mp4"
    media.ff("-i", str(raw), "-c", "copy", "-metadata", f"title={job.name}:{bid}", "-metadata", f"comment={label}",
             "-movflags", "+faststart", str(out), timeout=120)
    try: raw.unlink()
    except OSError: pass
    if not media.ok(out, 0.2): raise RuntimeError("still MP4 not written")
    return out.relative_to(job).as_posix()


def still_mp4s(job, plan, beats, bare, cstate, log=print):
    """Every bare still of the manifest gets its MP4; the conveyor state points at it (the still stays as still_file), so
    assembly strings clips only. -> set of beat ids made."""
    from . import conveyor as conv
    job = Path(job); made = set()
    vo_of = {v["id"]: conv.vo_of(plan, s, v) for s in plan.get("sections") or [] for v in s.get("visuals") or []}
    try: trace = json.loads((job / "build" / "provenance_trace.json").read_text(encoding="utf-8"))
    except (OSError, ValueError): trace = {}
    by = {b["id"]: b for b in beats}
    vis = {v["id"]: v for s in plan.get("sections") or [] for v in s.get("visuals") or []}
    sf = conv._dir(job) / "state.json"; st = conv._read(sf, {})
    for bid in bare:
        b = by[bid]; rec = st.get(bid) or cstate.get(bid) or {}
        try:
            rel = still_mp4(job, bid, job / b["path"], rec.get("slot") or 5.0, vo_of.get(bid, ""), b.get("rung"),
                            (trace.get(bid) or {}).get("provider", ""))
        except Exception as e:
            log(f"  {bid}: still MP4 failed ({type(e).__name__}: {str(e)[:120]}); flagged"); continue
        if bid in st:
            st[bid] = dict(st[bid], still_file=st[bid].get("file"), file=rel)
        v = vis.get(bid)
        if v is not None:   # assembly reads the plan: the beat now strings its MP4, the still is kept beside it
            if v.get("stock"): v["still_file"] = v["stock"]
            v.update(stock=rel, type="motion")
        b["path"] = rel; made.add(bid)
        log(f"  {bid}: landed still -> its own MP4 ({rel}, {float(rec.get('slot') or 5.0):.1f}s, no overlay, labelled)")
    if made:
        conv._write(sf, st)
        try:
            from .pipeline import Job
            Job(job).save_plan(plan)
        except Exception as e:
            log(f"  still MP4s: plan not saved ({str(e)[:100]})")
    return made


def build_manifest(cfg, job_dir, plan, log=print, *, music=None, jid=""):
    job = Path(job_dir)
    cstate = _conv_state(job)
    qc = _qc_by_bid(job)
    flagged = _flagged_ids(job)
    beats = []
    for s in plan.get("sections") or []:
        for v in s.get("visuals") or []:
            bid = v["id"]
            qrec = qc.get(bid, {})
            path = _beat_path(job, v, cstate)
            rung = v.get("conveyor_rung") or v.get("director_rung") or (cstate.get(bid) or {}).get("rung") or ""
            ready = _beat_ready(job, v, cstate)
            acc = None
            crung = (cstate.get(bid) or {}).get("rung")
            # 2026-12-25 (job 20261225_182203): 3 chart beats ("chart over the previous picture" - no clip of their own) and 4 Koda
            # clips shown unchanged under their licence (8 s, looped by premake to fill the slot) were floored to cards here,
            # overruling the conveyor. A chart / drawn / card beat has no B-roll to accept; a beat the conveyor locked was fitted
            # to its slot by the conveyor and premake - only decode and black-frame are checked for it, not its raw length.
            drawn_beat = bool(v.get("chart") or v.get("g") or v.get("card"))
            if ready and path and cfg.get("broll_acceptance", True) and crung != "card" and not drawn_beat:
                ok_, why_ = accept_media(job / path, None if crung else (cstate.get(bid) or {}).get("slot"))
                acc = why_
                if not ok_:
                    ready = False
                    log(f"  {bid}: B-roll not accepted ({why_})")
                    try:
                        from . import revisit
                        revisit.plant(job, beat_id=bid, stage="assemble", rung=rung or "?", failure_class="broll_rejected", reason=why_)
                    except Exception: pass
            qv, acct, fl = _qc_fields(job, qrec, cfg, bid, flagged)
            if (cstate.get(bid) or {}).get("rung") == "card":
                qv = qv if qv not in ("", "PENDING", "OFF") else "FLOOR"
            beats.append({
                "id": bid,
                "path": path,
                "rung": rung,
                "media": _visual_media(v),
                "qc_verdict": qv,
                "qc_account": acct,
                "flagged": fl,
                "ready": ready,
                "accept": acc,
            })
    assets = {
        "voice": (job / "voice" / "full.wav").is_file() or any((job / "voice" / f"{s['id']}.wav").is_file()
                                                                for s in plan.get("sections") or [] if s.get("id")),
        "captions": True,
        "charts": (job / "charts").is_dir() and any((job / "charts").glob("*")),
        "music": music or {},
    }
    if cfg.get("captions") is False:
        assets["captions"] = False
    # owner addendum 2026-12-19: EACH landed still gets its own MP4 (animated / camera move), every beat; never a bare image
    bare = [b["id"] for b in beats if b["ready"] and b.get("path") and Path(str(b["path"])).suffix.lower() in _IMG and b["rung"] != "card"]
    if bare and cfg.get("still_own_mp4", True):   # spec 12-19 item 7: make each one's MP4 now, before stringing
        made = still_mp4s(job, plan, beats, bare, cstate, log)
        bare = [b for b in bare if b not in made]
    for bid in bare:
        log(f"  {bid}: landed still has no MP4 of its own (every-still coverage)")
        try:
            from . import revisit
            revisit.plant(job, beat_id=bid, stage="assemble", rung="animated_still", failure_class="still_not_animated", reason="bare still")
        except Exception: pass
    complete = all(b["ready"] or b["rung"] == "card" for b in beats)
    am = {
        "built": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "preflight": {},
        "assets": assets,
        "beats": beats,
        "complete": complete,
    }
    try:
        if _manifest_path(job).is_file():
            old = json.loads(_manifest_path(job).read_text(encoding="utf-8"))
            am["preflight"] = old.get("preflight") or {}
    except (OSError, ValueError):
        pass
    try:
        from .pipeline import Job
        st_pf = (Job(job).state.get("asset_manifest") or {}).get("preflight")
        if st_pf and not am["preflight"]:
            am["preflight"] = st_pf
    except Exception:
        pass
    r = sum(1 for b in beats if b["ready"])
    f = sum(1 for b in beats if b["rung"] == "card")
    log(f"Asset manifest: {len(beats)} beats, {r} ready, {f} floor, complete={complete}; still coverage: "
        f"{'every landed still has its own MP4' if not bare else f'{len(bare)} bare still(s)'}")
    am["bare_stills"] = bare
    _persist(job, am, log)
    return am


def _floor_visual(job, plan, v, log):
    from . import conveyor as conv, revisit
    bid = v["id"]
    conv._lock({"job": job, "v": v, "bid": bid, "log": log}, "card", None, "asset manifest gate")
    sf = conv._dir(job) / "state.json"
    state = conv._read(sf, {})
    state[bid] = {"rung": "card", "file": None, "why": "manifest gate floor"}
    conv._write(sf, state)
    revisit.plant(job, beat_id=bid, stage="assemble", rung="card", failure_class="deterministic",
                  reason="beat not ready at manifest gate; card floor")
    log(f"  {bid}: manifest gate -> card floor (asset missing or unready)")


def gate_assemble(cfg, job_dir, plan, log=print, save_plan=None):
    """Before assembly: require manifest; floor unready beats once; refresh manifest. No discovery."""
    if assemble_only() is False:
        pass
    job = Path(job_dir)
    man_f = _manifest_path(job)
    if not man_f.is_file():
        log("Asset manifest gate: no manifest yet; building from plan state")
        build_manifest(cfg, job, plan, log)
    am = json.loads(man_f.read_text(encoding="utf-8"))
    if am.get("complete"):
        log("Asset manifest gate: complete — splice-only assembly")
        return am
    by_id = {v["id"]: v for s in plan.get("sections") or [] for v in s.get("visuals") or []}
    for b in am.get("beats") or []:
        if b.get("ready"):
            continue
        v = by_id.get(b["id"])
        if not v:
            continue
        _floor_visual(job, plan, v, log)
    if save_plan:
        save_plan(plan)
    am = build_manifest(cfg, job, plan, log)
    if not am.get("complete"):
        log("Asset manifest gate: some beats still unready after floors; continuing without discovery")
    return am


def finish_planning(cfg, job_dir, plan, jid, log=print, stop=lambda: False, save_plan=None):
    """End of premake: late Flow upgrade, music selection, final manifest."""
    from . import conveyor as conv
    job = Path(job_dir)
    if assemble_only():
        raise RuntimeError("finish_planning called during assemble")
    if conv.on(cfg):
        try:
            if conv.flow_upgrade(cfg, job, plan, log, stop, save=save_plan):
                if save_plan:
                    save_plan(plan)
        except Exception as e:
            if str(e) == "cancelled":
                raise
            log(f"Late Flow upgrade at planning skipped ({type(e).__name__}: {str(e)[:200]})")
    from . import music
    tracks = {}
    if cfg.get("music_on", True) and cfg.get("music_long", True):
        tracks = music.plan_for_job(cfg, job_dir, plan, jid, log, kind="long")
    try:   # spec 12-19 item 8: per-rung yield for this job (log + build/rung_yield.json)
        conv.log_yield(job, log)
    except Exception as e:
        log(f"Rung yield not computed ({str(e)[:120]})")
    try:   # spec 12-19 item 3: kept-unverified clips get their QC verdict now, only if QC is alive
        from . import video_qc
        video_qc.pending_gate(cfg, job, log, stop)
    except Exception as e:
        if str(e) == "cancelled":
            raise
        log(f"Pre-assembly QC skipped ({type(e).__name__}: {str(e)[:160]}); kept clips stay flagged")
    return build_manifest(cfg, job_dir, plan, log, music=tracks, jid=jid)