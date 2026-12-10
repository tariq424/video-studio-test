"""Search-engine curated stock footage (owner 2026-12-10: "open a private window, type the search right in the address bar ...
you will get a ton of free stock video links").

How it works, per stock query:
1. A private browser window (a fresh Playwright context: no cookies, no history, thrown away after) in Microsoft Edge, the
   query typed as an address-bar search (Edge's address bar searches Bing): "free stock video of <query> site:pexels.com",
   then the same for pixabay.com.
2. The results' single-clip links give the clips' ids (Bing wraps links as /ck/a?...&u=a1<base64>; those are decoded).
3. Each clip's file comes from that site's official API by id (keys in .env) - the clip PAGES are never scraped: the probe of
   2026-12-10 hit a Cloudflare check on the second Pexels page, while the API served all four clips Bing found.

Tested 2026-12-10 (G:/claude_work/plantest/edge_stock_matrix.py): 6 of 6 site:-filtered searches gave single-clip links;
an unfiltered search gave only category pages half the time; Mixkit's free file is 720p "personal use only" (not used).
A human check (CAPTCHA / "verify you are human") is never touched: it is logged, searching stops for the rest of THIS job
(owner 2026-12-10: no waiting, no retry later in the job; reset() at the next job's start) and the ladder moves on. Searches are spaced (GAP_S) and one at a time, like a person searching."""
import base64
import re
import threading
import time
import urllib.parse

SITES = ("pexels.com", "pixabay.com")
CLIP_ID = {"pexels.com": re.compile(r"https?://(?:www\.)?pexels\.com/video/[^?#]*?-(\d{3,})/?(?:[?#].*)?$", re.I),
           "pixabay.com": re.compile(r"https?://(?:www\.)?pixabay\.com/videos/[^?#]*?-(\d{3,})/?(?:[?#].*)?$", re.I)}
# a site's own search / category page in the results ("pexels.com/search/videos/hospital/"): its term goes to that site's API
TERM = {"pexels.com": re.compile(r"https?://(?:www\.)?pexels\.com/(?:[a-z-]+/)?search/videos/([^/?#]+)", re.I),
        "pixabay.com": re.compile(r"https?://(?:www\.)?pixabay\.com/videos/search/([^/?#]+)", re.I)}
CHECK = re.compile(r"captcha|unusual traffic|verify you are (a )?human|are you a robot|checking your browser|"
                   r"performing security verification|press and hold", re.I)
GAP_S = 6.0        # seconds between two searches
PER_SITE = 4       # clips taken from each site's results
_lock = threading.Lock()
_state = {"last": 0.0, "blocked": False, "rr": 0}


def reset():
    """A new job: searching is on again (a block lasts only for the job it happened in)."""
    _state["blocked"] = False


def real_url(h):
    """A Bing result href -> the target URL (Bing's /ck/a redirect decoded)."""
    q = urllib.parse.parse_qs(urllib.parse.urlparse(h or "").query).get("u", [""])[0]
    if q.startswith("a1"):
        try: return base64.urlsafe_b64decode(q[2:] + "=" * (-len(q[2:]) % 4)).decode("utf-8", "ignore")
        except Exception: pass
    return h or ""


def clip_ids(hrefs, site):
    """Result hrefs -> the clip ids of single-clip pages on one site, in result order."""
    out = []
    for h in hrefs:
        m = CLIP_ID[site].search(real_url(h))
        if m and m.group(1) not in out: out.append(m.group(1))
    return out


def terms(hrefs, site):
    """Result hrefs -> the search terms of the site's own search pages, in result order."""
    out = []
    for h in hrefs:
        m = TERM[site].search(real_url(h))
        t = urllib.parse.unquote(m.group(1)).replace("-", " ").replace("%20", " ").strip() if m else ""
        if t and t not in out: out.append(t)
    return out


def query_for(q, site):
    return f"free stock video of {q} site:{site}"


def _search(queries, log, timeout_s=45):
    """[(site, query)] -> {site: [hrefs]} from one private Edge window, or None when a human check showed (or no browser)."""
    from playwright.sync_api import sync_playwright
    found = {}
    with sync_playwright() as p:
        try:
            br = p.chromium.launch(channel="msedge", headless=False, args=["--window-position=-2400,0"])
        except Exception:
            br = p.chromium.launch(headless=False, args=["--window-position=-2400,0"])   # no Edge: Playwright's Chromium
        try:
            ctx = br.new_context(viewport={"width": 1400, "height": 900})   # private: a fresh profile, discarded on close
            ctx.set_default_timeout(timeout_s * 1000)
            page = ctx.new_page()
            for i, (site, sq) in enumerate(queries):
                wait = GAP_S - (time.time() - _state["last"])
                if wait > 0: time.sleep(wait)
                _state["last"] = time.time()
                page.goto("https://www.bing.com/search?q=" + urllib.parse.quote_plus(sq), wait_until="domcontentloaded")
                page.wait_for_timeout(2500)
                try: body = page.inner_text("body", timeout=5000)[:3000]
                except Exception: body = ""
                if CHECK.search(page.title() or "") or CHECK.search(body):
                    _state["blocked"] = True
                    log("  web stock: the search engine showed a human check - not touched; no more web stock searches in "
                        "this job, the ladder moves on")
                    return None
                found[site] = [a.get_attribute("href") or "" for a in page.query_selector_all("a[href]")]
        finally:
            br.close()
    return found


def _clips(site, hrefs, q, orient, log, want_long_side, keys):
    """One site's results -> candidates fetched by id from its API (else the site's matched search term through its API)."""
    from . import footage
    got = []
    for cid in clip_ids(hrefs, site)[:PER_SITE]:
        try:
            if site == "pexels.com":
                r = footage._get(f"https://api.pexels.com/videos/videos/{cid}", log, headers={"Authorization": keys["PEXELS_API_KEY"]})
                c = footage.pexels_cand(r.json(), orient, q, want_long_side) if r is not None and r.status_code == 200 else None
            else:
                r = footage._get("https://pixabay.com/api/videos/", log, {"key": keys["PIXABAY_API_KEY"], "id": cid})
                hits = (r.json().get("hits") or []) if r is not None and r.status_code == 200 else []
                c = footage.pixabay_cand(hits[0], orient, q, want_long_side) if hits else None
        except Exception as e:
            log(f"  web stock {site} {cid}: {str(e)[:80]}"); c = None
        if c:
            c["via"] = f"web search ({site})"; got.append(c)
    if not got:   # no single clip in the results: the term the engine matched on that site, through its API search
        for t in terms(hrefs, site)[:1]:
            fn = footage.pexels if site == "pexels.com" else footage.pixabay
            got = [dict(c, via=f"web search term '{t}' ({site})") for c in fn(t, orient, log, want_long_side)[:PER_SITE]]
    return got


def find(q, orient, log, want_long_side, sites=SITES):
    """Stock candidates for one query (the footage.py candidate format), search-engine curated, best first. [] on any trouble.
    owner 2026-12-10 ("don't just rely on Pexels ... rotate the target stock sites ... if one is broken, skip it and try the
    next"): each query goes to ONE site, taking turns; a site that gives nothing usable is skipped for the next one."""
    if not q or _state["blocked"]: return []
    from . import footage
    keys = footage._keys()
    sites = [s for s in sites if s in CLIP_ID and keys.get("PEXELS_API_KEY" if s == "pexels.com" else "PIXABAY_API_KEY")]
    if not sites: return []
    with _lock:   # one browser at a time, whatever thread asks
        k = _state["rr"] % len(sites); _state["rr"] += 1
        order = sites[k:] + sites[:k]
    for site in order:
        with _lock:
            try:
                found = _search([(site, query_for(q, site))], log)
            except Exception as e:
                log(f"  web stock '{q}' on {site}: search failed ({str(e)[:100]}); next site"); continue
        if found is None: return []   # a human check: searches are off (see _search)
        got = _clips(site, found.get(site) or [], q, orient, log, want_long_side, keys)
        if got:
            log(f"  web stock '{q}': {len(got)} clip(s) from {site}, curated by the search engine")
            return got
        log(f"  web stock '{q}': nothing usable from {site}; next site")
    return []
