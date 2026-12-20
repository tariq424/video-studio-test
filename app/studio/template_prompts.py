"""The two-step DeepSeek process (owner 2026-12-07 eve).

Step 1: the script is written in ONE chat - the writer's outline and section messages, recorded by llm.thread.
Step 2: the last message of that same chat (the narration is never sent back) asks for every scene's visual prompt in the
owner's template (AI_INSTRUCTIONS.txt: Visual Prompt line, NARRATION: line, blank line between scenes). Each visual slot of
the plan gets its prompt as v["template_prompt"]. The director sends those to Google Flow in ONE batch as the primary B-roll
(its per-beat shot call is skipped for them); the other rungs (Atlas, Rapier, Grok, public archives) fill the gaps.
"""
import re
from pathlib import Path

TEMPLATE_FILE = Path(__file__).with_name("AI_INSTRUCTIONS.txt")

END_OF_CHAT = """Now, based on our entire chat, generate the visual prompts for every scene using the attached template.

{counts}
Start each section with a line "## SECTION <number>", then its scenes in the order they are spoken, each scene in the
template's exact format. A line about a named real person NAMES them in the scene (name and role), never "a generic man" in
their place; never show them doing anything the narration does not state. No on-screen text, logos or watermarks.

Never make readable text the subject: no code, terminal, console, chat window, spreadsheet, web page or document filling
the frame - a picture that is mostly text is thrown away. For a line about software, code or an AI tool, show the people,
the place and the result instead: the developer's face lit by the monitor seen from the side (the screen's content out of
frame or out of focus), the machine room, the finished video playing on a big screen across a room, streams of light.

Every visual prompt shows what its line MEANS in THIS story - its specific subject, place and stakes - never the literal
noun or a figure of speech, and never a generic stock shot. If the narration calls something "the crown jewels", show the
story's own treasure (the classified plans, the weapon, the vault it sits in), not jewels; if it mentions a phone, show who
is on it, where, and what is at stake on the screen, not "a cinematic shot of a phone". Name the story's own things (the
named weapon, base, lab, city, document) from our chat.

Write each visual prompt like the owner's video factory: ONE shot, 25-60 words. START with the named place or subject, then
the concrete things in frame, the light, the camera angle and the mood. Vary the camera from scene to scene, never the same
twice in a row: establishing wide, aerial / top-down overhead, low angle looking up, close detail, over-the-shoulder,
telephoto across the scene, high angle looking down.

ATTACHED TEMPLATE:
{template}"""

_HEAD = re.compile(r"^#+\s*SECTION\s+(\d+)", re.I)
# 2026-12-09 (job 20261209_164758, a video about coding): "code on screen, hands typing", "code and terminal output" - every
# picture made from such a prompt failed the text check (mostly big text, no scene). A prompt whose subject is a text
# surface gets the screen turned away / out of focus, so the picture shows the scene around it.
TEXTY = re.compile(r"\b(code|coding|terminal|console|command line|source file|script editor|text editor|spreadsheet|"
                   r"lines of text|chat window|web page|document page)\b", re.I)
DEFOCUS = (" The screen is seen at a steep side angle and out of focus - no readable code or text anywhere; the people, the "
           "room and the light carry the shot.")


def defocus_text(prompt):
    """-> the prompt, with the no-readable-text clause added when it shows a text surface (code, terminal, documents)."""
    p = str(prompt or "")
    return p + DEFOCUS if TEXTY.search(p) and DEFOCUS.strip() not in p else p


def parse(text):
    """-> {section number: [(visual prompt, narration)]} from '## SECTION k' blocks in the template format."""
    out, k = {}, None
    for block in re.split(r"\n\s*\n", str(text or "").replace("\r", "")):
        lines = [l.strip() for l in block.strip().splitlines() if l.strip()]
        while lines and _HEAD.match(lines[0]):
            k = int(_HEAD.match(lines[0]).group(1)); out.setdefault(k, []); lines = lines[1:]
        if k is None or not lines:
            continue
        nar = next((l for l in lines if l.upper().startswith("NARRATION:")), "")
        vis = " ".join(l for l in lines if not l.upper().startswith("NARRATION:")).strip().strip("*").strip()
        if vis:
            out[k].append((defocus_text(vis), nar.split(":", 1)[1].strip() if nar else ""))
    return out


def fill(llm, system, plan, thread, log, jobdir=None, per_beat=False):
    """Send the end-of-chat message and put the prompts on the plan's visuals. -> how many visuals got one.
    per_beat (a Short): one scene per beat (section), put on the beat itself as s["template_prompt"]."""
    try:
        template = TEMPLATE_FILE.read_text(encoding="utf-8")
        if per_beat:
            return _fill_beats(llm, system, plan, thread, log, jobdir, template)
        counts = "\n".join(f"Section {k}: {len(s.get('visuals') or [])} scene(s)" for k, s in enumerate(plan["sections"], 1))
        llm.thread = thread
        try:
            ans = llm.trace("template prompts").follow_up(system, END_OF_CHAT.format(counts=counts, template=template))
        finally:
            llm.thread = None
        if jobdir:
            try:
                (Path(jobdir) / "template_prompts.txt").write_text(ans, encoding="utf-8")
            except OSError:
                pass
        got, n, short = parse(ans), 0, []
        total = 0
        for k, s in enumerate(plan["sections"], 1):
            vis = [v for v in s.get("visuals") or [] if isinstance(v, dict)]
            total += len(vis)
            for v, (p, nar) in zip(vis, got.get(k) or []):
                v["template_prompt"], v["template_narration"] = p, nar
                n += 1
            if len(got.get(k) or []) < len(vis):
                short.append(k)
        log(f"  visual prompts (last message of the script chat, owner's template): {n} of {total} scenes"
            + (f"; section(s) {', '.join(map(str, short))} got fewer - those beats write their own shot" if short else ""))
        return n
    except Exception as e:
        if str(e) in ("cancelled", "stopped"):
            raise
        log(f"  visual prompts from the script chat failed ({str(e)[:120]}); beats write their own shots")
        return 0


def _fill_beats(llm, system, plan, thread, log, jobdir, template):
    """A Short: one scene per spoken beat ("## SECTION k" = beat k), the prompt on the beat as s["template_prompt"]."""
    beats = [s for s in plan["sections"] if not s.get("cta")]
    counts = "\n".join(f"Section {k}: 1 scene (beat {k})" for k in range(1, len(beats) + 1))
    llm.thread = thread
    try:
        ans = llm.trace("template prompts (short)").follow_up(system, END_OF_CHAT.format(counts=counts, template=template))
    finally:
        llm.thread = None
    if jobdir:
        try:
            (Path(jobdir) / "template_prompts_short.txt").write_text(ans, encoding="utf-8")
        except OSError:
            pass
    got, n = parse(ans), 0
    for k, s in enumerate(beats, 1):
        if got.get(k):
            s["template_prompt"], s["template_narration"] = got[k][0]
            n += 1
    log(f"  visual prompts (last message of the Short's script chat, owner's template): {n} of {len(beats)} beats")
    return n
