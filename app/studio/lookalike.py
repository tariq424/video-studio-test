"""No AI lookalikes of real people (owner 2026-12-04: real people come from the source, never an AI drawing of them).

2026-12-06, AI reckoning explainer: 14 of its 16 Flow pictures were "Photorealistic image of Michael Cembalest ... Daron
Acemoglu ... Alexandr Wang" - the scene prompts named the real people, and the job was built before director.py's
flow_no_source_people check was loaded. That check stops it at the prompt now; this is the net under it, run by
beat_smoke.guard on every render and splice: a Flow picture whose prompt named a person of the story's cast is replaced by
a still of the SOURCE at the moment its line is about (source_visuals.still_of_source), credited, so the shot keeps its
camera moves and shows the real people."""
import json
import re
import shutil
from pathlib import Path


def _cast(job):
    try: cast = json.loads((Path(job) / "story_facts.json").read_text(encoding="utf-8")).get("cast") or []
    except (OSError, ValueError, AttributeError): cast = []
    names = set()
    for c in cast:
        n = " ".join(str((c or {}).get("role") or "").split()) if isinstance(c, dict) else ""
        if len(n.split()) < 2 or not n[:1].isupper(): continue
        names.add(n)
        if len(n.split()[-1]) >= 4: names.add(n.split()[-1])
    return sorted(names, key=len, reverse=True)


def flagged(job):
    """{Flow beat id: (the person named, its narration)} for every Flow scene whose prompt named a person of the cast."""
    from . import people
    if people.renditions_ok():
        return {}   # owner 2026-12-10: AI renditions of real people are allowed (within YouTube rules) - nothing to swap
    names = _cast(job)
    if not names: return {}
    out = {}
    for sub in ("flow_batch", "asset_bible"):
        try: beats = json.loads((Path(job) / "build" / sub / "batch.json").read_text(encoding="utf-8")).get("beats") or []
        except (OSError, ValueError, AttributeError): continue
        for b in beats:
            p = str(b.get("prompt") or "")
            who = next((n for n in names if re.search(r"\b" + re.escape(n) + r"\b", p, re.I)), None)
            if who and b.get("id"): out[str(b["id"])] = (who, str(b.get("narration") or ""))
    return out


def _bid(src):
    """The Flow beat a file was made for: s1_2_pic.jpg, s2_7_shaded_v2.mp4, explainer_s3_1_pic.jpg (a Short's cutaway copy)
    -> s1_2 / s2_7 / s3_1; a bible picture -> its id."""
    stem = Path(str(src)).stem
    m = re.search(r"(?:^|_)(s\d+_\d+)(?=_|$)", stem)
    return m.group(1) if m else re.sub(r"_(pic|still)$", "", stem)


def fix(data, pub, job, log=print, done=None, cfg=None):
    """Swap every Flow lookalike picture in a Teaser timeline for a source still of its moment. -> pictures swapped."""
    done = done if done is not None else []
    pub, job = Path(pub), Path(job)
    bad = flagged(job)
    if not bad: return 0
    made, n = {}, 0
    for b in data.get("beats") or []:
        for bg in b.get("bgs") or []:
            if bg.get("type") not in ("image", "video") or bg.get("user") or str(bg.get("tag") or "").upper().startswith("SOURCE"): continue
            bid = _bid(bg.get("src"))
            if bid not in bad: continue
            if bid not in made:
                made[bid] = None
                try:
                    from . import source_visuals, config
                    work = job / "build" / "director" / bid; work.mkdir(parents=True, exist_ok=True)
                    got = source_visuals.still_of_source(cfg or config.load(), job, {"id": bid, "vo": bad[bid][1]},
                                                         work / "lookalike_source.jpg", log)
                    if got:
                        dest = pub / "img" / f"{bid}_source.jpg"; dest.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(got[0], dest)
                        made[bid] = (str(dest.relative_to(pub)).replace("\\", "/"), got[1], got[2])
                except Exception as e:
                    log(f"  lookalike {bid}: no source still ({type(e).__name__}: {str(e)[:100]})")
            if not made[bid]: continue
            src, t, credit = made[bid]
            bg.update(type="image", src=src, tag=f"SOURCE · {credit[:40]}", timestamp=t)
            for k in ("cam", "rate", "start", "freezeAt", "punch", "loop", "fit", "aspect"): bg.pop(k, None)   # a clip -> a still
            n += 1
            done.append((b.get("id"), "ai-lookalike", f"Flow picture of {bad[bid][0]} ({bid}) -> a still of the source at {t:.0f}s"))
    if n: log(f"  no AI lookalikes: {n} shot(s) of {len([m for m in made.values() if m])} Flow picture(s) of real people now show the source")
    return n
