"""Pictures while the narrator speaks (owner 2026-12-10, plan item 10: "web picture rungs in parallel with narration").

The Nvidia explainer read its narration for 31 min with nothing beside it, then walked 93 beats for 78 min. Narration runs on
the GPU; the AI image services are web pages. So while the voice stage runs, this thread makes the AI picture of every
explainer beat the media plan marked "ai" that the plan-stage Flow batch did not cover - under the SAME key the walk's
ai_image rung uses (qcfix_<beat>), so the walk later finds it ready instead of waiting on a website. The walk waits for this
thread (capped) before it starts, so the two never drive the same browser profile at once."""
import json, threading, time
from pathlib import Path

_RUN = {}   # job dir -> {"thread", "stop", "done", "made"}


def _todo(job, plan, cap):
    job = Path(job)
    try: mp = (json.loads((job / "build" / "media_plan.json").read_text(encoding="utf-8")) or {}).get("long") or {}
    except (OSError, ValueError): mp = {}
    try: flow = {str(x.get("id") if isinstance(x, dict) else x) for x in (json.loads((job / "build" / "flow_batch" / "result.json").read_text(encoding="utf-8")).get("saved") or [])}
    except (OSError, ValueError, AttributeError): flow = set()
    try: prov = json.loads((job / "build" / "provenance.json").read_text(encoding="utf-8"))
    except (OSError, ValueError): prov = {}
    out = []
    for s in plan.get("sections") or []:
        for v in s.get("visuals") or []:
            vid = v.get("id")
            if not vid or vid in flow or vid in prov or v.get("own") or v.get("type") in ("chart", "graphic"): continue
            if (mp.get(vid) or {}).get("use", "ai") != "ai": continue   # source / stock / animate beats: not an AI picture first
            out.append((vid, str(v.get("vo") or v.get("narration") or s.get("vo") or "")[:900]))
    return out[:cap]


def start(job, plan, cfg, log=print, stop=lambda: False):
    """Start the side thread (no-op when off or already running). Pre-production that needs no narration first (Asset Bible
    -> one Flow message, open sources, round-2 open media: all cached on disk, so the walk's own calls find them done), then
    the AI pictures of beats no Flow batch will cover. -> True when started."""
    if not cfg.get("prefetch_pictures", True): return False
    key = str(Path(job))
    if key in _RUN and _RUN[key]["thread"].is_alive(): return False
    st = {"stop": False, "done": 0, "made": 0}
    say = lambda m: log("  [beside narration] " + str(m))
    def run():
        import copy
        from . import story_facts, flow_batch, asset_bible, open_sources, open_fill, imagegen, qc_repair
        t0 = time.time()
        c = story_facts.with_facts(cfg, Path(job), say); pc = copy.deepcopy(plan)
        batch_on = flow_batch.enabled(c)[0]
        beats = [(v["id"], (v.get("director") or {}).get("vo") or v.get("vo") or "") for s_ in pc.get("sections", []) for v in s_.get("visuals", [])]
        for name, fn in (("Asset Bible", lambda: asset_bible.build(c, Path(job), pc, say, stop) if batch_on else None),
                         ("open sources", lambda: open_sources.collect(c, Path(job), beats, say)),
                         ("open media round 2", lambda: open_fill.prefetch(c, Path(job), beats, "explainer", say))):
            if st["stop"] or stop(): break
            try: fn()
            except Exception as e: say(f"{name} skipped ({str(e)[:120]})")
        todo = [] if batch_on else _todo(job, pc, int(cfg.get("prefetch_pictures_max", 40)))
        ci = dict(qc_repair._cfg_no_google(c), imagegen_rotate=False, imagegen_per_beat=1)
        for vid, vo in todo:
            if st["stop"] or stop(): break
            try: st["made"] += bool(imagegen.generate_many(ci, Path(job), {"vo": vo}, f"qcfix_{vid}", say, aspect="16:9"))
            except Exception as e: say(f"{vid}: {str(e)[:120]}")
            st["done"] += 1
        log(f"Beside the narration ({(time.time() - t0) / 60:.1f} min): pre-production done"
            + (f", {st['made']} of {len(todo)} AI picture(s) made" if todo else ""))
    th = threading.Thread(target=run, daemon=True, name="prefetch-pictures"); st["thread"] = th
    _RUN[key] = st; th.start()
    log("Beside the narration: Asset Bible, open sources and pictures are made while the narrator reads")
    return True


def wait(job, log=print, max_s=900):
    """Before the walk: let the side thread finish (at most max_s), then stop it at its next beat. -> pictures made."""
    st = _RUN.get(str(Path(job)))
    if not st: return 0
    th = st["thread"]
    if th.is_alive():
        log(f"Waiting for the pictures made beside the narration ({st['done']} done so far; at most {max_s // 60} min)")
        th.join(timeout=max_s)
        if th.is_alive():
            st["stop"] = True; th.join(timeout=300)
    _RUN.pop(str(Path(job)), None)
    return st["made"]
