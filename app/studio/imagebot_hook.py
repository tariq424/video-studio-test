"""The one door to Grok Bot's ImageBot webhook (owner 2026-12-29: "the webhook is the only route to Grok").

Everything that talks to the webhook or looks for what it delivered goes through here, so a future cloud host can swap the
F:\\ImageBot folder for URLs without touching the rungs:

    send(cfg, job, output, phase, items, log)   one POST {"subfolder": "studio_<job>", "items": [...]}
    landed(cfg, job, name)                      a delivered file, whole on disk, or None (never waited for)
    place_seed(cfg, job, bid, still)            the clip's first frame, as seeds/<bid>.jpg in the job's subfolder
    note_used / report                          requested / landed / used counts for the job report

The contract (owner 12-29): HTTPS POST to the URL in F:\\ImageBot\\webhook_url.txt, Content-Type: application/json,
Authorization: Bearer <key from F:\\ImageBot\\webhook.txt>; the key never reaches the repo or a log. A still is
{prompt, filename: <bid>, aspect_ratio} -> <bid>.jpg; a clip is {prompt, filename: <bid>_clip, type: "video", duration: 6,
aspect_ratio} -> <bid>_clip.mp4. Never a "duration" on a still (it turns into a clip), never a resolution.

What a job asked for lives on disk (build/imagebot_webhook.json), so the long video, the Short and a resume share one clip
cap (imagebot_batch_clips, 3) and never ask twice. At most two calls per output: stills, then clips. A failed POST (or any
answer but 200) is logged once, plants a revisit and ends the webhook for that job: no retries.
"""
import json
import os
import re
import shutil
import threading
import time
from pathlib import Path

OUT_DIR = r"F:\ImageBot"
KEY_FILE = r"F:\ImageBot\webhook.txt"
URL_FILE = r"F:\ImageBot\webhook_url.txt"
PICS = (".jpg", ".jpeg", ".png", ".webp")
_LOCK = threading.Lock()   # the long video and the Short plan in parallel threads of one job


def folder(cfg, job):
    return Path(str((cfg or {}).get("imagebot_dir") or OUT_DIR)) / f"studio_{Path(job).name}"


def _state_file(job):
    return Path(job) / "build" / "imagebot_webhook.json"


def load(job):
    try: st = json.loads(_state_file(job).read_text(encoding="utf-8"))
    except (OSError, ValueError): st = {}
    st.setdefault("stills", []); st.setdefault("clips", []); st.setdefault("calls", []); st.setdefault("failed", "")
    st.setdefault("used", {}); st["used"].setdefault("stills", []); st["used"].setdefault("clips", [])
    return st


def _save(job, st):
    p = _state_file(job); p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp"); tmp.write_text(json.dumps(st, indent=1), encoding="utf-8"); tmp.replace(p)


def _read(p):
    try: return Path(p).read_text(encoding="utf-8-sig").strip()
    except OSError: return ""


def transport(cfg):
    """-> (url, key) when the webhook is set up on this PC, else (None, why). The key is never logged."""
    cfg = cfg or {}
    if not cfg.get("imagebot_enabled", True): return None, "ImageBot is off (imagebot_enabled)"
    if not cfg.get("imagebot_webhook_on", True): return None, "the ImageBot webhook is off (imagebot_webhook_on)"
    if os.environ.get("PYTEST_CURRENT_TEST") and not cfg.get("imagebot_webhook_key_file"):
        return None, "tests never read this PC's webhook key"
    url = (_read(cfg.get("imagebot_webhook_url_file") or URL_FILE).splitlines() or [""])[0].strip()
    raw = _read(cfg.get("imagebot_webhook_key_file") or KEY_FILE)
    key = next((l.strip() for l in raw.splitlines() if l.strip() and not l.strip().lower().startswith("http")), "")
    key = re.sub(r"^(authorization:\s*)?(bearer\s+)?", "", key, flags=re.I).strip()
    if not url.lower().startswith("https://"): return None, "no ImageBot webhook URL on this PC"
    if not key: return None, "no ImageBot webhook key on this PC"
    return url, key


def _post(url, key, body):
    import urllib.request, urllib.error
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read(400).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read(400).decode("utf-8", "replace")


def _clean(it):
    """The contract, enforced on every item: no resolution ever; a still never carries a duration (it would become a clip)."""
    it = {k: v for k, v in it.items() if k not in ("resolution", "width", "height", "size")}
    if it.get("type") == "video":
        it["duration"] = int(it.get("duration") or 6)
    else:
        it.pop("duration", None); it.pop("type", None)
    if it.get("aspect_ratio") not in ("16:9", "9:16"): it["aspect_ratio"] = "16:9"
    return it


def failed(job):
    return load(job).get("failed") or ""


def send(cfg, job, output, phase, items, log, post=None):
    """ONE POST for this output's stills or clips. items: contract dicts (filename = <bid> / <bid>_clip). Never raises, never
    waits. Asked-for names and the clip cap are kept on disk. -> number of items asked for."""
    cfg = cfg or {}
    if post is None and os.environ.get("PYTEST_CURRENT_TEST") and not cfg.get("imagebot_allow_in_tests"):
        return 0   # tests never reach Grok Bot
    with _LOCK:
        st = load(job)
        if st["failed"]:
            return 0   # logged once when it failed; no more webhook requests this job
        call = f"{output}:{phase}"
        if call in st["calls"]:
            log(f"ImageBot webhook: the {output} {phase} were already asked for this job (one call each); nothing sent")
            return 0
        url, key = (None, None)
        if post is None or cfg.get("imagebot_webhook_key_file"):
            url, key = transport(cfg)
            if not url:
                log(f"ImageBot webhook: {output} {phase} not sent ({key})"); return 0
        todo, seen = [], set()   # at most one still (and one clip) per beat, even if a caller lists a beat twice
        cap = (cfg.get("imagebot_batch_clips", 3))
        room = None if cap is None else max(0, int(cap) - len(st["clips"]))
        for it in items:
            it = _clean(it)
            name = str(it.get("filename") or "")
            if not name or name in seen or not str(it.get("prompt") or "").strip(): continue
            seen.add(name)
            if it.get("type") == "video":
                bid = name[:-5] if name.endswith("_clip") else name
                if bid in st["clips"] or landed(cfg, job, name, (".mp4",)): continue
                if room is not None and room <= 0: continue
                if room is not None: room -= 1
            else:
                if name in st["stills"] or landed(cfg, job, name): continue
            todo.append(it)
        if not todo:
            if phase == "clips" and cap is not None and len(st["clips"]) >= int(cap) and any(i.get("type") == "video" for i in items):
                log(f"ImageBot webhook: this job's {cap} clip(s) are already asked for; no more clips")
            else:
                log(f"ImageBot webhook: no new {output} {phase} to ask for")
            return 0
        body = {"subfolder": folder(cfg, job).name, "items": todo}
        try:
            code, said = (post or _post)(url, key, body)
        except Exception as e:
            code, said = 0, f"{type(e).__name__}: {str(e)[:120]}"
        if code != 200:
            st["failed"] = f"{code}: {' '.join(str(said).split())[:160]}"
            _save(job, st)
            log(f"ImageBot webhook: Grok Bot's webhook refused or did not answer ({st['failed']}); no more webhook requests "
                f"this job (no retry), the other rungs carry on")
            try:
                from . import revisit
                revisit.plant(job, stage=f"{output}_plan", rung="imagebot_webhook", failure_class="transient",
                              reason=f"ImageBot webhook POST failed ({st['failed'][:120]})")
            except Exception:
                pass
            return 0
        st["calls"].append(call); st.setdefault("sent_at", {})[call] = time.time()
        for it in todo:
            if it.get("type") == "video": st["clips"].append(it["filename"][:-5] if it["filename"].endswith("_clip") else it["filename"])
            else: st["stills"].append(it["filename"])
        _save(job, st)
    n_clip = sum(1 for i in todo if i.get("type") == "video")
    log(f"ImageBot webhook: {output} {phase} - asked for {len(todo) - n_clip} still(s) and {n_clip} clip(s) in one call "
        f"({todo[0]['aspect_ratio']}); they land in {folder(cfg, job)} and are used only if here when their beat's turn comes")
    return len(todo)


def landed(cfg, job, name, exts=PICS):
    """A delivered file, whole (not mid-move), or None. name: <bid> for a still, <bid>_clip for a clip."""
    d = folder(cfg, job)
    for ext in exts:
        p = d / f"{name}{ext}"
        try:
            big = 20000 if ext == ".mp4" else 5000
            if p.is_file() and p.stat().st_size > big and time.time() - p.stat().st_mtime > 1.5:
                return p
        except OSError:
            pass
    return None


def place_seed(cfg, job, bid, still):
    """Copy the beat's chosen still to <subfolder>/seeds/<bid>.jpg (never loose in the job folder). -> "seeds/<bid>.jpg" or ""."""
    try:
        src = Path(still)
        if not src.is_file(): return ""
        d = folder(cfg, job) / "seeds"; d.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, d / f"{bid}.jpg")
        return f"seeds/{bid}.jpg"
    except OSError:
        return ""


def note_used(job, kind, bid):
    """kind "stills" / "clips": a delivered file went into the video."""
    with _LOCK:
        st = load(job)
        if bid not in st["used"][kind]:
            st["used"][kind].append(bid); _save(job, st)


def counts(cfg, job):
    st = load(job)
    land_s = sum(1 for b in st["stills"] if landed(cfg, job, b))
    land_c = sum(1 for b in st["clips"] if landed(cfg, job, f"{b}_clip", (".mp4",)))
    return {"stills": {"requested": len(st["stills"]), "landed": land_s, "used": len(st["used"]["stills"])},
            "clips": {"requested": len(st["clips"]), "landed": land_c, "used": len(st["used"]["clips"])},
            "calls": list(st["calls"]), "failed": st["failed"]}


def report(cfg, job, log):
    """One line for the job report. -> the counts dict."""
    c = counts(cfg, job)
    if not c["calls"] and not c["failed"]: return c
    s, k = c["stills"], c["clips"]
    log(f"ImageBot webhook: stills {s['requested']} requested, {s['landed']} landed, {s['used']} used; clips {k['requested']} "
        f"requested, {k['landed']} landed, {k['used']} used" + (f"; FAILED ({c['failed'][:80]})" if c["failed"] else ""))
    return c
