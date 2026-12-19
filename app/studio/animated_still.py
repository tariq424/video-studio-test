"""Eased zoompan motion on one landed still (no image generation). Used by the conveyor animated_still rung."""
import re
import shutil
from pathlib import Path

from . import media

_IMG_EXT = {".jpg", ".jpeg", ".png", ".webp"}
_MOTIONS = ("push_in", "pull_back", "pan", "dolly", "crane")


def pick_motion(text):
    """Deterministic motion from shot + narration context."""
    t = str(text or "").lower()
    if re.search(r"\b(pull\s*back|pull away|zoom\s*out|reveal|widen)\b", t):
        return "pull_back"
    if re.search(r"\b(pan|across|left to right|right to left|horizontal|skyline|horizon)\b", t):
        return "pan"
    if re.search(r"\b(dolly|tracking|track along|drift)\b", t):
        return "dolly"
    if re.search(r"\b(crane|rising|rise up|aerial|overhead|bird.?s eye|looking down)\b", t):
        return "crane"
    if re.search(r"\b(push\s*in|zoom\s*in|closer|close[- ]?up)\b", t):
        return "push_in"
    return "push_in"


def _ok(p):
    try:
        return Path(p).is_file() and Path(p).suffix.lower() in _IMG_EXT and Path(p).stat().st_size > 500
    except OSError:
        return False


def find_landed_image(job, bid, cfg=None, log=None):
    """One static image already on disk for this beat. -> (path, source_rung) or (None, None)."""
    job = Path(job)
    bid = str(bid)

    flow = job / "build" / "conveyor_flow" / f"{bid}.jpg"
    if _ok(flow):
        return flow, "flow"

    cloud = job / "build" / "conveyor" / "pictures" / f"{bid}_cloud.jpg"
    if _ok(cloud):
        return cloud, "cloud"

    kodagen = job / "assets" / f"{bid}_kodagen.jpg"
    if _ok(kodagen):
        return kodagen, "koda_image"

    if cfg:
        try:
            from . import stock_exchange
            got = stock_exchange.ready_generated(cfg, job, "long", bid, log or (lambda *_: None))
            if got and _ok(got[0]):
                return Path(got[0]), "koda_image"
        except Exception:
            pass

    work = job / "build" / "conveyor" / "work" / bid
    if work.is_dir():
        for root in sorted([work, work / "makers"]):
            if not root.is_dir():
                continue
            for p in sorted(root.iterdir()):
                if _ok(p):
                    return p, "makers"

    for root in (
        job / "build" / "conveyor" / "pictures",
        job / "stills",
        job / "assets" / "stills",
        job / "story" / "imagegen",
    ):
        if not root.is_dir():
            continue
        for p in sorted(root.glob(f"{bid}*")):
            if "_stylized" in p.stem:
                continue
            if _ok(p):
                kind = "stock" if "stock" in p.name.lower() else "ai_image"
                return p, kind

    return None, None


def _smooth(fr):
    return f"pow(on/{fr},2)*(3-2*on/{fr})"


def _zoompan(motion, fr):
    e = _smooth(fr)
    cx, cy = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    if motion == "pull_back":
        return f"1.12-0.12*({e})", cx, cy
    if motion == "pan":
        return "1.10", f"(iw-iw/zoom)*({e})", cy
    if motion == "dolly":
        return f"1.05+0.1*({e})", f"(iw-iw/zoom)*0.12*({e})", cy
    if motion == "crane":
        return "1.10", cx, f"(ih-ih/zoom)*({e})"
    return f"1+0.12*({e})", cx, cy


def render(image, secs, out, motion):
    """ffmpeg zoompan on one input frame -> silent MP4 (1280x720, 30 fps)."""
    exe = media._bin("ffmpeg")
    if not Path(exe).exists() and shutil.which("ffmpeg") is None:
        raise RuntimeError("ffmpeg not on PATH")
    fr = max(1, int(round(float(secs) * 30)))
    motion = motion if motion in _MOTIONS else "push_in"
    z, x, y = _zoompan(motion, fr)
    scale = "scale=3840:2160:force_original_aspect_ratio=increase,crop=3840:2160"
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