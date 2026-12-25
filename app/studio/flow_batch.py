"""Google Flow in ONE batch per video, for the beats nothing cheaper covered (owner, 2026-11-30).

After the cheap pass (source, the STAGE rung for figures, stock), the beats still without a picture go to Flow together,
once, and the second pass offers each its Flow picture before the AI picture rungs. Per-prompt Flow use stays off (flow_on
false): that is what got flagged.

The batch runs scripts/flow_batch_driver.py in a subprocess on Video Studio's OWN Flow code (owner 2026-12-06: nothing here
imports the Video factory): studio.flow_web (its own Chrome profile, sign-in check, one driver at a time) and
studio.flow_prompts (sanitizer, Veo rows, Veo ledger). If Flow ever answers with a rate-limit or unusual-activity notice,
the rung switches itself off for good (flow_batch_off.json beside the jobs folder) and says so.

Settings: flow_batch_on (true), flow_batch_min (3 beats, else not worth a batch), flow_batch_max (60 per video), flow_batch_chunk (20 per message),
flow_batch_wait_min (15), flow_batch_python ("python"), flow_profile_dir (<repo>/profiles/flow, signed in once with
scripts/flow_signin.py), flow_cdp_port (9232), flow_batch_veo_on (true), flow_batch_veo_max (2), veo_daily (3).
"""
import json
import shutil
import subprocess
import threading
import time
from pathlib import Path

from . import flow_prompts

ROOT = Path(__file__).resolve().parents[2]
DRIVER = ROOT / "scripts" / "flow_batch_driver.py"


_FLOW = threading.Lock()   # one Flow message at a time in this process (one signed-in Flow browser profile)


def _off_file(cfg):
    return Path(cfg.get("jobs_dir") or r"F:\videos_test\jobs").parent / "flow_batch_off.json"


def enabled(cfg):
    """(on, why)."""
    if not cfg.get("flow_batch_on", True):
        return False, "the Flow batch is off (flow_batch_on)"
    f = _off_file(cfg)
    if f.exists():
        try:
            why = json.loads(f.read_text(encoding="utf-8")).get("why", "")
        except (OSError, ValueError):
            why = ""
        return False, f"the Flow batch switched itself off ({why[:120]})"
    from . import flow_web
    if not (flow_web.profile_dir(cfg) / "Default").is_dir():
        return False, f"Video Studio's Flow profile ({flow_web.profile_dir(cfg)}) has never been signed in (scripts/media-login.ps1 flow)"
    return True, ""


def switch_off(cfg, why, log):
    _off_file(cfg).write_text(json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "why": why}, indent=1), encoding="utf-8")
    log(f"Flow batch: Flow refused the batch ({why[:160]}). The Flow batch is now OFF for every video "
        f"(delete {_off_file(cfg)} to allow it again)")


def _sent(wd):
    """{beat id: prompt} of every Flow message this video already sent (batch.json, batch_1.json ...), or None."""
    out, any_ = {}, False
    for f in sorted(wd.glob("batch*.json")):
        try:
            for x in json.loads(f.read_text(encoding="utf-8")).get("beats", []): out[x["id"]] = x.get("prompt")
            any_ = True
        except (OSError, ValueError, AttributeError, KeyError, TypeError):
            pass
    return out if any_ else None


def run(cfg, job, beats, log, stop=lambda: False, sub="flow_batch", project=None, first_n=1):
    """beats: [{"id", "prompt", "narration", "refs"?}] -> {id: Path to its picture}. Never raises.
    project: an earlier Flow project to add the scenes to (the Asset Bible's), so a beat's refs ([{"label": "S01",
    "name": "Steve Eisman"}]) are its pictures as ingredients; first_n: the first scene number after its pictures.
    owner 2026-12-12 ("if grok takes 80 minutes then why not use flow? it makes it in 5 minutes"): Flow covers up to
    flow_batch_max (60) beats a video, sent as whole messages of flow_batch_chunk (20; Flow makes ~24 items a turn) one
    after another - never prompt by prompt. A beat is sent once: a resumed job sends only the beats never sent before."""
    on, why = enabled(cfg)
    if not on:
        log(f"Flow batch: skipped ({why})"); return {}
    beats = beats[: int(cfg.get("flow_batch_max", 60))]
    if len(beats) < int(cfg.get("flow_batch_min", 3)):
        log(f"Flow batch: only {len(beats)} beat(s) left without a picture; not worth a Flow batch"); return {}
    wd = Path(job) / "build" / sub   # "asset_bible": the pre-production reference pictures
    wd.mkdir(parents=True, exist_ok=True)
    have = {p.stem: p for p in wd.glob("*.jpg")}
    for b in beats:   # one scene, one short prompt (the factory's own batches run ~300 characters a scene)
        b["prompt"] = " ".join(str(b.get("prompt") or "").split())[:int(cfg.get("flow_batch_prompt_chars", 800))]
    # 2026-12-04: a picture is reused only for the same prompt (a beat re-planned without people must not get its old drawing
    # of them back); a beat Flow was already asked for is never asked again (owner: Flow traffic stays whole batches)
    sent = _sent(wd)
    same = {b["id"]: have[b["id"]] for b in beats if b["id"] in have and (sent is None or sent.get(b["id"]) == b["prompt"])}
    if len(same) == len(beats):
        log(f"Flow batch: {len(beats)} picture(s) already made for this job"); return same
    todo = [b for b in beats if b["id"] not in same and (sent is None or b["id"] not in sent or not cfg.get("flow_batch_once", True))]
    if sent is not None and len(todo) < int(cfg.get("flow_batch_min", 3)):
        log(f"Flow batch: this video's batch was already sent; {len(same)} of {len(beats)} picture(s) reused, the rest walk on without Flow")
        return same
    if sent is not None:
        log(f"Flow batch: {len(same)} picture(s) reused; {len(todo)} beat(s) never sent before go to Flow now")
    size = max(1, int(cfg.get("flow_batch_chunk", 20)))
    chunks = [todo[i:i + size] for i in range(0, len(todo), size)]
    k0 = 0 if sent is None else len(list(wd.glob("batch*.json")))
    got = dict(same)
    n = int(first_n)
    for i, chunk in enumerate(chunks):
        if stop(): raise RuntimeError("cancelled")
        if len(chunks) > 1: log(f"Flow batch: message {i + 1} of {len(chunks)} ({len(chunk)} beat(s))")
        if not _FLOW.acquire(blocking=False):   # 2026-12-24: the Short and the explainer run side by side; one signed-in Flow browser
            log("Flow batch: the Flow browser is busy with this job's other video; waiting for it")
            while not _FLOW.acquire(timeout=5):
                if stop(): raise RuntimeError("cancelled")
        try: pics, code = _one(cfg, job, chunk, log, stop, sub, wd, project, n, k0 + i)
        finally: _FLOW.release()
        got.update(pics)
        n += len(chunk)
        if code == 3 or not enabled(cfg)[0]: break   # Flow refused / flagged: no further message
        if not pics:
            log("Flow batch: that message brought nothing back; the rest walk on without Flow"); break
    return got


def _one(cfg, job, beats, log, stop, sub, wd, project, first_n, k):
    """One whole Flow message for these beats -> ({id: picture}, driver exit code)."""
    batch = {"title": Path(job).name, "beats": beats, "context": (cfg.get("story_facts") or "")[:1200],
             "first_wait_min": float(cfg.get("flow_batch_first_wait_min", 5)),
             "stall_min": float(cfg.get("flow_batch_stall_min", 3))}
    veo = veo_pick(cfg, beats) if (sub != "asset_bible" and k == 0) else []   # owner 2026-12-07: the daily Veo allowance is for scenes, never reference sheets
    if veo:
        batch.update(veo=veo, veo_max=int(cfg.get("flow_batch_veo_max", 2)), veo_daily=int(cfg.get("veo_daily", 3)),
                     jobs_dir=str(cfg.get("jobs_dir") or Path(job).parent))
        log(f"Flow batch: Veo clip candidates (camera orbit / rise, while today's allowance lasts): {', '.join(veo)}")
    if project and any(b.get("refs") for b in beats):
        batch.update(project=project, first_n=int(first_n))
        log(f"Flow batch: in the Asset Bible's Flow project, {sum(1 for b in beats if b.get('refs'))} scene(s) using its pictures")
    bf = wd / ("batch.json" if k == 0 else f"batch_{k}.json")
    bf.write_text(json.dumps(batch, indent=1, ensure_ascii=False), encoding="utf-8")
    wait = float(cfg.get("flow_batch_wait_min", 15))   # Flydubai redo: 16 of 20 in 7 min; nothing more came after that
    cmd = [cfg.get("flow_batch_python") or "python", "-u", str(DRIVER), str(bf), str(wd),
           "--wait-min", f"{wait:g}"]
    log(f"Flow batch: {len(beats)} beat(s) in one Flow message (waiting up to {wait:g} min for the pictures)")
    t0 = time.time()
    try:
        pr = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        # Tariq 2026-12-19 (Dec 18: a silent driver hung the job 90 min - the time check below only ran when a line came):
        # a watchdog kills the driver at the deadline even when it prints nothing
        def _dog(pr=pr):
            if pr.poll() is None:
                log(f"Flow batch: no finish after {wait + 20:g} min (driver silent); stopped it")
                try: pr.kill()
                except OSError: pass
        dog = threading.Timer((wait + 20) * 60, _dog); dog.daemon = True; dog.start()
        for line in pr.stdout:
            line = line.rstrip()
            if line and not line.startswith("FLOW_BATCH_DONE"):
                log(f"  flow: {line[:200]}")
            if stop():
                pr.kill(); raise RuntimeError("cancelled")
            if time.time() - t0 > (wait + 20) * 60:
                pr.kill(); log("Flow batch: took too long; stopped it"); break
        dog.cancel()
        code = pr.wait(timeout=60)
    except RuntimeError:
        raise
    except Exception as e:
        log(f"Flow batch: could not run ({type(e).__name__}: {str(e)[:150]})"); return {}, 2
    try:
        res = json.loads((wd / "result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        res = {}
    if k:   # message k keeps its own result beside the first one's result.json (read by the "already sent" check)
        try: shutil.copyfile(wd / "result.json", wd / f"result_{k}.json")
        except OSError: pass
    if code == 3:
        switch_off(cfg, res.get("error") or "rate limit / unusual activity", log)
    elif res.get("error"):
        log(f"Flow batch: {res['error'][:200]}")
    if res.get("refusal") and "refused" not in str(res.get("error") or ""):   # a partial refusal: some scenes still came back
        log(f"Flow batch: Flow said: \"{res['refusal'][:240]}\"")
    got = {p.stem: p for p in wd.glob("*.jpg") if p.stem in {b["id"] for b in beats}}
    missing = [b for b in beats if b["id"] not in got]
    extras = [x for x in res.get("extras") or [] if (wd / x.get("file", "")).is_file()]
    if missing and extras:
        try:
            placed = place(cfg, missing, extras, wd, log)
        except RuntimeError:
            raise
        except Exception as e:
            placed = {}; log(f"Flow batch: placing by content failed ({str(e)[:120]})")
        for bid, f in placed.items():
            dst = wd / f"{bid}.jpg"; shutil.copyfile(wd / f, dst); got[bid] = dst
        if placed: log(f"Flow batch: {len(placed)} untitled picture(s) placed by what they show")
    log(f"Flow batch: {len(got)} of {len(beats)} picture(s) back in {(time.time() - t0) / 60:.0f} min")
    return got, code




veo_pick = flow_prompts.veo_pick   # (kept here for callers)


def clip_for(pic):
    """The Veo clip Flow made for a beat (beside its poster frame), or None."""
    c = Path(pic).with_suffix(".mp4") if pic else None
    return c if c is not None and c.is_file() and c.stat().st_size > 10000 else None


STOP = set("a an the and or of to in on at for with from by is are was were be this that it its as into over under about "
           "photorealistic cinematic natural light shot wide medium close picture image photo scene showing shows there".split())


def _words(t):
    import re
    return {w for w in re.findall(r"[a-z]{3,}", str(t).lower()) if w not in STOP}


def place(cfg, beats, extras, wd, log=print):
    """Pictures Flow made but did not title -> {beat id: extra file}. The local vision model describes each picture; DeepSeek
    assigns descriptions to scenes (sure ones only); if its reply can't be read, word overlap decides. Every placed picture
    still passes the beat's own subject check before it is used (rung_walk.picture_attempt)."""
    from . import llm as L
    desc = []
    for i, x in enumerate(extras):
        try:
            d = L.vision(dict(cfg, qa_provider="local"), wd / x["file"],
                         "Describe this picture in one or two plain sentences: who or what is in it, what they are doing, "
                         "and the setting. Do not guess names.")
        except Exception as e:
            d = ""; log(f"  flow place: P{i} not described ({str(e)[:80]})")
        desc.append(" ".join(f"{x.get('label', '')}. {d}".split())[:400])
    ids = {b["id"] for b in beats}
    out = {}
    try:
        nl = "\n"
        ask = ("Each PICTURE below was made from one of the SCENE prompts. Match pictures to scenes by the details the prompt asks "
               "for (people present or not, foreground objects, framing). Leave out any you cannot tell apart." + nl
               + "PICTURES:" + nl + nl.join(f"P{i}: {d}" for i, d in enumerate(desc)) + nl + nl + "SCENES:" + nl
               + nl.join(f"{b['id']}: {str(b['prompt'])[:600]} (said over it: {str(b.get('narration') or '')[:120]})" for b in beats)
               + nl + nl + 'Reply with ONLY a JSON object: {"<scene id>": "P<number>", ...}')
        def one(j):
            got, used = {}, set()
            for bid, pid in (j or {}).items():
                k = str(pid).strip().upper().lstrip("P")
                if bid in ids and k.isdigit() and int(k) < len(extras) and int(k) not in used:
                    used.add(int(k)); got[bid] = extras[int(k)]["file"]
            return got
        with L.LLM(cfg, log, lambda: False) as llm:   # asked three times: a placement two answers agree on is kept
            runs = []
            for _ in range(3):
                try: runs.append(one(llm.chat_json("You match pictures to scenes. Reply with one JSON object only.", ask, max_tokens=800)))
                except Exception as e: log(f"  flow place: one answer unreadable ({str(e)[:60]})")
        from collections import Counter
        votes = Counter((bid, f) for r in runs for bid, f in r.items())
        used_f = set()
        for (bid, f), n in votes.most_common():
            if n >= 2 and bid not in out and f not in used_f: out[bid] = f; used_f.add(f)
        if not runs: raise RuntimeError("no readable answer")
        how = f"DeepSeek, {len(runs)} answers, 2 must agree"
    except Exception as e:
        log(f"  flow place: DeepSeek could not match ({str(e)[:80]}); matching by shared words")
        how = "shared words"
    if not out:   # word overlap, best pairs first, a real overlap only
        pairs = []
        for i, d in enumerate(desc):
            dw = _words(d)
            for b in beats:
                bw = _words(f"{b.get('narration', '')} {b['prompt']}")
                if dw and bw: pairs.append((len(dw & bw) / len(dw | bw), b["id"], i))
        used_b, used_p = set(), set()
        for sc, bid, i in sorted(pairs, reverse=True):
            if sc < 0.08: break
            if bid in used_b or i in used_p: continue
            used_b.add(bid); used_p.add(i); out[bid] = extras[i]["file"]
        how = "shared words"
    log(f"  flow place: {len(out)} of {len(extras)} picture(s) placed ({how})")
    return out


def sent_prompt(job, key):
    """owner 2026-12-11: the exact text this beat's (or reference sheet's) picture was made from in a Flow batch, or ''."""
    for f in sorted((Path(job) / "build").glob("*/batch.json")) + sorted((Path(job) / "short").glob("*/batch.json")):
        try: beats = json.loads(f.read_text(encoding="utf-8")).get("beats") or []
        except (OSError, ValueError): continue
        for b in beats:
            if isinstance(b, dict) and b.get("id") == key and b.get("prompt"): return str(b["prompt"])
    return ""
