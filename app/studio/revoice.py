"""Re-read one Short beat's narration in place (owner 2027-01-01, job 20270101_063244: the Short was voiced before four wrong
facts were caught - "Brazil ... just over eight percent", "Nickel's tenth on the periodic table" - and the editor could only
swap pictures). The new line is read by the video's own narrator and laid into the SAME stretch of the narration track: same
start, same length, so no other beat moves, the music keeps its timings and only this beat's frames are re-cut (captions).
Nothing else is re-rendered or re-voiced (splice only the changed beat).

    line(job, bid, text, cfg, log)   -> the beat's new narration + captions in voice.wav / teaser.json / short plan
    audio(job, cfg, log)             -> the Short's sound rebuilt from voice.wav with its kept music (video copied)
    short_beats(job, fixes, cfg, log) -> both, then ONE editor pass re-cuts the changed beats' frames
"""
import json
import os
import re
import shutil
import time
from pathlib import Path

from . import media

MAX_TEMPO = 1.15    # a new line may be read up to 15% faster to fit its stretch; longer than that is refused, never cut off
TAIL = 0.25         # seconds of quiet kept before the next beat


def _pub(job): return Path(job) / "short" / "public"


def _read_json(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def _write_json(p, d):
    tmp = Path(str(p) + ".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def _narrator(job, cfg):
    """The cfg the video was voiced with (its narrator: state kokoro_voice)."""
    try: st = _read_json(Path(job) / "state.json")
    except (OSError, ValueError): st = {}
    c = dict(cfg)
    if st.get("kokoro_voice"): c["kokoro_voice"] = st["kokoro_voice"]
    return c


def _speak(cfg, text, out, log):
    from . import tts
    ok = tts.try_narration(cfg, [(tts.speakable(tts.ascii_text(text), cfg), str(out))], log, "re-voice", lambda: False)
    if not ok or not media.ok(out): raise RuntimeError("the narrator could not read the new line")


def read_all(job, fixes, cfg, log=print):
    """Every new line read in ONE narrator batch (the nickel re-voice loaded VoiceStudio's 4.6 GB model five times, ~80 s
    each). -> speak(text, out) that hands back the line already read."""
    import shutil, tempfile
    from . import tts
    wd = Path(tempfile.mkdtemp(prefix="revoice_", dir=str(Path(job) / "short" / "voice") if (Path(job) / "short" / "voice").is_dir() else None))
    made = {text: wd / f"{bid}.wav" for bid, text in fixes.items()}
    items = [(tts.speakable(tts.ascii_text(t), cfg), str(o)) for t, o in made.items()]
    ok = tts.try_narration(_narrator(job, cfg), items, log, "re-voice", lambda: False)
    if not ok: raise RuntimeError("the narrator could not read the new lines")

    def speak(text, out):
        src = made.get(text)
        if src is None or not media.ok(src): raise RuntimeError("the narrator could not read the new line")
        shutil.copy2(src, out)
    return speak


def _words(wav, text):
    from . import captions
    return [[w, round(float(a), 3), round(float(b), 3)] for w, a, b in captions.word_times(wav, text)]


def fit(clip, room, work):
    """clip trimmed of lead/trail quiet, sped up (<= MAX_TEMPO) only when it would not fit in room seconds. -> (wav, tempo)."""
    work = Path(work); work.mkdir(parents=True, exist_ok=True)
    trim = work / "trim.wav"
    media.ff("-i", clip, "-af", "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.05,"
             "areverse,silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.05,areverse",
             "-ar", 48000, "-ac", 2, trim, timeout=300)
    d = media.dur(trim) or 0.0
    if d <= 0: raise RuntimeError("the new reading is empty")
    if d <= room: return trim, 1.0
    tempo = d / room
    if tempo > MAX_TEMPO:
        raise ValueError(f"the new line reads {d:.1f}s; the beat has room for {room:.1f}s (more than {int((MAX_TEMPO - 1) * 100)}% "
                         "faster would sound rushed) - shorten the line")
    out = work / "fit.wav"
    media.ff("-i", trim, "-af", f"atempo={tempo:.4f}", "-ar", 48000, "-ac", 2, out, timeout=300)
    return out, tempo


def lay(voice, clip, at, span_end, out):
    """voice.wav with [at, span_end) replaced by clip (padded with quiet to exactly span_end); everything else untouched."""
    total = media.dur(voice)
    fc = (f"[0:a]atrim=0:{at:.4f},asetpts=PTS-STARTPTS[a0];"
          f"[1:a]aresample=48000,apad,atrim=0:{span_end - at:.4f},asetpts=PTS-STARTPTS[a1];"
          f"[0:a]atrim=start={span_end:.4f},asetpts=PTS-STARTPTS[a2];[a0][a1][a2]concat=n=3:v=0:a=1[a]")
    media.ff("-i", voice, "-i", clip, "-filter_complex", fc, "-map", "[a]", "-ar", 48000, "-ac", 2, out, timeout=600)
    got = media.dur(out)
    if abs(got - total) > 0.05: raise RuntimeError(f"narration track came out {got:.3f}s, was {total:.3f}s")
    return out


def line(job, bid, text, cfg, log=print, speak=None):
    """The beat's narration read again as `text`, in place. -> {"bid", "secs", "tempo", "was"}. Backs up what it changes."""
    job = Path(job); pub = _pub(job); text = re.sub(r"\s+", " ", str(text)).strip()
    if not text: raise ValueError("the new line is empty")
    tz = _read_json(pub / "teaser.json")
    i = next((n for n, b in enumerate(tz["beats"]) if b["id"] == bid), None)
    if i is None: raise KeyError(f"no beat {bid} in this Short")
    b = tz["beats"][i]
    start = float(b["start"])
    end = float(tz["beats"][i + 1]["start"]) if i + 1 < len(tz["beats"]) else float(tz["total"])
    lead = float(b["words"][0][1]) if b.get("words") else 0.0
    room = end - start - lead - TAIL
    work = job / "short" / "voice" / f"fix_{bid}_{int(time.time())}"; work.mkdir(parents=True, exist_ok=True)
    raw = work / "read.wav"
    (speak or (lambda t, o: _speak(_narrator(job, cfg), t, o, log)))(text, raw)
    clip, tempo = fit(raw, room, work)
    words = [[w, round(a + lead, 3), round(e + lead, 3)] for w, a, e in _words(clip, text)]
    stamp = time.strftime("%Y%m%d_%H%M%S")
    voice = pub / str(tz.get("audio") or "voice.wav")
    shutil.copy2(voice, work / f"voice_before_{stamp}.wav")
    new = lay(voice, clip, start + lead, end, work / "voice_new.wav")
    was = " ".join(w[0] for w in b.get("words") or [])
    for name in ("teaser.json", "teaser_ff_nocap.json"):
        f = pub / name
        if not f.is_file(): continue
        d = _read_json(f); shutil.copy2(f, work / f"{name}.before")
        for x in d.get("beats") or []:
            if x.get("id") == bid and "words" in x: x["words"] = words
        _write_json(f, d)
    shutil.copy2(new, voice)
    pf = job / "short" / "plan.json"
    try:
        p = _read_json(pf); shutil.copy2(pf, work / "plan.json.before")
        for s in p.get("sections") or []:
            if s.get("id") == bid: s["vo"] = text
        _write_json(pf, p)
    except (OSError, ValueError) as e:
        log(f"  re-voice {bid}: short plan not updated ({str(e)[:80]})")
    log(f"  re-voice {bid}: new line read in {media.dur(clip):.1f}s" + (f" ({tempo:.2f}x to fit)" if tempo > 1.0 else "")
        + f", laid at {start + lead:.2f}s in the narration; nothing else moved")
    return {"bid": bid, "secs": round(media.dur(clip), 2), "tempo": round(tempo, 3), "was": was, "work": str(work)}


def _output(job):
    from .pipeline import Job
    p = Job(job).state.get("short_output")
    if not p or not Path(p).is_file(): raise RuntimeError("this job has no finished Short")
    return Path(p)


def audio(job, cfg, log=print):
    """The Short's sound rebuilt from the narration track with its own kept music; the picture is copied unchanged."""
    from . import music
    job = Path(job); out = _output(job); pub = _pub(job)
    tz = _read_json(pub / "teaser.json")
    voice = pub / str(tz.get("audio") or "voice.wav")
    prev = out.with_name(out.stem + f".before_revoice_{time.strftime('%Y%m%d_%H%M%S')}.mp4")
    shutil.copy2(out, prev)
    tmp = out.with_name(out.stem + ".revoice_tmp.mp4")
    try:
        media.ff("-i", out, "-i", voice, "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                 "-t", f"{media.dur(out):.3f}", "-movflags", "+faststart", tmp, timeout=1800)
        os.replace(tmp, out)
        music.mix(out, cfg, log, music.hook_secs_short(job), seed=job.name, kind="short", timeline=pub / "teaser.json")
        if abs(media.dur(out) - media.dur(prev)) > 0.1: raise RuntimeError("the Short's length changed")
    except Exception:
        shutil.copy2(prev, out); tmp.unlink(missing_ok=True)
        raise
    log(f"  re-voice: the Short's sound rebuilt from the new narration with its kept music (before: {prev.name})")
    return out


def short_beats(job, fixes, cfg, log=print, speak=None):
    """fixes = {bid: new text}. Each line re-read in place, the sound rebuilt once, then ONE editor pass re-cuts only those
    beats' frames (their captions) with the pictures they already show. -> [line() results]"""
    from . import edit, review, gpu_lock
    job = Path(job)
    if speak is None and len(fixes) > 1:
        speak = read_all(job, fixes, cfg, log)   # 01-01: one narrator load for every line (it was ~80 s per line)
    done = [line(job, bid, text, cfg, log, speak) for bid, text in fixes.items()]
    with gpu_lock.holder(desc=f"re-voice:{job.name}:{len(done)} beat(s)"):
        audio(job, cfg, log)
        recut(job, [r["bid"] for r in done], cfg, log)
    return done


def recut(job, bids, cfg, log=print):
    """Re-cut these Short beats' frames (captions) with the pictures they already show, in ONE editor pass.
    Owner 2027-01-01 (nickel): a job with both outputs edits the one in state 'edit_target'; the explainer splice had left it
    'long', so open_beat looked for b0 in the explainer and raised. The Short is set as the target for this pass and the
    previous target is put back after."""
    from . import edit
    from .pipeline import Job
    job = Path(job); j = Job(job); was = j.state.get("edit_target")
    j.save(edit_target="short")
    try:
        batch = []
        for bid in bids:
            rv = edit.open_beat(job, bid, cfg, log)
            cur = list(((rv.get("beats") or {}).get(bid) or {}).get("current") or [])
            if cur: batch.append((bid, cur, "auto"))
        if batch: edit.apply_batch(job, batch, cfg, log)
    finally:
        if was and was != "short": Job(job).save(edit_target=was)
    return len(bids)
