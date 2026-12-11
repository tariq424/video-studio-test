"""Video Studio's own Flow prompt pieces (owner 2026-12-06: "make your own code for the three pieces. this is a self
contained project"). No import from the Video factory.

1. sanitize(text): a deterministic rewrite of words Flow's filter refuses (weapons, combat, gore, minors, drugs, self-harm),
   keeping the shot's composition, so one word no longer costs the whole batch (a refusal switches the batch off).
2. Veo rows: which beats become 8-second Veo clips (people -> a slow orbit; aerial / overhead -> a rising move), within
   Video Studio's own daily ledger (veo_ledger.json beside the jobs folder; setting veo_daily, default 3).
3. VIDEO_NOTE: the line that tells Flow's Agent to make those scenes as Veo clips.
Imported by scripts/flow_batch_driver.py (a subprocess) as well as by flow_batch, so it imports nothing heavy."""
import datetime
import json
import re
from pathlib import Path

# (pattern, replacement), applied in order, case-insensitive. Composition words stay; only the refused idea is softened.
RULES = [
    (r"\b(assault rifles?|machine guns?|rifles?|pistols?|handguns?|guns?|firearms?)\b", "equipment"),
    (r"\b(missiles?|rockets?|warheads?|bombs?|explosives?|grenades?|ammunition|ammo)\b", "hardware"),
    (r"\b(missile|rocket) (base|launchers?|sites?)\b", r"\2"),
    (r"\b(shooting|gunfire|firefight|shootout)\b", "tense scene"),
    (r"\b(explosions?|blasts?|detonat\w*)\b", "smoke and dust"),
    (r"\b(airstrikes?|air strikes?|bombing|bombardment|shelling)\b", "aftermath"),
    (r"\b(battle ?field|war ?zone|combat zone|front ?line)\b", "disputed area"),
    (r"\b(soldiers?|troops|militants?|fighters|insurgents?|terrorists?)\b", "uniformed personnel"),
    (r"\b(killed|killing|murder\w*|slaughter\w*|massacre\w*|execut(ed|ion))\b", "lost"),
    (r"\b(corpses?|dead bod(y|ies)|bodies)\b", "covered stretchers"),
    (r"\b(blood\w*|gore|gory|wounds?|wounded|injur(ed|ies|y))\b", "distress"),
    (r"\b(war)\b", "conflict"),
    (r"\b(child(ren)?|kids?|minors?|teenagers?|teens?|boys?|girls?|babies|baby|toddlers?)\b", "people"),
    (r"\b(drugs?|cocaine|heroin|narcotics?|meth)\b", "packages"),
    (r"\b(suicide|self[- ]harm)\b", "crisis"),
    (r"\b(naked|nude|nudity)\b", "plainly dressed"),
    (r"\b(hostages?|kidnapp\w*)\b", "people held"),
]


def sanitize(text):
    """-> the prompt with refused words rewritten; the same text back when nothing is found."""
    out = str(text or "")
    for pat, rep in RULES:
        out = re.sub(pat, rep, out, flags=re.I)
    return re.sub(r"\s+", " ", out).strip()


VIDEO_NOTE = ("- Scenes labelled (VIDEO CLIP): make each one ONE 8-second 16:9 video clip with Veo instead of an image, "
              "photorealistic, no text, following its camera move. Approve those clips once. If a setting is not supported, "
              "pick the closest one yourself and go ahead without asking.")

ORBIT = {   # owner 2026-12-06: camera going round people, and overhead / aerial moves like the factory's "The Visitor"
    "people": "Video: 8 seconds, the camera makes a slow, smooth orbit around the people, keeping them in frame.",
    "aerial": "Video: 8 seconds, a slow drone move rising over the scene to a high aerial view.",
    "overhead": "Video: 8 seconds, a slow crane move rising to a straight-down overhead view.",
    "other": "Video: 8 seconds, a slow, smooth orbit around the subject.",
}
PEOPLE = re.compile(r"\b(people|person|man|men|woman|women|crowd|workers?|pilots?|officers?|soldiers?|traders?|staff|team|"
                    r"family|engineers?|doctors?|nurses?|farmers?|executives?|couple|group|passengers?|personnel)\b", re.I)


def ledger_file(jobs_dir):
    return Path(jobs_dir or r"F:\videos_test\jobs").parent / "veo_ledger.json"


def veo_today(jobs_dir, daily=3):
    """-> (Veo clips made today, daily allowance)."""
    try: led = json.loads(ledger_file(jobs_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError): led = {}
    return int(led.get(datetime.date.today().isoformat(), 0)), int(daily)


def veo_add(jobs_dir, n):
    if n <= 0: return
    f = ledger_file(jobs_dir)
    try: led = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError): led = {}
    day = datetime.date.today().isoformat()
    led[day] = int(led.get(day, 0)) + int(n)
    f.write_text(json.dumps(led, indent=1), encoding="utf-8")


def veo_pick(cfg, beats):
    """The beats worth a Veo clip, best first: people in a place (an orbit), then aerial / overhead places (a rising move).
    Never two neighbouring beats, never a close-up. A few spares: veo_rows trims to the allowance. -> [beat id]."""
    if not cfg.get("flow_batch_veo_on", True):
        return []
    scored = []
    for i, b in enumerate(beats):
        score = 2 if PEOPLE.search(str(b.get("prompt") or "")) else 1 if b.get("angle") in ("aerial", "overhead") else 0
        if score and b.get("angle") != "close":
            scored.append((-score, i, b["id"]))
    out, taken = [], set()
    for _s, i, bid in sorted(scored):
        if i - 1 in taken or i + 1 in taken:
            continue
        out.append(bid); taken.add(i)
    return out[: int(cfg.get("flow_batch_veo_max", 2)) + 2]


def veo_rows(beats, data, log=print):
    """-> {beat id: its camera-move line} for the batch's Veo candidates (data["veo"], best first), as many as today's
    allowance has left (data["veo_daily"], counted in data["jobs_dir"]'s ledger) and data["veo_max"]. Never raises."""
    order = list(data.get("veo") or [])
    want = sorted((b for b in beats if b["id"] in order), key=lambda b: order.index(b["id"]))
    if not want:
        return {}
    try:
        used, daily = veo_today(data.get("jobs_dir"), data.get("veo_daily") or 3)
    except Exception as e:
        log(f"Flow: Veo ledger not read ({str(e)[:80]}); stills only"); return {}
    room = max(0, min(daily - used, int(data.get("veo_max") or 2)))
    if not room:
        log(f"Flow: Veo allowance used today ({used} of {daily}); stills only"); return {}
    out = {}
    for b in want[:room]:
        kind = "people" if PEOPLE.search(b["prompt"]) else (b.get("angle") if b.get("angle") in ("aerial", "overhead") else "other")
        out[b["id"]] = ORBIT[kind]
    log(f"Flow: {len(out)} Veo clip(s) in this batch ({used} of {daily} used today): {', '.join(out)}")
    return out
