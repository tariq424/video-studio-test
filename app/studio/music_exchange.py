"""Music through Koda (owner 2026-12-11): "Music requests go through Koda, same conduit as stock videos. Your Playwright browser
gets denied by Gemini; Koda's helper pastes into Tariq's signed-in Gemini desktop app (proven route)."

At the end of planning the job picks its moods (music.moods_for) and pushes ONE batch to the exchange repo:
music_requests/<job>_<stamp>.json (music-request-batch/1) - a hook cue and a bed for each video the job makes. Koda writes
music_results/<request_id>.json (delivered / refused / error, duration, bytes, sha256, notes) and the audio at target_path
(never in Git). At mixing time music.mix takes the delivered track; one still in flight is waited for a short while, then the
library is used (a refusal or error too). Silence is never the answer: no result file = still in flight."""
import hashlib
import json
import time
from pathlib import Path

from . import stock_exchange as sx

LEDGER = "music_exchange.json"   # <job>/build/music_exchange.json
BATCH = "music-request-batch/1"
SECS = {"hook": 20, "bed": 90}


def on(cfg):
    return bool((cfg or {}).get("music_exchange", True)) and bool((cfg or {}).get("music_on", True))


def _lp(job): return Path(job) / "build" / LEDGER


def _read(job):
    try: return json.loads(_lp(job).read_text(encoding="utf-8"))
    except (OSError, ValueError): return {}


def _write(job, led):
    p = _lp(job); p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(led, indent=1, ensure_ascii=False), encoding="utf-8")


def prompt_for(kind, mood, palette, topic, secs, video="long"):
    """The exact Gemini prompt: style, mood, tempo, instruments, instrumental, what it underscores."""
    from .music import MOODS
    base = MOODS.get(mood, ("bed", "calm, unobtrusive instrumental underscore, loopable"))[1]
    what = "a short vertical news video (a YouTube Short, under 3 minutes)" if video == "short" else "a narrated news explainer"
    role = (f"the opening cue of {what}: it plays under the first lines and ends on a clean hit"
            if kind == "hook" else
            f"quiet background music under a narrator for the whole of {what}: steady, no sudden loud peaks, loops cleanly")
    return (f"Make an instrumental music track, no vocals, about {secs} seconds long. Style and mood: {base}, {palette}. "
            f"It is {role}. The video is about: {topic[:220]}.")


def job_of(path):
    """The job folder a video file lives in (<jobs>/<id>/...): the first parent that has state.json, else None."""
    for p in Path(path).resolve().parents:
        if (p / "state.json").is_file(): return p
    return None


def send(cfg, job, videos, log=print):
    """videos: {"long"/"short": text of that video (title + narration)}. Picks the moods, pushes ONE batch. -> file or None.
    Never raises."""
    try:
        if not on(cfg): return None
        job = Path(job)
        from . import music
        import random
        with sx._lock:
            led = _read(job)
            videos = {v: t for v, t in videos.items() if f"{v}_hook" not in (led.get("tracks") or {})}   # each video asked once
            reqs = []
            rng = random.Random(job.name)
            for vid, text in videos.items():
                if not text: continue
                hm, bm = music.moods_for(cfg, text, log)
                topic = " ".join(str(text).split(":")[0].split()) or " ".join(str(text).split()[:30])
                for kind, mood in (("hook", hm), ("bed", bm)):
                    rid = f"{job.name}_music_{vid}_{kind}"
                    pal = music.PALETTES[rng.randrange(len(music.PALETTES))]
                    e = {"request_id": rid, "prompt": prompt_for(kind, mood, pal, topic, SECS[kind], vid), "duration_sec": SECS[kind],
                         "target_path": str(job / "assets" / f"music_{vid}_{kind}.mp3")}
                    reqs.append(e)
                    led.setdefault("tracks", {})[f"{vid}_{kind}"] = {"request_id": rid, "mood": mood, "prompt": e["prompt"],
                                                                     "target_path": e["target_path"]}
            if not reqs:
                return None
            rp = sx.repo(cfg)
            if not (rp / ".git").exists():
                log(f"Music requests: the exchange repo is not at {rp}; the library is used")
                _write(job, led)
                return None
            stamp = time.strftime("%Y%m%d_%H%M%S"); bid = f"{job.name}_{stamp}"
            batch = {"schema": BATCH, "batch_id": bid, "job_id": job.name, "requests": reqs}
            _write(job, led)
        out = rp / "music_requests" / f"{bid}.json"; out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(batch, indent=1), encoding="utf-8")
        with sx._git_lock:
            sx._git(rp, "pull", "--rebase", "--autostash")
            sx._git(rp, "add", str(out.relative_to(rp)).replace("\\", "/"))
            sx._git(rp, "commit", "-m", f"music requests {job.name}: {len(reqs)} track(s)")
            p = sx._push_exchange(rp)
        with sx._lock:
            led = _read(job)
            led["sent"] = {"batch_id": bid, "batches": (led.get("sent") or {}).get("batches", []) + [bid], "at": time.time(),
                           "pushed": p.returncode == 0}
            _write(job, led)
        log(f"Music requests: {len(reqs)} track(s) asked of Koda in one batch ("
            + ", ".join(f"{k} {v['mood']}" for k, v in led["tracks"].items() if v["request_id"] in {e["request_id"] for e in reqs}) + ")"
            + ("" if p.returncode == 0 else " - committed, push failed; the next push carries it"))
        for e in reqs: log(f"  music {e['request_id'].split('_music_')[-1]}: made with: [Gemini via Koda] {e['prompt']}")
        return out
    except Exception as e:
        log(f"Music requests: batch not sent ({type(e).__name__}: {str(e)[:120]}); the library is used")
        return None


def _sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()


def ready(cfg, job, slot, log=print, wait=0.0):
    """slot "long_hook" / "short_bed"...: Koda's delivered track (Path), else None. `wait` s for one still in flight."""
    try:
        if not on(cfg): return None
        job = Path(job); t = (_read(job).get("tracks") or {}).get(slot)
        if not t: return None
        rp = sx.repo(cfg); rf = rp / "music_results" / f"{t['request_id']}.json"; end = time.time() + max(0.0, wait)
        while True:
            sx._pulled["t"] = 0; sx._pull(rp)
            if rf.is_file(): break
            if time.time() >= end:
                log(f"  music {slot}: Koda's track is still in flight; the library this time"); return None
            time.sleep(30)
        res = json.loads(rf.read_text(encoding="utf-8-sig"))
        if res.get("status") != "delivered":
            log(f"  music {slot}: Koda {res.get('status')} ({' '.join(str(res.get('notes') or '').split())[:200]}); the library")
            return None
        f = Path(t["target_path"])
        from . import media
        if not f.is_file() or (res.get("sha256") and _sha(f) != str(res["sha256"]).lower()) or (media.dur(f) or 0) < 3:
            log(f"  music {slot}: Koda's file is missing or does not match its result; the library"); return None
        log(f"  music {slot}: Koda's track ({media.dur(f):.0f}s, {t['mood']}) - made with: [Gemini via Koda] {t['prompt']}")
        return f, t["mood"], t["prompt"]
    except Exception as e:
        log(f"  music {slot}: Koda's result not read ({type(e).__name__}: {str(e)[:80]}); the library")
        return None
