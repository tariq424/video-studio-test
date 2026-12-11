"""The exact prompt that made each beat's picture (owner 2026-12-11: "For every single visual generated, I want the exact prompt
that created it printed in the timeline logs. If I click a beat, I should see the prompt that made the image or video").

rung_walk.climb opens a record before each rung; whatever that rung sends to an engine (an image prompt, a Flow scene, a
Grok prompt, a 3D brief, a motion spec, a stock search, the source moment) is noted here by the engine call itself. When the rung
fires, climb prints it under the beat and keeps it for provenance.json and the beat panel. A ContextVar, so the rung's timer
thread (rung_guard.timed) and parallel beats each see their own record."""
import contextvars
import threading

_REC = contextvars.ContextVar("made_with", default=None)
_LOCK = threading.Lock()
_BY_BEAT = {}   # (job, beat) -> text, until provenance takes it


def begin():
    """A fresh record for one rung attempt."""
    _REC.set([])


def note(engine, prompt):
    """Record what an engine was sent. Outside a rung walk it does nothing."""
    rec = _REC.get()
    if rec is None or prompt is None:
        return
    text = " ".join(str(prompt).split())
    if text and (engine, text) not in rec:
        rec.append((str(engine), text))


def take():
    """-> the record's text ('' when nothing was noted) and closes it."""
    rec = _REC.get() or []
    _REC.set(None)
    return text_of(rec)


def text_of(rec):
    return " || ".join(f"[{e}] {p}" for e, p in rec)


def keep(beat, text, job=None):
    if not text:
        return
    with _LOCK:
        _BY_BEAT[(str(job or ""), str(beat))] = text


def pop(beat, job=None):
    with _LOCK:
        return _BY_BEAT.pop((str(job or ""), str(beat)), None) or _BY_BEAT.pop(("", str(beat)), None) or ""


def run_in_copy(fn):
    """fn wrapped to run in a copy of the caller's context (for a thread the rung starts)."""
    ctx = contextvars.copy_context()
    return lambda *a, **k: ctx.run(fn, *a, **k)
