"""Koda video inspector for Video Studio (owner 2026-12-16 via Grok Bot, confirmed "yes go": "Koda checks clips with ChatGPT").

Koda opens each clip, shows it to ChatGPT with the beat's prompt and answers PASS or REJECT with a reason. Video Studio never
calls ChatGPT or the OpenAI API itself: no key, nothing paid. Same wire format as the Video Factory's video_qc.py (kind
"video_qc" in claude-exchange stock_requests/, a stock-result/1 answer with verdict + reason), and the same clean-up of
Koda's answer (plus: a verdict word alone is no reason - D561's text began "REJECT Show more"): her helper copied ChatGPT's page around the answer in D561, so a reason that is only the template or the
page's own words is "(no reason given)", reason_missing - that verdict is kept but not counted.

What is checked: the final clip of every conveyor beat we picked (not the source's own footage), flagged beats first.
Stills keep the local vision check. Modes (video_qc_mode):
    off      nothing is sent;
    shadow   the default: verdicts are logged next to the pipeline's pick and nothing changes. The checks run in a
             background thread after the job's videos are finished, so the job never waits;
    enforce  after the owner has read the shadow log - not wired yet: it runs as shadow and says so.
Rules: one check at a time, behind Koda's open stock asks (stock first); a timeout (video_qc_timeout_s, 720 in shadow; video_qc_enforce_timeout_s 180 later) or a failure is
"no verdict" and the beat keeps its clip; three in a row turn the inspector off for the rest of the job; no count cap.
Verdicts: <job>/build/video_qc.json, a summary in the job's state (video_qc) and one log line per clip."""
import atexit
import json
import os
import re
import shutil
import threading
import time
from pathlib import Path

MODES = ("off", "shadow", "enforce")
FAILS_OFF = 3
QC_KIND = "video_qc"
RESULT = "stock-result/1"
BATCH = "stock-request-batch/1"
VERDICT = re.compile(r"\b(PASS|REJECT)\b")
REAL_RUNGS = {"koda", "stock", "stock_similar"}   # licensed real footage: the people a beat names may appear
CHROME = ("show more", "copy message", "share prompt", "edit message", "chatgpt can make mistakes", "latest response",
          "add files and more", "ask chatgpt", "visualizing video frames")
PLACEHOLDER = re.compile(r"<\s*one-line reason\s*>\.?", re.I)
_RUNNING = {}
_QUEUE = {}   # job dir -> {left: [bid], records: [...]} while a run is going


def mode_of(cfg):
    m = str((cfg or {}).get("video_qc_mode") or "shadow").strip().lower()
    return m if m in MODES else "off"


def clean_reason(raw):
    """Koda's raw reason -> (cleaned, reason_missing): cut at the first ChatGPT page phrase, the template placeholder
    dropped; nothing real left = reason_missing (that verdict is not trusted yet). Same rule as the Factory's."""
    s = " ".join(str(raw or "").split())
    low = s.lower()
    cut = min([low.find(p) for p in CHROME if low.find(p) >= 0] or [len(s)])
    s = PLACEHOLDER.sub("", s[:cut]).strip(" .-:;,")
    s = re.sub(r"^(?:verdict\s*[:=-]?\s*)?(?:PASS|REJECT)\b[\s.:;,-]*", "", s, flags=re.I).strip(" .-:;,")   # a bare verdict word is no reason
    return (s, False) if len(s) >= 3 else ("(no reason given)", True)


def verdict_of(res):
    """A stock-result/1 dict -> ("PASS" | "REJECT" | None, reason)."""
    if not isinstance(res, dict) or res.get("schema") != RESULT:
        return None, "not a stock-result/1 file"
    if res.get("status") not in ("delivered", "done", "ok"):
        return None, f"{res.get('status')}: {str(res.get('notes') or res.get('error') or '')[:160]}"
    v = str(res.get("verdict") or "").strip().upper()
    if v not in ("PASS", "REJECT"):
        m = VERDICT.search(str(res.get("notes") or "").upper())
        v = m.group(1) if m else ""
    why = str(res.get("reason") or res.get("notes") or "")[:2000]   # #42: reason is Koda's; notes hold ChatGPT's raw
    return (v or None), (why if v else f"no verdict in the answer ({why[:120]})")


def request(rid, clip, prompt, narration="", avoid="", people=(), real=False):
    """The request entry for one clip (no I/O). Same wording as the Factory's #42 (Tariq's ruling 2026-12-16, relayed by
    Grok): the criterion is PROMPT CORRECTNESS - near enough is a PASS; only a wrong subject or a wrong person REJECTs.
    Licensed real footage of a famous person is fine; an AI-made clip of ANY recognisable real person is a REJECT.
    Koda is the final judge; ChatGPT's verdict is advice and goes in notes."""
    who = ", ".join(str(x) for x in people if str(x).strip())
    if real:
        rule = ("This is licensed real footage: a known or famous person in it is fine (GREEN) - never reject for "
                "recognisability alone" + (f"; if the beat names {who}, a different person shown is a wrong person" if who else ""))
    else:
        rule = ("This clip is AI-made: ANY recognisable real, known person is a REJECT"
                + (f", {who} included (an AI likeness of a named person is not allowed)" if who else "")
                + "; a described, unnamed person type is fine")
    ask = ("VIDEO CHECK. Open the clip at clip_path, show it to ChatGPT with the beat prompt below, and judge PROMPT "
           "CORRECTNESS: does the clip fit the prompt? Not strictly - near enough is a PASS. REJECT only for a wrong "
           "subject (the prompt's main subject is missing or something else is shown), a wrong person (e.g. a different "
           "man in the same suit), or an avoid-list item that is clearly the focus. " + rule + ". You (Koda) are the final "
           "judge: ChatGPT's verdict is advice; if the clip is good enough, give PASS. Write the stock-result/1 JSON with "
           "status 'delivered', 'verdict' (your final PASS or REJECT), 'reason' (2-3 sentences: what the clip shows, what "
           "the prompt asked for, the deciding point) and ChatGPT's own verdict and reason in 'notes'. Do not edit, move "
           "or delete the clip.")
    return {"request_id": rid, "kind": QC_KIND, "ask": ask, "clip_path": str(clip), "clip_kind": "real" if real else "ai",
            "prompt": " ".join(str(prompt or "").split())[:900], "narration": " ".join(str(narration or "").split())[:600],
            "avoid": " ".join(str(avoid or "").split())[:300], "people_named": who[:200],
            "deliver": "the stock-result/1 JSON only (verdict + reason)", "target_path": str(clip)}


def stock_open(rp, max_age_s=1200, now=None):
    """Stock asks still waiting for Koda (any job): video checks wait behind them. Never raises."""
    now = now or time.time(); out = []
    try:
        for f in (Path(rp) / "stock_requests").glob("*.json"):
            if f.name.startswith(("qc_", "info_")) or now - f.stat().st_mtime > max_age_s: continue
            try: reqs = json.loads(f.read_text(encoding="utf-8-sig")).get("requests") or []
            except ValueError: continue
            out += [r["request_id"] for r in reqs if r.get("kind") != QC_KIND and r.get("request_id")
                    and not (Path(rp) / "stock_results" / f"{r['request_id']}.json").is_file()]
    except OSError:
        pass
    return out


def ask(cfg, rid, item, timeout_s=180, every=15, stop=lambda: False):
    """Send one clip to Koda and wait for her verdict -> (verdict | None, reason, secs). Never raises."""
    from . import stock_exchange as sx
    t0 = time.time()
    if os.environ.get("PYTEST_CURRENT_TEST"): return None, "refused under pytest (tests never reach live services)", 0.0
    try:
        rp = sx.repo(cfg)
        if not (rp / ".git").exists(): return None, "the claude-exchange repo is not on this PC", 0.0
        sx._git(rp, "pull", "--rebase", "--autostash")
        out = rp / "stock_requests" / f"{rid}.json"; out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({"schema": BATCH, "batch_id": rid, "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                   "job_id": item["job"], "requests": [request(rid, item["clip"], item["prompt"], item["vo"],
                                                                               item.get("avoid", ""), item.get("people", ()),
                                                                               item.get("real", False))]}, indent=1),
                       encoding="utf-8")
        sx._git(rp, "add", f"stock_requests/{out.name}"); sx._git(rp, "commit", "-m", f"video check {rid}")
        p = sx._git(rp, "push")
        if p.returncode != 0:
            sx._git(rp, "pull", "--rebase", "--autostash"); p = sx._git(rp, "push")
        if p.returncode != 0: return None, f"push failed ({(p.stderr or '')[:100]})", round(time.time() - t0, 1)
        rf = rp / "stock_results" / f"{rid}.json"
        while time.time() - t0 < timeout_s:
            if stop(): return None, "stopped", round(time.time() - t0, 1)
            time.sleep(min(every, max(1, timeout_s - (time.time() - t0))))
            try: sx._git(rp, "pull", "--rebase", "--autostash", timeout=60)
            except Exception: pass
            if rf.is_file():
                try: res = json.loads(rf.read_text(encoding="utf-8-sig"))
                except ValueError: continue
                v, why = verdict_of(res)
                return v, why, round(time.time() - t0, 1)
        return None, f"timeout after {timeout_s} s", round(time.time() - t0, 1)
    except Exception as e:
        return None, f"{type(e).__name__}: {str(e)[:120]}", round(time.time() - t0, 1)


def targets(job, flagged=()):
    """The conveyor's final clips -> [{bid, clip, prompt, vo, rung, real, flagged}], flagged beats first. The source's own
    footage is not ours to judge; stills (no .mp4) keep the local check."""
    job = Path(job)
    try: state = json.loads((job / "build" / "conveyor" / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError): return []
    try: pool = json.loads((job / "build" / "conveyor" / "pool.json").read_text(encoding="utf-8"))
    except (OSError, ValueError): pool = {}
    vo = {}
    try:
        plan = json.loads((job / "plan.json").read_text(encoding="utf-8"))
        for s in plan.get("sections") or []:
            for v in s.get("visuals") or []:
                vo[v.get("id")] = ((v.get("director") or {}).get("vo") or s.get("vo") or "", v.get("prompt") or "")
    except (OSError, ValueError):
        pass
    fl = {str(x) for x in flagged}
    out = []
    for bid, rec in state.items():
        f = (rec or {}).get("file") if isinstance(rec, dict) else None
        if not f or rec.get("rung") in ("source", "card") or not str(f).endswith(".mp4"): continue
        clip = job / f
        if not clip.is_file(): continue
        line, prompt = vo.get(bid, ("", ""))
        out.append({"bid": bid, "clip": str(clip), "prompt": (pool.get(bid) or {}).get("shot") or prompt or line,
                    "vo": line, "rung": rec.get("rung"), "real": _real(rec),
                    "flagged": any(x in fl for x in [bid] + bid.split("_"))})
    out.sort(key=lambda x: not x["flagged"])
    return out


def _real(rec):
    """Licensed real footage (Koda's delivered stock, keyword stock) -> True. Anything generated - Koda's <beat>_gen pictures
    and clips made from them, every maker - is AI and gets the strict people rule (Grok 2026-12-16)."""
    if rec.get("origin") in ("real", "ai"): return rec["origin"] == "real"   # stamped when the beat was locked
    why = str(rec.get("why") or "").lower()   # beats locked before 2026-12-16
    return rec.get("rung") in REAL_RUNGS and not any(k in why for k in ("generated", "kodagen", "_gen"))


def _left(key, log):
    """atexit: clips still queued when the process exits are logged as not checked (shadow gaps make sense)."""
    st = _QUEUE.pop(key, None)
    if not st or not st["left"]: return
    try: (Path(key) / "build" / "video_qc_queue.json").unlink()
    except OSError: pass
    recs = st["records"] + [{"job": Path(key).name, "bid": b, "verdict": None, "reason": "not checked - process exited",
                             "mode": "shadow", "secs": 0.0} for b in st["left"]]
    try:
        (Path(key) / "build" / "video_qc.json").write_text(json.dumps(recs, indent=1), encoding="utf-8")
        log(f"video QC: {len(st['left'])} clip(s) not checked - process exited ({', '.join(st['left'][:12])})")
    except Exception:
        pass


def _save_queue(key):
    """The clips still to check, on disk (build/video_qc_queue.json), so a hard kill leaves a trace for sweep()."""
    q = Path(key) / "build" / "video_qc_queue.json"
    try:
        left = (_QUEUE.get(key) or {}).get("left")
        if left: q.write_text(json.dumps({"left": left, "pid": os.getpid()}), encoding="utf-8")
        elif q.exists(): q.unlink()
    except OSError:
        pass


def sweep(jobs_root, log=print):
    """A run killed outright (no atexit): its queue file is still there. Its clips are added to video_qc.json as
    'not checked - process killed' (Grok 12-16) and the queue file is removed. -> how many clips. Never raises."""
    n = 0
    for q in Path(jobs_root).glob("*/build/video_qc_queue.json"):
        job = q.parents[1]
        if str(job) in _QUEUE: continue   # running here
        try:
            left = json.loads(q.read_text(encoding="utf-8")).get("left") or []
            f = job / "build" / "video_qc.json"
            recs = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else []
            done = {r.get("bid") for r in recs}
            add = [{"job": job.name, "bid": b, "verdict": None, "reason": "not checked - process killed", "mode": "shadow",
                    "secs": 0.0} for b in left if b not in done]
            f.write_text(json.dumps(recs + add, indent=1), encoding="utf-8"); q.unlink(); n += len(add)
            if add: log(f"video QC: {job.name}: {len(add)} clip(s) were not checked - process killed")
        except (OSError, ValueError):
            continue
    return n


def summary(records):
    k = {"PASS": 0, "REJECT": 0, None: 0}; bare = 0
    for r in records:
        if r.get("verdict") and r.get("reason_missing"): bare += 1; continue
        k[r["verdict"]] = k.get(r["verdict"], 0) + 1
    return (f"{len(records)} clip(s): {k['PASS']} PASS, {k['REJECT']} REJECT, {k[None]} no verdict"
            + (f", {bare} verdict(s) without a reason (not counted)" if bare else ""))


def run(cfg, job, log=print, stop=lambda: False, asker=None, pending=None, sleep=time.sleep, flagged=()):
    """Check every target one at a time (shadow). -> records. Never raises."""
    job = Path(job); mode = mode_of(cfg)
    if mode == "off": return []
    if mode == "enforce": log("video QC: enforce is not wired in Video Studio yet - running as shadow (nothing changes)")
    asker = asker or (lambda rid, item, timeout_s, stop: ask(cfg, rid, item, timeout_s, stop=stop))
    if pending is None:
        from . import stock_exchange as sx
        pending = lambda: stock_open(sx.repo(cfg))
    items = targets(job, flagged)
    if not items: return []
    keep = job / "build" / "video_qc"; keep.mkdir(parents=True, exist_ok=True)
    # shadow waits as long as the Factory (720 s: Koda's first live check took ~9.5 min); enforce later uses the short one
    timeout_s = int(cfg.get("video_qc_timeout_s", 720) if mode == "shadow" else cfg.get("video_qc_enforce_timeout_s", 180))
    fails, off, records = 0, None, []
    key = str(job); _QUEUE[key] = {"left": [x["bid"] for x in items], "records": records}
    atexit.register(_left, key, log); _save_queue(key)
    log(f"video QC (shadow): {len(items)} clip(s) to Koda one at a time, in the background - nothing changes")
    for it in items:
        if stop(): break
        rec = {"job": job.name, "bid": it["bid"], "rung": it["rung"], "flagged": it["flagged"], "mode": "shadow",
               "verdict": None, "reason": "", "secs": 0.0, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        if off:
            rec["reason"] = f"inspector off for this job: {off}"
        else:
            t_w = time.time()
            while pending() and not stop() and time.time() - t_w < 1800:   # stock first; at most 30 min behind it
                sleep(30)
            copy = keep / f"{it['bid']}.mp4"
            try: shutil.copyfile(it["clip"], copy)
            except OSError as e:
                rec["reason"] = f"clip not copied ({e})"; records.append(rec); continue
            v, why, secs = asker(f"qc_{job.name}_{it['bid']}", dict(it, clip=str(copy), job=job.name), timeout_s, stop)
            clean, missing = clean_reason(why) if v else (str(why), False)
            rec.update(verdict=v, reason=clean[:300], secs=secs, raw=str(why)[:2000], reason_missing=missing)
            if v is None:
                fails += 1
                if fails >= FAILS_OFF:
                    off = f"{FAILS_OFF} checks in a row gave no verdict (last: {str(why)[:100]})"
                    log(f"video QC: off for the rest of this job - {off}")
            else:
                fails = 0
        records.append(rec)
        if it["bid"] in _QUEUE.get(key, {}).get("left", []): _QUEUE[key]["left"].remove(it["bid"]); _save_queue(key)
        log(f"  {it['bid']}: video QC (shadow): {rec['verdict'] or 'no verdict'} - {rec['reason'][:140]} ({rec['secs']} s)")
        try: (job / "build" / "video_qc.json").write_text(json.dumps(records, indent=1), encoding="utf-8")
        except OSError: pass
    if stop() and _QUEUE.get(key, {}).get("left"):
        records += [{"job": job.name, "bid": b, "verdict": None, "reason": "not checked - stopped", "mode": "shadow", "secs": 0.0}
                    for b in _QUEUE[key]["left"]]
    _QUEUE.pop(key, None); _save_queue(key)
    log(f"video QC (shadow) done: {summary(records)}")
    try:
        from .pipeline import Job
        Job(job).save(video_qc=summary(records))
    except Exception:
        pass
    return records


def start(cfg, job, log=print, flagged=()):
    """Run the checks in a background thread (the job never waits). One run per job. -> the thread, or None."""
    if mode_of(cfg) == "off": return None
    try: sweep(Path(job).parent, log)
    except Exception: pass
    key = str(Path(job))
    t = _RUNNING.get(key)
    if t and t.is_alive(): return t
    t = threading.Thread(target=run, args=(cfg, job, log), kwargs={"flagged": flagged}, daemon=True,
                         name=f"video-qc-{Path(job).name}")
    _RUNNING[key] = t; t.start()
    return t
