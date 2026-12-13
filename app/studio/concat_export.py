"""Export to Concat (owner 2026-12-13): a finished video's timeline as a Concat project for editing by hand.

Optional and one-way: Remotion still makes the camera shots and FFmpeg the final splices; this only lays the SAME pieces out in
Concat (an open-source editor, https://github.com/jub0t/Concat) so the owner can swap, trim or move a shot visually and export.

    export(job_dir, kind="long" | "short") -> {"project": path, "shots": n, "captions": n, ...}

Concat runs headless over MCP (`concat.exe --mcp headless`, newline-delimited JSON-RPC on stdio; no editor window). The project
goes under the owner's home folder (Concat's headless agents may write only there) in ConcatProjects/<job>_<kind>[_n]; an
existing project is never overwritten. Lanes: the pictures (each shot at its timeline time, trimmed to its slot, muted), the
narration (voice.wav), the music bed (quiet), the captions (from the word timings). Concat links the job's own files instead of
copying them, so the project opens while the job folder stays where it is. Overlays drawn by Remotion (cards' text, icons,
lower thirds) are not in it - they are baked into the shots or the final render.
"""
import json, os, queue, subprocess, threading, time
from pathlib import Path

EXE = r"%LOCALAPPDATA%\Programs\Concat\concat.exe"
FPS = 30
GAP = 0.001


def snap(t, fps=FPS):
    """Seconds on the frame grid. Concat snaps clip edges to frames; a cut between frames (12.34 s at 30 fps) left one clip's
    end and the next one's start on different frames, and Concat moved the later clip to a lane of its own (35 of 99 shots)."""
    return round(round(float(t) * fps) / fps, 6)


class Concat:
    """A minimal MCP stdio client for one headless Concat process (with Concat() as c: c.call(tool, **args))."""

    def __init__(self, exe=None, mode="headless"):
        exe = os.path.expandvars(exe or EXE)
        if not Path(exe).is_file(): raise RuntimeError(f"Concat is not installed ({exe})")
        self.p = subprocess.Popen([exe, "--mcp", mode], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, encoding="utf-8", errors="replace", bufsize=1,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.q, self.n = queue.Queue(), 0
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=lambda: [None for _ in self.p.stderr], daemon=True).start()   # its log, drained
        self._req("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "video-studio", "version": "1"}})
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def __enter__(self): return self

    def __exit__(self, *a): self.close()

    def _read(self):
        for line in self.p.stdout:
            line = line.strip()
            if line:
                try: self.q.put(json.loads(line))
                except ValueError: pass

    def _send(self, m):
        self.p.stdin.write(json.dumps(m) + "\n"); self.p.stdin.flush()

    def _req(self, method, params=None, timeout=120):
        self.n += 1; i = self.n
        self._send({"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}})
        end = time.time() + timeout
        while True:
            m = self.q.get(timeout=max(1, end - time.time()))
            if m.get("id") == i:
                if "error" in m: raise RuntimeError(f"{method}: {m['error']}")
                return m.get("result")

    def call(self, tool, timeout=300, **args):
        r = self._req("tools/call", {"name": tool, "arguments": args}, timeout) or {}
        txt = "".join(c.get("text", "") for c in r.get("content", []) if c.get("type") == "text")
        if r.get("isError"): raise RuntimeError(f"Concat {tool}: {txt[:300]}")
        try: return json.loads(txt)
        except ValueError: return r.get("structuredContent") or {"text": txt}

    def close(self):
        try:
            self.p.stdin.close(); self.p.wait(timeout=10)
        except Exception:
            self.p.kill()


def timeline(job_dir, kind="long"):
    """-> (teaser.json, its public folder) for the finished explainer or Short."""
    pub = Path(job_dir) / ("short" if kind == "short" else "build") / "public"
    f = pub / "teaser.json"
    if not f.is_file(): raise RuntimeError(f"no finished {kind} timeline ({f})")
    return json.loads(f.read_text(encoding="utf-8")), pub


def shots(tl, pub):
    """[(file, start, end)] - every background shot at its place on the timeline (beat start + its offset, up to the next one)."""
    out = []
    for bt in tl.get("beats") or []:
        bgs = bt.get("bgs") or []; s0, d = float(bt.get("start", 0)), float(bt.get("dur", 0))
        for i, g in enumerate(bgs):
            if not g.get("src"): continue
            a = s0 + float(g.get("from") or 0)
            b = s0 + (float(bgs[i + 1].get("from") or 0) if i + 1 < len(bgs) else d)
            f = Path(g["src"]) if Path(g["src"]).is_absolute() else pub / g["src"]
            a, b = snap(a), snap(b)
            if b - a > 0.05 and f.is_file(): out.append((f, a, b))
    return out


def captions(tl, per=4):
    """Caption lines of ~`per` words from the word timings (seconds on the timeline), never past their beat."""
    out = []
    for bt in tl.get("beats") or []:
        s0, end = float(bt.get("start", 0)), float(bt.get("start", 0)) + float(bt.get("dur", 0))
        w = [x for x in bt.get("words") or [] if isinstance(x, (list, tuple)) and len(x) >= 3]
        for k in range(0, len(w), per):
            g = w[k:k + per]
            a, b = s0 + float(g[0][1]), min(end, s0 + float(g[-1][2]))
            a, b = snap(a), snap(b)
            if b > a: out.append({"start": a, "end": b, "text": " ".join(str(x[0]) for x in g)})
    for x, y in zip(out, out[1:]):   # Concat's caption lane: one line at a time
        if y["start"] < x["end"]: x["end"] = y["start"]
    return [c for c in out if c["end"] - c["start"] > 0.05]


def _music(job_dir, kind):
    for f in sorted((Path(job_dir) / "output").glob("*_music.json")):
        if (kind == "short") == f.name.endswith("_short_music.json"):
            try:
                bed = json.loads(f.read_text(encoding="utf-8")).get("bed")
                return Path(bed) if bed and Path(bed).is_file() else None
            except (OSError, ValueError): return None
    return None


def _free(root, name):
    p, n = root / name, 2
    while p.exists(): p = root / f"{name}_{n}"; n += 1
    return p


def export(job_dir, kind="long", cfg=None, log=print, root=None, client=Concat):
    """The finished `kind` video of this job as a new Concat project. -> a summary dict. Raises on failure."""
    cfg = cfg or {}; job_dir = Path(job_dir); t0 = time.time()
    tl, pub = timeline(job_dir, kind)
    sh = shots(tl, pub)
    if not sh: raise RuntimeError("the timeline has no shots on disk")
    total = float(tl.get("total") or sh[-1][2])
    voice = pub / str(tl.get("audio") or "voice.wav")
    root = Path(root or os.path.expandvars(cfg.get("concat_projects") or r"%USERPROFILE%\ConcatProjects")); root.mkdir(parents=True, exist_ok=True)
    proj = _free(root, f"{job_dir.name}_{kind}")
    w, h = (1080, 1920) if kind == "short" else (1920, 1080)
    caps = captions(tl)
    music = _music(job_dir, kind)
    with client(cfg.get("concat_exe")) as c:
        c.call("project_create", location=str(root), name=proj.name, video={"width": w, "height": h, "rateNum": 30, "rateDen": 1})
        lanes = {k: c.call("track_add", path=str(proj), bottom=k != "pictures")["createdId"] for k in ("pictures", "narration", "music")}
        media = {}

        def put(f, lane, a, b, **patch):
            f = Path(f)
            if f not in media:
                m = c.call("media_import", path=str(proj), file=str(f))
                media[f] = (m["createdId"], float(next((x.get("duration") or 0) for x in m["media"] if x["id"] == m["createdId"])))
            mid, L = media[f]
            cid = c.call("clip_add", path=str(proj), mediaId=mid, trackId=lanes[lane], start=a)["createdId"]
            if L and L > (b - a) + 0.5 / FPS:   # 1 ms short (under a frame): Concat rounds trimmed ends (58.9003), and an end past the
                c.call("clip_trim", path=str(proj), clipId=cid, edge="end", delta=-(L - (b - a)) - GAP)   # next start lifts that shot to a lane of its own
            if patch: c.call("clip_update", path=str(proj), clipId=cid, patch=patch)
            return cid
        shot_ids = {put(f, "pictures", a, b, muted=True) for f, a, b in sh}
        if voice.is_file(): put(voice, "narration", 0.0, total)
        if music: put(music, "music", 0.0, total, volume=float(cfg.get("concat_music_volume", 0.12)))
        if caps: c.call("captions_add", path=str(proj), captions=caps)
        back = c.call("timeline_read", path=str(proj))
        stray = [x for x in (back.get("timeline") or {}).get("clips") or []
                 if x.get("id") in shot_ids and x.get("track") != lanes["pictures"]]
        if stray:   # Concat lifted some shots onto lanes of their own while placing; put them back on the picture lane
            c.call("clips_move", path=str(proj), moves=[{"clipId": x["id"], "start": x["start"], "trackId": lanes["pictures"]} for x in stray])
            back = c.call("timeline_read", path=str(proj))
        c.call("project_save", path=str(proj))
        c.call("project_close", path=str(proj), save=False)
    clips = (back.get("timeline") or {}).get("clips") or []
    vids = [x for x in clips if x.get("id") in shot_ids]
    got = sorted((x["start"], x["end"]) for x in vids)
    off = max((max(abs(g[0] - s[1]), abs(g[1] - s[2])) for g, s in zip(got, sorted(sh, key=lambda x: x[1]))), default=0.0)
    extra = len({x.get("track") for x in vids} - {lanes["pictures"]})
    res = {"project": str(proj), "kind": kind, "shots": len(sh), "captions": len(caps), "narration": voice.is_file(),
           "music": str(music) if music else None, "seconds": round(total, 2), "timing_off": round(off, 3),
           "placed": len(got) == len(sh) and not extra, "extra_lanes": extra, "took": round(time.time() - t0, 1)}
    proj.mkdir(parents=True, exist_ok=True)
    (proj / "video_studio_export.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    log(f"Concat: {kind} exported to {proj} - {len(sh)} shots, {len(caps)} captions, narration"
        + (", music" if music else "") + f"; timing checked (worst {off * 1000:.0f} ms"
        + (f", {extra} shot(s) on extra lanes" if extra else ", one picture lane") + f") in {res['took']:.0f} s")
    return res
