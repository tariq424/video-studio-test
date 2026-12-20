"""Koda video inspector for Video Studio (owner 2026-12-16 via Grok Bot; architect ruling 2026-12-18).

Koda opens each clip, shows it to ChatGPT with a sanitized judge copy of the beat prompt, and answers PASS or REJECT.
Video Studio never calls ChatGPT itself. Modes (video_qc_mode):
    off      nothing is sent;
    shadow   verdicts logged after the job finishes; nothing changes the locked clips;
    enforce  the default: every conveyor .mp4 is gated before lock; REJECT / absent never silently keeps a clip.

Absent QC (all configured accounts unreachable, signed-out, UIA-gated, or no verdict) is NEVER a PASS: QC is disabled for
the job, a revisit flag is planted, the beat falls through to the next rung / card, and the job state screams loudly."""
import atexit
import json
import os
import re
import shutil
import threading
import time
from pathlib import Path

MODES = ("off", "shadow", "enforce")
DEFAULT_ACCOUNTS = ("koda",)   # Phase A 2026-12-19 (owner): QC is asked of Koda directly - no ChatGPT accounts, no login gate
QC_KIND = "video_qc"
RESULT = "stock-result/1"
BATCH = "stock-request-batch/1"
VERDICT = re.compile(r"\b(PASS|REJECT)\b")
REAL_RUNGS = {"koda", "stock", "stock_similar"}
CHROME = ("show more", "copy message", "share prompt", "edit message", "chatgpt can make mistakes", "latest response",
          "add files and more", "ask chatgpt", "visualizing video frames")
PLACEHOLDER = re.compile(r"<\s*one-line reason\s*>\.?", re.I)
ABSENT = re.compile(r"\b(D733|D734|D735)\b|uia.?gate|signed.?out|sign.?in|not signed|chatgpt.*unavailable|chatgpt.*shell|shell not seen|account.*absent", re.I)
WRONG_HARD = re.compile(r"wrong (subject|person)|different (person|man|woman)|instead of|off.?topic|mismatch|unrelated|"
                        r"does not show|doesn't show|not the |missing.*subject|none of|avoid.?list", re.I)
RECOG = re.compile(r"recogni[sz]|known (real )?person|famous|celebrit|public figure|real person|likeness|identifiable", re.I)
WRONG = re.compile(r"\bwrong\b|\bnot (the|a|an)\b|instead of|different (person|man|woman|subject)|missing|"
                   r"none of|absent|does not show|doesn'?t show|no sign|not visible|not shown|unrelated|avoid", re.I)
STYLE_STRIP = re.compile(
    r"\b(photorealistic|cinematic( lighting)?|8k|4k|uhd|hdr|high detail|film grain|shallow depth of field|bokeh|"
    r"studio lighting|dramatic lighting|professional photo|hyper.?real|ray.?trac|no text|no watermark|no diagram|"
    r"no labels|no lettering|diagram|infographic|16:9|9:16|aspect ratio)\b", re.I)
_RUNNING = {}
_QUEUE = {}


def mode_of(cfg):
    # Tariq 2026-12-20 (ABSTRACT-MEDIA-DELIVERY): no QC ferry - the pipeline never sends its own candidates to Koda for a
    # verdict (no qc_* asks, no frame ferry). Koda QCs what she delivers herself. koda_qc_ferry (default false in config)
    # turns the old exchange path back on only on purpose.
    if not (cfg or {}).get("koda_qc_ferry", True): return "off"
    m = str((cfg or {}).get("video_qc_mode") or "enforce").strip().lower()
    return m if m in MODES else "off"


def accounts_of(cfg):
    """Phase A 2026-12-19 (owner): one judge - Koda, asked directly. The old ChatGPT accounts (primary, yahoo_shadow) and
    the video_qc_accounts setting are retired: Koda searches and judges with whatever tools she likes; her verdict is final."""
    return list(DEFAULT_ACCOUNTS)


def enforce_on(cfg):
    return mode_of(cfg) == "enforce"


def sanitize_judge_prompt(prompt, real=False):
    """Judge copy only (pipeline / plan prompts are never mutated)."""
    p = " ".join(str(prompt or "").split())
    if real:
        p = STYLE_STRIP.sub(" ", p)
        p = " ".join(p.split())
        return ("JUDGE SUBJECT ONLY: licensed stock / real footage — score whether the clip's SUBJECT matches the beat. "
                "Never penalize archival look, grain, fuzziness, low resolution, or lack of photorealism. "
                "Beat subject: " + p[:850])
    keep = []
    for m in STYLE_STRIP.finditer(p):
        tok = m.group(0).lower()
        if "no text" in tok or "no diagram" in tok or "no label" in tok or "no letter" in tok:
            keep.append(m.group(0))
    base = STYLE_STRIP.sub(" ", p)
    base = " ".join(base.split())
    extra = (" Keep strict demands: no on-screen text, no diagrams/infographics. "
             "AI-made: ANY recognisable real person is REJECT.")
    if keep:
        extra = " Required: " + ", ".join(sorted(set(keep))) + "." + extra
    return (base + extra)[:900]


def clean_reason(raw):
    s = " ".join(str(raw or "").split())
    low = s.lower()
    cut = min([low.find(p) for p in CHROME if low.find(p) >= 0] or [len(s)])
    s = PLACEHOLDER.sub("", s[:cut]).strip(" .-:;,")
    s = re.sub(r"^(?:verdict\s*[:=-]?\s*)?(?:PASS|REJECT)\b[\s.:;,-]*", "", s, flags=re.I).strip(" .-:;,")
    return (s, False) if len(s) >= 3 else ("(no reason given)", True)


def recognisability_only(reason):
    r = str(reason or "")
    return bool(RECOG.search(r)) and not WRONG.search(r)


def verdict_of(res):
    if not isinstance(res, dict) or res.get("schema") != RESULT:
        return None, "not a stock-result/1 file"
    if res.get("status") not in ("delivered", "done", "ok"):
        return None, f"{res.get('status')}: {str(res.get('notes') or res.get('error') or '')[:160]}"
    v = str(res.get("verdict") or "").strip().upper()
    if v not in ("PASS", "REJECT"):
        m = VERDICT.search(str(res.get("notes") or "").upper())
        v = m.group(1) if m else ""
    why = str(res.get("reason") or res.get("notes") or "")[:2000]
    return (v or None), (why if v else f"no verdict in the answer ({why[:120]})")


def request(rid, clip, prompt, narration="", avoid="", people=(), real=False, account="primary"):
    who = ", ".join(str(x) for x in people if str(x).strip())
    judge = sanitize_judge_prompt(prompt, real=real)
    if real:
        rule = ("This is licensed real footage: a known or famous person in it is fine (GREEN) - never reject for "
                "recognisability alone" + (f"; if the beat names {who}, a different person shown is a wrong person" if who else ""))
    else:
        rule = ("This clip is AI-made: ANY recognisable real, known person is a REJECT"
                + (f", {who} included (an AI likeness of a named person is not allowed)" if who else "")
                + "; a described, unnamed person type is fine")
    ask = ("VIDEO CHECK (Koda judges). Open the clip at clip_path and judge PROMPT CORRECTNESS against the beat prompt below "
           "yourself - use any tool you like; no ChatGPT login is needed. Does the clip fit the prompt? Not strictly - near "
           "enough is a PASS. REJECT only for a wrong subject (the prompt's main subject is missing or something else is "
           "shown), a wrong person (e.g. a different man in the same suit), or an avoid-list item that is clearly the focus. "
           + rule + ". Your verdict is final. Write the stock-result/1 JSON with status 'delivered', 'verdict' (PASS or "
           "REJECT), 'reason' (2-3 sentences: what the clip shows, what the prompt asked for, the deciding point) and "
           "'notes' (any tool's opinion you used). Do not edit, move or delete the clip.")
    return {"request_id": rid, "kind": QC_KIND, "account": str(account), "ask": ask, "clip_path": str(clip),
            "clip_kind": "real" if real else "ai", "prompt": judge, "narration": " ".join(str(narration or "").split())[:600],
            "avoid": " ".join(str(avoid or "").split())[:300], "people_named": who[:200],
            "deliver": "the stock-result/1 JSON only (verdict + reason)", "target_path": str(clip)}


def load_store(job):
    job = Path(job)
    f = job / "build" / "video_qc.json"
    if not f.is_file():
        return {"disabled": False, "records": []}
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"disabled": False, "records": []}
    if isinstance(data, list):
        return {"disabled": False, "records": data}
    data.setdefault("records", [])
    return data


def save_store(job, store):
    job = Path(job)
    (job / "build").mkdir(parents=True, exist_ok=True)
    (job / "build" / "video_qc.json").write_text(json.dumps(store, indent=1), encoding="utf-8")


def job_disabled(job):
    return bool(load_store(job).get("disabled"))


def _loud_disable(job, cfg, reason, accounts_tried, log, *, beat_id=""):
    job = Path(job)
    msg = f"VIDEO QC DISABLED — absent service is NEVER a pass ({reason}); accounts tried: {', '.join(accounts_tried)}"
    banner = "=" * 72
    log(f"{banner}\n{msg}\n{banner}")
    store = load_store(job)
    store.update(disabled=True, disable_reason=str(reason)[:400], accounts_tried=list(accounts_tried),
                 disabled_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
    save_store(job, store)
    try:
        from . import revisit
        revisit.plant(job, beat_id=beat_id, stage="video_qc", rung="video_qc", failure_class="service_absent",
                      reason=msg, job_id=job.name)
    except Exception:
        pass
    try:
        from .pipeline import Job
        Job(job).save(video_qc=summary(store.get("records") or []), video_qc_disabled=True, video_qc_alert=msg)
    except Exception:
        pass


def reject_severity(reason):
    return "hard" if WRONG_HARD.search(str(reason or "")) else "soft"


def stock_open(rp, max_age_s=1200, now=None):
    now = now or time.time(); out = []
    try:
        for f in (Path(rp) / "stock_requests").glob("*.json"):
            if f.name.startswith(("qc_", "info_")) or now - f.stat().st_mtime > max_age_s:
                continue
            try:
                reqs = json.loads(f.read_text(encoding="utf-8-sig")).get("requests") or []
            except ValueError:
                continue
            out += [r["request_id"] for r in reqs if r.get("kind") != QC_KIND and r.get("request_id")
                    and not (Path(rp) / "stock_results" / f"{r['request_id']}.json").is_file()]
    except OSError:
        pass
    return out


def _qc_result_account(stem, cfg):
    """Map a stock_results qc_*.json stem to a configured QC account (legacy unsuffixed -> primary)."""
    for a in accounts_of(cfg):
        if stem.endswith("_" + a):
            return a
    return "primary"


def _newest_qc_result_path(rp, account, cfg):
    results = Path(rp) / "stock_results"
    if not results.is_dir():
        return None
    best, best_m = None, -1.0
    for f in results.glob("qc_*.json"):
        try:
            if _qc_result_account(f.stem, cfg) != account:
                continue
            m = f.stat().st_mtime
            if m > best_m:
                best, best_m = f, m
        except OSError:
            continue
    return best


def probe_account(cfg, account, log=print, prober=None):
    """Fast signed-in / availability probe for one QC account (no interactive login)."""
    if prober:
        return prober(cfg, account)
    from . import stock_exchange as sx
    rp = sx.repo(cfg)
    if not (rp / ".git").exists():
        return None, "claude-exchange repo missing"
    f = _newest_qc_result_path(rp, account, cfg)
    if not f:
        return None, "unknown: no QC result for account"
    try:
        res = json.loads(f.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None, "unknown: unreadable QC result"
    v, why = verdict_of(res)
    if v in ("PASS", "REJECT"):
        return True, f"ok ({v} in {f.name})"
    absent = f"{res.get('status') or ''}: {why or res.get('error') or res.get('notes') or ''}"
    if ABSENT.search(absent):
        return False, str(why or absent)[:200]
    return None, f"unknown: {str(why or absent)[:160]}"


def probe_accounts(cfg, log=print, prober=None, timeout_s=15):
    """-> {account: {ok, reason}} within a hard wall-clock cap. ok is True, False, or None (unknown)."""
    out = {}
    t0 = time.time()
    for acct in accounts_of(cfg):
        if time.time() - t0 > timeout_s:
            out[acct] = {"ok": False, "reason": "preflight timeout"}
            continue
        ok, why = probe_account(cfg, acct, log, prober=prober)
        if ok is True:
            out[acct] = {"ok": True, "reason": str(why)[:200]}
        elif ok is False:
            out[acct] = {"ok": False, "reason": str(why)[:200]}
        else:
            out[acct] = {"ok": None, "reason": str(why)[:200]}
    return out


def ask(cfg, rid, item, timeout_s=180, every=15, stop=lambda: False, account="primary"):
    from . import stock_exchange as sx
    t0 = time.time()
    acct = str(item.get("account") or account or "primary")
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None, "refused under pytest (tests never reach live services)", 0.0
    try:
        rp = sx.repo(cfg)
        if not (rp / ".git").exists():
            return None, "the claude-exchange repo is not on this PC", 0.0
        sx._git(rp, "pull", "--rebase", "--autostash")
        out = rp / "stock_requests" / f"{rid}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        payload = request(rid, item["clip"], item["prompt"], item["vo"], item.get("avoid", ""), item.get("people", ()),
                          item.get("real", False), account=acct)
        out.write_text(json.dumps({"schema": BATCH, "batch_id": rid, "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                   "job_id": item["job"], "requests": [payload]}, indent=1), encoding="utf-8")
        sx._git(rp, "add", f"stock_requests/{out.name}")
        sx._git(rp, "commit", "-m", f"video check {rid}")
        p = sx._git(rp, "push")
        if p.returncode != 0:
            sx._git(rp, "pull", "--rebase", "--autostash")
            p = sx._git(rp, "push")
        if p.returncode != 0:
            return None, f"push failed ({(p.stderr or '')[:100]})", round(time.time() - t0, 1)
        rf = rp / "stock_results" / f"{rid}.json"
        while time.time() - t0 < timeout_s:
            if stop():
                return None, "stopped", round(time.time() - t0, 1)
            time.sleep(min(every, max(1, timeout_s - (time.time() - t0))))
            try:
                sx._git(rp, "pull", "--rebase", "--autostash", timeout=60)
            except Exception:
                pass
            if rf.is_file():
                try:
                    res = json.loads(rf.read_text(encoding="utf-8-sig"))
                except ValueError:
                    continue
                v, why = verdict_of(res)
                return v, why, round(time.time() - t0, 1)
        return None, f"timeout after {timeout_s} s", round(time.time() - t0, 1)
    except Exception as e:
        return None, f"{type(e).__name__}: {str(e)[:120]}", round(time.time() - t0, 1)


def ask_accounts(cfg, rid_base, item, timeout_s, stop, asker=None, pending=None, sleep=time.sleep):
    """Try each configured account in order -> (verdict, reason, secs, accounts_tried, account_used)."""
    asker = asker or (lambda rid, it, t, st: ask(cfg, rid, it, t, stop=st, account=it.get("account", "primary")))
    if pending is None:
        from . import stock_exchange as sx
        pending = lambda: stock_open(sx.repo(cfg))
    accounts = accounts_of(cfg)
    tried, total, fallback_reject = [], 0.0, None
    t_w = time.time()
    pre = float(cfg.get("video_qc_prewait_s", 0))   # Tariq 2026-12-20: was 1800 s per beat - a slow verdict pends instead
    while pre > 0 and pending() and not stop() and time.time() - t_w < pre:
        sleep(min(30, max(1, pre)))
    jd = item.get("job_dir")
    for acct in accounts:
        if jd and job_disabled(jd):
            break
        rid = f"{rid_base}_{acct}" if len(accounts) > 1 else rid_base
        it = dict(item, account=acct)
        v, why, secs = asker(rid, it, timeout_s, stop)
        total += float(secs or 0)
        tried.append({"account": acct, "verdict": v, "reason": str(why)[:240]})
        if v == "PASS":
            clean, missing = clean_reason(why)
            if missing:
                return v, why, total, tried, acct
            return v, why, total, tried, acct
        if v == "REJECT":
            clean, missing = clean_reason(why)
            if missing:
                fallback_reject = (why, acct)
                continue
            if item.get("real") and recognisability_only(clean):
                return "PASS", f"GREEN - recognisability only in real footage: {clean}", total, tried, acct
            return v, why, total, tried, acct
        if ABSENT.search(str(why or "")):
            continue
    if fallback_reject:
        return "REJECT", fallback_reject[0], total, tried, fallback_reject[1]
    return None, "all QC accounts failed", total, tried, ""


def targets(job, flagged=()):
    job = Path(job)
    try:
        state = json.loads((job / "build" / "conveyor" / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    try:
        pool = json.loads((job / "build" / "conveyor" / "pool.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pool = {}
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
        if not f or rec.get("rung") in ("source", "card") or not str(f).endswith(".mp4"):
            continue
        clip = job / f
        if not clip.is_file():
            continue
        line, prompt = vo.get(bid, ("", ""))
        out.append({"bid": bid, "clip": str(clip), "prompt": (pool.get(bid) or {}).get("shot") or prompt or line,
                    "vo": line, "rung": rec.get("rung"), "real": _real(rec),
                    "flagged": any(x in fl for x in [bid] + bid.split("_"))})
    out.sort(key=lambda x: not x["flagged"])
    return out


def _real(rec):
    if rec.get("origin") in ("real", "ai"):
        return rec["origin"] == "real"
    why = str(rec.get("why") or "").lower()
    return rec.get("rung") in REAL_RUNGS and not any(k in why for k in ("generated", "kodagen", "_gen"))


def _append_record(job, rec):
    store = load_store(job)
    store.setdefault("records", []).append(rec)
    save_store(job, store)
    return store


def gate_beat(cfg, job, *, bid, clip, prompt, vo, real, people, rung, more_rungs, log, stop=lambda: False, asker=None,
              pending=None, sleep=time.sleep):
    """Pre-assembly enforce gate. -> (action, record) with action in allow | reject_soft | reject_hard | absent | floor."""
    job = Path(job)
    if not enforce_on(cfg):
        return "allow", {}
    if job_disabled(job) and not cfg.get("video_qc_never_disable", True):
        rec = {"verdict": None, "reason": "video QC disabled for this job"}
        try:
            from . import revisit
            revisit.plant(job, beat_id=bid, stage="video_qc", rung="video_qc", failure_class="service_absent",
                          reason="video QC disabled (all accounts absent)")
        except Exception:
            pass
        return "absent", rec
    if not str(clip).endswith(".mp4"):
        return "allow", {}
    mode = mode_of(cfg)
    timeout_s = int(cfg.get("video_qc_enforce_timeout_s", 180))
    item = {"bid": bid, "clip": str(clip), "prompt": prompt, "vo": vo, "real": real, "people": tuple(people or ()),
            "job": job.name, "job_dir": job, "rung": rung}
    keep = job / "build" / "video_qc"
    keep.mkdir(parents=True, exist_ok=True)
    copy = keep / f"{bid}_{rung}.mp4"
    try:
        shutil.copyfile(clip, copy)
    except OSError as e:
        msg = f"clip not copied ({e})"
        try:
            from . import revisit
            revisit.plant(job, beat_id=bid, stage="video_qc", rung="video_qc", failure_class="service_absent", reason=msg)
        except Exception:
            pass
        return "absent", {"verdict": None, "reason": msg}
    item["clip"] = str(copy)
    v, why, secs, tried, acct = ask_accounts(cfg, f"qc_{job.name}_{bid}", item, timeout_s, stop, asker=asker,
                                             pending=pending, sleep=sleep)
    rec = {"job": job.name, "bid": bid, "rung": rung, "mode": mode, "verdict": v, "account": acct, "accounts_tried": tried,
           "secs": secs, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    clean, missing = clean_reason(why) if v else (str(why), False)
    rec.update(reason=(clean if v else str(why))[:300], raw=str(why)[:2000], reason_missing=missing)
    _append_record(job, rec)
    if v == "PASS":
        log(f"  {bid}: video QC (enforce): PASS - {rec['reason'][:120]} ({secs} s, account {acct or '?'})")
        return "allow", rec
    if v == "REJECT":
        sev = reject_severity(clean)
        log(f"  {bid}: video QC (enforce): REJECT ({sev}) - {clean[:120]} ({secs} s)")
        try:
            from . import revisit
            revisit.plant(job, beat_id=bid, stage="video_qc", rung="video_qc", failure_class="deterministic",
                          reason=f"REJECT: {clean[:200]}")
        except Exception:
            pass
        if sev == "hard":
            return "floor", rec
        return "reject_soft" if sev == "soft" else "reject_hard", rec
    if cfg.get("video_qc_never_disable", True):
        # Tariq 2026-12-20 (job 20261220_014200: Koda's REJECT of s0_0 came back 5 h after a 180 s wait, and that one timeout
        # switched QC off for the whole job - 35 clips went in unchecked): a slow verdict is PENDING, never a disable. The ask
        # stays open; collect() reads the late verdict before assembly and a REJECT re-walks the beat.
        log(f"  {bid}: video QC (enforce): no verdict yet after {secs} s - PENDING, collected before assembly")
        rec["pending"] = True
        return "absent", rec
    if not job_disabled(job):
        _loud_disable(job, cfg, str(why)[:200], [t["account"] for t in tried], log, beat_id=bid)
    log(f"  {bid}: video QC (enforce): no verdict / absent - next rung ({secs} s)")
    return "absent", rec


def _left(key, log):
    st = _QUEUE.pop(key, None)
    if not st or not st["left"]:
        return
    try:
        (Path(key) / "build" / "video_qc_queue.json").unlink()
    except OSError:
        pass
    job = Path(key)
    store = load_store(job)
    mode = st.get("mode") or "shadow"
    recs = store.get("records") or []
    recs += [{"job": job.name, "bid": b, "verdict": None, "reason": "not checked - process exited", "mode": mode, "secs": 0.0}
             for b in st["left"]]
    store["records"] = recs
    save_store(job, store)
    log(f"video QC: {len(st['left'])} clip(s) not checked - process exited ({', '.join(st['left'][:12])})")


def _save_queue(key):
    q = Path(key) / "build" / "video_qc_queue.json"
    try:
        left = (_QUEUE.get(key) or {}).get("left")
        if left:
            q.write_text(json.dumps({"left": left, "pid": os.getpid()}), encoding="utf-8")
        elif q.exists():
            q.unlink()
    except OSError:
        pass


def sweep(jobs_root, log=print):
    n = 0
    for q in Path(jobs_root).glob("*/build/video_qc_queue.json"):
        job = q.parents[1]
        if str(job) in _QUEUE:
            continue
        try:
            left = json.loads(q.read_text(encoding="utf-8")).get("left") or []
            store = load_store(job)
            recs = store.get("records") or []
            done = {r.get("bid") for r in recs}
            add = [{"job": job.name, "bid": b, "verdict": None, "reason": "not checked - process killed", "mode": "shadow",
                    "secs": 0.0} for b in left if b not in done]
            store["records"] = recs + add
            save_store(job, store)
            q.unlink()
            n += len(add)
            if add:
                log(f"video QC: {job.name}: {len(add)} clip(s) were not checked - process killed")
        except (OSError, ValueError):
            continue
    return n


def summary(records):
    k = {"PASS": 0, "REJECT": 0, None: 0}
    bare = 0
    for r in records:
        if r.get("verdict") and r.get("reason_missing"):
            bare += 1
            continue
        k[r["verdict"]] = k.get(r["verdict"], 0) + 1
    return (f"{len(records)} clip(s): {k['PASS']} PASS, {k['REJECT']} REJECT, {k[None]} no verdict"
            + (f", {bare} verdict(s) without a reason (not counted)" if bare else ""))


def run(cfg, job, log=print, stop=lambda: False, asker=None, pending=None, sleep=time.sleep, flagged=()):
    job = Path(job)
    mode = mode_of(cfg)
    if mode == "off":
        return []
    if mode == "enforce":
        return []
    single = asker or (lambda rid, it, t, st: ask(cfg, rid, it, t, stop=st, account=it.get("account", "primary")))
    if pending is None:
        from . import stock_exchange as sx
        pending = lambda: stock_open(sx.repo(cfg))
    items = targets(job, flagged)
    if not items:
        return []
    (job / "build" / "video_qc").mkdir(parents=True, exist_ok=True)
    timeout_s = int(cfg.get("video_qc_timeout_s", 720))
    records, key = [], str(job)
    _QUEUE[key] = {"left": [x["bid"] for x in items], "records": records, "mode": mode}
    atexit.register(_left, key, log)
    _save_queue(key)
    log(f"video QC ({mode}): {len(items)} clip(s) to Koda one at a time, in the background - nothing changes")
    store = load_store(job)
    for it in items:
        if stop() or store.get("disabled"):
            break
        rec = {"job": job.name, "bid": it["bid"], "rung": it["rung"], "flagged": it["flagged"], "mode": mode,
               "verdict": None, "reason": "", "secs": 0.0, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        if store.get("disabled"):
            rec["reason"] = f"inspector off for this job: {store.get('disable_reason', '')}"
            records.append(rec)
            continue
        copy = job / "build" / "video_qc" / f"{it['bid']}.mp4"
        try:
            shutil.copyfile(it["clip"], copy)
        except OSError as e:
            rec["reason"] = f"clip not copied ({e})"
            records.append(rec)
            continue
        v, why, secs, tried, acct = ask_accounts(cfg, f"qc_{job.name}_{it['bid']}", dict(it, clip=str(copy), job=job.name,
                                                                                         job_dir=job), timeout_s, stop,
                                                 asker=single, pending=pending, sleep=sleep)
        clean, missing = clean_reason(why) if v else (str(why), False)
        rec.update(verdict=v, reason=clean[:300], secs=secs, raw=str(why)[:2000], reason_missing=missing,
                   accounts_tried=tried, account=acct)
        if v is None and not store.get("disabled"):
            _loud_disable(job, cfg, str(why)[:200], [t["account"] for t in tried], log)
            store = load_store(job)
        records.append(rec)
        if it["bid"] in _QUEUE.get(key, {}).get("left", []):
            _QUEUE[key]["left"].remove(it["bid"])
            _save_queue(key)
        log(f"  {it['bid']}: video QC ({mode}): {rec['verdict'] or 'no verdict'} - {rec['reason'][:140]} ({rec['secs']} s)")
        store["records"] = records
        save_store(job, store)
    if stop() and _QUEUE.get(key, {}).get("left"):
        records += [{"job": job.name, "bid": b, "verdict": None, "reason": "not checked - stopped", "mode": mode, "secs": 0.0}
                    for b in _QUEUE[key]["left"]]
    _QUEUE.pop(key, None)
    _save_queue(key)
    store = load_store(job)
    store["records"] = records
    save_store(job, store)
    log(f"video QC ({mode}) done: {summary(records)}")
    try:
        from .pipeline import Job
        kw = {"video_qc": summary(records)}
        if store.get("disabled"):
            kw["video_qc_disabled"] = True
            kw["video_qc_alert"] = store.get("disable_reason") or "Video QC disabled"
        Job(job).save(**kw)
    except Exception:
        pass
    return records


def start(cfg, job, log=print, flagged=()):
    if mode_of(cfg) != "shadow":
        return None
    try:
        sweep(Path(job).parent, log)
    except Exception:
        pass
    key = str(Path(job))
    t = _RUNNING.get(key)
    if t and t.is_alive():
        return t
    t = threading.Thread(target=run, args=(cfg, job, log), kwargs={"flagged": flagged}, daemon=True,
                         name=f"video-qc-{Path(job).name}")
    _RUNNING[key] = t
    t.start()
    return t

# ------------------------------------------------------------------ spec 12-19 item 3: absent QC keeps clips
def route_preflight(cfg, job, log=print, prober=None):
    """Before the first beat: is Koda's QC route usable? Reads the exchange repo and the newest QC results (no interactive
    login). -> {"ok": True | False | None, "why"}. Known absent -> QC is marked absent for the job up front, so no beat waits
    minutes for a verdict that cannot come; landed clips are kept and flagged (pending_gate checks them if QC comes back)."""
    if mode_of(cfg) == "off":
        return {"ok": None, "why": "QC off in settings"}
    from . import stock_exchange as sx
    try:
        rp = sx.repo(cfg)
    except Exception as e:
        rp = None
    if rp is None or not (Path(rp) / ".git").exists():
        out = {"ok": False, "why": "claude-exchange repo missing: Koda cannot be asked"}
    else:
        seen = {a: probe_account(cfg, a, log, prober=prober) for a in accounts_of(cfg)}
        oks = [ok for ok, _ in seen.values()]
        detail = "; ".join(f"{a}: {w}" for a, (_, w) in seen.items())[:300]
        if any(ok is True for ok in oks):
            out = {"ok": True, "why": f"QC answering ({detail})"}
        elif oks and all(ok is False for ok in oks):
            out = {"ok": False, "why": f"every QC account's last answer was absent ({detail})"}
        else:
            out = {"ok": None, "why": f"QC state unknown; asked per clip ({detail})"}
    if out["ok"] is False and not job_disabled(job):
        _loud_disable(job, cfg, "preflight: " + out["why"], list(accounts_of(cfg)), log)
    return out


def _pending_path(job):
    return Path(job) / "build" / "video_qc_pending.json"


def load_pending(job):
    try: return json.loads(_pending_path(job).read_text(encoding="utf-8"))
    except (OSError, ValueError): return {}


def mark_pending(job, *, bid, rung, clip, prompt, vo, real, people):
    """A clip kept without a QC verdict (service absent). Never a pass: flagged in revisit and listed for pending_gate."""
    job = Path(job)
    d = load_pending(job)
    d[bid] = {"bid": bid, "rung": rung, "clip": str(clip), "prompt": str(prompt or "")[:1500], "vo": str(vo or "")[:1500],
              "real": bool(real), "people": list(people or ()), "verdict": None, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    (job / "build").mkdir(parents=True, exist_ok=True)
    _pending_path(job).write_text(json.dumps(d, indent=1), encoding="utf-8")
    try:
        from . import revisit
        revisit.plant(job, beat_id=bid, stage="video_qc", rung=rung, failure_class="service_absent",
                      reason="clip kept without QC verdict (QC absent); checked before assembly if QC is alive")
    except Exception:
        pass


def late_result(cfg, job, bid):
    """Koda's verdict on this beat's QC ask, if it has come back (stock_results/qc_<job>_<bid>.json). -> (verdict, reason) or None."""
    try:
        from . import stock_exchange as sx
        rp = sx.repo(cfg)
        try: sx._pull(rp)
        except Exception: pass
        f = rp / "stock_results" / f"qc_{Path(job).name}_{bid}.json"
        if not f.is_file(): return None
        v, why = verdict_of(json.loads(f.read_text(encoding="utf-8-sig")))
        return (v, str(why or "")) if v in ("PASS", "REJECT") else None
    except Exception:
        return None


def _asked_in_exchange(cfg, job, bid):
    """The QC ask for this beat is really out (stock_requests/qc_<job>_<bid>*.json in the exchange)."""
    try:
        from . import stock_exchange as sx
        return any((sx.repo(cfg) / "stock_requests").glob(f"qc_{Path(job).name}_{bid}*.json"))
    except Exception:
        return False


def collect(cfg, job, log=print, stop=lambda: False, sleep=time.sleep, now=time.time):
    """Tariq 2026-12-20: before assembly, every clip kept while its QC verdict was pending gets that verdict - waiting up to
    koda_pend_hard_cap_min from its ask. -> {bid: "PASS" | "REJECT" | "absent"} (absent = still nothing at the cap: flagged,
    never counted as a pass)."""
    job = Path(job)
    d = load_pending(job)
    todo = [r for r in d.values() if r.get("verdict") is None]
    if not todo: return {}
    cap = float(cfg.get("koda_pend_hard_cap_min", 90)) * 60; poll = float(cfg.get("koda_pend_poll_secs", 30))
    log(f"Video QC: collecting {len(todo)} pending verdict(s) before assembly (cap {cap / 60:.0f} min from each ask)")
    def asked(r):
        try: return time.mktime(time.strptime(r.get("at", ""), "%Y-%m-%dT%H:%M:%S"))
        except (ValueError, TypeError): return now()
    out = {}
    while todo and not stop():
        left = []
        for r in todo:
            got = late_result(cfg, job, r["bid"])
            if got:
                r["verdict"], r["reason"] = got[0], got[1][:300]; out[r["bid"]] = got[0]
                _append_record(job, {"job": job.name, "bid": r["bid"], "rung": r.get("rung"), "mode": "enforce", "verdict": got[0],
                                     "reason": got[1][:300], "late": True, "at": time.strftime("%Y-%m-%dT%H:%M:%S")})
                log(f"  {r['bid']}: video QC (late): {got[0]} - {got[1][:120]}")
            elif not _asked_in_exchange(cfg, job, r["bid"]) or now() - asked(r) >= cap:   # never asked: nothing will come
                r["verdict"] = "absent"; out[r["bid"]] = "absent"
                log(f"  {r['bid']}: video QC: NO VERDICT after {cap / 60:.0f} min - kept, FLAGGED unverified (never a pass)")
                try:
                    from . import revisit
                    revisit.plant(job, beat_id=r["bid"], stage="video_qc", rung=r.get("rung") or "?", failure_class="qc_absent_final",
                                  reason="no QC verdict by the cap; kept unverified for Tariq's review")
                except Exception:
                    pass
            else:
                left.append(r)
        _pending_path(job).write_text(json.dumps(d, indent=1), encoding="utf-8")
        todo = left
        if todo: sleep(poll)
    return out


def pending_gate(cfg, job, log=print, stop=lambda: False, asker=None, sleep=time.sleep):
    """Before assembly, ONLY when QC is alive: ask for a verdict on every kept-unverified clip. A REJECT flags the beat for
    the splice repair (revisit, from gate_beat); nothing is dropped here. -> {"checked", "rejected", "left", "skipped"}."""
    job = Path(job)
    d = load_pending(job)
    todo = [r for r in d.values() if r.get("verdict") is None]
    res = {"checked": 0, "rejected": 0, "left": len(todo), "skipped": ""}
    if not todo:
        return res
    if not enforce_on(cfg) or job_disabled(job):
        res["skipped"] = "QC absent/off"
        log(f"Pre-assembly QC: skipped (QC absent); {len(todo)} kept clip(s) stay UNVERIFIED and flagged - never counted as passed")
        return res
    for r in todo:
        if stop(): break
        if not Path(r["clip"]).is_file():
            r["verdict"] = "missing"; continue
        action, rec = gate_beat(cfg, job, bid=r["bid"], clip=r["clip"], prompt=r["prompt"], vo=r["vo"], real=r["real"],
                                people=r["people"], rung=r["rung"], more_rungs=[], log=log, stop=stop, asker=asker, sleep=sleep)
        if action == "absent":
            log("Pre-assembly QC: service went absent again; the rest stay flagged"); break
        r["verdict"] = (rec or {}).get("verdict") or action
        res["checked"] += 1
        if action != "allow": res["rejected"] += 1
    _pending_path(job).write_text(json.dumps(d, indent=1), encoding="utf-8")
    res["left"] = sum(1 for r in d.values() if r.get("verdict") is None)
    log(f"Pre-assembly QC: {res['checked']} kept clip(s) checked, {res['rejected']} flagged for repair, {res['left']} still unverified")
    return res
