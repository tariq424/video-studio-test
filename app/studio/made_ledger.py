"""What made each beat's picture and how long it took (owner 2026-12-21: "instead of: Made by: WanGP still say: Made by: WanGP
still; took 30 secs"). One small file per job, job/made_by.json = {kind: {beat id: {"by": plain words, "took": seconds}}}.
Written where the picture is made or replaced (Short director, smoke repair, beat editor splice); read by the scrubber."""
import json
import threading
from pathlib import Path

_LOCK = threading.Lock()


def _file(job):
    return Path(job) / "made_by.json"


def read(job):
    try:
        d = json.loads(_file(job).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def note(job, kind, bid, by, took=None):
    """Record what made beat `bid` of the `kind` video ("short" / "long" / "explainer"). Never raises."""
    try:
        with _LOCK:
            d = read(job)
            rec = {"by": str(by or "")[:200]}
            if took is not None:
                rec["took"] = round(max(0.0, float(took)), 1)
            d.setdefault(str(kind), {})[str(bid)] = rec
            tmp = _file(job).with_suffix(".tmp")
            tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
            tmp.replace(_file(job))
    except Exception:
        pass


def get(job, kind, bid):
    d = read(job)
    for k in ([kind] + (["long", "explainer"] if kind in ("long", "explainer") else [])):
        rec = (d.get(k) or {}).get(str(bid))
        if rec: return rec
    return None


def secs_text(took):
    """30.4 -> "30 secs"; 95 -> "1 min 35 secs"."""
    try: s = int(round(float(took)))
    except (TypeError, ValueError): return ""
    if s < 60: return f"{s} sec" + ("" if s == 1 else "s")
    m, s = divmod(s, 60)
    return f"{m} min" + (f" {s} secs" if s else "")


WORDS = {"motion": "Motion graphics", "blender": "STAGE / Blender 3D scene", "threejs": "three.js 3D diorama", "unreal": "Unreal render",
         "studio3d": "3D studio render", "physics": "Physics simulation", "physics_react": "Physics simulation", "stock": "Stock footage",
         "source": "Source clip", "archive": "Archive footage", "flow_batch": "Google Flow still", "grok": "Grok video",
         "ai_image": "AI image", "chatgpt_chain": "ChatGPT image", "video": "AI video", "cloud": "Cloud still", "marble": "Marble 3D world",
         "local_i2v_own_frame": "Local image-to-video", "wangp": "WanGP still", "static_image": "Still picture", "imagebot": "ImageBot image",
         "meta_chain": "Meta image -> video", "stylized": "Stylized drawing", "illustration": "Illustration", "animated_still": "Animated still",
         "hyperframes": "HyperFrames motion graphic", "whiteboard": "Whiteboard drawing", "card": "Text card", "snapshot": "Snapshot",
         "koda": "Koda clip", "makers": "AI picture", "pattern": "Animated still", "photo": "Real photo", "flow_batch_short": "Google Flow still"}


def words(rung):
    r = str(rung or "card")
    return WORDS.get(r, r.replace("_", " ").capitalize())
