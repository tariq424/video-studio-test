"""Hook gate (Tariq 2026-12-20, HOOK-DEFECT on job 20261220_014200: "the hook is very weak. no attention getting loud music
drums etc. narration starts as if someone was watching already and we are in the middle of the reel").

What went wrong there (from the job record): the commentary step's "Interestingly ... Our take: ..." line was ordered in front
of the hook line (place_commentary_before_the_joke puts every beat's comment first - the opener too), the cold open was
dropped because a stock-first job had no stills for it, and the hook music was the quiet "tense" strings cue.

Every Short and long now:
  * speaks its hook first - hook_first() moves a commentary take that leads the opener behind the opener's first own line;
  * gets a strong hook cue - strong_mood(): drums / brass (dramatic, epic), never a soft opener;
  * is checked - check(): at plan time (first spoken line is a hook, not a mid-reel aside) and after assembly (cold open on the
    long video, a hook music track of a strong mood). A failure is logged as HOOK GATE FAIL and flagged for revisit, never a
    silent weak open."""
import re

TAKE_OPEN = re.compile(r"^\W*(our take|interestingly|honestly|funny how|here'?s a lesser[- ]known|here'?s the thing|yet\b|which "
                       r"(tells|means|is why)|notably|in fact|to be fair|frankly|that said|of course|meanwhile|still,|so,)", re.I)
STRONG = ("dramatic", "epic")


def _sentences(text):
    return [x for x in re.split(r"(?<=[.!?])\s+", str(text or "").strip()) if x]


def _norm(t):
    return " ".join(re.sub(r"[\u2018\u2019\u201c\u201d'\"]", "", str(t or "")).lower().split())


def _opener(plan):
    return next((s for s in plan.get("sections") or [] if not s.get("cta") and str(s.get("vo") or "").strip()), None)


def is_take(sentence, sec=None):
    """A commentary aside / reaction, not a cold-viewer hook."""
    if TAKE_OPEN.search(sentence or ""): return True
    n = _norm(sentence)
    for f in ("commentary", "take", "punchline", "joke"):
        c = _norm((sec or {}).get(f))
        if n and c and (n in c or c.startswith(n[:60])): return True
    return False


def first_line(plan):
    s = _opener(plan)
    ss = _sentences(s.get("vo")) if s else []
    return ss[0] if ss else ""


def hook_first(plan, log=None):
    """The opener speaks its own hook first: leading commentary sentences go behind its first non-commentary sentence (no word
    is added or dropped). A piece the director already split off (only commentary) is left to check(). -> 1 if reordered."""
    s = _opener(plan)
    if not s: return 0
    ss = _sentences(s["vo"])
    k = 0
    while k < len(ss) and is_take(ss[k], s): k += 1
    if k == 0 or k >= len(ss): return 0
    new = " ".join([ss[k]] + ss[:k] + ss[k + 1:])
    if new.split() != " ".join(ss).split() and sorted(new.split()) != sorted(" ".join(ss).split()): return 0
    s["vo"] = new
    if log: log(f"  hook first: the opener's own line now leads (moved {k} commentary sentence(s) behind it): {ss[k][:100]}")
    return 1


def strong_mood(mood, cfg=None, log=None):
    """The hook cue is loud drums / brass. -> a strong hook mood."""
    if not (cfg or {}).get("music_hook_strong", True) or mood in STRONG: return mood
    if log: log(f"  music: hook mood {mood or 'none'} -> dramatic (strong open: big drums and brass)")
    return "dramatic"


def check(plan, kind, log=print, music=None, cold_open=None, job=None, stage="plan"):
    """-> {"ok", "fails": [...], "first": line}. Logs HOOK GATE ok / FAIL and plants a revisit flag on failure.
    music: the video's _music.json dict (post-assembly); cold_open: True/False for a long video (post-assembly)."""
    fails = []
    first = first_line(plan)
    sec = _opener(plan)
    if not first: fails.append("no narration opener")
    elif is_take(first, sec): fails.append(f"first spoken line is a commentary aside, not a hook: \"{first[:90]}\"")
    if music is not None:
        moods = list(music.get("moods") or [])
        if not music.get("hook"): fails.append("no hook music track")
        elif moods and moods[0] not in STRONG: fails.append(f"hook music mood '{moods[0]}' is not a strong drum/brass cue")
    if cold_open is False and kind != "short": fails.append("no cold open (music-only moving shots) before the title")
    res = {"ok": not fails, "fails": fails, "first": first, "stage": stage, "kind": kind}
    if fails:
        log(f"HOOK GATE FAIL ({kind}, {stage}): " + "; ".join(fails))
        if job is not None:
            try:
                from . import revisit
                revisit.plant(job, stage=f"hook_{stage}", rung="hook", failure_class="weak_hook", reason="; ".join(fails)[:300])
            except Exception:
                pass
    else:
        log(f"HOOK GATE ok ({kind}, {stage}): opens with \"{first[:80]}\"")
    plan.setdefault("hook_gate", {})[stage] = res
    return res
