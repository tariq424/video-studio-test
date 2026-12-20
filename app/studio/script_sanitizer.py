"""Pre-render narration deduplication: cross-section and within-section repeats (Herzl-style stats, crop lists, commentary echo)."""
import re

_QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-"})
_ABBR = re.compile(r"(?:\b[A-Z]|\b(?:Mr|Mrs|Ms|Dr|St|Jr|Sr|vs|No))\.$")


def _unq(t):
    return str(t).translate(_QUOTES)


def _vo_sentences(text):
    out = []
    for piece in re.findall(r"\S.*?(?:[.!?]+[\"')”’]*(?=\s|$)|$)", " ".join(str(text or "").split())):
        if out and _ABBR.search(out[-1]):
            out[-1] += " " + piece
        else:
            out.append(piece)
    return out

_WORD = re.compile(r"[\w'-]+")
_DIGITS = re.compile(r"\d(?:[\d,.]*\d)?")
_COMMA_DIG = re.compile(r"\b(\d{1,3}(?:,\d{3})+(?:\.\d+)?)\b")

_ONES = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_MAG = [("trillion", 10 ** 12), ("billion", 10 ** 9), ("million", 10 ** 6), ("thousand", 10 ** 3), ("hundred", 100)]

_STOP = set(("a an the and or but so of to in on at for with from by as is was were be been are it its this that these those who "
             "what which when where how not no just only then than very really also even about into over up out says said say like "
             "he his him she her they them their we our you your i my me has have had do does did will would can could").split())
_NUMW = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
         "ten": "10", "eleven": "11", "twelve": "12", "thirteen": "13", "hundred": "100", "thousand": "1000"}
# Excluded from shared-number evidence (incl. spoken one..twelve after normalization).
_SMALL_NUM_MAX = 12
_YEAR_LO, _YEAR_HI = 1900, 2099
_ANAPHOR_START = re.compile(r"^(?:It'?s|It|They|This|That|Those|These)\b", re.I)

_CLAIM_STEMS = (
    "predat", "dump", "relocat", "reservoir", "influenza", "avian", "flu", "crop", "broccoli", "lettuce", "bean",
    "banana", "strawberr", "corn", "tomato", "feral", "chicken", "poultry", "remov", "cull", "trap", "nuisanc",
    "feed", "natural", "check", "predator", "poultry", "scienc", "studi", "popul",
)
_CROP_STEMS = {"broccoli", "lettuce", "bean", "banana", "strawberr", "corn", "tomato"}


def _stem(w):
    w = _NUMW.get(w, w)
    for suf in ("ing", "en", "ed", "es", "s"):
        if len(w) > 4 and w.endswith(suf):
            return w[:-len(suf)]
    return w


_OVERLAP_NUM_STEMS = {_stem(w) for w in (
    *_ONES, *_TENS, "hundred", "thousand", "million", "billion", "trillion", "nineteen", "twenty", "zero", "oh",
)}


def _parse_spoken_int(words, i):
    """Parse a spoken English number starting at words[i]; return (value, next_index) or None."""
    n = len(words)
    if i >= n:
        return None
    w = words[i].lower().strip("-'")
    if w == "oh" and i + 1 < n and words[i + 1].lower() in _ONES:
        return _ONES[words[i + 1].lower()], i + 2
    total, j, used = 0, i, False
    if w in _TENS and i + 2 < n and words[i + 1].lower() in ("oh",) + tuple(_ONES):
        if words[i + 1].lower() == "oh" and i + 2 < n and words[i + 2].lower() in _ONES:
            return _TENS[w] * 100 + _ONES[words[i + 2].lower()], i + 3
        if words[i + 1].lower() in _ONES:
            return _TENS[w] + _ONES[words[i + 1].lower()], i + 2
    while j < n:
        w = words[j].lower().strip("-'")
        if w == "and":
            j += 1
            continue
        if w in _ONES:
            total += _ONES[w]
            used, j = True, j + 1
            continue
        if w in _TENS:
            nxt = words[j + 1].lower() if j + 1 < n else ""
            if nxt in _ONES and nxt not in ("hundred", "thousand"):
                total += _TENS[w] + _ONES[nxt]
                used, j = True, j + 2
            else:
                total += _TENS[w]
                used, j = True, j + 1
            continue
        hit = False
        for mag, scale in _MAG:
            if w == mag:
                total = max(total, 1) * scale if used else scale
                used, hit, j = True, True, j + 1
                break
        if hit:
            continue
        break
    if not used:
        return None
    return int(total), j


_SPOKEN_YEAR = re.compile(
    r"\b(twenty|nineteen)\s+(?:(oh|zero)\s+(\w+)|(\w+)(?:[-\s]+(\w+))?)\b", re.I)
_SPOKEN_SHORTCUTS = (
    (re.compile(r"\bone thousand three hundred\b", re.I), "1300"),
    (re.compile(r"\bthirteen hundred\b", re.I), "1300"),
    (re.compile(r"\btwenty twenty[-\s]six\b", re.I), "2026"),
    (re.compile(r"\bnineteen eighty[-\s]seven\b", re.I), "1987"),
    (re.compile(r"\bnineteen oh[-\s]seven\b", re.I), "1907"),
)


def _year_word(tok):
    tok = tok.lower()
    if tok in _ONES:
        return _ONES[tok]
    if tok in _TENS:
        return _TENS[tok]
    return None


def _replace_spoken_numbers(text):
    """Replace spelled-out numbers and normalize comma-grouped digits for matching."""
    text = str(text or "")
    for pat, rep in _SPOKEN_SHORTCUTS:
        text = pat.sub(rep, text)

    def _year_sub(m):
        prefix = m.group(1).lower()
        base = 1900 if prefix == "nineteen" else 2000
        if m.group(2):
            rest = _year_word(m.group(3) or "")
            return str(base + rest) if rest is not None else m.group(0)
        w1, w2 = m.group(4), m.group(5)
        a = _year_word(w1 or "")
        if a is None:
            return m.group(0)
        if w2:
            b = _year_word(w2)
            if b is not None and w1.lower() in _TENS:
                return str(base + a + b)
            return str(base + a)
        return str(base + a) if prefix == "nineteen" and a < 100 else str(2000 + a if prefix == "twenty" and a < 100 else base + a)

    text = _SPOKEN_YEAR.sub(_year_sub, text)
    text = _COMMA_DIG.sub(lambda m: m.group(1).replace(",", ""), text)
    words = _WORD.findall(text)
    if not words:
        return text
    out, i, lb = [], 0, 0
    while i < len(words):
        parsed = _parse_spoken_int(words, i)
        if parsed:
            val, ni = parsed
            if lb < i:
                out.append(" ".join(words[lb:i]))
            out.append(str(val))
            lb, i = ni, ni
            continue
        # two-word year fragments already inside longer parses; catch "nineteen eighty seven"
        w = words[i].lower()
        if w in ("nineteen", "twenty") and i + 1 < len(words):
            w2 = words[i + 1].lower()
            if w2 in _TENS or w2 in _ONES:
                century = 1900 if w == "nineteen" else 2000
                rest = _TENS.get(w2, _ONES.get(w2, 0))
                if i + 2 < len(words) and words[i + 2].lower() in _ONES and w2 in _TENS:
                    rest = _TENS[w2] + _ONES[words[i + 2].lower()]
                    ni = i + 3
                elif w2 in _TENS:
                    ni = i + 2
                else:
                    ni = i + 2
                if lb < i:
                    out.append(" ".join(words[lb:i]))
                out.append(str(century + rest if w == "nineteen" and rest < 100 else (2000 + rest if w == "twenty" else century + rest)))
                lb, i = ni, ni
                continue
        i += 1
    if lb < len(words):
        out.append(" ".join(words[lb:]))
    return " ".join(out)


def _norm_match(t):
    t = _replace_spoken_numbers(t)
    t = " ".join(re.sub(r"[^\w\s]", " ", _unq(t).lower().replace("'", "")).split())
    t = re.sub(r"\b(\d+)\b", lambda m: str(int(m.group(1))), t)
    return t


def _number_set(t):
    t = _replace_spoken_numbers(t)
    return {str(int(float(x.replace(",", "")))) for x in _DIGITS.findall(t)}


def _content_words(t):
    toks = [x.lower().strip("'-") for x in _WORD.findall(_unq(t))]
    return {_stem(x) for x in toks if x and x not in _STOP and len(x) > 1}


def _overlap_words(word_set):
    return {w for w in word_set if w not in _OVERLAP_NUM_STEMS}


def _int_num(tok):
    try:
        return int(float(str(tok).replace(",", "")))
    except (TypeError, ValueError):
        return None


def _significant_nums(nums):
    out = set()
    for n in nums:
        v = _int_num(n)
        if v is None:
            continue
        if v <= _SMALL_NUM_MAX:
            continue
        if _YEAR_LO <= v <= _YEAR_HI:
            continue
        out.add(str(v))
    return out


def _novel_word_ratio(new_words, prior_words):
    if not new_words:
        return 0.0
    return len(new_words - prior_words) / len(new_words)


def _starts_anaphor(sent):
    return bool(_ANAPHOR_START.match(str(sent or "").strip()))


def _elaborates_prior(anaphor_sent, antecedent_sent):
    aw = _overlap_words(_content_words(anaphor_sent))
    bw = _overlap_words(_content_words(antecedent_sent))
    if not aw:
        return True
    return _jaccard(aw, bw) >= 0.38


def _pair_introduces_new(sent_a, sent_b, prior_sigs):
    prior_words = set()
    for ps in prior_sigs:
        prior_words |= ps.get("owords", ps["words"])
    combo = _overlap_words(_content_words(sent_a)) | _overlap_words(_content_words(sent_b))
    if len(combo - prior_words) >= 4:
        return True
    return _novel_word_ratio(combo, prior_words) >= 0.42


def _clean_vo(text):
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    t = re.sub(r"\s+([.!?])", r"\1", t)
    t = re.sub(r"([.!?])\s*([.!?])+", r"\1", t)
    t = re.sub(r"(?<=[a-z])\.\s+\.", ".", t, flags=re.I)
    return t.strip()


def _bigrams(words):
    ws = sorted(words)
    if len(ws) < 2:
        return set()
    return {(ws[i], ws[i + 1]) for i in range(len(ws) - 1)}


def _jaccard(a, b):
    if not a or not b:
        return 0.0
    u = a | b
    return len(a & b) / len(u) if u else 0.0


def _entities(t):
    return {w.lower() for w in re.findall(r"[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?", _unq(t))}


def _claim_overlap(wa, wb):
    return sum(1 for c in _CLAIM_STEMS if any(c in x for x in wa) and any(c in x for x in wb))


def _crop_hits(words):
    return {c for c in _CROP_STEMS if any(c in x for x in words)}


def _sent_sig(sent):
    cw = _content_words(sent)
    ow = _overlap_words(cw)
    return {
        "norm": _norm_match(sent), "nums": _number_set(sent), "words": cw, "owords": ow,
        "bigrams": _bigrams(ow), "entities": _entities(sent),
    }


def sentences_redundant(new_sent, prior_sigs, *, near_word=0.58, near_bi=0.42):
    """True when new_sent largely repeats something in prior_sigs (cross-section or earlier in section)."""
    ns = _sent_sig(new_sent)
    if len(ns["owords"]) < 4 and not _significant_nums(ns["nums"]):
        return False
    for ps in prior_sigs:
        if ns["norm"] == ps["norm"]:
            return True
        if len(ns["norm"].split()) >= 6 and ns["norm"] in ps["norm"]:
            return True
        if len(ps["norm"].split()) >= 6 and ps["norm"] in ns["norm"]:
            return True
        shared_nums = ns["nums"] & ps["nums"]
        significant = _significant_nums(shared_nums)
        nw, pw = ns["owords"], ps.get("owords", ps["words"])
        wj = _jaccard(nw, pw)
        bj = _jaccard(ns["bigrams"], ps["bigrams"])
        overlap_words = nw & pw
        if significant:
            claims = _claim_overlap(ns["words"], ps["words"])
            low_novel = _novel_word_ratio(nw, pw) < 0.38
            if low_novel and (wj >= 0.18 or len(overlap_words) >= 3):
                return True
            if low_novel and claims >= 1 and wj >= 0.10:
                return True
            if claims >= 2 and (wj >= 0.12 or len(overlap_words) >= 2):
                return True
            if claims >= 1 and len(overlap_words) >= 2 and wj >= 0.20 and _novel_word_ratio(nw, pw) < 0.65:
                return True
        shared_years = {n for n in shared_nums if (v := _int_num(n)) and _YEAR_LO <= v <= _YEAR_HI}
        if shared_years and not significant:
            if wj >= 0.30 and len(overlap_words) >= 3:
                return True
            if wj >= 0.25 and _claim_overlap(ns["words"], ps["words"]) >= 2:
                return True
        if len(_crop_hits(ns["words"]) & _crop_hits(ps["words"])) >= 4:
            return True
        sig_any = significant or _significant_nums(shared_nums)
        if wj >= near_word and (sig_any or bj >= 0.25):
            return True
        if bj >= near_bi and wj >= 0.30:
            return True
        if significant and bj >= 0.30 and _novel_word_ratio(nw, pw) < 0.45:
            return True
        if significant and len(overlap_words) >= 2 and _claim_overlap(ns["words"], ps["words"]) >= 1:
            if _novel_word_ratio(nw, pw) < 0.42:
                return True
        ent = ns["entities"] & ps["entities"]
        if ent and wj >= 0.22 and _claim_overlap(ns["words"], ps["words"]) >= 1:
            return True
        nat = "natural" in ns["words"] and "natural" in ps["words"]
        predish = any("predat" in x or x in ("check", "zero", "almost") for x in ns["words"] | ps["words"])
        if nat and predish and wj >= 0.08:
            return True
        if "predat" in ns["norm"] or "predat" in ps["norm"]:
            if nat and any(x in ns["words"] | ps["words"] for x in ("check", "zero", "almost")):
                return True
        comm_sig = significant or _significant_nums(shared_nums)
        if _is_commentary_take(new_sent) and (comm_sig or _claim_overlap(ns["words"], ps["words"]) >= 1) and wj >= 0.08:
            return True
    return False


def _is_commentary_take(sent):
    lo = _unq(sent).lower()
    return lo.startswith("our take:") or lo.startswith("honestly,")


def sanitize_script(plan, log=print):
    """Drop duplicate narration sentences across and within sections/beats. Returns count dropped."""
    secs = [s for s in (plan.get("sections") or []) if not s.get("cta") and s.get("vo")]
    prior = []
    dropped = 0
    for si, s in enumerate(secs):
        sents = _vo_sentences(s["vo"])
        kept, local = [], []
        j = 0
        while j < len(sents):
            sent = sents[j]
            exact_prior = prior + local
            is_opening_hook = si == 0 and j == 0 and not kept
            drop = sentences_redundant(sent, exact_prior)
            sn = _sent_sig(sent)["norm"]
            exact_dup = any(sn == p["norm"] for p in exact_prior)
            if drop and j + 1 < len(sents) and _starts_anaphor(sents[j + 1]):
                if not exact_dup and _pair_introduces_new(sent, sents[j + 1], exact_prior):
                    drop = False
            if drop:
                if is_opening_hook and not exact_dup:
                    drop = False
            if drop:
                if j + 1 < len(sents) and _starts_anaphor(sents[j + 1]) and _elaborates_prior(sents[j + 1], sent):
                    if _is_commentary_take(sent):
                        log(f"  {s.get('id')}: dropped commentary repeating earlier narration: \"{sent[:70]}\"")
                    else:
                        log(f"  {s.get('id')}: dropped cross-section repeat: \"{sent[:70]}\"")
                    dropped += 1
                    follow = sents[j + 1]
                    log(f"  {s.get('id')}: dropped dangling follow-up: \"{follow[:70]}\"")
                    dropped += 1
                    j += 2
                    continue
                if _is_commentary_take(sent):
                    log(f"  {s.get('id')}: dropped commentary repeating earlier narration: \"{sent[:70]}\"")
                else:
                    log(f"  {s.get('id')}: dropped cross-section repeat: \"{sent[:70]}\"")
                dropped += 1
                j += 1
                continue
            kept.append(sent)
            sig = _sent_sig(sent)
            local.append(sig)
            prior.append(sig)
            j += 1
        if not kept and sents:
            if len(sents) > 1:
                kept = [sents[0]]
                prior.append(_sent_sig(kept[0]))
            else:
                s["vo"] = ""
                continue
        if kept != sents:
            s["vo"] = _clean_vo(" ".join(kept))
        else:
            s["vo"] = _clean_vo(s.get("vo") or "")
    if dropped:
        log(f"script sanitizer: dropped {dropped} duplicate sentence(s)")
    return dropped


_SPOKEN_TENS = re.compile(r"(twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)(-[a-z]+)?|hundreds?|thousands?|millions?|billions?")


def _key_nums(sent):
    """Significant numbers of a sentence, digits or spelled (sixty-four)."""
    ws = {x.lower().strip("'-.,") for x in _WORD.findall(_unq(sent))}
    return _significant_nums(_number_set(sent)) | {w for w in ws if _SPOKEN_TENS.fullmatch(w)}


def _restates(sent, earlier, *, num_ov=0.35, word_ov=0.5, min_shared=5):
    """True when sent restates the fact of one earlier sentence: its key numbers all stated together there with enough shared
    words, or (no key numbers) most of its content words already said there."""
    ns = _key_nums(sent); ws = _overlap_words(_content_words(sent)) - ns
    if not ws: return False
    for e in earlier:
        en, ew = e["nums"], e["words"]
        shared = ws & ew
        if not shared: continue
        ratio = len(shared) / max(1, min(len(ws), len(ew)))
        if ns and ns <= en and ratio >= num_ov and len(shared) >= (2 if len(ns) >= 2 else 3): return True
        if not ns and ratio >= word_ov and len(shared) >= min_shared: return True
    return False


def drop_restated_facts(plan, log=print):
    """Phase B 2026-12-19 (horses job 20261219_004047: the 64/62/63 chromosome fact in five sections, 35 near pairs under the
    sentence thresholds): a later section that restates a fact an earlier section already made loses that sentence. The
    opening hook and each section's last remaining sentence are kept. Returns count dropped."""
    secs = [s for s in (plan.get("sections") or []) if not s.get("cta") and s.get("vo")]
    earlier, dropped = [], 0
    for si, s in enumerate(secs):
        sents = _vo_sentences(s["vo"]); kept = []; mine = []
        for j, sent in enumerate(sents):
            left = len(sents) - j - 1
            if si > 0 and (kept or left) and _restates(sent, earlier):
                log(f"  {s.get('id')}: dropped restated fact (said in an earlier section): \"{sent[:70]}\"")
                dropped += 1; continue
            kept.append(sent)
            kn = _key_nums(sent); mine.append({"nums": kn, "words": _overlap_words(_content_words(sent)) - kn})
        if not kept and sents: kept = [sents[-1]]
        if kept != sents: s["vo"] = _clean_vo(" ".join(kept))
        earlier.extend(mine)
    if dropped: log(f"script sanitizer: dropped {dropped} restated fact(s)")
    return dropped


def drop_cross_section_claims(plan, log=print):
    """Compatibility entry: run the unified sanitizer."""
    return sanitize_script(plan, log=log)


_PODCAST_PHRASES = (
    (re.compile(r"\b[Tt]he host of the podcast\b"), "The story"),
    (re.compile(r"\b[Tt]he podcast\b"), "The brief"),
    (re.compile(r"\b[Tt]his episode\b"), "this material"),
    (re.compile(r"\b[Tt]he host\b"), "the writer"),
    (re.compile(r"\b[Tt]he episode\b"), "the material"),
)


def strip_podcast_framing(plan, meta, log=print):
    """For pasted-text / non-URL briefs: remove podcast-style source framing from narration."""
    from .source_visuals import external_source
    if external_source(meta):
        return 0
    n = 0
    for s in plan.get("sections") or []:
        vo = str(s.get("vo") or "")
        new = vo
        for pat, rep in _PODCAST_PHRASES:
            new = pat.sub(rep, new)
        new = re.sub(r"\s+", " ", new).strip()
        if new != vo:
            s["vo"] = new
            n += 1
    sp = str(plan.get("source_spoken") or "")
    if sp:
        nu = sp
        for pat, rep in _PODCAST_PHRASES:
            nu = pat.sub(rep.lower() if rep[0].isupper() and pat.pattern.startswith("\\b[Tt]") else rep, nu)
        if "podcast" in nu.lower():
            nu = re.sub(r"(?i)\b\w*\s*podcast\w*\b", "the written brief", nu)
        nu = re.sub(r"\s+", " ", nu).strip()
        if nu != sp:
            plan["source_spoken"] = nu
            n += 1
    if n:
        log(f"script sanitizer: rephrased podcast framing in {n} place(s) (text brief, not a podcast)")
    return n