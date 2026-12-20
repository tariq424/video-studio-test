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


LICENCE = {"pexels": "Pexels License", "pixabay": "Pixabay Content License", "coverr": "Coverr License", "mixkit": "Mixkit License"}


def _lic(src, given=""):
    if given: return str(given)
    s = str(src or "").lower().split(":")[-1]
    return LICENCE.get(s, "licence not recorded")


def _visuals(job, short):
    """-> {beat/visual id: its plan entry} (the Short's own plan for a Short)."""
    out = {}
    plan = _json(job / ("short" if short else "") / "plan.json") if short else _json(job / "plan.json")
    for sec in (plan or {}).get("sections") or []:
        if sec.get("id"): out.setdefault(sec["id"], sec)
        for v in sec.get("visuals") or []:
            if v.get("id"): out[v["id"]] = v
    return out


def footage(job, bid, short=False):
    """Tariq 2026-12-20: real footage is not exempt - the exact stock search query (and Koda's ask) that found the clip, plus
    provider / clip id / page / licence, from what the job recorded. Never a reconstructed query: when none was recorded it
    says so. -> (text, by) or ("", "")."""
    job = Path(job); clips, asks = [], []
    if short:
        clips += [c for c in ((_json(job / "short" / "stock" / "pick.json") or {}).get(bid) or []) if isinstance(c, dict)]
    else:
        tr = (_json(job / "build" / "provenance_trace.json") or {}).get(bid)
        if isinstance(tr, dict) and not str(tr.get("provider", "")).startswith("koda"):
            if tr.get("id") or tr.get("page") or tr.get("query"):
                clips.append({"src": tr.get("provider"), "id": tr.get("id"), "page": tr.get("page"), "license": tr.get("licence"),
                              "query": tr.get("query")})
    reqs = ((_json(job / "build" / "stock_exchange.json") or {}).get("requests") or {})
    for r in (reqs.values() if isinstance(reqs, dict) else reqs):
        if isinstance(r, dict) and r.get("beat") == bid and ((str(r.get("kind")) == "short") == bool(short)):
            asks.append(r)
    if not clips and not asks: return "", ""
    lines, seen = [], []
    for c in clips:
        q = str(c.get("query") or "").strip()
        if q and q not in seen: seen.append(q); lines.append(f"[stock search] {q}")
    for r in asks:
        q = str(r.get("query") or "").strip()
        lines.append(f"[stock search · asked of Koda] {q}" if q else "[stock · asked of Koda] no query recorded")
    if clips and not seen: lines.insert(0, "[stock] no search query was recorded for this beat")
    for c in clips:
        lines.append(f"  {c.get('src') or 'stock'} {c.get('id') or ''} · {c.get('page') or 'no page recorded'} · "
                     f"{_lic(c.get('src'), c.get('license') or c.get('licence'))}" + (f"  (query: {c['query']})" if c.get("query") and len(seen) > 1 else ""))
    if asks and not short:
        tr = (_json(job / "build" / "provenance_trace.json") or {}).get(bid) or {}
        if str(tr.get("provider", "")).startswith("koda"):
            lines.append(f"  {tr.get('provider')} · {tr.get('page') or 'no page recorded'} · {_lic(tr.get('provider'), tr.get('licence'))}")
    provs = sorted({str(c.get("src") or "stock") for c in clips} | ({"Koda"} if asks else set()))
    return "\n".join(lines), "stock search (" + ", ".join(provs) + ")"


def _source_moment(v):
    sv = (v or {}).get("source_visual") or {}
    if not isinstance(sv, dict) or not sv: return ""
    a, b = sv.get("start"), sv.get("end") or (float(sv.get("start") or 0) + float(sv.get("secs") or sv.get("dur") or 0))
    try: return f"[source moment] {float(a):.1f}s–{float(b):.1f}s of the source video" + (f": {sv.get('why') or sv.get('text')}" if (sv.get("why") or sv.get("text")) else "")
    except (TypeError, ValueError): return "[source moment] " + json.dumps(sv, ensure_ascii=False)[:300]


def lookup(job, kind="long"):
    """-> {beat/visual id: {"prompt": text, "by": where it came from}}"""
    job = Path(job); short = kind == "short"; out = {}
    def put(bid, prompt, by):
        if bid and prompt and bid not in out: out[bid] = {"prompt": str(prompt).strip()[:1500], "by": by}
    prov = _json(job / ("short" if short else "build") / "provenance.json") or {}
    # 1. the asset that fired: its own .prompt.txt (imagegen, flow), then the AI image service's record of that beat
    ig = sorted((job / "imagegen").glob("*.prompt.txt"), key=lambda p: p.stat().st_mtime, reverse=True) if (job / "imagegen").is_dir() else []
    vis = _visuals(job, short)
    for bid, rec in prov.items():
        rec = rec or {}
        rung = str(rec.get("rung") or "")
        if FOOTAGE.search(rung):   # Tariq 2026-12-20: footage prints what found it (stock query / source moment), never blank
            if rung.lower().startswith(("source", "snapshot")):
                t = _source_moment(vis.get(bid))
                if t: out[bid] = {"prompt": t, "by": f"source ({rung})"}; continue
            t, by = footage(job, bid, short)
            if t:
                if rec.get("made_with"): t += "\nmade with: " + str(rec["made_with"]).strip()[:600]
                out[bid] = {"prompt": t, "by": by}; continue
        if (vis.get(bid) or {}).get("type") == "chart" and (vis.get(bid) or {}).get("chart"):
            out[bid] = {"prompt": "[chart spec] " + json.dumps(vis[bid]["chart"], ensure_ascii=False)[:1500], "by": "chart"}; continue
        if rec.get("made_with"):   # owner 2026-12-11: the exact text the engine was sent, recorded when the rung fired
            out[bid] = {"prompt": str(rec["made_with"]).strip()[:3000], "by": f"made with ({rec.get('rung') or 'picture'})"}; continue
        if FOOTAGE.search(rung):   # real footage with nothing recorded about how it was found: say so, never blank
            out[bid] = {"prompt": f"[{rung}] no search query or prompt was recorded for this beat", "by": rung}; continue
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
    # 3. long beats locked by the conveyor without a provenance.json record: their stock query from the trace
    if not short:
        for bid in (_json(job / "build" / "provenance_trace.json") or {}):
            if bid not in out:
                t, by = footage(job, bid, False)
                if t: out[bid] = {"prompt": t, "by": by}
    for bid, v in vis.items():
        if v.get("type") == "chart" and v.get("chart"): put(bid, "[chart spec] " + json.dumps(v["chart"], ensure_ascii=False)[:1500], "chart (planned)")
        put(bid, v.get("template_prompt") or v.get("prompt") or v.get("still_prompt"), "planned shot")
    return out
