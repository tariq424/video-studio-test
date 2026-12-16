"""Render chart / card specs to 1920x1080 PNGs (dark documentary style)."""
import textwrap
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

BG, FG, MUT = "#0d1117", "#eef1f5", "#8b949e"
PAL = ["#4ea1ff", "#f5a524", "#ff5c5c", "#3ecf8e", "#b58cff", "#ff8ad8"]
plt.rcParams.update({"font.family": "DejaVu Sans", "text.color": FG, "axes.labelcolor": FG, "xtick.color": MUT,
                     "ytick.color": MUT, "axes.edgecolor": "#30363d", "axes.facecolor": BG, "figure.facecolor": BG, "font.size": 22})

def _fig(): return plt.figure(figsize=(19.2, 10.8), dpi=100)
def _wrap(t, w): return "\n".join(textwrap.wrap(str(t or ""), w))
def _title(f, t, sub=None):
    f.text(0.06, 0.88, _wrap(t, 60), fontsize=44, weight="bold", va="top")
    if sub: f.text(0.06, 0.78, _wrap(sub, 95), fontsize=24, color=MUT, va="top")
def _note(f, t):
    if t: f.text(0.06, 0.04, _wrap(t, 150), fontsize=17, color=MUT, style="italic")
def _ax(f):
    a = f.add_axes((0.08, 0.14, 0.86, 0.58))
    for s in ("top", "right"): a.spines[s].set_visible(False)
    a.grid(axis="y", color="#21262d"); a.set_axisbelow(True); return a
def _box(f, x, y, w, h, col):
    f.patches.append(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.01,rounding_size=0.02",
                                    transform=f.transFigure, fc=_BOX_FC[0], ec=col, lw=4))
_BOX_FC = ["#161b22"]   # see-through charts (over_backdrop) get a translucent box so the picture shows through

def _fmt(v, unit):
    s = f"{v:,.2f}".rstrip("0").rstrip(".") if isinstance(v, (int, float)) else str(v)
    return f"{unit}{s}" if unit in ("$", "£", "€") else f"{s}{unit or ''}"

def render(spec, out, transparent=False):
    """transparent: no page colour at all (the chart is laid over a picture by over_backdrop)."""
    if transparent:
        _BOX_FC[0] = (0.09, 0.11, 0.15, 0.45)
        try:
            with plt.rc_context({"axes.facecolor": "none", "figure.facecolor": "none"}):
                return _render(spec, out, True)
        finally:
            _BOX_FC[0] = "#161b22"
    return _render(spec, out, False)


def over_backdrop(spec, still, out, size=(1920, 1080)):
    """The chart over a lit backdrop (cards._bg: the picture blurred and lifted, else a lit gradient), on a translucent
    panel so the words read; the picture still shows at the edges, so the frame is never near black. -> Path."""
    import tempfile
    from pathlib import Path
    from PIL import Image, ImageDraw
    from . import cards
    W, H = size
    bg = cards._bg(still, (W, H)).convert("RGBA")
    panel = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    mx, my = int(W * 0.08), int(H * 0.10)   # Grok 12-16: a real safe area (8% / 10%), text never at the frame edge
    ImageDraw.Draw(panel).rounded_rectangle((mx, my, W - mx, H - my), radius=int(H * 0.03), fill=(10, 14, 22, 120))
    bg = Image.alpha_composite(bg, panel)
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "chart.png"
        render(spec, p, transparent=True)
        ch = Image.open(p).convert("RGBA").resize((W - 2 * mx, H - 2 * my), Image.LANCZOS)   # the chart inside the panel
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0)); layer.paste(ch, (mx, my), ch)
        im = Image.alpha_composite(bg, layer).convert("RGB")
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    im.save(out, quality=94)
    return Path(out)


def _render(spec, out, transparent):
    if spec.get("kind") == "hook" or (spec.get("lines") and spec.get("kind") not in ("title", "end", "stat", "quote", "bar", "line", "compare", "timeline", "cards")):
        # a Short-style hook card in a long-video plan: big text slide (it used to fall through to an EMPTY "cards" image)
        spec = {"kind": "title", "title": " ".join(str(x) for x in spec.get("lines") or []) or spec.get("text") or "", "subtitle": "", "credit": ""}
    k = spec.get("kind", "cards"); f = _fig()
    try:
        if k == "title":
            t = str(spec.get("title") or ""); fs = 72 if len(t) <= 34 else 62 if len(t) <= 60 else 54
            f.text(0.5, 0.70, _wrap(t, 26 if fs >= 62 else 32), ha="center", va="center", fontsize=fs, weight="bold", linespacing=1.1)
            f.text(0.5, 0.50, _wrap(spec.get("subtitle"), 80), ha="center", va="center", fontsize=30, color=PAL[1])
            f.text(0.5, 0.40, _wrap(spec.get("credit"), 100), ha="center", fontsize=22, color=MUT)
        elif k == "end":
            f.text(0.5, 0.60, _wrap(spec.get("text"), 40), ha="center", va="center", fontsize=58, weight="bold", linespacing=1.3)
            f.text(0.5, 0.30, _wrap(spec.get("credit"), 110), ha="center", fontsize=22, color=MUT)
        elif k == "stat":
            f.text(0.5, 0.58, str(spec.get("big", "")), ha="center", va="center", fontsize=150, weight="bold", color=PAL[1])
            f.text(0.5, 0.33, _wrap(spec.get("caption"), 60), ha="center", va="center", fontsize=38)
            _note(f, spec.get("note"))
        elif k == "quote":
            f.text(0.5, 0.58, "“" + _wrap(spec.get("text"), 44) + "”", ha="center", va="center", fontsize=50, weight="bold", linespacing=1.3)
            f.text(0.5, 0.25, "— " + str(spec.get("who", "")), ha="center", fontsize=30, color=PAL[1])
        elif k == "bar":
            _title(f, spec.get("title"), spec.get("subtitle")); a = _ax(f)
            labels = [_wrap(l, 18) for l in spec.get("labels", [])]; vals = [float(v) for v in spec.get("values", [])]
            n = min(len(labels), len(vals)); labels, vals = labels[:n], vals[:n]
            a.bar(range(n), vals, color=[PAL[i % len(PAL)] for i in range(n)], width=0.55)
            a.set_xticks(range(n)); a.set_xticklabels(labels, fontsize=22)
            # owner 2026-12-05 (s2_1 "The Sell-Off" was an empty 0..1 axis): drawdowns are negative, so the range spans
            # min..max through zero; a 0..max axis hid every negative bar
            hi, lo = max(vals + [0.0]), min(vals + [0.0]); span = (hi - lo) or 1.0
            a.set_ylim(lo - span * 0.18 if lo < 0 else 0, hi + span * 0.18 if hi > 0 else 0)
            if lo < 0: a.axhline(0, color=MUT, lw=1.5)
            for i, v in enumerate(vals):
                a.text(i, v + (span * 0.03 if v >= 0 else -span * 0.03), _fmt(v, spec.get("unit", "")), ha="center",
                       va="bottom" if v >= 0 else "top", fontsize=30, weight="bold")
            _note(f, spec.get("note"))
        elif k == "line":
            _title(f, spec.get("title"), spec.get("subtitle")); a = _ax(f)
            x, y = spec.get("x", []), [float(v) for v in spec.get("y", [])]
            n = min(len(x), len(y)); a.plot(list(range(n)), y[:n], color=PAL[1], lw=6, marker="o", ms=12)
            a.set_xticks(range(n)); a.set_xticklabels([str(v) for v in x[:n]])
            a.set_xlabel(spec.get("xlabel", "")); a.set_ylabel(spec.get("ylabel", ""))
            _note(f, spec.get("note"))
        elif k == "compare":
            _title(f, spec.get("title"))
            for x, side, col in [(0.06, spec.get("left", {}), PAL[2]), (0.52, spec.get("right", {}), PAL[3])]:
                _box(f, x, 0.16, 0.42, 0.54, col)
                f.text(x + 0.21, 0.66, _wrap(side.get("head"), 24), ha="center", va="top", fontsize=34, weight="bold", color=col)
                f.text(x + 0.21, 0.40, _wrap(side.get("body"), 34), ha="center", va="center", fontsize=28, linespacing=1.4)
        elif k == "timeline":
            _title(f, spec.get("title")); ev = spec.get("events", [])[:6]; n = max(len(ev), 1)
            a = f.add_axes((0.06, 0.2, 0.88, 0.45)); a.axis("off"); a.set_xlim(-0.5, n - 0.5); a.set_ylim(-1, 1)
            a.plot([-0.4, n - 0.6], [0, 0], color="#30363d", lw=6)
            for i, e in enumerate(ev):
                c = PAL[i % len(PAL)]; a.plot(i, 0, "o", ms=26, color=c)
                a.text(i, 0.22 if i % 2 == 0 else -0.28, str(e.get("when", "")), ha="center", va="bottom" if i % 2 == 0 else "top", fontsize=30, weight="bold", color=c)
                a.text(i, 0.55 if i % 2 == 0 else -0.62, _wrap(e.get("label"), 20), ha="center", va="bottom" if i % 2 == 0 else "top", fontsize=22)
        else:  # cards
            _title(f, spec.get("title")); it = spec.get("items", [])[:4]; n = max(len(it), 1)
            w = 0.88 / n - 0.02
            for i, c in enumerate(it):
                x = 0.06 + i * (w + 0.02); col = PAL[i % len(PAL)]
                _box(f, x, 0.16, w, 0.54, col)
                f.text(x + w / 2, 0.62, _wrap(c.get("head"), int(60 * w)), ha="center", va="top", fontsize=32, weight="bold", color=col)
                f.text(x + w / 2, 0.38, _wrap(c.get("body"), int(80 * w)), ha="center", va="center", fontsize=25, linespacing=1.4)
        f.savefig(out, dpi=100, facecolor="none" if transparent else BG, transparent=transparent)
    finally:
        plt.close(f)


# owner, 2026-11-19: a chart of four boxes all saying "Racing to build a general-purpose quantum computer" told the viewer
# nothing; neither does a curve marked "illustrative" (made-up numbers). Such a chart is not drawn: the slot becomes a
# picture and goes down the picture ladder (source footage, a screenshot of the subject, stock, recreation, parallax,
# Blender, HyperFrames...).
_UNITS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
                                         "fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * (i + 2) for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())}


def said_numbers(text):
    """Every number the narration says, as floats: digits ("$40 billion", "12.5%", "2,000") and words ("forty", "seventy-two",
    "twelve percent", "a hundred")."""
    import re as _re
    t = str(text or "").lower().replace(",", "")
    out = {float(x) for x in _re.findall(r"\d+(?:\.\d+)?", t)}
    words = _re.findall(r"[a-z]+", t.replace("-", " "))
    i = 0
    while i < len(words):
        w = words[i]; v = None
        if w in _TENS:
            v = _TENS[w]
            if i + 1 < len(words) and words[i + 1] in _UNITS and 0 < _UNITS[words[i + 1]] < 10: v += _UNITS[words[i + 1]]; i += 1
        elif w in _UNITS: v = _UNITS[w]
        elif w == "hundred": v = 100
        if v is not None:
            if i + 1 < len(words) and words[i + 1] == "hundred": v *= 100; i += 1
            out.add(float(v))
        i += 1
    return out


def salvage(spec, said):
    """owner 2026-12-05 ("why did chart fail?"): the writer marks a chart "illustrative" when it pads it with numbers nobody
    said, and the whole chart was thrown away - even "semis -40%, neoclouds -70%", which the narration says word for word.
    Keep only the points whose value the narration states; with 2+ such points the chart is drawn from them alone (the
    "illustrative" note goes), else None (the slot goes to the picture ladder as before)."""
    if not isinstance(spec, dict) or spec.get("kind") not in ("bar", "line"): return None
    nums = said_numbers(said)
    if not nums: return None
    def ok(v):
        try: return abs(float(v)) in nums
        except (TypeError, ValueError): return False
    if spec["kind"] == "bar":
        pts = [(l, v) for l, v in zip(spec.get("labels") or [], spec.get("values") or []) if ok(v)]
    else:
        pts = [(x, y) for x, y in zip(spec.get("x") or [], spec.get("y") or []) if ok(y)]
        if len(pts) == len(spec.get("y") or []) >= 2:
            out = {k: v for k, v in spec.items() if k != "note"}; out["subtitle"] = spec.get("subtitle") or ""; return out
    if len(pts) < 2 or len({str(v) for _, v in pts}) < 2: return None
    out = {k: v for k, v in spec.items() if k not in ("note", "x", "y", "xlabel")}
    out.update(kind="bar", labels=[str(l) for l, _ in pts], values=[v for _, v in pts])
    if spec["kind"] == "line": out.setdefault("unit", "")
    return out


def weak(spec):
    """-> why this chart carries no information ("" when it is fine)."""
    if not isinstance(spec, dict): return "no chart spec"
    k = spec.get("kind", "cards")
    note = " ".join(str(spec.get(x) or "") for x in ("note", "subtitle")).lower()
    if k in ("bar", "line") and any(w in note for w in ("illustrative", "hypothetical", "approximate shape", "not to scale")):
        return "its numbers are made up (marked illustrative)"
    if k == "cards":
        bodies = [" ".join(str((i or {}).get("body") or "").lower().split()) for i in spec.get("items") or []]
        bodies = [b for b in bodies if b]
        if len(bodies) >= 2 and len(set(bodies)) <= len(bodies) // 2: return "its boxes repeat the same text"
        if not bodies and not spec.get("lines"): return "its boxes are empty"
    if k in ("bar", "line"):
        vals = spec.get("values") if k == "bar" else spec.get("y")
        if not vals or len(set(map(str, vals))) < 2: return "it has no data to compare"
    if k == "compare":
        l, r = (spec.get("left") or {}), (spec.get("right") or {})
        if " ".join(str(l.get("body", "")).lower().split()) == " ".join(str(r.get("body", "")).lower().split()): return "both sides say the same"
    return ""
