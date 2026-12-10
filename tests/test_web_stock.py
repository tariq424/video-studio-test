"""Owner 2026-12-10: stock found by a private-window search (Edge address bar -> Bing, site:pexels.com / site:pixabay.com),
the files fetched by id from the sites' APIs; a human check is never touched."""
import base64
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import footage, web_stock  # noqa: E402


def _bing(url):
    return "https://www.bing.com/ck/a?!&&p=x&u=a1" + base64.urlsafe_b64encode(url.encode()).decode().rstrip("=") + "&ntb=1"


def test_bing_redirects_decode_and_only_single_clips_count():
    hrefs = [_bing("https://www.pexels.com/video/a-woman-having-a-headache-7297963/"),
             "https://www.pexels.com/search/videos/headache/",                       # a category page: no id
             "https://pixabay.com/videos/woman-headache-stress-migraine-228750/",
             "https://www.pexels.com/video/a-woman-having-a-headache-7297963/"]       # the same clip again
    assert web_stock.clip_ids(hrefs, "pexels.com") == ["7297963"]
    assert web_stock.clip_ids(hrefs, "pixabay.com") == ["228750"]
    assert web_stock.query_for("a woman having a headache", "pixabay.com").endswith("site:pixabay.com")


def test_find_fetches_by_id_and_interleaves_sites(monkeypatch):
    monkeypatch.setattr(footage, "_keys", lambda: {"PEXELS_API_KEY": "k", "PIXABAY_API_KEY": "k"})
    monkeypatch.setattr(web_stock, "_search", lambda qs, log: {
        "pexels.com": ["https://www.pexels.com/video/a-7297963/"], "pixabay.com": ["https://pixabay.com/videos/b-228750/"]})

    class R:
        status_code = 200
        def __init__(self, j): self._j = j
        def json(self): return self._j
    px = {"id": 7297963, "duration": 10, "url": "https://www.pexels.com/video/a-7297963/", "user": {"name": "K"},
          "video_files": [{"width": 3840, "height": 2160, "link": "https://x/px.mp4"}], "video_pictures": []}
    pb = {"hits": [{"id": 228750, "duration": 6, "pageURL": "p", "user": "z", "tags": "headache",
                    "videos": {"large": {"url": "https://x/pb.mp4", "width": 1920, "height": 1080}}}]}
    monkeypatch.setattr(footage, "_get", lambda url, log, params=None, headers=None, tries=3: R(px if "pexels" in url else pb))
    web_stock._state.update(blocked=False, rr=0)
    got = web_stock.find("a woman having a headache", "landscape", lambda m: None, 1920)
    assert [c["id"] for c in got] == ["px7297963"] and got[0]["via"].startswith("web search")   # one site per query
    got = web_stock.find("a woman having a headache", "landscape", lambda m: None, 1920)
    assert [c["id"] for c in got] == ["pb228750"]                                                 # the next query: the other site


def test_a_site_with_nothing_usable_is_skipped(monkeypatch):
    monkeypatch.setattr(footage, "_keys", lambda: {"PEXELS_API_KEY": "k", "PIXABAY_API_KEY": "k"})
    asked = []
    def search(qs, log):
        asked.append(qs[0][0]); return {qs[0][0]: []}   # no links at all on either site
    monkeypatch.setattr(web_stock, "_search", search)
    web_stock._state.update(blocked=False, rr=0)
    assert web_stock.find("x", "landscape", lambda m: None, 1920) == [] and asked == ["pexels.com", "pixabay.com"]


def test_a_human_check_turns_searches_off(monkeypatch):
    monkeypatch.setattr(footage, "_keys", lambda: {"PEXELS_API_KEY": "k"})
    def blocked(qs, log):
        web_stock._state["blocked"] = True; return None
    monkeypatch.setattr(web_stock, "_search", blocked)
    web_stock.reset()
    assert web_stock.find("x", "landscape", lambda m: None, 1920) == []
    monkeypatch.setattr(web_stock, "_search", lambda qs, log: (_ for _ in ()).throw(AssertionError("searched while blocked")))
    assert web_stock.find("x", "landscape", lambda m: None, 1920) == []   # the rest of this job: no searches
    web_stock.reset()                                                      # the next job: on again
    assert web_stock._state["blocked"] is False


def test_a_sites_search_page_gives_its_term():
    hrefs = [_bing("https://www.pexels.com/search/videos/hospital%20emergency/"), "https://pixabay.com/videos/search/emergency-room/"]
    assert web_stock.terms(hrefs, "pexels.com") == ["hospital emergency"]
    assert web_stock.terms(hrefs, "pixabay.com") == ["emergency room"]
