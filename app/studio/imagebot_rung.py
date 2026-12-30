"""ImageBot rung (owner 2026-12-15): a still from the "ImageBot" bot in the Grok Bot desktop app, right after the grok rung.

ImageBot makes a picture with Grok Imagine and attaches it to its reply; Video Studio's own Node client saves it and
returns its path. The client lives in THIS repo (app/studio/imagebot_js; owner 2026-12-15: each codebase has its own
ImageBot, nothing shared with the grok-bridge or Video Factory):

    node app/studio/imagebot_js/imagebot_request.mjs --prompt-file <txt> --wait <s> [--file <seed picture>]
      -> one JSON line {ok, path, reply, reason?, seconds}

The CLI never restarts Grok Bot (it answers "not reachable" when the debug port 9333 is closed) and takes a lock file, so
Video Studio and Video Factory never drive the one app window at the same time; here a process lock serializes our calls too.

Beats never wait: a hard timeout (imagebot_timeout, 180 s). A timeout, no path, a missing/old file or a failed fit returns
nothing and the ladder climbs, logged like any other rung. The client pulls the picture out of the chat into
F:\\ImageBot\\studio\\<run-id>\\ (G:\\ImageBot\\studio without F:), so no "Allow once" click is needed; its JSON "sent"
(the exact text ImageBot got) is logged. Tests never run the real CLI (PYTEST_CURRENT_TEST).

The prompt: the beat's written shot (grok_rung.shot), the video's shape (16:9 / 9:16), and the beat's Asset Bible picture
attached as the look to keep (the grok rung's seed; never a character seed). A beat about a named real person asks for the
setting and objects, never a face standing in for them. Fit like the grok rung: Real-ESRGAN, else Lanczos, over a blurred
fill, never stretched (grok_rung._finish).

Settings: imagebot_enabled (true), imagebot_max (12 pictures per video), imagebot_timeout (180), imagebot_node,
imagebot_dir (F:\\ImageBot).
"""
import json
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import imagebot_hook

CLIENT = Path(__file__).resolve().parent / "imagebot_js"   # Video Studio's own ImageBot client
NODE = r"C:\Program Files\nodejs\node.exe"
OUT_DIR = r"F:\ImageBot"
FALLBACK_DIR = r"G:\ImageBot"   # the client's folder when F: is missing
LAST_REPLY = {}   # thread name -> ImageBot's reply text of the last request (the clip pass reads its flaw notes)
_LOCK = threading.Lock()   # one request at a time: the bridge drives a single app window (never waited on)
FIT = "imagebot_fit.jpg"


PORT = 9333
_ALIVE = {"t": 0.0, "up": None}   # last probe of Grok Bot's debug port (shared by the stills and the clip pass)


def alive(cfg=None, log=None, now=None):
    """Is Grok Bot answering on its debug port? Probed once, then again every imagebot_probe_s (120 s), so a run marks
    ImageBot offline at once and picks it up again when the app is relaunched. -> (up, why).
    2026-12-26 (owner: "ImageBot has not received a request all week"): Grok Bot restarted itself after an update WITHOUT
    --remote-debugging-port=9333; every job since tried it 4 times, failed on the closed port and switched it off."""
    import os, urllib.request
    cfg = cfg or {}
    if not cfg.get("imagebot_port_on", False):   # owner 12-29: the webhook is the only route; 9333 is never probed
        return False, "the debug-port route is retired (imagebot_port_on); ImageBot works over the webhook only"
    if os.environ.get("PYTEST_CURRENT_TEST") and not cfg.get("imagebot_probe_in_tests"):
        return True, ""   # the rung's own tests stub request(); only the probe tests reach a port
    now = time.time() if now is None else now
    port = int(os.environ.get("GROK_CDP_PORT") or cfg.get("imagebot_port") or PORT)
    if _ALIVE["up"] is None or now - _ALIVE["t"] >= float(cfg.get("imagebot_probe_s", 120)):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=2) as r:
                up = r.status == 200
        except Exception:
            up = False
        if log and up != _ALIVE["up"]:
            log(f"  ImageBot: {'online' if up else 'OFFLINE'} - Grok Bot {'answers' if up else 'does not answer'} on its debug "
                f"port {port}" + ("" if up else "; ImageBot is skipped until it does (relaunch Grok Bot with "
                                               f"--remote-debugging-port={port}, e.g. from its shortcut)"))
        _ALIVE.update(t=now, up=up)
    return _ALIVE["up"], ("" if _ALIVE["up"] else f"ImageBot offline: Grok Bot is not answering on its debug port {port}")


# ---- the webhook (owner 2026-12-26, the only route since 12-29) -----------------------------------------------------------
# Grok Bot 1.15 will not start with its debug port, so the CLI route above is retired (imagebot_port_on false: no probe of
# 9333, no Node client). Every request goes through imagebot_hook (the one door: POST, landed files, seeds, counts). Each
# output asks twice at most - its stills as soon as the shots are written, its clips after the planning-stage stock search -
# and nothing ever waits: a beat uses a file only if it has already landed.
KEY_FILE, URL_FILE = imagebot_hook.KEY_FILE, imagebot_hook.URL_FILE


def webhook(cfg):
    """-> (url, key) when the webhook is set up on this PC, else (None, why)."""
    return imagebot_hook.transport(cfg)


def batch_dir(cfg, job):
    return imagebot_hook.folder(cfg, job)


def batch_picture(cfg, job, bid):
    """The beat's picture from this job's webhook batch, if it has landed (never waited for). -> path or None."""
    return imagebot_hook.landed(cfg, job, str(bid))


def batch_clip(cfg, job, bid):
    """The beat's 6 s clip from this job's webhook batch, if it has landed whole. -> path or None."""
    return imagebot_hook.landed(cfg, job, f"{bid}_clip", (".mp4",))


def _safe(text):
    try:
        from . import people as _p; return _p.policy_safe(text)
    except Exception:
        return text


def send_batch(cfg, job, items, log, post=None, phase="stills", output="long", vertical=False):
    """items [{"id", "shot", "people"?, "clip"?, "seed"?}] -> ONE webhook call for this output's stills (one per beat) or clips
    (items with clip=True: needs motion, no stock / archive / source, no named person; capped per job). The output's real shape
    goes in the field and the prompt. Never raises, never waits. -> number asked for."""
    cfg = cfg or {}
    if not cfg.get("imagebot_enabled", True): return 0
    if not items:
        log(f"ImageBot webhook: no {output} beats to ask {phase} for"); return 0
    aspect = "9:16" if vertical else "16:9"
    todo = []
    for it in items:
        if usable(it.get("shot")): continue
        bid = str(it["id"])
        if phase == "clips":
            if not it.get("clip") or it.get("people"): continue
            row = {"prompt": _safe(clip_prompt(it["shot"], vertical)), "filename": f"{bid}_clip", "type": "video",
                   "duration": 6, "aspect_ratio": aspect}
            if cfg.get("imagebot_seed_on", False) and it.get("seed"):
                rel = imagebot_hook.place_seed(cfg, job, bid, it["seed"])   # the seed becomes the clip's first frame
                if rel: row["seed"] = rel
        else:
            row = {"prompt": _safe(prompt_for(it["shot"], vertical, it.get("people") or ())), "filename": bid,
                   "aspect_ratio": aspect}
        todo.append(row)
    return imagebot_hook.send(cfg, job, output, phase, todo, log, post=post)


def batch_status(cfg, job, log=None, now=None):
    """-> (landed, asked) for this job's webhook requests."""
    c = imagebot_hook.counts(cfg, job)
    return c["stills"]["landed"] + c["clips"]["landed"], c["stills"]["requested"] + c["clips"]["requested"]


def made(job):
    """ImageBot pictures this job already has (explainer, Short and edits together: one allowance per video)."""
    return len([p for sub in ("build", "short", "edit") for p in (Path(job) / sub).rglob(FIT) if p.stat().st_size > 5000])


def prompt_for(shot, vertical, people=(), seeded=False):
    """The text sent to ImageBot."""
    shape = "9:16 vertical (portrait)" if vertical else "16:9 widescreen (landscape)"
    # the description goes in as written (line breaks, quotes and dashes kept); only the ends are trimmed
    p = f"Make one image, {shape}, cinematic and photorealistic: {str(shot).strip()[:900]}"
    if seeded:
        p += " Keep the subject, place and look of the attached reference picture; a new angle of the same scene."
    if people:
        p += (" It is about a real, named person: show the place, the objects or the event, never a face standing in"
              " for that person.")
    return p + " No text, no captions, no logos, no watermark."


# 2026-12-15: ImageBot got "...cinematic and photorealistic: a beat." - a placeholder, not a shot - and refused. A rung
# with nothing real to draw climbs instead of asking.
PLACEHOLDER = re.compile(r"^\W*(a |the |this |one )?(beat|scene|shot|slot|span|section|picture|image|visual|placeholder|test|x)\W*$", re.I)
MIN_WORDS = 4


def usable(shot):
    """-> why the description can't be sent, or "" when it is a real shot."""
    t = str(shot or "").strip()
    if not t: return "the beat has no visual description"
    if PLACEHOLDER.match(t): return f'the description is a placeholder ("{t[:40]}")'
    if len(re.findall(r"[A-Za-z]{2,}", t)) < MIN_WORDS: return f'the description is too short to draw ("{t[:60]}")'
    return ""


def _named_people(cfg, sec, shot, job=None, bid=None):
    """The beat's own people first (its section / the media plan's "person"); the name pattern only as a fallback, and only a
    real name (Grok 12-16: "American Pacific" made a kestrel shot "about a real, named person")."""
    ppl = list((sec or {}).get("people") or [])
    if not ppl and job and bid:
        try:
            from . import media_plan
            for kind in ("long", "short"):
                p = ((media_plan.use(job, kind, bid) or {}).get("person") or "").strip()
                if p: ppl = [p]; break
        except Exception:
            pass
    if not ppl:
        try:
            from . import people
            if people.names_person(shot): ppl = ["named person"]
        except Exception:
            pass
    return ppl


def request(cfg, prompt, work, log, seed=None, video=False, limit=None, stop=None):
    """Send one prompt through the CLI. -> (path or None, why). Never raises. video: ask for a clip (--video)."""
    import os
    if os.environ.get("PYTEST_CURRENT_TEST") and not cfg.get("imagebot_allow_in_tests"):
        # 2026-12-15: ladder tests walked into the real CLI and sent "a beat" to ImageBot. Tests never reach Grok Bot.
        return None, "ImageBot is never called from tests"
    cli, node = CLIENT / "imagebot_request.mjs", str(cfg.get("imagebot_node") or NODE)
    if not cli.is_file():
        return None, f"ImageBot CLI not found ({cli})"
    if not Path(node).is_file():
        return None, f"Node not found ({node})"
    limit = int(limit or cfg.get("imagebot_timeout", 180))
    work = Path(work); work.mkdir(parents=True, exist_ok=True)
    pf = work / "imagebot_prompt.txt"
    with open(pf, "w", encoding="utf-8", newline="") as f:   # newline="": a "\n" must not become "\r\n" on Windows
        f.write(prompt)
    cmd = [node, str(cli), "--prompt-file", str(pf), "--wait", str(max(20, limit - 10))]
    if seed: cmd += ["--file", str(seed)]
    if video: cmd += ["--video"]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    t0 = time.time()
    # never parallel, and a beat never queues behind another beat's request: busy -> the next rung at once
    if not _LOCK.acquire(blocking=False):
        return None, "ImageBot is busy with another beat"
    try:
        if stop is None:
            r = subprocess.run(cmd, cwd=str(CLIENT), capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=limit + 15, env=_env(), creationflags=flags)
        else:   # the background clip pass: the job may end first - drop the clip and free ImageBot (our own node process)
            r = _run_stoppable(cmd, limit + 15, stop, flags)
            if r is None: return None, "stopped: the job moved on"
    except subprocess.TimeoutExpired:
        return None, f"no answer within {limit} s"
    except Exception as e:
        return None, f"could not run the CLI ({type(e).__name__}: {str(e)[:120]})"
    finally:
        _LOCK.release()
    line = next((l for l in reversed((r.stdout or "").splitlines()) if l.strip().startswith("{")), "")
    try:
        res = json.loads(line)
    except ValueError:
        return None, "the CLI gave no answer (" + ((r.stderr or r.stdout or "").strip().splitlines() or ["?"])[-1][:160] + ")"
    LAST_REPLY[threading.current_thread().name] = str(res.get("reply") or "")
    if not res.get("ok"):
        return None, str(res.get("reason") or "failed")[:240]
    if res.get("sent") and res["sent"] != prompt:
        log(f"    imagebot: ImageBot was sent: {res['sent']!r}")   # the CLI adds its own attach-the-image line
    p = Path(str(res.get("path") or ""))
    # F:\ImageBot\studio\<run-id>\image-<row>-<n>.<ext>, or G:\ImageBot\studio when F: is missing
    roots = [str(cfg.get("imagebot_dir") or OUT_DIR), *([] if cfg.get("imagebot_dir") else [FALLBACK_DIR])]
    if not any(re.match(re.escape(r.rstrip("\\/").lower()) + r"[\\/]", str(p).lower()) for r in roots):
        return None, f"the reply names a file outside {' / '.join(roots)}: {p}"
    if not p.is_file() or p.stat().st_size < (20000 if video else 2000):
        return None, f"the named file is missing: {p}"
    if p.stat().st_mtime < t0 - 5:
        return None, f"the named file is older than this request: {p.name}"
    if video and p.suffix.lower() not in (".mp4", ".mov", ".webm"):
        return None, f"the reply is not a clip: {p.name}"
    return p, f"ImageBot {'clip' if video else 'picture'} in {time.time() - t0:.0f}s"


def _run_stoppable(cmd, limit, stop, flags, poll=2.0):
    """subprocess.run that ends our own CLI process when stop() turns true. -> CompletedProcess, or None when stopped."""
    p = subprocess.Popen(cmd, cwd=str(CLIENT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                         errors="replace", env=_env(), creationflags=flags)
    t0 = time.time()
    while True:
        try:
            out, err = p.communicate(timeout=poll)
            return subprocess.CompletedProcess(cmd, p.returncode, out, err)
        except subprocess.TimeoutExpired:
            if stop() or time.time() - t0 > limit:
                p.kill(); p.communicate()   # the CLI's own lock goes with it (dead holder = stale)
                if time.time() - t0 > limit: raise subprocess.TimeoutExpired(cmd, limit)
                return None


def _env():
    import os
    return dict(os.environ, GROK_HIDDEN="0")


def make(cfg, job, bid, shot, work, log, W=1920, H=1080, seed=None, sec=None):
    """-> (still on the W x H frame, why) or (None, why): the next rung."""
    if not cfg.get("imagebot_enabled", True):
        return None, "the ImageBot rung is off (imagebot_enabled)"
    work = Path(work); work.mkdir(parents=True, exist_ok=True)
    fit = work / FIT
    if fit.is_file() and fit.stat().st_size > 5000:
        return fit, "ImageBot picture (made earlier for this beat)"
    from . import limits
    cap = limits.cap(cfg, "imagebot_max")   # owner 2026-12-16: no count caps (None); per-try timeouts stay
    if cap is not None and made(job) >= cap:
        return None, f"{cap} ImageBot pictures already in this video (imagebot_max)"
    bad = usable(shot)
    if bad:
        log(f"  {bid}: imagebot: skipped ({bad}); next rung")
        return None, bad
    got = batch_picture(cfg, job, bid)   # this job's webhook batch - here already, or not at all (never asked for mid-walk)
    if got:
        raw, why = got, "ImageBot picture (webhook batch)"
    else:
        up, why_off = alive(cfg, log)
        if not up:
            # never waited for; the next rung (the retired port route, when switched back on, says why it is down)
            return None, (why_off if cfg.get("imagebot_port_on") else "ImageBot batch picture is not here yet")
        raw = None
    if not raw:
        raw, why = _cli_still(cfg, job, bid, shot, work, log, H, W, seed, sec)
        if not raw:
            return None, why
    local = work / ("imagebot_raw" + raw.suffix.lower())
    try:
        local.write_bytes(raw.read_bytes())
    except OSError as e:
        return None, f"could not copy {raw.name} ({e})"
    from . import grok_rung
    if not grok_rung._finish(cfg, local, fit, work, log, W, H, job):
        return None, "ImageBot picture could not be fitted to the frame"
    if got: imagebot_hook.note_used(job, "stills", str(bid))
    log(f"  {bid}: {why}" + f" ({made(job)}{'' if cap is None else f' of {cap}'} this video)")
    return fit, "ImageBot picture" + (" (seeded)" if "(seeded)" in why else "")


def _cli_still(cfg, job, bid, shot, work, log, H, W, seed, sec):
    """The old route: the Node CLI over Grok Bot's debug port. -> (raw path, why) or (None, why)."""
    seed = Path(seed) if seed and Path(seed).is_file() else None
    from . import people
    text = people.policy_safe(prompt_for(shot, H > W, _named_people(cfg, sec, shot, job, bid), seeded=bool(seed)))
    try:
        from .made_with import note as _made; _made("imagebot" + (" + seed picture" if seed else ""), text)
    except Exception:
        pass
    log(f"  {bid}: imagebot prompt: {text!r}" + (f" + seed {seed.name}" if seed else ""))   # the exact text sent
    raw, why = request(cfg, text, work, log, seed=seed)
    if not raw:
        log(f"  {bid}: imagebot: {why}; next rung")
        return None, why
    return raw, why + (" (seeded)" if seed else "")


# ---- clips (owner 2026-12-15) --------------------------------------------------------------------------------------------
# ImageBot can also make a short MP4 with Grok Imagine (seed picture = first frame). A clip takes minutes, so it is NEVER made
# inside a beat's rung: a background pass asks for a few clips while the conveyor walks, and a beat whose clip is already on
# disk when its turn comes uses it (conveyor._r_makers); otherwise the beat walks on as before. Owner: never ask for a
# resolution (use as little as possible) - whatever Grok sends is upscaled / put over a blurred fill here. Grok may rate-limit
# or downgrade at any time, so the first refusal, limit or timeout ends the pass for this video: no retries.
# Settings: imagebot_video_on (false until the real test), imagebot_clips_max (3 per video), imagebot_clip_timeout (600 s),
# imagebot_clip_budget_min (30: the whole pass).
CLIP_DIR = ("build", "conveyor", "imagebot_clips")
FLAWED = re.compile(r"\bflaws?\b|\bmorph\w*|\bfrozen\b|\bglitch\w*|\bdistort\w*|\bwarp\w*|came out worse|\bartifacts?\b", re.I)
LIMITED = re.compile(r"limit|quota|too many|rate|slow down|try again later|upgrade|premium|subscri|timed? ?out|no answer within|stopped", re.I)
REFUSED = re.compile(r"refus|can.?t (make|create|help)|cannot (make|create)|not able to|unable to (make|create)|policy|not allowed|declin", re.I)


def clip_prompt(shot, vertical, people=()):
    """The text sent for a clip: shape, length and the shot. No resolution (owner: Grok's default, upscaled here)."""
    shape = "9:16 vertical" if vertical else "16:9"
    p = f"Make one 6-second video clip, {shape}, cinematic and photorealistic: {str(shot).strip()[:700]}"
    if people:
        p += " It is about a real, named person: show the place, the objects or the event, never a face standing in for that person."
    return p + " Slow, steady camera. No text, no captions, no logos, no watermark."


def clip_path(job, bid, W=1920, H=1080):
    return Path(job).joinpath(*CLIP_DIR) / (f"{bid}.mp4" if W >= H else f"{bid}_v.mp4")


def ready_clip(job, bid, cfg=None, log=None, W=1920, H=1080):
    """The beat's finished ImageBot clip on the W x H frame, or None. A webhook clip is fitted (upscale + blurred fill, never
    stretched) once, to the output's real shape."""
    p = clip_path(job, bid, W, H)
    if p.is_file() and p.stat().st_size > 10000: return p
    got = batch_clip(cfg, job, bid)
    if not got: return None
    try:
        from . import grok_rung
        work = Path(job).joinpath(*CLIP_DIR) / "work" / f"{bid}_{W}x{H}"; work.mkdir(parents=True, exist_ok=True)
        local = work / "clip_raw.mp4"; local.write_bytes(got.read_bytes())
        part = work / "clip_fit.mp4"
        # quick job 20261229_194649 b5: a 480x832 clip got x4 Real-ESRGAN on 145 frames (~3.7 s each) and ran past the beat's
        # 8-min budget. Webhook clips are fitted with Lanczos over the blurred fill (seconds); stills keep Real-ESRGAN.
        fcfg = dict(cfg or {}, grok_esrgan_min_factor=float((cfg or {}).get("imagebot_clip_esrgan_min_factor", 99.0)))
        if not grok_rung._finish(fcfg, local, part, work, log or (lambda *_: None), W, H, job): return None
        part.replace(p)
        return p
    except Exception:
        return None


def clips_made(job):
    d = Path(job).joinpath(*CLIP_DIR)
    return len([p for p in d.glob("*.mp4") if p.stat().st_size > 10000]) if d.is_dir() else 0


def make_clip(cfg, job, bid, shot, log, W=1920, H=1080, seed=None, people=(), stop=None):
    """-> (clip on the W x H frame, why) or (None, why). Blocks for minutes: only from the background pass."""
    bad = usable(shot)
    if bad: return None, bad
    up, why_off = alive(cfg, log)
    if not up: return None, why_off
    work = Path(job).joinpath(*CLIP_DIR) / "work" / str(bid); work.mkdir(parents=True, exist_ok=True)
    seed = Path(seed) if seed and Path(seed).is_file() else None
    text = clip_prompt(shot, H > W, people)
    try:
        from . import people as _p; text = _p.policy_safe(text)
    except Exception: pass
    log(f"  {bid}: imagebot clip prompt: {text!r}" + (f" + first frame {seed.name}" if seed else ""))
    raw, why = request(cfg, text, work, log, seed=seed, video=True, limit=int(cfg.get("imagebot_clip_timeout", 600)), stop=stop)
    if not raw: return None, why
    said = re.sub(r"\b(no|without)\s+(obvious\s+|visible\s+|any\s+)?(flaws?|artifacts?|glitch\w*|morph\w*|warp\w*)", "",
                  LAST_REPLY.get(threading.current_thread().name, ""), flags=re.I)   # "no visible flaws" is not a flaw
    flaw = FLAWED.search(said)
    if flaw:   # Grok review 12-16: ImageBot names its own flaws (real test: "the scroll morphs open", "the flame stays frozen");
        return None, f"ImageBot's reply names a flaw ('{flaw.group(0)}'); the still stays"   # a visible morph is worse than a good still
    local = work / ("clip_raw" + raw.suffix.lower())
    try: local.write_bytes(raw.read_bytes())
    except OSError as e: return None, f"could not copy {raw.name} ({e})"
    from . import grok_rung
    part = work / "clip_fit.mp4"   # fitted here, then moved into place whole: a beat never sees half a file
    if not grok_rung._finish(cfg, local, part, work, log, W, H, job):
        return None, "the ImageBot clip could not be fitted to the frame"
    out = clip_path(job, bid)
    try: part.replace(out)
    except OSError as e: return None, f"could not place the clip ({e})"
    return out, why


def clip_pass(cfg, job, items, log, stop=lambda: False, sleep=time.sleep):
    """items [{"id", "shot", "seed"?, "people"?}] in order. Makes up to imagebot_clips_max clips; ends at the first refusal,
    limit or timeout (Grok can throttle at any time), at the time budget, or on stop(). -> {bid: path}."""
    from . import limits
    cap = limits.cap(cfg, "imagebot_clips_max"); budget = float(cfg.get("imagebot_clip_budget_min", 30)) * 60
    t0, out, refused = time.time(), {}, 0
    for it in items:
        if stop() or (cap is not None and clips_made(job) >= cap) or time.time() - t0 > budget: break
        if ready_clip(job, it["id"]): continue
        for _ in range(20):   # a beat is using ImageBot for a still: wait for it (the pass is in the background)
            clip, why = make_clip(cfg, job, it["id"], it["shot"], log, seed=it.get("seed"), people=it.get("people") or (),
                                  stop=lambda: stop() or time.time() - t0 > budget)
            if clip or "busy" not in str(why) or stop(): break
            sleep(15)
        if clip:
            out[it["id"]] = clip; log(f"  {it['id']}: ImageBot clip ready ({why}; {clips_made(job)}{'' if cap is None else f' of {cap}'} this video)")
            continue
        log(f"  {it['id']}: imagebot clip: {why}")
        if usable(it["shot"]): continue   # this beat had nothing to draw; the next one may
        if REFUSED.search(str(why)) and not LIMITED.search(str(why)):
            refused += 1   # Grok review 12-15: a content refusal is about that prompt - skip the beat; a second one ends the pass
            if refused < 2: continue
        log(f"ImageBot clips: stopped after '{str(why)[:120]}' (Grok may be limiting); no more clips this video")
        break
    log(f"ImageBot clips: {len(out)} made in {(time.time() - t0) / 60:.1f} min")
    return out


def start_clips(cfg, job, items, log, stop=lambda: False):
    """The clip pass on a daemon thread (never waited on). -> the thread, or None when clips are off / nothing to do."""
    if not cfg.get("imagebot_video_on", False) or not cfg.get("imagebot_enabled", True) or not items:
        return None
    import os
    if os.environ.get("PYTEST_CURRENT_TEST") and not cfg.get("imagebot_allow_in_tests"):
        return None
    log(f"ImageBot clips: {'no cap' if limits.cap(cfg, 'imagebot_clips_max') is None else 'up to ' + str(limits.cap(cfg, 'imagebot_clips_max'))} in the background for {len(items)} candidate beat(s)")
    t = threading.Thread(target=clip_pass, args=(cfg, job, items, log, stop), daemon=True, name="imagebot-clips")
    t.start()
    return t
