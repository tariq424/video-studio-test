"""Grok rung (owner 2026-12-06): "my grok account is tik tocker. use that profile. live wire it into the rung ... that would
give us plenty of media. i am not so concerned with image type. you can upscale it once you have the assets ... even 480p is
ok, as it is better than failed stock video. if it does not upscale don't stretch it. render it over a fuzzy background."
Then: "install Real-ESRGAN. also make sure to use a seed image for grok media to preserve coherency if a previous media
clip/still exists" and "for grok media the same applies. plan and create the media upfront and bake it into plan, so that it
just plops premade into its slot at stitch time."

PREBAKE (explainers): after the Flow batch, before a single beat is walked, prebake() makes the Grok media for every beat
still waiting for a picture (the roadmap's plan: flow_batch, then grok), in story order, one beat at a time:
  seeded    the beat's Asset Bible place/object picture, else the previous Grok picture of the same section, goes in as the
            reference: route r15 makes a NEW shot of the same subject and look (grok_ref.jpg), and r16 animates that still
  unseeded  r16 makes a clip from the written shot (a still, then "Make video"); its first frame becomes grok_ref.jpg
  capped    once the video has grok_clips_max clips, stills only (r15)
build/grok_plan.json records every beat (prompt, seed, clip / still, seconds). The walk's "grok" rung then only takes the
premade file for its beat (premade_only): nothing is generated while beats are stitched.
Shorts prebake the same way (director.short_fallback, build/grok_plan_short.json; the walk's grok rung finds the file in
short/director/<beat>/grok). QC repair (qc_repair._rung_grok) still makes Grok media live, seeded with its Asset Bible picture.

FIT: Grok gives ~736x384 clips and ~1792x1008 stills. upscale() runs Real-ESRGAN (tools/realesrgan, under the GPU lock) when
the picture is smaller than the frame; fit_frame() then places it on the W x H frame, fitted inside (never stretched or
cropped), any space left filled by a blurred, darkened copy of itself. No Real-ESRGAN (missing, GPU busy, failed): Lanczos +
a light sharpen; that failing too: the picture at its own size over the same blurred fill. A keyframe every second.

Settings: grok_rung_on (true), grok_clips_max (12 per video), grok_clip_timeout (180 s), grok_prebake_max_min (10),
grok_esrgan_model ("realesrgan-x4plus"), grok_esrgan_scale (4), grok_esrgan_lock_wait_s (600), grok_esrgan_budget_s (600).
Measured 2026-12-06 on a 6 s 736x384 Grok clip (145 frames): realesrgan-x4plus 137 s, realesr-animevideov3-x2 12 s; x4plus is
clearly the better picture (anime-x2 looks painted), so x4plus stays, with a per-video budget: once a video's Real-ESRGAN time
passes grok_esrgan_budget_s, its later CLIPS use Lanczos + sharpen (stills, ~1 s each, always get x4plus).
"""
import json
import shutil
import subprocess
import time
from pathlib import Path

from . import config, media

W, H = 1920, 1080
ESRGAN = config.ROOT / "tools" / "realesrgan" / "realesrgan-ncnn-vulkan.exe"
_SPENT = {}   # job -> seconds of Real-ESRGAN spent on its clips (grok_esrgan_budget_s)


def _graph(upscale, W=W, H=H):
    fg = (f"scale={W}:{H}:force_original_aspect_ratio=decrease:flags=lanczos,unsharp=5:5:0.6:5:5:0.0" if upscale
          else f"scale='min(iw,{W})':'min(ih,{H})':force_original_aspect_ratio=decrease")
    return (f"[0:v]split[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=40:4,"
            f"eq=brightness=-0.10:saturation=0.85[bg];[b]{fg}[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p")


def _dims(p):
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,r_frame_rate",
                              "-of", "csv=p=0", str(p)], capture_output=True, text=True, timeout=30).stdout.strip().strip(",")
        w, h, r = out.split(",")[:3]
        a, b = (r.split("/") + ["1"])[:2]
        return int(w), int(h), (float(a) / float(b) if float(b) else 30.0)
    except Exception:
        return 0, 0, 30.0


def _frames(src, fps):
    """Frame count of a clip (ffprobe nb_frames, else duration x fps); 0 when unreadable."""
    try:
        o = subprocess.run([media._bin("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=nb_frames",
                            "-of", "csv=p=0", str(src)], capture_output=True, text=True, timeout=60).stdout.strip()
        if o.isdigit(): return int(o)
        return int(media.dur(src) * (fps or 30))
    except Exception:
        return 0


def upscale(cfg, src, work, log, W=W, H=H, job=None):
    """Real-ESRGAN on a still or a clip that is smaller than the frame. -> the upscaled file, or None (fit_frame uses Lanczos)."""
    src, work = Path(src), Path(work)
    w, h, fps = _dims(src)
    if not ESRGAN.is_file() or not w or (w >= W or h >= H) or not cfg.get("grok_esrgan_on", True):
        return None
    still = src.suffix.lower() in (".jpg", ".jpeg", ".png")
    key = str(job or work.parent)
    budget = float(cfg.get("grok_esrgan_budget_s", 600))
    if not still and _SPENT.get(key, 0) >= budget:
        log(f"  grok: Real-ESRGAN budget used ({_SPENT[key]:.0f}s this video); Lanczos for this clip"); return None
    if not still:
        # 24 Dec (job 20261224_023036 b8): a 720x1280 Koda clip that needed 1.5x got x4 Real-ESRGAN on all 300 frames
        # (2880x5120 PNGs, 13 min of GPU), then ran past the stock rung's 15-min budget and was thrown away. A clip that needs
        # 2x or less takes Lanczos (seconds); so does one whose estimated run (measured there: ~2.8 s per megapixel-frame)
        # would not fit in what is left of the video's budget; and the run itself is bounded by what is left.
        need = max(W / w, H / h)
        if need <= float(cfg.get("grok_esrgan_min_factor", 2.0)):
            log(f"  grok: clip needs only {need:.2f}x; Lanczos (Real-ESRGAN is for 2x and more)"); return None
        n = _frames(src, fps)
        est = n * (w * h / 1e6) * float(cfg.get("grok_esrgan_s_per_mpx", 2.8))
        left = budget - _SPENT.get(key, 0)
        if est > left:
            log(f"  grok: Real-ESRGAN on {n} frame(s) would take ~{est:.0f}s, {left:.0f}s left this video; Lanczos instead"); return None
    from . import gpu_lock
    model, scale = str(cfg.get("grok_esrgan_model") or "realesrgan-x4plus"), str(cfg.get("grok_esrgan_scale") or 4)
    d = work / "esrgan"; shutil.rmtree(d, ignore_errors=True); (d / "in").mkdir(parents=True); (d / "out").mkdir()
    t0 = time.time()
    try:
        if still:
            shutil.copy(src, d / "in" / "f0001.png" if src.suffix.lower() == ".png" else d / "in" / f"f0001{src.suffix}")
        else:
            media.ff("-i", src, "-map", "0:v:0", d / "in" / "f%04d.png", timeout=300)
        if not gpu_lock.acquire("grok upscale", timeout=float(cfg.get("grok_esrgan_lock_wait_s", 600))):
            log("  grok: the GPU stayed busy; Lanczos instead of Real-ESRGAN"); return None
        try:
            left = 1800.0 if still else max(60.0, budget - _SPENT.get(key, 0) - (time.time() - t0))
            r = subprocess.run([str(ESRGAN), "-i", str(d / "in"), "-o", str(d / "out"), "-n", model, "-s", scale, "-f", "png"],
                               cwd=str(ESRGAN.parent), capture_output=True, text=True, timeout=left)
        finally:
            gpu_lock.release()
            if not still: _SPENT[key] = _SPENT.get(key, 0) + time.time() - t0
        outs = sorted((d / "out").glob("*.png"))
        if r.returncode or not outs or len(outs) < len(list((d / "in").iterdir())):
            log(f"  grok: Real-ESRGAN failed ({(r.stderr or '').strip()[-120:]}); Lanczos instead"); return None
        if still:
            return outs[0]
        out = work / "grok_esrgan.mp4"
        media.ff("-framerate", f"{fps:.3f}", "-i", d / "out" / "f%04d.png", "-c:v", "libx264", "-preset", "veryfast", "-crf", 16,
                 "-pix_fmt", "yuv420p", out, timeout=600)
        log(f"  grok: Real-ESRGAN {model} x{scale} on {len(outs)} frame(s) in {time.time() - t0:.0f}s")
        return out if media.ok(out) else None
    except Exception as e:
        log(f"  grok: Real-ESRGAN skipped ({' '.join(str(e).split())[:120]}); Lanczos instead"); return None


def fit_frame(src, out, log=print, W=W, H=H):
    """src (clip or still) -> out on a W x H frame (1920x1080; a Short's 1080x1920), never stretched. -> out or None."""
    src, out = Path(src), Path(out)
    still = out.suffix.lower() in (".jpg", ".jpeg", ".png")
    for upscale_ in (True, False):
        try:
            if still:
                media.ff("-i", src, "-filter_complex", _graph(upscale_, W, H), "-frames:v", 1, "-q:v", 2, out, timeout=120)
            else:   # 2026-12-11 Short b3: -r 30 on a 25 fps clip repeated every 5th frame (12% stutter): blend up to 30 instead
                from .source_visuals import to30
                media.ff("-i", src, "-filter_complex", _graph(upscale_, W, H) + "," + to30(src), "-an", "-c:v", "libx264", "-preset", "veryfast",
                         "-crf", 18, "-g", 30, "-keyint_min", 30, "-r", 30, "-movflags", "+faststart", out, timeout=300)
            if out.is_file() and out.stat().st_size > 5000:
                return out
        except Exception as e:
            log(f"  grok: {'upscale' if upscale_ else 'native-size fit'} failed ({' '.join(str(e).split())[:100]})")
    return None


def _finish(cfg, raw, out, work, log, W, H, job=None):
    """Real-ESRGAN (when smaller than the frame), then onto the frame over a blurred fill."""
    big = upscale(cfg, raw, work, log, W, H, job=job)
    return fit_frame(big or raw, out, log, W, H)


def clips_made(job):
    """Grok clips this job already has (explainer and Short together: one allowance per video)."""
    return len([p for sub in ("build", "short", "edit") for p in (Path(job) / sub).rglob("grok_fit.mp4")
                if p.stat().st_size > 10000])


def has_clip(work):
    """A Grok clip already made for this beat (prebake), without noting its prompt."""
    clip = Path(work) / "grok_fit.mp4"
    return clip.is_file() and clip.stat().st_size > 10000


def premade(work):
    """-> (clip, still, why) of what this beat's folder already holds, or None."""
    work = Path(work)
    pf = work / "grok_prompt.txt"   # owner 2026-12-11: the prompt that made the premade media, shown with the beat
    if pf.is_file() and ((work / "grok_fit.mp4").is_file() or (work / "grok_fit.jpg").is_file()):
        from .made_with import note as _made; _made("Grok", pf.read_text(encoding="utf-8"))
    clip, still = work / "grok_fit.mp4", work / "grok_fit.jpg"
    if clip.is_file() and clip.stat().st_size > 10000:
        return clip, (still if still.is_file() else None), "Grok clip (premade)"
    if still.is_file() and still.stat().st_size > 5000:
        return None, still, "Grok still (premade)"
    return None


def planned_why(job, bid):
    """What the planning-stage prebake recorded for this beat (build/grok_plan*.json): the exact failure, or that it never ran."""
    for name in ("grok_plan.json", "grok_plan_short.json"):
        try:
            rec = json.loads((Path(job) / "build" / name).read_text(encoding="utf-8")).get(str(bid))
        except Exception:
            rec = None
        if rec:
            return f"at planning: {rec.get('why') or 'no reason recorded'}"
    return "the planning-stage Grok prebake did not cover it (not planned for Grok, or the prebake did not run)"


def make(cfg, job, bid, prompt, work, log, W=W, H=H, seed=None, premade_only=False):
    """-> (clip or None, still or None, why). A failed or locked-out Grok returns (None, None, why): the next rung."""
    aspect = "9:16" if H > W else "16:9"
    if not cfg.get("grok_rung_on", True):
        return None, None, "the Grok rung is off (grok_rung_on)"
    work = Path(work); work.mkdir(parents=True, exist_ok=True)
    if prompt and not premade_only:
        try: Path(work).mkdir(parents=True, exist_ok=True); (Path(work) / "grok_prompt.txt").write_text(str(prompt), encoding="utf-8")
        except OSError: pass
    got = premade(work)
    if got: return got
    if premade_only:
        return None, None, "no premade Grok media for this beat - " + planned_why(job, bid)
    from . import mediaroutes
    if not mediaroutes.available(cfg):
        return None, None, "no media-route profiles (grok is not set up)"
    fit_mp4, fit_jpg, ref = work / "grok_fit.mp4", work / "grok_fit.jpg", work / "grok_ref.jpg"
    from . import limits
    cap, why, t0 = limits.cap(cfg, "grok_clips_max"), [], time.time()   # owner 2026-12-16: None = no cap
    want_clip = (cap is None or clips_made(job) < cap) and "r16" not in mediaroutes._down
    if cap is not None and clips_made(job) >= cap: why.append(f"{cap} Grok clips already in this video")
    seed = Path(seed) if seed and Path(seed).is_file() else None
    if seed and "r15" not in mediaroutes._down:   # a NEW shot of the same subject and look, then animated
        raw = work / "grok_raw.jpg"
        if mediaroutes.run(cfg, "r15", prompt, aspect, raw, log, image=seed, timeout=300) and raw.is_file() and raw.stat().st_size > 5000:
            shutil.copy(raw, ref)
        else:
            why.append("no seeded Grok still" + (f" ({mediaroutes.last_fail['r15']})" if mediaroutes.last_fail.get("r15") else ""))
    if want_clip:
        raw = work / "grok_raw.mp4"
        r = mediaroutes.run(cfg, "r16", prompt, aspect, raw, log, image=ref if ref.is_file() else None,
                            timeout=int(cfg.get("grok_clip_timeout", 180)))
        if r and media.ok(raw) and _finish(cfg, raw, fit_mp4, work, log, W, H, job):
            if not ref.is_file():
                try: media.ff("-ss", 0.3, "-i", raw, "-frames:v", 1, "-q:v", 2, ref, timeout=60)
                except Exception: pass
            try: media.ff("-ss", 0.5, "-i", fit_mp4, "-frames:v", 1, "-q:v", 2, fit_jpg, timeout=60)
            except Exception: pass
            log(f"  {bid}: grok clip{' (seeded)' if seed else ''} in {time.time() - t0:.0f}s ({clips_made(job)} of {cap} this video)")
            return fit_mp4, (fit_jpg if fit_jpg.is_file() else None), "Grok clip" + (" (seeded)" if seed else "")
        why.append("no Grok clip" + (f" ({mediaroutes.last_fail['r16']})" if mediaroutes.last_fail.get("r16") else ""))
    if ref.is_file() and _finish(cfg, ref, fit_jpg, work, log, W, H, job):   # the seeded still, even when its clip failed
        return None, fit_jpg, "Grok still (seeded)" + (f" ({why[0]})" if why else "")
    if "r15" not in mediaroutes._down:
        raw = work / "grok_raw.jpg"
        if mediaroutes.run(cfg, "r15", prompt, aspect, raw, log, timeout=300) and raw.is_file() and raw.stat().st_size > 5000:
            shutil.copy(raw, ref)
            if _finish(cfg, raw, fit_jpg, work, log, W, H, job):
                return None, fit_jpg, "Grok still" + (f" ({why[0]})" if why else "")
        why.append("no Grok still" + (f" ({mediaroutes.last_fail['r15']})" if mediaroutes.last_fail.get("r15") else ""))
    elif "r15" in mediaroutes._down:
        why.append(f"Grok down ({mediaroutes._down['r15']})")
    return None, None, "; ".join(why) or "Grok is down for this job"


def prebake(cfg, job, items, log, stop=lambda: False, W=W, H=H, plan_file="grok_plan.json"):
    """items: [{"id", "prompt", "work", "section", "seed"?}] in story order -> {id: (clip, still, why)}.
    Each beat's seed: its own (an Asset Bible place / object), else the previous Grok picture of the same section."""
    if not cfg.get("grok_rung_on", True) or not items:
        return {}
    from . import mediaroutes
    if not mediaroutes.available(cfg):
        log("Grok prebake: skipped (no media-route profiles)"); return {}
    budget = float(cfg.get("grok_prebake_max_min", 10)) * 60
    t0, out, last, plan = time.time(), {}, {}, {}
    log(f"Grok prebake: {len(items)} beat(s), before the walk (clips: {cfg.get('grok_clips_max') if cfg.get('grok_clips_max') is not None else 'no cap'})")
    for it in items:
        if stop(): break
        if time.time() - t0 > budget:
            log(f"Grok prebake: {budget / 60:.0f} min used; the other beats take the next rungs")
            for rest in items[items.index(it):]:
                plan.setdefault(rest["id"], {"why": f"not tried at planning: the {budget / 60:.0f}-min Grok time budget ran out"})
            break
        if "r15" in mediaroutes._down and "r16" in mediaroutes._down:
            down = mediaroutes._down.get("r15") or mediaroutes._down.get("r16", "")
            log(f"Grok prebake: Grok is down ({down[:160]}); the other beats take the next rungs")
            for rest in items[items.index(it):]:   # owner 2026-12-08: every beat says WHY it has no Grok media
                plan.setdefault(rest["id"], {"why": f"not tried at planning ({time.strftime('%H:%M')}): Grok was down - {down[:200]}"})
            break
        seed = it.get("seed") or last.get(it.get("section"))
        t1 = time.time()
        clip, still, why = make(cfg, job, it["id"], it["prompt"], it["work"], log, W, H, seed=seed)
        out[it["id"]] = (clip, still, why)
        ref = Path(it["work"]) / "grok_ref.jpg"
        if ref.is_file(): last[it.get("section")] = ref
        plan[it["id"]] = {"prompt": it["prompt"][:400], "seed": str(seed) if seed else None, "clip": str(clip) if clip else None,
                          "still": str(still) if still else None, "why": why, "seconds": round(time.time() - t1)}
    try:
        p = Path(job) / "build" / plan_file; p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(plan, indent=1), encoding="utf-8")
    except OSError:
        pass
    n_c = sum(1 for c, _, _ in out.values() if c); n_s = sum(1 for c, s, _ in out.values() if s and not c)
    log(f"Grok prebake: {n_c} clip(s) and {n_s} still(s) ready for {len(out)} beat(s) in {(time.time() - t0) / 60:.1f} min")
    return out


def shot(cfg, vo, log):
    """The beat's written shot (story_facts: framing named, place and light), else the narration."""
    try:
        from . import story_facts
        return story_facts.shot_prompt(cfg, vo, log) or vo
    except Exception:
        return vo
