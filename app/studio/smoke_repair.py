"""Smoke-flag auto-splice (2026-12-16, job 20261215_232549: the Short shipped with smoke flags on b1-b5 and the explainer with a
1.2 s held frame on s2; the scan only listed them for the beat editor).

After the smoke scan, each flagged beat whose bug is about the PICTURE (a repeat, a flash, a held frame, a black or empty
stretch) is re-made from media already on disk: a picture from this job's pool that nothing on screen shows yet, given a
rigid camera move, spliced through the beat editor (edit.apply_batch: one pass, one undo step). No new fetches, no AI calls.
A short budget; then only the repaired beats are scanned again. Beats it cannot fix stay in smoke_open for the editor.
Settings: smoke_repair_on (true), smoke_repair_max (6 beats per video), smoke_repair_budget_s (600)."""
import json
import time
from pathlib import Path

# bugs a different picture fixes; the rest (audio, crops, cards, source cuts) are left for the editor
REPAIRABLE = {"same-picture", "empty-beat", "held-frame", "still-as-clip", "camera-hold", "flash", "black-hole",
              "dark-stretch", "held-clip", "recovered-still"}
MOVES = (["push", "pan-lr"], ["pull", "tilt-down"], ["dolly", "pan-rl"], ["low-angle", "push"])


def repairable(flags):
    """{beat: [bug or (bug, detail) or {"bug": ...}]} -> [beat ids with at least one picture bug], in order."""
    out = []
    for bid, fs in (flags or {}).items():
        codes = {f[0] if isinstance(f, (list, tuple)) else (f.get("bug") if isinstance(f, dict) else f) for f in fs or []}
        if codes & REPAIRABLE and bid != "end": out.append(bid)
    return out


def _said_words(b):
    from . import short_variety as sv
    return {sv._stem(w) for w in sv._words(str(b.get("vo") or b.get("text") or "").split())}


def pick(data, job, pub, bid, used):
    """A pool picture (image first) that no beat shows yet, best word match with the beat. -> pool item or None."""
    from . import legal_gate, short_variety as sv
    b = next((x for x in data.get("beats") or [] if x.get("id") == bid), None)
    if b is None: return None
    said = _said_words(b)
    pool = [it for it in legal_gate._extra_pool(data, job, pub)
            if sv._dest(it, pub) not in used and (Path(it["root"]) / it["src"]).is_file()]
    if not pool: return None
    return max(pool, key=lambda it: (it["type"] == "image", it.get("beat") == bid, len(it["words"] & said)))


def _moving(cfg, pub, item, b, secs, k, log):
    """The picture as a rigid camera-move clip (absolute path), or the picture itself when no move renders."""
    from . import legal_gate, short_variety as sv
    src = sv._place(item, pub)
    if item["type"] != "image": return Path(pub) / src
    cb = legal_gate._framed(cfg, pub, log)({"type": "image", "src": src, "tag": item.get("tag") or "GENERATED", "from": 0},
                                           b, secs, MOVES[k % len(MOVES)])
    return Path(pub) / cb["src"]


def _edit_id(job, k, bid):
    """Smoke beat id (timeline) -> beat-editor id. Shorts: the same. Explainer: the one slot of that beat, else None."""
    if k == "short": return bid
    from . import edit
    slots = [x for x in edit.long_layout(job) if x.get("beat") == bid]
    return slots[0]["id"] if len(slots) == 1 else None


def repair(job, cfg, log=print, stop=lambda: False):
    """Re-splice the picture-bug beats of every output video. -> {video name: [beats still flagged]} (the new smoke_open)."""
    from . import edit, review, gpu_lock, beat_smoke, short_variety as sv
    from .pipeline import Job
    job = Path(job); st = Job(job).state
    smoke = dict(st.get("smoke_open") or {})
    if not cfg.get("smoke_repair_on", True) or not smoke: return smoke
    deadline = time.monotonic() + float(cfg.get("smoke_repair_budget_s", 600))
    cap = int(cfg.get("smoke_repair_max", 6))
    before = st.get("edit_target")
    for name, flagged in list(smoke.items()):
        if stop() or time.monotonic() > deadline: break
        k = "short" if "short" in name.lower() else "long"
        pub = job / ("short" if k == "short" else "build") / "public"
        tj = pub / "teaser.json"; mp4 = job / "output" / name
        flags = flagged if isinstance(flagged, dict) else {bid: [] for bid in flagged}
        bids = repairable(flags) if isinstance(flagged, dict) else list(flagged)
        try:
            if not isinstance(flagged, dict):   # pipeline keeps only beat ids: measure again to know which bugs
                full = beat_smoke.scan(mp4, json.loads(tj.read_text(encoding="utf-8")), log, only=set(bids), report=False)
                bids = repairable(full)
        except Exception as e:
            log(f"  smoke repair {name}: re-scan failed ({str(e)[:120]}); trying every flagged beat")
        bids = bids[:cap]
        if not bids or not tj.exists() or not mp4.exists(): continue
        try:
            Job(job).save(edit_target="short" if k == "short" else "long")
            ek = edit.kind(job)
            if (ek == "short") != (k == "short"):
                log(f"  smoke repair {name}: the editor has no {k} here; left for the beat editor"); continue
            data = json.loads(tj.read_text(encoding="utf-8"))
            from . import legal_gate
            used = legal_gate._on_screen(data)
            ws = edit.workspace(job, ek); batch, done = [], []
            for n, bid in enumerate(bids):
                if stop() or time.monotonic() > deadline: log("  smoke repair: budget spent"); break
                eid = _edit_id(job, k, bid)
                if not eid:
                    log(f"  smoke repair {bid}: the beat spans several editor slots; left for the beat editor"); continue
                item = pick(data, job, pub, bid, used)
                if not item:
                    log(f"  smoke repair {bid}: no unused picture on disk; left for the beat editor"); continue
                b = next(x for x in data["beats"] if x.get("id") == bid)
                rv = edit.open_beat(job, eid, cfg, log)
                secs = float((((rv or {}).get("beats") or {}).get(eid) or {}).get("secs") or b.get("dur") or 4.0)
                clip = _moving(cfg, pub, item, b, secs, n, log)
                used.add(sv._dest(item, pub))
                batch.append((eid, [review.supply(ws, eid, str(clip), "GENERATED", cfg, log)], "auto"))
                done.append(bid)
                log(f"  smoke repair {bid}: {Path(item['src']).name} ({item['kind']}) with a camera move")
            if batch:
                with gpu_lock.holder(desc=f"smoke-repair:{job.name}:{len(batch)} beat(s)"):
                    edit.apply_batch(job, batch, cfg, log)
                left = beat_smoke.scan(mp4, json.loads(tj.read_text(encoding="utf-8")), log, only=set(done))
                rest = [x for x in (flags if isinstance(flagged, dict) else flagged) if x not in done]
                smoke[name] = sorted(set(rest) | set(left))
                log(f"  smoke repair {name}: {len(done)} beat(s) re-spliced, {len(left)} still flagged after the re-scan")
        except Exception as e:
            if str(e) == "cancelled" or type(e).__name__ == "Paused": raise
            log(f"  smoke repair {name} skipped ({type(e).__name__}: {str(e)[:200]})")
        finally:
            Job(job).save(edit_target=before or "short")
    smoke = {k2: v for k2, v in smoke.items() if v}
    Job(job).save(smoke_open=smoke)
    return smoke
