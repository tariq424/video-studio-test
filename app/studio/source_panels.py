"""Source panels: the source channel's own burned-in graphics (fact boxes, charts) inside a source clip we show.

Gemini judge 2026-12-06, AI reckoning Short 1:50 / 2:48: once source excerpts were re-cut to fill whole beats (held-clip), they
carried The Diary Of A CEO's own graphics from those stretches - "THE FALL OF AI-RELATED SHARES" under our line about credit
spreads climbing, a 1900 farm-workforce fact box under our line about security and resilience. Its words fit what the guest was
saying then, not what our narration says over it.

check(...) reads the clip every few seconds with the local vision model (cached per clip and second). A graphic that shares no
number and no real word with our narration around it is a mismatch; the clip is cut again from the local source with that
stretch left out (jump cut on the same speaker), never running into another beat's moment, and the new stretch is read too.
Backup: the clip is left as it is and the mismatch is logged.

Speed-up (owner 2026-12-07; the India job spent ~1 h here: a "KAY RATED" channel badge on nearly every frame read as a
graphic, so almost every stretch was a mismatch and the walk read on through the whole lead-up, 6 times):
  branding  a text the reads find again and again (BRAND_MIN reads of this source) is the channel's own badge, not a
            graphic about the moment: it never counts as a mismatch;
  caps      one clip's walk reads at most `need` + max(6 s, need) of source, best_plan retries twice, and a clip stops
            after MAX_READS reads (clip kept as it is, logged);
  progress  each checked clip logs its reads and seconds."""
import hashlib, json, re, time
from pathlib import Path

STEP = 3.0      # seconds between reads
BRAND_MIN = 4   # a text read this many times in one source is its branding / watermark
MAX_READS = 14  # reads per clip before the check gives up (clip kept)
RETRIES = 2     # earlier starts best_plan tries
NEAR = 5.0      # a graphic may echo narration this far before or after it
PROMPT = ('Look at this video frame. Is there a text graphic added by the video\'s editors on top of the footage (a chart, a fact '
          'box, a statistic panel, a headline card)? Ignore subtitles/captions of spoken words, channel watermarks, logos and '
          'small credits. Answer JSON only: {"graphic": true|false, "text": "<its title and main words, up to 25 words>"}')
STOP = set("that this with from have were what when they them their there about into over under than then also just only "
           "more most some very much many such been being will would could should which while where your ours here".split())


def tokens(text):
    """-> (numbers, word stems) of a text; spelled numbers count as digits."""
    from .atlas_beats import spelled_as_digits
    t = spelled_as_digits(str(text or "")).lower()
    nums = {n.replace(",", "").rstrip("0").rstrip(".") or "0" for n in re.findall(r"\d+(?:[.,]\d+)?", t)}
    words = {w[:5] for w in re.findall(r"[a-z][a-z\-']{3,}", t) if w not in STOP}
    return nums, words


def matches(panel, narration):
    """True when the graphic says something the narration near it says: a shared number, or two shared words (one for a
    short graphic)."""
    pn, pw = tokens(panel); nn, nw = tokens(narration)
    if pn & nn: return True
    return len(pw & nw) >= (1 if len(pw) <= 4 else 2)


def said_near(words, t0, t1):
    """The beat's words spoken between t0 and t1 (beat seconds), widened by NEAR on both sides."""
    return " ".join(w[0] for w in words if w[2] >= t0 - NEAR and w[1] <= t1 + NEAR)


class Reader:
    """Vision reads of source-video seconds, cached in <job>/qc/source_panels.json (key: source second, 0.1 s)."""
    def __init__(self, job, cfg, local):
        self.f = Path(job) / "qc" / "source_panels.json"; self.cfg, self.local = cfg, Path(local)
        try: self.cache = json.loads(self.f.read_text(encoding="utf-8"))
        except Exception: self.cache = {}
        self.dirty = False; self.reads = 0; self.capped = False

    @staticmethod
    def _key(text):
        return " ".join(sorted(tokens(text)[1]))[:80]

    def branding(self, text):
        """True when this text is the source's own badge / watermark (read BRAND_MIN times or more in this source)."""
        k = self._key(text)
        return bool(k) and sum(1 for v in self.cache.values() if v and self._key(v) == k) >= BRAND_MIN

    def at(self, s):
        """-> the graphic's text at source second s, or '' (none)."""
        k = f"{s:.1f}"
        if k not in self.cache:
            if self.reads >= MAX_READS: raise TimeoutError(f"{MAX_READS} reads")
            self.reads += 1
            from . import media, footage
            from .llm import parse_json
            img = self.f.parent / f"_panel_{k}.jpg"; self.f.parent.mkdir(parents=True, exist_ok=True)
            try:
                media.ff("-ss", s, "-i", self.local, "-frames:v", 1, "-q:v", 3, img, timeout=60)
                j = parse_json(footage._vision(dict(self.cfg, vet_provider="local"), img, PROMPT))
                self.cache[k] = str(j.get("text") or "").strip() if j.get("graphic") else ""
            finally:
                img.unlink(missing_ok=True)
            self.dirty = True
        return self.cache[k]

    def save(self):
        if self.dirty: self.f.write_text(json.dumps(self.cache, indent=0), encoding="utf-8"); self.dirty = False


def clip_origin(job, src):
    """-> (local source path, source second the staged clip starts at, other beats' source moments) or None.
    Staged names: <hash>.mp4, <hash>_x<len*10>[b<back*10>].mp4 (source_visuals.extend_excerpt)."""
    from . import source_visuals
    m = re.match(r"([0-9a-f]{16})(?:_x\d+(?:b(\d+))?)?$", Path(src).stem)
    if not m: return None
    for d in ("short", "build"):
        ledger = Path(job) / d / "source_excerpts" / "usage.json"
        if not ledger.is_file(): continue
        from .source_visuals import read_ledger
        led = read_ledger(ledger)
        e = next((x for x in led.values() if x.get("asset") == m[1] + ".mp4" and x.get("kind") == "clip"), None)
        if not e: continue
        local = Path(job) / "src" / "source_video.mp4"
        if not local.is_file(): local = source_visuals.full_path(job)
        if not local.is_file(): local = Path(job) / "src" / "source.mp4"
        if not local.is_file(): return None
        others = [(float(x.get("start") or 0), float(x.get("start") or 0) + float(x.get("duration") or 6.0))
                  for x in led.values() if x is not e and x.get("kind") == "clip"]
        return local, float(e["start"]) - int(m[2] or 0) / 10.0, others
    return None


def plan(reader, s0, need, words, offset, others, total):
    """Walk the source from s0, keeping stretches whose graphics (if any) match the narration they land under, until `need`
    seconds are kept. offset: the beat second the clip starts at. -> (pieces [(a, b)], dropped [(a, b, text)])."""
    pieces, dropped, kept, s = [], [], 0.0, s0
    stop = min([a for a, _ in others if a > s0 + 0.5] + [total, s0 + need + max(6.0, need)]) - 0.1
    cur = None
    def bad(t, near):
        return bool(t) and not getattr(reader, "branding", lambda _t: False)(t) and not matches(t, near)
    while kept < need and s < stop:
        n = min(STEP, stop - s)   # whole steps: a dropped stretch never shrinks the reads that follow it
        # 2026-12-09 (job 20261209_164758 s4): at the read cap the whole walk used to be thrown away ("not read") and the clip
        # kept unchecked. The walk now stops where it is and the stretches already read decide (check() keeps the clip
        # only when they are not enough)
        try:
            text = reader.at(s + n / 2)
            at = offset + kept   # where this stretch lands in the beat
            near = said_near(words, at, at + n)
            # a graphic still animating in reads as anything (2026-12-06: a blurred "CREDIT SPREAD" panel read as "global
            # temperatures"): a mismatch counts only when a second read, a second later, doesn't match either
            mismatch = bad(text, near) and bad(reader.at(min(s + n, stop) - 0.2) or "", near)
        except TimeoutError:
            reader.capped = True
            break
        if mismatch:
            dropped.append((round(s, 2), round(s + n, 2), text)); cur = None
        else:
            take = min(n, need - kept)
            if cur is None: cur = [s, s]; pieces.append(cur)
            cur[1] = s + take; kept += take
        s += n
    return [(round(a, 2), round(b, 2)) for a, b in pieces], dropped


def best_plan(reader, s0, need, words, offset, others, total):
    """plan(), and when the next beat's moment blocks it ahead, start earlier in the lead-up (never into an earlier beat's
    moment). -> (pieces, dropped)."""
    pieces, dropped = plan(reader, s0, need, words, offset, others, total)
    floor = max([e_ for a, e_ in others if a < s0 and e_ <= s0 + 0.5] + [0.0]) + 0.1
    start = s0
    for _ in range(RETRIES):
        short = need - sum(e_ - a for a, e_ in pieces)
        if not dropped or short < 0.5 or start <= floor or getattr(reader, "capped", False): break
        start = max(floor, start - short - STEP)
        p2, d2 = plan(reader, start, need, words, offset, others, total)
        if getattr(reader, "capped", False) and sum(e_ - a for a, e_ in p2) < sum(e_ - a for a, e_ in pieces):
            break   # the cap cut this retry short: the earlier, complete walk stands
        pieces, dropped = p2, d2
    return pieces, dropped


def check(b, bg, slot, pub, job, cfg, log, done, tail=1.15):
    """One source clip of a beat (bg) -> re-cut without mismatched source graphics. -> True when the clip was replaced."""
    if not cfg.get("source_panel_check_on", True) or bg.get("user") or bg.get("seq") or bg.get("loop"): return False
    o = clip_origin(job, bg["src"])
    if not o: return False   # not a staged source excerpt (or already re-cut by this check: _np names)
    local, cs, others = o
    from . import source_visuals, media
    total = source_visuals._quick_dur(local) or 0
    s0 = cs + float(bg.get("start") or 0); need = slot + tail
    words = b.get("words") or []; offset = float(bg.get("from") or 0)
    # 2026-12-09 (planning stage): the clip's verdict is kept per clip, so the timeline walk at assembly decides exactly what
    # the planning stage decided (the read cap counts only NEW reads, so a second pass used to read further and re-cut)
    vf = Path(job) / "qc" / "source_panel_verdicts.json"
    try: verdicts = json.loads(vf.read_text(encoding="utf-8"))
    except Exception: verdicts = {}
    vkey = f"{Path(bg['src']).name}@{s0:.1f}+{need:.1f}"
    def remember(v):
        verdicts[vkey] = v; vf.parent.mkdir(parents=True, exist_ok=True)
        vf.write_text(json.dumps(verdicts, indent=0), encoding="utf-8")
    if vkey in verdicts:
        v = verdicts[vkey]
        if not v: return False
        pieces, dropped = [tuple(x) for x in v["pieces"]], [tuple(x) for x in v["dropped"]]
    else:
        t0 = time.time(); reader = Reader(job, cfg, local)
        try:
            pieces, dropped = best_plan(reader, s0, need, words, offset, others, total)
        except Exception as e:
            log(f"  source panels {b.get('id')}: not read ({type(e).__name__}: {str(e)[:100]}); clip kept as it is")
            remember(None); return False
        finally:
            reader.save()
            if reader.reads: log(f"  source panels {b.get('id')}: {reader.reads} read(s) in {time.time() - t0:.0f}s"
                                 + (f" (read cap {MAX_READS} reached: decided on what was read)" if getattr(reader, "capped", False) else ""))
        if not dropped or sum(e_ - a for a, e_ in pieces) < need - 0.5:
            if dropped:
                for a, e_, t in dropped:
                    log(f"  source panels {b.get('id')}: {a:.0f}-{e_:.0f}s shows \"{t[:60]}\" (not in our narration); no clean "
                        "stretch left before the next beat's moment, clip kept")
            remember(None); return False
        remember({"pieces": [list(x) for x in pieces], "dropped": [list(x) for x in dropped]})
    if not dropped: return False
    if sum(e_ - a for a, e_ in pieces) < need - 0.5:
        for a, e_, t in dropped:
            log(f"  source panels {b.get('id')}: {a:.0f}-{e_:.0f}s shows \"{t[:60]}\" (not in our narration); no clean stretch "
                "left before the next beat's moment, clip kept")
        return False
    key = hashlib.sha1(json.dumps(pieces).encode()).hexdigest()[:8]
    dest = (pub / bg["src"]).with_name(f"{Path(bg['src']).stem[:16]}_np{key}.mp4")
    if not dest.exists():
        parts = []
        for i, (a, e_) in enumerate(pieces):
            p = dest.with_name(f"{dest.stem}_{i}.mp4"); source_visuals._cut_to(local, a, e_ - a, p); parts.append(p)
        lst = dest.with_suffix(".txt"); lst.write_text("".join(f"file '{p.as_posix()}'\n" for p in parts), encoding="utf-8")
        try: media.ff("-f", "concat", "-safe", 0, "-i", lst, "-c", "copy", dest, timeout=120)
        finally:
            lst.unlink(missing_ok=True)
            for p in parts: p.unlink(missing_ok=True)
    bg["src"] = str(dest.relative_to(pub)).replace("\\", "/"); bg["start"] = 0
    bg.pop("freezeAt", None)
    for a, e_, t in dropped:
        done.append((b.get("id"), "source-panel", f"source {a:.0f}-{e_:.0f}s left out: its own graphic \"{t[:50]}\" is not what "
                                                  "our narration says there"))
    return True
