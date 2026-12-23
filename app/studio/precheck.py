"""Rung precheck (owner 2026-12-06): "if flow profile is off, we should turn it on first ... all rungs should be prechecked
before pipeline starts. That should be part of the PLAN ... Silent failures are the biggest time sinks. I would rather you
fail and stop and try to fix that and resume."

Before a job's first stage runs, every rung that is ON in the settings is checked:
  sign-ins   Flow (the Flow batch), Grok, Meta, Copilot: the route's own profile is opened off-screen and read
             (routelib.check_signin) - signed in, or not;
  switches   a rung that switched itself off for good (flow_batch_off.json) is named, with why;
  keys       stock (Pexels / Pixabay) and the script model's key;
  disk       free space on the jobs drive and on C:.
The result is the job's build/precheck.json and a "== precheck ==" block in its log (the plan's rung table: ready / off /
FAILED). A failed check is retried once; a sign-in still missing then opens that site's login window on screen
(scripts/media-login.ps1) and the job PAUSES with the exact fix - it never starts and then quietly skips a whole rung.
Press Continue after fixing: the precheck runs again.

CHANGED owner 2026-12-07 ("there is no justification waiting for 4 hours on grok login ... log it for postmortem after the run
and investigate, but move on to the next rung, all the way to cards"): a failed RUNG (sign-in, switched-off batch, stock keys)
no longer pauses the job and opens no window. The rung is switched off for this job only (SKIP flags), logged as
"precheck <rung>: FAILED - <why>; skipped, next rung" for postmortem.py, and the ladder walks on. Only FATAL rows still pause:
the script model's key and disk space (the job cannot run at all without them).

Settings: precheck_on (true), precheck_fresh_min (30: a passed sign-in is trusted for this long), precheck_min_free_gb (20).
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import config

FATAL = ("script_model", "disk")   # rows that still pause the job: nothing can run without them
SKIP = {   # a failed rung -> the settings switched off for this job only
    "flow_batch": {"flow_batch_on": False},
    "grok": {"grok_rung_on": False, "grok_video_on": False},
    "meta": {"meta_video_on": False, "meta_chain_on": False},
    "meta_chain": {"meta_chain_on": False},
}

_SEEN = {}   # site -> (time, state, evidence): a sign-in that passed is not re-opened for every job


def _signin(cfg, site, fresh_s):
    hit = _SEEN.get(site)
    if hit and hit[1] == "signed_in" and time.time() - hit[0] < fresh_s:
        return hit[1], hit[2] + " (checked earlier)"
    from . import mediaroutes
    env = dict(os.environ, VS_MEDIA_DATA=str(mediaroutes.data_dir(cfg)), PYTHONIOENCODING="utf-8")
    try:
        p = subprocess.run([sys.executable, "-m", "studio.routelib.check_signin", site], cwd=str(config.ROOT / "app"), env=env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=150)
        line = [l for l in p.stdout.splitlines() if l.startswith("{")][-1:]
        r = json.loads(line[0]) if line else {"state": "error", "evidence": (p.stderr or p.stdout)[-200:]}
    except Exception as e:
        r = {"state": "error", "evidence": f"{type(e).__name__}: {str(e)[:160]}"}
    _SEEN[site] = (time.time(), r["state"], r.get("evidence", ""))
    return r["state"], r.get("evidence", "")


def open_login(cfg, site, log):
    """The owner signs in; Video Studio only opens the window (never types a password)."""
    from . import mediaroutes
    ps1 = config.ROOT / "scripts" / "media-login.ps1"
    try:
        subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1), site,
                          "-Data", str(mediaroutes.data_dir(cfg))], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        log(f"  precheck: opened the {site} sign-in window on screen")
    except Exception as e:
        log(f"  precheck: could not open the {site} sign-in window ({str(e)[:120]})")


def _sites(cfg):
    """(rung, site, why it is needed) for every sign-in rung that is ON."""
    out = []
    if cfg.get("flow_batch_on", True): out.append(("flow_batch", "flow", "the Flow batch (one Agent message per video)"))
    if cfg.get("grok_rung_on", True) or cfg.get("grok_video_on", True): out.append(("grok", "grok", "Grok clips and stills"))
    if cfg.get("meta_video_on", True) or cfg.get("meta_chain_on", True): out.append(("meta", "meta", "Meta clips"))
    if cfg.get("meta_chain_on", True): out.append(("meta_chain", "copilot", "Copilot describes snapshots for the Meta chain"))
    return out


def checks(cfg, log, retry=True):
    """-> [{"rung", "state": ready|off|failed, "why", "fix"}]."""
    rows = []
    fresh = float(cfg.get("precheck_fresh_min", 30)) * 60
    try:
        from . import flow_batch
        if cfg.get("flow_batch_on", True) and flow_batch._off_file(cfg).exists():
            why = json.loads(flow_batch._off_file(cfg).read_text(encoding="utf-8")).get("why", "")
            rows.append({"rung": "flow_batch", "state": "failed", "why": f"switched itself off earlier: {why[:160]}",
                         "fix": f"check Flow in its window, then delete {flow_batch._off_file(cfg)}"})
    except Exception:
        pass
    done = {r["rung"] for r in rows}
    for rung, site, what in _sites(cfg):
        if rung in done: continue
        state, ev = _signin(cfg, site, fresh)
        if state != "signed_in" and retry:   # one retry: a slow page or a profile left locked by a closed window
            time.sleep(3); _SEEN.pop(site, None); state, ev = _signin(cfg, site, fresh)
        ok = state == "signed_in"
        rows.append({"rung": rung, "site": site, "state": "ready" if ok else "failed",
                     "why": f"{what}: {state} ({ev[:160]})",
                     "fix": "" if ok else f"sign in to {site} in the window that opened, close it, then press Continue"})
    from . import footage
    k = footage._keys()
    have = [n for n in ("PEXELS_API_KEY", "PIXABAY_API_KEY") if k.get(n)]
    rows.append({"rung": "stock", "state": "ready" if have else "failed", "why": f"keys: {', '.join(have) or 'none'}",
                 "fix": "" if have else f"add PEXELS_API_KEY / PIXABAY_API_KEY to {config.ROOT / '.env'}"})
    prov = str(cfg.get("script_provider") or "deepseek")
    kname = {"deepseek": "deepseek_api_key", "anthropic": "anthropic_api_key", "zai": "zai_api_key"}.get(prov)
    if kname:
        ok = bool(cfg.get(kname))
        rows.append({"rung": "script_model", "state": "ready" if ok else "failed", "why": f"{prov} key {'set' if ok else 'missing'}",
                     "fix": "" if ok else f"set {kname} in Settings"})
    need = float(cfg.get("precheck_min_free_gb", 20))
    for label, where in (("jobs drive", cfg.get("jobs_dir") or "F:\\"), ("C:", "C:\\")):
        try:
            free = shutil.disk_usage(Path(where).anchor or where).free / 1e9
        except OSError:
            continue
        floor = need if label == "jobs drive" else 5.0
        rows.append({"rung": f"disk {label}", "state": "ready" if free >= floor else "failed", "why": f"{free:.0f} GB free",
                     "fix": "" if free >= floor else f"free space on {label} (needs {floor:.0f} GB)"})
    return rows


def fatal(r):
    return any(str(r.get("rung", "")).startswith(f) for f in FATAL)


def skips(bad):
    """Failed rows -> {setting: False} switching those rungs off for this job (the ladder walks on to the next rung)."""
    out = {}
    for r in bad:
        out.update(SKIP.get(r.get("rung"), {}))
    return out


def recent(job_dir, max_age_s, log=print):
    """W-010: the job's own precheck from its last run when it is younger than max_age_s -> its [failed rows], else None.
    A job resumed after a context switch (preempted, blocked, crash retry) then skips minutes of sign-in probes."""
    p = Path(job_dir) / "build" / "precheck.json"
    try:
        age = time.time() - p.stat().st_mtime
        if age > max_age_s: return None
        rows = json.loads(p.read_text(encoding="utf-8")).get("rows") or []
    except (OSError, ValueError):
        return None
    bad = [r for r in rows if r.get("state") == "failed"]
    log(f"== precheck == reused from {age / 60:.0f} min ago (this job's last run): {len(rows) - len(bad)} of {len(rows)} ready")
    return bad


def run(cfg, job_dir, log):
    """Check, write build/precheck.json, log the table. -> [failed rows] (empty = go). Only fatal() rows stop the job;
    the rest are skipped with skips() (owner 2026-12-07: never wait on a sign-in)."""
    if not cfg.get("precheck_on", True): return []
    log("== precheck ==")
    t0 = time.time()
    rows = checks(cfg, log)
    bad = [r for r in rows if r["state"] == "failed"]
    for r in rows:
        if r["state"] != "failed":
            log(f"  precheck {r['rung']}: {r['state']} - {r['why']}")
        elif fatal(r):
            log(f"  precheck {r['rung']}: FAILED - {r['why']}; the job cannot run without it")
        else:   # postmortem.PAT_PRE reads this line
            log(f"  precheck {r['rung']}: FAILED - {r['why']}; skipped, next rung")
    try:
        b = Path(job_dir) / "build"; b.mkdir(parents=True, exist_ok=True)
        (b / "precheck.json").write_text(json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "rows": rows,
                                                     "skipped": skips([r for r in bad if not fatal(r)])}, indent=1),
                                         encoding="utf-8")
    except OSError:
        pass
    stop = [r for r in bad if fatal(r)]
    log(f"  precheck: {len(rows) - len(bad)} of {len(rows)} ready in {time.time() - t0:.0f}s"
        + (f"; {len(bad) - len(stop)} rung(s) skipped for this job (logged for postmortem)" if len(bad) > len(stop) else "")
        + (f"; {len(stop)} FATAL - the job waits for you" if stop else ""))
    return bad
