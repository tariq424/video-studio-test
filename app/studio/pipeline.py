"""Job queue: one job renders at a time (single GPU). Each stage is resumable."""
import json, os, threading, time, traceback, re, shutil, datetime, queue, contextvars
from pathlib import Path
from . import config, transcript, writer, render, assemble, media, sources, short, debug, gpu_lock
from .wangp import WanGP

STAGES = ["transcript", "script", "short_script", "review", "short_stock", "short_voice", "short_fallback", "short_review", "short_premake", "short_render",
          "charts", "voice", "captions", "conveyor", "presenter", "motion", "stills", "premake", "broll", "assemble"]
# owner 2026-12-25: "premake should finish its work before handoff to broll" - every asset (conveyor pictures, then premake's
# camera moves, cold open and cards) is made before broll, which only checks that all of it is on disk before assemble.
LONG = {"script", "charts", "voice", "captions", "conveyor", "broll", "presenter", "motion", "stills", "premake", "assemble"}
SHORT = {"short_script", "short_stock", "short_voice", "short_fallback", "short_review", "short_premake", "short_render"}
# 2026-12-24 (owner: "build the Short and explainer parallelism"): once both scripts are written, the Short's chain runs in a
# side thread beside the explainer's (setting parallel_short, on). GPU work takes turns on the GPU lock, Flow on its lock.
PAR_SHORT = {"short_stock", "short_voice", "short_fallback", "short_review", "short_premake", "short_render"}
_PAR = {}   # job id -> {"thread": the Short's side thread, "err": [what it raised]}


SIDE_STOP_WAIT_S = 600    # Dot's spec C1 (2026-12-30): the Short gets this long to reach a safe point once told to stop
SIDE_STALL_MIN = 30       # the explainer waits on a working Short; a Short with no heartbeat this long is stopped


def _stop_side(p, th, log, why):
    """Kill the processes the Short's thread started (rung_guard's registry: only ours), mark it abandoned (a process it
    starts later is killed at once) and give it 30 s to unwind. -> True when the thread ended."""
    from . import rung_guard
    tid = p.get("tid") or th.ident
    with rung_guard._WLOCK:
        rung_guard._ABANDONED.add(tid); pids = list(rung_guard._WATCH.get(tid, []))
    killed = rung_guard._kill_tree(pids)
    log(f"The Short {why}: stopped {killed} of its process(es); the job goes on without it")
    th.join(30)
    return not th.is_alive()


def _heartbeat(job_dir):
    t = 0.0
    for f in ("log.txt", "state.json"):
        try: t = max(t, (Path(job_dir) / f).stat().st_mtime)
        except OSError: pass
    return t


def _wait_side(j, par, log, stop, stall_min=None, poll=30):
    """The explainer is done and waits on the Short: as long as the Short works (the job's log or state keeps moving), with no
    clock; a Short silent for SIDE_STALL_MIN is stopped (abort, then its own processes) - never an endless join (C1 12-30)."""
    th = par["thread"]; stall = 60 * (SIDE_STALL_MIN if stall_min is None else float(stall_min))
    while th.is_alive():
        th.join(poll)
        if th.is_alive() and (stop() or time.time() - _heartbeat(j.dir) > stall):
            par["abort"] = True; th.join(min(SIDE_STOP_WAIT_S, max(poll, 1)))
            if th.is_alive():
                _stop_side(par, th, log, "stopped" if stop() else f"showed no progress for {stall / 60:.0f} min")
                if th.is_alive(): par["err"].append(RuntimeError("the Short's chain stalled and did not stop"))
            break


def join_side(jid, log=print, wait=None):
    """Wait for a job's Short side thread (every way out of _stages), so it never runs on into a retry or the next job.
    Bounded (C1 12-30): past SIDE_STOP_WAIT_S its own processes are killed instead of waiting for ever."""
    p = _PAR.pop(jid, None) or {}
    th = p.get("thread")
    if th is not None and th.is_alive():
        p["abort"] = True   # the job's own loop has left (failed, stopped, paused): the Short stops at its next safe point
        log("Waiting for the Short (it runs beside the explainer) to reach a stop")
        w = SIDE_STOP_WAIT_S if wait is None else float(wait)
        th.join(w)
        if th.is_alive(): _stop_side(p, th, log, f"did not reach a stop within {w / 60:.0f} min")
CODE_BUGS = (AttributeError, NameError, ImportError, SyntaxError, TypeError)   # technical errors: failed at once (12-22)
POST_STAGES = [("smoke", "smoke test", 900), ("smoke_repair", "smoke repair (re-splice flagged beats)", 1500),
               ("video_qc", "video QC (Koda)", 180), ("mismatch", "picture vs narration check", 900), ("gemini", "final judge", 900),
               ("qc", "frame QC", 1800)]


_PREFLIGHT = {}   # job dir -> the background preflight thread (12-31: started beside the script)


def start_preflight(cfg, j, log, mode):
    """owner 2026-12-31 (job 20261231_155900: the 4-min login / service check ran after the script): the preflight runs in the
    background while the script is written; the first asset stage joins it."""
    if not cfg.get("preflight_beside_script", True): return None
    k = str(j.dir)
    t = _PREFLIGHT.get(k)
    if t is not None: return t
    t = threading.Thread(target=contextvars.copy_context().run, args=(_asset_preflight_now, cfg, j, log, mode), daemon=True,
                         name=f"preflight-{j.dir.name}")
    _PREFLIGHT[k] = t; t.start()
    return t


def changed_spans(job_dir, mp4, smoke):
    """DOTRECOVERY 01-01 (job 20261231_213933: 22 min of frame QC re-checked beats the conveyor had checked when it locked them):
    -> [(a, b)] spans of the beats the smoke test flagged (re-spliced or left), [] when nothing changed, None (= check it all)
    when a flagged beat cannot be placed on the timeline."""
    ids = list((smoke or {}).get(Path(mp4).name) or [])
    if not ids: return []
    tj = Path(job_dir) / ("short" if "short" in Path(mp4).stem.lower() else "build") / "public" / "teaser.json"
    try: beats = {str(b.get("id")): b for b in json.loads(tj.read_text(encoding="utf-8")).get("beats") or []}
    except (OSError, ValueError): return None
    out = []
    for i in ids:
        b = beats.get(str(i))
        if not b: return None
        a = float(b.get("start") or 0); out.append((a, a + float(b.get("dur") or 0)))
    return out


def _asset_preflight(cfg, j, log, mode):
    """Spec 12-19 item 3: login / service / source preflight before the FIRST beat of either cut (idempotent, never fatal)."""
    t = _PREFLIGHT.get(str(j.dir))
    if t is not None and t is not threading.current_thread():
        t.join(float(cfg.get("preflight_join_s", 600)))   # started beside the script: usually done by now
    _asset_preflight_now(cfg, j, log, mode)


def _asset_preflight_now(cfg, j, log, mode):
    try:
        from . import plan_manifest as _pm
        _pm.preflight_services(cfg, j.dir, log, mode=mode)
    except Exception as e_:
        _bn = "=" * 72
        log(f"{_bn}\nASSET PREFLIGHT FAILED ({type(e_).__name__}: {str(e_)[:400]})\n{_bn}")


class PostStage:
    """Phase A4 (2026-12-19): one named post-assembly stage. The job page shows what is running (stage + prog.where), each stage
    has a wall-clock budget (its stop() turns true past it, so loops end between beats), and its outcome is recorded as
    post_stages[name] = done | timeout | failed | skipped with seconds. Never raises out of the job: a failed stage is logged."""
    def __init__(self, j, name, log, stop, cfg, i, n):
        self.j, self.name, self.log, self.outer, self.i, self.n = j, name, log, stop, i, n
        lab = {k: (l, b) for k, l, b in POST_STAGES}[name]
        self.label = lab[0]
        self.budget = float((cfg.get("post_stage_timeouts") or {}).get(name, lab[1]))
        self.t0 = time.time(); self.timed_out = False

    def stop(self):
        if self.outer(): return True
        if time.time() - self.t0 > self.budget:
            if not self.timed_out: self.log(f"Post-assembly {self.label}: TIMEOUT after {self.budget:.0f}s - stopping it; what is left goes to the beat editor")
            self.timed_out = True
        return self.timed_out

    def __enter__(self):
        where = f"Post-assembly {self.i}/{self.n}: {self.label}"
        self.j.save(stage=f"post:{self.name}", prog={"out": "both", "stage": where, "n": 0, "of": 0, "where": where, "post_n": self.i, "post_of": self.n})
        self.log(f"{where} - started (budget {self.budget:.0f}s)")
        return self

    def __exit__(self, et, ev, tb):
        secs = round(time.time() - self.t0, 1)
        if et is not None and (str(ev) == "cancelled" or et.__name__ == "Paused"): status = "stopped"
        elif et is not None: status = "failed"
        else: status = "timeout" if self.timed_out else "done"
        ps = dict(self.j.state.get("post_stages") or {}); ps[self.name] = {"status": status, "secs": secs, "label": self.label}
        if et is not None and status == "failed": ps[self.name]["error"] = f"{et.__name__}: {str(ev)[:200]}"
        self.j.save(post_stages=ps)
        self.log(f"Post-assembly {self.label}: {status.upper()} in {secs:.0f}s" + (f" ({et.__name__}: {str(ev)[:160]})" if status == "failed" else ""))
        return status == "failed"   # a failed stage never stops the job; stop/pause propagate


CANARY_WORDS = 45   # the canary's narration: title slot + 2 beats, about 15 s of voice


def canary_trim(plan, log=print):
    """Tariq 2026-12-22: the 2-beat canary job. The written plan is cut to its first section with exactly two picture beats and
    about 45 words of narration, so the run is short but goes through the real queue, GPU, voice, assembly and upload. The
    second beat walks only the custom_code rung (v["canary_rung"]), so the new rung is exercised end to end."""
    from . import conveyor
    secs = [x for x in plan.get("sections") or [] if not x.get("cta")]
    if not secs: raise RuntimeError("canary: the script has no section to cut")
    s0 = secs[0]
    pics = [v for v in s0.get("visuals") or [] if conveyor.conveyable(v)]
    if len(pics) < 2:
        for x in secs[1:]:
            pics += [v for v in x.get("visuals") or [] if conveyor.conveyable(v)]
            if len(pics) >= 2: break
    if len(pics) < 2: raise RuntimeError(f"canary: the script has {len(pics)} picture beat(s), needs 2")
    pics = pics[:2]
    for v in pics: (v.get("director") or {}).pop("vo", None)   # equal slots over the cut narration
    pics[1]["canary_rung"] = "custom_code"
    s0["visuals"] = pics
    s0["vo"] = " ".join(str(s0.get("vo") or "").split()[:CANARY_WORDS])
    s0["thinned"] = True   # canary 1 (12-22): the belt's thinning folded s0_1 into s0_2 - the canary keeps its 2 beats
    plan["sections"] = [s0]
    log(f"CANARY: plan cut to 1 section, 2 beats ({pics[0].get('id')}, {pics[1].get('id')} -> custom_code only), "
        f"{len(s0['vo'].split())} words")
    return plan


def stages_for(mode): return [s for s in STAGES if not ((mode == "short" and s in LONG) or (mode == "long" and s in SHORT))]

SMOKE_SECS = 30.0   # "smoke test" Shorts: about 75 words of narration including the closing line

# owner 2026-12-14: stages that never sit waiting on a GPU another job holds - they go on "GPU-light" (gpu_lock.set_yield): every
# rung that needs the GPU takes it itself, gives up after gpu_light_wait_s and the next rung runs; the beats it could not serve
# are revisited (conveyor.revisit) as soon as this job gets the GPU. broll is GPU-light only when it is the conveyor's file check.
GPU_LIGHT = {"conveyor", "broll", "short_stock", "short_fallback"}   # short_stock: the footage search goes first, the narration waits for the GPU
SHARE_GPU_STAGES = {"premake", "short_premake"}   # 01-01: pre-renders never block the job's other cut
GPU_STAGES = {"charts", "voice", "captions", "conveyor", "presenter", "motion", "stills", "premake", "assemble", "broll", "short_premake",
              "short_stock", "short_voice", "short_fallback", "short_review", "short_render"}   # every render stage (Claude: the draft left out short_render/assemble/charts)



YT_ID = re.compile(r"(?:youtu\.be/|youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|live/|embed/))([A-Za-z0-9_-]{11})")


_PASTED_GENERIC = frozenset({"", "pasted notes", "notes"})
_TOPIC_BOILERPLATE = re.compile(
    r"^(?:here is (?:the )?(?:unified )?narrative|unified narrative|below is|the following is)\b",
    re.I,
)


def is_generic_pasted_title(title):
    """True when the stored title is the default pasted-text placeholder, not a real user or source name."""
    return (title or "").strip().lower() in _PASTED_GENERIC


_MD_LABEL = re.compile(
    r"^(?:youtube\s+|video\s+|short\s+|explainer\s+)?(?:script|title|topic|headline|working title)\s*[:\-\u2013\u2014]\s*",
    re.I,
)
_MD_META = re.compile(r"^(?:tone|voice|style|length|duration|audience|format|runtime|word count|notes?|date|author|by)\s*:", re.I)


def strip_markdown_line(line):
    """Plain text of one pasted line: no markdown marks (# > - * bullets, **bold**, `code`, [x](y)) and no
    'YouTube Script:' / 'Title:' style label in front (owner, 2026-12-21: a pasted script put '# YouTube Script:' in the headline)."""
    s = (line or "").strip()
    s = re.sub(r"^(?:#{1,6}\s*|>\s*|[-*+\u2022]\s+|\d+[.)]\s+)+", "", s)
    s = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"(\*\*|__|\*|`)", "", s)
    s = re.sub(r"\s+#+\s*$", "", s).strip()
    for _ in range(2):
        s2 = _MD_LABEL.sub("", s).strip()
        if s2 == s: break
        s = s2
    return s.strip(" \"'\u201c\u201d")


def _clean_topic_line(line, max_len=80):
    line = re.sub(r"\s+", " ", strip_markdown_line(line))
    if not line:
        return ""
    if len(line) <= max_len:
        return line
    cut = line[:max_len].rfind(" ")
    return ((line[:cut] if cut > 40 else line[:max_len]).rstrip() + "…")


def topic_from_pasted_notes(job_dir):
    """First meaningful line from pasted notes when no script title exists yet."""
    src = Path(job_dir) / "src"
    for name in ("pasted.txt", "notes.txt"):
        p = src / name
        if not p.is_file():
            continue
        for raw in p.read_text(encoding="utf-8", errors="replace").splitlines():
            line = re.sub(r"\s+", " ", strip_markdown_line(raw)).strip()
            if re.fullmatch(r"[-=*_~#\s]*", raw.strip()) or _MD_META.match(line):
                continue
            if len(line) < 8 or _TOPIC_BOILERPLATE.match(line):
                continue
            return _clean_topic_line(line)
    return ""


def display_title(j):
    """Title for API/UI: resolve pasted-notes placeholders from plans or notes without writing state.json."""
    title = (j.state.get("title") or "").strip()
    if title and not is_generic_pasted_title(title):
        return title
    pl = j.plan()
    if pl and (pl.get("title") or "").strip():
        return pl["title"].strip()
    sp = j.short_plan()
    if sp and (sp.get("title") or "").strip():
        return sp["title"].strip()
    topic = topic_from_pasted_notes(j.dir)
    if topic:
        return topic
    return title or "Pasted notes"


def provisional_title(url="", src_title="", upload_name=""):
    """A readable job title from the moment the job exists, so a job that fails before its transcript never shows a bare URL
    (owner, 2026-11-29). The real title replaces it once the source is read."""
    if (src_title or "").strip(): return src_title.strip()
    if upload_name: return Path(upload_name).stem.replace("_", " ")[:80]
    if not url: return ""
    m = YT_ID.search(url)
    if m: return f"YouTube video {m.group(1)}"
    from urllib.parse import urlparse
    host = urlparse(url if "//" in url else "//" + url).netloc
    return f"Video from {host}" if host else "Untitled video"


def _fetch_title_later(j, url):
    """Swap the placeholder for the video's real title (YouTube oEmbed: no key, no yt-dlp), off the request thread."""
    if not YT_ID.search(url): return
    placeholder = j.state.get("title", "")
    def run():
        try:
            import requests
            r = requests.get("https://www.youtube.com/oembed", params={"url": url, "format": "json"}, timeout=8)
            t = (r.json().get("title") or "").strip() if r.ok else ""
            if t and j.state.get("title", "") == placeholder: j.save(title=t)
        except Exception: pass
    threading.Thread(target=run, daemon=True).start()


def finish_partial(j, cfg, log):
    """owner 2026-12-10 ("why this job says cancelled. it should say completed ... i want to see it as far as it went"): a
    stopped or aborted explainer whose timeline and narration exist is cut by FFmpeg as it stands (drawn stretches shown with
    their plain pictures), music laid under it, and the job shows FINISHED (partial) in the scrubber. Only an empty or corrupt
    result leaves it stopped. -> the video or None."""
    if not cfg.get("finish_stopped_jobs", True) or j.state.get("output"): return None
    pub = j.dir / "build" / "public"; tl = pub / "teaser.json"
    if not (tl.is_file() and (pub / "voice.wav").is_file()): return None
    try:
        from . import ffassembly, music
        data = json.loads(tl.read_text(encoding="utf-8")); data["captions"] = False
        total = float(data.get("total") or media.dur(pub / "voice.wav"))
        log("Stopped: assembling what was built so far with FFmpeg (no new rendering)")
        joined = ffassembly.assemble(j.dir, data, tl, total, lambda ranges: {}, log)
        o = j.dir / "output"; o.mkdir(exist_ok=True)
        slug = re.sub(r"[^A-Za-z0-9]+", "_", str((j.plan() or {}).get("title") or "explainer"))[:60].strip("_") or "explainer"
        final = o / f"{slug}_explainer_partial.mp4"
        media.ff("-i", joined, "-c", "copy", "-movflags", "+faststart", final)
        if not media.ok(final, 5): raise RuntimeError("the cut came out empty")
        if cfg.get("music_long", True):
            co_b = next((x for x in data["beats"] if x.get("id") == "cold_open"), None)
            music.mix(final, cfg, log, max(float(cfg.get("music_long_hook_secs", 8)), (float(co_b["dur"]) + 3.0) if co_b else 0.0),
                      seed=j.dir.name, timeline=tl, kind="long")
            if co_b: music.hits(final, co_b.get("hits") or [], log)
        j.save(status="finished", stage="done", output=str(final), cancelled=False, partial=True, edit_target="long")
        log(f"FINISHED (partial, as far as it went): {final.name} ({media.dur(final) / 60:.1f} min)")
        return final
    except Exception as e:
        log(f"  could not assemble the stopped job ({' '.join(str(e).split())[:200]}); it stays stopped, Resume continues")
        return None


_OWNER = re.compile(r"press Resume|paste the transcript|Paste transcript|YouTube blocked|Install it|not set\b|sign(ed)? in", re.I)


def needs_owner(e):
    """A failure only the owner can clear (start WanGP, paste a transcript, sign in, set a key): no blind retry."""
    return bool(_OWNER.search(str(e)))


def _hook_post(j, plan, kind, mp4, cold_open, log):
    """Tariq 2026-12-20 (HOOK-DEFECT): after assembly + music, the open is checked - hook line first, a strong hook cue in the
    mix, the long video's cold open. A failure is logged loudly, saved on the job (hook_flag) and flagged for revisit."""
    try:
        from . import hook_gate
        mj = Path(mp4).with_name(Path(mp4).stem + "_music.json")
        music_rec = json.loads(mj.read_text(encoding="utf-8")) if mj.is_file() else {}
        r = hook_gate.check(plan or {}, kind, log, music=music_rec, cold_open=cold_open, job=j.dir, stage="post")
        if not r["ok"]:
            flags = dict(j.state.get("hook_flag") or {}); flags[kind] = r["fails"]; j.save(hook_flag=flags)
    except Exception as e:
        log(f"  hook gate (post) skipped ({str(e)[:100]})")


def crash_snapshot(j, stage, e, tb, attempt, jobs_dir):
    """Owner 2026-12-14: on a crash, save the job's state before anything else, so nothing is redone from scratch and the bug
    can be fixed from the record. <job>/crash/<time>/ gets state.json, the plans and a crash.json (stage, error, traceback,
    what was finished, what files exist); <jobs>/../crashes/inbox.jsonl lists every crash for the fix."""
    ts = time.strftime("%Y%m%d_%H%M%S")
    d = j.dir / "crash" / ts; d.mkdir(parents=True, exist_ok=True)
    for f in ["state.json"] + [str(p.relative_to(j.dir)) for p in j.dir.glob("*.json")] + \
             [str(p.relative_to(j.dir)) for k in ("build", "short") for p in (j.dir / k).glob("*plan*.json")]:
        src = j.dir / f
        if src.is_file():
            try: shutil.copy2(src, d / f.replace("/", "_").replace("\\", "_"))
            except OSError: pass
    have = {}
    for k in ("src", "build", "short", "output"):
        p = j.dir / k
        if p.is_dir(): have[k] = sum(1 for x in p.rglob("*") if x.is_file())
    rec = {"job": j.dir.name, "time": ts, "stage": stage, "attempt": attempt + 1, "error": str(e)[:1000],
           "type": type(e).__name__, "traceback": tb[-6000:], "done": list(j.state.get("done", [])), "files": have,
           "needs_owner": needs_owner(e), "fixed": False}
    (d / "crash.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
    inbox = Path(jobs_dir).parent / "crashes"; inbox.mkdir(parents=True, exist_ok=True)
    with open(inbox / "inbox.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({k: rec[k] for k in ("job", "time", "stage", "attempt", "type", "error", "needs_owner")}) + "\n")
    j.log(f"  crash state saved: {d}")
    return d


FAILED = ("error", "stopped", "cancelled", "paused")


def order_failed_last(jobs):
    """Owner 2026-12-14: successful and live jobs on top; failed / stopped / paused jobs at the bottom, except the newest of
    them, which keeps its place so it can be resumed at a glance. `jobs` is newest first; order within each group kept."""
    bad = [s for s in jobs if s.get("status") in FAILED]
    keep = bad[0]["id"] if bad else None
    return [s for s in jobs if s.get("status") not in FAILED or s["id"] == keep] + \
           [s for s in jobs if s.get("status") in FAILED and s["id"] != keep]

class _StudioQueue:
    """Priority queue: editor-owned work, then Newsroom jobs, then hand jobs.

    Existing `Studio.q.put(jid)` call sites stay unchanged.
    """
    def __init__(self, studio):
        self._q = queue.PriorityQueue()
        self._studio = studio
        self._seq = 0
        self._lk = threading.Lock()

    def put(self, jid):
        with self._lk:
            self._seq += 1
            dl = getattr(self._studio, "_deadline", None)
            self._q.put((self._studio._prio(jid), dl(jid) if dl else float("inf"), self._seq, jid))

    def get(self):
        return self._q.get()[3]

    def top_prio(self):
        """The most urgent queued job's priority, else None (W-010: a running job yields to it at a stage boundary)."""
        with self._q.mutex:
            return self._q.queue[0][0] if self._q.queue else None

    def qsize(self):   # 2026-12-21: stall_guard, stock_exchange.watch and the queue position call it (it was missing:
        return self._q.qsize()   # their idle checks always failed, so stranded jobs and Koda's late clips were never handled)

    def empty(self):
        return self._q.empty()


LENGTH_TOL = 0.10   # a finished video more than 10% off the requested length is flagged (never rejected)

_HEARTBEAT = {}   # W-010: job folder name -> the running scheduler task's heartbeat


def _sched_on(cfg=None):
    """W-010 pipeline scheduler switch (settings scheduler_on, default off)."""
    try: return bool((cfg if cfg is not None else config.load()).get("scheduler_on", False))
    except Exception: return False


def _length_check(j, out, target, what, log):
    """After a render: warn (log + job page) when the video misses the requested length by more than LENGTH_TOL."""
    try:
        from . import media
        got, target = media.dur(out), float(target or 0)
        if target <= 0: return
        off = (got - target) / target
        warns = [w for w in (j.state.get("length_warnings") or []) if not w.startswith(what + ":")]
        # length policy (2026-10-14): shorter or longer than requested is fine; only a Short past 3:00 or an explainer past the
        # sanity ceiling (25 min for 15, x1.67) is an anomaly
        ceil = 180.0 if what == "Short" else target * 25 / 15
        if what == "Short" and got > ceil + 0.5:   # owner, 2026-11-07: complete beats over a squeeze; past 3:00 is fine, not an anomaly
            log(f"Length check: Short {got:.0f}s vs {target:.0f}s requested ({off:+.0%}); past 3:00, so YouTube lists it as a "
                "normal video (fine: nothing vital was cut)")
        elif got > ceil + 0.5:
            w = f"{what}: {got:.0f}s vs {target:.0f}s requested ({off:+.0%}); over the {ceil:.0f}s maximum"
            log(f"WARNING: length anomaly. {w}"); warns.append(w)
        else: log(f"Length check: {what} {got:.0f}s vs {target:.0f}s requested ({off:+.0%}); within the {ceil:.0f}s maximum, OK")
        j.save(length_warnings=warns)
    except Exception as e: log(f"  length check skipped ({str(e)[:120]})")


SHORT_STAGES = {"short_script", "short_stock", "short_voice", "short_fallback", "short_review", "short_premake", "short_render"}
LONG_STAGES = {"script", "charts", "voice", "captions", "conveyor", "broll", "presenter", "motion", "stills", "premake", "assemble"}

def output_of(st):
    return "short" if st in SHORT_STAGES else "explainer" if st in LONG_STAGES else "both"

def progress(job, n, of):
    """Beat / section counter for the job page ("Explainer: voice - Beat 7 of 16"). Never raises."""
    try:
        j = Job(Path(job)); p = dict(j.state.get("prog") or {}); p.update(n=int(n), of=int(of)); j.save(prog=p)
    except Exception: pass

_slocks, _slocks_lk = {}, threading.Lock()
def _state_lock(d):
    with _slocks_lk: return _slocks.setdefault(str(d), threading.RLock())

def _send_plan_batch(j, cfg, log):
    """owner 2026-12-10 ("don't blindly ask for stock"): Muse's ONE batch goes out once our own plan-stage stock search is
    done, carrying only the stock beats it left empty. In the background; never fails the job."""
    try:
        from . import stock_exchange
        threading.Thread(target=stock_exchange.send_plan, args=(cfg, j.dir, log), daemon=True).start()
    except Exception as e_:
        log(f"Stock requests not sent ({str(e_)[:100]})")
    _send_music(j, cfg, log)   # owner 2026-12-11: the music too (already asked at script time; each video is asked once)


def _send_music(j, cfg, log, kinds=("long", "short")):
    """Koda's music asks for these videos, in the background. Grok 12-16: filed as soon as each script is written (not after
    the plan stage), so her tracks have the whole job to arrive; music_exchange.send asks each video once. Never raises."""
    try:
        from . import music_exchange
        vids = {}
        for kind in kinds:
            try: p = j.plan() if kind == "long" else j.short_plan()
            except Exception: p = None
            if p and p.get("sections"):
                vids[kind] = (p.get("title") or "") + ": " + " ".join(str(x.get("vo") or "") for x in p["sections"])[:3000]
        if cfg.get("music_long", True) is False: vids.pop("long", None)
        if vids: threading.Thread(target=music_exchange.send, args=(cfg, j.dir, vids, log), daemon=True).start()
    except Exception as e_:
        log(f"Music requests not sent ({str(e_)[:100]})")


def _director_short(j, cfg):
    """The Short's beats are walked by the Director (director.short_fallback) - the path that can run GPU-light."""
    try: return bool(j.short_plan().get("director_version") or cfg.get("own_source"))
    except Exception: return False


def _legacy_broll(j, plan, cfg, wg, log, stop, dbg):
    """The B-roll fetch for a job the conveyor did not make (conveyor_failed / conveyor off). 2026-12-25: it runs BEFORE
    presenter / motion / stills / premake (the first stage after the conveyor), so premake finds every picture on disk and
    the broll stage itself is only the final file check."""
    try:   # the walk never drives the image services' browser while the side thread does
        from . import prefetch
        prefetch.wait(j.dir, log, int(cfg.get("prefetch_wait_secs", 900)))
    except Exception: pass
    if plan.get("director_version") or cfg.get("own_source"):
        from . import director
        director.long_assets(j.dir, plan, cfg, wg, log, stop, save=j.save_plan)
        j.save_plan(plan)
    elif not cfg.get("long_broll", True) or cfg.get("stock_on_demand", True):   # owner 2026-12-07: no up-front stock search for any job; stock is a walk rung only
        from . import source_visuals
        source_visuals.apply_long(j.dir, plan, cfg, log); j.save_plan(plan)
    elif cfg.get("long_broll", True):
        from . import footage
        def safe():   # between slots: Abort ends now; Stop video / Pause now stop here (Resume continues)
            if stop(): raise RuntimeError("cancelled")
            dbg.manual("broll")
        footage.long_broll(j.dir, plan, cfg, log, stop, safe); j.save_plan(plan)
    j.save(legacy_broll_done=True)


def _premake_check(j, log):
    """broll's gate (owner 2026-12-25): premake's manifest lists every timeline file; any missing one is said out loud."""
    try:
        man = json.loads((j.dir / "build" / "plan_assets.json").read_text(encoding="utf-8"))
    except Exception:
        log("B-roll: no premake manifest (build/plan_assets.json) - premake has not run"); return
    miss = man.get("missing") or []
    log("B-roll: premake's " + (f"{len(man.get('timeline_media') or [])} timeline file(s) all on disk" if not miss
                                else f"timeline is missing {len(miss)} file(s): {', '.join(map(str, miss[:6]))}"))


def _keep_vs(j, cfg, mode):
    """01-01: the Short's narration keeps VoiceStudio's model loaded when this job's explainer still has to be read."""
    if mode == "short" or "voice" in j.state.get("done", []): return cfg
    return dict(cfg, voicestudio_keep_for_next=True)


def _conveyed(j, cfg):
    """This job's picture beats were made by the conveyor (owner 2026-12-12): B-roll is a file check, motion / stills make nothing."""
    return bool(cfg.get("conveyor_on", False)) and not j.state.get("conveyor_failed") \
        and (j.dir / "build" / "conveyor" / "state.json").is_file()


def _plan_long_stock(j, mode, cfg, log, stop):
    """owner 2026-12-10 ("everything must be done in the planned stage"): the explainer's stock is searched here too, beside the
    Short's (the planned stock beats only); its walk later only picks. Never fails the Short."""
    if "broll" in stages_for(mode) and not cfg.get("short_stock_on_demand", False) and cfg.get("own_stock_search", False) \
            and not cfg.get("conveyor_on", False):   # owner 2026-12-12: under the conveyor the pool searches (conveyor.start)
        try:
            from . import director
            director.stock_prefetch(cfg, j.dir, j.plan(), None, log, stop)
        except Exception as e:
            if str(e) == "cancelled": raise
            log(f"  explainer stock in the plan skipped ({str(e)[:120]}); its walk searches nothing and goes down the rungs")
    _send_plan_batch(j, cfg, log)


def _backup(j, log):
    """owner, 2026-11-09: every finished video goes to his Google Photos (F: is a USB drive), and his own footage's day is
    indexed into the media database - in the background, never holding up or failing the job (cloud_backup)."""
    try:
        from . import cloud_backup, config as _cfg
        if _cfg.load().get("gphotos_backup", False):   # owner 2026-12-07: off for good ("don't back up to google photos ever")
            cloud_backup.queue(j.dir)
            log("Backing up to Google Photos in the background (output/gphotos_backup.json, backup.log)")
    except Exception as e:
        log(f"Google Photos backup not queued ({type(e).__name__}: {str(e)[:120]})")
    try:   # owner 2026-12-10: the job's ONE stock request batch to Muse (claude-exchange), pushed in the background
        from . import stock_exchange, config as _cfg2
        threading.Thread(target=stock_exchange.send, args=(_cfg2.load(), j.dir, log), daemon=True).start()
    except Exception as e:
        log(f"Stock requests not sent ({type(e).__name__}: {str(e)[:120]})")
    try:   # owner, 2026-11-12: every successfully finished video is also saved Private on his main YouTube channel
        from . import youtube_main
        youtube_main.queue(j.dir, delay=60)
        log("Dropping on the main YouTube channel (Unlisted, newest two kept) in the background (output/youtube_main.json, backup.log)")
    except Exception as e:
        log(f"Main channel save not queued ({type(e).__name__}: {str(e)[:120]})")


def _owner_channel(j, cfg):
    try: m = json.loads((j.dir / "src" / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError): return False
    owner = str(cfg.get("owner_name") or "Tariq Hasnain").casefold()
    return any(owner == str(m.get(k) or "").strip().casefold() for k in ("channel", "uploader"))


def _mark_own(j, log):
    """The owner's own YouTube video: its meta says own_footage (no "Based on" credit, source footage from the first second)."""
    f = j.dir / "src" / "meta.json"
    try:
        m = json.loads(f.read_text(encoding="utf-8"))
        if not m.get("own_footage"):
            m["own_footage"] = True; f.write_text(json.dumps(m, indent=1), encoding="utf-8"); log("  your own video: no source credit, your footage used freely")
    except (OSError, ValueError): pass


class Job:
    def __init__(self, path): self.dir = Path(path)
    @property
    def state(self):
        p = self.dir / "state.json"
        for i in range(20):   # another thread may be replacing it right now: retry briefly instead of reading half a file
            if not p.exists(): return {}
            try: return json.loads(p.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                if i == 19: raise
                time.sleep(0.05)
    def save(self, **kw):
        with _state_lock(self.dir):
            s = self.state; s.update(kw); s["updated"] = time.time()
            if kw.get("status") == "finished":
                s["finished_at"] = s["updated"]   # the job list shows how long it took (owner, 2026-11-25)
                if s.get("error") and "error" not in kw:   # 12-30 (job 20261230_031429): a false watchdog flip left its error on a finished job
                    s.setdefault("error_history", []).append({"error": s["error"], "cleared_at": s["updated"]}); s["error"] = ""
            p = self.dir / "state.json"; tmp = p.with_name(f"state.{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps(s, indent=1), encoding="utf-8")
            for i in range(20):   # atomic swap (Windows refuses while a reader has the file open: retry)
                try: os.replace(tmp, p); break
                except PermissionError:
                    if i == 19: raise
                    time.sleep(0.05)
    def mark_done(self, stage):
        """Read-append-write of "done" under the state lock: with the Short beside the explainer (PAR_SHORT) one thread's
        finished stage is never lost to the other's write."""
        with _state_lock(self.dir):
            d = self.state.get("done", [])
            if stage not in d: d.append(stage)
            self.save(done=d)
    def log(self, msg):
        ts = f"[{datetime.datetime.now():%H:%M:%S}] "   # harness rule 6: EVERY line timestamped (tracebacks included)
        line = "\n".join(ts + ln for ln in (str(msg).splitlines() or [""]))
        with open(self.dir / "log.txt", "a", encoding="utf-8") as f: f.write(line + "\n")
        hb = _HEARTBEAT.get(self.dir.name)   # W-010: a log line is a heartbeat for the scheduler's watchdog
        if hb is not None:
            try: hb()
            except Exception: pass
    def plan(self):
        p = self.dir / "plan.json"; return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    def save_plan(self, plan): (self.dir / "plan.json").write_text(json.dumps(plan, indent=1), encoding="utf-8")
    def short_plan(self):
        p = self.dir / "short" / "plan.json"; return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    def save_short_plan(self, plan):
        (self.dir / "short").mkdir(exist_ok=True); (self.dir / "short" / "plan.json").write_text(json.dumps(plan, indent=1), encoding="utf-8")

_VSECS, _VTODO, _VLOCK = {}, [], threading.Lock()


def video_secs(f):
    """A finished video's length in seconds, or None while it is being read. ffprobe runs on a background thread, once per
    file version (path, size, mtime), so the job list never waits for it."""
    if not f:
        return None
    try:
        st = os.stat(f)
    except OSError:
        return None
    key = (str(f), st.st_size, int(st.st_mtime))
    with _VLOCK:
        if key in _VSECS:
            return _VSECS[key]
        if key in _VTODO:
            return None
        _VTODO.append(key)
        start = len(_VTODO) == 1
    if start:
        threading.Thread(target=_probe_all, daemon=True).start()
    return None


def _probe_all():
    from . import media
    while True:
        with _VLOCK:
            if not _VTODO:
                return
            key = _VTODO[0]
        try:
            v = round(media.dur(key[0], tries=1), 1)
        except Exception:
            v = None
        with _VLOCK:
            _VSECS[key] = v
            _VTODO.pop(0)


class Studio:
    def __init__(self, port=None):
        self.port = port
        self.live = port in (None, "42020", 42020)
        self.q = _StudioQueue(self)
        self.current = None; self.cancel = set()
        self._editor_waits = {}
        self._editor_waits_lk = threading.Lock()
        if not self.live:
            self._refuse_live_jobs_dir()
        try:   # jobs cut off by an app restart or PC reboot: show them as stopped (press Resume) instead of a stale "running"
            import os, sys
            if "pytest" in sys.modules and not os.environ.get("VS_TEST_LIVE_SCAN"):
                raise RuntimeError("under pytest: never touch real jobs")   # a test must not stop a job running on 42020
            for d in self.jobs_dir().iterdir():
                if d.is_dir() and (d / "state.json").exists():
                    j = Job(d)
                    if j.state.get("status") in ("running", "queued", "blocked"):
                        j.save(status="stopped"); j.log("Interrupted (the app or PC restarted). Press Resume to continue; finished work is kept.")
        except Exception: pass
        threading.Thread(target=self._editor_wait_watcher, daemon=True).start()
        threading.Thread(target=self._slow_job_watcher, daemon=True).start()
        self.kernel = None; self._yielding = {}
        if _sched_on():   # W-010: jobs run on the scheduler (classes, deadlines, aging, watchdog, pend and come back)
            self.kernel = self._make_kernel()
        else:
            threading.Thread(target=self._worker, daemon=True).start()
        from . import llm as _llm
        _llm.on_out_of_credit = self._out_of_credit
        if self.live:   # owner, 2026-11-25: a spinning or hung job is stopped with a written cause, the queue moves on
            from . import stall_guard
            self.guard = stall_guard.Guard(self)

    def jobs_dir(self): d = config.disk_path(config.load()["jobs_dir"]); d.mkdir(parents=True, exist_ok=True); return d
    def job(self, jid): return Job(self.jobs_dir() / jid)
    def list(self):
        out = []
        for d in self.jobs_dir().iterdir():
            if d.is_dir() and (d / "state.json").exists():
                j = Job(d); s = j.state; s["id"] = d.name; s["title"] = display_title(j); out.append(s)
        # owner 2026-12-02: a job sent while another renders waits in the queue and says so: its place in line (the worker's
        # order: editor work, then Newsroom, then hand jobs, each oldest first) and the job it is waiting for
        cur = self.current
        cur_s = next((s for s in out if s["id"] == cur), None)
        waiting = sorted((s for s in out if s.get("status") == "queued" and s["id"] != cur),
                         key=lambda s: (self._prio(s["id"]), float(s.get("created") or 0)))
        if cur_s:   # owner 2026-12-04 "i cant tell what job is currently running": its latest log line (stage progress, time left)
            try:
                with open(self.jobs_dir() / cur / "log.txt", "rb") as f:
                    f.seek(0, 2); f.seek(max(0, f.tell() - 600))
                    cur_s["last_log"] = (f.read().decode("utf-8", "replace").strip().splitlines() or [""])[-1][-200:]
            except OSError: pass
        for i, s in enumerate(waiting, 1):
            s["queue_pos"] = i
            if cur_s: s["waiting_for"] = {"id": cur, "title": cur_s.get("title") or cur}
        # owner 2026-12-02: a done job shows the length of each video it made, beside how long it took
        for s in out:
            for k, f in (("video_secs", s.get("output")), ("short_video_secs", s.get("short_output"))):
                v = video_secs(f)
                if v: s[k] = v
        # newest first by when the job was made (a hand-named folder like 20261027_nea_dixon sorts wrong by name)
        out = sorted(out, key=lambda s: (float(s.get("created") or 0), s["id"]), reverse=True)
        return order_failed_last(out)

    def _prio(self, jid):
        try:
            s = self.job(jid).state
        except Exception:
            return 2
        if _sched_on():   # W-010: the scheduler's classes (P0 Newsroom / urgent, P1 the owner's jobs, P2 background, P3 maintenance)
            from . import scheduler
            return scheduler.job_class(s)
        if s.get("editor_owned"):
            return 0
        if s.get("newsroom") or s.get("priority") == "newsroom":
            return 1
        return 2

    def _deadline(self, jid):
        """W-010: a job's optional soft deadline (epoch seconds; earliest first within a priority). inf when none or off."""
        if not _sched_on(): return float("inf")
        try: return float(self.job(jid).state.get("deadline") or "inf")
        except Exception: return float("inf")

    def _preempt_point(self, j, jid, st, gpu_held, log):
        """W-010 safe point, before a stage: a job holding the GPU yields it to a more urgent job (queued here, or waiting in
        another process on the GPU want board). Raises debug.Paused(kind=preempt); _run requeues the job, and the resume
        skips every finished stage, locked beat and rendered segment."""
        from . import scheduler
        mine = scheduler.job_class(j.state)
        by = None
        ctx = scheduler.current() if getattr(self, "kernel", None) is not None else None
        if ctx is not None:
            by = ctx.should_yield()   # a more urgent job waits for the job slot: yield even outside a GPU stage
        if not by and not gpu_held: return
        top = self.q.top_prio() if not by else None
        if by: pass
        elif top is not None and top < mine:
            by = f"a queued {scheduler.NAMES.get(top, top)} job"
        else:
            w = gpu_lock.higher_want_elsewhere(mine)
            if w: by = f"{w.get('desc') or 'another process'} (P{w.get('prio')})"
        if by:
            raise debug.Paused({"kind": "preempt", "label": f"Preempted by {by}", "where": st, "stage": st, "by": by,
                                "prio": mine, "t": time.time()})

    def _enqueue(self, jid):
        # owner 2026-12-08 ("the queue is lying"): one video at a time on the GPU, so a queued job says what it waits behind
        try:
            cur = self.current
            if cur and cur != jid:
                ahead = self.q.qsize()
                title = self.job(cur).state.get("title") or cur
                msg = (f"Queued: starts when '{title[:70]}' finishes" + (f" and {ahead} job(s) before it" if ahead else "")
                       + " (one video at a time on the GPU)")
                self.job(jid).save(queued_behind=cur, queue_note=msg); self.job(jid).log(msg)
        except Exception as e:   # Tariq 2026-12-22: never silent - the job still queues, and the error is in its log
            try: self.job(jid).log(f"QUEUE NOTE ERROR ({type(e).__name__}: {str(e)[:200]}) - job still queued")
            except Exception: print(f"queue note error for {jid}: {type(e).__name__}: {e}", flush=True)
        if getattr(self, "kernel", None) is not None: self._submit(jid)
        else: self.q.put(jid)

    def _refuse_live_jobs_dir(self):
        live_settings = Path(r"F:\code\video-studio-test\settings.json")
        if not live_settings.exists():
            return
        try:
            import json as _json
            live_jobs = os.path.normpath(str(_json.loads(live_settings.read_text(encoding="utf-8")).get("jobs_dir", "")))
            my_jobs = os.path.normpath(str(config.load().get("jobs_dir", "")))
            if live_jobs and my_jobs == live_jobs:
                raise RuntimeError(f"Refusing to start this copy: it points at the live jobs_dir ({live_jobs})")
        except RuntimeError:
            raise
        except Exception:
            pass

    def _wait_editor_reservation(self, j, s, log, jid):
        from . import editor_session
        res = editor_session.active()
        if not res:
            return False

        label = f"Waiting: editor in use ({res.get('jid')})"
        if s.get("status") != "paused" or (s.get("pause") or {}).get("label") != label:
            j.save(status="paused", pause={"kind": "editor_wait", "label": label,
                                          "stage": s.get("stage"), "where": s.get("stage")}, pause_req=False)
            j.log(label + f" (holder pid {res.get('pid')}, port {res.get('port')}); it will continue automatically when the editor session releases.")
            with self._editor_waits_lk:
                self._editor_waits[jid] = time.time()
        return True

    def _requeue_editor_waits(self):
        from . import editor_session
        if editor_session.active():
            return

        with self._editor_waits_lk:
            waits = list(self._editor_waits.items())
            self._editor_waits.clear()

        for jid, _ in waits:
            try:
                job = self.job(jid)
            except Exception:
                continue
            if job.state.get("status") == "paused" and (job.state.get("pause") or {}).get("kind") == "editor_wait":
                job.save(status="queued", pause=None, pause_req=False, cancel_req=False, cancelled=False)
                job.log("Editor session released; continuing automatically.")
                self._enqueue(jid)

    def _slow_job_watcher(self):
        """owner, 2026-11-19 ("a job ran way too long"): a job running longer than job_warn_hours (3) gets a warning on its page
        and in its log - how long, which stage, and what is slow (free RAM, render speed) - so the owner hears of it early."""
        started, warned = {}, set()
        while True:
            time.sleep(60)
            try:
                jid = self.current
                if not jid: continue
                started.setdefault(jid, time.time())
                hrs = float(config.load().get("job_warn_hours", 3) or 0)
                el = time.time() - started[jid]
                if hrs <= 0 or el < hrs * 3600 or jid in warned: continue
                warned.add(jid); j = self.job(jid); st = j.state
                try:
                    from . import tts
                    ram, _ = tts.memory_headroom(); hogs = tts.memory_hogs(3)
                except Exception: ram, hogs = 0.0, ""
                msg = (f"this job has been running {el / 3600:.1f} h (now at '{st.get('stage', '?')}'). Long sources and long "
                       f"videos take longest; free RAM {ram:.1f} GB" + (f" (biggest: {hogs})" if hogs else "") +
                       ". Stop it from the job page if it should not take this long.")
                j.save(resource_warning=msg); j.log("SLOW JOB: " + msg)
            except Exception:
                pass

    def _editor_wait_watcher(self):
        while True:
            time.sleep(1.0)
            try:
                self._requeue_editor_waits()
            except Exception:
                pass

    def create(self, url, minutes, presenter=False, auto_approve=False, transcript_text="", provider="", captions=True,
               mode="both", short_secs=175, upload=None, upload_name="", src_title="", src_credit="", visual_review="auto", dbg_on=False, bps=None,
               own_clips=None, tts_engine="", audience="", newsroom=False, length_flex=True, own_source=False):
        smoke = mode == "smoke"   # pipeline check: a ~30-second Short (about 75 words); real Shorts keep the 2:00 minimum
        if smoke: mode, short_secs = "short", SMOKE_SECS
        canary = mode == "canary"   # Tariq 2026-12-22: the 2-beat canary - a real long job cut to 2 beats (canary_trim)
        if canary: mode, minutes = "long", 1.0
        jid = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        j = self.job(jid); j.dir.mkdir(parents=True); (j.dir / "src").mkdir()
        up = ""
        if upload is not None:
            up = re.sub(r"[^A-Za-z0-9._ -]+", "_", upload_name or "upload")[:80]; upload.save(str(j.dir / "src" / up))
        elif transcript_text.strip():
            (j.dir / "src" / ("transcript_manual.txt" if url else "pasted.txt")).write_text(transcript_text, encoding="utf-8")
        j.save(url=url, minutes=float(minutes), presenter=bool(presenter), captions=bool(captions), auto_approve=bool(auto_approve), provider=provider or "",
               mode=mode if mode in ("long", "short", "both") else "both", short_secs=SMOKE_SECS if smoke else max(120.0, min(176.0, float(short_secs))), smoke=smoke,
               upload=up, src_title=src_title, src_credit=src_credit, visual_review=visual_review if visual_review in ("auto", "every", "never") else "auto", status="queued", stage="transcript", done=[], title=provisional_title(url, src_title, upload_name), created=time.time(),
               newsroom=bool(newsroom), priority=("newsroom" if newsroom else "normal"),
               debug={"on": bool(dbg_on), "bps": list(bps or []), "bps_off": False, "checked": [], "chat": []}, trace=bool(dbg_on))
        if url and not src_title: _fetch_title_later(j, url)
        if dbg_on: debug.trace(j.dir, {"ev": "debug on", "at": "job start", "breakpoints": "; ".join(bps or []) or "none"})
        if own_clips:   # your footage + where it goes (clips.py places it after the script is written)
            from . import clips
            try: mc = clips.save(j.dir, own_clips.get("uploads") or [], own_clips.get("paths") or [], own_clips.get("hints", ""), j.log)
            except Exception:
                shutil.rmtree(j.dir, ignore_errors=True); raise
            j.save(my_clips=mc); j.log(f"Your clips: {len(mc)} file(s)" + (" with a placement note" if (own_clips.get("hints") or "").strip() else ""))
        if tts_engine in ("kokoro", "wanGP", "my_original", "my_american"):
            j.save(tts_engine="kokoro" if tts_engine == "wanGP" else tts_engine)
        elif tts_engine.startswith("vs_anchor_"):
            # owner 2026-12-02: a VoiceStudio narrator picked by hand (e.g. the deep Bass voice) reads the whole video; the
            # subject-based voice pick keeps it (state kokoro_voice), and Kokoro's stand-in reads only if VoiceStudio can't
            from . import tts as _tts
            if tts_engine in _tts.VOICE_MENU: j.save(tts_engine="kokoro", kokoro_voice=tts_engine)
        if audience in writer.AUDIENCE: j.save(audience=audience)
        if canary: j.save(canary=True)
        j.save(length_flex=bool(length_flex), own_source=bool(own_source))   # a set length may go longer only when essential (owner, 2026-11-19)
        what = url or (f"file {up}" if up else "pasted text")
        j.log(f"Job created for {what} (output: {'SMOKE TEST, ' if smoke else ''}{mode}; long {(f"{float(minutes):g} min" if float(minutes or 0) > 0 else f"auto ~{config.load().get('auto_target_min', 15):g} min")}, short {short_secs:.0f}s)"); self._enqueue(jid); return jid

    def create_interview(self, src, context="", extras=None, thanks="", back_camera=True, minutes=15, my_voice=False):
        """Your own interview footage (owner, 2026-11-08): the real conversation leads - a preview of later moments, background
        lines, then your questions and the guest's answers in order, with commentary where the guest gets specific. Makes a
        Short and a longer cut (studio/interview.py), opened as an interview job you can edit (studio/interview_edit.py)."""
        src = Path(str(src).strip().strip('"'))
        if not src.is_file(): raise ValueError(f"File not found on this PC: {src}")
        if src.suffix.lower() not in (".mov", ".mp4", ".m4v", ".mkv"): raise ValueError("An interview needs a video file (.mov .mp4 .m4v .mkv)")
        ex = []
        for x in extras or []:
            p = Path(str(x).strip().strip('"'))
            if not str(x).strip(): continue
            if not p.is_file(): raise ValueError(f"Clip not found on this PC: {p}")
            ex.append(str(p))
        jid = base = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        for n in range(2, 99):   # two made in the same second: never the same folder
            if not self.job(jid).dir.exists(): break
            jid = f"{base}_{n}"
        j = self.job(jid); j.dir.mkdir(parents=True)
        j.save(kind="interview", url="", mode="both", minutes=0, captions=True, auto_approve=True, visual_review="never", status="queued",
               stage="interview", done=[], title="", created=time.time(), priority="normal", src_title=src.name,
               interview={"src": str(src), "context": str(context or "").strip(), "extras": ex, "thanks": str(thanks or "").strip(),
                          "back_camera": bool(back_camera), "minutes": max(0.0, min(30.0, float(minutes or 0))), "my_voice": bool(my_voice)})
        j.log(f"Interview job created for {src}" + (f" (+{len(ex)} more clip(s))" if ex else "")); self._enqueue(jid); return jid

    def _interview(self, j, s, cfg, log):
        """Run the interview edit for an interview job, then open its outputs in the editor."""
        from . import interview, interview_edit
        iv = s.get("interview") or {}
        src = Path(iv.get("src") or "")
        if not src.is_file(): raise RuntimeError(f"the interview footage is gone: {src}")
        if iv.get("thanks"): cfg["interview_thanks"] = iv["thanks"]
        # owner, 2026-11-08: you filmed the guest (her face is never "the holder" to blur), narration goes over media of what it
        # is about with the guest in a corner where she describes somewhere else, and the longer cut is filled to its length
        cfg["interview_back_camera"] = bool(iv.get("back_camera", True))
        cfg["interview_cutaways"] = bool(cfg.get("interview_cutaways", True))
        cfg["interview_target_min"] = float(iv.get("minutes", 15) or 0)
        cfg["interview_my_voice"] = bool(iv.get("my_voice", False))   # owner, 2026-11-09: narration in your own voice, US accent
        work = j.dir / "iwork"
        name = re.sub(r"[^A-Za-z0-9]+", "_", src.stem).strip("_").lower()[:40] or "interview"
        j.save(stage="interview", prog={"out": "short", "stage": "interview", "n": 0, "of": 0})
        log("== interview ==")
        gpu_lock.acquire(desc=f"job:{j.dir.name}:interview")
        try: interview.build(cfg, src, work, iv.get("context", ""), log, name=name, extras=iv.get("extras") or None)
        finally: gpu_lock.release()
        outs = interview_edit.adopt(j.dir, {"short": work / f"{name}_short_parts.json", "long": work / f"{name}_documentary_parts.json"}, log)
        if not outs: raise RuntimeError("the interview edit made no video")
        try: title = json.loads((work / "result.json").read_text(encoding="utf-8")).get("title", "")
        except (OSError, ValueError): title = ""
        try: title = json.loads((j.dir / "iedit" / "long.json").read_text(encoding="utf-8")).get("title") or title
        except (OSError, ValueError): pass
        j.save(status="finished", stage="done", done=["interview"], title=title or src.stem, output=outs.get("long"), short_output=outs.get("short"),
               edit_target="short" if outs.get("short") else "long", prog={"out": "short", "stage": "done", "n": 0, "of": 0})
        log("Finished.")
        _backup(j, log)

    def approve(self, jid):
        j = self.job(jid); s = j.state
        if s.get("status") == "awaiting_review":
            d = s.get("done", []); d.append("review"); j.save(done=d, status="queued"); j.log("Script approved"); self._enqueue(jid)
    def continue_visuals(self, jid):
        """Visual review finished (every beat decided): render."""
        from . import review
        j = self.job(jid); review.close(j.dir)
        d = j.state.get("done", [])
        if "short_review" not in d: d.append("short_review")
        j.save(done=d, status="queued"); j.log("Visual review done; rendering"); self._enqueue(jid)

    def rerender(self, jid, target="", refresh_fallbacks=False, editor_owned=False):
        """Full re-render on request (post-render edits are kept: Shorts from the review decisions, long videos from edit_clip).
        A job with both outputs re-renders the one being edited (edit_target), or `target` ("short" | "long").
        refresh_fallbacks (explainer): shots that fell to a headline text card (e.g. the script AI was unreachable) go down the
        visual ladder again (graphics -> simulation -> illustration -> headline), and caption emoji that weren't picked are picked
        again, before the explainer is rendered."""
        j = self.job(jid); s = j.state
        target = target or ("long" if s.get("edit_target") == "long" or refresh_fallbacks else "")
        st = "assemble" if (target == "long" and s.get("output")) or not s.get("short_output") else "short_render"
        if refresh_fallbacks and st == "assemble": j.save(refresh_fallbacks=True)
        if st == "assemble":
            for p in (j.dir / "build").glob("sec_*.mp4"): p.unlink(missing_ok=True)
        d = [x for x in j.state.get("done", []) if x != st]
        shutil.rmtree(j.dir / "edit" / "history", ignore_errors=True)   # step-by-step undo can't cross a full re-render
        if editor_owned:
            j.save(editor_owned=True)
        j.save(done=d, status="queued"); j.log("Full re-render requested"); self._enqueue(jid)

    def resume(self, jid):
        j = self.job(jid); self.cancel.discard(jid)
        was = j.state.get("pause") if j.state.get("status") == "paused" else None
        j.save(status="queued", error="", pause=None, pause_req=False, cancel_req=False, cancelled=False); j.log("Resumed"); self._enqueue(jid)
        if was: debug.trace(j.dir, {"ev": "resume", "from": was.get("label", "")})

    def request_pause(self, jid):
        """'Pause now': stop at the next safe point (never inside a render or a generation)."""
        j = self.job(jid)
        if j.state.get("status") not in ("running", "queued"): return False
        j.save(pause_req=True); j.log("Pause requested: stopping at the next safe point"); return True

    def set_debug(self, jid, on=None, bps=None, bps_off=None):
        j = self.job(jid); d = j.state.get("debug") or {"on": False, "bps": [], "bps_off": False, "checked": [], "chat": []}
        s = j.state; p = s.get("pause") or {}
        where = f"Beat {p['n']}" if p.get("n") else (s.get("stage") or "")
        if on is not None and bool(on) != bool(d.get("on")):
            d["on"] = bool(on); j.save(debug=d)
            if on and not s.get("trace"): j.save(trace=True)
            debug.trace(j.dir, {"ev": "debug " + ("on" if on else "off"), "at": where, "status": s.get("status")}, force=bool(on))
            j.log(f"Debug mode {'on' if on else 'off'} for the rest of this run")
        if bps is not None:
            d["bps"] = list(bps); j.save(debug=d); debug.trace(j.dir, {"ev": "breakpoints", "list": "; ".join(bps) or "none"})
        if bps_off is not None:
            d["bps_off"] = bool(bps_off); j.save(debug=d); debug.trace(j.dir, {"ev": "breakpoints " + ("disabled" if bps_off else "enabled"), "at": where})
        debug.render_md(j.dir)
        return j.state.get("debug")

    def abort(self, jid):
        j = self.job(jid)
        if j.state.get("status") in ("running", "queued"): self.stop(jid); return
        j.save(status="stopped", pause=None, pause_req=False); j.log("Aborted"); debug.trace(j.dir, {"ev": "abort"}); debug.render_md(j.dir)
        if getattr(self, "kernel", None) is not None: self.kernel.cancel(jid, "Abort")
    def stop(self, jid): self.cancel.add(jid); self.job(jid).log("Stop requested")   # hard stop (Abort): interrupts WanGP / Remotion

    def _out_of_credit(self, msg):
        """The model provider is out of credit: the running job stops now with that message (owner 2026-12-03)."""
        jid = self.current
        if not jid: return
        j = self.job(jid)
        j.save(error=f"Out of credit: {msg}")
        j.log(f"STOPPED: {msg}")
        self.cancel_job(jid)

    def cancel_job(self, jid):
        """'Stop video': cancel at the next safe point (before a stage, between AI stills, after a beat - never inside a render or
        a generation). State stays on disk; the job ends as "stopped" (cancelled) and Resume continues from where it stopped."""
        j = self.job(jid); st = j.state.get("status")
        if st == "running":
            j.save(pause_req=True, cancel_req=True); j.log("Stop video: stopping at the next safe point (never inside a render or a generation)")
            return "stopping"
        if st in ("queued", "paused", "awaiting_visuals", "awaiting_review", "blocked"):
            j.save(status="stopped", pause=None, pause_req=False, cancel_req=False, cancelled=True); j.log("Cancelled (Stop video). Resume continues from here.")
            if getattr(self, "kernel", None) is not None: self.kernel.cancel(jid, "Stop video")
            return "stopped"
        return st or "unknown"

    def _worker(self):
        while True:
            jid = self.q.get()
            self._run_one(jid)

    # ---- W-010: the scheduler runs the jobs (settings scheduler_on) ------------------------------------------------------
    def _make_kernel(self):
        from . import scheduler
        cfg = config.load()
        k = scheduler.Scheduler(
            owner=f"{os.getpid()}:studio", clock=time.time,
            aging_step_s=float(cfg.get("scheduler_aging_min", 10)) * 60,
            stale_s=float(cfg.get("scheduler_stale_min", cfg.get("stall_quiet_minutes", 90))) * 60,
            metrics_path=self.jobs_dir() / "_scheduler_metrics.jsonl",
            log_tail=self._log_tail, on_stall=self._on_stall, on_report=self._on_stall_report, stall_wait_exit=True)
        gpu_lock.POLL_HOOK = scheduler.heartbeat   # waiting for the GPU is alive, not stalled
        return k

    def _submit(self, jid):
        from . import scheduler
        s = self.job(jid).state
        if s.get("status") not in ("queued", "blocked", None):   # a late timer (crash retry) for a job that has moved on
            self.job(jid).log(f"Scheduler: not queued again - the job is already {s.get('status')}"); return
        try: dl = float(s.get("deadline")) if s.get("deadline") else None
        except (TypeError, ValueError): dl = None
        self.kernel.submit(scheduler.Task(self._job_fn(jid), id=jid, prio=scheduler.job_class(s), deadline=dl, kind="studio",
                                          desc=f"job {jid}", slot="job"), resume=False)

    def _job_fn(self, jid):
        def fn(ctx):
            from . import scheduler
            j = self.job(jid); t = ctx.t
            if t.retries and not t.checkpoint.get("retried"):   # the watchdog's one retry, from where it stopped
                t.checkpoint["retried"] = True
                self.cancel.discard(jid)
                j.save(status="queued", error="", pause=None, pause_req=False, cancel_req=False, cancelled=False)
                j.log("WATCHDOG: retrying once from where it stopped (finished stages, beats and segments are kept)")
            if j.state.get("status") == "blocked": j.save(status="queued", blocked=None)
            def hb():
                try: ctx.heartbeat()
                except scheduler.Stalled: pass
            _HEARTBEAT[j.dir.name] = hb
            try: self._run_one(jid)
            finally: _HEARTBEAT.pop(j.dir.name, None)
            st = self.job(jid).state
            by = self._yielding.pop(jid, None)
            if by and st.get("status") == "queued": raise scheduler.Preempted(by)
            if st.get("status") == "blocked":
                b = st.get("blocked") or {}
                ctx.block(b.get("reason") or "waiting", ready_when=self._ready_check(jid, b),
                          check_every=float(b.get("check_every") or 30))
            return st.get("status")
        return fn

    def _ready_check(self, jid, b):
        """-> a cheap check of what a blocked job waits for (run on a timer)."""
        if b.get("check") == "koda":
            j = self.job(jid)
            def ready():
                from . import conveyor
                return conveyor.come_back_ready(config.load(), j.dir, j.plan() or {})
            return ready
        return None   # unknown wait: delivered after check_every

    def _log_tail(self, t):
        try:
            with open(self.jobs_dir() / t.id / "log.txt", "rb") as f:
                f.seek(0, 2); f.seek(max(0, f.tell() - 2000)); return f.read().decode("utf-8", "replace")
        except OSError: return ""

    def _on_stall(self, t):
        """Watchdog: no log line for scheduler_stale_min. The tail is kept, the job stops at its next safe point (hard stop
        after stall_kill_minutes), and the scheduler retries it once from there when that run has ended."""
        jid = t.id; j = self.job(jid)
        try: (j.dir / "scheduler_stall.txt").write_text(getattr(t, "stall_tail", ""), encoding="utf-8")
        except OSError: pass
        j.log(f"WATCHDOG: no progress for {getattr(t, 'stall_quiet', 0) / 60:.0f} min; log tail kept in scheduler_stall.txt. "
              "Stopping at the next safe point, then one retry from where it stopped")
        self.cancel_job(jid)
        kill = float(config.load().get("stall_kill_minutes", 10)) * 60
        def hard(run=t.runs):   # only the stalled run, never the retry that follows it
            if self.current == jid and t.state == "stalled" and t.runs == run: self.stop(jid)
        threading.Timer(kill, hard).start()

    def _on_stall_report(self, t, text):
        j = self.job(t.id)
        j.save(status="error", error="Stalled twice (watchdog); see scheduler_stall.txt")
        j.log("WATCHDOG: stalled again after its retry; kept as failed for the fix. Resume continues from here")
        try:
            from . import revisit
            revisit.plant(j.dir, stage=j.state.get("stage") or "", rung="watchdog", failure_class="stall_twice", reason=text[:300])
        except Exception: pass

    def _run_one(self, jid):
            try: self._run(jid)
            except Exception as e:
                j = self.job(jid); tb = traceback.format_exc(); j.log("ERROR: " + str(e)); j.log(tb[-1500:])
                # owner 2026-12-14: "upon crash save system state, fix the bug, don't wait for me. resume." Every stage (not only
                # the render stages) is retried from where it stopped: finished stages are skipped and each stage reuses what it
                # already made (script, prompts, pictures, voice-over). The crash is snapshotted for the fix first.
                stg = j.state.get("stage") or ""
                n = int(j.state.get("auto_retries", 0)) if j.state.get("retry_stage") == stg else 0   # 3 tries per stage
                hard = jid in self.cancel and "cancelled" in str(e)
                if not hard:
                    try: crash_snapshot(j, stg, e, tb, n, self.jobs_dir())
                    except Exception as e_: j.log(f"  crash snapshot not saved ({str(e_)[:120]})")
                if hard:   # hard stop (Abort) interrupted a step: stopped, not an error
                    self.cancel.discard(jid); j.save(status="stopped", cancelled=True); j.log("Stopped")
                    finish_partial(j, config.load(), j.log)
                elif isinstance(e, CODE_BUGS):   # Tariq 2026-12-22: a technical error is FAILED at once, loudly - a missing
                    # method (W-011 qsize) or a bad call fails the same way on every retry
                    j.save(status="error", error=f"Technical error at '{stg or 'start'}': {type(e).__name__}: {str(e)[:400]}")
                    j.log(f"FAILED (technical error, not retried) at '{stg or 'start'}': {type(e).__name__}: {str(e)[:300]}")
                    try:
                        from . import revisit
                        revisit.plant(j.dir, stage=stg, rung="crash", failure_class="code_bug", reason=f"{type(e).__name__}: {str(e)[:200]}")
                    except Exception as e_: j.log(f"  revisit not planted ({str(e_)[:100]})")
                elif n < 3 and jid not in self.cancel and not needs_owner(e):
                    j.save(status="queued", error="", auto_retries=n + 1, retry_stage=stg)
                    j.log(f"Crashed at {stg or 'start'}: state saved; retrying automatically in 60s from this stage "
                          f"(attempt {n + 1} of 3); finished work is kept")
                    threading.Timer(60, lambda jid=jid: self._enqueue(jid)).start()
                else:
                    j.save(status="error", error=str(e)[:500])
                    if not hard and not needs_owner(e):
                        j.log("Still crashing after 3 tries at this stage: kept as failed for the fix; Resume continues from here"
                              + ("" if j.state.get("crash_resumed") else "; the idle watchdog resumes it once more after a cool-down"))
                        try:   # spec 12-19 item 5: a crash loop is FLAGGED, never a silent failed job
                            from . import revisit
                            revisit.plant(j.dir, stage=stg, rung="crash", failure_class="crash_loop",
                                          reason=f"crash loop at {stg}: {str(e)[:200]}")
                        except Exception: pass
            finally:
                self.current = None
                try:   # a job never leaves an on-demand WanGP holding VRAM (error, cancel or success)
                    from . import wangp as _wangp; _wangp.release(print, "job ended")
                except Exception: pass
                try:   # owner, 2026-11-19: models never stay loaded after use (captions Whisper, depth, background removal)
                    from . import captions as _cap, depth as _depth
                    _cap.release(); _depth.release(); import gc; gc.collect()
                except Exception: pass
                try:
                    gpu_lock.release()
                except Exception:
                    pass

    # ---- YouTube transcripts without hammering YouTube: reuse what we have, respect a cooldown after a block
    YT_COOLDOWN = 30 * 60

    def _preempted(self, j, jid, info, log):
        """W-010 context switch: the GPU is let go (the worker's finally releases it), the job goes back in the queue with its
        place kept by priority; finished work is reused on resume."""
        from . import scheduler
        n = int(j.state.get("preemptions") or 0) + 1
        j.save(status="queued", pause=None, pause_req=False, preemptions=n,
               preempted={"stage": info.get("stage"), "by": info.get("by"), "t": info.get("t")})
        log(f"{info['label']} before {info.get('stage')}: GPU handed over at a safe point; this job resumes from here "
            f"automatically (finished stages, beats and segments are kept; preemption {n})")
        try: debug.trace(j.dir, {"ev": "preempt", "by": info.get("by"), "where": info.get("stage")})
        except Exception: pass
        if getattr(self, "kernel", None) is None:   # on the kernel the preemption is recorded (and counted) by the kernel
            scheduler.metric_line(self.jobs_dir() / "_scheduler_metrics.jsonl",
                                  {"t": round(time.time(), 3), "ev": "preempt", "task": jid, "kind": "studio",
                                   "prio": info.get("prio"), "by": info.get("by"), "stage": info.get("stage")})
        try: gpu_lock.release_all()
        except Exception: pass
        if getattr(self, "kernel", None) is not None: self._yielding[jid] = info.get("by") or "a more urgent job"
        else: self._enqueue(jid)

    def _yt_block_file(self): return self.jobs_dir() / "_youtube_blocked.json"

    def _youtube_transcript(self, j, s, log):
        src = j.dir / "src"; src.mkdir(exist_ok=True)
        man, tf, mf = src / "transcript_manual.txt", src / "transcript.txt", src / "meta.json"
        vid = transcript.video_id(s["url"])
        def meta_from_elsewhere():
            if mf.exists():
                m = json.loads(mf.read_text(encoding="utf-8"))
                if m.get("title") and m.get("title") != "Pasted transcript": return m
            for d in self.jobs_dir().iterdir():   # another job of the same video
                o = d / "src" / "meta.json"
                if d != j.dir and o.exists():
                    try:
                        m = json.loads(o.read_text(encoding="utf-8"))
                        if vid and m.get("id") == vid: return m
                    except Exception: pass
            return None
        # 1) a pasted transcript always wins; metadata from an earlier attempt / another job, else one light YouTube call
        if man.exists():
            text = man.read_text(encoding="utf-8"); meta = meta_from_elsewhere()
            if not meta:
                try: meta = transcript.meta_only(s["url"], src)
                except Exception as e:
                    log(f"  (couldn't get the video's title from YouTube: {str(e)[:100]}); using a placeholder")
                    meta = {"id": vid, "title": "Pasted transcript", "webpage_url": s.get("url", "")}
            mf.write_text(json.dumps(meta, indent=1), encoding="utf-8"); tf.write_text(text, encoding="utf-8")
            log(f"Transcript: {len(text.split())} words (pasted)"); return meta, text
        # 2) already fetched in an earlier attempt of this job
        if tf.exists() and len(tf.read_text(encoding="utf-8").split()) > 100 and meta_from_elsewhere():
            text = tf.read_text(encoding="utf-8"); log(f"Transcript: reusing the one already fetched ({len(text.split())} words)")
            return meta_from_elsewhere(), text
        # 3) another job already has this video's transcript
        if vid:
            for d in sorted(self.jobs_dir().iterdir(), key=lambda x: ((x / "src" / "source_cues.json").exists(), x.name), reverse=True):   # jobs with timed cues first
                o, om = d / "src" / "transcript.txt", d / "src" / "meta.json"
                if d == j.dir or not (o.exists() and om.exists()): continue
                try: m = json.loads(om.read_text(encoding="utf-8"))
                except Exception: continue
                if m.get("id") == vid and len(o.read_text(encoding="utf-8").split()) > 100:
                    text = o.read_text(encoding="utf-8"); tf.write_text(text, encoding="utf-8"); mf.write_text(json.dumps(m, indent=1), encoding="utf-8")
                    if (d / "src" / "source_cues.json").exists():   # the timed captions too: the Source Clip rung needs them
                        shutil.copy2(d / "src" / "source_cues.json", tf.parent / "source_cues.json")
                    log(f"Transcript: reusing the transcript of the same video from job {d.name} ({len(text.split())} words); YouTube not contacted")
                    return m, text
        # 4) YouTube refused caption files recently: don't ask for one again yet; transcribe the audio here instead
        bf = self._yt_block_file(); captions_ok = True
        if bf.exists():
            try: captions_ok = json.loads(bf.read_text(encoding="utf-8")).get("until", 0) <= time.time()
            except Exception: captions_ok = True
        # 5) fetch; a refused caption file starts the cooldown (and this job carries on from the audio)
        try:
            meta, text = transcript.fetch(s["url"], src, log, captions=captions_ok)
        except RuntimeError as e:
            if "blocking or rate-limiting" in str(e):   # the video itself (details or audio) was refused: nothing to work from
                until = time.time() + self.YT_COOLDOWN
                bf.write_text(json.dumps({"until": until, "why": str(e)[:200]}), encoding="utf-8")
                at = datetime.datetime.fromtimestamp(until).strftime("%H:%M")
                raise RuntimeError(f"YouTube blocked this PC ({str(e).split('(')[1].split(')')[0] if '(' in str(e) else 'rate limit'}). "
                                   f"Try again after {at} (about {self.YT_COOLDOWN // 60} min), or paste the transcript into this job (Paste transcript, below).")
            raise
        if meta.pop("captions_blocked", False):
            bf.write_text(json.dumps({"until": time.time() + self.YT_COOLDOWN, "why": "caption file refused"}), encoding="utf-8")
            (src / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
        return meta, text

    def set_transcript(self, jid, text):
        j = self.job(jid); (j.dir / "src").mkdir(exist_ok=True)
        (j.dir / "src" / "transcript_manual.txt").write_text(text, encoding="utf-8")
        j.log(f"Transcript pasted ({len(text.split())} words)")
        if j.state.get("status") in ("error", "stopped"): self.resume(jid)

    def _run(self, jid):
        j = self.job(jid); s = j.state; cfg = config.load()
        te = s.get("tts_engine")
        if te in ("kokoro", "wanGP", "my_original", "my_american"):
            cfg["tts_engine"] = "kokoro" if te == "wanGP" else te   # legacy wanGP jobs read as Kokoro chain
        if s.get("kokoro_voice"): cfg["kokoro_voice"] = s["kokoro_voice"]   # picked by subject once (tts.pick_voice), kept on resume
        cfg["length_flex"] = bool(s.get("length_flex", True))
        cfg["own_source"] = bool(s.get("own_source"))   # the owner's own video: no credit, no attribution, footage used freely   # the job's own "may go longer when essential"
        if s.get("audience") in writer.AUDIENCE: cfg["audience"] = s["audience"]; cfg["_audience_from"] = "job"   # the job's own audience (script prompts)
        if s.get("cancelled") and s.get("status") == "stopped": return   # cancelled while it waited in the queue
        self.current = jid
        try:   # owner 2026-12-10: a stock-search block lasts for the job it happened in, never into the next one
            from . import web_stock
            web_stock.reset()
        except Exception:
            pass
        stop = lambda: jid in self.cancel
        wg = WanGP(cfg); log = j.log
        try:
            from . import explainer as _ex; _ex.sweep_render_leftovers(log=log)   # owner 2026-12-05: render leftovers filled C:
        except Exception: pass
        j.save(status="running", error="", run_started=time.time())   # owner 2026-12-04: the page shows how long it has run
        dbg = debug.Debugger(j, log)
        try:
            if s.get("kind") == "interview": self._interview(j, s, cfg, log)
            else:
                try: self._stages(j, s, cfg, wg, log, stop, dbg, jid)
                finally: join_side(jid, log)
        except debug.Paused as p:
            info = p.info
            if info.get("kind") == "preempt" and not j.state.get("cancel_req"):
                self._preempted(j, jid, info, log); return
            if info.get("kind") == "blocked" and not j.state.get("cancel_req"):   # W-010: wait without holding the job slot
                j.save(status="blocked", pause=None, pause_req=False,
                       blocked={"reason": info.get("reason") or "waiting", "since": time.time(), "check": info.get("check"),
                                "check_every": info.get("check_every"), "stage": info.get("stage")})
                log(info.get("label") or "Blocked"); debug.trace(j.dir, {"ev": "blocked", "reason": info.get("reason")})
                try: gpu_lock.release_all()
                except Exception: pass
                return
            if j.state.get("cancel_req"):   # Stop video reached its safe point
                where = f"Beat {info['n']}" if info.get("n") else (info.get("where") or j.state.get("stage") or "")
                j.save(status="stopped", pause=None, pause_req=False, cancel_req=False, cancelled=True)
                log(f"Cancelled at a safe point ({where}). Finished work is kept; Resume continues from here.")
                debug.trace(j.dir, {"ev": "cancel", "at": where}); return
            if info.get("stage") is None: info["stage"] = j.state.get("stage")
            sd = j.dir / "short"
            if (sd / "timings.json").exists() and (sd / "stock" / "pick.json").exists() and j.short_plan():
                beats = [info["beat"]] if info.get("beat") else list(debug.chains(j.dir))
                if beats:
                    try:
                        from . import review
                        review.collect(j.dir, j.short_plan(), cfg, log, s.get("visual_review", "auto"), debug_beats=beats)
                    except Exception as e: log(f"  couldn't gather this beat's treatments ({str(e)[:150]})")
            j.save(status="paused", pause=info, pause_req=False)
            log(info["label"] + (f" at Beat {info['n']}" if info.get("n") else f" before {info.get('where')}") + ". Press Continue to go on.")
            debug.trace(j.dir, {"ev": "pause", "label": info["label"], "beat": info.get("n"), "where": info.get("where")}, force=True)
            debug.render_md(j.dir)

    def _stages(self, j, s, cfg, wg, log, stop, dbg, jid, only=None):
        """only: the stages this call runs - the Short's side thread (PAR_SHORT); None = the job's own loop."""
        mode = s.get("mode", "long")
        side = only is not None
        if not side: _PAR[jid] = {"thread": None, "err": []}
        par = _PAR.get(jid) or {"thread": None, "err": []}
        gpu_held = False
        gpu_lock.set_yield(None)
        if not side:   # Dot's spec B (2026-12-30): GPU wait and hold go to build/timing.jsonl for the waterfall
            from . import timing
            gpu_lock.TIMING_HOOK = timing.hook_for(j.dir)

        def release_gpu():
            nonlocal gpu_held
            if gpu_held:
                gpu_lock.release()
                gpu_held = False

        todo = [st for st in stages_for(mode) if st not in j.state.get("done", [])]
        if todo and todo[0] not in ("short_render", "assemble") and not side:   # a re-render of a finished job needs no rung
            # owner 2026-12-06: every rung checked before the pipeline starts; a failure stops it with the fix (no silent skips)
            from . import precheck
            bad = None
            if _sched_on(cfg):   # W-010: a resume after a context switch reuses this job's fresh precheck (it took ~4 min)
                bad = precheck.recent(j.dir, float(cfg.get("scheduler_precheck_reuse_min", 30)) * 60, log)
            if bad is None: bad = precheck.run(cfg, j.dir, log)
            stop_rows = [r for r in bad if precheck.fatal(r)]
            if stop_rows:   # owner 2026-12-07: only a missing script key / full disk pauses; a failed rung is skipped
                raise debug.Paused({"kind": "precheck", "where": "precheck", "stage": todo[0],
                                    "label": "Precheck failed: " + "; ".join(f"{r['rung']} - {r['fix']}" for r in stop_rows)[:400]})
            off = precheck.skips(bad)
            if off:
                cfg = dict(cfg, **off)
            try:   # Harness rule 9 (owner 12-30): the YouTube drop profile exists and works before every job (repaired here)
                from . import drop_profile
                drop_profile.preflight(cfg, log)
            except Exception as e: log(f"YouTube drop profile check skipped ({str(e)[:100]})")
        if s.get("url") and not side:   # owner 2026-12-03: the whole YouTube source, fetched once in the background for local clips
            from . import source_visuals
            source_visuals.start_full_download(j.dir, s["url"], log, cfg)
        for st in stages_for(mode):
            if st in j.state.get("done", []): continue
            if side and st not in only: continue
            if not side and par["thread"] is not None and st in PAR_SHORT: continue   # the side thread has these
            if (not side and st in PAR_SHORT and mode == "both" and cfg.get("parallel_short", True) and not s.get("smoke")
                    and {"script", "short_script", "review"} <= set(j.state.get("done", []))):
                # the Short's footage, narration, pictures and render need nothing from the explainer and the explainer nothing
                # from them: from here they run side by side
                release_gpu()
                todo_s = {x for x in PAR_SHORT if x not in j.state.get("done", []) and x in stages_for(mode)}
                par["todo"] = todo_s
                def _side(todo_s=todo_s):
                    sstop = lambda: stop() or par.get("abort", False)   # the explainer failed or stopped: the Short stops too
                    from . import rung_guard   # C1 12-30: the processes this thread starts are recorded, so a bounded stop can end them
                    par["tid"] = threading.get_ident()
                    with rung_guard._WLOCK: rung_guard._WATCH[par["tid"]] = []
                    try: self._stages(j, s, dict(cfg), wg, log, sstop, dbg, jid, only=todo_s)
                    except BaseException as e_: par["err"].append(e_)
                    finally:
                        with rung_guard._WLOCK:
                            rung_guard._WATCH.pop(par["tid"], None); rung_guard._ABANDONED.discard(par["tid"])
                        try: gpu_lock.release_all()
                        except Exception: pass
                par["thread"] = threading.Thread(target=contextvars.copy_context().run, args=(_side,), daemon=True, name=f"short-side-{jid}")
                log(f"The Short runs beside the explainer from here ({', '.join(x for x in STAGES if x in todo_s)})")
                par["thread"].start()
                continue
            if st in ("short_stock", "broll") and s.get("url"):
                from . import source_visuals
                source_visuals.wait_full_download(j.dir, log, float(cfg.get("source_download_wait_min", 10)))

            gpu_lock.set_yield(None)   # GPU-light lasts one stage
            if gpu_held and not gpu_lock.held_by_me():   # a stage handed the GPU back (the conveyor's Flow wait) and lost it
                gpu_held = False
            if gpu_held and st not in GPU_STAGES:
                release_gpu()
            if gpu_held and par["thread"] is not None and (par.get("want", set()) | gpu_lock.LOCAL_WANT) - {threading.get_ident()}:
                # the Short and the explainer side by side: a thread holds the GPU across its GPU stages, so at every stage
                # boundary it hands the GPU over when this job's other video is waiting for it (they take turns, stage by stage)
                release_gpu(); time.sleep(1.0)

            if stop():
                release_gpu()
                if side: return   # the job's own loop stops the job
                j.save(status="stopped"); log("Stopped"); self.cancel.discard(jid); finish_partial(j, cfg, log); return

            if st in GPU_STAGES:
                if self.live and not j.state.get("editor_owned"):
                    if self._wait_editor_reservation(j, s, log, jid):
                        release_gpu()
                        return
                # owner 2027-01-01 postmortem (nickel job): the Short's pre-render (Remotion pieces, ANGLE: light on the GPU)
                # held the lock 54 min while the explainer's presenter waited 35 min. While both cuts of the job are in flight
                # the pre-renders run beside the other cut's GPU stage without the lock (and hand a held lock back).
                share = (st in SHARE_GPU_STAGES and cfg.get("premake_share_gpu", True) and par.get("thread") is not None
                         and par["thread"].is_alive())
                if share:
                    if gpu_held:
                        release_gpu()
                    log(f"{st}: runs beside this job's other cut without holding the GPU (Remotion pieces)")
                if not gpu_held and not share:
                    light = (st in GPU_LIGHT and cfg.get("gpu_light_on", True)
                             and (st != "broll" or _conveyed(j, cfg))
                             and (st != "short_fallback" or _director_short(j, cfg)))
                    wait_s = float(cfg.get("gpu_light_wait_s", 20))
                    told = []

                    def _waiting(m, st=st):
                        if not told: told.append(1); log(f"Waiting: GPU busy ({(m or {}).get('desc') or 'another job'}) before {st}")
                    if (not light and mode != "short" and st in ("charts", "voice") and "broll" not in j.state.get("done", [])
                            and gpu_lock.busy_elsewhere()):
                        try:   # owner 2026-12-14: the web picture plan (stock, Flow batch, Koda) starts while we wait for the GPU
                            from . import conveyor as _conv
                            if _conv.on(cfg):
                                log("GPU busy elsewhere: the picture plan starts now, while this job waits for the GPU")
                                gpu_lock.set_yield(wait_s)   # its vision checks defer to the conveyor's own check (review VS-001)
                                try: _conv.start(cfg, j.dir, j.plan(), log, stop)
                                finally: gpu_lock.set_yield(None)
                        except Exception as e_: log(f"  early picture plan skipped ({str(e_)[:120]})")
                    _pr = {}
                    if not light and _sched_on(cfg):   # W-010: post this wait on the GPU want board; a more urgent waiter goes first
                        from . import scheduler as _sch
                        _pr = {"prio": _sch.job_class(j.state)}
                        _sch.vram_admit(float(cfg.get("scheduler_vram_min_gb", 6)), float(cfg.get("scheduler_vram_wait_s", 120)), log)
                    _me = threading.get_ident()
                    if not light: par.setdefault("want", set()).add(_me); gpu_lock.LOCAL_WANT.add(_me)
                    try: _got = gpu_lock.acquire(desc=f"job:{jid}:{st}", timeout=wait_s if light else None, on_wait=None if light else _waiting, **_pr)
                    finally: par.get("want", set()).discard(_me); gpu_lock.LOCAL_WANT.discard(_me)
                    if _got:
                        gpu_held = True
                    else:
                        b = gpu_lock.busy_elsewhere() or {}
                        log(f"GPU busy ({b.get('desc') or 'another job'}): {st} goes on without it - rungs that need the GPU give up "
                            f"after {wait_s:.0f}s, the next rung runs, and their beats are revisited once this job has the GPU")
                        gpu_lock.set_yield(wait_s)
                    if gpu_held and st.startswith("short_") and "short_fallback" in j.state.get("done", []) and _director_short(j, cfg):
                        from . import director as _dir
                        _todo = _dir.short_revisits(j.dir)
                        if _todo:
                            try: _dir.short_fallback(j.dir, j.short_plan(), cfg, wg, log, stop, only=set(_todo))
                            except Exception as e_:
                                if str(e_) == "cancelled" or type(e_).__name__ == "Paused": raise
                                log(f"Short revisit stopped ({type(e_).__name__}: {str(e_)[:200]}); those beats keep their cards")
                    if gpu_held and mode != "short" and st != "conveyor" and "conveyor" in j.state.get("done", []):
                        from . import conveyor as _conv
                        if _conv.pending_revisits(j.dir):
                            try:
                                _p = j.plan(); _conv.revisit(cfg, j.dir, _p, log, stop, save=j.save_plan); j.save_plan(_p)
                            except Exception as e_:
                                if str(e_) == "cancelled" or type(e_).__name__ == "Paused": raise
                                log(f"Conveyor revisit stopped ({type(e_).__name__}: {str(e_)[:200]}); those beats keep their cards")

            if _sched_on(cfg) and not side: self._preempt_point(j, jid, st, gpu_held, log)
            dbg.manual(st)
            j.save(prog={"out": output_of(st), "stage": st, "n": 0, "of": 0})
            if st == "assemble":   # every picture is in: say where the rung time went and which rungs were switched off
                from . import rung_guard as _rg
                _g = _rg.for_job(j.dir); _sum = _g.summary()
                if _sum: log("Rung time this run: " + _sum + (f"; off: {', '.join(_g.off)}" if _g.off else ""))
            j.save(stage=st); log(f"== {st} ==")
            if st not in ("transcript", "script", "short_script", "review") and not j.state.get("stock_plan_sent"):
                # owner 2026-12-10 ("your first job is planning ... that applies to stock video too"): the plan is done -
                # every beat's stock request goes to Muse in ONE batch now, in the background; the build uses what is back
                j.save(stock_plan_sent=True)
                try:   # owner 2026-12-10: the plan judges every beat first (stock / animate / source / AI); only stock beats go out
                    from . import media_plan
                    media_plan.plan(cfg, j.dir, log)
                except Exception as e_:
                    log(f"Media plan not made ({str(e_)[:100]}); the older ladder order applies")
                # Muse's batch waits for our own plan-stage stock search (after short_stock / in the explainer's broll plan)
                if not {"short_stock", "broll"} & set(stages_for(mode)): _send_plan_batch(j, cfg, log)
            if not cfg.get("own_source") and _owner_channel(j, cfg):   # a source from the owner's own channel is his video
                cfg["own_source"] = True; j.save(own_source=True); log("  the source is from your own channel: treated as your own video")
            if cfg.get("own_source"):
                _mark_own(j, log)
                if cfg.get("legal_sources"):   # owner 2026-12-09: the source rules never apply to his own video - no cap, no PIP
                    _raw = config._raw(); cfg["legal_sources"] = False
                    cfg["source_quotes"] = _raw.get("source_quotes", True); cfg["source_clip_secs"] = _raw.get("source_clip_secs", 8)
            if st == "transcript":
                man = j.dir / "src" / "transcript_manual.txt"
                if not s.get("url"):
                    up = j.dir / "src" / s["upload"] if s.get("upload") else None
                    meta, text = sources.load(j.dir / "src", up, s.get("src_title", ""), s.get("src_credit", ""), log)
                    if not (up and sources.has_video(up)): text = sources.research_brief(cfg, j.dir / "src", text, log, stop, title=s.get("src_title", ""))
                    if up and up.suffix.lower() in (".mov", ".mp4", ".m4v", ".mkv"):   # your own footage: colour it with where it was filmed
                        from . import place
                        pc = place.colour(cfg, up, j.dir / "src", log)
                        if pc: (j.dir / "src" / "place_colour.md").write_text(place.markdown(pc), encoding="utf-8")
                else:
                    meta, text = self._youtube_transcript(j, s, log)
                    if cfg.get("source_video_on", True):   # owner 2026-11-29: the Meta snapshot and own-frame rungs need the video itself
                        transcript.fetch_video(s["url"], j.dir / "src", log, max_h=int(cfg.get("source_video_max_h", 720)),
                                               max_secs=int(cfg.get("source_video_max_secs", 7200)), duration=meta.get("duration"))
                    from . import ytanalysis   # Gemini watches the video: summary, comment verdict + top quotes, commentary
                    try: ytanalysis.analyze(cfg, s["url"], j.dir / "src", log, stop)
                    except Exception as e:
                        if str(e) == "cancelled": raise
                        log(f"  YouTube analysis failed ({str(e)[:120]}); the script uses the transcript only")
                j.save(title=meta.get("title", "") or j.state.get("title", ""))   # never blank a readable title
            elif st == "script":
                start_preflight(cfg, j, log, mode)   # 12-31: beside the script, not after it
                if s.get("provider"): cfg["script_provider"] = s["provider"]
                prov = cfg.get("script_provider", "claude")
                if prov == "claude" and not cfg.get("anthropic_api_key"): raise RuntimeError("Add your Anthropic API key in Settings (or pick another Script AI).")
                if prov in ("zai", "deepseek") and not cfg.get(prov + "_api_key"): raise RuntimeError(f"Add your {prov} API key in Settings (or pick another Script AI).")
                meta = json.loads((j.dir / "src" / "meta.json").read_text(encoding="utf-8"))
                text = (j.dir / "src" / "transcript.txt").read_text(encoding="utf-8")
                _pick_voice(j, cfg, meta, text, log)
                plan = writer.write_plan(cfg, meta, text, s["minutes"], log, stop, j.dir / "src")
                plan = short.verify_quotes(plan, text, log)
                if s.get("canary"): plan = canary_trim(plan, log)
                from . import director
                director.route_plan(j.dir, plan, cfg, log, stop, kind="long")
                j.save_plan(plan)
                if is_generic_pasted_title(j.state.get("title")) and (plan.get("title") or "").strip():
                    j.save(title=plan["title"].strip())
            elif st == "short_script":
                if s.get("provider"): cfg["script_provider"] = s["provider"]
                meta = json.loads((j.dir / "src" / "meta.json").read_text(encoding="utf-8"))
                text = (j.dir / "src" / "transcript.txt").read_text(encoding="utf-8")
                _pick_voice(j, cfg, meta, text, log)   # before the script: its length budget uses the voice's pace
                lp = j.plan()
                sp = short.write_short(cfg, meta, text, s.get("short_secs", 165), mode, lp["title"] if lp else "", log, stop, j.dir / "src",
                                       smoke=bool(s.get("smoke")))
                from . import director
                director.route_plan(j.dir, sp, cfg, log, stop, split=True)
                j.save_short_plan(sp)
                if not lp: j.save(title=sp["title"])
            elif st == "short_review":
                from . import review
                vm = s.get("visual_review", "auto")
                rv, pause = review.collect(j.dir, j.short_plan(), cfg, log, vm)
                if pause:
                    j.save(status="awaiting_visuals")
                    debug.trace(j.dir, {"ev": "pause", "label": "Paused: uncertain about this beat",
                                        "beats": ", ".join(f"Beat {int(b[1:]) + 1}" for b, x in rv["beats"].items() if x.get("uncertain") and not x.get("decision"))})
                    debug.render_md(j.dir)
                    release_gpu()
                    log("Visual review: choose a treatment for each beat on the job page (or Approve all remaining)." if vm == "every" else
                        "Visual review: some beats are uncertain; check them on the job page (or Approve all remaining)."); return
                if rv: review.close(j.dir)
            elif st == "short_premake":   # owner 2026-12-08: every camera move and card of the Short made before its timeline walk
                from . import premake; premake.run_short(j.dir, j.short_plan(), cfg, log, stop)
            elif st in ("short_stock", "short_voice", "short_fallback", "short_render"):
                sp = j.short_plan()
                if st == "short_stock": _asset_preflight(cfg, j, log, mode)
                if st == "short_stock" and not gpu_held:
                    # owner 2026-12-14 (GPU-light): another job holds the GPU - the footage (network + DeepSeek) is searched now
                    # without it, and only the narration waits for the GPU
                    gpu_lock.set_yield(None)
                    short.do_stock(j.dir, sp, cfg, log, stop); _plan_long_stock(j, mode, cfg, log, stop)
                    if "short_voice" not in j.state.get("done", []):
                        log("Footage done while the GPU was busy; the narration waits for the GPU")
                        _me = threading.get_ident(); par.setdefault("want", set()).add(_me); gpu_lock.LOCAL_WANT.add(_me)
                        try: gpu_lock.acquire(desc=f"job:{jid}:short_voice",
                                              on_wait=lambda m: log(f"Waiting: GPU busy ({(m or {}).get('desc') or 'another job'}) before the narration"))
                        finally: par.get("want", set()).discard(_me); gpu_lock.LOCAL_WANT.discard(_me)
                        gpu_held = True
                        _need_tts(wg, cfg); short.do_voice(j.dir, sp, _keep_vs(j, cfg, mode), wg, log, stop)
                        j.mark_done("short_voice")
                elif st == "short_stock":
                    from . import tts
                    kok = tts.is_local(cfg)
                    if "short_voice" not in j.state.get("done", []) and (kok or wg.alive()):
                        # footage (network + DeepSeek + a little GPU) and narration (GPU) run side by side
                        errs = []
                        def _stock():
                            try: short.do_stock(j.dir, sp, cfg, log, stop); _plan_long_stock(j, mode, cfg, log, stop)
                            except Exception as e: errs.append(e)
                        th = threading.Thread(target=_stock, daemon=True); th.start()
                        log("Footage and narration run in parallel")
                        try: short.do_voice(j.dir, sp, _keep_vs(j, cfg, mode), wg, log, stop)
                        finally: th.join()   # never leave footage running into a retry
                        j.mark_done("short_voice")
                        if errs: raise errs[0]
                    else: short.do_stock(j.dir, sp, cfg, log, stop); _plan_long_stock(j, mode, cfg, log, stop)
                elif st == "short_voice": _need_tts(wg, cfg); short.do_voice(j.dir, sp, _keep_vs(j, cfg, mode), wg, log, stop)
                elif st == "short_fallback":
                    from . import talkinghead
                    if s.get("presenter") and talkinghead.enabled(cfg): talkinghead.early(j.dir, cfg, log)   # first claim on HF GPU time
                    if not wg.alive(): log("WanGP is not running: fallback beats get map/headline graphics instead of AI stills")
                    short.do_fallback(j.dir, sp, cfg, wg, log, stop, full=s.get("visual_review") == "every", dbg=dbg)
                else:
                    meta = json.loads((j.dir / "src" / "meta.json").read_text(encoding="utf-8"))
                    # owner, 2026-11-20: the Short is announced (short_output) only AFTER its music is in - announced first, the job page's
                    # player opened it at once and Windows refused the music swap (two Shorts went out silent)
                    out = short.do_render(j.dir, sp, cfg, meta, log, stop)
                    from . import music
                    if not s.get("smoke") or cfg.get("music_in_smoke", False): music.mix(out, cfg, log, music.hook_secs_short(j.dir), seed=jid, kind="short", timeline=j.dir / "short" / "public" / "teaser.json", text=sp.get("title", "") + ": " + " ".join(x["vo"] for x in sp["sections"]))   # hook cue + ducked bed (your tracks)
                    _hook_post(j, sp, "short", out, None, log)
                    from . import talkinghead
                    if s.get("presenter") and talkinghead.enabled(cfg):   # talking head over the hook (Hugging Face; optional, never fails the job)
                        out = talkinghead.overlay_short(j.dir, sp, cfg, out, log)
                    teaser = json.loads((j.dir / "short" / "public" / "teaser.json").read_text(encoding="utf-8"))
                    short.assert_short_mp4(out, teaser.get("total") or 0, log=log)
                    j.save(short_output=str(out))
                    from . import capcut
                    if capcut.enabled(cfg) and capcut.pending(j.dir):   # ladder v2 rung 7: one CapCut session per video (off by default)
                        out = capcut.run(cfg, j.dir, out, sp, log)
                        try:
                            if json.loads((j.dir / "short" / "capcut" / "capcut.json").read_text(encoding="utf-8")).get("ok"):
                                from . import edit; edit.ensure_keyframes(j.dir, log)   # the replaced file needs its beat keyframes again
                        except Exception as e: log(f"  couldn't prepare the CapCut version for editing ({str(e)[:120]})")
                    _length_check(j, out, sp.get("target_secs") or s.get("short_secs"), "Short", log)
                    from . import thumb916, review
                    try: j.save(thumbnail=str(thumb916.make(j.dir, sp, cfg, log)))
                    except Exception as e: log(f"  thumbnail failed ({str(e)[:200]})")
                    try: review.prune(j.dir, log, full=False)
                    except Exception as e: log(f"  pruning failed ({str(e)[:120]})")
            elif st == "review":
                qs = [q for p in (j.plan(), j.short_plan()) if p for q in p.get("questions", [])]
                if not s.get("auto_approve", True):
                    release_gpu()
                    j.save(status="awaiting_review"); log("Script ready for review. Edit if you like, then press Approve."); return
                if qs and cfg.get("pause_on_questions", False):
                    release_gpu()
                    j.save(status="awaiting_review"); log(f"Fact-check raised {len(qs)} question(s); paused for review (setting: pause on fact-check questions)."); return
                if qs: log(f"Fact-check raised {len(qs)} question(s); continuing (review is skipped by default):")
                for q in qs[:8]: log("  ? " + q[:200])
            else:
                plan = j.plan()
                if st in ("presenter", "motion", "stills", "premake") and not _conveyed(j, cfg) \
                        and not j.state.get("legacy_broll_done") and "broll" not in j.state.get("done", []):
                    _legacy_broll(j, plan, cfg, wg, log, stop, dbg); plan = j.plan()   # pictures first, then premake (12-25)
                if st == "charts":
                    _asset_preflight(cfg, j, log, mode)
                    render.do_charts(j.dir, plan, cfg, log)
                elif st == "voice":
                    try:   # owner 2026-12-10 (plan item 10): the web picture rungs work while the narrator reads
                        from . import conveyor
                        if conveyor.on(cfg) and "broll" not in j.state.get("done", []):   # owner 2026-12-12: the bulk pool instead
                            conveyor.start(cfg, j.dir, plan, log, stop)
                        else:
                            from . import prefetch
                            prefetch.start(j.dir, plan, cfg, log, stop)
                    except Exception as e: log(f"  pictures beside narration skipped ({str(e)[:120]})")
                    _need_tts(wg, cfg); render.do_voice(j.dir, plan, cfg, wg, log, stop)
                elif st == "captions":
                    if s.get("captions", True):
                        from . import captions as C
                        for sec in plan["sections"]:
                            if stop(): raise RuntimeError("cancelled")
                            caps = C.build_section(cfg, j.dir, sec["id"], sec["vo"], log)
                            log(f"Captions {sec['id']}: {len(caps)} lines, {sum(1 for c in caps if c.get('emoji_png'))} icons")
                elif st == "presenter":
                    if s.get("presenter", False):
                        # optional feature: a WanGP outage (or any presenter failure) skips the presenter, never the job
                        try:
                            _need_wangp(wg); render.do_presenter(j.dir, plan, cfg, wg, log, stop)
                        except Exception as e:
                            if str(e) == "cancelled" or type(e).__name__ == "Paused": raise
                            log(f"On-screen presenter skipped ({type(e).__name__}: {' '.join(str(e).split())[:300]}); "
                                "the explainer continues without it")
                            s["presenter"] = False; j.save(presenter=False)
                elif st == "conveyor":   # owner 2026-12-12: every picture beat made, checked, rendered and locked here
                    from . import conveyor
                    if conveyor.on(cfg) and "broll" not in j.state.get("done", []):
                        try:
                            conveyor.run(cfg, j.dir, plan, log, stop, save=j.save_plan)
                        except Exception as e:
                            if str(e) == "cancelled" or type(e).__name__ == "Paused": raise
                            log(f"Conveyor stopped ({type(e).__name__}: {' '.join(str(e).split())[:300]}); the B-roll walk makes "
                                "the beats it did not lock")
                            j.save(conveyor_failed=True)
                        j.save_plan(plan)
                    else:
                        log("Conveyor: off for this job (conveyor_on is off, or its B-roll was already made); the B-roll walk runs")
                elif st == "broll" and _conveyed(j, cfg):   # owner 2026-12-12: "The B-roll stage should take 0 minutes (just a file check)"
                    from . import conveyor
                    conveyor.check_files(j.dir, plan, log)
                    _premake_check(j, log)
                elif st == "broll" and j.state.get("legacy_broll_done"):
                    log("B-roll: pictures were fetched before premake (the conveyor did not run); file check only")
                    _premake_check(j, log)
                elif st == "broll":
                    _legacy_broll(j, plan, cfg, wg, log, stop, dbg)
                elif st in ("motion", "stills") and _conveyed(j, cfg):
                    log(f"{st.capitalize()}: nothing to make - the conveyor locked every picture beat as a finished clip")
                elif st == "motion":
                    if any(v["type"] == "motion" and not v.get("stock") for x in plan["sections"] for v in x["visuals"]): _want_wangp(wg, cfg, log)
                    render.do_motion(j.dir, plan, cfg, wg, log, stop); j.save_plan(plan)
                elif st == "stills":
                    if any(v["type"] == "still" and not v.get("stock") for x in plan["sections"] for v in x["visuals"]): _want_wangp(wg, cfg, log)
                    render.do_stills(j.dir, plan, cfg, wg, log, stop); j.save_plan(plan)   # illustrations turn stills into motion clips
                elif st == "premake":   # owner 2026-12-08: the planning stage's last step - every last-second render made now
                    # 2026-12-25 (job 20261225_182203): the manifest gate (late Flow upgrade, music, floors) ran AFTER premake and
                    # changed 7 beats, so the timeline assembly rebuilt no longer matched premake's - 3 of 4 drawn pieces (29 min
                    # of rendering, with the charts) were thrown away. Every change to the beats now happens BEFORE premake draws.
                    try:
                        from . import plan_manifest as _pm
                        _pm.finish_planning(cfg, j.dir, plan, jid, log, stop, save_plan=j.save_plan)
                        _pm.gate_assemble(cfg, j.dir, plan, log, save_plan=j.save_plan)   # floors now, so assembly finds none
                        plan = j.plan()
                    except Exception as e_:
                        if str(e_) == "cancelled" or type(e_).__name__ == "Paused": raise
                        log(f"Asset manifest finalize skipped ({type(e_).__name__}: {str(e_)[:200]})")
                    if not (s.get("presenter", False) or cfg.get("long_renderer", "remotion") == "ffmpeg"):
                        from . import premake; premake.run_long(j.dir, plan, cfg, log, stop)
                elif st == "assemble":
                    from . import plan_manifest as _pm
                    if _conveyed(j, cfg):   # owner 01-01: Koda's clips that landed after the walk replace our made pictures
                        try:
                            from . import conveyor as _cv
                            if _cv.koda_swap(cfg, j.dir, plan, log, save=j.save_plan): plan = j.plan()
                        except Exception as e_:
                            if str(e_) == "cancelled": raise
                            log(f"Late Koda swap skipped ({type(e_).__name__}: {str(e_)[:160]})")
                    with _pm.splice_only_assembly():
                        if j.state.get("refresh_fallbacks"):   # Full re-render with "rebuild text-card fallbacks"
                            render.refresh_fallbacks(j.dir, plan, cfg, log, stop); j.save_plan(plan); j.save(refresh_fallbacks=False)
                        try:
                            _pm.gate_assemble(cfg, j.dir, plan, log, save_plan=j.save_plan)
                        except Exception as e_:
                            if str(e_) == "cancelled" or type(e_).__name__ == "Paused": raise
                            log(f"Asset manifest gate skipped ({type(e_).__name__}: {str(e_)[:200]})")
                        meta = json.loads((j.dir / "src" / "meta.json").read_text(encoding="utf-8"))
                        if s.get("presenter", False) or cfg.get("long_renderer", "remotion") == "ffmpeg":   # the old stitcher (presenter PIP lives there)
                            parts = assemble.build(j.dir, plan, log, stop, use_presenter=s.get("presenter", False), use_captions=s.get("captions", True)); final = assemble.finalize(j.dir, plan, parts, meta, log); tl = None
                        else:   # one timeline from the narration, rendered like the Short (explainer.py)
                            from . import explainer
                            final = explainer.render(j.dir, plan, cfg, meta, log, stop); tl = j.dir / "build" / "public" / "teaser.json"
                        if cfg.get("music_long", True):
                            from . import music
                            co_b = None
                            try: co_b = next((x for x in json.loads(tl.read_text(encoding="utf-8"))["beats"] if x.get("id") == "cold_open"), None) if tl else None
                            except Exception: co_b = None
                            hk = max(float(cfg.get("music_long_hook_secs", 8)), (float(co_b["dur"]) + 3.0) if co_b else 0.0)
                            planned_music = (j.state.get("asset_music") or (json.loads((j.dir / "build" / "asset_manifest.json").read_text(encoding="utf-8"))
                                                .get("assets") or {}).get("music") if (j.dir / "build" / "asset_manifest.json").is_file() else None)
                            music.mix(final, cfg, log, hk, seed=jid, kind="long",
                                      timeline=tl, text=plan.get("title", "") + ": " + " ".join(x["vo"] for x in plan["sections"])[:3000],
                                      planned=planned_music)
                            if co_b and cfg.get("cold_open_hits", True): music.hits(final, co_b.get("hits") or [], log)
                            _hook_post(j, plan, "long", final, co_b is not None, log)
                        try:
                            from . import beat_smoke
                            beat_smoke.silent_hook(final, log); beat_smoke.av_drift(final, log); beat_smoke.dark_stretch(final, log)
                        except Exception: pass
                        try:   # Grok 12-16 (job 141425 s3): every thinned picture still plays under the line it was judged for
                            from . import conveyor
                            vs = conveyor.vo_slices(cfg, j.dir, plan, log)
                            if vs: j.save(vo_slice_open=vs)
                        except Exception as e_:
                            log(f"  smoke: [vo-slice] skipped ({type(e_).__name__}: {str(e_)[:120]})")
                        j.save(output=str(final)); _length_check(j, final, (s.get("minutes") or 0) * 60, "Long video", log)
                        try:
                            from . import thumb916
                            j.save(thumbnail_long=str(thumb916.make_wide(j.dir, plan, cfg, log)))
                        except Exception as e: log(f"  explainer thumbnail failed ({str(e)[:200]})")
            if stop():
                release_gpu()
                if side: return   # the job's own loop stops the job
                j.save(status="stopped"); log("Stopped"); self.cancel.discard(jid); finish_partial(j, cfg, log); return
            j.mark_done(st)
            if st in ("script", "short_script"): _send_music(j, cfg, log, ("long",) if st == "script" else ("short",))
        if side:
            release_gpu(); return
        if par["thread"] is not None:
            release_gpu()
            if par["thread"].is_alive():
                log("Explainer done; waiting for the Short (it runs beside it)")
                _wait_side(j, par, log, stop)
            if par["err"]: raise par["err"][0]
            if not par.get("todo", set()) <= set(j.state.get("done", [])):
                if stop():
                    j.save(status="stopped"); log("Stopped"); self.cancel.discard(jid); finish_partial(j, cfg, log)
                return   # the Short paused (visual review) or stopped: the job waits with it
        _npost = len(POST_STAGES); j.save(post_stages={})
        smoke = {}
        with PostStage(j, "smoke", log, stop, cfg, 1, _npost) as ps_:   # owner 2026-12-05: every beat scanned against beat_smoke.CATALOG
            from . import beat_smoke
            for mp4 in sorted((j.dir / "output").glob("*.mp4")):
                tj = j.dir / ("short" if "short" in mp4.stem.lower() else "build") / "public" / "teaser.json"
                if not tj.exists() or ps_.stop(): continue
                log(f"Smoke test: {mp4.name}")
                bad = beat_smoke.scan(mp4, json.loads(tj.read_text(encoding="utf-8")), log)
                if bad: smoke[mp4.name] = sorted(bad)
            j.save(smoke_open=smoke)
        with PostStage(j, "smoke_repair", log, stop, cfg, 2, _npost) as ps_:
            # 2026-12-16 (job 20261215_232549 shipped with flags on Short b1-b5): picture bugs are re-spliced from media on
            # disk (smoke_repair), then only those beats are scanned again. What is left stays for the beat editor.
            if smoke and cfg.get("smoke_repair_on", True) and not ps_.stop():
                from . import smoke_repair
                log(f"Smoke repair: {sum(len(v) for v in smoke.values())} flagged beat(s)")
                smoke_repair.repair(j.dir, cfg, log, ps_.stop)
            else: log("  nothing flagged" if not smoke else "  smoke repair off")
        if cfg.get("drop_before_checks", True) and not stop():
            # owner 2027-01-01 (job 20261231_213933: 2 h for a 2:28 Short, 42 min of it checks after the videos were built): the
            # videos drop as soon as the smoke repair is done; the picture checks run after, and a fix they splice in is
            # dropped again by the edit (same file = no new upload; newest two drops kept)
            try:
                from . import youtube_main
                youtube_main.queue(j.dir, delay=60)
                log("Dropping on the main YouTube channel now (Unlisted, newest two kept), before the picture checks; "
                    "a fix they make is dropped again")
            except Exception as e: log(f"Early drop not queued ({type(e).__name__}: {str(e)[:120]})")
        with PostStage(j, "video_qc", log, stop, cfg, 3, _npost):   # owner 2026-12-16: Koda checks clips; enforce gates in the conveyor
            from . import video_qc
            if video_qc.mode_of(cfg) == "shadow" and not stop():
                video_qc.start(cfg, j.dir, log, flagged=[b for v in (j.state.get("smoke_open") or {}).values() for b in v])
            else: log("  (enforce mode: clips were judged in the conveyor)")
        if cfg.get("mismatch_qc_on", True) and not stop():
            with PostStage(j, "mismatch", log, stop, cfg, 4, _npost) as _mm:   # Phase B: picture vs what is said, finished video
                if not gpu_held: gpu_lock.acquire(desc=f"job:{jid}:mismatch"); gpu_held = True
                from . import mismatch_qc
                mismatch_qc.run(cfg, j.dir, log, _mm.stop)
        _gem = PostStage(j, "gemini", log, stop, cfg, 5, _npost)
        if cfg.get("gemini_judge_on", True) and not stop():
          with _gem:
            # owner 2026-12-05: "once the video is done ... Gemini ... ask about issues like narration mismatch, judder and other
            # bugs we have found". Gemini watches each finished video; its findings, mapped to beats, are kept as judge_open for
            # the beat editor. Every confirmed new kind of finding becomes a beat_smoke check (and the guard then fixes it in
            # every render and splice). Never stops the job.
            try:
                from . import gemini_judge, edit as _edit
                judged = {}
                for mp4 in sorted((j.dir / "output").glob("*.mp4")):
                    k = "short" if "short" in mp4.stem.lower() else "long"
                    tj = j.dir / ("short" if k == "short" else "build") / "public" / "teaser.json"
                    if not tj.exists() or _gem.stop(): continue
                    tz = json.loads(tj.read_text(encoding="utf-8"))
                    units = _edit.short_frames(tz)[0] if k == "short" else _edit._frames_of(tz)[0]
                    rep = gemini_judge.judge(cfg, j.dir, k, mp4, tz, units, log)
                    if rep and rep["issues"]: judged[mp4.name] = rep["issues"]
                j.save(judge_open=judged)
            except Exception as e:
                if str(e) == "cancelled" or type(e).__name__ == "Paused": raise
                log(f"Gemini judge skipped ({type(e).__name__}: {str(e)[:200]})")
        if cfg.get("qc_on", False) and not gpu_held:   # frame QC uses the GPU (vision model): keep/take the lock (Claude)
            gpu_lock.acquire(desc=f"job:{jid}:qc"); gpu_held = True
        if cfg.get("qc_on", False):
          with PostStage(j, "qc", log, stop, cfg, 6, _npost) as _qcs:   # (off until calibrated: the first run flagged most news frames) owner, 2026-10-24: frame QC on every video (fingers, smudges, sideways, blur, giant faces)
            try:
                from . import qc
                if qc.available(cfg):
                    for mp4 in sorted((j.dir / "output").glob("*.mp4")):
                        if _qcs.stop(): break
                        vert = "short" in mp4.stem.lower() or "9_16" in mp4.stem
                        _sp = changed_spans(j.dir, mp4, smoke) if cfg.get("final_qc_changed_only", True) else None
                        if _sp == []:
                            log(f"Quality check: {mp4.name} - nothing changed after the conveyor checked every beat; skipped")
                            continue
                        log(f"Quality check: {mp4.name}" + (f" - only the {len(_sp)} span(s) changed after assembly" if _sp else ""))
                        fix = str(cfg.get("qc_mode", "report")).strip().lower() == "fix"
                        # fix: qc.py only marks (report mode); qc_repair replaces each marked span from the ladder (MSG 007)
                        qc.qc_part(mp4, dict(cfg, qc_mode="report") if fix else cfg, log, every=4.0 if vert else 6.0, label=mp4.stem[:30], kind="short" if vert else "documentary", spans=_sp)
                        if fix:
                            from . import qc_repair
                            qc_repair.repair(mp4, cfg, j.dir, log, _qcs.stop, vert=vert)
                        if cfg.get("story_qc_on", True):   # owner 2026-11-07: every shot checked against what is being said
                            from . import storyqc, qc_repair
                            # owner 2026-12-26 ("frame check should be done upon asset generation"): the conveyor checked every
                            # beat when it locked it; one full pass here, then ONLY the repaired spans (12-25: a full re-pass of 34
                            # shots after one repair cost 14 min of the 27). storyqc.rounds.
                            storyqc.rounds(mp4, cfg, j.dir, log, _qcs.stop, vert, fix,
                                           lambda mk: qc_repair.repair(mp4, cfg, j.dir, log, _qcs.stop, vert=vert, marks=mk),
                                           lambda open_: j.save(story_qc_open=open_), first_only=_sp)
                        qc.qc_final(mp4, cfg, j.dir / "qc", log, every=10.0 if vert else 30.0)
                else: log("Quality check skipped (the local vision model isn't running)")
            except Exception as e:
                if _qcs.timed_out and not stop() and str(e) == "cancelled":   # the stage's own budget, not the job: carry on
                    log("  frame QC stopped at its budget; the job goes on (left-over spans go to the beat editor)")
                elif str(e) == "cancelled" or type(e).__name__ == "Paused": raise
                else: log(f"Quality check skipped ({type(e).__name__}: {str(e)[:200]})")
        release_gpu()
        if j.state.get("inserts"):   # owner, 2026-11-14: your own clips / stills inserted in the editor survive a full re-render
            try:
                from . import insert
                insert.reapply(j.dir, cfg, log)
            except Exception as e: log(f"Your inserts not put back ({str(e)[:200]})")
        _ps = j.state.get("post_stages") or {}
        _left = [f"{v.get('label', k)} {v['status']}" for k, v in _ps.items() if v.get("status") not in ("done",)]
        try:   # owner 12-29: requested / landed / used ImageBot webhook stills and clips in the job report
            from . import imagebot_hook
            _ib = imagebot_hook.report(cfg, j.dir, log)
            if _ib.get("calls") or _ib.get("failed"): j.save(imagebot_webhook={k: _ib[k] for k in ("stills", "clips", "failed")})
        except Exception as e: log(f"ImageBot webhook counts not reported ({str(e)[:100]})")
        try:
            from . import stockfinder; stockfinder.report(j.dir, log)
        except Exception as e: log(f"Stock Finder counts not reported ({str(e)[:100]})")
        j.save(status="finished", stage="done", prog={"out": "post", "stage": "done", "n": 0, "of": 0, "where": "done"})
        log("Finished." + (f" Post-assembly notes: {'; '.join(_left)}" if _left else ""))
        try:   # Dot's spec B (2026-12-30): every finished job keeps its waterfall (output/waterfall.json)
            from . import waterfall
            _wf = waterfall.write(j.dir); _rt = _wf.get("rung_totals") or {}
            log(f"Waterfall: {_wf['wall_s'] / 60:.1f} min wall; rung tries fired {_rt.get('fired', 0) / 60:.1f} / hand-off "
                f"{_rt.get('handoff', 0) / 60:.1f} / timeout {_rt.get('timeout', 0) / 60:.1f} / failed {_rt.get('failed', 0) / 60:.1f} min; "
                f"GPU wait {(_wf.get('gpu') or {}).get('gpu_wait', 0) / 60:.1f} min (output/waterfall.json)")
        except Exception as e: log(f"Waterfall not written ({str(e)[:100]})")
        _backup(j, log)
        if j.state.get("trace"):
            debug.trace(j.dir, {"ev": "finished"}); p = debug.render_md(j.dir)
            if p: log(f"Debug trace: {p}")

def _need_tts(wg, cfg):
    """Narration uses Kokoro / Piper / edge-tts (or cloned VoiceStudio voices); never WanGP TTS."""
    from . import tts
    why = tts.available(cfg)
    if not why:
        return
    if tts.engine(cfg) in ("my_original", "my_american"):
        raise RuntimeError(why)
    if not cfg.get("tts_fallback", True):
        raise RuntimeError(f"Narration engine is Kokoro but {why}. Install Kokoro or enable Piper / edge-tts fallback.")

def _pick_voice(j, cfg, meta, text, log):
    """Once per job (owner, 2026-11-07): a Kokoro narrator that suits the subject, saved on the job so every stage and a
    resume use the same voice. A job that already has one keeps it."""
    if j.state.get("kokoro_voice"): cfg["kokoro_voice"] = j.state["kokoro_voice"]; return
    from . import tts
    # owner 2027-01-02: "those voices are fine and can be used as canned voices as appropriate. no need for voice studio
    # anymore" - the per-subject pick among the ready-made Kokoro voices again (narrator_fixed, empty by default, pins one)
    v = cfg.get("narrator_fixed") or tts.pick_voice(cfg, meta.get("title", ""), text, log)
    if cfg.get("narrator_fixed"): log(f"Narrator: {v} (narrator_fixed)")
    cfg["kokoro_voice"] = v; j.save(kokoro_voice=v)

def _want_wangp(wg, cfg, log):
    """Long-video motion / stills: with ladder v2 a missing WanGP is not fatal - each visual drops down its ladder
    (still, graphics, physics, illustration, headline). Without v2 WanGP is required, as before."""
    try: ok = wg.alive()
    except Exception: ok = False
    if ok: return
    if cfg.get("ladder_v2"): log("WanGP is not reachable: these visuals drop to the next rung (graphics / illustration / headline)"); return
    raise RuntimeError("WanGP is not running. Start Wan2GP in Pinokio, then press Resume.")

def _need_wangp(wg):
    """True when WanGP is running or can be started on demand (it is NOT started here: the first generation starts it)."""
    if not wg.alive(): raise RuntimeError("WanGP is not running and can't be started on demand (wangp_dir). Start Wan2GP in Pinokio, then press Resume.")
