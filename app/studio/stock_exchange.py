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
import os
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
FAILED = {"card", "pattern", "motion", "hold", "text_card", "fallback_card", "blur_card"}   # the local picture failed
STYLE = re.compile(r"\b(16:9|9:16|photorealistic|cinematic( lighting)?|shallow depth of field|bokeh|4k|8k|hdr|high detail|"
                   r"no readable text|no people|no text|film grain|soft (gray |grey )?daylight|dramatic lighting)\b", re.I)
_lock = threading.RLock()          # job ledger reads/writes only (never held across git network I/O)
_git_lock = threading.RLock()      # one exchange git pull/commit/push at a time
NOTE_LOCK_WAIT = 2.0               # beat walk must never wait on Muse bookkeeping
_deferred_notes = []
_defer_lock = threading.Lock()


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
        if out and len(out) + len(w) > words:
            if len(out) < 4: out += w   # "A vast, dimly lit data center hallway with ...": "A vast" alone is no search (canary 2)
            break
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


def _wait_lock(lock, timeout, stop=None):
    """Try to take `lock` within `timeout` s, polling `stop()`. -> True when held (caller must release)."""
    stop = stop or (lambda: False)
    end = time.time() + max(0.0, float(timeout or 0))
    while True:
        if stop():
            return False
        if lock.acquire(blocking=False):
            return True
        if time.time() >= end:
            return False
        time.sleep(min(0.05, end - time.time()))


def _queue_deferred(job, kind, bid, rung, log):
    with _defer_lock:
        _deferred_notes.append((Path(job), kind, bid, rung, log))
    threading.Thread(target=_flush_deferred, daemon=True, name="stock-defer").start()


def _flush_deferred(log=print):
    while True:
        with _defer_lock:
            if not _deferred_notes:
                return
            job, kind, bid, rung, lg = _deferred_notes.pop(0)
        try:
            if not note(job, kind, bid, rung, log=lg):
                with _defer_lock:
                    _deferred_notes.append((job, kind, bid, rung, lg))
                return
        except Exception:
            return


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


def _rid(job, kind, bid):
    return f"{Path(job).name}_{'short_' if kind == 'short' else ''}{bid}"


def _entry(job, kind, bid, shot, vo, queries, fallback, person=""):
    """One beat's request, or None (no picture to find, a figures beat, or a stranger standing in for a named person).
    person: owner 2026-12-10 - a known person, asked for by name in context: free / public-domain footage of THEM, used
    unmodified (never upscaled or cropped), the face must be on screen."""
    if not (shot or vo): return None
    try:
        from . import atlas_beats
        if atlas_beats.kind(vo): return None   # figures: a chart, not stock
    except Exception:
        pass
    job = Path(job); short = kind == "short"
    query = compact(queries[0] if queries else shot) or compact(vo)
    named = []
    if not person:
        try:   # Phase A 2026-12-19 (owner): a line about someone is ASKED, naming the person and the context - never skipped
            from . import footage
            named = [n for n in footage._people_from_prose(vo) if str(n).strip()][:3]
        except Exception:
            named = []
    e = {"request_id": _rid(job, kind, bid), "beat": bid, "kind": "short" if short else "explainer", "query": query,
            "shot": _tidy(STYLE.sub("", shot))[:300],
            "orient": "portrait" if short else "landscape", "min_secs": 5, "min_height": MIN_H,
            "prefer_height": 1080, "low_res_ok": True, "licence": LICENCE,
            "ask": f"Find a free stock video of {query} that allows commercial use.", "people_allowed": True,
            "context": " ".join(str(vo or "").split())[:400],
            "provenance": PROVENANCE_ASK,
            "fallback_used": str(fallback or "none"),
            "target_path": str(job / "assets" / f"{'short_' if short else ''}{bid}_stock.mp4")}
    if named and not person:
        who = ", ".join(named)
        e.update(people_named=who,
                 ask=(f"Find a free video for this line: \"{e['context'][:240]}\". It is about {who}. Best: licence-free footage "
                      f"of {who} themself in this context (public domain, CC0, CC BY - a known person on licence-free footage "
                      f"is GREEN). Search official sources too (city / government press videos, C-SPAN, Wikimedia Commons). Never a "
                      f"stranger, an actor or a lookalike shown as {who}, and never a generic person in their place: if no real "
                      f"footage of {who} exists, a fitting scene of the place / thing the line is about ({query})."))
    if person:
        e.update(person=person, must_show=person, unmodified=True, people_allowed=True,
                 ask=(f"Find a free video of {person} - {query} - that allows commercial use (public domain, CC0 or CC BY; "
                      f"government / press-pool public-domain footage is ideal). It must show {person} themself in this "
                      f"context, never a lookalike or an actor. It will be used unmodified, with credit."))
    return e


# Koda 2026-12-29: besides stock, a request may WANT a licence-free image, a finished animated still (MP4, eased zoom / pan,
# no overlay) or a drawn scene (charts, counters, diagrams, 1080p). Same exchange, same cap; one request per beat, only for a
# beat whose own ladder came up short. The pipeline asks for media; who makes it stays behind the curtain (addendum 12-19).
KIND_WEAK = {"stylized"}   # a weak lock the stock ask never covered (FAILED beats are asked too)
KIND_LONG_S = 8.0          # a made beat this long gets a moving still, not a picture held still


def _figures(vo):
    try:
        from . import atlas_beats
        return bool(atlas_beats.kind(vo))
    except Exception:
        return False


def _beat_secs(job, kind, bid, vo):
    if kind == "short":
        try:
            return float(json.loads((Path(job) / "short" / "timings.json").read_text(encoding="utf-8"))[bid]["dur"])
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return max(4.0, len(str(vo or "").split()) / 2.5)


def _kind_entry(job, kind, bid, shot, vo, fallback, use=None):
    """ONE request for finished media of a wanted kind. -> entry or None."""
    if not (shot or vo): return None
    job = Path(job); short = kind == "short"
    secs = _beat_secs(job, kind, bid, vo)
    want = "drawn_scene" if (_figures(vo) or use == "animate") else ("animated_still" if secs >= KIND_LONG_S else "image")
    pic = _tidy(STYLE.sub("", shot or ""))[:300]; line = " ".join(str(vo or "").split())[:400]
    frame = "9:16" if short else "16:9"; media = "image" if want == "image" else "video"
    what = {"image": f"ONE licence-free {frame} still (a photo or picture) of: {pic or line[:200]}",
            "animated_still": f"ONE finished {frame} animated still ({secs:.0f} s, eased zoom / pan, no overlay) of: {pic or line[:200]}",
            "drawn_scene": f"ONE {frame} drawn scene ({secs:.0f} s, 1080p: a chart, counter or diagram) that shows exactly what this "
                           f"line says, its figures and nothing more"}[want]
    return {"request_id": _rid(job, kind, bid) + "_kind", "beat": bid, "kind": "short" if short else "explainer",
            "want": want, "media": media, "subject": pic or line[:200], "query": compact(pic or line), "shot": pic,
            "context": line, "duration": round(secs, 1), "frame": frame, "orient": "portrait" if short else "landscape",
            "min_height": MIN_H, "licence": LICENCE, "made_ok": want == "drawn_scene", "people_allowed": False,
            "provenance": PROVENANCE_ASK, "fallback_used": str(fallback or "none"),
            "ask": (f"For this line: \"{line[:300]}\" - deliver {what}. No captions burned in (a drawn scene shows only its own "
                    f"figures and labels). A named real person is never drawn or stood in for."),
            "target_path": str(job / "assets" / f"{'short_' if short else ''}{bid}_kind{'.jpg' if media == 'image' else '.mp4'}")}


def _filled_in_plan(job):
    """Beats our own plan-stage stock search already filled (the Short's stock picks, the explainer's prefetch 'found'):
    Muse is only asked for what that search could not find. -> {(kind, beat id)}"""
    out = set()
    try:
        for bid, picks in json.loads((job / "short" / "stock" / "pick.json").read_text(encoding="utf-8")).items():
            if picks: out.add(("short", bid))
    except (OSError, ValueError, AttributeError): pass
    try:
        for bid, st in (json.loads((job / "build" / "stock_prefetch.json").read_text(encoding="utf-8")).get("beats") or {}).items():
            if st == "found": out.add(("long", bid))
    except (OSError, ValueError, AttributeError): pass
    return out


def _gen_entry(job, kind, bid, shot, vo):
    """owner 2026-12-16 (rung order, makers: Cloudflare, ImageBot, KODA IMAGE GENERATION, Grok, ChatGPT, Meta): Koda makes a
    still for a made beat. Asked at planning time so it can be ready when the beat's makers step comes; never waited for.
    Its own request id (<beat>_gen), so the beat's stock ask stays separate. Capped by koda_max_per_job (her only limit)."""
    if not (shot or vo): return None
    job = Path(job); short = kind == "short"
    prompt = _tidy(STYLE.sub("", shot or vo))[:400]
    return {"request_id": _rid(job, kind, bid) + "_gen", "beat": bid, "kind": "short" if short else "explainer",
            "generate": True, "want": "image", "media": "image", "query": compact(prompt), "shot": prompt,
            "orient": "portrait" if short else "landscape", "people_allowed": False,
            "ask": (f"Generate one {'9:16 portrait' if short else '16:9 landscape'} photorealistic picture: {prompt}. "
                    f"No text, no logos. A named real person in the line is shown as themself (check the face), never a lookalike; never "
                    f"doing anything the line does not state."),
            "fallback_used": "makers", "target_path": str(job / "assets" / f"{'short_' if short else ''}{bid}_kodagen.jpg")}


def _recon_entry(job, kind, bid, prompt, event=""):
    """Tariq 2026-12-20: a physical event conjured behind the curtain as an AI RECONSTRUCTION video (whole arc), from public
    data. Own request id (<beat>_recon). The studio labels it on screen; Koda never burns text in."""
    if not prompt: return None
    job = Path(job); short = kind == "short"
    shape = "9:16 portrait" if short else "16:9 landscape"
    return {"request_id": _rid(job, kind, bid) + "_recon", "beat": bid, "kind": "short" if short else "explainer",
            "generate": True, "reconstruct": True, "event": event, "want": "video", "media": "video", "query": compact(prompt),
            "shot": prompt[:600], "orient": "portrait" if short else "landscape", "people_allowed": True,
            "ask": (f"Conjure one {shape} AI reconstruction video (8-15 s, one continuous shot) of this real event, from public "
                    f"data: {prompt[:600]} No text or captions burned in (the studio adds the AI RECONSTRUCTION label)."),
            "fallback_used": "makers", "target_path": str(job / "assets" / f"{'short_' if short else ''}{bid}_recon.mp4")}


def _media_entry(job, bid, shot, vo, of=""):
    """Tariq 2026-12-21: Koda answered not_found for a long-video beat's stock ask - ONE follow-up ask for finished MEDIA for
    that line, found or made, her choice (owner addendum 12-19: the pipeline asks Koda for media; what she does behind the
    ask is hers - so this is not a "generate" ask and koda_generate_on does not gate it). Own request id (<beat>_media).
    The studio labels made media on screen; Koda never burns text in."""
    if not (shot or vo): return None
    job = Path(job); line = " ".join(str(vo or "").split())[:400]; pic = _tidy(STYLE.sub("", shot or ""))[:400]
    return {"request_id": _rid(job, "long", bid) + "_media", "beat": bid, "kind": "explainer", "media_followup": True,
            "made_ok": True, "chase_of": of, "want": "video", "media": "video", "query": compact(pic or line), "shot": pic,
            "context": line, "orient": "landscape", "min_secs": 5, "people_allowed": True, "licence": LICENCE,
            "ask": (f"No free stock was found for this beat. Deliver ONE finished 16:9 landscape video (8-15 s) for this line: "
                    f"\"{line[:300]}\". Picture: {pic or line[:200]}. Found or made, your choice. If made, say so in the result "
                    f"(licence 'generated'); no text or captions burned in (the studio adds the AI ILLUSTRATION label). A named real "
                    f"person is shown as themself, never a lookalike, and never doing anything the line does not state."),
            "fallback_used": "koda_not_found", "target_path": str(job / "assets" / f"{bid}_media.mp4")}


def ready_media(cfg, job, kind, bid, log=print):
    """Koda's follow-up media for a beat whose stock ask was not_found, if it is already here and verified, else None."""
    return ready(cfg, job, kind, bid, log, suffix="_media")


def ready_recon(cfg, job, kind, bid, log=print):
    """Koda's reconstruction clip for this beat, if it is already here and verified -> (path, result), else None."""
    return ready(cfg, job, kind, bid, log, suffix="_recon")


def pending(cfg, job, kind, bid, suffix="", now=None):
    """Tariq 2026-12-20 (pend and come back): -> seconds the request has been out when it was SENT and is still open (no result
    yet, not closed), else None. A request never sent, or already answered / closed, is not pending."""
    try:
        job = Path(job); led = _read(job); e = led["requests"].get(_rid(job, kind, bid) + suffix)
        if e and not e.get("closed") and not e.get("batch") and e.get("queued_at"):
            return 0.0   # 12-31: queued for her next batch - still hers, its clock starts when that batch is sent
        if not e or e.get("closed") or not e.get("batch") or not led.get("sent"): return None
        rp = repo(cfg)
        if (rp / "stock_results" / f"{e['request_id']}.json").is_file(): return None
        at = float(e.get("sent_at") or (led.get("sent") or {}).get("at") or 0)
        return max(0.0, (now or time.time()) - at) if at else None
    except Exception:
        return None


_HARD = re.compile(r"\b(\w+ing|crowd|soldiers?|workers?|people|men|women|children|hands?|fight\w*|race|chase|explo\w+|"
                   r"collid\w+|crash\w*|figures?|statues?|ritual|ceremony|battle|march\w*|protest\w*|riot\w*)\b", re.I)


def gen_priority(e):
    """Grok Bot review 2026-12-16: Koda's 12 generated pictures go where the free makers (Cloudflare, ImageBot) do worst -
    figures and action (people doing things, crowds, motion) - not simply the first 12 beats. Higher = asked first."""
    return len(_HARD.findall(str(e.get("shot") or "")))


def plan_requests(job, cfg=None, log=print):
    """owner 2026-12-10 ("don't blindly ask for stock ... physics, a germ spread, charts, graphics which can be animated don't
    go to koda"): the beats the media plan judged STOCK, with its search term. No media plan: every picture beat except source
    moments and figures (the older rule). -> [request]"""
    from . import media_plan
    job = Path(job); out = []
    planned = (job / "build" / media_plan.FILE).is_file()
    # Tariq 2026-12-21: our own stock search's picks rarely matched the narration and Koda (who QCs, and can render a fitting
    # clip herself) never saw those beats. koda_stock_first: every picture beat is asked of Koda; her delivery replaces the pick.
    filled = set() if (cfg or {}).get("koda_stock_first", True) else _filled_in_plan(job)
    try:
        from . import conveyor
        fold = conveyor.folded(cfg or {}, json.loads((job / "plan.json").read_text(encoding="utf-8")))
    except Exception:
        fold = {}
    skipped = []
    for b in media_plan.beats_of(job):
        if b["source"] or (b["kind"], b["id"]) in filled: continue
        if b["kind"] == "long" and b["id"] in fold:   # job 141425: ~20 clips came for beats the belt never walks
            skipped.append(f"{b['id']} (folded into {fold[b['id']]})"); continue
        e = media_plan.use(job, b["kind"], b["id"]) if planned else None
        # owner 2026-12-10 ("turn the stock search back on ... send requests to the exchange so Koda can download the videos;
        # if Koda delivers a clip, use it"): every picture beat is asked of Koda, not only the ones the plan judged stock -
        # a $40 Trillion job judged every beat "ai" and Koda was asked for nothing. Planned animations (charts, physics,
        # maps) are never asked. Beats judged stock go first under the cap; a delivered clip replaces the beat's picture.
        if planned and e and e.get("use") == "animate": continue
        judged = "planned" if (not planned or (e or {}).get("use") == "stock") else "planned_ai"
        r = _entry(job, b["kind"], b["id"], b["shot"], b["vo"], ([e["query"]] if e and e.get("query") else []) + b["queries"],
                   judged, person=(e or {}).get("person", ""))
        if r: out.append(r)
        if planned and e and e.get("use") == "reconstruct" and (cfg or {}).get("koda_reconstruct_on", True):
            rc = _recon_entry(job, b["kind"], b["id"], e.get("prompt") or b["shot"] or b["vo"], e.get("event", ""))
            if rc: out.append(rc)
        if not b["source"] and (not planned or (e or {}).get("use") not in ("stock", "animate", "reconstruct")):   # a MADE beat: Koda may draw it
            g = _gen_entry(job, b["kind"], b["id"], b["shot"], b["vo"])
            if g: out.append(g)
    if skipped: log(f"Stock requests: {len(skipped)} beat(s) not asked - folded into a neighbour's picture: {', '.join(skipped[:20])}")
    return out


def send_plan(cfg, job, log=print, flow_ids=()):
    """At the end of planning, after our own stock search: the job's ONE batch - the stock beats that search left empty - so
    Muse works while the job renders. flow_ids: the long video's beats in its Flow batch - Koda's generated pictures go to
    the beats Flow does NOT cover first (Grok 12-16). Never raises."""
    try:
        if not on(cfg): return None
        reqs = plan_requests(job, cfg, log)
        with _lock:
            led = _read(job)
            if led.get("sent"): return None
            for e in reqs: led["requests"].setdefault(e["request_id"], e)
            led["planned"] = True
            if flow_ids: led["flow_ids"] = sorted(set(flow_ids))
            _write(job, led)
        if not reqs: log("Stock requests: no beat to ask Muse for"); return None
        return send(cfg, job, log)
    except Exception as e:
        log(f"Stock requests: plan batch not sent ({type(e).__name__}: {str(e)[:120]})")
        return None


def note(job, kind, bid, rung, log=print, cfg=None, stop=None):
    """A beat finished on `rung`. Real footage: its open request closes (a later clip would replace nothing). A local
    picture that failed (the beat ended on a card / pattern / drawn motion fallback): owner 2026-12-10 ("if local render is
    not possible or fails then give it to Koda") - a request for the job's late batch (never for a planned animation).
    Never blocks the beat walk on exchange git or a stuck background send(). Never raises."""
    try:
        if cfg is None:
            from . import config
            cfg = config.load()
        if not on(cfg): return False
        if stop and stop():
            return False
        job = Path(job); rid = _rid(job, kind, bid); r = str(rung or "")
        if not _wait_lock(_lock, NOTE_LOCK_WAIT, stop):
            log(f"  stock exchange: {bid} note deferred (ledger busy; not waiting on Muse git)")
            _queue_deferred(job, kind, bid, rung, log)
            return False
        try:
            led = _read(job); e = led["requests"].get(rid)
            if e and not e.get("closed") and r in REAL:
                e["closed"] = {"status": "filled_in_build", "rung": rung, "at": time.time()}; _write(job, led)
            kinds = bool(cfg.get("koda_kinds_on", True))
            if (r not in FAILED and not (kinds and r in KIND_WEAK)) or e or led["requests"].get(rid + "_kind"):
                return False
        finally:
            _lock.release()
        from . import media_plan
        use = media_plan.planned_use(job, kind, bid)
        shot, vo, queries = _beat_info(job, kind, bid)
        if kinds and (use in ("animate", "ai") or _figures(vo)):   # Koda 12-29: a drawn scene / image / animated still
            entry = _kind_entry(job, kind, bid, shot, vo, rung, use)
        elif use == "animate" or r not in FAILED:
            return False
        else:
            entry = _entry(job, kind, bid, shot, vo, queries, rung)
        if not entry: return False
        rid = entry["request_id"]
        if not _wait_lock(_lock, NOTE_LOCK_WAIT, stop):
            log(f"  stock exchange: {bid} note deferred (ledger busy; not waiting on Muse git)")
            _queue_deferred(job, kind, bid, rung, log)
            return False
        try:
            led = _read(job)
            if rid in led["requests"]:
                return False
            led["requests"][rid] = entry; _write(job, led)
        finally:
            _lock.release()
        log(f"  {bid}: the local picture failed ({rung}) - asked of Muse in the job's late batch "
            f"({entry.get('want', 'video')}: '{entry['query']}')")
        return True
    except Exception as e:
        log(f"  stock request for {bid} not noted ({type(e).__name__}: {str(e)[:100]})")
        return False


_pulled = {"t": 0.0}


def _pull(rp, every=30):
    """git pull at most every `every` s (the build asks per beat; never waits on the network for long)."""
    if time.time() - _pulled["t"] < every: return
    _pulled["t"] = time.time()
    try:
        with _git_lock:
            _git(rp, "pull", "--rebase", "--autostash", timeout=30)
    except Exception:
        pass


def request(cfg, job, bid, kind="long", log=print):
    """Harness rule 5 (12-22): stock as an abstract rung. request(beat) -> {"status": "delivered", "file", "result"} (a valid
    asset, used as delivered) | {"status": "pending", "secs"} (asked, no answer yet: come back later) | {"status": "failure",
    "why"} (fall to the next rung). Never re-judges a delivered result."""
    got = ready(cfg, job, kind, bid, log)
    if got: return {"status": "delivered", "file": got[0], "result": got[1]}
    secs = pending(cfg, job, kind, bid)
    if secs is not None: return {"status": "pending", "secs": secs}
    e = _read(Path(job))["requests"].get(_rid(Path(job), kind, bid))
    if not e: return {"status": "failure", "why": "not asked"}
    c = e.get("closed") or {}
    return {"status": "failure", "why": str(c.get("error") or c.get("status") or "no answer")}


def cancel(cfg, job, bid, kind="long", log=print):
    """Withdraw this beat's stock ask: closed as cancelled in the ledger, off the late-clip queue. -> True if it was open."""
    job = Path(job); rid = _rid(job, kind, bid)
    with _lock:
        led = _read(job); e = led["requests"].get(rid)
        if not e or e.get("closed"): return False
        e["closed"] = {"status": "cancelled", "at": time.time()}; _write(job, led)
    _late_done([rid])
    log(f"  {bid}: stock ask cancelled")
    return True


def ready_generated(cfg, job, kind, bid, log=print):
    """Koda's generated still for this beat, if it is already here and verified -> (path, result), else None. Never waits."""
    return ready(cfg, job, kind, bid, log, suffix="_gen")


def ready(cfg, job, kind, bid, log=print, suffix=""):
    """During the build: Muse's clip for this beat if it is already here and verified -> (path, result), else None. Never waits."""
    try:
        if not on(cfg): return None
        rp = repo(cfg); job = Path(job); rid = _rid(job, kind, bid) + suffix
        led = _read(job); e = led["requests"].get(rid)
        if not e or e.get("closed") or not led.get("sent") or not (rp / ".git").exists(): return None
        _pull(rp)
        rf = rp / "stock_results" / f"{rid}.json"
        if not rf.is_file(): return None
        res = json.loads(rf.read_text(encoding="utf-8-sig"))
        if res.get("status") != "delivered":
            close = {"status": res.get("status"), "at": time.time()}
            ok = False
        else:
            ok, why = verify(e, res)
            close = {"status": "delivered", "at": time.time(), "page_url": res.get("page_url"), "licence": res.get("licence"),
                     **({"in_build": True} if ok else {"spliced": False, "error": why})}
            provenance(job, kind, bid + suffix, res, used=ok, why="" if ok else why)
            if not ok and not licence_known(res.get("licence")):
                try:
                    from . import revisit
                    revisit.plant(job, beat_id=bid, stage="stock", rung="koda", failure_class="licence_unknown",
                                  reason=f"{bid}: {res.get('page_url') or res.get('source') or 'delivered clip'} - licence unknown")
                except Exception:
                    pass
        with _lock:
            led = _read(job)
            if rid in led["requests"]: led["requests"][rid]["closed"] = close; _write(job, led)
        if not ok:
            log(f"  {bid}: Muse's answer {res.get('status')}{'' if res.get('status') != 'delivered' else ' - ' + close.get('error', '')}; the ladder goes on")
            return None
        log(f"  {bid}: Muse's stock clip is here ({res.get('source')}, {res.get('licence')})")
        from .made_with import note as _made
        _made("Koda stock request", f"{e.get('ask') or e.get('query') or ''} -> {res.get('page_url') or res.get('source') or 'delivered clip'}")
        return Path(e["target_path"]), res
    except Exception as x:
        log(f"  {bid}: Muse's results not read ({type(x).__name__}: {str(x)[:80]})")
        return None


def credit(res):
    """The on-screen / description credit of a delivered clip (CC BY needs one; the others get it too)."""
    src = str(res.get("source") or "").strip(); lic = str(res.get("licence") or "").strip()
    return " · ".join(x for x in (src, lic.split(" (")[0]) if x)[:90]


def _git_env():
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    return env


def _git(rp, *args, timeout=90):
    from . import procs
    return procs.run_tree(["git", "-C", str(rp), *args], timeout=timeout, capture_output=True, text=True, env=_git_env())


def _push_exchange(rp, log=print):
    """pull / commit already done; push with one rebase retry. Never holds the ledger lock."""
    with _git_lock:
        p = _git(rp, "push")
        if p.returncode != 0:
            _git(rp, "pull", "--rebase", "--autostash")
            p = _git(rp, "push")
    return p


def _pick(reqs, cap):
    """owner 2026-12-10 ("dont send zillions of stock requests to koda"): at most `cap` requests - the Short's beats first,
    then the explainer's spread evenly over the video; one search term is asked once. -> (asked, left out)"""
    seen, uniq, dup = set(), [], []
    for r in reqs:
        k = re.sub(r"\W+", " ", str(r.get("query") or "").lower()).strip()
        (dup if k and k in seen else uniq).append(r); seen.add(k)
    per, person = {}, []   # known people first (only Muse can find them), at most 2 requests per person
    for r in uniq:
        if r.get("person") and per.get(r["person"], 0) < 2 and len(person) < cap:
            person.append(r); per[r["person"]] = per.get(r["person"], 0) + 1
    rest = [r for r in uniq if not r.get("person")]
    rest.sort(key=lambda r: r.get("fallback_used") == "planned_ai")   # beats the plan judged stock before the ones it gave to AI
    cap -= len(person)
    short = [r for r in rest if r.get("kind") == "short"][:cap]
    longs = [r for r in rest if r.get("kind") != "short"]
    room = cap - len(short)
    if room <= 0: take = []
    elif len(longs) <= room: take = longs
    else: take = [longs[round(i * (len(longs) - 1) / max(room - 1, 1))] for i in range(room)] if room > 1 else [longs[len(longs) // 2]]
    asked = person + short + [r for r in longs if any(r is t for t in take)]
    return asked, [r for r in reqs if not any(r is a for a in asked)]


def roll(cfg, job, log=print, now=None):
    """owner 2026-12-31: Koda's next batch goes out as soon as her current one is answered (or koda_batch_timeout_min has
    passed) - polled, never waited on. -> the batch file sent, or None."""
    try:
        if not on(cfg): return None
        job = Path(job); led = _read(job)
        reqs = list((led.get("requests") or {}).values())
        queued = [e for e in reqs if not e.get("closed") and not e.get("batch") and e.get("queued_at")]
        if not queued or not led.get("sent"): return None
        rp = repo(cfg); _pull(rp)
        out = [e for e in reqs if e.get("batch") and not e.get("closed")
               and not (rp / "stock_results" / f"{e['request_id']}.json").is_file()]
        lim = float(cfg.get("koda_batch_timeout_min", 15)) * 60
        t = now or time.time()
        if out and t - min(float(e.get("sent_at") or t) for e in out) < lim: return None
        log(f"Stock requests: Koda's batch is {'answered' if not out else 'past its ' + str(int(lim // 60)) + ' min'}; "
            f"the next {min(len(queued), int(cfg.get('koda_batch_size', 11)))} go out now")
        return send(cfg, job, log)
    except Exception as e:
        log(f"Stock requests: next batch not sent ({type(e).__name__}: {str(e)[:120]})")
        return None


def send(cfg, job, log=print):
    """The job's batch request(s): at most koda_max_per_job requests, split into files of koda_batch_size, written to
    stock_requests/ and pushed in one push. -> the first batch file, or None. Never raises."""
    try:
        if not on(cfg): return None
        job = Path(job)
        rp = repo(cfg)
        with _lock:
            led = _read(job)
            if not led.get("requests"):
                return None
            if not (rp / ".git").exists():
                log(f"Stock requests: the exchange repo is not at {rp}; {len(led['requests'])} request(s) kept for later")
                return None
            open_ = [e for e in led["requests"].values() if not e.get("closed") and not e.get("batch")
                     and not float(e.get("reask_at") or 0) > time.time()]   # 01-01: a re-ask waits out its backoff
            recon = [e for e in open_ if e.get("reconstruct")]   # Tariq 2026-12-20: reconstructions have their own cap
            gen = [e for e in open_ if e.get("generate") and not e.get("reconstruct")]; open_ = [e for e in open_ if not e.get("generate")]
            already = sum(1 for e in led["requests"].values() if e.get("batch") and not e.get("generate"))
            gen_done = sum(1 for e in led["requests"].values() if e.get("batch") and e.get("generate"))
            from . import limits
            cap = limits.cap(cfg, "koda_stock_max")
            asked, left = _pick(open_, len(open_) if cap is None else max(0, cap - already))
            gcap = max(0, int(cfg.get("koda_max_per_job", 12)) - gen_done) if cfg.get("koda_generate_on", True) else 0
            fl = set(led.get("flow_ids") or [])
            gen.sort(key=lambda e: (not (e.get("kind") != "short" and e.get("beat") in fl), gen_priority(e)), reverse=True)
            asked += gen[:gcap]; left += gen[gcap:]
            rdone = sum(1 for e in led["requests"].values() if e.get("batch") and e.get("reconstruct"))
            rcap = max(0, int(cfg.get("koda_reconstruct_max", 6)) - rdone) if cfg.get("koda_reconstruct_on", True) else 0
            asked += recon[:rcap]; left += recon[rcap:]
            for e in left:
                why = ("duplicate search term" if not e.get("generate") else "over Koda's image-generation cap"
                       if cfg.get("koda_generate_on", True) else "picture asks are off (owner 12-19: Koda is asked for media only)")
                e["closed"] = {"status": "not_asked", "why": why + "; its beat goes down the rungs", "at": time.time()}
            if left:
                log(f"Stock requests: {len(left)} not asked - " + ", ".join(f"{e.get('beat')}: {e['closed']['why'].split(';')[0]}"
                                                                         for e in left[:24]))
            if not asked:
                _write(job, led)
                return None
            size = max(1, int(cfg.get("koda_batch_size", 11)))
            held = []
            if cfg.get("koda_rolling_batches", True) and len(asked) > size:
                # owner 2026-12-31 (job 20261231_155900: 22 asks pushed at once, all answered 33-50 min later, after every
                # beat was filled): ONE batch of koda_batch_size now; the rest wait in the ledger (queued, still Koda's - no
                # rung walks them) and go out as the next batch when this one is answered or koda_batch_timeout_min passes
                asked.sort(key=lambda e: e.get("kind") != "short")
                asked, held = asked[:size], asked[size:]
                for e in held: e.setdefault("queued_at", time.time())
            stamp = time.strftime('%H%M%S')
            nth = len((led.get("sent") or {}).get("batches") or [])
            if nth: stamp += f"_r{nth + 1}"   # 12-31: a rolled batch never reuses an earlier batch's file name
            batch_specs = []
            for n in range(0, len(asked), size):
                bid = f"{job.name}_{stamp}" + (f"_{n // size + 1}" if len(asked) > size else "")
                batch_specs.append((bid, asked[n:n + size]))
                for e in asked[n:n + size]:
                    e["batch"] = bid; e["sent_at"] = time.time()
            _write(job, led)
        files, rels = [], []
        for bid, chunk in batch_specs:
            out = rp / "stock_requests" / f"{bid}.json"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps({"schema": BATCH, "batch_id": bid, "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                       "job_id": job.name, "requests": chunk}, indent=1), encoding="utf-8")
            rels.append(str(out.relative_to(rp)).replace("\\", "/"))
            files.append(out)
        with _git_lock:
            _git(rp, "pull", "--rebase", "--autostash")
            for rel in rels:
                _git(rp, "add", rel)
            c = _git(rp, "commit", "-m", f"stock requests {job.name}: {len(asked)} beat(s) in {len(files)} batch(es)")
            p = _push_exchange(rp)
        with _lock:
            led = _read(job)
            led["sent"] = {"batch_id": files[0].stem, "batches": (led.get("sent") or {}).get("batches", []) + [f.stem for f in files],
                           "at": time.time(), "file": str(files[0]), "pushed": p.returncode == 0}
            _write(job, led)
        ng = sum(1 for e in asked if e.get("generate"))
        if held: log(f"Stock requests: {len(held)} more beat(s) queued for Koda's next batch (sent when this one is answered)")
        log(f"Stock requests: {len(asked)} beat(s) to Muse in {len(files)} batch(es) ({len(asked) - ng} stock, {ng} picture(s) to make)"
            + (f"; {len(left)} more picture(s) to make left to the rungs (Koda generation cap {cfg.get('koda_max_per_job', 12)})"
               if left and cfg.get("koda_generate_on", True) else "")
            + ("" if p.returncode == 0 else f" - committed, push failed ({(p.stderr or c.stderr)[:120]}); the next pull/push carries it"))
        return files[0]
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


# owner 2027-01-01 (job 20270101_063244 beat 10: Koda's own AI clip, licence "AI-generated by Koda - no third-party licence",
# was read as "may not allow changes" and shown in a small framed window, labelled STOCK): media Koda MADE has no third-party
# owner - it is ours to fit, upscale and crop like any made picture, and it is labelled GENERATED, not STOCK.
SYNTHETIC = re.compile(r"\bai[- ]?generated\b|\bsynthetic\b|no third[- ]party licen[cs]e|^\s*generated\s*$", re.I)


def synthetic(res_or_licence):
    """True for media Koda made herself (her synthetic fallback), from a result dict or a licence string."""
    if isinstance(res_or_licence, dict):
        return bool(SYNTHETIC.search(str(res_or_licence.get("licence") or "")) or SYNTHETIC.search(str(res_or_licence.get("source") or "")))
    return bool(SYNTHETIC.search(str(res_or_licence or "")))


def may_modify(licence):
    """True only when the licence clearly allows changing the clip (public domain, CC0, CC BY, the free stock licences), or
    the media was made by Koda (no third-party licence at all)."""
    t = str(licence or "")
    if NONCOMMERCIAL.search(t) or NO_CHANGES.search(t): return False
    return bool(MODIFIABLE.search(t)) or synthetic(t)


PROVENANCE_ASK = ("In the result, list EVERY option you looked at in 'options': [{page_url, source, licence, attribution, "
                  "verdict: 'used' or 'rejected', why}], and give 'attribution' (author / credit line) for the clip you "
                  "deliver. Write the exact licence name; if you cannot tell the licence, write 'unknown' - such a clip is "
                  "flagged as not kosher and not used.")
UNKNOWN_LICENCE = re.compile(r"^\s*(|unknown|unclear|unspecified|n/?a|none|\?+|not (stated|given|found|sure))\s*$", re.I)


def licence_known(lic):
    """Phase A 2026-12-19 (owner): a clip whose licence is unknown is flagged not kosher and never used."""
    return not UNKNOWN_LICENCE.match(str(lic or ""))


def provenance(job, kind, bid, res, used=True, why=""):
    """Phase A 2026-12-19 (owner): every option used or rejected carries its source / licence / attribution. Appends this
    delivery (and every option Koda listed) to build/stock_provenance.json[<kind>:<beat>]. Never raises."""
    try:
        f = Path(job) / "build" / "stock_provenance.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        d = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
        rec = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "used": bool(used), "why": str(why)[:300],
               "page_url": res.get("page_url"), "source": res.get("source"), "licence": res.get("licence"),
               "attribution": res.get("attribution") or res.get("author") or res.get("credit"),
               "licence_known": licence_known(res.get("licence")), "koda_verdict": res.get("verdict"),
               "options": [{k: o.get(k) for k in ("page_url", "source", "licence", "attribution", "verdict", "why")}
                           for o in (res.get("options") or []) if isinstance(o, dict)][:20]}
        d.setdefault(f"{kind}:{bid}", []).append(rec)
        f.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def verify(entry, res):
    """A delivered result -> (ok, why): the file is at the request's target_path, its bytes and sha256 match, it decodes."""
    p = Path(res.get("target_path") or "")
    if res.get("schema") != RESULT: return False, "not a stock-result/1 file"
    if not (entry.get("generate") or entry.get("made_ok")) and not licence_known(res.get("licence")):
        return False, f"licence unknown ({res.get('licence') or 'not given'}) - flagged not kosher, not used"
    if str(p).lower().replace("/", "\\") != str(entry["target_path"]).lower().replace("/", "\\"):
        return False, f"delivered to {p}, not the requested {entry['target_path']}"
    if not p.is_file(): return False, "the file is not at target_path"
    if NONCOMMERCIAL.search(str(res.get("licence") or "")): return False, f"the licence does not allow commercial use ({res.get('licence')})"
    if res.get("bytes") and p.stat().st_size != int(res["bytes"]): return False, "byte count differs"
    if res.get("sha256") and _sha256(p) != str(res["sha256"]).lower(): return False, "sha256 differs"
    try:
        if entry.get("generate") or entry.get("media") == "image":
            from PIL import Image
            with Image.open(p) as im: im.verify()
        else:
            from . import media
            if not media.ok(p): return False, "the clip does not decode"
    except Exception as x:
        if entry.get("generate") or entry.get("media") == "image": return False, f"the picture does not decode ({str(x)[:60]})"
    # harness rule 5 (12-22): stock is an abstract rung - her delivered clip is not re-judged (the old "no face on screen"
    # check is gone); only integrity (target path, bytes, sha256, decodes) and the licence are checked
    return True, "verified"


def _shows_face(p, at=(0.2, 0.5, 0.8)):
    """A face in any of three frames. True when the face model is missing (never refuse on a missing tool)."""
    try:
        from . import faces, media
        if not (faces.MODELS / "face_detection_yunet_2023mar.onnx").is_file(): return True
        d = media.dur(p) or 0
        tmp = Path(p).with_suffix(".facecheck.jpg")
        for f in at:
            media.ff("-ss", f"{d * f:.2f}", "-i", p, "-frames:v", 1, tmp, timeout=60)
            if tmp.is_file() and faces.has_face(tmp): tmp.unlink(missing_ok=True); return True
        tmp.unlink(missing_ok=True)
        return False
    except Exception:
        return True


def _tag(res, entry=None):
    """The on-screen label: a drawn scene is ILLUSTRATIVE, made media GENERATED, found media STOCK · <site>."""
    if (entry or {}).get("want") == "drawn_scene": return "ILLUSTRATIVE"
    if str(res.get("licence") or "").strip().lower() == "generated" or synthetic(res): return "GENERATED"
    src = str(res.get("source") or "").strip().title() or "Stock"
    return f"STOCK · {src}"[:40]


def _source_for(cfg, job, k, entry, secs, log, licence=""):
    """What goes to the splice: a delivered still as it is (supply fits a picture itself), a clip through _fit."""
    if entry.get("media") == "image": return Path(entry["target_path"])
    return _fit(cfg, job, k, entry, secs, log, licence)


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


LOW_FPS = 20.0
# repeated frames out (mpdecimate keeps the timing), then motion-compensated in-betweens back to 30 fps
SMOOTH = "mpdecimate=hi=64*4:lo=64:frac=0.33,minterpolate=fps=30:mi_mode=mci:mc_mode=aobmc:vsbmc=1"


def true_fps(src, secs=10.0):
    """Distinct pictures per second over the clip's first `secs` (a clip tagged 30 fps that holds each picture 2-3 frames
    plays at 10-15). 30.0 when it can't be measured."""
    import subprocess
    from . import media
    try:
        r = subprocess.run(["ffmpeg", "-v", "info", "-t", f"{float(secs):.2f}", "-i", str(src), "-an", "-vf",
                            "mpdecimate=hi=64*4:lo=64:frac=0.33", "-f", "null", "-"], capture_output=True, text=True, timeout=120)
        import re as _re
        n = [int(x) for x in _re.findall(r"frame=\s*(\d+)", r.stderr)]
        d = min(float(secs), float(media.dur(src) or 0))
        return n[-1] / d if n and d > 0.5 else 30.0
    except Exception:
        return 30.0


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
    if w and (entry.get("unmodified") or not may_modify(licence)):   # a known person's clip: never changed
        work.mkdir(parents=True, exist_ok=True)
        out = _framed(src, work / "framed.mp4", W, H, keep)
        if out:
            log(f"  stock exchange {entry['beat']}: licence '{str(licence)[:60]}' may not allow changes - shown as it is "
                f"({w}x{h}) in a framed window, not upscaled or cropped")
            return out
        raise RuntimeError("could not frame the clip without changing it")
    low = w and true_fps(src, keep) < LOW_FPS   # owner 2027-01-01: Koda's clips say 30 fps but hold each picture 2-3 frames
    if not w or (w >= W and h >= H) or (k == "short" and h >= H) or (k != "short" and w >= W):
        if not low: return src
        work.mkdir(parents=True, exist_ok=True)
        out = work / "smooth.mp4"
        media.ff("-i", src, "-t", f"{keep:.2f}", "-an", "-vf", SMOOTH, "-c:v", "libx264", "-crf", 16, "-pix_fmt", "yuv420p",
                 out, timeout=600)
        log(f"  stock exchange {entry['beat']}: clip repeats its frames (about {true_fps(src, keep):.0f} real fps): "
            f"frames blended to a smooth 30 fps")
        return out
    work.mkdir(parents=True, exist_ok=True)
    cut = work / "cut.mp4"
    media.ff("-i", src, "-t", f"{keep:.2f}", "-an", *(["-vf", SMOOTH] if low else []), "-c:v", "libx264", "-crf", 16,
             "-pix_fmt", "yuv420p", cut, timeout=600)
    if low: log(f"  stock exchange {entry['beat']}: clip repeats its frames: frames blended to a smooth 30 fps")
    up = grok_rung.upscale(cfg, cut, work, log, W=W, H=H, job=job) or cut
    out = work / "fit.mp4"
    if grok_rung.fit_frame(up, out, log, W=W, H=H):
        log(f"  stock exchange {entry['beat']}: {w}x{h} clip {'Real-ESRGAN upscaled' if up != cut else 'Lanczos upscaled'}"
            f" to {W}x{H}, whole over a blurred fill (licence allows changes)")
        return out
    return src


def apply_job(cfg, job, items, log=print):
    """owner 2026-12-10 ("why one beat at a time?"): every late clip of one video in ONE edit - one render pass, one splice,
    one undo step, one Unlisted drop (edit.apply_batch). items = [(entry, result)] of one kind. -> beats spliced."""
    from . import edit, review, gpu_lock, director
    from .pipeline import Job
    job = Path(job); k = "short" if items[0][0]["kind"] == "short" else "long"
    before = Job(job).state.get("edit_target")
    Job(job).save(edit_target=k)
    placed = []   # (entry, res, editor slot)
    try:
        ek = edit.kind(job)
        if (ek == "short") != (k == "short"): raise RuntimeError(f"this job has no {items[0][0]['kind']} to edit")
        ws = edit.workspace(job, ek); batch = []
        for entry, res in items:
            # owner 2027-01-01 (job 20270101_063244): Koda's explainer beats are the conveyor's shot ids (s1_11); the editor's
            # slots are numbered per picture (s1_4). By id, open_beat found nothing and raised a bare StopIteration, so all 14
            # late clips "failed ()" twice and were closed. The slot is the one whose picture came from that shot.
            slot = edit.slot_for(job, entry["beat"], ek)
            if not slot:
                entry["_no_slot"] = True
                log(f"  stock exchange {entry['beat']}: this shot is not in the finished cut (no picture of it in the timeline); "
                    "Koda's clip is kept on disk, nothing replaced")
                continue
            if any(s_ == slot for _, _, s_ in placed):
                entry["_no_slot"] = True
                log(f"  stock exchange {entry['beat']}: slot {slot} already takes another of Koda's clips in this edit")
                continue
            rv = edit.open_beat(job, slot, cfg, log)
            src = _source_for(cfg, job, k, entry, (((rv or {}).get("beats") or {}).get(slot) or {}).get("secs"), log,
                              res.get("licence"))
            made = "Koda (AI-generated)" if synthetic(res) else ("Koda (stock · " + str(res.get("source") or "free stock")[:40] + ")")
            batch.append((slot, [review.supply(ws, slot, str(src), _tag(res, entry), cfg, log, made=made)], "auto"))
            placed.append((entry, res, slot))
        if batch:
            with gpu_lock.holder(desc=f"stock-exchange:{job.name}:{len(batch)} beat(s)"):
                edit.apply_batch(job, batch, cfg, log)
    finally:
        Job(job).save(edit_target=before or "short")
    for entry, res, slot in placed:
        note_late_splice(job, k, entry, res, slot, log)
    for entry, res, _slot in placed:
        try:
            prov = director._read(job / ("short" if k == "short" else "build") / "provenance.json", {})
            role = (prov.get(entry["beat"]) or {}).get("role") or "context"
            director.provenance(job, "short" if k == "short" else "long", entry["beat"], role, "stock_exchange",
                                [str(Path(entry["target_path"]).relative_to(job)).replace("\\", "/")], log,
                                made=f"[koda] {entry.get('ask') or entry.get('query') or ''} -> {(res or {}).get('page_url') or 'delivered clip'}"
                                     if isinstance(res, dict) else f"[koda] {entry.get('ask') or entry.get('query') or ''}")
        except Exception as e:
            log(f"  provenance for {entry['beat']} not written ({str(e)[:80]})")
    return len(placed)


def note_late_splice(job, k, entry, res, slot, log=print):
    """owner 2027-01-01 (beat 10 screenshot: "Fired: Source: AI image" over Koda's clip): after a late splice the beat's
    ladder says Koda's clip is what the video shows; the picture it replaced is listed as replaced, not as fired.
    Short: fallback/chains.json; explainer: a ladder line in the job log (the same form the conveyor writes). Never raises."""
    try:
        job = Path(job)
        how = "Koda's AI-generated clip" if synthetic(res) else f"Koda's stock clip ({res.get('source') or 'free stock'})"
        why = f"late splice: {how} replaced the picture ({res.get('licence') or 'licence not given'})"
        if k == "short":
            f = job / "short" / "fallback" / "chains.json"
            ch = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
            rec = ch.setdefault(slot, {}); rows = rec.setdefault("chain", [])
            for x in rows:
                if isinstance(x, dict) and x.get("status") == "fired":
                    x["status"] = "replaced"; x["reason"] = f"{x.get('reason') or ''} - replaced by Koda's late clip"
            rows.append({"rung": "koda", "status": "fired", "reason": why, "provider": "Koda"})
            f.write_text(json.dumps(ch, indent=1, ensure_ascii=False), encoding="utf-8")
        else:
            _job_log(job, f"  {entry['beat']}: koda: fired: {why} (editor slot {slot})")
    except Exception as e:
        log(f"  ladder note for {entry.get('beat')} not written ({str(e)[:80]})")


def chase(cfg, jobs_dir, log=print):
    """Tariq 2026-12-21 (stock first must actually field to Koda): while a job still runs, a long-video stock ask Koda
    answered not_found becomes ONE follow-up ask for finished media for that beat, found or made (<beat>_media), so
    the belt's Koda step takes her media instead of a local animated still or a card. Job 20261220_231331: 12 not_found
    answers came 30 min before the belt reached those beats, and nothing was asked. Only beats not yet locked are chased;
    the Short (rendered before answers come) is not. Never waits; never raises. -> follow-up asks sent"""
    try:
        if not on(cfg) or not cfg.get("koda_chase_not_found", True): return 0
        rp = repo(cfg)
        if not (rp / ".git").exists(): return 0
        sent = 0
        for lp in Path(jobs_dir).glob(f"*/build/{LEDGER}"):
            job = lp.parent.parent
            try:
                if json.loads((job / "state.json").read_text(encoding="utf-8")).get("status") != "running": continue
            except (OSError, ValueError):
                continue
            led = _read(job)
            if not led.get("sent"): continue
            _pull(rp)
            new = []
            for rid, e in list(led["requests"].items()):
                if e.get("generate") or e.get("chased") or not e.get("batch") or e.get("kind") == "short": continue
                bid = e.get("beat")
                if not bid or (rid + "_media") in led["requests"]: continue
                if (job / "build" / "conveyor" / "clips" / f"{bid}.mp4").is_file(): continue   # already locked: too late
                rf = rp / "stock_results" / f"{rid}.json"
                if not rf.is_file(): continue
                try: res = json.loads(rf.read_text(encoding="utf-8-sig"))
                except (OSError, ValueError): continue
                if res.get("status") != "not_found": continue
                shot, vo, _ = _beat_info(job, "long", bid)
                g = _media_entry(job, bid, shot or e.get("shot") or "", vo or e.get("context") or "", of=rid)
                if g: new.append((rid, g))
            if not new: continue
            with _lock:
                led = _read(job)
                for rid, g in new:
                    if rid in led["requests"]: led["requests"][rid]["chased"] = time.time()
                    led["requests"].setdefault(g["request_id"], g)
                _write(job, led)
            log(f"Stock requests {job.name}: Koda found no stock for {len(new)} beat(s) ("
                + ", ".join(g["beat"] for _, g in new[:12]) + ") - asked her for finished media (found or made) instead")
            if send(cfg, job, log): sent += len(new)
        return sent
    except Exception as x:
        log(f"Stock requests: not_found chase skipped ({type(x).__name__}: {str(x)[:100]})")
        return 0


def apply_one(cfg, job, entry, res, log=print):
    return apply_job(cfg, job, [(entry, res)], log) > 0


def poll(cfg, jobs_dir, log=print, busy=lambda: False):
    """After a job: Muse's clips that came too late for the build, each video's in ONE edit (only while nothing else runs).
    -> beats spliced."""
    if not on(cfg): return 0
    rp = repo(cfg)
    if not (rp / ".git").exists(): return 0
    pending = []
    for lp in Path(jobs_dir).glob(f"*/build/{LEDGER}"):
        job = lp.parent.parent
        led = _read(job)
        if not led.get("sent"): continue
        # 12-26 (job 20261226_133645): only a finished job - an "error" / stopped one may be resumed, and a splice under the
        # GPU lock then holds up the resumed assemble
        try:
            if json.loads((job / "state.json").read_text(encoding="utf-8")).get("status") not in ("finished", "done"): continue
        except (OSError, ValueError):
            continue
        for rid, e in led["requests"].items():
            # a generated still is for the build's makers step only: one that comes after the build is not spliced over a
            # picture that already passed its check
            if not e.get("closed") and not e.get("generate"): pending.append((job, rid, e))
    if not pending: return 0
    _pulled["t"] = 0; _pull(rp)
    groups = {}
    for job, rid, e in pending:
        rf = rp / "stock_results" / f"{rid}.json"
        if not rf.is_file(): continue
        try: res = json.loads(rf.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError): continue
        st = res.get("status")
        if st == "delivered":
            ok, why = verify(e, res)
            if ok:
                requeue_late(job, rid, e, res, log); continue   # spliced below, or on a later poll while a job runs
            if FILE_WHY.search(why): continue   # 01-01: an ACK without a playable file stays open; reconcile re-asks it
            close = {"status": st, "at": time.time(), "spliced": False, "error": why}
            log(f"Stock results {job.name} {e['beat']}: delivered file rejected ({why}); the fallback stays")
        else:
            close = {"status": st, "at": time.time()}
            log(f"Stock results {job.name} {e['beat']}: {st} - the fallback stays")
        with _lock:
            led = _read(job)
            if rid in led["requests"]: led["requests"][rid]["closed"] = close; _write(job, led)
    done = 0
    if busy(): return 0   # re-queued items wait (late_pending_count) for Studio to be idle
    with _late_lock: items = list(LATE["items"].items())
    for rid, (job, e, res) in items:
        groups.setdefault((job, e["kind"]), []).append((rid, e, res))
    for (job, kind), its in groups.items():
        if busy(): break
        beats = ", ".join(e["beat"] for _, e, _ in its)
        try:
            n = apply_job(cfg, job, [(e, res) for _, e, res in its], log); done += n
            log(f"Stock results {job.name}: {n} of {len(its)} late clip(s) from Muse spliced in ONE edit ({beats})")
            _late_done([rid for rid, _, _ in its])
            closes = {rid: ({"status": "delivered", "at": time.time(), "licence": res.get("licence"), "spliced": False,
                             "error": "shot not in the finished cut"} if e.get("_no_slot") else
                            {"status": "delivered", "at": time.time(), "page_url": res.get("page_url"), "licence": res.get("licence"),
                             "spliced": True}) for rid, e, res in its}
            for _, e, _ in its: e.pop("_no_slot", None)
        except Exception as x:
            closes = {}
            for rid, e, res in its:
                tries = int(e.get("tries") or 0) + 1
                if tries < 3:   # a passing trouble (GPU, a locked file): the next idle poll tries again, 3 times in all
                    with _lock:
                        led = _read(job); led["requests"][rid]["tries"] = tries; _write(job, led)
                else:
                    closes[rid] = {"status": "delivered", "at": time.time(), "spliced": False, "error": f"{type(x).__name__}: {x}"[:200]}
            _late_done(list(closes))   # given up after 3 tries: off the late queue (closed in the ledger below)
            log(f"Stock results {job.name}: splice of {beats} failed ({type(x).__name__}: {str(x)[:120]}); "
                + ("the fallbacks stay" if closes else "tried again on the next idle poll"))
        with _lock:
            led = _read(job)
            for rid, c in closes.items():
                if rid in led["requests"]: led["requests"][rid]["closed"] = c
            _write(job, led)
    return done


# DOTRECOVERY20270101T0150 (owner 2027-01-01, job 20261231_213933: Koda's 10 synthetic results said "delivered" with bytes and
# sha256, but no file was ever written; the Studio closed them and never asked again). Only a verified playable file at
# target_path is delivered. A delivered result without one - and, once Koda writes lease files (koda_leases_on), a request with
# no result and no live lease - is re-asked under the SAME request_id with backoff (10 / 20 / 40 min), at most
# koda_max_attempts, then closed "exhausted" with an alert in the job log and the postmortem list. A live lease is never
# duplicated. Late results still splice only their beat.
FILE_WHY = re.compile(r"not at target_path|byte count differs|sha256 differs|does not decode")
BACKOFF_MIN = (10, 20, 40)
_RECON = {}   # job -> last reconcile time


def _jload(p):
    try: return json.loads(Path(p).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError): return None


def _job_log(job, msg):
    try:
        with open(Path(job) / "log.txt", "a", encoding="utf-8") as f: f.write(f"[{time.strftime('%H:%M:%S')}] {msg}\n")
    except OSError: pass


def reconcile(cfg, job, log=print, now=None, resend=None):
    """-> {"reasked": [...], "exhausted": [...], "sent": bool}. Never raises."""
    out = {"reasked": [], "exhausted": [], "sent": False}
    try:
        if not on(cfg): return out
        job = Path(job); t = now or time.time(); rp = repo(cfg)
        maxa = int(cfg.get("koda_max_attempts", 3)); leases = bool(cfg.get("koda_leases_on", False))
        grace = float(cfg.get("koda_lease_grace_min", 10)) * 60
        due = False; changed = False
        # owner 2027-01-01 postmortem: reconcile re-asked Koda for jobs that had long finished. A finished job is never
        # re-asked (no attempt used, nothing sent); a clip she still delivers is spliced late by poll as before.
        try: live = json.loads((job / "state.json").read_text(encoding="utf-8")).get("status") in ("running", "queued")
        except (OSError, ValueError): live = True
        with _lock:
            led = _read(job)
            for rid, e in (led.get("requests") or {}).items():
                if e.get("closed"): continue
                if not e.get("batch"):
                    if e.get("reask_at") and t >= float(e["reask_at"]): due = True
                    continue
                res = _jload(rp / "stock_results" / f"{rid}.json")
                if res and res.get("status") == "delivered":
                    ok, w = verify(e, res)
                    if ok or not FILE_WHY.search(w): continue   # verified, or a licence/path refusal (poll closes those)
                    if t - float(e.setdefault("ack_seen_at", t)) < grace: changed = True; continue   # the file may still be copying
                    why = f"delivered, but {w}"
                elif res:
                    continue   # not_found / failed: poll and chase handle those
                elif leases:
                    claim = _jload(rp / "stock_claims" / f"{rid}.json")
                    if claim and float(claim.get("lease_until") or 0) > t: continue   # a live lease is never duplicated
                    since = float((claim or {}).get("heartbeat_at") or e.get("sent_at") or t)
                    if t - since < grace: continue
                    why = "lease expired" if claim else "no claim and no result"
                else:
                    continue
                if not live: continue   # finished job: no re-ask
                att = int(e.get("attempt") or 1); changed = True
                if att >= maxa:
                    e["closed"] = {"status": "exhausted", "at": t, "spliced": False, "error": why, "attempts": att}
                    out["exhausted"].append((e.get("beat"), why)); continue
                e["attempt"] = att + 1; e.pop("batch", None); e.pop("ack_seen_at", None)
                e["reask_at"] = t + BACKOFF_MIN[min(att - 1, len(BACKOFF_MIN) - 1)] * 60; e["reask_why"] = why
                out["reasked"].append((e.get("beat"), why, e["attempt"]))
            if changed: _write(job, led)
        for b, why, a in out["reasked"]:
            m = f"Stock reconcile {job.name} {b}: {why}; re-asked under the same id (attempt {a} of {maxa}) after a backoff"
            log(m); _job_log(job, m)
        for b, why in out["exhausted"]:
            m = f"ALERT stock reconcile {job.name} {b}: {why}; {maxa} attempts used - closed, its beat keeps our own picture"
            log(m); _job_log(job, m)
            try:
                from . import rung_guard
                rung_guard._postmortem(str(job), "koda_stock", m)
            except Exception: pass
        if due and live:
            (resend or (lambda: send(cfg, job, log)))(); out["sent"] = True
    except Exception as x:
        log(f"Stock reconcile {Path(job).name}: {type(x).__name__}: {str(x)[:120]}")
    return out


# owner 2026-12-10 ("sometimes koda may not respond because its helper may die ... try to start the helper"): Koda's PC
# Helper (scheduled task "PC Helper", F:/code/pc-helper/pc-helper.ps1) writes jobs-repo/heartbeat.txt every loop, but not
# while it runs one of Koda's jobs. Dead = the task is not running, or the heartbeat is stale with no helper job running.
# Then the task is started again (schtasks /Run; a hung Running task is /End-ed first) - no admin, no UAC, no process kill;
# F:/scripts/Fix_Koda_Helper.bat (self-elevates, kills, pause) stays the owner's manual last resort.
_helper = {"t": 0.0, "woke": 0.0}


def _ps(cmd, timeout=30):
    p = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True, timeout=timeout)
    return (p.stdout or "").strip()


def helper_state(cfg):
    """-> (alive: bool, why: str). Never raises (an unreadable state counts as alive: never wake on a guess)."""
    try:
        task = cfg.get("koda_helper_task", "PC Helper")
        q = subprocess.run(["schtasks", "/Query", "/TN", task, "/FO", "LIST"], capture_output=True, text=True, timeout=30)
        m = re.search(r"Status:\s*(\S+)", q.stdout or "")
        if q.returncode != 0 or not m: return True, f"task {task!r} not readable"
        if m.group(1).lower() != "running": return False, f"task {task!r} is {m.group(1)}"
        hb = Path(cfg.get("koda_helper_heartbeat", "F:/code/pc-helper/jobs-repo/heartbeat.txt"))
        age = (time.time() - hb.stat().st_mtime) / 60 if hb.exists() else 1e9
        limit = float(cfg.get("koda_helper_stale_min", 30))
        if age <= limit: return True, f"heartbeat {age:.0f} min old"
        if _ps("@(Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'pc-helper.jobs-repo.jobs' }).Count") not in ("", "0"):
            return True, f"heartbeat {age:.0f} min old, but it is running one of Koda's jobs"
        return False, f"heartbeat {age:.0f} min old and no job running"
    except Exception as e:
        return True, f"not checked ({type(e).__name__})"


def _open_requests(jobs_dir, days=3):
    for led in Path(jobs_dir).glob("*/build/" + LEDGER):
        try:
            if time.time() - led.stat().st_mtime > days * 86400: continue
            d = json.loads(led.read_text(encoding="utf-8"))
            if d.get("sent") and any(not e.get("closed") for e in (d.get("requests") or {}).values()): return True
        except (OSError, ValueError): continue
    return False


def check_helper(cfg, jobs_dir, log=print, every=600, rewake=3600):
    """While Muse has open requests: every 10 min, check the helper; dead -> start its task (at most once an hour)."""
    if time.time() - _helper["t"] < every or not on(cfg): return None
    _helper["t"] = time.time()
    if not _open_requests(jobs_dir): return None
    alive, why = helper_state(cfg)
    if alive: return True
    if time.time() - _helper["woke"] < rewake:
        log(f"Koda's helper still looks dead ({why}); started it within the hour - run F:/scripts/Fix_Koda_Helper.bat"); return False
    _helper["woke"] = time.time()
    task = cfg.get("koda_helper_task", "PC Helper")
    if "heartbeat" in why:   # the task says Running but its loop is hung: end that task (only it; no process kill) first
        subprocess.run(["schtasks", "/End", "/TN", task], capture_output=True, text=True, timeout=30); time.sleep(2)
    r = subprocess.run(["schtasks", "/Run", "/TN", task], capture_output=True, text=True, timeout=30)
    log(f"Koda's helper looked dead ({why}): " + ("its task was started again" if r.returncode == 0 else
        f"could not start its task ({(r.stderr or r.stdout).strip()[:100]})"))
    return False


# harness rule 5 (Tariq 2026-12-22): late-delivered clips are RE-QUEUED explicitly - an in-process queue with a pending count
# and an event - and spliced when Studio runs no job. Idleness comes from the job states, never from the job queue's size
# (KB-004: with qsize() missing, Studio never looked idle and late clips were never spliced).
LATE = {"items": {}, "event": threading.Event()}   # rid -> (job, entry, result)
_late_lock = threading.Lock()


def requeue_late(job, rid, entry, res, log=print):
    with _late_lock:
        new = rid not in LATE["items"]
        LATE["items"][rid] = (Path(job), entry, res)
        LATE["event"].set()
        n = len(LATE["items"])
    if new: log(f"Stock results {Path(job).name} {entry.get('beat')}: late Koda clip re-queued for splicing ({n} pending)")
    return n


def late_pending_count():
    with _late_lock: return len(LATE["items"])


def _late_done(rids):
    with _late_lock:
        for r in rids: LATE["items"].pop(r, None)
        if not LATE["items"]: LATE["event"].clear()


def studio_idle(studio):
    """No job running or waiting to run, from the job states (never the queue size)."""
    if getattr(studio, "current", None): return False
    return not any(s.get("status") in ("running", "queued") for s in studio.list())


def watch(studio, cfg_load, jobs_dir_fn, every=60):
    """Server thread: every `every` s, late Koda clips are re-queued (explicit pending count); they are spliced while Studio
    runs no job."""
    def idle():
        return studio_idle(studio)
    def loop():
        while True:
            try:
                check_helper(cfg_load(), jobs_dir_fn(), log=lambda m: print(m, flush=True))
            except Exception as e:
                print(f"Koda helper check: {type(e).__name__}: {str(e)[:120]}", flush=True)
            try:   # Tariq 2026-12-21: during a job too - Koda's not_found answers turn into asks for her to make the picture
                chase(cfg_load(), jobs_dir_fn(), log=lambda m: print(m, flush=True))
            except Exception as e:
                print(f"Stock not_found chase: {type(e).__name__}: {str(e)[:120]}", flush=True)
            try:   # 12-31: Koda's next batch for every job that has one queued
                for lp in Path(jobs_dir_fn()).glob(f"*/build/{LEDGER}"):
                    try: st = json.loads((lp.parent.parent / "state.json").read_text(encoding="utf-8")).get("status")
                    except (OSError, ValueError): continue
                    if st in ("running", "queued"):   # a finished job's queued asks stay unsent
                        roll(cfg_load(), lp.parent.parent, log=lambda m: print(m, flush=True))
            except Exception as e:
                print(f"Koda batch roll: {type(e).__name__}: {str(e)[:120]}", flush=True)
            try:   # DOTRECOVERY 01-01: every koda_reconcile_min (10), every job with asks out
                cfg_ = cfg_load(); every_r = float(cfg_.get("koda_reconcile_min", 10)) * 60
                for lp in Path(jobs_dir_fn()).glob(f"*/build/{LEDGER}"):
                    k = str(lp)
                    if time.time() - _RECON.get(k, 0) < every_r: continue
                    _RECON[k] = time.time()
                    if (_read(lp.parent.parent).get("sent")): reconcile(cfg_, lp.parent.parent, log=lambda m: print(m, flush=True))
            except Exception as e:
                print(f"Stock reconcile: {type(e).__name__}: {str(e)[:120]}", flush=True)
            try:   # every pass: late clips are re-queued even while a job runs; poll splices only when idle
                poll(cfg_load(), jobs_dir_fn(), log=lambda m: print(m, flush=True), busy=lambda: not idle())
            except Exception as e:
                print(f"Stock results watcher: {type(e).__name__}: {str(e)[:120]}", flush=True)
            time.sleep(every)
    threading.Thread(target=loop, daemon=True, name="stock-exchange").start()
