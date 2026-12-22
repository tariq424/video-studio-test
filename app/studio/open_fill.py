"""Round 2: the dynamic open-media gap fill (owner 2026-12-08).

"I tested this by asking Gemini: 'Find an image or video for this scene which is open source from public license free media,
like NOAA or other websites or YouTube Creative License.' ... Round 2 (The Dynamic Gap Fill): after the first round, do a
second pass. Use a search prompt exactly like the Gemini one above ... Do not hardcode specific sites ... Line these extra
assets up to be spliced in between the already created assets. If they download successfully, add them in. If they fail, log
the error and move on. No harm, no foul."

After the walk has filled every beat (round 1: plan, prompts, Flow batch, rungs) and before the timeline is rendered:
  1. scenes   the longest still / generated shots of the video (>= MIN_SPAN s; at most open_fill_max, two per beat), each with
              the words spoken over it
  2. ask      ONE Gemini message (open_sources.gemini; DeepSeek web search if Gemini can't) carrying the owner's own
              sentence for every scene - no site list
  3. verify   every link goes through open_sources.resolve: the licence is read on the source's own page (Commons, NASA,
              LoC, Internet Archive, US federal hosts, DVIDS's own PUBLIC DOMAIN mark, YouTube's CC-BY field); a picture must
              share a real word with its scene (open_sources.matches)
  4. download photos >= 900 px wide; videos as the raw file (YouTube CC: its first 30 s via yt-dlp), FFmpeg -> H.264, no
              sound, <= 1080p; DVIDS through dvids.fetch (signed-in profile, else its preview). Never played in a browser.
  5. splice   the asset goes IN BETWEEN the existing shots: the chosen shot is split at its middle, the new asset plays for
              up to INSERT_MAX s, then the original picture comes back ("cut" sub-shots of the same slot, so the editor's
              slots do not change). Credits: an on-screen side credit, <job>/open_fill_credits.json for the description.
Every failure is one log line and the scene keeps what round 1 gave it. Cached in <build|short>/open_fill.json, so a
re-render or a splice never asks again. Settings: open_fill_on (true), open_fill_max (16).
"""
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ASK = ("Find an image or video for this scene which is open source from public license free media, like NOAA or other "
       "websites or YouTube Creative License.")
MIN_SPAN = 6.0      # only shots this long are split (the new asset and the original both keep >= 3 s)
INSERT_MAX = 5.0    # seconds the new asset plays before the original shot returns
LICENCES = ("pd", "cc0", "by", "by-sa")


def _scene_words(b, a, e):
    return " ".join(str(w[0]) for w in b.get("words") or [] if a - 0.3 <= float(w[1]) <= e + 0.3).strip()


def _eligible(bg):
    from .legal_gate import third_party
    tag = str(bg.get("tag") or "").upper()
    return (bg.get("type") in ("image", "video") and bg.get("src") and not bg.get("user") and not third_party(bg)
            and not bg.get("open_fill") and "CARD" not in tag and not bg.get("cut"))


_SLOT = re.compile(r"(?<![a-z0-9])(s\d+_\d+)(?![0-9])")   # the plan slot a timeline shot was made for


def scenes(data, n_max=16, per_beat=2):
    """-> [{beat, i, a, e, text}] the longest eligible shots (a shot = a bg plus the "cut" pieces that follow it)."""
    out = []
    for b in data.get("beats") or []:
        if b.get("id") in ("end", "cold_open") or not b.get("words"): continue
        bgs = b.get("bgs") or []
        for i, bg in enumerate(bgs):
            if not _eligible(bg): continue
            j = i + 1
            while j < len(bgs) and bgs[j].get("cut") and bgs[j].get("src") == bg.get("src"): j += 1
            a = float(bg.get("from") or 0); e = float(bgs[j].get("from") or 0) if j < len(bgs) else float(b.get("dur") or 0)
            text = _scene_words(b, a, e)
            if e - a >= MIN_SPAN and len(text.split()) >= 6:
                m = _SLOT.search(Path(str(bg.get("src"))).name)
                out.append({"beat": b["id"], "i": i, "a": a, "e": e, "text": text[:300], "slot": m.group(1) if m else None})
    out.sort(key=lambda s: s["e"] - s["a"], reverse=True)
    keep, per = [], {}
    for s in out:
        if per.get(s["beat"], 0) >= per_beat: continue
        per[s["beat"]] = per.get(s["beat"], 0) + 1; keep.append(s)
        if n_max and len(keep) >= n_max: break
    return keep


def _ff(*a, timeout=900):
    from . import media
    return media.ff(*a, timeout=timeout)


def _video_ok(p):
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "format=duration",
                              "-of", "csv=p=0", str(p)], capture_output=True, text=True, timeout=60).stdout.strip()
        return float(out or 0)
    except Exception:
        return 0.0


def blank(pic):
    """True for a picture of one flat colour (2026-12-10 $40 Trillion Short 0:02: a 'Wikimedia Commons' photo that was pure
    black filled 4.4 s with nothing). pic = a path or a PIL image; unreadable counts as blank."""
    try:
        from PIL import Image, ImageStat
        im = pic if hasattr(pic, "convert") else Image.open(pic)
        g = im.convert("L"); g.thumbnail((256, 256))
        return ImageStat.Stat(g).stddev[0] < 4.0
    except Exception:
        return True


def download(cfg, x, d, log, job=None, tall=False):
    """A verified item -> local file (H.264 MP4 or a JPG) or None. Never raises; every failure is logged."""
    import hashlib, io
    from . import open_sources as osrc
    d.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(x["file"].encode()).hexdigest()[:16]
    try:
        if x.get("dvids"):
            from . import dvids
            got, _ = dvids.fetch(cfg, x["page"], d, log, job=job)
            if got and got.suffix.lower() in (".mp4",) and _video_ok(got) > 1: return got
            if got and got.suffix.lower() in (".jpg", ".jpeg", ".png"):
                if blank(got): log(f"    blank picture (one flat colour) skipped: {got.name}"); return None
                return got
            return None
        if x["kind"] == "photo":
            from PIL import Image
            p = d / f"of_{key}.jpg"
            if not p.is_file():
                r = osrc._get(x["file"], timeout=90)
                if not r: log(f"    download failed: {x['file'][:90]}"); return None
                im = Image.open(io.BytesIO(r.content))
                if im.mode in ("RGBA", "LA", "P") and ("A" in im.mode or "transparency" in im.info):
                    # a transparent PNG flattened by convert("RGB") turns black: lay it on white instead
                    im = im.convert("RGBA"); bgw = Image.new("RGBA", im.size, (255, 255, 255, 255)); im = Image.alpha_composite(bgw, im)
                im = im.convert("RGB")
                if im.width < 900: log(f"    too small ({im.width} px): {x['file'][:80]}"); return None
                if blank(im): log(f"    blank picture (one flat colour) skipped: {x['file'][:80]}"); return None
                im.save(p, "JPEG", quality=92)
            if blank(p): log(f"    blank picture (one flat colour) skipped: {p.name}"); return None
            return p
        raw, out = d / f"of_{key}_raw.mp4", d / f"of_{key}.mp4"
        if out.is_file() and _video_ok(out) > 1: return out
        if str(x.get("src", "")).startswith("YouTube"):
            subprocess.run([sys.executable, "-m", "yt_dlp", "--quiet", "--no-warnings", "--no-playlist", "-f",
                            "bv*[height<=1080][ext=mp4]/bv*[height<=1080]/b[height<=1080]", "--download-sections", "*0-30",
                            "--remux-video", "mp4", "-o", str(raw), x["file"]], capture_output=True, timeout=600)
        else:
            import requests
            with requests.get(x["file"], headers=osrc.UA, timeout=60, stream=True) as r:
                if r.status_code != 200: log(f"    download failed (HTTP {r.status_code}): {x['file'][:90]}"); return None
                n = 0
                with open(raw, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        n += len(chunk); f.write(chunk)
                        if n > 400 << 20: break   # 400 MB is plenty for a few seconds
        if not raw.is_file() or raw.stat().st_size < 10000: log(f"    video did not download: {x['file'][:90]}"); return None
        scale = "scale=-2:'min(1920,ih)'" if tall else "scale='min(1920,iw)':-2"
        _ff("-i", raw, "-t", 30, "-an", "-c:v", "libx264", "-preset", "fast", "-crf", 18, "-pix_fmt", "yuv420p", "-vf", scale,
            "-movflags", "+faststart", out)
        raw.unlink(missing_ok=True)
        return out if _video_ok(out) > 1 else None
    except Exception as e:
        log(f"    {x.get('src', '?')} item failed: {type(e).__name__}: {str(e)[:120]}")
        return None


def osrc_modified(lic):
    from .open_sources import modified
    return modified(lic)


def _credit(x):
    from .open_sources import modified
    mod = " (modified: cropped, reframed)" if modified(x.get("license")) else ""
    return x.get("credit") or (f"\"{x.get('title', '')[:80]}\" by {x.get('author', 'unknown')}, {x.get('license_name', '')}{mod}, "
                               f"via {x.get('src', '')} - {x.get('page', '')}")


def _record_credit(job, x):
    f = Path(job) / "open_fill_credits.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    try: rows = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError): rows = []
    c = _credit(x)
    if c not in rows:
        rows.append(c); f.write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")


_HEAD = "Public-domain / Creative-Commons media:"


def _compact(row):
    """One credit line, shorter but still title + author + licence + where: no 'https://', no 'via Wikimedia Commons -',
    and the '(modified: ...)' note moved to one line under the list."""
    r = re.sub(r"\s*\(modified:[^)]*\)", "", row)
    r = re.sub(r",?\s*via Wikimedia Commons\s*-\s*", " - ", r)
    return re.sub(r"https?://(?:www\.)?", "", r).strip()


def description_block(job, budget=None):
    """The credits block for the YouTube description. budget (characters) keeps it inside YouTube's 5000-character limit
    (job 20261221_173541: 36 credits = 7553 characters and the drop was refused twice): compact lines first, then the
    end of the list gives way to a '+N more' line. Without a budget the full list."""
    try: rows = json.loads((Path(job) / "open_fill_credits.json").read_text(encoding="utf-8"))
    except (OSError, ValueError): return ""
    rows = list(dict.fromkeys(str(r).strip() for r in rows or [] if str(r).strip()))
    if not rows: return ""
    full = _HEAD + "\n" + "\n".join(rows)
    if budget is None or len(full) <= budget: return full
    note = " ".join(x for x in (
        "All via Wikimedia Commons." if all("Wikimedia Commons" in r for r in rows) else "",
        "CC BY-SA pictures were cropped/reframed to fit the frame." if any("(modified:" in r for r in rows) else "") if x)
    small = [_compact(r) for r in rows]
    if len("\n".join([_HEAD] + small + ([note] if note else []))) > budget:   # every credit named beats links for some
        small = [re.sub(r"\s+-\s+\S*/\S*$", "", r) for r in small]
    keep = []
    for i, r in enumerate(small):
        rest = len(small) - i - 1
        tail = ([f"+{rest} more (list kept with the video's records)"] if rest else []) + ([note] if note else [])
        if len("\n".join([_HEAD] + keep + [r] + tail)) > budget:
            break
        keep.append(r)
    more = len(small) - len(keep)
    out = [_HEAD] + keep + ([f"+{more} more (list kept with the video's records)"] if more else []) + ([note] if note else [])
    txt = "\n".join(out)
    return txt if len(txt) <= budget and keep else ""


def splice_in(b, i, a, e, bg_new):
    """Put bg_new in the middle of the shot that starts at bgs[i] ([a, e)): it plays for <= INSERT_MAX s, then the shot that
    was running there comes back. All pieces are "cut" sub-shots of the slot, so slot numbering does not move."""
    bgs = b["bgs"]
    mid = round(a + (e - a) / 2 - min(INSERT_MAX, (e - a) / 2) / 2, 3)
    end = round(min(e - 1.5, mid + INSERT_MAX), 3)
    # the piece of the shot running at `end` (the original, or one of its cut pieces)
    run = max((k for k in range(i, len(bgs)) if float(bgs[k].get("from") or 0) <= end and (k == i or bgs[k].get("cut"))), default=i)
    back = dict(bgs[run], **{"from": end, "cut": True}); back.pop("cam", None)
    nb = dict(bg_new, **{"from": mid, "cut": True})
    if "slot" in bgs[i]: nb["slot"] = back["slot"] = bgs[i]["slot"]
    # drop the cut pieces that start inside [mid, end): they are covered by the new asset
    keep = [x for k, x in enumerate(bgs) if not (k > i and x.get("cut") and mid <= float(x.get("from") or 0) < end)]
    pos = next((k for k, x in enumerate(keep) if float(x.get("from") or 0) > mid), len(keep))
    keep[pos:pos] = [nb] + ([back] if end < e - 0.5 else [])
    b["bgs"] = keep
    return nb


def fill(cfg, job, data, pub, kind="explainer", log=print, gemini=None, resolve=None):
    """Round 2 on a filled timeline (in place). -> number of assets spliced in. Never raises."""
    try:
        return _fill(cfg, Path(job), data, Path(pub), kind, log, gemini, resolve)
    except Exception as e:
        log(f"  round 2 (open media): skipped - {type(e).__name__}: {str(e)[:160]}"); return 0


def _gather(cfg, job, sc, pub, tall, log, gemini, resolve, key):
    """ONE message for every scene, then licence check + download. -> {key(s): {"item": ...} | {"error": why}}"""
    from . import open_sources as osrc
    items = [{"ask": f"{ASK} Scene: {s['text']}", "generic": "", "beat": s.get("beat") or s.get("id")} for s in sc]
    log(f"Round 2 (open media): asking for {len(items)} scene(s) in one message")
    links = (gemini or osrc.gemini)(cfg, items, log)
    if not links:
        links = osrc.deepseek(cfg, items, log) if gemini is None else {}
    res = resolve or osrc.resolve
    cache = {}
    for n, s in enumerate(sc):
        got = None; why = "no links for this scene"
        for u in (links.get(n) or [])[:5]:
            try: cands = res(u)
            except Exception as e_: cands = []; why = f"{u[:80]}: {type(e_).__name__}"
            cands = [x for x in cands if x.get("license") in LICENCES and osrc.matches(x, {"ask": s["text"]})]
            if not cands: why = f"no licence-checked, matching media at {u[:90]}"; continue
            for x in cands[:3]:
                f = download(cfg, x, pub / "media" / "of", log, job=job, tall=tall)
                if f: got = dict(x, local=str(f)); break
                why = f"download failed for {x.get('file', '')[:90]}"
            if got: break
        cache[key(s)] = {"item": got} if got else {"error": why}
        if not got: log(f"  round 2 {key(s)}: {why} - keeps its round-1 shot")
    return cache


def plan_scenes(items, n_max=16):
    """[(slot id, narration)] -> the longest lines (>= 6 words), at most n_max: [{id, text}]"""
    out = [{"id": str(i), "text": " ".join(str(t).split())[:300]} for i, t in items if len(str(t).split()) >= 6]
    out.sort(key=lambda x: len(x["text"]), reverse=True)
    return out[:n_max]


def prefetch(cfg, job, items, kind="explainer", log=print, gemini=None, resolve=None):
    """Owner 2026-12-08 ("nothing should be fetched JIT ... all media ready in the planning stage"): round 2 runs in the PLAN,
    on the narration of every slot, before a single beat is walked. The build then only splices in what is already on disk
    (fill() matches each long shot to the gathered asset whose line it shares the most words with). -> assets on disk.
    Never raises."""
    try:
        if not cfg.get("open_fill_on", True): return 0
        job = Path(job); pub = job / ("short" if kind == "short" else "build") / "public"
        cache_f = pub.parent / "open_fill.json"
        try:
            old = json.loads(cache_f.read_text(encoding="utf-8"))
            if isinstance(old, dict) and "plan" in old:
                log("Round 2 (open media): already gathered in the plan (kept)"); return sum(1 for r in old["plan"] if r.get("item"))
        except (OSError, ValueError): pass
        from . import limits
        sc = plan_scenes(items, limits.cap(cfg, "open_fill_max") if limits.cap(cfg, "open_fill_max") is not None else 10 ** 6)
        if not sc: return 0
        t0 = time.time()
        got = _gather(cfg, job, sc, pub, kind == "short", log, gemini, resolve, key=lambda s: s["id"])
        rows = [dict(s, **got.get(s["id"], {})) for s in sc]
        cache_f.parent.mkdir(parents=True, exist_ok=True)
        cache_f.write_text(json.dumps({"plan": rows}, indent=1, ensure_ascii=False), encoding="utf-8")
        n = sum(1 for r in rows if r.get("item"))
        log(f"Round 2 (open media) in the plan: {n} of {len(rows)} line(s) have a public-domain / CC asset on disk "
            f"({time.time() - t0:.0f}s)")
        return n
    except Exception as e:
        log(f"  round 2 (open media) in the plan: skipped - {type(e).__name__}: {str(e)[:160]}"); return 0


_W = re.compile(r"[a-z0-9']{4,}")


def _overlap(a, b):
    x, y = set(_W.findall(a.lower())), set(_W.findall(b.lower()))
    return len(x & y) / max(1, min(len(x), len(y)))


def _local(x, pub):
    """The gathered file of a plan row, found under this job's public folder even when the job folder moved. -> Path or None"""
    f = Path(str(x.get("local") or ""))
    if not f.name: return None
    for c in (f, pub / "media" / "of" / f.name):
        if c.is_file():
            try: c.relative_to(pub); return c
            except ValueError: continue
    return None


def _match_plan(sc, rows, need=0.3, pub=None):
    """Each timeline scene -> a gathered row. First the shot made for the row's own slot (the plan gathered by slot), then
    the unused row whose line shares the most words. One gathered file is spliced in once. -> {scene key: row}"""
    free = []
    for r in rows:
        f = _local(r.get("item") or {}, pub) if pub is not None and r.get("item") else (
            Path(r["item"].get("local", "")) if r.get("item") and Path(r["item"].get("local", "")).is_file() else None)
        if f: free.append(dict(r, item=dict(r["item"], local=str(f))))
    out, used = {}, set()
    def take(s, r):
        out[f"{s['beat']}@{s['a']:.2f}"] = {"item": r["item"]}; used.add(r["item"]["local"])
        free[:] = [x for x in free if x["item"]["local"] not in used]
    for s in sorted(sc, key=lambda s: s["e"] - s["a"], reverse=True):
        r = next((r for r in free if s.get("slot") and str(r.get("id")) == s["slot"]), None)
        if r: take(s, r)
    for s in sorted(sc, key=lambda s: s["e"] - s["a"], reverse=True):
        if f"{s['beat']}@{s['a']:.2f}" in out or not free: continue
        best = max(free, key=lambda r: _overlap(s["text"], r["text"]))
        if _overlap(s["text"], best["text"]) >= need: take(s, best)
    return out


def _fill(cfg, job, data, pub, kind, log, gemini, resolve):
    if not cfg.get("open_fill_on", True): return 0
    tall = kind == "short" or float(data.get("h") or 0) > float(data.get("w") or 1)
    cache_f = pub.parent / "open_fill.json"
    try: cache = json.loads(cache_f.read_text(encoding="utf-8"))
    except (OSError, ValueError): cache = None
    planned = isinstance(cache, dict) and "plan" in cache
    from . import limits
    _cap = limits.cap(cfg, "open_fill_max")
    sc = scenes(data, 0, 99) if planned else scenes(data, 10 ** 6 if _cap is None else _cap)   # planned: every shot can meet its slot's row
    if not sc and cache is None: return 0
    t0 = time.time()
    if planned:   # gathered in the plan: only what is on disk is spliced in (no fetching)
        cache = _match_plan(sc, cache["plan"], pub=pub)
        sc = [s for s in sc if f"{s['beat']}@{s['a']:.2f}" in cache]
    elif cache is None:
        if not cfg.get("open_fill_jit", False):   # owner 2026-12-08: no fetching at render time
            log("  round 2 (open media): nothing was gathered in the plan - no fetching at render time"); return 0
        cache = _gather(cfg, job, sc, pub, tall, log, gemini, resolve, key=lambda s: f"{s['beat']}@{s['a']:.2f}")
        cache_f.parent.mkdir(parents=True, exist_ok=True)
        cache_f.write_text(json.dumps(cache, indent=1, ensure_ascii=False), encoding="utf-8")
    n = 0
    beats = {b["id"]: b for b in data.get("beats") or []}
    for s in sorted(sc, key=lambda s: (s["beat"], -s["a"])):   # later shots first: earlier indexes stay valid
        rec = cache.get(f"{s['beat']}@{s['a']:.2f}") or {}
        x = rec.get("item")
        if not x or not Path(x.get("local", "")).is_file(): continue
        f = Path(x["local"])
        try: rel = f.relative_to(pub).as_posix()
        except ValueError: continue
        is_vid = f.suffix.lower() == ".mp4"
        bg = {"type": "video" if is_vid else "image", "src": rel, "open_fill": True,
              "tag": f"ARCHIVE · {x.get('src', 'open media')} · {x.get('license_name') or 'public domain'}"[:80],
              "side_credit": (f"{x.get('author', '')[:40]} · {x.get('src', '')} · {x.get('license_name', '')}".strip(" ·")
                              + osrc_modified(x.get("license")))}
        if is_vid: bg["rate"] = 1.0
        splice_in(beats[s["beat"]], s["i"], s["a"], s["e"], bg)
        _record_credit(job, x); n += 1
    if planned:
        have = len({str(Path(str((r.get("item") or {}).get("local") or "")).name) for r in json.loads(cache_f.read_text(encoding="utf-8"))["plan"] if r.get("item")})
        log(f"  round 2 (open media): {n} of {have} planned public-domain / CC asset(s) spliced in between the shots"
            f" (by slot, else by shared words; each file once) in {time.time() - t0:.0f}s")
    elif n or sc:
        log(f"  round 2 (open media): {n} public-domain / CC asset(s) spliced in between the shots"
            f" ({len(sc) - n} scene(s) kept their round-1 shot) in {time.time() - t0:.0f}s")
    return n
