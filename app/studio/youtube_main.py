"""owner, 2026-11-12: "every new video only that was successfully created and if short too then short has a link to the
video. always a private save." Every job that finishes successfully is saved to the owner's main YouTube channel (the
publisher's `tariqhasnain` channel), Private, through the YouTube Publisher on 42030: the long video first, then the Short,
whose Related video and description link point to it (/publish/pair). Runs in the background like the Google Photos backup:
it never holds up or fails a job; a busy or stopped publisher is retried later, and at the next server start.

Only new videos: a job that already has a record on the main channel is skipped (an editor re-assemble is not re-uploaded).
Settings: youtube_main_on (true), youtube_main_channel ("tariqhasnain"), publisher_url ("http://127.0.0.1:42030").

DROPS (owner, 2026-11-24, replaces "only new videos"): "Any video that completes goes to the Tariq Hasnain channel regardless.
It need not be recorded as published. Only the last two videos of the same render stay in the channel." Every time a job's
finished video changes (the first finish, every editor apply / undo, any re-render) it is uploaded again as a numbered DROP
(the publisher's drop_<n>: Unlisted, never Public, NOT a published record, so the job stays ready to publish), the Short
linked to its explainer as before; then the publisher deletes that job's older drops so only the newest two (per kind)
stay (/drops/prune). A change is seen by the videos' size + modification time (output/youtube_main.json "drops").
Jobs saved before the rule (a published record, no drops) take their current files as the baseline: no re-upload.
Setting youtube_main_keep (2).
"""
import json, threading, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

SINCE = 1794520800          # 2026-11-12 17:00: jobs finished from here on are saved by the start-up sweep
RETRY = 10 * 60             # publisher busy or down: try again in 10 minutes
TRIES = 12                  # then stop until the next server start (a permanent error must not loop all day)
LINK_DELAY = 30 * 60        # owner 2026-11-29: a Short whose Related link failed is reopened after this long (YouTube lists a new
LINK_TRIES = 8              # long video in Studio's picker only minutes to hours after upload), at most this many times
LEDGER = "youtube_main.json"
_due, _cv, _thread, _tries = {}, threading.Condition(), None, {}


def _log_to(job_dir, log):
    def f(msg):
        line = f"[{time.strftime('%H:%M:%S')}] main channel: {msg}"
        try:
            with open(Path(job_dir) / "backup.log", "a", encoding="utf-8") as fh: fh.write(line + "\n")
        except OSError: pass
        if log:
            try: log("main channel: " + msg)
            except Exception: pass
    return f


def _state(job_dir):
    try: return json.loads((Path(job_dir) / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError): return {}


def outputs(job_dir):
    """The finished job's videos: [("long", path), ("short", path)] for those that exist; [] unless the job finished."""
    s = _state(job_dir)
    upload_failed = s.get("status") == "error" and s.get("upload_status") == "failed"   # render is done; only its drop failed
    if s.get("status") != "finished" and not upload_failed: return []
    out = [(k, Path(s[f])) for k, f in (("long", "output"), ("short", "short_output")) if s.get(f)]
    return [(k, p) for k, p in out if p.is_file() and p.stat().st_size > 0]


def _http(cfg, path, data=None, form=None, timeout=60):
    url = str(cfg.get("publisher_url") or "http://127.0.0.1:42030").rstrip("/") + path
    if form is not None:
        req = urllib.request.Request(url, data=urllib.parse.urlencode(form).encode(), method="POST")
    elif data is not None:
        req = urllib.request.Request(url, data=json.dumps(data).encode(), headers={"Content-Type": "application/json"}, method="POST")
    else: req = urllib.request.Request(url)
    try: return json.loads(urllib.request.urlopen(req, timeout=timeout).read())
    except urllib.error.HTTPError as e:
        try: msg = json.loads(e.read()).get("error") or str(e)
        except Exception: msg = str(e)
        raise RuntimeError(msg) from None


AI_WORDS = ("AI-", "AI ", "generated", "GENERATED")


def _get_bytes(cfg, path, timeout=60):
    url = str(cfg.get("publisher_url") or "http://127.0.0.1:42030").rstrip("/") + path
    return urllib.request.urlopen(url, timeout=timeout).read()


def _post_file(cfg, path, fields, data, name="thumb.jpg", timeout=60):
    """multipart/form-data POST of one image (the publisher's /api/thumbnail takes an uploaded file)."""
    import uuid
    b = uuid.uuid4().hex
    body = b"".join(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items())
    body += f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\nContent-Type: image/jpeg\r\n\r\n'.encode() + data + f"\r\n--{b}--\r\n".encode()
    url = str(cfg.get("publisher_url") or "http://127.0.0.1:42030").rstrip("/") + path
    req = urllib.request.Request(url, data=body, headers={"Content-Type": f"multipart/form-data; boundary={b}"}, method="POST")
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read())


def _face_frame(job_dir):
    """A long video's thumbnail frame: the guest on camera - partway into the first soundbite after the opening seconds
    (a frame from a set time can land on a generated picture or a title card). None when the job has no manifest."""
    try: m = json.loads((Path(job_dir) / "iedit" / "long.json").read_text(encoding="utf-8"))
    except (OSError, ValueError): return None
    from . import media
    t = 0.0
    for part in m.get("parts") or []:
        try: d = media.dur(part["file"])
        except Exception: d = float(part.get("dur") or 0)
        if (part.get("m") or {}).get("type") == "bite" and d >= 4 and t >= 5:
            covered = [(float(c[0]), float(c[1])) for c in part.get("credits") or [] if isinstance(c, (list, tuple)) and len(c) > 1]
            for x in [1.5 + 0.5 * i for i in range(int((d - 2) / 0.5))]:   # the guest's own picture, no overlay on it
                if not any(a - 0.5 <= x <= b + 0.5 for a, b in covered): return t + x
        t += d
    return None


def manifest_meta(job_dir, kind):
    """An interview job's own metadata from its edit manifest (iedit/long.json / short.json): title, chapters at the real
    piece lengths, picture credits, and whether any picture is AI-made. {} when the job has no manifest."""
    p = Path(job_dir) / "iedit" / f"{kind}.json"
    try: m = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError): return {}
    from . import media
    t, chapters, credits, ai = 0.0, [], [], False
    for part in m.get("parts") or []:
        if kind == "long" and part.get("chapter"): chapters.append({"seconds": int(t), "title": str(part["chapter"])[:100]})
        for c in part.get("credits") or []:
            who = str(c[2] if isinstance(c, (list, tuple)) and len(c) > 2 else c)
            if any(w in who for w in AI_WORDS): ai = True
            elif who and who not in credits: credits.append(who)
        mt = (part.get("m") or {})
        if mt.get("type") == "fact":   # an insert's picture: the ladder rung that made it sits beside the piece
            try:
                rung = str(json.loads(Path(part["file"]).with_suffix(".json").read_text(encoding="utf-8")).get("rung") or "")
                if rung.startswith("ai") or "gen" in rung: ai = True
            except (OSError, ValueError, KeyError): pass
        try: t += media.dur(part["file"])
        except Exception: t += float(part.get("dur") or 0)
    gen = Path(job_dir) / "iwork" / "imagegen"   # pictures this job generated (disclosure: over-flagging only adds a label)
    if gen.is_dir() and any(f.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".mp4") for f in gen.rglob("*")): ai = True
    if chapters and chapters[0]["seconds"] > 0: chapters.insert(0, {"seconds": 0, "title": "Coming up"})
    if len(chapters) < 3: chapters = []        # YouTube needs at least three
    try: guest = str(json.loads((Path(job_dir) / "iwork" / "triage.json").read_text(encoding="utf-8")).get("guest") or "").strip()
    except (OSError, ValueError): guest = ""
    title = str(m.get("title") or "").strip()
    desc = [title] + ([f"A conversation with {guest}."] if guest else [])
    if ai: desc.append("Some pictures in this video are AI-generated illustrations.")
    if credits: desc.append("Credits:\n" + "\n".join(credits))
    return dict(title=title, description="\n\n".join(x for x in desc if x), chapters=chapters, altered_content=ai)


def _sig(vids):
    """What the finished videos are right now: {kind: "size:mtime"}. A different value = a new render to drop."""
    out = {}
    for k, pth in vids.items():
        try:
            st = Path(pth).stat(); out[k] = f"{st.st_size}:{int(st.st_mtime)}"
        except OSError:
            pass
    return out


def _ledger(job_dir):
    pth = Path(job_dir) / "output" / LEDGER
    try: return pth, json.loads(pth.read_text(encoding="utf-8"))
    except (OSError, ValueError): return pth, {}


def short_title(title, limit=100):
    """A Short's YouTube title ending in #shorts, cut at a word (or ' | ' part) boundary, never mid-word."""
    t = " ".join(str(title or "").split())
    if "#shorts" in t.lower(): return t[:limit]
    room = limit - len(" #shorts")
    if len(t) > room:
        cut = t[:room]
        head = cut.rsplit(" | ", 1)[0] if " | " in cut else cut.rsplit(" ", 1)[0]
        t = head.rstrip(" |,;:-&")
    return f"{t} #shorts"


DESC_FILES = {"long": "youtube_description.txt", "short": "youtube_short_description.txt"}


def _desc_sig(job_dir, kinds=("long", "short")):
    """A fingerprint of the description files THIS drop publishes (Grok 12-16: exactly those, so a rebuilt Short description
    does not reopen a failed explainer-only drop): a refused drop is tried again once they are rebuilt."""
    import hashlib
    h = hashlib.sha1(DESC_RULES)   # bumped when the description rules change, so a refusal they fix is tried again
    for k in sorted(kinds):
        f = Path(job_dir) / "output" / DESC_FILES.get(k, "")
        if not f.is_file(): continue
        try: h.update(k.encode() + f.read_bytes())
        except OSError: pass
    return h.hexdigest()[:16]


DESC_RULES = b"desc-rules-2 (credits fit the limit, 2026-12-21)"
DESC_LIMIT = 4900   # YouTube refuses over 5000 characters; a little room for what the publisher adds


def clean_chapters(ch):
    """YouTube takes chapters only as 3+ entries starting at 0:00; anything less is left out (canary 1, 12-22: a 32 s video's 2
    chapters made the publisher refuse the whole drop: "Chapters need at least 3 entries starting at 0:00")."""
    ch = list(ch or [])
    if not ch or len(ch) < 3 or int((ch[0] or {}).get("seconds") or 0) != 0: return []
    return ch


def _draft(cfg, job, kind, channel, title, length, job_dir=None, published=()):
    """The publisher's defaults for this job, filled in: metadata already checked on another channel for this same video
    wins; else an interview job's own manifest; else the job's title (the default falls back to the file name). A frame
    thumbnail when the job made none."""
    d = _http(cfg, f"/api/defaults/{job}/{kind}/{channel}")["data"]
    seen = next((r for r in published if r.get("job") == job and r.get("kind") == kind and r.get("channel") != channel
                 and not r.get("deleted") and r.get("metadata")), None)
    if seen:
        md = seen["metadata"]
        d.update({k: md[k] for k in ("title", "description", "tags", "chapters", "altered_content", "category", "language") if k in md})
        if kind == "short":   # the publisher puts this channel's own video link back in
            d["description"] = "\n".join(l for l in d["description"].splitlines() if not l.startswith("Full breakdown:")).rstrip()
    else:
        mm = manifest_meta(job_dir, kind) if job_dir else {}
        if mm.get("title"): title = mm["title"]
        d.update({k: v for k, v in mm.items() if k != "title" and (v or k == "altered_content")})
        if kind == "short" and str(d.get("title") or "").strip():
            title = str(d["title"]).strip()   # owner 2026-12-12: the Short's own title, not the job headline (it was cut mid-word)
        if title:
            d["title"] = title if kind == "long" else short_title(title)
    d["chapters"] = clean_chapters(d.get("chapters"))
    if seen and seen["metadata"].get("thumbnail") and not d.get("thumbnail"):   # the thumbnail already chosen for this video
        try:
            img = _get_bytes(cfg, f"/api/thumbnail/{seen['channel']}/{job}/{kind}/{seen['metadata']['thumbnail']}")
            d["thumbnail"] = _post_file(cfg, "/api/thumbnail", dict(job=job, channel=channel, kind=kind), img)["thumbnail"]
        except Exception: pass
    designed = Path(job_dir) / "output" / "thumbnail_16_9.png" if job_dir and kind == "long" else None
    if not d.get("thumbnail") and designed and designed.is_file():   # the explainer's own designed thumbnail (owner, 2026-11-18)
        try:
            import io
            from PIL import Image
            buf = io.BytesIO(); Image.open(designed).convert("RGB").save(buf, "JPEG", quality=92)
            d["thumbnail"] = _post_file(cfg, "/api/thumbnail", dict(job=job, channel=channel, kind=kind), buf.getvalue())["thumbnail"]
        except Exception: pass
    if not d.get("thumbnail"):
        at = 2.5 if kind == "short" else (_face_frame(job_dir) if job_dir else None) or max(1.0, min(60.0, length * 0.1))
        d["thumbnail"] = _http(cfg, "/api/thumbnail", form=dict(job=job, channel=channel, kind=kind, seconds=f"{at:.2f}"))["thumbnail"]
    if job_dir:   # owner 2026-12-08: DVIDS media used -> its credits + the DoW disclaimer, once
        from . import dvids
        from . import open_fill
        base = (d.get("description") or "").rstrip()
        room = DESC_LIMIT - len(dvids.add_to_description(base, job_dir)) - 2   # the DoW disclaimer always fits first
        blk = open_fill.description_block(job_dir, budget=room)
        if blk and blk not in base: base = (base + chr(10) * 2 + blk).strip()
        d["description"] = dvids.add_to_description(base, job_dir)
    d.update(visibility=str(cfg.get("youtube_main_visibility") or "Unlisted"), channel=channel)   # owner, 2026-11-20: Unlisted (was Private), so end screens and Related links work
    return d


def _gone(cfg, channel, job, last, say):
    """owner 2026-12-08: the last drop's videos were deleted from the channel (the India Short went to another job's
    keep-newest-2 prune) - the same render is then dropped again instead of counting as already up."""
    ids = {v.get("video_id") for v in last.values() if isinstance(v, dict) and v.get("video_id")}
    if not ids: return False
    try: on = _http(cfg, "/api/drops?" + urllib.parse.urlencode({"channel": channel, "job": job}))
    except Exception: return False
    live = {r.get("video_id") for r in on if not r.get("deleted")}
    if ids & live: return False
    say(f"the last drop ({', '.join(sorted(ids))}) is no longer on the channel; dropping this render again")
    return True


def process(cfg, job_dir, log=None):
    """Drop this job's current videos on the main channel when they changed since the last drop, then keep only the newest
    two drops. -> True when done (or nothing to do), False to retry later."""
    say = _log_to(job_dir, log)
    if not cfg.get("youtube_main_on", True): return True
    vids = dict(outputs(job_dir))
    if "long" not in vids and not (cfg.get("youtube_main_allow_short_only", True) and "short" in vids):
        if vids: say("only a Short was made; nothing saved (a Short needs its video to link to)")
        return True
    job, channel = Path(job_dir).name, str(cfg.get("youtube_main_channel") or "tariqhasnain")
    sig = _sig(vids)
    lp, led = _ledger(job_dir)
    drops = led.get("drops") or []
    dsig = _desc_sig(job_dir, tuple(vids))
    failed = led.get("drop_failed") or {}
    if failed.get("sig") == sig and failed.get("desc") == dsig:
        return True   # refused twice for the same content: no spin (Grok 12-16); a rebuilt description or render tries again
    if drops and drops[-1].get("sig") == sig and not _gone(cfg, channel, job, drops[-1], say):
        return _relink(cfg, job_dir, job, channel, drops[-1], say)   # on the channel; its Short's Related link may still be missing
    try:   # Harness rule 9 (12-30): a "Local State" lost mid-save is restored before every try, not only before a job
        from . import drop_profile
        fixed = drop_profile._live_ok(cfg) and drop_profile.repair_local_state(drop_profile.profile_dir(cfg))
        if fixed: say(f"YouTube drop profile: Local State restored from {fixed.name}")
    except Exception: pass
    try:
        published = _http(cfg, "/api/published")
        on_channel = _http(cfg, "/api/drops?" + urllib.parse.urlencode({"channel": channel, "job": job}))
    except Exception as e:
        say(f"YouTube Publisher not reachable ({str(e)[:120]}); retrying in {RETRY // 60} min"); return False
    legacy = any(r.get("channel") == channel and r.get("job") == job and not r.get("deleted") for r in published)
    if not drops and not on_channel and legacy:   # saved before the drop rule: these files are already up, as a published record
        led["drops"] = [dict(n=0, sig=sig, at=time.time(), legacy=True)]
        lp.write_text(json.dumps(led, indent=1), encoding="utf-8")
        return True
    n = max([int(r.get("drop") or 0) for r in on_channel] + [int(d.get("n") or 0) for d in drops] + [0]) + 1
    pending = led.get("pending_drop")
    if pending and pending.get("sig") == sig:
        n = pending["n"]   # an interrupted try of this same render: resume it under its number (no duplicate upload)
    led["pending_drop"] = dict(n=n, sig=sig); lp.write_text(json.dumps(led, indent=1), encoding="utf-8")
    s = _state(job_dir)
    title = str(s.get("title") or "").strip()
    try:
        from . import media
        long_d = dict(_draft(cfg, job, "long", channel, title, media.dur(vids["long"]), job_dir, published), drop=n) if "long" in vids else None
        if "short" in vids:
            fit = fit_short(job_dir, vids["short"], say)
            if fit is None: vids.pop("short")
            else: vids["short"] = fit
        if "short" in vids:
            short_d = dict(_draft(cfg, job, "short", channel, title, media.dur(vids["short"]), job_dir, published), drop=n)
        if long_d is None:   # a Short-only job (2026-12-07: this crashed with KeyError 'long' and retried forever)
            if "short" not in vids:
                return True   # the Short was refused by fit_short and there is no explainer: nothing to drop
            ids = {"short_task": _publish(cfg, short_d)}
        elif "short" in vids:
            ids = _http(cfg, "/publish/pair", data={"long": long_d, "short": short_d})
        else:
            ids = {"long_task": _publish(cfg, long_d)}
    except Exception as e:
        msg = str(e)[:200]
        busy = "in progress" in msg or "shared Chrome profile" in msg
        if not busy:   # Grok 12-16: a content refusal (job 141425: a bare 'Source: "title" -' line) retried the same input forever
            lp, led = _ledger(job_dir)
            last = led.get("last_refusal") or {}
            if last.get("msg") == msg and last.get("sig") == sig and last.get("desc") == dsig:
                led["drop_failed"] = dict(reason=msg, at=time.time(), sig=sig, desc=dsig, n=n)
                led.pop("pending_drop", None); led.pop("last_refusal", None)
                lp.write_text(json.dumps(led, indent=1), encoding="utf-8")
                say(f"DROP FAILED: the publisher refused the same content twice ({msg}); not retried until the description "
                    "or the render changes")
                fail_job(job_dir, f"drop refused twice by the publisher: {msg}", log)   # harness rule 4: failed, loudly
                return True
            # canary 1 (12-22): a refusal uploads nothing - no "pending_drop" left behind, or the idle restart waits hours on it
            led.pop("pending_drop", None)
            led["last_refusal"] = dict(msg=msg, sig=sig, desc=dsig, at=time.time())
            lp.write_text(json.dumps(led, indent=1), encoding="utf-8")
        say(("publisher busy" if busy else f"not dropped ({msg})") + f"; retrying in {RETRY // 60} min")
        return False
    say(f"drop {n}: uploading {(long_d or short_d).get('visibility')} to {channel}: " + ", ".join(sorted(k.replace('_task', '') for k in ids)))
    last = ids.get("short_task") or ids.get("long_task")
    deadline = time.time() + 3 * 3600
    while time.time() < deadline:
        time.sleep(30)
        try: t = _http(cfg, f"/publish/status/{last}")
        except Exception: continue
        if t.get("status") in ("complete", "error", "cancelled"): break
    rows = {}
    for k, tid in ids.items():
        try: t = _http(cfg, f"/publish/status/{tid}")
        except Exception as e: t = {"status": "unknown", "error": str(e)[:120]}
        r = t.get("result") or {}
        rows[k.replace("_task", "")] = dict(status=t.get("status"), error=t.get("error"), url=r.get("url"), video_id=r.get("video_id"),
                                            related=r.get("related_video_id"), link_error=r.get("link_error"))
        if k == "short_task" and "short" in vids: rows["short"]["metadata"] = short_d   # reused to set its Related link later
        say(f"drop {n} {k.replace('_task', '')}: {t.get('status')} {r.get('url') or t.get('error') or ''}"
            + (f" (link: {r.get('link_error')})" if r.get("link_error") else ""))
    if not all(v["status"] == "complete" for v in rows.values()):
        return False   # retried later under the same drop number (resume)
    lp, led = _ledger(job_dir)
    led.setdefault("drops", []).append(dict(n=n, sig=sig, at=time.time(), channel=channel, **rows))
    led.pop("pending_drop", None); led.pop("drop_failed", None); led.pop("last_refusal", None); led.pop("drop_requested", None)
    lp.write_text(json.dumps(led, indent=1), encoding="utf-8")
    _clear_upload_failure(job_dir, say)
    if long_d is None and rows.get("short", {}).get("video_id"):   # a Short-only job: its Related video is a sibling job's explainer
        say(f"Short-only drop: its Related video is set to the same source's explainer in {LINK_DELAY // 60} min")
        queue(job_dir, None, delay=LINK_DELAY)
    over = _over_shorts_limit(job_dir, vids.get("short")) if rows.get("short", {}).get("link_error") else 0
    if over:
        say(f"the Short runs {over // 60:.0f}:{over % 60:02.0f}: YouTube files a video over 3:00 as a regular video, which has no "
            "Related video field - its description's 'Full breakdown' link points at the explainer instead")
    elif rows.get("short", {}).get("link_error") and rows.get("long", {}).get("video_id"):
        # owner 2026-12-04: the retries were refused only because the publisher wasn't given the Unlisted explainer's URL
        # (_link_only passes it now); YouTube lists a new upload in Studio's picker some time after it lands, so retry later
        say(f"Short's Related video not set yet; trying again in {LINK_DELAY // 60} min")
        queue(job_dir, None, delay=LINK_DELAY)
    keep = int(cfg.get("youtube_main_keep") or 2)
    try:   # owner: "only last two videos of the same render stay in the channel"
        pr = _http(cfg, "/drops/prune", data={"channel": channel, "job": job, "keep": keep, "jobs": same_source(job_dir)}, timeout=1800)
        if pr.get("deleted") or pr.get("errors"):
            say(f"kept the newest {keep}; deleted older drops {', '.join(pr.get('deleted') or []) or 'none'}"
                + (f"; not deleted: {'; '.join(pr['errors'])}" if pr.get("errors") else ""))
    except Exception as e:   # the next drop prunes again; a missed delete is never a failed drop
        say(f"older drops not pruned yet ({str(e)[:120]})")
    return True

SHORTS_MAX = 180   # YouTube: a vertical video over 3:00 is a regular video (no Related video field)


def fit_short(job_dir, path, say=print):
    """owner 2026-12-06 ("If a Short is over 3:00 after the publisher adds its cards, the publisher must either speed up the
    video slightly, trim a few frames from the B-roll, or skip the intro/outro card"). The drop adds no cards, so the last
    line of defence is a slight speed-up (at most short.MAX_SPEED, the owner's "not hurried" limit) of a COPY in
    output/publish/ - the render itself is never changed. Past that the Short is held back (the explainer still drops) and
    logged: short.build's length guard (short_never_over_3min) re-cuts it. -> the file to upload, or None to hold it."""
    from . import media
    from .short import MAX_SPEED
    src = Path(path); secs = media.dur(src) or 0
    if secs <= SHORTS_MAX: return src
    sp = secs / (SHORTS_MAX - 0.5)
    if sp > MAX_SPEED + 1e-6:
        say(f"the Short runs {int(secs) // 60}:{int(secs) % 60:02d}: past 3:00 even at {MAX_SPEED:.2f}x - held back from this drop "
            "(it would land as a regular video); re-cut it under 3:00 and it drops on the next change")
        return None
    out = Path(job_dir) / "output" / "publish" / f"{src.stem}_fit.mp4"
    if not (out.is_file() and out.stat().st_mtime >= src.stat().st_mtime and (media.dur(out) or 999) <= SHORTS_MAX):
        out.parent.mkdir(parents=True, exist_ok=True); tmp = out.with_suffix(".tmp.mp4")
        media.ff("-i", src, "-filter_complex", f"[0:v]setpts=PTS/{sp:.5f}[v];[0:a]atempo={sp:.5f}[a]", "-map", "[v]", "-map", "[a]",
                 "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                 "-movflags", "+faststart", tmp)
        tmp.replace(out)
    say(f"the Short runs {int(secs) // 60}:{int(secs) % 60:02d}: uploading a {sp:.3f}x copy ({media.dur(out):.1f}s) so it stays a Short")
    return out


def _over_shorts_limit(job_dir, path=None):
    """-> the Short's length in s when it is over 3:00 (no Related video can be set on it), else 0."""
    try:
        from . import media
        secs = media.dur(path or dict(outputs(job_dir))["short"])
        return secs if secs and secs > SHORTS_MAX + 0.5 else 0
    except Exception:
        return 0


def same_source(job_dir):
    """owner 2026-12-04 ("only keep the last 2 uploads"): the other jobs made from the same source video - one VIDEO for the
    keep-newest-2 rule, so three jobs of one episode no longer leave every upload on the channel. -> [job ids]"""
    from .transcript import video_id
    job_dir = Path(job_dir)
    def key(d):
        try: s = json.loads((d / "state.json").read_text(encoding="utf-8"))
        except (OSError, ValueError): return None
        u = str(s.get("url") or "").strip()
        return (video_id(u) or u) if u else None
    me = key(job_dir)
    if not me: return []
    return [d.name for d in job_dir.parent.iterdir()
            if d.is_dir() and d != job_dir and (d / "output" / "youtube_main.json").is_file() and key(d) == me]


def _mark_waiting(job_dir, n):
    """This drop's Short link waits for the pair to be published: no more retries (start-up sweep included)."""
    lp, led = _ledger(job_dir)
    for d in led.get("drops") or []:
        if d.get("n") == n: d["link_waits_publish"] = True
    lp.write_text(json.dumps(led, indent=1), encoding="utf-8")


def _publish(cfg, body):
    """/publish -> task id. An earlier try that stopped part-way left its upload as a Studio draft: the publisher then refuses
    a new upload ("Previous upload state exists"), so that draft is finished instead (mode resume: no second upload).
    owner, 2026-11-19: drafts sat on the main channel because every retry asked for a new upload and was refused."""
    try: return _http(cfg, "/publish", data=body)["task_id"]
    except RuntimeError as e:
        if "Previous upload state exists" not in str(e): raise
        return _http(cfg, "/publish", data=dict(body, mode="resume"))["task_id"]


# owner 2026-12-08 ("do implement for the future but leave it for now"): a Short dropped from its own job links to the
# explainer of a sibling job made from the same source. Only drops from this point on (the India Short stays as it is).
SIBLING_LINK_FROM = 1796770591


def _sibling_explainer(cfg, job_dir, channel):
    """The newest explainer drop still on the channel among the jobs made from the same source -> {video_id, url} or None."""
    best = None
    for name in same_source(job_dir):
        d = Path(job_dir).parent / name
        try: led = json.loads((d / "output" / "youtube_main.json").read_text(encoding="utf-8"))
        except (OSError, ValueError): continue
        try: live = {r.get("video_id") for r in _http(cfg, "/api/drops?" + urllib.parse.urlencode({"channel": channel, "job": name}))
                     if not r.get("deleted")}
        except Exception: continue
        for dr in led.get("drops") or []:
            lo = dr.get("long") or {}
            if lo.get("video_id") in live and (best is None or float(dr.get("at") or 0) > best[0]):
                best = (float(dr.get("at") or 0), {"video_id": lo["video_id"], "url": lo.get("url")})
    return best[1] if best else None


def _relink(cfg, job_dir, job, channel, last, say):
    """The newest drop is on the channel: when its Short's Related video doesn't point at its long video yet, reopen the Short
    and set it (never a re-upload). -> True when nothing is left to do, False to be retried (the worker re-queues)."""
    lo, sh = last.get("long") or {}, last.get("short") or {}
    if not lo.get("video_id") and sh.get("video_id") and float(last.get("at") or 0) >= SIBLING_LINK_FROM:
        lo = _sibling_explainer(cfg, job_dir, channel) or {}
    target = lo.get("video_id")
    if not (target and sh.get("video_id")) or sh.get("related") == target: return True
    tries = int(last.get("link_tries") or 0)
    if tries >= LINK_TRIES or _over_shorts_limit(job_dir):   # over 3:00: not a Short on YouTube, nothing to link
        return True
    if not sh.get("metadata"):   # a drop made before the metadata was kept: rebuild the Short's draft
        try:
            from . import media
            vids = dict(outputs(job_dir))
            sh["metadata"] = dict(_draft(cfg, job, "short", channel, str(_state(job_dir).get("title") or ""), media.dur(vids["short"]),
                                         job_dir, _http(cfg, "/api/published")), drop=last.get("n"))
        except Exception as e:
            say(f"Short link: its draft couldn't be rebuilt ({str(e)[:120]})"); return False
    ok = _link_only(cfg, {"long": lo, "short": sh}, say)
    if ok == "unpublished":
        _mark_waiting(job_dir, last.get("n")); return True
    lp, led = _ledger(job_dir)
    for d in led.get("drops") or []:
        if d.get("n") == last.get("n"):
            d["link_tries"] = tries + 1
            if ok: d.setdefault("short", {})["related"] = target; d["short"]["link_error"] = None
    lp.write_text(json.dumps(led, indent=1), encoding="utf-8")
    if not ok and tries + 1 < LINK_TRIES: queue(job_dir, None, delay=LINK_DELAY)
    return True


def _link_only(cfg, mine, say):
    """YouTube offers a long video as a Short's Related video only some time after its upload (minutes to hours: it is not
    in Studio's picker yet), so the pair's own link step often fails. Retried here: the Short is reopened (not re-uploaded)
    and only its Related video is set. -> True once it points at the long video."""
    target = mine["long"]["video_id"]
    body = dict(mine["short"].get("metadata") or {}, mode="resume", link_target=target)
    # owner 2026-12-04: the publisher refused every retry ("explainer not published yet") because it was never TOLD the Unlisted
    # explainer's URL - it only knows published records. The drop knows it: pass it (Related video + the description's link)
    body["long_url"] = mine["long"].get("url") or f"https://www.youtube.com/watch?v={target}"
    body.pop("confirm_replace", None)
    try: tid = _http(cfg, "/publish", data=body)["task_id"]
    except Exception as e:
        if "not published yet" in str(e):
            say("Short's Related video waits for the pair to be published (the explainer is not published yet)")
            return "unpublished"
        say(f"Short link not set yet ({str(e)[:120]})"); return False
    t = {}
    for _ in range(60):
        time.sleep(15)
        try: t = _http(cfg, f"/publish/status/{tid}")
        except Exception: continue
        if t.get("status") in ("complete", "error", "cancelled"): break
    r = (t or {}).get("result") or {}
    ok = r.get("related_video_id") == target
    say(f"Short's Related video -> {target}: " + ("set" if ok else f"not yet ({str(r.get('link_error') or t.get('error'))[:100]}); retrying later"))
    return ok


SERVER = False   # set by server.py: only the Studio server's process keeps a drop worker alive


def _hand_to_server(job_dir, delay):
    """owner 2027-01-01 (nickel job): the editor ran from a repair script; its queue() thread died with the script and the
    edited cuts were not dropped until the next restart's sweep (115th of 116). Outside the server, the drop is handed to the
    running server; if it does not answer, the job is marked so the next start's sweep takes it first. -> how"""
    import os
    jd = Path(job_dir)
    if os.environ.get("PYTEST_CURRENT_TEST"): return "test"
    try:
        import requests
        r = requests.post(f"http://127.0.0.1:{os.environ.get('VS_PORT', '42020')}/api/jobs/{jd.name}/main_drop",
                          json={"delay": delay}, timeout=10)
        if r.ok and (r.json() or {}).get("ok"): return "server"
    except Exception:
        pass
    _mark_requested(jd)
    return "marked"


def _mark_requested(jd):
    lp, led = _ledger(jd)
    try:
        lp.parent.mkdir(parents=True, exist_ok=True)
        led["drop_requested"] = time.time(); lp.write_text(json.dumps(led, indent=1), encoding="utf-8")
    except OSError:
        pass


def queue(job_dir, log=None, delay=0):
    """Ask the worker to save this job (after `delay` s; a later queue of the same job moves the time)."""
    global _thread
    if not SERVER:
        return _hand_to_server(job_dir, delay)
    with _cv:
        _due[str(job_dir)] = (time.time() + delay, log)
        if _thread is None or not _thread.is_alive():
            _thread = threading.Thread(target=_worker, name="youtube-main", daemon=True); _thread.start()
        _cv.notify()


class UploadTimeout(RuntimeError):
    pass


def process_with_deadline(cfg, jd, log, deadline=None, fn=None):
    """process() with a hard deadline (cfg upload_deadline_s, default 4 h: the upload itself may poll up to 3 h). The upload runs in its own thread; past the
    deadline it is abandoned and UploadTimeout is raised (the worker goes on to the next job)."""
    deadline = float(deadline if deadline is not None else (cfg or {}).get("upload_deadline_s", 4 * 3600))
    box = {}
    def run():
        try: box["ok"] = (fn or process)(cfg, jd, log)
        except BaseException as e: box["err"] = e
    t = threading.Thread(target=run, name="youtube-main-upload", daemon=True); t.start(); t.join(deadline)
    if t.is_alive():
        raise UploadTimeout(f"upload timeout: the drop of {Path(jd).name} ran past its {deadline:.0f} s deadline")
    if "err" in box: raise box["err"]
    return box.get("ok")


def _clear_upload_failure(jd, say):
    """A job failed only at its drop (fail_job) and later dropped (rebuilt description): finished again, said in its log."""
    f = Path(jd) / "state.json"
    try: st = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError): return
    if not (st.get("status") == "error" and st.get("upload_status") == "failed"): return
    st.update(status="finished", stage="done", upload_status="done"); st.pop("error", None)
    tmp = f.with_suffix(".tmp"); tmp.write_text(json.dumps(st, indent=1, ensure_ascii=False), encoding="utf-8"); tmp.replace(f)
    say("upload failure cleared: the drop went through; job finished")


def fail_job(jd, reason, log=None):
    """Mark the job FAILED with the upload stage and reason (state.json), and say so in its log and the drop log."""
    _log_to(jd, log)(f"FAILED: {reason}")
    f = Path(jd) / "state.json"
    try:
        st = json.loads(f.read_text(encoding="utf-8"))
        st.update(status="error", stage="upload", error=f"Upload failed: {reason}"[:500], upload_status="failed")
        tmp = f.with_suffix(".tmp"); tmp.write_text(json.dumps(st, indent=1, ensure_ascii=False), encoding="utf-8"); tmp.replace(f)
        with open(Path(jd) / "log.txt", "a", encoding="utf-8") as fh:
            fh.write(time.strftime("[%H:%M:%S] ") + f"FAILED at 'upload': {reason}\n")
    except (OSError, ValueError) as e:
        print(f"youtube_main: could not mark {Path(jd).name} failed ({e}); reason: {reason}", flush=True)


def _worker():
    from . import config
    while True:
        with _cv:
            while not _due: _cv.wait()
            jd, (t, log) = min(_due.items(), key=lambda kv: kv[1][0])
            if t > time.time(): _cv.wait(timeout=min(60, t - time.time())); continue
            _due.pop(jd)
        try: ok = process_with_deadline(config.load(), jd, log)
        except UploadTimeout as e:   # harness rule 3/4: a hung upload is a FAILED job, loudly - never a worker stuck forever
            fail_job(jd, str(e), log); continue
        except Exception as e:
            _log_to(jd, log)(f"failed ({type(e).__name__}: {str(e)[:200]})"); ok = False
        if ok: _tries.pop(jd, None); continue
        _tries[jd] = _tries.get(jd, 0) + 1
        if _tries[jd] < TRIES: queue(jd, log, delay=RETRY)
        else: _log_to(jd, log)(f"gave up after {TRIES} tries; retried at the next Video Studio start")


def finished_time(job_dir):
    """When the job really finished: state.json "finished_at", else its newest finished video. Never the state file's own
    mtime (2026-11-29: a one-off rewrite of every state.json on 11-25 made 107 October jobs look new, and the start-up
    sweep began uploading them as drops)."""
    try:
        t = json.loads((Path(job_dir) / "state.json").read_text(encoding="utf-8")).get("finished_at")
        if t:
            return float(t)
    except (OSError, ValueError, TypeError):
        pass
    times = [Path(p).stat().st_mtime for p in dict(outputs(job_dir)).values() if Path(p).is_file()]
    return max(times) if times else 0.0


def sweep(jobs_dir):
    """Server start: queue every job FINISHED since SINCE that may not be on the main channel."""
    n = 0
    jobs = sorted(Path(jobs_dir).iterdir()) if Path(jobs_dir).is_dir() else []
    # 2026-12-10: an upload a restart cut short ("pending_drop" in its ledger) goes first, not an hour behind ~60 done jobs
    jobs.sort(key=lambda d: not (_ledger(d)[1].get("pending_drop") or _ledger(d)[1].get("drop_requested")))   # stable: oldest first otherwise
    for d in jobs:
        if (d / "state.json").is_file() and outputs(d) and finished_time(d) >= SINCE:
            queue(d, delay=180 + 60 * n); n += 1
    return n
