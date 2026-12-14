"""The court-artist / stylized fallback (owner 2026-12-14): "The pipeline must keep trying different visual mediums before giving
up to a card."

When stock and the photoreal AI pictures have all failed, a beat is not given up: after the STAGE 3D scene, the free picture
makers are asked once more for a STYLIZED picture of the same shot - a period woodcut / engraving for a historical scene, a
courtroom-artist pastel sketch for people, an editorial ink-and-wash illustration for anything else. A stylized picture does
not have to pass for a photograph, so it fills beats no real photo could.

Every video kind uses it: the explainer conveyor ("stylized" rung, before the card), and the shared ladder (Shorts, QC repairs)
through qc_repair.RUNGS. A historical beat tries it BEFORE the STAGE scene (a woodcut of 1850 reads better than a 3D blueprint).
Settings: stylized_on (true), stylized_makers (the free makers: cloudflare, hf, bing, chatgpt, grok, meta).
"""
import re
import shutil
from pathlib import Path

MAKERS = ["cloudflare", "hf", "bing", "chatgpt", "grok", "meta"]   # free only (ladder stays free); never Flow prompt by prompt

HISTORIC = re.compile(
    r"\b(1[0-8]\d\d|19[0-3]\d)s?\b|\b(\d{1,2}(st|nd|rd|th)[- ]century|ancient|medieval|middle ages|renaissance|victorian|"
    r"colonial|empire|emperor|pharaoh|dynasty|kingdom|king|queen|tsar|czar|sultan|caliph|samurai|shogun|knight|crusade|"
    r"civil war|world war|revolution(ary)? war|napoleon|roman|romans|greek antiquity|viking|pilgrims?|founding fathers|"
    r"18th|19th|17th|16th|bronze age|iron age|stone age|prehistoric|antiquity|biblical)\b", re.I)
PEOPLE = re.compile(r"\b(man|men|woman|women|people|crowd|person|soldiers?|judge|jury|officials?|leaders?|president|minister|"
                    r"workers?|farmers?|children|family|families|politicians?|protesters?|officers?|crew|passengers?)\b", re.I)

STYLES = {
    "woodcut": ("A hand-carved woodcut print in the manner of a 19th-century newspaper engraving: bold black linework, cross-hatched "
                "shading, aged cream paper, period-accurate clothing, buildings and objects, no modern items"),
    "court": ("A courtroom-artist sketch in pastel and pencil on toned paper: loose confident strokes, faces only loosely suggested, "
              "warm muted colours, the room and the people's gestures clear"),
    "editorial": ("An editorial ink-and-watercolour illustration for a serious news magazine: clean ink lines, muted washes, "
                  "simple strong composition, clearly showing the subject"),
}
NO_TEXT = " No words, letters, numbers, captions, signs or logos anywhere in the picture."


def historical(*texts):
    return bool(HISTORIC.search(" ".join(str(t or "") for t in texts)))


def style_of(shot, vo=""):
    if historical(shot, vo): return "woodcut"
    return "court" if PEOPLE.search(f"{shot} {vo}") else "editorial"


def prompt(shot, vo=""):
    """The stylized prompt for a shot: style first (so no maker drifts back to a photograph), then the shot itself."""
    st = style_of(shot, vo)
    subject = " ".join(str(shot or vo or "").split())[:700]
    return f"{STYLES[st]}. The picture shows: {subject}.{NO_TEXT}", st


def make(cfg, shot, vo, out, key, log=print, aspect="16:9"):
    """One stylized still of the shot -> (path, style, site) or (None, style, why). Never raises (cancel aside)."""
    p, st = prompt(shot, vo)
    if not (cfg or {}).get("stylized_on", True): return None, st, "stylized fallback off (stylized_on)"
    from . import imagegen
    c = dict(cfg or {}, imagegen_providers=list((cfg or {}).get("stylized_makers") or MAKERS), imagegen_per_beat=1)
    sd = Path(out).parent / "stylized_gen"; sd.mkdir(parents=True, exist_ok=True)
    try:
        img, site, _ = imagegen.generate(c, str(sd), {"id": key, "vo": vo or shot, "described_prompt": p, "stylized": True}, key, log, aspect=aspect)
    except RuntimeError:
        raise
    except Exception as e:
        return None, st, f"stylized maker failed ({type(e).__name__}: {str(e)[:100]})"
    if not img or not Path(img).is_file(): return None, st, "no maker made a stylized picture"
    shutil.copyfile(img, out)
    log(f"    stylized ({st}) picture by {site}")
    return Path(out), st, site
