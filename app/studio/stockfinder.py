"""Stock Finder (owner 2026-12-30): a local black-box CLI that finds and downloads licensed open media (archive.org, Wikimedia,
Openverse, Flickr, YouTube CC leads). It is a stock rung for EMPTY beats: tried right after stock, before any made picture.

Contract (F:\\scripts\\stockfinder-contract.md): an argument array, up to 300 s a call, no aggressive loops, no retry of quota
failures; stdout is one JSON object; only assets[].path are files (review_only entries are leads, never used); every asset is
qc=unreviewed, so the caller judges a frame before using it and keeps the licence and attribution with the video.

One ledger per job (build/stockfinder.json): one call per beat, a per-job call cap, and an off switch after an error or quota
answer, so a job never waits on it twice for nothing."""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

_LOCK = threading.Lock()
OFF_STATUSES = ("error",)


def _ledger_file(job):
    return Path(job) / "build" / "stockfinder.json"


def load(job):
    try:
        st = json.loads(_ledger_file(job).read_text(encoding="utf-8"))
    except Exception:
        st = {}
    st.setdefault("calls", {}); st.setdefault("off", "")
    return st


def _save(job, st):
    f = _ledger_file(job); f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(st, indent=1, ensure_ascii=False), encoding="utf-8")


def _run(cfg, prompt, dest, timeout):
    """The CLI, as an argument array. -> (exit code, stdout, stderr)."""
    pyz = str(cfg.get("stockfinder_path") or r"F:\scripts\stockfinder.pyz")
    args = [sys.executable, "-I", pyz, "--prompt", prompt, "--download-path", str(dest), "--limit",
            str(int(cfg.get("stockfinder_limit", 1))), "--mode", str(cfg.get("stockfinder_mode") or "video")]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                       creationflags=flags)
    return r.returncode, r.stdout, r.stderr


def _text(x):
    """A subject may be a record ({'name': 'container ship', 'kind': 'ship', ...}): its name, never its repr (12-31 bug:
    every beat searched "{'name': 'container ship', ...}")."""
    if isinstance(x, dict): x = x.get("name") or x.get("subject") or x.get("query") or ""
    if isinstance(x, (list, tuple)): x = next((i for i in x if isinstance(i, str) and i.strip()), "")
    return " ".join(str(x or "").split())


def koda_phrase(job, kind, bid):
    """The exact search phrase Koda was asked for on this beat, or "" (no stock request for it)."""
    try:
        from . import stock_exchange
        job = Path(job); reqs = stock_exchange._read(job).get("requests") or {}
        rid = stock_exchange._rid(job, kind, bid)
        for k in (rid, rid + "_kind"):
            e = reqs.get(k) or {}
            if e.get("query") and not e.get("generate"): return _text(e["query"])
    except Exception:
        pass
    return ""


def phrase_for(job, kind, bid, subject, shot, vo, queries=()):
    """owner 2026-12-31: Stock Finder searches the SAME phrase Koda was asked for, in quotes - never a shortened one.
    No Koda request for the beat: the phrase her request would have carried (stock_exchange.compact of the same inputs)."""
    from . import stock_exchange
    q = koda_phrase(job, kind, bid)
    if not q:
        first = next((_text(x) for x in [subject, *(queries or [])] if _text(x)), "")
        q = stock_exchange.compact(first or _text(shot)) or stock_exchange.compact(_text(vo))
    return quoted(q)


def quoted(q):
    q = _text(q).strip('"\' ')
    return f'"{q}"' if q else ""


def prompt_of(subject, shot, vo):
    """A concise descriptive subject (the contract: 1-250 characters)."""
    p = _text(subject) or _text(shot) or _text(vo)
    return p[:120].rstrip(" ,.;:")


def credit(asset):
    """'Creator · archive.org · Public Domain Mark' - shown on screen while the clip plays."""
    from urllib.parse import urlparse
    host = (urlparse(str(asset.get("source_url") or "")).hostname or "").replace("www.", "")
    bits = [str(asset.get("creator") or "").strip(), host, str(asset.get("license_label") or asset.get("license") or "").strip()]
    return " · ".join(b for b in bits if b)[:120]


def _off(job, bid, rec, why):
    """owner 12-31: the script failed - off for the rest of this job, one line in rung_postmortem.jsonl for downtime."""
    with _LOCK:
        st = load(job); st["calls"][bid] = rec; st["off"] = why; _save(job, st)
    try:
        from . import rung_guard
        rung_guard._postmortem(str(job), "stockfinder", why)
    except Exception:
        pass


def failure_kind(status, leads=0, candidates=0):
    """DOTRECOVERY 01-01: blocked (leads found, none may be downloaded) / no match (nothing fits) / download failed."""
    st = str(status or "")
    if st == "download_failed": return "download failed"
    if st == "review_required" or (leads and st not in ("no_verified_match", "not_found")): return "blocked"
    return "no match"


def failure_text(status, leads=0, candidates=0):
    k = failure_kind(status, leads, candidates)
    if k == "blocked":
        return f"Stock Finder blocked: {leads} lead(s) found, none with an authorized direct download ({status})"
    if k == "download failed":
        return f"Stock Finder download failed: {candidates or 0} candidate(s), the download did not complete ({status})"
    return f"Stock Finder found no downloadable clip: no match ({status}; {leads} lead(s) left for review)"


def find(cfg, job, bid, prompt, dest, log, run=None):
    """-> (path, asset) for this beat's downloaded clip, or (None, why). Never raises."""
    if not cfg.get("stockfinder_on", True): return None, "Stock Finder is off (stockfinder_on)"
    if os.environ.get("PYTEST_CURRENT_TEST") and run is None and not cfg.get("stockfinder_allow_in_tests"):
        return None, "Stock Finder is not called from tests"
    prompt = " ".join(str(prompt or "").split())[:250]
    if not prompt: return None, "no subject to search for"
    with _LOCK:
        st = load(job)
        if st["off"]: return None, f"Stock Finder is off for this job ({st['off'][:100]})"
        prev = st["calls"].get(bid)
        if prev:   # one call per beat: a resume or a second walk reuses the answer
            p = prev.get("path")
            if p and Path(p).is_file(): return Path(p), prev.get("asset") or {}
            return None, f"Stock Finder already searched this beat ({prev.get('status')})"
        # owner 2027-01-01 (job 20261231_213933: b0 and b1 asked the same phrase; the repeat miss switched the rung off before
        # the Koda beats were searched): a phrase another beat already searched and missed is not searched again, and the
        # answer starts "no fit" so the guard counts it neither way
        for ob, r in st["calls"].items():
            if r.get("prompt") == prompt and r.get("status") not in ("running", None) and not r.get("path"):
                return None, f"no fit: Stock Finder already searched this phrase for {ob} ({r.get('status')}); not asked again"
        cap = int(cfg.get("stockfinder_max_calls", 8))
        if len(st["calls"]) >= cap: return None, f"Stock Finder used its {cap} searches for this job"
        st["calls"][bid] = {"prompt": prompt, "status": "running", "t": time.strftime("%H:%M:%S")}
        _save(job, st)
    dest = Path(dest); dest.mkdir(parents=True, exist_ok=True)
    t0 = time.time(); rec = {"prompt": prompt}
    try:
        runner = run or (lambda p, d, t: _run(cfg, p, d, t))
        code, out, err = runner(prompt, dest, float(cfg.get("stockfinder_timeout_s", 300)))
        res = json.loads(out) if out and out.strip().startswith("{") else {}
        status = str(res.get("status") or ("error" if code else "no answer"))
        rec.update(status=status, secs=round(time.time() - t0, 1), candidates=res.get("candidate_count"),
                   manifest=res.get("manifest"), leads=len(res.get("review_only") or []))
        assets = [a for a in res.get("assets") or [] if a.get("path") and Path(a["path"]).is_file()
                  and str(a.get("media_type") or "video") == "video"]
        if code == 2 or status in OFF_STATUSES or "quota" in (str(res.get("error") or "") + (err or "")).lower():
            why = str(res.get("error") or res.get("message") or (err or "").strip()[-160:] or status)
            rec["why"] = why[:200]
            _off(job, bid, rec, f"{status}: {why[:120]}")
            log(f"  Stock Finder: {status} ({why[:120]}) - off for the rest of this job, no retry; marked for the postmortem")
            return None, f"Stock Finder {status}: {why[:100]}"
        if not assets:
            with _LOCK:
                st = load(job); st["calls"][bid] = rec; _save(job, st)
            return None, failure_text(status, rec["leads"], res.get("candidate_count"))
        a = assets[0]
        rec.update(path=a["path"], asset={k: a.get(k) for k in ("path", "title", "source_url", "creator", "license", "license_label",
                                                                 "license_status", "duration_seconds", "width", "height", "modifications")})
        with _LOCK:
            st = load(job); st["calls"][bid] = rec; _save(job, st)
        return Path(a["path"]), rec["asset"]
    except subprocess.TimeoutExpired:
        rec.update(status="timeout", secs=round(time.time() - t0, 1))
        _off(job, bid, rec, "timed out")
        log("  Stock Finder: timed out - off for the rest of this job; marked for the postmortem")
        return None, "Stock Finder timed out"
    except Exception as e:
        rec.update(status="error", why=str(e)[:200])
        _off(job, bid, rec, f"script failed: {str(e)[:120]}")   # owner 12-31: a failed script is not used again this job
        log(f"  Stock Finder: script failed ({str(e)[:100]}) - off for the rest of this job; marked for the postmortem")
        return None, f"Stock Finder failed ({str(e)[:100]})"


def report(job, log):
    st = load(job)
    if not st["calls"]: return
    got = sum(1 for r in st["calls"].values() if r.get("path"))
    used = len(st.get("used") or [])
    log(f"Stock Finder: {len(st['calls'])} beat(s) searched, {got} clip(s) downloaded, {used} used"
        + (f"; off: {st['off'][:80]}" if st["off"] else ""))


def note_used(job, bid):
    with _LOCK:
        st = load(job); u = set(st.get("used") or []); u.add(bid); st["used"] = sorted(u); _save(job, st)
