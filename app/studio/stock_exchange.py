"""Stock requests to Muse through the claude-exchange repo (owner 2026-12-10).

A beat that free stock could not fill moves down the ladder as always (nothing waits). Its need is NOTED here (note(), called
from director.provenance with the beat's final rung). When the job finishes, ONE batch file per job is pushed:
  <claude_exchange_dir>/stock_requests/<batch_id>.json   schema "stock-request-batch/1"
Muse (another agent) watches the repo, finds a free licensed clip, and her helper on this PC downloads it to the request's
target_path (the job's assets/ folder) - no video goes through git - then pushes one result per request:
  stock_results/<request_id>.json   schema "stock-result/1"  status delivered / not_found / error
poll() (a server thread, only while Studio is idle) pulls the repo, verifies a delivered file (bytes + sha256 + decodes),
adds it to that beat in the beat editor's workspace and re-splices ONLY that beat (edit.apply), records provenance, and the
edit drops Unlisted as every edit does. not_found / error close the request: the fallback stays in the video.

The repo is PUBLIC: a request carries only the search term, the job / beat ids and the shot's needs - never a channel name,
a person's name or other personal details. Open search: any site; the licence must allow commercial use.
Faces in licensed free stock are fine (people_allowed); a stock person is never presented as the named person (stand-in)."""
import hashlib
import json
import re
import subprocess
import threading
import time
from pathlib import Path

BATCH = "stock-request-batch/1"
RESULT = "stock-result/1"
LEDGER = "stock_exchange.json"     # <job>/build/stock_exchange.json
# owner 2026-12-10: an OPEN search - no list of sites ("If the best result is on Pexels, great. If it's on Archive.org, DVIDS,
# or a random open-source site, that is also fine"): any free / public-domain / Creative Commons clip whose licence allows commercial use
LICENCE = ("any licence that allows commercial use: free stock licence, public domain, CC0 or CC BY (credit given); "
           "report its exact name and version (e.g. 'CC BY-SA 4.0') - a clip whose licence does not allow changes is shown unchanged")
# owner 2026-12-10: "do not demand 1080p ... a lower-res video is always better than a fallback image or a card" -
# any height from MIN_H is taken; smaller than the frame -> Real-ESRGAN (else Lanczos), shown whole over a blurred fill
MIN_H = 240
# a beat whose final picture is already real footage needs nothing
REAL = {"source", "snapshot", "stock", "archive", "user", "own", "supplied", "stock_exchange"}
STYLE = re.compile(r"\b(16:9|9:16|photorealistic|cinematic( lighting)?|shallow depth of field|bokeh|4k|8k|hdr|high detail|"
                   r"no readable text|no people|no text|film grain|soft (gray |grey )?daylight|dramatic lighting)\b", re.I)
_lock = threading.RLock()


def on(cfg):
    return bool((cfg or {}).get("stock_exchange", True))


def repo(cfg):
    return Path((cfg or {}).get("claude_exchange_dir") or "F:/code/claude-exchange")


TAIL = set("a an the with of in on at by to near and or from into onto for its his her their under over behind beside".split())


def _tidy(t):
    return re.sub(r"\s*,(\s*,)+", ",", re.sub(r"\s+", " ", t)).strip(" ,.-")


def compact(text, words=12):
    """A shot prompt -> a short stock search: its first clauses up to `words` words, style words out, never ending on
    "with" / "a" / "the" ... ("A person standing unsteadily by a wall")."""
    t = _tidy(STYLE.sub("", str(text or "")))
    out = []
    for part in re.split(r"[,.;:\n]", t):
        w = part.split()
        if not w: continue
        if out and len(out) + len(w) > words: break
        out += w
        # "... in a dim, cluttered office": a clause ending "a <adjective>" goes on to its noun when that fits
        if len(out) >= 4 and not (len(out) >= 2 and out[-2].lower() in ("a", "an", "the")): break
    if len(out) > words:   # a long clause is cut before its last phrase ("... van with an unseen" -> "... van")
        out = out[:words]
        k = max((i for i, w in enumerate(out) if w.lower() in TAIL and i >= 3), default=None)
        if k is not None: out = out[:k]
    while out and out[-1].lower().strip("'\"") in TAIL: out.pop()
    return " ".join(out)


def _lp(job): return Path(job) / "build" / LEDGER


def _read(job):
    try: return json.loads(_lp(job).read_text(encoding="utf-8"))
    except (OSError, ValueError): return {"requests": {}, "sent": None}


def _write(job, led):
    p = _lp(job); p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp"); tmp.write_text(json.dumps(led, indent=1), encoding="utf-8"); tmp.replace(p)


def _beat_info(job, kind, bid):
    """-> (shot prompt, narration, planned stock queries) of a beat from the job's plan."""
    job = Path(job)
    try:
        if kind == "short":
            plan = json.loads((job / "short" / "plan.json").read_text(encoding="utf-8"))
            for s in plan.get("sections") or []:
                if s.get("id") == bid:
                    return s.get("template_prompt") or s.get("still_prompt") or "", s.get("vo") or "", list(s.get("queries") or [])
        else:
            plan = json.loads((job / "plan.json").read_text(encoding="utf-8"))
            for s in plan.get("sections") or []:
                for v in s.get("visuals") or []:
                    if v.get("id") == bid:
                        return v.get("template_prompt") or v.get("prompt") or "", (v.get("director") or {}).get("vo") or "", []
    except (OSError, ValueError):
        pass
    return "", "", []


def note(job, kind, bid, rung, log=print, cfg=None):
    """A beat finished on `rung`. If that is not real footage, its stock need is kept for the job's one batch. Never raises."""
    try:
        if cfg is None:
            from . import config
            cfg = config.load()
        if not on(cfg) or str(rung or "") in REAL: return False
        shot, vo, queries = _beat_info(job, kind, bid)
        if not (shot or vo): return False
        try:
            from . import atlas_beats
            if atlas_beats.kind(vo): return False   # figures: a chart, not stock
        except Exception:
            pass
        job = Path(job)
        short = kind == "short"
        rid = f"{job.name}_{'short_' if short else ''}{bid}"
        query = compact(queries[0] if queries else shot) or compact(vo)
        try:   # stand-in protection: a person-only query while the line names someone is never asked for
            from . import footage
            if not footage.queries_for_stock([query], vo): return False
        except Exception:
            pass
        entry = {"request_id": rid, "beat": bid, "kind": "short" if short else "explainer", "query": query,
                 "shot": _tidy(STYLE.sub("", shot))[:300],
                 "orient": "portrait" if short else "landscape", "min_secs": 5, "min_height": MIN_H,
                 "prefer_height": 1080, "low_res_ok": True, "licence": LICENCE,
                 "ask": f"Find a free stock video of {query} that allows commercial use.", "people_allowed": True, "fallback_used": str(rung or "none"),
                 "target_path": str(job / "assets" / f"{'short_' if short else ''}{bid}_stock.mp4")}
        with _lock:
            led = _read(job)
            if led.get("sent"):
                return False   # the job's one batch already went: nothing is added after it
            led["requests"][rid] = entry
            _write(job, led)
        log(f"  stock request noted for {bid} ('{query}', fallback {rung}) - sent to Muse with the job's batch")
        return True
    except Exception as e:
        log(f"  stock request for {bid} not noted ({type(e).__name__}: {str(e)[:100]})")
        return False


def _git(rp, *args, timeout=90):
    return subprocess.run(["git", "-C", str(rp), *args], capture_output=True, text=True, timeout=timeout)


def send(cfg, job, log=print):
    """The job's ONE batch request: written to stock_requests/ and pushed. -> the batch file, or None. Never raises."""
    try:
        if not on(cfg): return None
        job = Path(job)
        with _lock:
            led = _read(job)
            if led.get("sent") or not led.get("requests"): return None
            rp = repo(cfg)
            if not (rp / ".git").exists():
                log(f"Stock requests: the exchange repo is not at {rp}; {len(led['requests'])} request(s) kept for later"); return None
            bid = f"{job.name}_{time.strftime('%H%M%S')}"
            batch = {"schema": BATCH, "batch_id": bid, "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "job_id": job.name,
                     "requests": list(led["requests"].values())}
            _git(rp, "pull", "--rebase", "--autostash")
            out = rp / "stock_requests" / f"{bid}.json"; out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(batch, indent=1), encoding="utf-8")
            _git(rp, "add", str(out.relative_to(rp)).replace("\\", "/"))
            c = _git(rp, "commit", "-m", f"stock request batch {bid} ({len(batch['requests'])} beat(s))")
            p = _git(rp, "push")
            if p.returncode != 0:
                _git(rp, "pull", "--rebase", "--autostash"); p = _git(rp, "push")
            led["sent"] = {"batch_id": bid, "at": time.time(), "file": str(out), "pushed": p.returncode == 0}
            _write(job, led)
        log(f"Stock requests: batch {bid} with {len(batch['requests'])} beat(s) to Muse"
            + ("" if p.returncode == 0 else f" - committed, push failed ({(p.stderr or c.stderr)[:120]}); the next pull/push carries it"))
        return out
    except Exception as e:
        log(f"Stock requests: batch not sent ({type(e).__name__}: {str(e)[:120]})")
        return None


def _sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""): h.update(chunk)
    return h.hexdigest()


NONCOMMERCIAL = re.compile(r"\bNC\b|non-?commercial|personal use only|editorial use only", re.I)
# owner 2026-12-10: upscaling is a change to the clip - only where the licence clearly allows changes
MODIFIABLE = re.compile(r"public domain|\bPDM?\b|CC0|cc-?zero|federal government work|pexels|pixabay|mixkit|coverr|"
                        r"\bCC[ -]?BY\b(?![ -]?(?:\d\.\d )?-?(?:NC|ND|SA))|attribution(?! ?- ?(?:noncommercial|noderiv|sharealike))", re.I)
NO_CHANGES = re.compile(r"\bND\b|no ?deriv|\bSA\b|share ?alike", re.I)


def may_modify(licence):
    """True only when the licence clearly allows changing the clip (public domain, CC0, CC BY, the free stock licences)."""
    t = str(licence or "")
    return bool(MODIFIABLE.search(t)) and not NO_CHANGES.search(t) and not NONCOMMERCIAL.search(t)


def verify(entry, res):
    """A delivered result -> (ok, why): the file is at the request's target_path, its bytes and sha256 match, it decodes."""
    p = Path(res.get("target_path") or "")
    if res.get("schema") != RESULT: return False, "not a stock-result/1 file"
    if str(p).lower().replace("/", "\\") != str(entry["target_path"]).lower().replace("/", "\\"):
        return False, f"delivered to {p}, not the requested {entry['target_path']}"
    if not p.is_file(): return False, "the file is not at target_path"
    if NONCOMMERCIAL.search(str(res.get("licence") or "")): return False, f"the licence does not allow commercial use ({res.get('licence')})"
    if res.get("bytes") and p.stat().st_size != int(res["bytes"]): return False, "byte count differs"
    if res.get("sha256") and _sha256(p) != str(res["sha256"]).lower(): return False, "sha256 differs"
    try:
        from . import media
        if not media.ok(p): return False, "the clip does not decode"
    except Exception:
        pass
    return True, "verified"


def _tag(res):
    src = str(res.get("source") or "").strip().title() or "Stock"
    return f"STOCK · {src}"[:40]


def _framed(src, out, W, H, keep):
    """The clip unchanged (never upscaled, never cropped) in a framed window on a plain backdrop. -> out or None."""
    from . import media
    vf = (f"scale='min(iw,{W - 40})':'min(ih,{H - 40})':force_original_aspect_ratio=decrease,"
          f"pad=iw+6:ih+6:3:3:color=0xd8d8d8,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=0x24262c,fps=30,format=yuv420p")
    try:
        media.ff("-i", src, "-t", f"{keep:.2f}", "-vf", vf, "-an", "-c:v", "libx264", "-crf", 16, out, timeout=300)
        return out if Path(out).is_file() and Path(out).stat().st_size > 5000 else None
    except Exception:
        return None


def _fit(cfg, job, k, entry, secs, log, licence=""):
    """A delivered clip smaller than the frame: the beat's stretch of it, Real-ESRGAN (Lanczos when that can't run),
    whole over a blurred fill - never a crop of an archival 4:3 picture. A full-size clip is used as it is.
    owner 2026-12-10: only when the licence allows changes; otherwise the clip is shown as it is, in a framed window."""
    from . import grok_rung, media
    src = Path(entry["target_path"])
    W, H = (1080, 1920) if k == "short" else (1920, 1080)
    w, h, _ = grok_rung._dims(src)
    keep = max(6.0, float(secs or 8) + 2.0)   # never Real-ESRGAN on a whole 8-minute archive clip
    work = Path(job) / "assets" / f"{src.stem}_fit"
    if w and not may_modify(licence):
        work.mkdir(parents=True, exist_ok=True)
        out = _framed(src, work / "framed.mp4", W, H, keep)
        if out:
            log(f"  stock exchange {entry['beat']}: licence '{str(licence)[:60]}' may not allow changes - shown as it is "
                f"({w}x{h}) in a framed window, not upscaled or cropped")
            return out
        raise RuntimeError("could not frame the clip without changing it")
    if not w or (w >= W and h >= H) or (k == "short" and h >= H) or (k != "short" and w >= W):
        return src
    work.mkdir(parents=True, exist_ok=True)
    cut = work / "cut.mp4"
    media.ff("-i", src, "-t", f"{keep:.2f}", "-an", "-c:v", "libx264", "-crf", 16, "-pix_fmt", "yuv420p", cut, timeout=300)
    up = grok_rung.upscale(cfg, cut, work, log, W=W, H=H, job=job) or cut
    out = work / "fit.mp4"
    if grok_rung.fit_frame(up, out, log, W=W, H=H):
        log(f"  stock exchange {entry['beat']}: {w}x{h} clip {'Real-ESRGAN upscaled' if up != cut else 'Lanczos upscaled'}"
            f" to {W}x{H}, whole over a blurred fill (licence allows changes)")
        return out
    return src


def apply_one(cfg, job, entry, res, log=print):
    """Add the delivered clip to its beat and re-splice ONLY that beat. -> True when spliced."""
    from . import edit, review, gpu_lock
    from .pipeline import Job
    job = Path(job); k = "short" if entry["kind"] == "short" else "long"
    before = Job(job).state.get("edit_target")
    Job(job).save(edit_target=k)
    try:
        ek = edit.kind(job)
        if (ek == "short") != (k == "short"): raise RuntimeError(f"this job has no {entry['kind']} to edit")
        ws = edit.workspace(job, ek)
        rv = edit.open_beat(job, entry["beat"], cfg, log)
        src = _fit(cfg, job, k, entry, (((rv or {}).get("beats") or {}).get(entry["beat"]) or {}).get("secs"), log, res.get("licence"))
        with gpu_lock.holder(desc=f"stock-exchange:{job.name}:{entry['beat']}"):
            cid = review.supply(ws, entry["beat"], str(src), _tag(res), cfg, log)
            edit.apply(job, entry["beat"], [cid], "auto", cfg, log)
    finally:
        Job(job).save(edit_target=before or "short")
    try:
        from . import director
        prov = director._read(job / ("short" if k == "short" else "build") / "provenance.json", {})
        role = (prov.get(entry["beat"]) or {}).get("role") or "context"
        director.provenance(job, "short" if k == "short" else "long", entry["beat"], role, "stock_exchange",
                            [str(Path(entry["target_path"]).relative_to(job)).replace("\\", "/")], log)
    except Exception as e:
        log(f"  provenance for {entry['beat']} not written ({str(e)[:80]})")
    return True


def poll(cfg, jobs_dir, log=print, busy=lambda: False):
    """Read Muse's results for every sent request; splice delivered clips (only while nothing else runs). -> beats spliced."""
    if not on(cfg): return 0
    rp = repo(cfg)
    if not (rp / ".git").exists(): return 0
    pending = []
    for lp in Path(jobs_dir).glob(f"*/build/{LEDGER}"):
        job = lp.parent.parent
        led = _read(job)
        if not led.get("sent"): continue
        for rid, e in led["requests"].items():
            if not e.get("closed"): pending.append((job, rid, e))
    if not pending: return 0
    try: _git(rp, "pull", "--rebase", "--autostash", timeout=60)
    except Exception as e: log(f"Stock results: pull failed ({str(e)[:80]})")
    done = 0
    for job, rid, e in pending:
        rf = rp / "stock_results" / f"{rid}.json"
        if not rf.is_file(): continue
        try: res = json.loads(rf.read_text(encoding="utf-8"))
        except (OSError, ValueError): continue
        st = res.get("status")
        close = {"status": st, "at": time.time(), "page_url": res.get("page_url"), "licence": res.get("licence")}
        if st == "delivered":
            if busy(): continue   # never during a job: the next poll does it
            ok, why = verify(e, res)
            if ok:
                try:
                    apply_one(cfg, job, e, res, log); done += 1
                    log(f"Stock results {job.name} {e['beat']}: Muse's clip ({res.get('source')}, {res.get('page_url')}) spliced in")
                    close["spliced"] = True
                except Exception as x:
                    tries = int(e.get("tries") or 0) + 1
                    close.update(spliced=False, error=str(x)[:200])
                    if tries < 3:   # a passing trouble (GPU, a locked file): the next idle poll tries again, 3 times in all
                        with _lock:
                            led = _read(job); led["requests"][rid]["tries"] = tries; _write(job, led)
                        log(f"Stock results {job.name} {e['beat']}: splice failed ({str(x)[:120]}); try {tries} of 3")
                        continue
                    log(f"Stock results {job.name} {e['beat']}: splice failed 3 times ({str(x)[:120]}); the fallback stays")
            else:
                close.update(spliced=False, error=why)
                log(f"Stock results {job.name} {e['beat']}: delivered file rejected ({why}); the fallback stays")
        else:
            log(f"Stock results {job.name} {e['beat']}: {st} - the fallback stays")
        with _lock:
            led = _read(job)
            if rid in led["requests"]:
                led["requests"][rid]["closed"] = close; _write(job, led)
    return done


def watch(studio, cfg_load, jobs_dir_fn, every=60):
    """Server thread: poll every `every` s while Studio is idle (no job running or queued)."""
    def idle():
        try:
            if getattr(studio, "current", None) or studio.q.qsize(): return False
            return not any(s.get("status") in ("running", "queued") for s in studio.list())
        except Exception: return False
    def loop():
        while True:
            try:
                if idle():
                    poll(cfg_load(), jobs_dir_fn(), log=lambda m: print(m, flush=True), busy=lambda: not idle())
            except Exception as e:
                print(f"Stock results watcher: {type(e).__name__}: {str(e)[:120]}", flush=True)
            time.sleep(every)
    threading.Thread(target=loop, daemon=True, name="stock-exchange").start()
