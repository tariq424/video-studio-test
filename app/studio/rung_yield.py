"""Rung yield accounting (Tariq 2026-12-19, RUNG-YIELD-FIXES): per job, per rung - attempts, landed (yield), seconds spent,
and the reject reasons split into licence / faces / stand-in / subject / provenance / qc_absent / timeout / other.
"n/a" tries (a rung that did not apply to the beat, e.g. no source moment planned or the rung off at planning) are counted
apart and never as failures.

Reads build/conveyor/state.json (each beat's "tries": [{"rung", "ok", "secs", "why"}] and its locked "rung") and writes
build/rung_yield.json. summary_line() is the one-line log summary at the end of the conveyor walk."""
import json
import re
from pathlib import Path

FILE = "rung_yield.json"

# order matters: the first class that matches wins
REASONS = (
    ("n/a", re.compile(r"^n/a\b|no source moment planned|rung off at planning|not primary-source evidence|not planned for", re.I)),
    ("qc_absent", re.compile(r"QC absent|qc_absent|no verdict|QC offline", re.I)),
    ("licence", re.compile(r"licen[cs]e|copyright|watermark|rights|not licence-free|editorial", re.I)),
    ("faces", re.compile(r"\bfaces?\b|real (person|people)|recognis|recogniz|likeness|identifiable", re.I)),
    ("stand-in", re.compile(r"stand-?in|lookalike|look-alike|wrong (person|make|model)|not the (same|real)", re.I)),
    ("provenance", re.compile(r"provenance|unknown source|no source page|no origin", re.I)),
    ("subject", re.compile(r"does not (clearly )?show|off-subject|subject|fit \d/3|contradicts|title|not about", re.I)),
    ("timeout", re.compile(r"timed? ?out|timeout|out of time|took too long|hung|no time left", re.I)),
)


def reason_of(why):
    w = str(why or "")
    for name, rx in REASONS:
        if rx.search(w): return name
    return "other"


def _state(job):
    try: return json.loads((Path(job) / "build" / "conveyor" / "state.json").read_text(encoding="utf-8")) or {}
    except (OSError, ValueError): return {}


def compute(job, state=None):
    """-> {"rungs": {rung: {"attempts", "landed", "na", "secs", "yield", "rejects": {reason: n}}}, "beats", "landed_by"}."""
    state = _state(job) if state is None else state
    rungs, landed_by, beats = {}, {}, 0
    for bid, rec in (state or {}).items():
        if not isinstance(rec, dict) or "rung" not in rec: continue
        beats += 1
        lr = str(rec.get("rung") or "?"); landed_by[lr] = landed_by.get(lr, 0) + 1
        for t in rec.get("tries") or []:
            if not isinstance(t, dict): continue
            r = str(t.get("rung") or "?")
            e = rungs.setdefault(r, {"attempts": 0, "landed": 0, "na": 0, "secs": 0.0, "rejects": {}})
            why = t.get("why") or ""
            if not t.get("ok") and reason_of(why) == "n/a":
                e["na"] += 1; continue
            e["attempts"] += 1
            e["secs"] += float(t.get("secs") or 0)
            if t.get("ok"):
                e["landed"] += 1
            else:
                k = reason_of(why); e["rejects"][k] = e["rejects"].get(k, 0) + 1
    for e in rungs.values():
        e["secs"] = round(e["secs"], 1)
        e["yield"] = round(e["landed"] / e["attempts"], 3) if e["attempts"] else None
        e["secs_per_landed"] = round(e["secs"] / e["landed"], 1) if e["landed"] else None
    return {"beats": beats, "landed_by": landed_by, "rungs": rungs}


def write(job, state=None, log=None):
    """Compute and write build/rung_yield.json; logs the summary line. Never raises. -> the dict (or {})."""
    try:
        out = compute(job, state)
        p = Path(job) / "build" / FILE
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
        if log: log("Rung yield: " + summary_line(out))
        return out
    except Exception as e:
        if log: log(f"Rung yield: not written ({type(e).__name__}: {str(e)[:100]})")
        return {}


def summary_line(out):
    parts = []
    for r, e in sorted((out.get("rungs") or {}).items(), key=lambda kv: -kv[1]["attempts"]):
        if not e["attempts"] and not e["na"]: continue
        y = f"{e['landed']}/{e['attempts']}" + (f" ({e['yield'] * 100:.0f}%)" if e["yield"] is not None else "")
        rej = ", ".join(f"{k} {n}" for k, n in sorted(e["rejects"].items(), key=lambda kv: -kv[1]))
        parts.append(f"{r} {y} {e['secs']:.0f}s" + (f" [rejects: {rej}]" if rej else "") + (f" [n/a {e['na']}]" if e["na"] else ""))
    return "; ".join(parts) or "no tries recorded"


def read(job):
    try: return json.loads((Path(job) / "build" / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError): return compute(job)
