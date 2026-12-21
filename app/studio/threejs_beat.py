"""Three.js beat rung (owner, 2026-11-21: "if they look better than claymation ... let us ditch the futurepedia signup").
Our own original 3D styles, rendered locally by Remotion (@remotion/three): free, no credits, no lockouts, deterministic.
It sits just before the card in both ladders - a beat no picture rung could show gets a labelled 3D diorama instead of text.

    make(cfg, vo, secs, w, h, work, log, key) -> (clip | None, why)

`why` always says which of three things happened: "3D diorama (...)" = succeeded, "failed to render (...)" or "timed out (...)".
Styles are FROZEN by version: STYLES maps a style name to its Remotion composition and its version tag; a change to a style's
look means a new version (and the owner's approval), never an edit in place.
"""
from . import procs
import json, subprocess, time
from pathlib import Path

# owner 2026-12-21 ("why is the rendering of this three js so crude? what happened to shading and smoothing?"): diorama-v2 -
# smooth shading, bevelled shapes, image-based light, soft contact shadows, and the props news lines need. v1 stays frozen.
STYLES = {"diorama": {"comp": "Diorama", "version": "diorama-v1 (2026-11-21)"},
          "diorama2": {"comp": "Diorama2", "version": "diorama-v2 (2026-12-21)"}}
KINDS_V1 = ["house", "factory", "tree", "car", "truck", "tower", "person", "box", "windmill", "tank"]
KINDS = KINDS_V1 + ["chart", "chip", "capitol", "bank", "bridge", "ship", "plane", "refinery", "drone", "coins"]
DEFAULT_STYLE = "diorama2"


def style_of(cfg):
    st = str((cfg or {}).get("threejs_style") or DEFAULT_STYLE)
    return st if st in STYLES else DEFAULT_STYLE


def kinds_of(style):
    return KINDS if style == "diorama2" else KINDS_V1
TIME_CAP = 60          # seconds: the whole render; past it the rung reports "timed out" and the ladder moves on to the card
MAX_RENDER_SECS = 10   # longer beats render this much and hold the last frame (the camera has settled by then)

PROMPT = """A narration line needs a picture, and every photo / AI-image route failed. Show it as a small low-poly 3D diorama
(a floating island scene). Pick props ONLY from this list: {kinds}.
- house = a home / shop / place people live or sell; factory = industry, plant, warehouse, production; car = a car, taxi, driving;
  truck = delivery, shipping, freight, logistics; tower = radio / phone mast, signal, network, lighthouse; person = people, a worker,
  a customer; box = goods, parcels, stock, cargo; windmill = energy, wind, farming, power; tank = fuel, water, oil, storage, chemicals;
  tree = nature, a park, forest, land.{more}
- 2 to 5 props, the first ones the most important. Give a "label" (1-3 words, max 18 characters, words from the narration) to the
  2 or 3 props that carry the point; the others have no label.
- "title": 2-6 words summing up the line (words from the narration, no new facts, no numbers that are not in the narration).
- If none of these props can honestly stand for what the line says (it is about a specific person's face, a quote, a feeling,
  a document), reply {{"fit": false, "why": "..."}} instead.
Narration ({secs:.0f} s): "{vo}"
Reply with JSON only: {{"fit": true, "title": "...", "props": [{{"kind": "...", "label": "..."}}, ...]}}"""
MORE_V2 = """
  chart = shares, a market, prices, a rise or fall, polls, numbers going up or down (add "trend": "up" or "down" from the line);
  chip = semiconductors, AI chips, computers, technology, export controls on tech; capitol = Congress, the Senate, the House,
  a law, a vote, government; bank = banks, the Fed, money policy, finance; bridge = a bridge, a crossing, a link between places;
  ship = shipping, a port, oil tankers, trade by sea; plane = flights, an airline, air travel; refinery = oil, gas, a refinery,
  energy plants; drone = drones, strikes from the air, surveillance; coins = money, cost, prices, budgets, taxes, profits."""


def _checker(kinds):
    def _check(j):
        if j.get("fit") is False: return
        props = j.get("props")
        if not isinstance(props, list) or not props: raise ValueError("props must be a non-empty list")
        bad = [p.get("kind") for p in props if not isinstance(p, dict) or p.get("kind") not in kinds]
        if bad: raise ValueError(f"unknown prop kinds {bad}; use only {kinds}")
    return _check


_check = _checker(KINDS_V1)   # v1's check (kept for callers and tests)


def spec_for(cfg, vo, secs, log=print, llm=None, key="t3d", brief=""):
    """-> (spec | None, why). The script model turns the line into a scene from the fixed prop library."""
    style = style_of(cfg); kinds = kinds_of(style)
    own = llm is None
    if own:
        from .llm import LLM
        llm = LLM(cfg, log, lambda: False).__enter__()
    try:
        j = llm.trace(f"threejs {key}").chat_json("You design simple, honest 3D explainer scenes. Reply with JSON only.",
                                                  PROMPT.format(kinds=", ".join(kinds), secs=secs, vo=vo.replace('"', "'")[:600],
                                                                more=MORE_V2 if style == "diorama2" else "")
                                                  + (f"\nThe Director's build list for this beat (follow it): {brief[:600]}" if brief else ""),
                                                  max_tokens=800, check=_checker(kinds))
    except RuntimeError as e:
        if str(e) == "stopped": raise
        return None, f"no scene from the script model ({str(e)[:80]})"
    finally:
        if own:
            try: llm.__exit__(None, None, None)
            except Exception: pass
    if j.get("fit") is False: return None, f"no 3D scene fits ({str(j.get('why') or '')[:80]})"
    props = [{"kind": p["kind"], **({"label": str(p["label"])[:18]} if p.get("label") else {}),
              **({"trend": p["trend"]} if p.get("trend") in ("up", "down") and p["kind"] == "chart" else {})} for p in j["props"][:5]]
    seed = sum(ord(c) for c in vo) % 997   # deterministic: the same line always gets the same island
    return {"style": style, "title": str(j.get("title") or "")[:48], "props": props, "seed": seed}, ""


def render(spec, secs, w, h, out, log=print, style="diorama"):
    """-> (clip | None, why). One Remotion render, hard-capped at TIME_CAP seconds."""
    from . import short
    st = STYLES[style]; out = Path(out); out.unlink(missing_ok=True)
    rsecs = max(2.0, min(float(secs), MAX_RENDER_SECS))
    props = out.with_suffix(".props.json")
    props.write_text(json.dumps({"spec": spec, "secs": rsecs, "w": w, "h": h}), encoding="utf-8")
    # owner 2026-12-21 (chip job: 3 of 8 three.js tries hit the 60 s cap): every render bundled the whole Remotion project
    # first. The scene library's prebuilt bundle (rebuilt only when the sources change) is reused, so the cap is render time.
    entry = "src/Root.tsx"
    try:
        from . import scene_lib
        entry = str(scene_lib.bundle(log))
    except Exception as e:
        log(f"  three.js: prebuilt bundle unavailable ({str(e)[:80]}); bundling for this render")
    cmd = [short._npx(), "remotion", "render", entry, st["comp"], str(out), f"--props={props}", "--gl=angle",
           "--concurrency=4", "--log=error"]
    t0 = time.time()
    try:
        p = procs.run_tree(cmd, cwd=short._ensure_remotion(log), capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=TIME_CAP)
    except subprocess.TimeoutExpired:
        out.unlink(missing_ok=True)
        return None, f"timed out (render passed the {TIME_CAP} s cap)"
    if p.returncode != 0 or not out.exists() or out.stat().st_size < 10000:
        tail = " ".join((p.stdout + p.stderr).split())[-140:]
        return None, f"failed to render (exit {p.returncode}: {tail})"
    if secs > rsecs + 0.05:   # a long beat holds the settled last frame
        from . import media
        held = out.with_name(out.stem + "_held.mp4")
        media.ff("-i", out, "-vf", f"tpad=stop_mode=clone:stop_duration={secs - rsecs:.2f}", "-an", "-c:v", "libx264", "-preset",
                 "veryfast", "-crf", "16", held, timeout=120)
        held.replace(out)
    return out, f"3D diorama, {st['version']}, rendered in {time.time() - t0:.0f} s"


def make(cfg, vo, secs, w, h, work, log=print, llm=None, key="t3d", brief=""):
    if not cfg.get("threejs_on", True): return None, "skipped (threejs_on off)"
    if not (vo or "").strip(): return None, "no narration for the span"
    if brief:   # 2026-12-09: a rewritten brief is a new scene - never the cached render of the old one
        import hashlib
        key = f"{key}_{hashlib.sha1(brief.encode('utf-8')).hexdigest()[:6]}"
    spec, why = spec_for(cfg, vo, secs, log, llm, key, brief)
    if not spec: return None, why
    from .made_with import note as _made; _made("three.js", (f"brief: {brief} -> " if brief else f"narration: {vo} -> ") + "scene: " + json.dumps(spec, ensure_ascii=False)[:900])
    d = Path(work) / "threejs"; d.mkdir(parents=True, exist_ok=True)
    clip, why = render(spec, secs, w, h, d / f"{key}.mp4", log, style=spec.get("style") if spec.get("style") in STYLES else "diorama")
    if clip:
        (d / f"{key}.spec.json").write_text(json.dumps(spec, indent=1), encoding="utf-8")
        why += f": {spec['title'] or ', '.join(p['kind'] for p in spec['props'])}"
    return clip, why
