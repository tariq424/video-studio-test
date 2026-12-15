"""ImageBot rung (owner 2026-12-15): a still from the "ImageBot" bot in the Grok Bot desktop app, right after the grok rung.

ImageBot makes a picture with Grok Imagine and attaches it to its reply; the bridge saves it and the CLI returns its path.
Video Studio reaches it through the local grok-bridge with a small Node CLI that sits beside the bridge:

    node <imagebot_bridge>\\imagebot_request.mjs --prompt-file <txt> --wait <s> [--file <seed picture>]
      -> one JSON line {ok, path, reply, reason?, seconds}

The CLI never restarts Grok Bot (it answers "not reachable" when the debug port 9333 is closed) and takes a lock file, so
Video Studio and Video Factory never drive the one app window at the same time; here a process lock serializes our calls too.

Beats never wait: a hard timeout (imagebot_timeout, 180 s). A timeout, no path, a missing/old file or a failed fit returns
nothing and the ladder climbs, logged like any other rung. Since 2026-12-15 the shared bridge CLI (Video Factory's session
wrote it) pulls the picture out of the chat into F:\\ImageBot\\<run-id>\\ (G:\\ImageBot without F:), so no "Allow once" click
is needed; its JSON "sent" (the exact text ImageBot got) is logged. Tests never run the real CLI (PYTEST_CURRENT_TEST).

The prompt: the beat's written shot (grok_rung.shot), the video's shape (16:9 / 9:16), and the beat's Asset Bible picture
attached as the look to keep (the grok rung's seed; never a character seed). A beat about a named real person asks for the
setting and objects, never a face standing in for them. Fit like the grok rung: Real-ESRGAN, else Lanczos, over a blurred
fill, never stretched (grok_rung._finish).

Settings: imagebot_enabled (true), imagebot_max (12 pictures per video), imagebot_timeout (180), imagebot_bridge,
imagebot_node, imagebot_dir (F:\\ImageBot).
"""
import json
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

BRIDGE = r"G:\C_offload\Users\Tarri\mcp\grok-bridge"
NODE = r"C:\Program Files\nodejs\node.exe"
OUT_DIR = r"F:\ImageBot"
FALLBACK_DIR = r"G:\ImageBot"   # the bridge CLI's folder when F: is missing
_LOCK = threading.Lock()   # one request at a time: the bridge drives a single app window (never waited on)
FIT = "imagebot_fit.jpg"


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


def _named_people(cfg, sec, shot):
    try:
        from . import people
        ppl = list((sec or {}).get("people") or [])
        if not ppl and people.FULL_NAME.search(str(shot or "")): ppl = ["named person"]
        return ppl
    except Exception:
        return list((sec or {}).get("people") or [])


def request(cfg, prompt, work, log, seed=None):
    """Send one prompt through the CLI. -> (path or None, why). Never raises."""
    import os
    if os.environ.get("PYTEST_CURRENT_TEST") and not cfg.get("imagebot_allow_in_tests"):
        # 2026-12-15: ladder tests walked into the real CLI and sent "a beat" to ImageBot. Tests never reach Grok Bot.
        return None, "ImageBot is never called from tests"
    bridge = Path(cfg.get("imagebot_bridge") or BRIDGE)
    cli, node = bridge / "imagebot_request.mjs", str(cfg.get("imagebot_node") or NODE)
    if not cli.is_file():
        return None, f"ImageBot CLI not found ({cli})"
    if not Path(node).is_file():
        return None, f"Node not found ({node})"
    limit = int(cfg.get("imagebot_timeout", 180))
    work = Path(work); work.mkdir(parents=True, exist_ok=True)
    pf = work / "imagebot_prompt.txt"
    with open(pf, "w", encoding="utf-8", newline="") as f:   # newline="": a "\n" must not become "\r\n" on Windows
        f.write(prompt)
    cmd = [node, str(cli), "--prompt-file", str(pf), "--wait", str(max(20, limit - 10))]
    if seed: cmd += ["--file", str(seed)]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    t0 = time.time()
    # never parallel, and a beat never queues behind another beat's request: busy -> the next rung at once
    if not _LOCK.acquire(blocking=False):
        return None, "ImageBot is busy with another beat"
    try:
        r = subprocess.run(cmd, cwd=str(bridge), capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=limit + 15, env=_env(), creationflags=flags)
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
    if not res.get("ok"):
        return None, str(res.get("reason") or "failed")[:240]
    if res.get("sent") and res["sent"] != prompt:
        log(f"    imagebot: ImageBot was sent: {res['sent']!r}")   # the CLI adds its own attach-the-image line
    p = Path(str(res.get("path") or ""))
    # F:\ImageBot\<run-id>\image-<row>-<n>.<ext>, or G:\ImageBot when F: is missing (the shared bridge CLI, 2026-12-15)
    roots = [str(cfg.get("imagebot_dir") or OUT_DIR), *([] if cfg.get("imagebot_dir") else [FALLBACK_DIR])]
    if not any(re.match(re.escape(r.rstrip("\\/").lower()) + r"[\\/]", str(p).lower()) for r in roots):
        return None, f"the reply names a file outside {' / '.join(roots)}: {p}"
    if not p.is_file() or p.stat().st_size < 2000:
        return None, f"the named file is missing: {p}"
    if p.stat().st_mtime < t0 - 5:
        return None, f"the named file is older than this request: {p.name}"
    return p, f"ImageBot picture in {time.time() - t0:.0f}s"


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
    cap = int(cfg.get("imagebot_max", 12))
    if made(job) >= cap:
        return None, f"{cap} ImageBot pictures already in this video (imagebot_max)"
    bad = usable(shot)
    if bad:
        log(f"  {bid}: imagebot: skipped ({bad}); next rung")
        return None, bad
    seed = Path(seed) if seed and Path(seed).is_file() else None
    from . import people
    text = people.policy_safe(prompt_for(shot, H > W, _named_people(cfg, sec, shot), seeded=bool(seed)))
    try:
        from .made_with import note as _made; _made("imagebot" + (" + seed picture" if seed else ""), text)
    except Exception:
        pass
    log(f"  {bid}: imagebot prompt: {text!r}" + (f" + seed {seed.name}" if seed else ""))   # the exact text sent
    raw, why = request(cfg, text, work, log, seed=seed)
    if not raw:
        log(f"  {bid}: imagebot: {why}; next rung")
        return None, why
    local = work / ("imagebot_raw" + raw.suffix.lower())
    try:
        local.write_bytes(raw.read_bytes())
    except OSError as e:
        return None, f"could not copy {raw.name} ({e})"
    from . import grok_rung
    if not grok_rung._finish(cfg, local, fit, work, log, W, H, job):
        return None, "ImageBot picture could not be fitted to the frame"
    log(f"  {bid}: {why}" + (" (seeded)" if seed else "") + f" ({made(job)} of {cap} this video)")
    return fit, "ImageBot picture" + (" (seeded)" if seed else "")
