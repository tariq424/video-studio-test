"""Job waterfall (Dot's spec B, 2026-12-30): where a job's wall time went, from its log.txt (+ build/timing.jsonl).

Read-only. Two lanes, because the Short's chain runs beside the explainer's (PAR_SHORT): a stage's span ends at the next stage
marker IN ITS OWN LANE, so parallel work is never double counted as critical path. Rung tries are split into fired, hand-off
(a maker landed a still for animated_still: productive, not a failure), timeout and failed. Self-reported sinks are parsed
from the lines the pipeline already writes (bundle, pre-draw, narration, model-call stalls, QC repair, Flow batch)."""
import json
import re
from collections import defaultdict
from pathlib import Path

TS = re.compile(r"^\[(\d\d):(\d\d):(\d\d)\] ?(.*)$")
STAGE = re.compile(r"^== (.+?) ==\s*$")
SHORT_STAGES = {"short_script", "short_stock", "short_voice", "short_fallback", "short_review", "short_premake", "short_render"}
RUNG = re.compile(r"^\s+(?P<beat>[sb]\d+(?:_\d+)?): (?P<rung>[a-z_]+): (?P<res>fired|failed) \((?P<s>\d+)s\)(?::\s*(?P<why>.*))?$")
HANDOFF = re.compile(r"landed a still|takes it$|takes it\b")


def _lines(job):
    out, prev, day = [], None, 0
    for ln in Path(job, "log.txt").read_text(encoding="utf-8", errors="replace").splitlines():
        m = TS.match(ln)
        if not m: continue
        t = int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) + day
        if prev is not None and t < prev - 3600: day += 86400; t += 86400
        prev = t; out.append((t, m[4]))
    return out


def analyse(job):
    job = Path(job); pts = _lines(job)
    if not pts: return {"job": job.name, "wall_s": 0, "lanes": {}, "rungs": {}, "sinks": []}
    t0, t_end = pts[0][0], pts[-1][0]
    lanes = {"main": [], "short": []}; cur = {}; marks = []
    try: short_job = json.loads((job / "state.json").read_text(encoding="utf-8")).get("mode") == "short"
    except (OSError, ValueError): short_job = False
    for t, s in pts:
        m = STAGE.match(s.strip())
        post = s.startswith("Post-assembly ") and " - started" in s
        if not (m or post) or (m and "preflight" in m[1]): continue   # "asset preflight" is a banner inside a stage
        name = m[1] if m else "post:" + s[len("Post-assembly "):].split(" - started")[0].split(": ", 1)[-1]
        lane = "short" if name in SHORT_STAGES else "main"
        if short_job and lane == "short" and "main" in cur and not cur["main"][0].startswith("post:"):
            # a Short-only job: the main lane is only waiting while the Short's chain runs
            lanes["main"].append({"stage": cur["main"][0], "start_s": cur["main"][1] - t0, "secs": t - cur["main"][1]}); del cur["main"]
        if lane in cur: lanes[lane].append({"stage": cur[lane][0], "start_s": cur[lane][1] - t0, "secs": t - cur[lane][1]})
        cur[lane] = (name, t); marks.append((t, lane))
    for lane, (name, ts) in cur.items():
        # the main lane runs to the end; the short lane's last stage ends at the main lane's next marker after it
        end = t_end if lane == "main" else next((t for t, ln in marks if ln == "main" and t > ts), t_end)
        lanes[lane].append({"stage": name, "start_s": ts - t0, "secs": end - ts})
    tot = {k: sum(x["secs"] for x in v) for k, v in lanes.items()}

    rungs = defaultdict(lambda: {"fired": [0, 0], "handoff": [0, 0], "timeout": [0, 0], "failed": [0, 0]})
    for _, s in pts:
        m = RUNG.match(s)
        if not m: continue
        why = m["why"] or ""; secs = int(m["s"])
        k = ("fired" if m["res"] == "fired" else "handoff" if HANDOFF.search(why)
             else "timeout" if "timed out" in why else "failed")
        rungs[m["rung"]][k][0] += 1; rungs[m["rung"]][k][1] += secs

    sinks = []
    bundle_t = None
    for i, (t, s) in enumerate(pts):
        if "bundling once for" in s: bundle_t = t
        elif bundle_t is not None and s.strip().startswith("rendering ") and " piece(s)" in s:
            sinks.append({"kind": "remotion_bundle", "secs": t - bundle_t, "at_s": bundle_t - t0}); bundle_t = None
        m = re.search(r"pre-drawn \((\d+)s of cards and drawings; \d+ rendered now in (\d+)s\)", s)
        if m: sinks.append({"kind": "predraw", "secs": int(m[2]), "media_s": int(m[1]), "at_s": t - t0})
        m = re.search(r"read (\d+)s of narration in (\d+)s|rendered (\d+)s of narration in (\d+)s", s)
        if m: sinks.append({"kind": "narration", "secs": int(m[2] or m[4]), "media_s": int(m[1] or m[3]), "at_s": t - t0})
        if "model call failed" in s and i:
            sinks.append({"kind": "model_call_stall", "secs": t - pts[i - 1][0], "at_s": t - t0})
        m = re.search(r"Flow batch: (\d+) of (\d+) picture\(s\) back in (\d+) min", s)
        if m: sinks.append({"kind": "flow_batch", "secs": int(m[3]) * 60, "got": int(m[1]), "asked": int(m[2]), "at_s": t - t0})
        m = re.search(r"Post-assembly (.+?): (DONE|TIMEOUT) in (\d+)s", s)
        if m: sinks.append({"kind": "post:" + m[1], "secs": int(m[3]), "timeout": m[2] == "TIMEOUT", "at_s": t - t0})
        m = re.search(r"FAILED \(watchdog\)", s)
        if m: sinks.append({"kind": "watchdog_fail", "secs": 0, "at_s": t - t0})
    sinks.sort(key=lambda x: -x["secs"])

    from . import timing
    gpu = defaultdict(float)
    for r in timing.read(job):
        if r.get("kind") in ("gpu_wait", "gpu_hold"): gpu[r["kind"]] += float(r.get("secs") or 0)
    return {"job": job.name, "wall_s": t_end - t0, "lanes": lanes, "lane_s": tot,
            "critical_lane": max(tot, key=tot.get) if tot else "main",
            "rungs": {k: {kk: {"n": vv[0], "secs": vv[1]} for kk, vv in v.items()} for k, v in rungs.items()},
            "rung_totals": {k: sum(v[k][1] for v in rungs.values()) for k in ("fired", "handoff", "timeout", "failed")},
            "gpu": dict(gpu), "sinks": sinks, "critical_path": critical_path(lanes, t_end - t0)}


def critical_path(lanes, wall):
    """DOTRECOVERY 01-01: the wall clock split into NON-overlapping pieces - each second goes to the one stage (of any lane)
    that is running then and ends last (the one holding the job open). -> [{lane, stage, secs}], largest first; sums to the
    covered wall time, with the uncovered rest as "(between stages)"."""
    iv = [(float(r["start_s"]), float(r["start_s"]) + float(r["secs"]), lane, r["stage"]) for lane, rows in (lanes or {}).items()
          for r in rows if float(r.get("secs") or 0) > 0]
    cuts = sorted({0.0, float(wall)} | {x for a, b, _, _ in iv for x in (a, b) if 0 <= x <= wall})
    tot = defaultdict(float)
    for a, b in zip(cuts, cuts[1:]):
        m = (a + b) / 2; on = [x for x in iv if x[0] <= m < x[1]]
        k = max(on, key=lambda x: (round(x[1]), x[2] != "main"))[2:] if on else ("-", "(between stages)")   # a tie: the lane doing the work
        tot[k] += b - a
    return [{"lane": k[0], "stage": k[1], "secs": round(v, 1)} for k, v in sorted(tot.items(), key=lambda kv: -kv[1])]


def text(a, top=10):
    out = [f"{a['job']}: {a['wall_s'] / 60:.1f} min wall; critical lane {a.get('critical_lane')}"]
    for lane, rows in a["lanes"].items():
        if not rows: continue
        out.append(f"  lane {lane} ({a['lane_s'][lane] / 60:.1f} min):")
        out += [f"    {r['start_s'] / 60:6.1f}  {r['stage']:<36} {r['secs'] / 60:6.1f} min" for r in rows if r["secs"] >= 30]
    rt = a.get("rung_totals") or {}
    if rt: out.append("  rung tries: " + ", ".join(f"{k} {v / 60:.1f} min" for k, v in rt.items()))
    if a.get("gpu"): out.append("  GPU: " + ", ".join(f"{k} {v / 60:.1f} min" for k, v in a["gpu"].items()))
    if a.get("critical_path"):
        out.append("  critical path (non-overlapping): " + ", ".join(f"{c['lane']}:{c['stage']} {c['secs'] / 60:.1f}"
                                                                   for c in a["critical_path"][:8]) + " min")
    out.append(f"  top {top} sinks:")
    out += [f"    {s['secs']:6.0f}s  {s['kind']}" + (f" ({s['media_s']}s of media)" if "media_s" in s else "") for s in a["sinks"][:top]]
    return "\n".join(out)


def write(job):
    a = analyse(job); p = Path(job) / "output" / "waterfall.json"
    try: p.parent.mkdir(parents=True, exist_ok=True); p.write_text(json.dumps(a, indent=1), encoding="utf-8")
    except OSError: pass
    return a
