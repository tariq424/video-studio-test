"""custom_code rung (Tariq-approved spec relayed by Koda, 2026-12-22): a code-drawn scene.

The last picture rung before the headline card, for hard beats where stock and the templates failed. The model writes ONE small
Canvas 2D scene (about 20-40 lines: simple geometry, a chart, a map, a UI) that draws the beat's own words and numbers exactly;
stage_kit/custom/player.html plays it in headless Chrome (render.mjs) and it becomes the beat's clip.

  - up to custom_code_attempts (2) model attempts per beat: a refused answer is asked once more WITH the reason (2026-12-25:
    one attempt failed 4 of 6 canaries, each for a different, fixable reason - collage, an unsaid word, 'top', 'TIME');
    code and render are cached by prompt hash (the same prompt never pays twice); a remembered failure for that hash climbs at once
  - render capped at custom_code_timeout_s (30 s); a timeout or any failure -> the next rung (the card)
  - never pends, never takes the GPU lock (Canvas 2D in headless Chrome)
  - provenance rung "custom_code", on-screen label "code-drawn"
  - the page may open no connection (CSP connect-src 'none'), and code that names a network / page API is refused before it runs
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from . import procs

KIT = Path(__file__).resolve().parent / "stage_kit"
PAGE = "custom/player.html"
VERSION = "cc-3"           # part of the cache key: a new prompt contract re-asks
W, H, FPS = 1280, 720, 24
MAX_WORDS = 12             # the prompt says at most 12; canary 3 (12-22) drew the narration's sentences and was rejected as "mostly text"
MAX_LINES = 150            # asked for 20-40; the model writes 60-80 for a real scene (canary 3) - MAX_CHARS is the size gate

# identifiers model code may not use (checked with comments and strings removed): no network, no page, no timers, no escape
BANNED = re.compile(r"\b(fetch|XMLHttpRequest|WebSocket|EventSource|importScripts|import|require|eval|Function|setTimeout|"
                    r"setInterval|requestAnimationFrame|localStorage|sessionStorage|indexedDB|document|window|globalThis|self|"
                    r"location|navigator|open|postMessage|Worker|Image|top|parent|frames|constructor|__proto__|ownerDocument|defaultView)\b")
_STR = re.compile(r"""("(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`(?:[^`\\]|\\.)*`)""")
_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
_STYLE = re.compile(r"#[0-9a-fA-F]{3,8}|(rgba?|hsla?)\([^)]*\)|[a-z\-]+|")   # colours, canvas keywords (center, round, bold)


def cache_dir(cfg):
    from . import config
    d = Path((cfg or {}).get("custom_code_cache") or (config.ROOT / "custom_code_cache"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def key_for(shot, vo, duration):
    return hashlib.sha256(json.dumps([VERSION, str(shot or ""), str(vo or ""), round(float(duration), 1), W, H]).encode()).hexdigest()[:16]


def system(duration):
    return (
        "You write ONE small animated scene as the body of a JavaScript function draw(ctx, t, W, H) for an HTML Canvas 2D context. "
        f"t is seconds from 0 to {duration:.1f}; W x H is the frame (16:9). The function is called once per frame and must draw the "
        "WHOLE frame from t alone (no state kept between calls; the background is already cleared to a dark navy).\n"
        "Rules:\n"
        "- 20 to 40 lines of code; more than 60 is refused unseen. Plain Canvas 2D only: ctx.fillRect, arc, lineTo, fillText, gradients, Math. No DOM, no network, no "
        "timers, no images, no libraries, no eval. Never use these names, even for your own variables: top, parent, self, "
        "open, frames, window, document, Image.\n"
        "- A PICTURE first: simple geometry, a chart, a map outline, a timeline or a UI panel that SHOWS the narration's point and "
        "fills at least half the frame. Text is only short labels (2-6 words each), never a sentence of the narration. Smooth motion "
        "(ease in, grow, draw on) over the whole duration; nothing that has appeared disappears, and the last second holds the "
        "finished picture still.\n"
        "- Any word or number drawn on screen is copied EXACTLY from the narration (same digits, units and spelling). Never invent "
        "a figure, a name or a date. At most 12 words of text on screen, large (at least H*0.045 px), inside a 6% safe margin. "
        "Text sits in its own clear band (top or bottom third) and never overlaps a shape or another text.\n"
        "- Sizes and positions as fractions of W and H. Clean flat look: 2-4 colours, good contrast.\n"
        "Answer with the function body only (no function header), inside ONE ```javascript fenced block, and nothing else."
    )


def _strip(code):
    code = re.sub(r"/\*.*?\*/", " ", code, flags=re.S)
    code = re.sub(r"(?m)//.*$", " ", code)
    return code


def texts(code):
    """The string literals the code can draw."""
    out = []
    for m in _STR.finditer(_strip(code)):
        s = m.group(0)[1:-1]
        if "${" in s: s = re.sub(r"\$\{[^}]*\}", " ", s)
        out.append(s)
    return out


_OWN_NAMES = re.compile(r"(?<![\w$.])(top|parent|self|open|frames)(?![\w$])")


def rename_names(code):
    """2026-12-25 (canary on 136c3ad: "uses 'top'"): the prompt bans these names even for the model's own variables and it
    still writes `const top = H * 0.1`. A bare top / parent / self / open / frames (never a property after '.', never inside a
    string such as textBaseline 'top') becomes _top etc. before validate: it only takes access away - a bare `top` that meant
    the page's window.top now names nothing - so the one attempt is not thrown away for a variable name."""
    out, last = [], 0
    for m in _STR.finditer(code):
        out.append(_OWN_NAMES.sub(r"_\1", code[last:m.start()])); out.append(m.group(0)); last = m.end()
    out.append(_OWN_NAMES.sub(r"_\1", code[last:]))
    return "".join(out)


def _norm_num(s):
    return s.replace(",", "").rstrip(".")


def validate(code, vo, shot=""):
    """-> None if the code may run, else why not. Size, banned identifiers, and on-screen words/numbers taken from the narration."""
    code = str(code or "").strip()
    if not code: return "no code"
    if code.startswith("```"): return "the answer was cut off before the code ended (no closing fence)"   # canary 3 (12-22)
    lines = [ln for ln in code.splitlines()   # code lines only: no blanks, comments or lone closing braces
             if ln.strip() and not ln.strip().startswith(("//", "/*", "*")) and ln.strip() not in ("}", "};", "});", "})", "]", "];")]
    if len(lines) > MAX_LINES: return f"{len(lines)} lines (max {MAX_LINES})"
    if len(code) > 6000: return "code too long"
    bare = _STR.sub('""', _strip(code))
    bad = BANNED.search(bare)
    if bad: return f"uses '{bad.group(1)}' (not allowed in a drawn scene)"
    if "ctx." not in bare: return "draws nothing (no ctx call)"
    sv = _said(vo, shot)
    shown = [s for s in texts(code) if _shown(s)]
    n_words = sum(_nwords(s) for s in shown)
    if n_words > MAX_WORDS: return f"{n_words} words of text (max {MAX_WORDS}): a picture, not a page of text"   # canary 3
    for s in shown:
        why = _unsaid(s, sv)
        if why: return why
    return None


def _said(vo, shot=""):
    """-> (numbers, words, stems) the narration says; numbers spelled for the voice count as digits too."""
    said = f"{vo or ''} {shot or ''}"
    try:   # narration spells numbers for the voice ("five percent", "twenty twenty-six"): the scene may draw them as digits
        from .script_sanitizer import _replace_spoken_numbers
        said += " " + _replace_spoken_numbers(said)
    except Exception:
        pass
    words = {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z'\-]+", said)}
    return {_norm_num(n) for n in _NUM.findall(said)}, words, {w[:6] for w in words if len(w) >= 6}


def _shown(s):
    return bool(s.strip()) and not (_STYLE.fullmatch(s.strip()) or "px" in s)


def _nwords(s):
    return len(re.findall(r"[A-Za-z0-9][A-Za-z0-9'%.,\-]*", s))


def _unsaid(s, sv):
    """-> why this on-screen string may not be drawn (a number or word the narration does not say), else None."""
    nums, words, stems = sv
    for n in _NUM.findall(s):
        if _norm_num(n) not in nums and _norm_num(n) != "0":   # 0: an axis origin, not a claim (canary 3)
            return f"draws the number {n!r}, which the narration does not say"
    for w in re.findall(r"[A-Za-z][A-Za-z'\-]{3,}", s):
        lw = w.lower()
        if lw in words or lw[:-1] in words or lw[:6] in stems: continue   # numbers exact; a word may change its ending
        parts = [x for x in lw.split("-") if x]   # canary 3: "JUST-IN-CASE" for the narration's "just in case"
        if len(parts) > 1 and all(x in words or x[:-1] in words or x[:6] in stems or len(x) < 4 for x in parts): continue
        return f"draws the word {w!r}, which the narration does not say"
    return None


def prune_text(code, vo, shot="", log=None, slot="beat"):
    """2026-12-25 (canaries: 'TIME', 'IDLE', then 19 words): the model labels its diagram with words the narration does not
    say, and the whole scene was refused for one label. Now the label goes, the drawing stays: a string literal with an unsaid
    word or number is blanked, then the longest labels are blanked until the text fits MAX_WORDS. It only ever removes text,
    so validate's rules still hold; comments are left alone (validate ignores them)."""
    sv = _said(vo, shot)
    lits = [m for m in _STR.finditer(code) if _shown(m.group(0)[1:-1])]
    cut = set()
    for m in lits:
        if _unsaid(m.group(0)[1:-1], sv): cut.add(m.start())
    keep = sorted((m for m in lits if m.start() not in cut), key=lambda m: -_nwords(m.group(0)[1:-1]))
    total = sum(_nwords(m.group(0)[1:-1]) for m in keep)
    for m in keep:
        if total <= MAX_WORDS: break
        cut.add(m.start()); total -= _nwords(m.group(0)[1:-1])
    if not cut: return code
    out, last = [], 0
    for m in lits:
        if m.start() in cut:
            q = m.group(0)[0]; out.append(code[last:m.start()]); out.append(q + q); last = m.end()
    out.append(code[last:])
    if log: log(f"  {slot}: code-drawn scene - {len(cut)} label(s) dropped (unsaid words or over {MAX_WORDS} words); the drawing stays")
    return "".join(out)


_OWN_DRAW = re.compile(r"(?m)^\s*(?:function\s+draw\s*\(|(?:const|let|var)\s+draw\s*=)")


def body_of(code):
    """Canary 3 (12-22): asked for the BODY of draw(), the model sometimes writes the whole `function draw(ctx, t, W, H) {...}`
    - a nested function nobody calls, so every frame came out empty. Call it when the code defines it and never calls it."""
    body = str(code or "").strip()
    if _OWN_DRAW.search(body) and not re.search(r"(?m)^\s*(?:return\s+)?draw\s*\(\s*ctx", body):
        body += "\ndraw(ctx, t, W, H);"
    return body


def page_js(code, duration):
    body = body_of(code)
    return ("// generated by custom_code.py - one code-drawn scene\n\"use strict\";\n"
            f"window.CC = {{ duration: {float(duration):.2f}, fps: {FPS}, draw: function (ctx, t, W, H) {{\n{body}\n}} }};\n")


def _write_code(cfg, shot, vo, duration, log, hint=""):
    """One model call -> the function body. hint: why the previous answer was refused (the second attempt)."""
    from .llm import LLM
    from .stage_rung import parse_json
    # canary 3 (12-22): given the photographic shot ("dolly down a server aisle") the model drew a poor 3D aisle that emptied
    # mid-scene; the shot is only background context - the scene is a flat diagram of what the line SAYS
    user = (f"Narration (draw its point as a flat diagram; copy its words and numbers exactly): {vo}\n"
            f"Context only - a photographic shot planned for this line; do NOT try to draw it: {shot}")
    if hint: user += f"\nYour previous answer was refused: {hint}. Write it again and fix exactly that; keep every other rule."
    with LLM(cfg, log) as llm:
        raw = llm._chat(system(duration), user, 3000)   # canary 3: 1500 tokens cut a 120-line answer mid-line   # _chat, not chat: exactly one attempt (spec: no loop)
    return code_from(raw)


def code_from(raw):
    """The function body from the model's answer: a fenced code block (asked for), else a JSON {"code"} (the old contract),
    else the bare text when it draws. Canary 1 (12-22): code inside a JSON string came back with a broken string escape
    (JSONDecodeError) - a fenced block carries code as it is."""
    if isinstance(raw, dict): return str(raw.get("code") or "")
    t = str(raw or "")
    m = re.search(r"```(?:javascript|js)?[ \t]*\n(.*?)```", t, re.S)
    if m: return m.group(1).strip()
    if t.lstrip().startswith("```"): return t.strip()   # an opened fence never closed: validate() names the cut-off
    try:
        from .stage_rung import parse_json
        got = parse_json(t)
        if isinstance(got, dict) and got.get("code"): return str(got["code"])
    except Exception:
        pass
    return t.strip() if "ctx." in t and not t.lstrip().startswith("{") else ""   # broken JSON is no code


def _render(js, out_mp4, timeout, log, slot):
    """render.mjs on the custom page. -> (ok, why)."""
    node = shutil.which("node")
    if not node or not (KIT / "tools" / "render.mjs").exists(): return False, "Node or the STAGE kit is missing"
    slug = "_cc_" + hashlib.sha1(js.encode()).hexdigest()[:10]
    gen = KIT / "custom" / f"{slug}.js"
    gen.write_text(js, encoding="utf-8")
    try:
        r = procs.run_tree([node, "tools/render.mjs", "--page", PAGE, "--style", slug, "--w", str(W), "--h", str(H),
                            "--fps", str(FPS), "--video", str(Path(out_mp4).resolve())],
                           cwd=str(KIT), capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, f"render timed out after {timeout}s"
    finally:
        gen.unlink(missing_ok=True)
    tail = " ".join(((r.stdout or "") + (r.stderr or "")).split()[-24:])[:220]
    if "CC_ERROR" in (r.stdout or ""):
        return False, "scene code failed: " + (re.search(r"CC_ERROR[^\n]*", r.stdout).group(0)[:160])
    if r.returncode != 0 or not Path(out_mp4).is_file():
        return False, f"render failed: {tail or f'exit {r.returncode}'}"
    return True, "rendered"


def make(cfg, shot, vo, out_mp4, duration, log=print, slot="beat", writer=None, renderer=None, hint=""):
    """-> (mp4 Path | None, why). Never raises. writer(cfg, shot, vo, duration, log) -> code and renderer(js, out, timeout, log,
    slot) -> (ok, why) are injectable (tests); with no writer, tests never reach the model."""
    t0 = time.time()
    try:
        from .made_with import note as _made; _made("code-drawn scene", shot if shot == vo else f"{shot} (narration: {vo})")
    except Exception:
        pass
    try:
        cfg = cfg or {}
        if not cfg.get("custom_code_on", True): return None, "custom_code rung is off"
        duration = round(max(3.0, min(12.0, float(duration or 6.0))), 1)
        key = key_for(shot if not hint else f"{shot}|retry: {hint}", vo, duration)   # a retry is a new prompt: never the refused cache
        d = cache_dir(cfg)
        mp4, code_f, failed = d / f"{key}.mp4", d / f"{key}.js", d / f"{key}.failed"
        out_mp4 = Path(out_mp4)
        if mp4.is_file() and mp4.stat().st_size > 2000:
            shutil.copyfile(mp4, out_mp4); return out_mp4, "code-drawn scene (cached render)"
        if failed.is_file():
            return None, f"code-drawn scene already failed for this prompt ({failed.read_text(encoding='utf-8')[:120]})"
        if code_f.is_file():
            code, how = code_f.read_text(encoding="utf-8"), "cached code"
        else:
            if writer is None and os.environ.get("PYTEST_CURRENT_TEST"):
                return None, "tests never reach the model (custom_code)"
            write = writer or _write_code
            tries = max(1, int(cfg.get("custom_code_attempts", 2)))
            h = hint
            for n in range(tries):
                code = rename_names((write(cfg, shot, vo, duration, log, h) if h else write(cfg, shot, vo, duration, log)) or "")
                code = prune_text(code, vo, shot, log, slot)
                why = validate(code, vo, shot)
                if not why: break
                if n + 1 < tries:
                    log(f"  {slot}: code refused ({why}); asking once more with the reason")
                    h = why
            how = "new code" if not h else "new code, second attempt"
            if why:
                failed.write_text(f"code refused: {why}", encoding="utf-8"); return None, f"code refused: {why}"
            code_f.write_text(code, encoding="utf-8")   # cached once accepted: a render timeout never pays for the code again
        timeout = int(cfg.get("custom_code_timeout_s", 30))
        ok, why = (renderer or _render)(page_js(code, duration), mp4, timeout, log, slot)
        if not ok:
            failed.write_text(why, encoding="utf-8"); mp4.unlink(missing_ok=True); mp4.with_suffix(".wav").unlink(missing_ok=True)
            return None, f"code-drawn scene failed ({why})"
        mp4.with_suffix(".wav").unlink(missing_ok=True)   # render.mjs leaves the silent score beside the clip
        shutil.copyfile(mp4, out_mp4)
        log(f"  {slot}: code-drawn scene ({how}) in {time.time() - t0:.0f}s")
        return out_mp4, f"code-drawn scene ({how}, {time.time() - t0:.0f}s)"
    except Exception as e:
        return None, f"code-drawn scene failed ({type(e).__name__}: {' '.join(str(e).split())[:160]})"
