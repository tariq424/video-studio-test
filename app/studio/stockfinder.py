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


def prompt_of(subject, shot, vo):
    """A concise descriptive subject (the contract: 1-250 characters)."""
    p = " ".join(str(subject or "").split()) or " ".join(str(shot or "").split()) or " ".join(str(vo or "").split())
    return p[:120].rstrip(" ,.;:")


_STOP = set("a an the of in on at to for from with and or by into over under its their this that these those is are was were "
             "be being been as it his her our your some many more most very".split())


def narrower(prompt, words=2):
    """'harbour cranes loading containers' -> 'harbour cranes' (12-30: a long phrase found 0 candidates, 'cranes' found 36)."""
    w = [x for x in str(prompt or "").split() if x.lower().strip(",.;:") not in _STOP]
    return " ".join(w[:words]) if len(w) > words else ""


def credit(asset):
    """'Creator · archive.org · Public Domain Mark' - shown on screen while the clip plays."""
    from urllib.parse import urlparse
    host = (urlparse(str(asset.get("source_url") or "")).hostname or "").replace("www.", "")
    bits = [str(asset.get("creator") or "").strip(), host, str(asset.get("license_label") or asset.get("license") or "").strip()]
    return " · ".join(b for b in bits if b)[:120]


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
        short = narrower(prompt)
        if code == 0 and not res.get("candidate_count") and not res.get("assets") and short:
            # nothing at all for the long phrase (answers in ~1 s): ONE narrower search, never a loop
            rec["narrowed"] = short
            code, out, err = runner(short, dest, float(cfg.get("stockfinder_timeout_s", 300)))
            res = json.loads(out) if out and out.strip().startswith("{") else {}
        status = str(res.get("status") or ("error" if code else "no answer"))
        rec.update(status=status, secs=round(time.time() - t0, 1), candidates=res.get("candidate_count"),
                   manifest=res.get("manifest"), leads=len(res.get("review_only") or []))
        assets = [a for a in res.get("assets") or [] if a.get("path") and Path(a["path"]).is_file()
                  and str(a.get("media_type") or "video") == "video"]
        if code == 2 or status in OFF_STATUSES or "quota" in (str(res.get("error") or "") + (err or "")).lower():
            why = str(res.get("error") or res.get("message") or (err or "").strip()[-160:] or status)
            rec["why"] = why[:200]
            with _LOCK:
                st = load(job); st["calls"][bid] = rec; st["off"] = f"{status}: {why[:120]}"; _save(job, st)
            log(f"  Stock Finder: {status} ({why[:120]}) - off for the rest of this job, no retry")
            return None, f"Stock Finder {status}: {why[:100]}"
        if not assets:
            with _LOCK:
                st = load(job); st["calls"][bid] = rec; _save(job, st)
            return None, f"Stock Finder found no downloadable clip ({status}; {rec['leads']} lead(s) left for review)"
        a = assets[0]
        rec.update(path=a["path"], asset={k: a.get(k) for k in ("path", "title", "source_url", "creator", "license", "license_label",
                                                                 "license_status", "duration_seconds", "width", "height", "modifications")})
        with _LOCK:
            st = load(job); st["calls"][bid] = rec; _save(job, st)
        return Path(a["path"]), rec["asset"]
    except subprocess.TimeoutExpired:
        rec.update(status="timeout", secs=round(time.time() - t0, 1))
        with _LOCK:
            st = load(job); st["calls"][bid] = rec; st["off"] = "timed out"; _save(job, st)
        log("  Stock Finder: timed out - off for the rest of this job")
        return None, "Stock Finder timed out"
    except Exception as e:
        rec.update(status="error", why=str(e)[:200])
        with _LOCK:
            st = load(job); st["calls"][bid] = rec; _save(job, st)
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
