"""Eased zoompan motion on one landed still (no image generation). Used by the conveyor animated_still rung."""
import re
import shutil
from pathlib import Path

from . import media

_IMG_EXT = {".jpg", ".jpeg", ".png", ".webp"}
_MOTIONS = ("push_in", "pull_back", "pan", "dolly", "crane")


def _keyword_motion(t):
    if re.search(r"\b(pull\s*back|pull away|zoom\s*out|reveal|widen)\b", t):
        return "pull_back"
    if re.search(r"\b(pan|across|left to right|right to left|horizontal|skyline|horizon)\b", t):
        return "pan"
    if re.search(r"\b(dolly|tracking|track along|drift)\b", t):
        return "dolly"
    if re.search(r"\b(crane|rising|rise up|aerial|overhead|bird.?s eye|looking down|top[- ]down)\b", t):
        return "crane"
    if re.search(r"\b(push\s*in|zoom\s*in|closer|close[- ]?up)\b", t):
        return "push_in"
    return ""


def pick_motion(text, seed="", avoid=None):
    """The camera move for one still. A camera word in the shot decides; otherwise (owner 2026-12-31: "what happened to
    other camera shots like overhead shot, crane shot, dolly shots") the move is chosen per beat from all five - stable for
    the same beat (seed) and never the same as the previous beat's (avoid)."""
    t = str(text or "").lower()
    k = _keyword_motion(t)
    if k:
        return k
    import hashlib
    order = ("dolly", "crane", "pan", "push_in", "pull_back")
    i = int(hashlib.md5(f"{seed}|{t}".encode("utf-8")).hexdigest(), 16) % len(order)
    for j in range(len(order)):
        m = order[(i + j) % len(order)]
        if m != avoid:
            return m
    return "push_in"


def _ok(p):
    try:
        return Path(p).is_file() and Path(p).suffix.lower() in _IMG_EXT and Path(p).stat().st_size > 500
    except OSError:
        return False


def _landed_candidate(p):
    """Beat still on disk, not a QA frame or vision-check grab."""
    if not _ok(p):
        return False
    n = Path(p).name.lower()
    if "_qa." in n or n.endswith("_qa") or "checkframe" in n:
        return False
    if n.startswith(("chip_", "_gate_", "snippet")):   # 12-31: a credit label / gate grab / snippet frame is never a beat still
        return False
    return True


MAKERS = ("cloudflare", "imagebot", "chatgpt", "gemini", "bing", "grok", "meta", "ideogram", "flux", "copilot", "flow", "koda")


def maker_of(p):
    """owner 2026-12-29 ("if it was AI generated, we should tell the source ... which rung? google flow, three.js, cloudflare"):
    a still landed by the makers names the maker that drew it - from its file or folder name - never just "makers"."""
    ups = []
    for d in list(Path(p).parents)[:4]:   # up to the beat's work folder (makers/<maker>/x.jpg -> work/<bid>/maker_name.txt)
        ups.append(d)
        if d.parent.name == "work": break
    for d in ups:   # the makers walk writes who drew it (conveyor._r_makers)
        try:
            n = (d / "maker_name.txt").read_text(encoding="utf-8").strip()
            if n: return f"makers ({'Cloudflare FLUX' if n.lower() in ('cloudflare', 'flux') else n})"
        except OSError: pass
    low = str(p).replace("\\", "/").lower().rsplit("/makers/", 1)[-1]
    for m in MAKERS:
        if m in low: return f"makers ({'Cloudflare FLUX' if m in ('cloudflare', 'flux') else m.capitalize()})"
    return "makers"


def find_landed_image(job, bid, cfg=None, log=None):
    """One static image already on disk for this beat. -> (path, source_rung) or (None, None)."""
    job = Path(job)
    bid = str(bid)

    flow = job / "build" / "conveyor_flow" / f"{bid}.jpg"
    if _landed_candidate(flow):
        return flow, "flow"

    try:   # owner 2026-12-26: this job's ImageBot webhook batch (imagebot_rung.send_batch), whenever it has landed
        from . import imagebot_rung
        ib = imagebot_rung.batch_picture(cfg, job, bid)
        if ib and _landed_candidate(ib):
            return ib, "imagebot"
    except Exception:
        pass

    # 12-31 (job 20261231_155900): the work folder also holds the source snippet's credit label (chip_*.png), other rungs'
    # rejected renders (stage.jpg, custom_code.jpg) and check frames - the old "first image in the folder" took the label
    # (s5_1 zoomed it for 32 s). Only what a maker wrote counts: the still it recorded, its makers/ folder, its maker.jpg.
    work = job / "build" / "conveyor" / "work" / bid
    if work.is_dir():
        try:
            rec = Path((work / "landed_still.txt").read_text(encoding="utf-8").strip())
            if _landed_candidate(rec):
                return rec, maker_of(rec)
        except (OSError, ValueError):
            pass
        mk = work / "makers"
        if mk.is_dir():
            for p in sorted(mk.rglob("*")):
                if _landed_candidate(p):
                    return p, maker_of(p)
        if _landed_candidate(work / "maker.jpg"):
            return work / "maker.jpg", maker_of(work / "maker.jpg")

    kodagen = job / "assets" / f"{bid}_kodagen.jpg"
    if _landed_candidate(kodagen):
        return kodagen, "koda_image"

    if cfg:
        try:
            from . import stock_exchange
            got = stock_exchange.ready_generated(cfg, job, "long", bid, log or (lambda *_: None))
            if got and _landed_candidate(got[0]):
                return Path(got[0]), "koda_image"
        except Exception:
            pass

    cloud = job / "build" / "conveyor" / "pictures" / f"{bid}_cloud.jpg"
    if _landed_candidate(cloud):
        return cloud, "cloud"

    for root in (
        job / "build" / "conveyor" / "pictures",
        job / "stills",
        job / "assets" / "stills",
        job / "story" / "imagegen",
    ):
        if not root.is_dir():
            continue
        stock_first = []
        other = []
        for p in sorted(root.glob(f"{bid}*")):
            if "_stylized" in p.stem or not _landed_candidate(p):
                continue
            (stock_first if "stock" in p.name.lower() else other).append(p)
        for p in stock_first + other:
            kind = "stock" if "stock" in p.name.lower() else "ai_image"
            return p, kind

    return None, None


def _smooth(fr):
    return f"pow(on/{fr},2)*(3-2*on/{fr})"


def _zoompan(motion, fr):
    # 12-31 (owner: "a barely perceptable push in ... a waste of animation time"): 30 % zoom / 17-20 % of the frame
    # travelled over the beat, up from 12 % / 10 %
    e = _smooth(fr)
    cx, cy = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    if motion == "pull_back":
        return f"1.30-0.30*({e})", cx, cy
    if motion == "pan":
        return "1.20", f"(iw-iw/zoom)*({e})", cy
    if motion == "dolly":
        return f"1.08+0.18*({e})", f"(iw-iw/zoom)*0.5*({e})", cy
    if motion == "crane":   # rises: the frame starts low and lifts to the top
        return "1.20", cx, f"(ih-ih/zoom)*(1-({e}))"
    return f"1+0.30*({e})", cx, cy


# source pixels (on the 3840x2160 frame) each move travels from start to end - see _zoompan
_TRAVEL = {"pan": 640, "crane": 360, "push_in": 443, "pull_back": 443, "dolly": 500}


def render(image, secs, out, motion):
    """ffmpeg zoompan on one input frame -> silent MP4 (1280x720, 30 fps)."""
    exe = media._bin("ffmpeg")
    if not Path(exe).exists() and shutil.which("ffmpeg") is None:
        raise RuntimeError("ffmpeg not on PATH")
    fr = max(1, int(round(float(secs) * 30)))
    motion = motion if motion in _MOTIONS else "push_in"
    scale = "scale=3840:2160:force_original_aspect_ratio=increase,crop=3840:2160"
    if fr >= 12:
        # 2026-12-25 (job 20261225_214614: 21 of 25 beats were animated stills, every one flagged by the smoke scan as stutter
        # 13-97%): zoompan moves in whole source pixels, so a slow move steps on some frames and holds on others. It renders
        # at a few fps - ~2.5 source px of travel per frame - and is blended up to 30 fps, so every output frame moves.
        travel = _TRAVEL.get(motion, 206)
        fps_r = max(2, min(15, int(travel / (2.5 * float(secs)))))
        f_r = -(-fr * fps_r // 30) + 1
        z, x, y = _zoompan(motion, f_r)
        zp = f"zoompan=z='{z}':x='{x}':y='{y}':d={f_r}:s=1280x720:fps={fps_r},framerate=fps=30"
    else:
        z, x, y = _zoompan(motion, fr)
        zp = f"zoompan=z='{z}':x='{x}':y='{y}':d={fr}:s=1280x720:fps=30"
    vf = f"{scale},{zp},scale=out_range=tv,format=yuv420p"
    media.ff("-i", str(image), "-vf", vf, "-frames:v", str(fr), "-c:v", "libx264", "-pix_fmt", "yuv420p",
             "-movflags", "+faststart", str(out), timeout=max(60, fr // 2))
    if not media.ok(out, 0.2):
        raise RuntimeError("ffmpeg zoompan produced no output")


def mate_audio(video_mp4, audio_path, out_mp4):
    """Mux narration onto a silent animated-still clip."""
    media.ff("-i", str(video_mp4), "-i", str(audio_path), "-c:v", "copy", "-c:a", "aac", "-shortest",
             "-movflags", "+faststart", str(out_mp4), timeout=120)
    if not media.ok(out_mp4, 0.2):
        raise RuntimeError("audio mux failed")


def verify(out, secs, *, min_motion=0.6, min_luma=12.0):
    """Phase B (2026-12-19): an animated still is accepted only if it is the slot's length (+-1 frame), 1280x720, actually
    moves (first vs last frame differ) and is not black. -> (ok, info dict)."""
    import subprocess
    import numpy as np
    from . import ffsplice
    info = {"want_frames": max(1, int(round(float(secs) * 30)))}
    o = subprocess.run([media._bin("ffprobe"), "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
                        "stream=width,height,nb_read_packets", "-of", "csv=p=0", str(out)], capture_output=True, text=True, timeout=60).stdout.strip()
    try:
        w, h, n = (int(x) for x in o.split(",")[:3])
    except Exception:
        info["why"] = f"unreadable clip ({o[:60]})"; return False, info
    info.update(w=w, h=h, frames=n)
    if (w, h) != (1280, 720): info["why"] = f"size {w}x{h}, expected 1280x720"; return False, info
    if abs(n - info["want_frames"]) > 1: info["why"] = f"{n} frames, slot needs {info['want_frames']}"; return False, info
    a, b = ffsplice.frame_rgb(out, 0), ffsplice.frame_rgb(out, max(0, n - 1))
    if a is None or b is None: info["why"] = "frames could not be decoded"; return False, info
    info["motion"] = round(float(np.abs(a - b).mean()), 2); info["luma"] = round(float(b.mean()), 1)
    if info["luma"] < min_luma: info["why"] = f"black clip (mean {info['luma']})"; return False, info
    if info["motion"] < min_motion: info["why"] = f"no visible motion (first/last differ {info['motion']})"; return False, info
    info["why"] = "ok"
    return True, info

