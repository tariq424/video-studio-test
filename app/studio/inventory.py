"""One inventory per job (Grok stock-coordination spec 12-16, item 1): build/asset_inventory.json lists every ready asset -
Flow pictures, Koda's delivered clips and pictures, internal stock candidates - and every judge result, so no rung downloads
or judges the same thing twice. Job 20261216_141425: Flow had 28 of 32 pictures on disk and Koda 51 deliveries, yet the makers
ran on 29 beats and 39 deliveries were never looked at.

Entry: {"id", "beat", "kind" (flow_pic | koda_clip | koda_image | stock_clip), "path", "source", "query", "origin" (real | ai),
"state" (on_disk | delivered | judged | used | rejected), "score", "reason", "label", "at"}.
Judgements: {key: {"ok", "why", "score", "seen", "at"}} - the vision check's cache (one call per candidate per beat line)."""
import hashlib, json, os, threading, time
from pathlib import Path

FILE = "asset_inventory.json"
_lock = threading.RLock()
_mem = {}   # job -> inventory (written through to disk)


def _path(job):
    return Path(job) / "build" / FILE


def load(job):
    k = str(Path(job))
    with _lock:
        if k not in _mem:
            try: _mem[k] = json.loads(_path(job).read_text(encoding="utf-8-sig"))
            except (OSError, ValueError): _mem[k] = {}
            _mem[k].setdefault("assets", {}); _mem[k].setdefault("judged", {})
        return _mem[k]


def _save(job):
    p = _path(job); p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f".{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(load(job), indent=1), encoding="utf-8"); os.replace(tmp, p)


def add(job, beat, kind, path=None, source="", query="", origin="ai", label="", state="on_disk", log=None, **extra):
    """Record an asset (idempotent: the same beat/kind/file is one entry). -> entry id."""
    eid = f"{kind}:{beat}:{Path(str(path)).name if path else extra.get('ref', '')}"
    with _lock:
        inv = load(job); e = inv["assets"].get(eid)
        if e is None:
            inv["assets"][eid] = dict(id=eid, beat=beat, kind=kind, path=str(path) if path else None, source=source, query=query,
                                     origin=origin, label=label, state=state, at=time.time(), **extra)
            _save(job)
            if log: log(f"  inventory: {kind} for {beat} ({source or origin}) is in")
        return eid


def mark(job, eid, state, score=None, reason=""):
    with _lock:
        inv = load(job); e = inv["assets"].get(eid)
        if not e: return
        e.update(state=state, at=time.time(), **({"score": score} if score is not None else {}), **({"reason": reason[:200]} if reason else {}))
        _save(job)


def for_beat(job, beat, kinds=None):
    inv = load(job)
    return [e for e in inv["assets"].values() if e["beat"] == beat and (kinds is None or e["kind"] in kinds)]


def judge_key(image, vo, shot, need=None, subject="", strict=True):
    """One judgement per picture file (by path, size and mtime) per beat line and bar."""
    try: st = os.stat(image); f = f"{Path(image).resolve()}|{st.st_size}|{int(st.st_mtime)}"
    except OSError: f = str(image)
    raw = "|".join(str(x) for x in (f, vo, shot, need, subject, strict))
    return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()[:20]


def job_of(image):
    """The job folder a picture lives in (the one holding state.json), or None."""
    p = Path(image).resolve()
    for d in list(p.parents)[:8]:
        if (d / "state.json").is_file(): return d
    return None


def cached(image, key):
    job = job_of(image)
    if job is None: return None
    return load(job)["judged"].get(key)


def remember(image, key, ok, why, meta=None):
    job = job_of(image)
    if job is None: return
    with _lock:
        load(job)["judged"][key] = dict(ok=bool(ok), why=str(why)[:300], score=(meta or {}).get("score"), seen=(meta or {}).get("seen"),
                                       at=time.time())
        _save(job)


def sync(job, log=None):
    """Bring what is already on disk into the inventory: Flow pictures and Koda deliveries Studio has read. Cheap file scans;
    run at the start of the walk and of every pass. -> number of new entries."""
    job = Path(job); n0 = len(load(job)["assets"])
    for f in sorted((job / "build" / "conveyor_flow").glob("*.jpg")):
        add(job, f.stem, "flow_pic", f, source="Flow", origin="ai", log=log)
    try: led = json.loads((job / "build" / "stock_exchange.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError): led = {}
    for rid, e in (led.get("requests") or {}).items():
        c = e.get("closed") or {}
        tp = e.get("target_path")
        if c.get("status") in (None, "delivered") and tp and Path(tp).is_file():   # Koda writes to target_path on this PC
            add(job, e.get("beat"), "koda_image" if e.get("generate") else "koda_clip", tp, source=c.get("source") or "Koda",
                query=e.get("query") or "", origin="ai" if e.get("generate") else "real", label=c.get("label") or "",
                state="delivered", kind_of=e.get("kind"), log=log)
    return len(load(job)["assets"]) - n0


def watch(job, stop, every=15, log=None):
    """Background ingest while the job runs: a Koda delivery or Flow picture is in the inventory within seconds of landing."""
    def run():
        while not stop():
            try: sync(job, log)
            except Exception: pass
            time.sleep(every)
    t = threading.Thread(target=run, name=f"inventory-{Path(job).name}", daemon=True); t.start()
    return t


def forget(job):
    with _lock: _mem.pop(str(Path(job)), None)
