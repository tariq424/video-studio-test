"""Live breadcrumbs for a Studio job (owner 2026-12-31, in the run window since 2027-01-01): what each stage started, per beat
what was tried - the search phrase, pass / fail, why, time taken, the exact provider and prompt - why a rung was turned off,
and per attempt a thumbnail of the media it made (rejects too) that opens in a player. Read from the job's log.txt and the
stock / Stock Finder ledgers; served by /api/jobs/<id>/breadcrumbs and shown in the job page (static/breadcrumbs.html)."""
import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

LINE = re.compile(r"^\[(\d\d):(\d\d):(\d\d)\] ?(.*)$")
STAGE = re.compile(r"^== (.+?) ==$")
BID = r"(b\d+|s\d+(?:_\d+)?)"
RUNG = re.compile(r"^\s+" + BID + r": ([a-z0-9_]+): (fired|failed|made with|skipped|timed out|error)[:,]?\s*(.*)$")
KEEP = ("Transcript:", "precheck:", "Stock requests:", "Music requests:", "Flow batch", "Koda's stock", "RUNG OFF",
        "open sources:", "YouTube drop", "Short: ", "Explainer", "story QC", "Story QC", "QC:", "render", "Render",
        "drop", "upload", "FAILED", "ERROR", "Traceback", "finished", "Job ", "Asset preflight", "waiting for Koda")
NOISE = ("already fired", "off for this job")
HERE = Path(__file__).resolve().parent


def secs(h, m, s): return int(h) * 3600 + int(m) * 60 + int(s)


def dur(t):
    t = max(0, int(t)); return f"{t // 60}m{t % 60:02d}s" if t >= 60 else f"{t}s"


def _json(p):
    try: return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception: return {}


def cut_of(bid): return "short" if bid.startswith("b") else "explainer"


def _ffmpeg():
    return shutil.which("ffmpeg") or "ffmpeg"


PROV_NAMES = {"cloudflare": "Cloudflare", "hf": "Hugging Face", "bing": "Bing", "imagebot": "ImageBot", "chatgpt": "ChatGPT",
              "grok": "Grok", "meta": "Meta", "gemini": "Gemini"}
MAKER_PROMPT = re.compile(r"^\s+(cloudflare|hf|bing|imagebot|chatgpt|grok|meta|gemini)\w*: prompt \(\d+ words\): \"?(.*?)\"?$")
MEDIA_EXT = (".mp4", ".webm", ".mov", ".jpg", ".jpeg", ".png", ".webp")


def provider(rung, why, last_maker=""):
    """The exact source of an attempt's media, in words: 'AI image by Cloudflare', 'ImageBot clip', 'Source video at 9:24'."""
    w = why or ""
    if rung in ("stock", "stock (Koda)") and re.search(r"Muse|Koda", w): return "Koda"   # the Short's stock step is Koda's clip
    m = re.search(r"AI image \((\w+)\)", w)
    if m: return f"AI image by {PROV_NAMES.get(m.group(1).lower(), m.group(1))}"
    if "ImageBot clip" in w: return "ImageBot clip"
    if "ImageBot" in w or rung in ("imagebot",): return "ImageBot picture"
    if rung == "imagebot_clip": return "ImageBot clip"
    m = re.search(r"source evidence at ([\d.]+)s", w)
    if m: t = int(float(m.group(1))); return f"Source video at {t // 60}:{t % 60:02d}"
    if rung == "source": return "Source video"
    if rung in ("flow_batch", "flow"): return "Flow Veo clip" if "Veo" in w else "Flow picture"
    if rung in ("blender", "stage", "stage_atlas", "threejs"): return {"threejs": "three.js scene"}.get(rung, "STAGE 3D scene")
    if rung == "custom_code": return "Code-drawn scene"
    if rung in ("animated_still", "animated_still_late"):
        f = re.search(r"\[([^\]]+\.(?:jpe?g|png|webp))\]", w)   # 12-31: the pipeline names the file it moved
        fname = f" ({f.group(1)})" if f else ""
        m = re.search(r"from (makers \(([^)]+)\)|\w+)", w)
        src = (m.group(2) or m.group(1)) if m else ""
        if src == "ai_image" and last_maker: src = last_maker
        if src == "makers":   # no maker named: never pretend one drew it (s5_1 was a source credit label)
            return f"Animated still from an unknown file{fname or ' (maker not recorded)'}"
        return (f"Animated still from {PROV_NAMES.get(src, src.replace('_', ' ').title())}{fname}" if src else "Animated still")
    if rung in ("makers", "makers_late", "ai_image"):
        return f"AI image by {last_maker}" if last_maker else "AI image"
    if rung == "koda": return "Koda"
    if rung in ("stock", "stock (Koda)"): return "Own stock search (Pexels / Pixabay / Wikimedia)"
    if rung in ("stockfinder", "Stock Finder"): return "Stock Finder"
    if rung == "card": return "Card (last resort)"
    return rung.replace("_", " ")


class Crumbs:
    def __init__(self, job):
        self.job = Path(job); self.stage = None; self.stage_t = None; self.beat_t = {}; self.last_t = {}
        self.last_fail = {}; self.lines = []; self.beats = {}; self.offs = []; self.started = {}; self.done = set(); self.last_maker = ''; self.last_prompt = ''; self.made_by = {}; self.used = set(); self.day = None

    def phrase(self, kind, bid):
        if kind == "stockfinder":
            return (_json(self.job / "build" / "stockfinder.json").get("calls", {}).get(bid) or {}).get("prompt", "")
        reqs = _json(self.job / "build" / "stock_exchange.json").get("requests", {})
        rid = f"{self.job.name}_{'short_' if cut_of(bid) == 'short' else ''}{bid}"
        e = reqs.get(rid) or reqs.get(rid + "_kind") or {}
        return e.get("query", "")

    def beat(self, bid):
        k = f"{cut_of(bid)}:{bid}"
        return self.beats.setdefault(k, {"key": k, "cut": cut_of(bid), "beat": bid, "attempts": [], "phrases": {},
                                         "rung": "", "asset": "", "thumb": "", "secs": None, "done": "", "made": "", "provider": ""})

    def _asset(self, rel):
        for base in (self.job, self.job / "short"):
            p = base / rel
            if p.is_file(): return p
        return None

    def _thumb(self, b, src):
        out = self.job / "breadcrumbs_thumbs" / f"{b['cut']}_{b['beat']}.jpg"
        out.parent.mkdir(exist_ok=True)
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
            subprocess.run([_ffmpeg(), "-nostdin", "-y", "-loglevel", "error", "-ss", "1", "-i", str(src), "-frames:v", "1",
                            "-vf", "scale=320:-2", str(out)], capture_output=True, stdin=subprocess.DEVNULL, timeout=60, creationflags=flags)
            if not out.is_file():   # a clip shorter than 1 s
                subprocess.run([_ffmpeg(), "-nostdin", "-y", "-loglevel", "error", "-i", str(src), "-frames:v", "1", "-vf", "scale=320:-2",
                                str(out)], capture_output=True, stdin=subprocess.DEVNULL, timeout=60, creationflags=flags)
        except Exception:
            pass
        return out.relative_to(self.job).as_posix() if out.is_file() else ""

    def shot_prompt(self, bid, src=""):
        """The beat's written shot (conveyor pool) wrapped the way ImageBot's prompt_for / clip_prompt wrap it."""
        row = (_json(self.job / "build" / "conveyor" / "pool.json") or {}).get(bid) or {}
        shot = str(row.get("shot") or "").strip()
        if not shot: return ""
        vert = "_" not in bid and bid.startswith("b")
        if "ImageBot clip" in src:
            return f"Make one 6-second video clip, {'9:16 vertical' if vert else '16:9'}, cinematic and photorealistic: {shot[:700]} Slow, steady camera. No text, no captions, no logos, no watermark."
        if "ImageBot" in src:
            shape = "9:16 vertical (portrait)" if vert else "16:9 widescreen (landscape)"
            return f"Make one image, {shape}, cinematic and photorealistic: {shot[:900]} No text, no captions, no logos, no watermark."
        return shot

    def flow_prompt(self, bid):
        """The prompt Flow got for this beat (build/conveyor_flow or build/flow_batch_short batch files)."""
        d = self.job / "build" / ("flow_batch_short" if cut_of(bid) == "short" else "conveyor_flow")
        for f in sorted(d.glob("batch*.json")) if d.is_dir() else []:
            for x in _json(f).get("beats") or []:
                if x.get("id") == bid and x.get("prompt"): return str(x["prompt"])
        return ""

    def _dirs(self, bid):
        if cut_of(bid) == "short": return [self.job / "short" / "director" / bid]
        return [self.job / "build" / "conveyor" / "work" / bid]

    def _media_between(self, bid, t0, t1):
        """Files this attempt left: media in the beat's work folder written between its start and end (rejected ones too)."""
        found, qc = [], []
        for d in self._dirs(bid):
            if not d.is_dir(): continue
            for f in d.rglob("*"):
                if not f.is_file() or f.suffix.lower() not in MEDIA_EXT or str(f) in self.used: continue
                lt = time.localtime(f.stat().st_mtime); ft = lt.tm_hour * 3600 + lt.tm_min * 60 + lt.tm_sec
                if not (t0 - 5 <= ft <= t1 + 5): continue
                (qc if f.name.startswith("_gate_") else found).append(f)
        found.sort(key=lambda f: (f.suffix.lower() not in (".mp4", ".webm", ".mov"), f.stat().st_mtime))
        return found, qc

    def _thumb_of(self, f, name):
        out = self.job / "breadcrumbs_thumbs" / name
        out.parent.mkdir(exist_ok=True)
        if not out.is_file():
            try:
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
                seek = ["-ss", "1"] if f.suffix.lower() in (".mp4", ".webm", ".mov") else []
                for ss in (seek, []):
                    subprocess.run([_ffmpeg(), "-nostdin", "-y", "-loglevel", "error", *ss, "-i", str(f), "-frames:v", "1",
                                    "-vf", "scale=320:-2", str(out)], capture_output=True, stdin=subprocess.DEVNULL, timeout=60,
                                   creationflags=flags)
                    if out.is_file(): break
            except Exception:
                pass
        return out.relative_to(self.job).as_posix() if out.is_file() else ""

    def feed(self, raw):
        m = LINE.match(raw.rstrip("\n"))
        if not m: return []
        t = secs(*m.group(1, 2, 3)); hhmm = ":".join(m.group(1, 2, 3)); msg = m.group(4)
        out = []
        st = STAGE.match(msg.strip())
        if st:
            name = st.group(1)
            self.stage, self.stage_t = name, t; self.started.setdefault(name, t)   # done-ness comes from state.json

            self.beat_t, self.last_t = {}, {}   # a beat's clock counts within the stage that fills it
            out.append(f"{hhmm} ▶ STAGE {name} started")
            return self._emit(out)
        mp = MAKER_PROMPT.match(msg)
        if mp:
            self.last_maker = PROV_NAMES.get(mp.group(1), mp.group(1)); self.last_prompt = mp.group(2)[:1200]
        bm = re.match(r"^\s+" + BID + r": ", msg)
        if bm and not RUNG.match(msg):   # a beat's own work line (a STAGE render, a brief): its clock starts here
            self.beat_t.setdefault(bm.group(1), t); self.last_t.setdefault(bm.group(1), t)
        r = RUNG.match(msg)
        if r:
            bid, rung, what, why = r.groups()
            if any(n in why for n in NOISE): return []
            if what == "skipped" and rung not in ("stock", "stockfinder"): return []
            if what == "made with":   # the 'fired' line follows; keep what made it (its prompt) for that attempt
                self.beat(bid)["made"] = why[:1200]; self.made_by[bid] = why[:1200]; return []
            if what == "failed" and self.last_fail.get(bid) == (rung, "timed out"): return []   # already shown as timed out
            self.last_fail[bid] = (rung, what)
            start = self.last_t.get(bid, self.beat_t.setdefault(bid, t)); self.last_t[bid] = t
            own = re.match(r"^\((\d+)s\):?\s*(.*)$", why)   # explainer lines carry their own time: "failed (42s): why"
            took_s = int(own.group(1)) if own else t - start
            if own: why = own.group(2)
            ph = self.phrase(rung, bid) if rung in ("stock", "stockfinder") else ""
            ph = ph.strip('"')
            label = {"stock": "Koda stock" if re.search(r"Muse|Koda", why) else "own stock search", "stockfinder": "Stock Finder"}.get(rung, rung)
            verdict = {"fired": "PASS", "failed": "FAIL", "timed out": "FAIL (timed out)", "error": "FAIL (error)",
                       "skipped": "not used"}[what]
            b = self.beat(bid)
            if ph: b["phrases"][label] = ph
            made = self.made_by.pop(bid, "")
            src = provider(rung, made or why, self.last_maker)
            prompt = ph or re.sub(r"^\[[^\]]*\]\s*", "", made) or (self.last_prompt if rung in ("makers", "makers_late", "ai_image") else "")
            if not ph and (rung in ("flow", "flow_batch") or "from flow" in why or "Flow" in src):
                prompt = self.flow_prompt(bid) or prompt   # Flow's own prompt for this beat
            if not prompt and ("ImageBot" in src or "AI image" in src or "Animated still" in src or rung in ("imagebot", "imagebot_clip", "makers", "ai_image", "stage", "code", "blender")):
                prompt = self.shot_prompt(bid, src)   # the beat's written shot, as the maker got it
            if "unknown file" in src: prompt = "(no prompt - this file was not made by a maker)"
            # an attempt that made nothing (Koda not here, searches used up, 0 s): no file is its - never borrow a neighbour's
            made_nothing = verdict != "PASS" and (took_s <= 1 or rung in ("koda", "stockfinder") or "not here" in why)
            files, qc = ([], []) if made_nothing else self._media_between(bid, t - took_s, t)
            n = len(b["attempts"]); media = []
            for i, f in enumerate(files[:3]):
                self.used.add(str(f))
                media.append({"path": f.relative_to(self.job).as_posix(), "thumb": self._thumb_of(f, f"{b['cut']}_{bid}_a{n}_{i}.jpg")})
            for f in qc: self.used.add(str(f))
            b["attempts"].append({"t": hhmm, "rung": label, "provider": src, "prompt": prompt[:1200], "phrase": ph,
                                  "verdict": verdict, "secs": took_s, "why": why[:300], "media": media,
                                  "qc": [f.relative_to(self.job).as_posix() for f in qc[:3]]})
            if verdict == "PASS": b["provider"] = src
            out.append(f"{hhmm}   {bid} · {label}{' \"' + ph + '\"' if ph else ''} → {verdict} ({dur(took_s)})"
                       f"{' - ' + why[:140] if why else ''}")
            return self._emit(out)
        if msg.startswith("PROVENANCE"):
            pm = re.match(r"PROVENANCE \w+ (\S+): .*?rung=([a-z0-9_]+)(?:; assets=(\[[^\]]*\]))?", msg)
            if pm:
                bid, rung, assets = pm.groups()
                b = self.beat(bid); b["rung"] = rung; b["done"] = hhmm
                b["secs"] = sum(int(x.get("secs") or 0) for x in b["attempts"])   # time spent working, not queued / parked
                b["waited"] = max(0, t - self.beat_t.get(bid, t) - b["secs"])
                try: rels = json.loads(assets or "[]")
                except ValueError: rels = []
                src = next((p for p in (self._asset(r_) for r_ in rels) if p), None)
                if src:
                    b["asset"] = src.relative_to(self.job).as_posix(); b["thumb"] = self._thumb(b, src)
                out.append(f"{hhmm}   ■ {bid} done with {rung} in {dur(b['secs'])}")
                self.last_t[bid] = t
            return self._emit(out)
        if msg.strip().startswith("Narration "):
            return []
        if any(k in msg for k in KEEP):
            out.append(f"{hhmm}   {msg.strip()[:220]}")
        return self._emit(out)

    def check_done(self):
        """A stage is done when the job's state.json lists it (the two cuts run side by side: a new stage header does not
        end the previous one)."""
        st = _json(self.job / "state.json"); out = []
        now = time.localtime(); nt = now.tm_hour * 3600 + now.tm_min * 60 + now.tm_sec
        for name in st.get("done") or []:
            if name in self.done: continue
            self.done.add(name)
            t0 = self.started.get(name)
            out.append(f"{time.strftime('%H:%M:%S')}   ✓ {name} done" + (f" ({dur(nt - t0)} after it started)" if t0 is not None else ""))
        return self._emit(out)

    def _emit(self, out):
        self.lines += out; return out

    def snapshot(self):
        st = _json(self.job / "state.json")
        return {"job": self.job.name, "title": st.get("title", ""), "status": st.get("status"), "stage": st.get("stage"),
                "lines": self.lines, "beats": list(self.beats.values()), "updated": time.strftime("%H:%M:%S")}


_CACHE = {}   # job dir -> [Crumbs, log position, partial line]
_LOCK = threading.Lock()


def snapshot(job):
    """Feed the log lines written since the last call, then -> the page's JSON (lines, beats with attempts and thumbs)."""
    job = Path(job)
    with _LOCK:
        ent = _CACHE.get(str(job))
        if ent is None:
            ent = _CACHE[str(job)] = [Crumbs(job), 0, ""]
        c, pos, buf = ent
        try:
            with open(job / "log.txt", encoding="utf-8", errors="replace") as f:
                f.seek(pos); data = f.read(); pos = f.tell()
        except OSError:
            data = ""
        buf += data
        *lines, buf = buf.split("\n")
        for ln in lines: c.feed(ln)
        c.check_done()
        ent[1], ent[2] = pos, buf
        return c.snapshot()
