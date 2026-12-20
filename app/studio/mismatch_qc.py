"""Phase B (2026-12-19) vision-narration mismatch QC (horses job 20261219_004047: pictures that did not match what was said).
After assembly the local vision model looks at the middle frame of every beat of the FINISHED video and scores it against the
words spoken over it (the conveyor's own judge, conveyor._check). A beat scoring 0/3 is a mismatch: recorded as mismatch_open,
planted in the revisit queue (class vision_mismatch) for the beat editor / smoke repair. Bounded by the caller's stop()
(pipeline.PostStage budget). Never raises; a vision outage leaves beats unchecked, never passed."""
import json, time
from pathlib import Path
from . import media


def _units(job, k, tz):
    from . import edit
    return edit.short_frames(tz)[0] if k == "short" else edit._frames_of(tz)[0]


def _said(tz, a_s, e_s):
    out = []
    for b in tz.get("beats", []):
        st = float(b.get("start", 0))
        for w in b.get("words", []) or []:
            if len(w) > 1 and a_s <= st + float(w[1]) < e_s: out.append(str(w[0]))
    return " ".join(out)


def run(cfg, job, log=print, stop=lambda: False, *, per_beat_s=25.0, fps=30):
    """-> {video name: [{"bid", "score", "seen", "said"}]} mismatches. Writes qc/mismatch.json and state mismatch_open."""
    from . import conveyor, revisit
    job = Path(job); res, checked, unchecked = {}, 0, 0
    qd = job / "qc" / "mismatch"; qd.mkdir(parents=True, exist_ok=True)
    for mp4 in sorted((job / "output").glob("*.mp4")):
        k = "short" if "short" in mp4.stem.lower() else "long"
        tj = job / ("short" if k == "short" else "build") / "public" / "teaser.json"
        if not tj.exists() or stop(): continue
        tz = json.loads(tj.read_text(encoding="utf-8"))
        for bid, a, e in _units(job, k, tz):
            if stop(): break
            said = _said(tz, a / fps, e / fps)
            if len(said.split()) < 4 or e - a < fps: continue   # nothing (much) said: no claim to check against
            img = qd / f"{k}_{bid}.jpg"
            try: media.ff("-ss", f"{(a + e) / 2 / fps:.3f}", "-i", mp4, "-frames:v", 1, "-vf", "scale=960:-2", img, timeout=60)
            except Exception: unchecked += 1; continue
            m = {}
            ok, why = conveyor._check(cfg, img, said, "", time.time() + per_beat_s, False, lambda *_: None, need=1, meta=m)
            if m.get("unverified") or "score" not in m: unchecked += 1; continue
            checked += 1
            if int(m.get("score") or 0) == 0:
                rec = {"bid": bid, "score": 0, "seen": m.get("seen", ""), "said": said[:200]}
                res.setdefault(mp4.name, []).append(rec)
                log(f"  mismatch {k} {bid}: shows '{rec['seen'][:80]}' while saying '{said[:80]}'")
                try: revisit.plant(job, beat_id=bid, stage="post_qc", rung="mismatch_qc", failure_class="vision_mismatch",
                                   reason=f"shows {rec['seen'][:120]}")
                except Exception: pass
    (job / "qc" / "mismatch.json").write_text(json.dumps({"checked": checked, "unchecked": unchecked, "mismatch": res}, indent=1,
                                                         ensure_ascii=False), encoding="utf-8")
    try:
        from .pipeline import Job
        Job(job).save(mismatch_open=res)
    except Exception: pass
    n = sum(len(v) for v in res.values())
    log(f"Mismatch QC: {checked} beat(s) checked, {n} mismatch(es), {unchecked} unchecked (vision unavailable)")
    return res
