"""owner 2026-12-10: "for each clip i want you to show what was the prompt that generated the image" - the prompt behind each
beat's picture, for the scrubber overlay. Looked up where each rung keeps it; the planned shot prompt is the fallback."""
import json, re
from pathlib import Path


FOOTAGE = re.compile(r"^(source|snapshot|stock|archive|stock_exchange|open_fill|dvids|own|user|insert|web_stock|photo)", re.I)


def _json(p):
    try: return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError): return None


def _txt(p):
    try: return Path(p).read_text(encoding="utf-8").strip()
    except OSError: return ""


def _mentions(name, bid):
    return re.search(r"(^|_)" + re.escape(bid) + r"(_|\.|$)", name) is not None


def lookup(job, kind="long"):
    """-> {beat/visual id: {"prompt": text, "by": where it came from}}"""
    job = Path(job); short = kind == "short"; out = {}
    def put(bid, prompt, by):
        if bid and prompt and bid not in out: out[bid] = {"prompt": str(prompt).strip()[:1500], "by": by}
    prov = _json(job / ("short" if short else "build") / "provenance.json") or {}
    # 1. the asset that fired: its own .prompt.txt (imagegen, flow), then the AI image service's record of that beat
    ig = sorted((job / "imagegen").glob("*.prompt.txt"), key=lambda p: p.stat().st_mtime, reverse=True) if (job / "imagegen").is_dir() else []
    for bid, rec in prov.items():
        rec = rec or {}
        if rec.get("made_with"):   # owner 2026-12-11: the exact text the engine was sent, recorded when the rung fired
            out[bid] = {"prompt": str(rec["made_with"]).strip()[:3000], "by": f"made with ({rec.get('rung') or 'picture'})"}; continue
        if FOOTAGE.search(str(rec.get("rung") or "")):   # real footage: no prompt made it
            out[bid] = {"prompt": "", "by": str(rec.get("rung"))}; continue
        for a in rec.get("assets") or []:
            t = _txt((job / a).with_suffix(".prompt.txt"))
            if t: put(bid, t, rec.get("rung") or "picture"); break
        if bid not in out and rec.get("rung") in ("ai_image", "imagegen", "cloudflare", "gemini", "chatgpt", "meta_chain"):
            hit = next((p for p in ig if _mentions(p.name.split(".")[0], bid)), None)
            if hit: put(bid, _txt(hit), "AI image")
        if bid not in out and rec.get("rung") in ("grok",):
            g = (_json(job / "build" / ("grok_plan_short.json" if short else "grok_plan.json")) or {}).get(bid) or {}
            put(bid, g.get("prompt"), "Grok")
        if bid not in out and rec.get("rung") in ("flow_batch", "flow"):
            for sub in (("flow_batch_short",) if short else ("flow_batch", "flow_batch_short")):
                for x in (_json(job / "build" / sub / "batch.json") or {}).get("beats") or []:
                    if x.get("id") == bid: put(bid, x.get("prompt"), "Google Flow")
    # 2. any beat without a fired record: Flow batch, Grok plan, then the plan's own shot prompt
    for sub in (("flow_batch_short",) if short else ("flow_batch",)):
        for x in (_json(job / "build" / sub / "batch.json") or {}).get("beats") or []:
            put(x.get("id"), x.get("prompt"), "Google Flow (planned)")
    for bid, g in (_json(job / "build" / ("grok_plan_short.json" if short else "grok_plan.json")) or {}).items():
        put(bid, (g or {}).get("prompt"), "Grok (planned)")
    plan = _json(job / "plan.json") or {}
    for sec in plan.get("sections") or []:
        for v in sec.get("visuals") or []:
            put(v.get("id"), v.get("template_prompt") or v.get("prompt") or v.get("still_prompt"), "planned shot")
        put(sec.get("id"), sec.get("template_prompt") or sec.get("still_prompt"), "planned shot")
    return out
