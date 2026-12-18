"""Scene beats (owner, 2026-11-30): "The Style Card is a visual grammar (how things look), not a set design (what things are)."

The fill-in templates poured every narration into one pre-built set: a Flydubai line about "truth assembled from fragments"
became the reference card's glass bottles with FRAGMENTS printed on them. Here the script AI writes a SCENE for the beat (the
story's own things as 3D objects, and what each one does) and picks a LOOK for it by context. stage_kit/templates/scene-beat.js
builds whatever scene it is given and applies the look's materials, light, camera and grade. No look has any object in it.

The scene is a validated description, not code: the 2026-11-28 version let the AI rewrite a 300-line style per beat and ~40% of
those crashed. `clean()` repairs the description so the template can always draw it, and drops what it cannot draw."""
import re

# owner 2026-12-04 (Iran explainer): "crude sketches with no depth, lighting or shade" - the blueprint look (flat white
# line-work on navy) is gone; every look left is lit, shaded 3D. Shards only when a real thing breaks or is assembled.
LOOKS = {
    "glass": "back-lit glass on a dark table, cool and tense: technology, signals, aviation, security, science, money moving",
    "paper": "warm cut paper on a wooden desk: history, places, people's stories, everyday things, how something is made",
    "clay": "soft matte clay in daylight: light or funny commentary, simple comparisons, family and consumer topics",
    "neon": "glowing tubes in the dark: the internet, rumours, social media, nightlife, crypto, conspiracy talk",
    "model": "a clean white architect's model: cities, buildings, institutions, courts, policy, calm explanation",
}
KINDS = {
    "room": ('THE PLACE the shot is set in (a temple, a hall, a cave, a courtyard, a desert floor), built from the '
             'visual idea\'s own words: "floor": stone|marble|sand|wood|tile|dirt|concrete, "pattern": plain|tiles|inlay|circles|grid|planks|mosaic, '
             '"walls": stone|brick|plaster|wood|none, "columns": none|plain|fluted|twisted|square, "light": torch|candle|day|night'),
    "airliner": "a passenger jet",
    "fragments": 'shards that fly together into a shape: "into": "airliner"|"sphere"|"sheet"|"ring" (or "assemble": false to break apart)',
    "path": 'a line that draws itself with a moving marker: "points": [[x, z, height 0-1], ...] (a route, a descent, a trend)',
    "document": "a report / file / letter",
    "screen": 'a display showing a short code or number: "text": up to 8 characters (e.g. "7500")',
    "globe": "the world, turning",
    "pin": "a map pin (a place)",
    "tower": "an airport control tower",
    "building": "a block of buildings (a city, a company, an institution)",
    "rain": "rain falling from a low cloud (rain, a storm, a wet season, rainfall feeding something)",
    "trees": "a stand of trees (a jungle, a forest, a watershed, a park)",
    "rack": "a row of server racks with blinking lights (a data center, computing, cloud, AI)",
    "person": "an abstract figure (a pilot, an official, a passenger); never a face",
    "phone": "a phone (posts, calls, social media)",
    "box": "a box / crate / block", "cylinder": "a drum / tank / column", "sphere": "a ball", "ring": "a turning ring",
    "bars": 'bars that grow: "values": 2-6 numbers the narration says',
    "gauge": 'a dial whose needle sweeps to "value" 0-1 (pressure, risk, speed)',
    "clock": "a clock (time passing, a deadline)",
    "arrow": 'an arrow; "turn": degrees', "question": "a question mark (unknown, unconfirmed)", "check": "a tick (confirmed)",
    "cross": "a cross (denied, ruled out)", "signal": "pulsing rings (a broadcast, an alarm, a transponder)",
    "extrude": 'YOUR OWN flat shape with thickness: "points": [[x, y], ...] outline (6-20 points), "depth": 0.02-0.2',
    "lathe": 'YOUR OWN turned shape: "profile": [[radius, height], ...] bottom to top (4-16 points) - a bottle, a rocket, a vase, a bell',
}
# owner 2026-12-03 (Panama test): an airliner stood in for "why does the canal run on rain", a cloud of shards for "every crossing
# depends on rain", and the ship floated over an empty white set. A stand-in only when the line is about it; water under ships.
AIR = re.compile(r"\b(plane|planes|aircraft|airliner|jet|jets|flight|flights|flying|flew|airport|pilot|pilots|cockpit|aviation|"
                 r"airline|airlines|takeoff|take off|landing|runway)\b", re.I)
BREAK = re.compile(r"\b(break|breaks|broke|broken|shatter\w*|explod\w*|explosion|burst\w*|crash\w*|collaps\w*|split\w*|"
                   r"fragment\w*|pieces|debris|assembl\w*|come together|comes together|built from)\b", re.I)
WATER = re.compile(r"\b(ship|ships|vessel|vessels|boat|boats|tanker|freighter|cargo ship|canal|canals|lock|locks|harbou?r|"
                   r"port|river|sea|seas|ocean|oceans|water|waters|ferry|barge|sail\w*|navy|fleet)\b", re.I)
LOCK = re.compile(r"\b(canal|canals|lock|locks|chamber|chambers|dam|dams)\b", re.I)
SETTING = ("water", "walls", "room")   # set pieces (the stage itself, not props)
ROOM_OPTS = {"floor": ("stone", "marble", "sand", "wood", "tile", "dirt", "concrete"),
             "pattern": ("plain", "tiles", "inlay", "circles", "grid", "planks", "mosaic"),
             "walls": ("stone", "brick", "plaster", "wood", "none"), "columns": ("none", "plain", "fluted", "twisted", "square"),
             "light": ("torch", "candle", "day", "night")}
# 2026-12-09 (Taylor s1_4): in a scene set in a place, an abstract prop (a "16" screen, a gauge, a tick) is never invented: it
# stays only when the visual idea itself names it
ROOM_ONLY_IF_NAMED = {"screen": r"screen|tv|television|monitor|display", "bars": r"chart|bars?|graph", "gauge": r"gauge|dial|meter",
                      "clock": r"clock|watch", "rack": r"server|rack|data ?cent", "signal": r"signal|broadcast|alarm|radar",
                      "question": r"question", "check": r"tick|check", "cross": r"cross", "arrow": r"arrow", "path": r"route|path|line",
                      "airliner": r"plane|jet|aircraft|airliner", "fragments": r"shatter|break|debris|fragment",
                      "globe": r"globe|world|earth", "pin": r"map|pin", "phone": r"phone", "rain": r"rain|storm",
                      "document": r"document|letter|file|paper|scroll"}

COLORS = ["amber", "blue", "teal", "red", "green", "violet", "pink", "gold", "cyan", "grey", "white", "orange", "navy", "ink"]
MOTIONS = ["rise", "drop", "fly", "grow", "fade"]
CAMERAS = ["dolly", "orbit", "crane", "track"]
_LAST = {}


def system(duration, portrait, last_look=""):
    looks = "\n".join(f'  "{k}": {v}' for k, v in LOOKS.items())
    kinds = "\n".join(f'  "{k}": {v}' for k, v in KINDS.items())
    return f"""You design ONE {duration:.0f}-second 3D shot for a news explainer. You decide WHAT is on the stage: 3D objects that
stand for the things THIS line and THIS story are about. You also pick the LOOK, which only decides how things are lit and what
they are made of. Reply with ONLY JSON:
{{"look": one of the looks, "kicker": "<2-3 words>", "title": "<max 26 chars>", "line": "<max 52 chars, from the narration>",
  "camera": one of {CAMERAS},
  "objects": [{{"kind": ..., "label": "<1-2 words, max 12 chars, or ''>", "color": one of the colors, "at": [x, z],
               "size": "s"|"m"|"l", "enter": <seconds>, "motion": one of {MOTIONS}, ...the kind's own fields}}]}}
Looks (pick by what the STORY is about{'; the previous shot used "' + last_look + '", so prefer another when two fit' if last_look else ''}):
{looks}
Object kinds:
{kinds}
Colors: {", ".join(COLORS)}
Rules:
- When the visual idea describes a PLACE (a floor, a room, a temple, a hall, a cave, a street, ruins), the FIRST object is ONE
  "room" built from the idea's own words (its floor, pattern, walls, columns and light); then 0 to 3 props, and ONLY props the
  visual idea names (an altar, a statue: draw them with "lathe" / "extrude" / "box"). No screen, number, chart, gauge or
  symbol in a place unless the visual idea shows one.
- 2 to 5 objects (a "room" scene may have just the room). Each one is a real thing from the narration or the story facts (its vehicle, its place, its documents, its
  signal, its people as abstract figures). NEVER a stand-in prop that is not in the story (no bottles, beakers, jars, books or
  scales for an event). If the story has an aircraft, show an airliner, not another vehicle.
- Show what the line SAYS HAPPENS: things assembling ("fragments" into the thing), a route or a fall ("path"), a code on a
  "screen", a place ("pin", "tower", "building"), what is known ("check") against what is not ("question").
- "airliner" ONLY when the line or the story is about aircraft; "fragments" ONLY when something breaks apart or comes
  together. Never use either as a generic shape.
- Weather and nature are never drawn shapes: rain is "rain", a jungle or forest is "trees".
- When no listed kind fits a thing, DRAW it yourself with "extrude" (an outline) or "lathe" (a turned profile).
- The stage: x from -1 (left) to 1 (right), z from -1 (back) to 1 (front). Spread the objects out; the main one near [0, 0]
  and "l".{' The frame is TALL: keep x between -0.7 and 0.7.' if portrait else ''}
- "enter" times run from 0.3 to {max(1.0, duration - 2.0):.1f}, in the order the narration mentions things.
- Words: only short labels taken from the narration. No sentences on objects, no new facts, no numbers the narration lacks."""


def _txt(v, n):
    """Text of at most n characters, cut at a word (2026-11-30: captions ended "...and e")."""
    s = re.sub(r"\s+", " ", str(v or "")).strip()
    if len(s) <= n:
        return s
    cut = s[:n + 1].rsplit(" ", 1)[0] if " " in s[:n + 1] else s[:n]
    return cut.rstrip(" ,;:-") + "…"


def _num(v, lo, hi, default):
    try: return min(hi, max(lo, float(v)))
    except (TypeError, ValueError): return default


def _pts(v, dims, lo, hi, n):
    out = []
    for p in (v if isinstance(v, list) else [])[:n]:
        if isinstance(p, (list, tuple)) and len(p) >= dims[0]:
            try: out.append([round(min(hi, max(lo, float(x))), 3) for x in list(p)[:dims[1]]])
            except (TypeError, ValueError): continue
    return out


def clean(content, duration, narration="", portrait=False, idea=None):
    """Repair the AI's scene into one the template can always draw. Raises only when there is nothing to show."""
    c = content if isinstance(content, dict) else {}
    from .atlas_beats import spelled_as_digits
    said = {m for m in re.findall(r"\d+(?:[.,]\d+)?", spelled_as_digits(str(narration)))}
    out = {"look": c.get("look") if c.get("look") in LOOKS else "glass", "kicker": _txt(c.get("kicker"), 28), "title": _txt(c.get("title"), 30),
           "line": _txt(c.get("line"), 96), "camera": c.get("camera") if c.get("camera") in CAMERAS else "dolly", "objects": []}
    xmax = 0.7 if portrait else 1.0
    for i, o in enumerate((c.get("objects") or [])[:6]):
        if not isinstance(o, dict) or o.get("kind") not in KINDS:
            continue   # a thing the template can't draw: dropped, never replaced by a wrong object
        if o["kind"] == "airliner" and not AIR.search(str(narration)):
            continue   # a jet in a line that has no aircraft in it
        if o["kind"] == "fragments" and not (BREAK.search(str(narration)) or (o.get("into") == "airliner" and AIR.search(str(narration)))):
            continue   # shards where nothing breaks or comes together
        if o["kind"] == "fragments" and o.get("into") in ("sphere", "sheet", "ring", None) and o.get("assemble") is not False:
            continue   # owner 2026-12-04: "floating triangles represent what?" - shards assembling into an abstract shape say nothing
        at = o.get("at") if isinstance(o.get("at"), list) and len(o.get("at")) >= 2 else [(-0.8 + i * 0.8), 0]
        row = {"kind": o["kind"], "label": _txt(o.get("label"), 14), "color": o.get("color") if o.get("color") in COLORS else "",
               "at": [round(_num(at[0], -xmax, xmax, 0), 2), round(_num(at[1], -1, 1, 0), 2)],
               "size": o.get("size") if o.get("size") in ("s", "m", "l") else "m",
               "enter": round(_num(o.get("enter"), 0.2, max(0.4, duration - 1.6), 0.3 + i * 0.7), 2),
               "motion": o.get("motion") if o.get("motion") in MOTIONS else ""}
        k = o["kind"]
        if k == "room":
            if any(x["kind"] == "room" for x in out["objects"]): continue   # one place per shot
            for f_, ok in ROOM_OPTS.items():
                v = str(o.get(f_) or "").lower()
                if v in ok: row[f_] = v
            row.update(at=[0.0, 0.0], label="", enter=0.0, motion="fade")
            out["objects"].insert(0, row); continue
        if k == "fragments":
            row["into"] = o.get("into") if o.get("into") in ("airliner", "sphere", "sheet", "ring") else "sphere"
            row["assemble"] = o.get("assemble") is not False
        elif k == "path":
            row["points"] = _pts(o.get("points"), (2, 3), -1, 1, 8)
            if len(row["points"]) < 2: continue
        elif k == "screen":
            row["text"] = _txt(o.get("text") or o.get("label"), 8).upper()
            digits = re.findall(r"\d+(?:[.,]\d+)?", row["text"])
            if not row["text"] or any(d not in said for d in digits):   # a number the narration never says is not shown
                continue
        elif k == "bars":
            vals = [float(v) for v in (o.get("values") or []) if isinstance(v, (int, float))][:6]
            if len(vals) < 2 or any(str(int(v)) not in said and str(v) not in said for v in vals): continue
            row["values"] = vals
        elif k == "gauge":
            row["value"] = round(_num(o.get("value"), 0, 1, 0.7), 2)
        elif k == "arrow":
            row["turn"] = round(_num(o.get("turn"), -180, 180, 0))
        elif k == "extrude":
            row["points"] = _pts(o.get("points"), (2, 2), -100, 100, 24); row["depth"] = round(_num(o.get("depth"), 0.01, 0.2, 0.04), 3)
            if len(row["points"]) < 3: continue
        elif k == "lathe":
            row["profile"] = _pts(o.get("profile"), (2, 2), -100, 100, 24)
            if len(row["profile"]) < 2: continue
        out["objects"].append(row)
    if any(o["kind"] == "room" for o in out["objects"]):
        # 2026-12-09 (job 20261209_164758 b8): "a film production monitor ... in a dim editing room" got a room, the monitor
        # (a screen with no words) was dropped, and a bare neon floor rendered. The room is built only when the shot IS the
        # place (its subject: "a stone temple floor"); a place named only as the setting gets the props, no room.
        from . import engine_prompt
        if not engine_prompt.place_is_subject(idea if idea is not None else narration):
            out["objects"] = [o for o in out["objects"] if o["kind"] != "room"]
        else:
            text = str(narration or "")
            out["objects"] = [o for o in out["objects"] if o["kind"] not in ROOM_ONLY_IF_NAMED
                              or re.search(r"\b(" + ROOM_ONLY_IF_NAMED[o["kind"]] + r")", text, re.I)]
            out["room"] = True
    if not out["objects"]:
        raise ValueError("no object the scene template can draw")
    _one_label_each(out["objects"], portrait)
    return _setting(_fill_frame(out, narration, duration, portrait, idea), narration)


def _one_label_each(objs, portrait):
    """Gemini judge 2026-12-06, AI reckoning Short 0:00-0:05: two buildings both labelled "Big Tech" at x=+-0.5 on the tall frame.
    Their floor labels ran into each other ("BIG TECHTECH") and off both edges - garbled text sinking into the floor. A word
    is printed once per scene, and on a tall frame only under an object near enough the middle for it to fit."""
    seen = set()
    for o in objs:
        lab = (o.get("label") or "").strip().lower()
        if not lab: continue
        if lab in seen or (portrait and abs(o["at"][0]) > 0.4):
            o["label"] = ""
        else:
            seen.add(lab)


def _setting(out, narration):
    """Water under a scene about ships, canals, rivers or the sea, and lock walls when it is about a canal or a lock."""
    kinds = {o["kind"] for o in out["objects"]}
    if "room" in kinds: return out   # the place already has its own floor
    if WATER.search(str(narration or "")) and "water" not in kinds:
        out["objects"].insert(0, {"kind": "water", "label": "", "color": "", "at": [0.0, 0.0], "size": "m", "enter": 0.0, "motion": "fade"})
        if LOCK.search(str(narration or "")) and "walls" not in kinds:
            out["objects"].insert(1, {"kind": "walls", "label": "", "color": "", "at": [0.0, 0.0], "size": "m", "enter": 0.0, "motion": "fade"})
    return out


def floats(text):
    """True when a subject in this line belongs on water (a ship floats; it doesn't hover)."""
    return bool(WATER.search(str(text or "")))


def figure_label(narration):
    """The beat's headline figure as a screen can print it (max 8 characters): "one hundred twenty billion dollar" ->
    "$120B", "forty percent" -> "40%". None when the line says no figure."""
    from .atlas_beats import numbers, spelled_as_digits
    text = spelled_as_digits(narration or "")
    for raw in numbers(narration or ""):
        m = re.match(r"([-+]?)(\$?)([\d,]*\.?\d+)\s*(%|percent|per ?cent|thousand|million|billion|trillion|bn|m|k)?", raw.strip(), re.I)
        if not m:
            continue
        sign, cur, num, unit = m.group(1), m.group(2), m.group(3).replace(",", ""), (m.group(4) or "").lower()
        suffix = {"thousand": "K", "k": "K", "million": "M", "m": "M", "billion": "B", "bn": "B", "trillion": "T"}.get(unit, "")
        if unit in ("%", "percent", "per cent", "percent"):
            suffix = "%"
        after = text[text.find(num) + len(num):][:40] if num in text else ""
        if not cur and re.match(r"\s*(?:thousand|million|billion|trillion)?\s*(?:dollars?|usd)\b", after, re.I):
            cur = "$"
        label = f"{sign}{cur}{num}{suffix}"
        if len(label) <= 8:
            return label
    return None


SHOWS_FIGURE = re.compile(r"\b(screen|display|monitor|number|figure|digits?|chart|graph|counter|scoreboard|percent|statistic|"
                          r"data|dashboard|readout|price|total)s?\b", re.I)


def _fill_frame(out, narration, duration, portrait, idea=None):
    """Owner 2026-12-02: the Moody's glass scene was a blurred wall for its first second, then a thin line, a small tick and
    a question mark, and never showed the $120B it was about. Every scene now:
      - has its first object up by 0.4 s (later ones keep their order and spacing);
      - is one size bigger when it holds three objects or fewer;
      - shows the line's headline figure on a screen when no object prints it."""
    objs = out["objects"]
    nar = narration or ""
    # Drop stray screen labels whose numbers never appear in the beat narration (Herzl job: "16"/"19" screens).
    blob = f"{nar} {idea or ''}"
    objs = [o for o in objs if not (o.get("kind") == "screen" and o.get("text")
                                     and (re.fullmatch(r"(1[5-9]|20)\d\d", str(o["text"]))
                                          or re.fullmatch(r"\d{1,2}", str(o["text"])))
                                     and str(o["text"]) not in blob
                                     and not re.search(r"\b" + re.escape(str(o["text"])) + r"\b", blob, re.I))]
    out["objects"] = objs
    fig = None if out.get("room") else figure_label(narration)   # a place shows the place, not a figure on a screen
    # job 20261210_010852 b7/b8: a house / an aerial street got a big "16" screen from a number in the narration, and the 3D
    # check rejected both tries. The figure goes on a screen only when the visual idea shows a figure (or prints it).
    if fig and idea is not None:
        d = re.sub(r"[^\d]", "", fig)
        if not SHOWS_FIGURE.search(idea) and not (d and d in re.sub(r"[^\d]", "", idea)): fig = None
    digits = lambda t: re.sub(r"[^\d.]", "", str(t or ""))
    shown = any(o["kind"] == "bars" or (o["kind"] == "screen" and fig and digits(fig) and digits(fig) == digits(o.get("text"))) for o in objs)
    for o in objs:   # the AI's "120B" for a $120B line: printed the house way, once
        if fig and o["kind"] == "screen" and digits(fig) and digits(fig) == digits(o.get("text")):
            o["text"] = fig.upper()
    yearly = [o for o in objs if o["kind"] == "screen" and re.fullmatch(r"(1[5-9]|20)\d\d", o.get("text", ""))]
    if fig and not shown and yearly:
        # test 2026-12-02: the AI put "2030" on the screen of the $120B beat; the figure is the point, the year a label
        yearly[0]["text"] = fig.upper(); yearly[0]["size"] = "l"
    elif fig and not shown:
        objs.insert(0, {"kind": "screen", "label": "", "color": "", "text": fig.upper(), "at": [0.0, -0.1],
                        "size": "l", "enter": 0.3, "motion": "rise"})
        for o in objs[1:]:   # the others step aside so the figure stands in the middle
            if abs(o["at"][0]) < 0.35:
                o["at"][0] = round((0.55 if o["at"][0] >= 0 else -0.55) * (0.7 if portrait else 1.0), 2)
    first = min(o["enter"] for o in objs)
    if first > 0.4:
        for o in objs:
            o["enter"] = round(max(0.2, o["enter"] - (first - 0.3)), 2)
    if len(objs) <= 3:
        for o in objs:
            o["size"] = {"s": "m", "m": "l"}.get(o["size"], o["size"])
    return out


def last_look(key):
    return _LAST.get(str(key), "")


def remember(key, look):
    _LAST[str(key)] = look
