"""Open sources (owner 2026-12-07): "a much wider net of sources ... ask gemini for content this way and get media. this is
perfectly legal" - and - "this is just one way of collecting content and it should be wired into the planner before render.
The way the rung fires must remain unchanged."

PLANNER STEP (before render), never a rung of its own:
  1. asks()     the script model writes, from the job's checked facts (story_facts) and its beats, a targeted ask per beat
                that names a real person / place / event / object ("Perseverance landing video from nasa.gov"), plus a
                generic backup ("an Indian Air Force officer in uniform") for news no archive holds;
  2. gemini()   ONE Gemini message per video carries every ask (the signed-in profile the Gemini judge uses; temporary chat;
                open_sources_per_day); Gemini answers with links, as plain URLs in a JSON block;
  3. resolve()  each link is followed to its media - a Commons file or category, a NASA / Library of Congress / Internet
                Archive item, a YouTube video, or a page of further links on the same archive (MAX_HOPS deep);
  4. verify     the licence is read on the SOURCE's own page (Gemini's word is never proof): Commons extmetadata (PD, CC0,
                CC BY, CC BY-SA), YouTube's own licence field (Creative Commons Attribution) from an uploader that owns it,
                LoC "no known restrictions", Internet Archive licenseurl, US federal agency hosts (17 U.S.C. 105). Anything
                else is dropped. A person's ask keeps only media whose own title / description names them.
  5. the verified items go to build/open_sources.json, and from there INTO THE EXISTING RUNGS' candidate lists, first in
     line: footage.fill (stock video) and photos.find (real photos) - which still rank, download, vision-check and credit
     them exactly as before. Nothing here fires a rung, skips one or changes its order.
Credits: every item carries its credit / licence like any Commons pick (description TASL block, licenses.json).
Settings: open_sources_on (true), open_sources_per_day (10), open_sources_max_asks (24)."""
import html
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urljoin, urlparse

import requests

UA = {"User-Agent": "VideoStudio/1.1 (https://github.com/tariq424/video-studio-test; personal explainer tool) python-requests",
      "Api-User-Agent": "VideoStudio/1.1 (https://github.com/tariq424/video-studio-test)"}
COMMONS = "https://commons.wikimedia.org/w/api.php"
MAX_HOPS = 2
PER_ASK = 6   # verified items kept per ask
# US federal works are public domain (17 U.S.C. 105); only agency hosts, never a state / city .gov
FEDERAL = ("nasa.gov", "dvidshub.net", "defense.gov", "af.mil", "army.mil", "navy.mil", "marines.mil", "spaceforce.mil",
           "noaa.gov", "usgs.gov", "nist.gov", "archives.gov", "nps.gov", "fws.gov", "energy.gov", "state.gov", "loc.gov")
NETWORKS = re.compile(r"\b(cnn|fox|msnbc|nbc|abc news|cbs|bbc|sky news|al jazeera|reuters|associated press|ap archive|"
                      r"compilation|vevo|full movie|trailer)\b", re.I)
VIDEO_EXT = (".mp4", ".webm", ".ogv", ".mov", ".m4v")
PHOTO_EXT = (".jpg", ".jpeg", ".png", ".tif", ".tiff")
STOP = set("that this with from have were what when they them their there about into over under than then also just only "
           "video photo photos image images footage clip archive official public domain free license licensed creative "
           "commons show find link links from".split())


# ------------------------------------------------------------------ 1. asks from the checked facts
ASKS = """You plan the visuals of a news / explainer video. Only PUBLIC-DOMAIN or CREATIVE-COMMONS media may be used.
Checked facts of this story (use ONLY these facts; never invent a person, date or event):
{facts}

Beats (id: narration):
{beats}

For each beat that names or shows a real person, place, event, organisation, vehicle or object someone could have filmed or
photographed, write:
 - "ask": a TARGETED request naming the archive most likely to hold it - e.g. "NASA Perseverance rover landing video from
   nasa.gov or images.nasa.gov", "Jimmy Carter at the 1978 Camp David signing, Carter Presidential Library or National
   Archives", "photo of <person> on Wikimedia Commons". Prefer: NASA, DVIDS (US Department of Defense - also joint exercises
   with other countries' forces), National Archives, presidential libraries, Library of Congress, NOAA / USGS / NIST,
   Internet Archive (Prelinger), Wikimedia Commons, official channels' Creative-Commons YouTube uploads.
 - "generic": a backup for when the exact moment does not exist in any free archive (recent news): the same KIND of subject,
   e.g. "Indian Air Force officer in uniform", "Indian Navy warship at sea", "Indian Air Force base".
 - "kind": "video" or "photo" (what would show it best); "person": the named person's full name, or "".
At most {n} items; skip beats with nothing concrete to show. Reply with JSON only:
{{"items": [{{"beat": "<id>", "kind": "video|photo", "ask": "...", "generic": "...", "person": ""}}]}}"""


def asks(cfg, job, beats, log=print, kind="explainer", facts=None):
    """beats: [(id, narration)] -> [{beat, kind, ask, generic, person}] (cached in <build|short>/open_sources_asks.json)."""
    f = Path(job) / _dir(kind) / "open_sources_asks.json"
    if f.is_file():
        try: return json.loads(f.read_text(encoding="utf-8"))
        except ValueError: pass
    from . import story_facts
    from .llm import LLM
    if facts is None:   # the Video Factory passes its own research brief
        try: facts = story_facts.load(cfg, job, lambda *_: None)
        except Exception: facts = {}
    ftxt = (facts if isinstance(facts, str) else json.dumps(facts, ensure_ascii=False))[:5000] if facts else "(none recorded: use only what the narration says)"
    btxt = "\n".join(f"{b}: {str(t)[:260]}" for b, t in beats)[:14000]
    from . import limits
    n = limits.cap(cfg, "open_sources_max_asks")   # owner 2026-12-16: no count cap -> up to one ask per beat
    if n is None: n = max(24, len(beats))
    def chk(j):
        if not isinstance(j.get("items"), list): raise ValueError("items must be a list")
    with LLM(cfg, log, lambda: False) as llm:
        j = llm.trace("open sources: asks").chat_json("You plan legal visuals. Reply with JSON only.",
                                                     ASKS.format(facts=ftxt, beats=btxt, n=n), max_tokens=4000, check=chk)
    ids = {b for b, _ in beats}
    out = [{"beat": str(x.get("beat")), "kind": "video" if str(x.get("kind")).lower() == "video" else "photo",
            "ask": str(x.get("ask") or "").strip()[:200], "generic": str(x.get("generic") or "").strip()[:120],
            "person": str(x.get("person") or "").strip()[:80]}
           for x in j["items"] if str(x.get("beat")) in ids and str(x.get("ask") or "").strip()][:n]
    f.parent.mkdir(parents=True, exist_ok=True); f.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    log(f"  open sources: {len(out)} targeted ask(s) from the checked facts")
    return out


# ------------------------------------------------------------------ 2. one Gemini message per video
GEMINI = """I make a faceless YouTube explainer and may only use PUBLIC-DOMAIN or CREATIVE-COMMONS media (US federal agency
works, NASA, DVIDS, National Archives / presidential libraries, Library of Congress "no known restrictions", Internet Archive
public domain, Wikimedia Commons PD / CC0 / CC BY / CC BY-SA, YouTube videos under "Creative Commons Attribution license
(reuse allowed)" uploaded by the footage's owner). For each numbered request give up to 4 DIRECT links to the media page or
file (not a Google search link). If the exact item does not exist in a free archive, give links for the backup in brackets.

{lines}

Answer with ONLY this JSON inside a ```json code block, the links as plain full URLs:
{{"results": [{{"n": 1, "links": ["https://..."]}}]}}"""


def _usage_file(cfg):
    return Path(cfg.get("jobs_dir") or r"F:\videos_test\jobs").parent / "open_sources_usage.json"


def allowed(cfg):
    if not cfg.get("open_sources_on", True): return False, "off in settings"
    try: u = json.loads(_usage_file(cfg).read_text(encoding="utf-8"))
    except (OSError, ValueError): u = {}
    if u.get(time.strftime("%Y-%m-%d"), 0) >= int(cfg.get("open_sources_per_day", 10)): return False, "daily limit reached"
    return True, ""


def _count(cfg):
    f = _usage_file(cfg); day = time.strftime("%Y-%m-%d")
    try: u = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError): u = {}
    u[day] = u.get(day, 0) + 1; f.write_text(json.dumps(u), encoding="utf-8")


def gemini_prompt(items):
    return GEMINI.format(lines="\n".join(f"{i + 1}. {x['ask']} [backup: {x['generic'] or 'none'}]" for i, x in enumerate(items)))


def parse_links(text, n_items):
    """Gemini's answer -> {item index: [urls]}. Tolerates a missing code block (URLs anywhere, numbered lines)."""
    out = {}
    m = re.search(r"\{[\s\S]*\"results\"[\s\S]*\}", text or "")
    if m:
        try:
            for r in json.loads(m.group(0)).get("results") or []:
                i = int(r.get("n") or 0) - 1
                if 0 <= i < n_items: out[i] = [str(u) for u in r.get("links") or [] if str(u).startswith("http")]
            return out
        except (ValueError, TypeError):
            pass
    cur = None
    for line in (text or "").splitlines():   # fallback: "3. ... https://..." lines
        k = re.match(r"\s*(\d+)[.)]", line)
        if k: cur = int(k.group(1)) - 1
        for u in re.findall(r"https?://[^\s)\]\"'<>]+", line):
            if cur is not None and 0 <= cur < n_items: out.setdefault(cur, []).append(u.rstrip(".,"))
    return out


def deepseek(cfg, items, log=print):
    """owner 2026-12-07: "if gemini don't answer you can query the deepseek. it should also give you links" - the same ask to
    the script model with its web search (DeepSeek's server-side search). -> {index: [urls]}; never raises."""
    try:
        from .llm import LLM
        c = dict(cfg, script_provider="deepseek")
        with LLM(c, log, lambda: False) as llm:
            ans = llm.trace("open sources: links").chat("You find public-domain and Creative-Commons media. Give real, direct URLs only.",
                                                         gemini_prompt(items), max_tokens=4000, web=True)
        got = parse_links(ans, len(items))
        log(f"  open sources: DeepSeek gave {sum(len(v) for v in got.values())} link(s) for {len(got)} of {len(items)} ask(s)")
        return got
    except Exception as e:
        log(f"  open sources: DeepSeek links not available ({type(e).__name__}: {str(e)[:140]})"); return {}


def gemini(cfg, items, log=print, timeout=600):
    """One message for all items -> {index: [urls]}. Never raises: a page problem returns {} (the archive APIs still run)."""
    ok, why = allowed(cfg)
    if not ok: log(f"  open sources: Gemini not asked ({why})"); return {}
    try:
        from playwright.sync_api import sync_playwright
        from . import imagegen as ig, gemini_check as gc
        prof = ig.profile_dir(cfg)
        if not prof.exists() or not any(prof.iterdir()): raise RuntimeError(f"no signed-in Google profile at {prof}")
        with sync_playwright() as pw:
            kw = dict(user_data_dir=str(prof), headless=False, viewport={"width": 1440, "height": 900},
                      args=["--disable-blink-features=AutomationControlled", "--window-position=-32000,0"])
            if cfg.get("flow_chrome"): kw["executable_path"] = cfg["flow_chrome"]
            else: kw["channel"] = "chrome"
            context = pw.chromium.launch_persistent_context(**kw)
            page = context.pages[0] if context.pages else context.new_page()
            try:
                page.goto(cfg.get("gemini_url") or ig.URL, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(5000)
                ig._check(page, "open"); ig._pause(cfg, log, "the open-sources ask", "gemini"); gc._temporary(page)
                before = len(ig._responses(page))
                box = ig._box(page)
                box.click(); page.keyboard.press("Control+A"); page.keyboard.press("Delete")   # a draft left by an earlier run
                ig._send(page, box, gemini_prompt(items))
                for _ in range(3):   # 2026-12-07 test: the long ask was typed but never sent - press Submit again
                    page.wait_for_timeout(12000)
                    if len(ig._responses(page)) > before: break
                    btn = page.locator("button[aria-label*='Submit' i], button[aria-label*='Send' i]").first
                    if btn.count() and btn.is_enabled(): btn.click()
                    else: box.click(); page.keyboard.press("Enter")
                ans = ig._wait_answer(page, before, timeout, "open sources")
                hrefs = []
                try:   # links Gemini rendered as anchors (their text may be shortened)
                    last = page.locator("model-response").last
                    hrefs = [a for a in last.locator("a[href]").evaluate_all("els => els.map(e => e.href)") if a.startswith("http")]
                except Exception: pass
                ig._answered("gemini"); _count(cfg)
            finally:
                context.close()
        got = parse_links(ans, len(items))
        if not got and hrefs: got = {0: hrefs}
        log(f"  open sources: Gemini gave {sum(len(v) for v in got.values())} link(s) for {len(got)} of {len(items)} ask(s)")
        return got
    except Exception as e:
        log(f"  open sources: Gemini not available ({type(e).__name__}: {str(e)[:140]}); archive searches only")
        return {}


# ------------------------------------------------------------------ 3-4. resolve a link to verified media
def _get(url, timeout=25, **kw):
    try:
        r = requests.get(url, headers=UA, timeout=timeout, **kw)
        return r if r.status_code == 200 else None
    except requests.RequestException:
        return None


def _host(u):
    return (urlparse(u).hostname or "").lower()


def _federal(u):
    h = _host(u)
    return any(h == d or h.endswith("." + d) for d in FEDERAL)


def unwrap(u):
    """A google.com/search?q=<url> or google redirect link -> the URL inside it."""
    p = urlparse(u)
    if p.hostname and "google." in p.hostname:
        q = parse_qs(p.query)
        for k in ("q", "url"):
            v = (q.get(k) or [""])[0]
            if v.startswith("http"): return unquote(v)
    return u


def _plain(s, n=200):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", str(s or "")))).strip()[:n]


def _item(kind, file, page, title, author, lic, lic_name, src, w=0, h=0, dur=0.0, desc=""):
    return {"kind": kind, "file": file, "page": page, "title": _plain(title, 120), "author": _plain(author, 80) or "unknown",
            "license": lic, "license_name": lic_name, "src": src, "w": int(w or 0), "h": int(h or 0), "dur": float(dur or 0),
            "desc": _plain(desc, 300)}


def _commons_files(titles):
    from .extra_footage import commons_licence
    out = []
    for i in range(0, len(titles), 20):
        r = _get(COMMONS, params={"action": "query", "format": "json", "titles": "|".join(titles[i:i + 20]), "prop": "imageinfo",
                                  "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 1920,
                                  "iiextmetadatafilter": "LicenseShortName|License|Artist|ImageDescription|ObjectName"})
        for p in (((r.json() if r else {}).get("query") or {}).get("pages") or {}).values():
            ii = (p.get("imageinfo") or [{}])[0]; meta = ii.get("extmetadata") or {}
            lic = commons_licence(meta)
            if not lic or not ii.get("url"): continue
            mime = str(ii.get("mime") or "")
            kind = "video" if mime.startswith("video/") or mime == "application/ogg" else "photo" if mime.startswith("image/") else ""
            if not kind: continue
            title = (meta.get("ObjectName") or {}).get("value") or p.get("title", "").replace("File:", "")
            out.append(_item(kind, ii.get("thumburl") if kind == "photo" and ii.get("thumburl") else ii["url"],
                             ii.get("descriptionurl") or "", title, (meta.get("Artist") or {}).get("value", ""), lic[0], lic[1],
                             "Wikimedia Commons", ii.get("width"), ii.get("height"), ii.get("duration"),
                             (meta.get("ImageDescription") or {}).get("value", "")))
    return out


def _commons_category(cat, limit=25, depth=2):
    """Files of a Commons category, and of its subcategories one level down (e.g. 'Videos of X' -> 'Videos of X in 2013')."""
    r = _get(COMMONS, params={"action": "query", "format": "json", "list": "categorymembers", "cmtitle": cat.replace("_", " "),
                              "cmtype": "file|subcat", "cmlimit": 50})
    mem = ((r.json() if r else {}).get("query") or {}).get("categorymembers") or []
    out = _commons_files([m["title"] for m in mem if m.get("ns") == 6][:limit])
    if depth > 0:
        for m in [m for m in mem if m.get("ns") == 14][:8]:
            if len(out) >= limit: break
            out += _commons_category(m["title"], limit - len(out), depth - 1)
    return out


def _commons_search(q, kind, limit=10):
    r = _get(COMMONS, params={"action": "query", "format": "json", "list": "search", "srnamespace": 6, "srlimit": limit,
                              "srsearch": f"{q} filetype:{'video' if kind == 'video' else 'bitmap'}"})
    return _commons_files([s["title"] for s in ((r.json() if r else {}).get("query") or {}).get("search") or []])


def _nasa(nasa_id=None, q=None, kind="photo", limit=8):
    """images.nasa.gov: an item by id, or a search. NASA media are PD (no NASA logo use implying endorsement)."""
    out = []
    if q:
        r = _get("https://images-api.nasa.gov/search", params={"q": q, "media_type": "video" if kind == "video" else "image"})
        ids = [(it.get("data") or [{}])[0] for it in (((r.json() if r else {}).get("collection") or {}).get("items") or [])[:limit]]
    else:
        r = _get("https://images-api.nasa.gov/search", params={"nasa_id": nasa_id})
        ids = [(it.get("data") or [{}])[0] for it in (((r.json() if r else {}).get("collection") or {}).get("items") or [])[:1]]
    for d in ids:
        a = _get(f"https://images-api.nasa.gov/asset/{quote(str(d.get('nasa_id') or ''))}")
        files = [x.get("href", "") for x in (((a.json() if a else {}).get("collection") or {}).get("items") or [])]
        k = "video" if d.get("media_type") == "video" else "photo"
        pick = [f for f in files if f.lower().endswith((VIDEO_EXT if k == "video" else PHOTO_EXT))]
        rank = (("~large", "~medium", "~orig", "~small") if k == "video" else ("~orig", "~large", "~medium", "~small"))
        pick = sorted(pick, key=lambda f: next((i for i, r in enumerate(rank) if r in f), 9))   # a video's ~orig can be GBs
        if pick:
            out.append(_item(k, pick[0].replace("http://", "https://"), f"https://images.nasa.gov/details/{quote(str(d.get('nasa_id')))}",
                             d.get("title"), d.get("photographer") or d.get("center") or "NASA", "pd", "Public domain (NASA)",
                             "NASA", desc=d.get("description")))
    return out


def _loc(url):
    """A Library of Congress item: kept only when its own rights say there are no known restrictions."""
    r = _get(url.split("?")[0].rstrip("/") + "/", params={"fo": "json"})
    if not r: return []
    try: j = r.json()
    except ValueError: return []
    it = j.get("item") or {}
    rights = " ".join(str(x) for x in ([it.get("rights_advisory"), it.get("rights_information"), j.get("rights")]) if x)
    if not (re.search(r"^\W*no known restrictions|public domain", rights, re.I) or j.get("unrestricted") is True): return []
    imgs = [u for u in (it.get("image_url") or j.get("image_url") or []) if isinstance(u, str)]
    for res in j.get("resources") or []:
        for k in ("largest", "larger", "large"):
            if res.get(k): imgs.append(res[k]); break
    if not imgs: return []
    best = imgs[-1].split("#")[0]
    best = best if best.startswith("http") else "https:" + best
    names = it.get("contributor_names") or [x.get("name") if isinstance(x, dict) else x for x in it.get("related_names") or []]
    return [_item("photo", best, url, it.get("title") or j.get("title"), ", ".join(str(n) for n in names if n)[:80] or "Library of Congress",
                  "pd", "No known restrictions (Library of Congress)", "Library of Congress",
                  desc=" ".join(it.get("summary") or []) if isinstance(it.get("summary"), list) else it.get("summary"))]


def _archive_org(url):
    ident = urlparse(url).path.split("/details/")[-1].split("/")[0]
    r = _get(f"https://archive.org/metadata/{ident}")
    if not r: return []
    j = r.json(); md = j.get("metadata") or {}
    lic = str(md.get("licenseurl") or "")
    coll = " ".join(md.get("collection") if isinstance(md.get("collection"), list) else [str(md.get("collection") or "")])
    if not (re.search(r"publicdomain|/zero/|creativecommons\.org/licenses/by(-sa)?/", lic) or "prelinger" in coll.lower()): return []
    if re.search(r"-nc|-nd", lic): return []
    name = "Public domain" if ("publicdomain" in lic or "/zero/" in lic or not lic) else "CC " + lic.split("/licenses/")[-1].split("/")[0].upper()
    files = j.get("files") or []
    vids = [f for f in files if str(f.get("name", "")).lower().endswith((".mp4",)) and "thumb" not in str(f.get("name"))]
    pics = [f for f in files if str(f.get("name", "")).lower().endswith((".jpg", ".png")) and "thumb" not in str(f.get("name"))]
    f = (vids or pics or [None])[0]
    if not f: return []
    return [_item("video" if vids else "photo", f"https://archive.org/download/{ident}/{quote(f['name'])}", url, md.get("title"),
                  md.get("creator") or "Internet Archive", "pd" if name == "Public domain" else "by", name, "Internet Archive",
                  dur=float(f.get("length") or 0) if vids else 0, desc=md.get("description"))]


def yt_ok():
    try:
        return subprocess.run([sys.executable, "-m", "yt_dlp", "--version"], capture_output=True, timeout=20).returncode == 0
    except Exception:
        return False


def _youtube(url):
    """A YouTube video under YouTube's own Creative Commons licence, from an uploader that owns it (no network / compilation)."""
    if not yt_ok(): return []
    try:
        p = subprocess.run([sys.executable, "-m", "yt_dlp", "-J", "--no-playlist", "--skip-download", url], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=90)
        j = json.loads(p.stdout or "{}")
    except Exception:
        return []
    if "creative commons" not in str(j.get("license") or "").lower(): return []
    who = str(j.get("channel") or j.get("uploader") or "")
    if NETWORKS.search(who) or NETWORKS.search(str(j.get("title") or "")): return []
    return [_item("video", url, j.get("webpage_url") or url, j.get("title"), who, "by", "CC BY 3.0 (YouTube Creative Commons)",
                  "YouTube (CC BY)", j.get("width"), j.get("height"), j.get("duration"), j.get("description"))]


def _page(url, hops):
    """A page on a federal archive host: its own media files (PD), else up to 10 further links on the same host."""
    r = _get(url)
    if not r or "html" not in r.headers.get("content-type", ""): return []
    t = r.text; base = r.url
    title = _plain((re.search(r"<title[^>]*>(.*?)</title>", t, re.I | re.S) or [None, ""])[1], 120)
    og = set(re.findall(r"<meta[^>]+property=[\"']og:(?:video|image)(?::url)?[\"'][^>]+content=[\"']([^\"']+)", t, re.I))
    files = {urljoin(base, h) for h in re.findall(r"(?:href|src)=[\"']([^\"']+)[\"']", t)
             if h.split("?")[0].lower().endswith(VIDEO_EXT + PHOTO_EXT)}
    out = []
    # the agency page is the licence source: its own og: media may sit on its CDN (DVIDS: cloudfront); other files must be on
    # an agency host
    for m in list(og) + [f for f in files if _federal(f)][:8]:
        k = "video" if m.split("?")[0].lower().endswith(VIDEO_EXT) else "photo"
        if k == "photo" and re.search(r"logo|icon|sprite|banner|seal", m, re.I): continue
        out.append(_item(k, m, url, title, _host(url), "pd", "Public domain (US federal work)", _host(url)))
    if out or hops <= 0: return out
    links = [urljoin(base, h) for h in re.findall(r"href=[\"']([^\"'#]+)[\"']", t)]
    links = [l for l in links if _host(l) == _host(base) and l != base and not l.lower().endswith((".css", ".js"))]
    for l in list(dict.fromkeys(links))[:10]:
        out += resolve(l, hops - 1)
        if len(out) >= PER_ASK: break
    return out


def resolve(url, hops=MAX_HOPS):
    """A link -> [verified media items] (possibly none). Never raises."""
    try:
        url = unwrap(url.strip())
        h = _host(url); path = unquote(urlparse(url).path)
        if h.endswith("wikimedia.org") or h.endswith("wikipedia.org"):
            if "/wiki/Category:" in path: return _commons_category(path.split("/wiki/")[-1])
            m = re.search(r"/wiki/((?:File|Image|Datei):.+)$", path)
            if m: return _commons_files([m.group(1).replace("Image:", "File:")])
            m = re.search(r"/wikipedia/commons/(?:thumb/)?[0-9a-f]/[0-9a-f]{2}/([^/]+)", path)
            if m: return _commons_files(["File:" + m.group(1)])
            return []
        if h in ("images.nasa.gov",) and "/details/" in path:
            return _nasa(nasa_id=path.split("/details/")[-1].strip("/"))
        if h.endswith("youtube.com") or h == "youtu.be":
            return _youtube(url) if ("watch" in url or h == "youtu.be" or "/shorts/" in path) else []
        if h.endswith("loc.gov") and re.search(r"/(item|resource|pictures/item)/", path):
            return _loc(url)
        if h == "archive.org" and "/details/" in path:
            return _archive_org(url)
        if h.endswith("dvidshub.net") and re.search(r"/(image|video)/\d+", path):   # owner 2026-12-08: its page's own PD mark + credit
            from . import dvids
            d = dvids.page(url)
            if not d or not d["pd"]: return []
            x = _item(d["kind"], d["video"] if d["kind"] == "video" and d["video"] else d["preview"], url, d["title"],
                      d["photographer"] or (f"courtesy of {d['courtesy']}" if d["courtesy"] else d["unit"] or "DVIDS"),
                      "pd", "Public domain (DVIDS)", "DVIDS", w=d["w"], h=d["h"])
            x["dvids"] = True; x["credit"] = d["credit"]
            return [x]
        if _federal(url):
            if path.lower().endswith(VIDEO_EXT + PHOTO_EXT):
                k = "video" if path.lower().endswith(VIDEO_EXT) else "photo"
                return [_item(k, url, url, Path(path).name, h, "pd", "Public domain (US federal work)", h)]
            return _page(url, hops)
    except Exception:
        return []
    return []


# ------------------------------------------------------------------ match, collect, and hand to the rungs
def _words(t):
    return {w[:6] for w in re.findall(r"[a-z][a-z0-9'-]{2,}", str(t or "").lower()) if w not in STOP}


def matches(item, ask):
    """The media is what was asked for: a person's ask needs their surname in the media's own title / description; any
    other ask needs one shared real word."""
    text = (item.get("title", "") + " " + item.get("desc", "")).lower()
    person = str(ask.get("person") or "").strip()
    if person:
        return person.split()[-1].lower() in text
    return bool(_words(ask.get("ask", "") + " " + ask.get("generic", "")) & _words(text))


# owner 2026-12-09: "you CAN use faces if you pull them from free media like DVIDS ... at the plan state and silently dropped if
# not found" - a beat that needs a person (named, or a kind of person: an officer, a sailor, an official) is also searched on
# DVIDS (US federal, public domain) directly in the plan, not only through Gemini's links
PEOPLE = re.compile(r"\b(person|people|man|men|woman|women|officer|officers|soldier|soldiers|sailor|sailors|airman|airmen|marine|"
                    r"marines|pilot|pilots|crew|troops|general|admiral|commander|official|officials|secretary|president|"
                    r"minister|leader|leaders|spokes\w*|face|faces|portrait|uniform)\b", re.I)


def wants_people(ask):
    return bool(str(ask.get("person") or "").strip()) or bool(PEOPLE.search(f"{ask.get('ask', '')} {ask.get('generic', '')}"))


def _dvids_search(ask, log=print):
    """DVIDS videos for a people ask, as planner items (public domain). Needs DVIDS_API_KEY; no key or no hit -> []."""
    try:
        from . import dvids, extra_footage
        key = dvids._api_key()
        if not key: return []
        q = ask.get("person") or ask.get("generic") or ask.get("ask")
        return [dict(_item("video", c["file"], c["page"], c["desc"].split(". ")[0], c["author"], "pd", "Public domain (DVIDS)",
                           "DVIDS", c.get("w"), c.get("h"), c.get("dur"), c.get("desc", "")), people=True)
                for c in extra_footage.dvids(q, "landscape", log, key)]
    except Exception:
        return []


def _search_backup(ask, log=print):
    """The archives searched directly (no Gemini): Commons, NASA for space topics, DVIDS for people."""
    q = ask.get("person") or ask.get("generic") or ask.get("ask")
    got = _commons_search(q, ask["kind"])
    if re.search(r"\b(nasa|rover|mars|moon|apollo|shuttle|space|orbit|rocket|astronaut|iss)\b", ask.get("ask", ""), re.I):
        got += _nasa(q=ask.get("ask"), kind=ask["kind"])
    if wants_people(ask):
        got += _dvids_search(ask, log)
    return got


def _dir(kind):
    return "short" if kind == "short" else "build"


def collect(cfg, job, beats, log=print, kind="explainer", facts=None, use_gemini=True):
    """PLANNER: asks -> one Gemini batch -> resolved, licence-verified, matching media per beat -> build/open_sources.json.
    beats: [(id, narration)]. -> {beat: [items]}. Never raises."""
    job = Path(job); f = job / _dir(kind) / "open_sources.json"
    if f.is_file():
        try: return json.loads(f.read_text(encoding="utf-8"))
        except ValueError: pass
    if not cfg.get("open_sources_on", True): return {}
    t0 = time.time()
    try: items = asks(cfg, job, beats, log, kind, facts)
    except Exception as e:
        log(f"  open sources: no asks ({type(e).__name__}: {str(e)[:120]})"); return {}
    if not items: return {}
    links = gemini(cfg, items, log) if use_gemini else {}
    if not links: links = deepseek(cfg, items, log)
    out, seen, tried = {}, set(), 0
    for i, a in enumerate(items):
        got = []
        for u in links.get(i, [])[:6]:
            tried += 1
            got += [x for x in resolve(u) if matches(x, a)]
        if len(got) < 2 or (wants_people(a) and not any(x.get("src") == "DVIDS" for x in got)):
            got += [x for x in _search_backup(a, log) if matches(x, a)]   # nothing found: silently nothing
        keep = []
        for x in got:
            if x["file"] in seen: continue
            seen.add(x["file"]); x["ask"] = a["ask"]; x["person"] = a.get("person", ""); keep.append(x)
        if keep: out.setdefault(a["beat"], []).extend(keep[:PER_ASK])
    f.parent.mkdir(parents=True, exist_ok=True)
    _tow(out, f.parent / "open_sources", log)
    f.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    n = sum(len(v) for v in out.values())
    log(f"  open sources: {n} licence-checked item(s) for {len(out)} of {len(beats)} beat(s) from {tried} link(s) "
        f"+ archive searches in {time.time() - t0:.0f}s ({_dir(kind)}/open_sources.json) - the rungs use them first")
    return out


YT_MAX, YT_SECS = 6, 180   # CC-BY YouTube videos copied per video, seconds of each
TOW = 3   # public-domain / CC0 photos per beat downloaded in the plan ("assets in tow")


def _tow(out, d, log):
    """Public-domain / CC0 photos (no attribution needed on screen) are downloaded now, so the existing still rung can hold
    them like any picture the walk made (render.climb_explainer seeds ctx["images"]). Big enough for 1080p only."""
    import hashlib, io
    from PIL import Image
    d.mkdir(parents=True, exist_ok=True); n = 0
    for items in out.values():
        k = 0
        for x in items:
            if k >= TOW or x["kind"] != "photo" or x.get("license") not in ("pd", "cc0"): continue
            if x.get("dvids"):   # full size through the signed-in DVIDS profile, else its preview; credited + disclaimer
                from . import dvids, config as _c
                got, _ = dvids.fetch(_c.load(), x["page"], d, log, job=d.parent.parent)
                if got: x["local"] = str(got); k += 1; n += 1
                continue
            p = d / (hashlib.sha1(x["file"].encode()).hexdigest()[:16] + ".jpg")
            if not p.is_file():
                r = _get(x["file"], timeout=60)
                try:
                    im = Image.open(io.BytesIO(r.content)).convert("RGB") if r else None
                except Exception:
                    im = None
                if im is None or im.width < 900: continue
                im.save(p, "JPEG", quality=92)
            x["local"] = str(p); k += 1; n += 1
    if n: log(f"  open sources: {n} public-domain photo(s) downloaded for the still rung")
    m = 0   # YouTube Creative-Commons videos: a local copy (first YT_SECS s, <= 1080p, no sound) for the stock rung to cut from
    for items in out.values():
        for x in items:
            if m >= YT_MAX or x["kind"] != "video" or not str(x.get("src", "")).startswith("YouTube"): continue
            p = d / (hashlib.sha1(x["file"].encode()).hexdigest()[:16] + ".mp4")
            if not p.is_file():
                try:
                    subprocess.run([sys.executable, "-m", "yt_dlp", "--quiet", "--no-warnings", "--no-playlist", "-f",
                                    "bv*[height<=1080][ext=mp4]/bv*[height<=1080]/b[height<=1080]", "--download-sections",
                                    f"*0-{YT_SECS}", "--remux-video", "mp4", "-o", str(p), x["file"]],
                                   capture_output=True, timeout=600)
                except Exception:
                    pass
            if p.is_file(): x["local"] = str(p); m += 1
    if m: log(f"  open sources: {m} Creative-Commons YouTube clip(s) saved for the stock rung")


def images(job, beat_id):
    """Downloaded public-domain photos of a beat (paths), for the walk's ctx["images"]."""
    return [Path(x["local"]) for x in load(job).get(beat_id) or [] if x.get("local") and Path(x["local"]).is_file()]


def load(job):
    """Both videos' planned media (the Short's beats b0.., the explainer's s0_1..)."""
    out = {}
    for d in ("short", "build"):
        try: out.update(json.loads((Path(job) / d / "open_sources.json").read_text(encoding="utf-8")))
        except (OSError, ValueError): pass
    return out


def stock_candidates(job, beat_id, orient="landscape"):
    """Planned videos of a beat in footage.search_slot's candidate format (the stock rung ranks / vets / fetches them as usual)."""
    out = []
    for x in load(job).get(beat_id) or []:
        if x["kind"] != "video": continue
        yt = (x.get("src") or "").startswith("YouTube")
        if yt and not (x.get("local") and Path(x["local"]).is_file()): continue   # YouTube: only its local copy can be cut
        if x.get("w") and x.get("h") and x["w"] <= x["h"]: continue
        out.append({"id": "os" + re.sub(r"[^A-Za-z0-9]", "", Path(urlparse(x["file"]).path).stem)[:40], "src": x["src"],
                    "orient": "landscape", "query": x.get("ask", ""), "dur": x.get("dur") or 0.0, "w": x.get("w") or 1920,
                    "h": x.get("h") or 1080, "file": x["local"] if yt else x["file"], "preview": x["local"] if yt else x["file"], "page": x["page"], "author": x["author"],
                    "license": x["license"], "desc": (x["title"] + ". " + x.get("desc", ""))[:300],
                    "credit": f"Video: \"{x['title'][:80]}\" by {x['author']}, {x['license_name']}{' (modified: cropped, reframed)' if modified(x['license']) else ''}, via {x['src']} - {x['page']}",
                    "clip_credit": f"Clip: {x['author'][:40]} · {x['src']} · {x['license_name']}{modified(x['license'])}"})
    return out


def modified(lic):
    """owner 2026-12-08 licence rule: CC BY / BY-SA media may be changed (we crop, scale and move it) with credit plus a
    notice that it was modified; public domain / CC0 need neither. ND is never used. -> " · modified" or ""."""
    return " · modified" if str(lic or "").lower().startswith("by") else ""


PHOTO_LIC = {"pd": "pdm", "cc0": "cc0", "by": "by", "by-sa": "by-sa"}


def photo_candidates(job, name):
    """Planned photos naming `name` (a story subject / person) in photos.find's candidate format."""
    if job is None: return []
    out, key = [], str(name or "").lower().split()[-1:] or [""]
    for items in load(job).values():
        for x in items:
            if x["kind"] != "photo" or x.get("license") not in PHOTO_LIC: continue
            if key[0] and key[0] not in (x["title"] + " " + x.get("desc", "") + " " + x.get("person", "")).lower(): continue
            out.append({"src": "Open sources/" + x["src"], "id": "os_" + re.sub(r"[^A-Za-z0-9]", "", x["file"])[-24:],
                        "url": x["file"], "title": x["title"], "creator": x["author"], "license": PHOTO_LIC[x["license"]],
                        "license_version": (re.search(r"(\d\.\d)", x["license_name"]) or [None, ""])[1],
                        "landing": x["page"], "w": x.get("w") or 0, "h": x.get("h") or 0, "tags": x.get("desc", "")[:300]})
    return out
