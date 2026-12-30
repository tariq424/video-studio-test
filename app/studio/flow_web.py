"""Video Studio's own Google Flow browser code (owner 2026-12-06: "nothing in this project should be importing from video
factory. this is a self contained project. we need our own code in our own repository").

Used by scripts/flow_batch_driver.py (a subprocess), so it imports nothing heavy at module level. Pieces:
  open_browser(cfg)      a real Chrome on Video Studio's OWN profile (flow_profile_dir, default <repo>/profiles/flow) with a
                         CDP port (flow_cdp_port, default 9232); attaches when it is already running. One driver at a time:
                         a lock file beside the profile.
  signed_in(page)        Flow's editor or the Google account avatar is on the page; a sign-in host is not.
  new_project / open_project / send (ONE Agent message) / tiles / video_src / approve / download
  check_session(page, our_text)   raises Flagged on a rate-limit or unusual-activity notice (about the session, not the
                         prompt); returns a quoted refusal for a prompt refusal.
  match(rows, tiles)     "S03 ..." titles -> scenes (the leftovers are matched by the driver with Video Studio's own LLM).
The profile must be signed in to Google Flow once by the owner: python scripts/flow_signin.py."""
import base64
import json
import os
import re
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FLOW_HOME = "https://flow.google.com/"
SIGNIN_HOSTS = ("accounts.google.com/signin", "accounts.google.com/servicelogin", "accounts.google.com/v3/signin",
                "flow.google.com/about")
FLAG_WORDS = ("unusual activity", "suspicious activity", "rate limit", "too many requests",
              "browser extensions that modify the page")
REFUSAL_WORDS = ("violates", "violation", "content policy", "couldn't generate", "could not generate", "unable to generate",
                 "wasn't created", "was not created", "try a different prompt", "can't create", "cannot create",
                 "can't help with", "not able to create", "not able to generate",
                 "unable to create", "against our policies", "against the policy", "real people", "public figures",
                 "identifiable people")
SEND_BUTTONS = ("button[aria-label='Start generation']", "button[aria-label*='Send' i]", "button[aria-label*='Submit' i]",
                "button:has(i:text('arrow_forward'))", "button[type='submit']")

SCENE_PREAMBLE = """Make exactly ONE separate image for each scene below, in order.
- When a scene names a reference image in this project, use that image as an ingredient so the person, place or object
  looks the same.
- Every scene is its own photorealistic, cinematic 16:9 shot with the camera framing it describes. NARRATION lines are
  context only, never words in the picture. No text, captions, letters, logos, watermarks, collages or grids.
- Use Nano Banana for the still images. Save each as a separate project asset.
- Title each item with its scene label first, exactly as given, e.g. "S03 harbour at dawn".
- When done, list each scene with done or failed."""


class Blocker(Exception):
    """A step cannot run now, with the reason (signed out, busy, the page changed)."""


class SignedOut(Blocker):
    """Google showed a sign-in page. Stop at once and touch nothing more until the owner signs in again (12-16: a 4th probe
    in a row got the profile signed out and an audio CAPTCHA)."""


class Flagged(Blocker):
    """Google flagged the browser session (unusual activity, rate limit): not a prompt refusal. Stop, never retry."""


def log(msg):
    print(msg, flush=True)


def profile_dir(cfg):
    """Video Studio's signed-in Flow profile: the media routes' own (<media_routes data>/profiles/flow, signed in since
    2026-11-17). 2026-12-06: a second, empty profile here left the Flow batch 'not signed in' and 40 beats fell to stock."""
    if (cfg or {}).get("flow_profile_dir"): return Path(cfg["flow_profile_dir"])
    from . import mediaroutes
    return mediaroutes.data_dir(cfg or {}) / "profiles" / "flow"


_STATE = {"cfg": None, "signin": False}
COOLDOWN_S = 90   # flow_web_cooldown_s: least time between two opens of the Flow browser (Grok 12-16)


def _state_file(cfg):
    return profile_dir(cfg).with_name("flow_web_state.json")


def _read_state(cfg):
    try: return json.loads(_state_file(cfg).read_text(encoding="utf-8"))
    except (OSError, ValueError): return {}


def _write_state(cfg, **kw):
    st = dict(_read_state(cfg), **kw)
    try:
        f = _state_file(cfg); f.parent.mkdir(parents=True, exist_ok=True); f.write_text(json.dumps(st), encoding="utf-8")
    except OSError:
        pass
    return st


SIGNIN_BACKOFF_S = (3600, 14400, 86400)   # Grok 12-16: after a window with no sign-in, reopen after 1 h, 4 h, then daily


def request_signin(cfg, why=""):
    """Owner 2026-12-16: "if flow profile is failing open browser for another sign in". Opens scripts/flow_signin.py ON SCREEN
    (its own process: it waits for the Flow lock, then up to 15 min for the owner). Nothing is typed for the owner - the
    sign-in, password and codes are theirs. The first window opens at once, the next ones back off (SIGNIN_BACKOFF_S) until a
    sign-in succeeds; never under tests. -> True if opened."""
    if os.environ.get("PYTEST_CURRENT_TEST") or not (cfg or {}).get("flow_signin_auto_open", True): return False
    st = _read_state(cfg)
    tries = int(st.get("signin_tries") or 0)
    if tries and time.time() - float(st.get("signin_opened_at") or 0) < SIGNIN_BACKOFF_S[min(tries, len(SIGNIN_BACKOFF_S)) - 1]:
        return False
    script = ROOT / "scripts" / "flow_signin.py"
    if not script.is_file(): return False
    import sys
    from studio import winhide   # its Chrome sign-in window shows; the helper's own console never does
    flags = winhide.flags()
    try:
        subprocess.Popen([winhide.hidden_python(), str(script)], cwd=str(ROOT), creationflags=flags,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    except OSError as e:
        log(f"Flow sign-in window not opened ({e})"); return False
    _write_state(cfg, signin_opened_at=time.time(), signin_tries=tries + 1)
    log(f"Flow is signed out{f' ({why})' if why else ''} - opened the sign-in window on screen for the owner")
    return True


def stop_on_signin(page):
    """Any accounts.google.com page outside the owner's sign-in run: mark the profile signed out and stop (SignedOut).
    Later runs refuse to open Flow until scripts/flow_signin.py succeeds."""
    url = str(getattr(page, "url", "") or "").lower()
    if _STATE["signin"] or not ("accounts.google.com" in url or any(h in url for h in SIGNIN_HOSTS)): return
    if _STATE["cfg"] is not None:
        _write_state(_STATE["cfg"], signed_out_at=time.time(), signed_out_url=url[:120])
        request_signin(_STATE["cfg"], "Google showed a sign-in page")
    raise SignedOut("Google showed a sign-in page - stopped; run scripts/flow_signin.py once and sign in")


def cdp_port(cfg):
    return int((cfg or {}).get("flow_cdp_port") or 9232)


# ------------------------------------------------------------------ one driver at a time
def _pid_alive(pid):
    try:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {int(pid)}", "/NH"], capture_output=True, text=True, timeout=20).stdout
        return str(int(pid)) in out
    except Exception:
        return True   # unsure: treat as alive (never two drivers)


class Lock:
    """A lock file beside the profile: {pid, what, since}. A lock whose process is gone is taken over."""
    def __init__(self, cfg):
        self.f = profile_dir(cfg).with_name(profile_dir(cfg).name + ".lock"); self.held = False

    def acquire(self, what, wait_s=900):
        self.f.parent.mkdir(parents=True, exist_ok=True)
        t0 = time.time()
        while True:
            try:
                fd = os.open(str(self.f), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, json.dumps({"pid": os.getpid(), "what": what, "since": time.strftime("%H:%M:%S")}).encode())
                os.close(fd); self.held = True; return True
            except FileExistsError:
                try: cur = json.loads(self.f.read_text(encoding="utf-8"))
                except (OSError, ValueError): cur = {}
                if cur.get("pid") and not _pid_alive(cur["pid"]):
                    self.f.unlink(missing_ok=True); continue
                if time.time() - t0 > wait_s:
                    raise Blocker(f"the Flow browser is busy ({cur.get('what', '?')} since {cur.get('since', '?')})")
                time.sleep(15)

    def release(self):
        if self.held: self.f.unlink(missing_ok=True); self.held = False


# ------------------------------------------------------------------ browser
def _chrome():
    import shutil
    for p in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
              str(Path.home() / "AppData" / "Local" / "Google" / "Chrome" / "Application" / "chrome.exe")):
        if Path(p).is_file(): return p
    return shutil.which("chrome") or shutil.which("chrome.exe")


def _cdp_up(port, timeout=2):
    import urllib.request
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=timeout).read(); return True
    except Exception:
        return False


def _clean_exit(profile):
    """A crashed last exit shows a 'Restore pages?' bubble over Flow: mark it clean (only while Chrome is not running)."""
    p = Path(profile) / "Default" / "Preferences"
    try:
        raw = p.read_text(encoding="utf-8", errors="ignore")
        fixed = re.sub(r'("exit_type"\s*:\s*)"Crashed"', r'\1"Normal"', raw)
        fixed = re.sub(r'("exited_cleanly"\s*:\s*)false', r"\1true", fixed)
        if fixed != raw: p.write_text(fixed, encoding="utf-8")
    except OSError:
        pass


def open_browser(cfg, onscreen=False, signin=False, sleep=time.sleep):
    """-> (pw, ctx, page) on Video Studio's own Chrome profile. Raises Blocker. Refuses while the profile is marked signed
    out (signin=True is the owner's sign-in run); waits out the cool-down since the last open (bounded, never hangs)."""
    _STATE.update(cfg=cfg, signin=bool(signin))
    st = _read_state(cfg)
    if not signin and st.get("signed_out_at"):
        request_signin(cfg, "profile marked signed out")
        raise SignedOut("Video Studio's Flow profile is marked signed out "
                        f"({time.strftime('%Y-%m-%d %H:%M', time.localtime(st['signed_out_at']))}) - run scripts/flow_signin.py")
    gap = float((cfg or {}).get("flow_web_cooldown_s", COOLDOWN_S)) - (time.time() - float(st.get("last_open") or 0))
    if not signin and gap > 0:
        log(f"Flow cool-down: {gap:.0f} s since the last open"); sleep(gap)
    _write_state(cfg, last_open=time.time())
    from playwright.sync_api import sync_playwright
    port, prof = cdp_port(cfg), profile_dir(cfg)
    if not _cdp_up(port):
        chrome = _chrome()
        if not chrome: raise Blocker("Google Chrome is not installed")
        prof.mkdir(parents=True, exist_ok=True); _clean_exit(prof)
        args = [f"--user-data-dir={prof}", f"--remote-debugging-port={port}", "--lang=en-US", "--no-first-run",
                "--no-default-browser-check", "--hide-crash-restore-bubble", "--disable-sync",
                "--disable-blink-features=AutomationControlled",
                f"--window-position={80 if onscreen else -32000},80", "--window-size=1440,1000", "about:blank"]
        subprocess.Popen([chrome] + args, creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
        t0 = time.time()
        while not _cdp_up(port, 1) and time.time() - t0 < 30: time.sleep(0.5)
        if not _cdp_up(port): raise Blocker(f"Chrome did not open its debug port {port} within 30 s")
    pw = sync_playwright().start()
    b = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
    ctx = b.contexts[0] if b.contexts else b.new_context()
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.set_default_timeout(20000)
    return pw, ctx, page


def close_browser(pw, ctx):
    try:
        if ctx is not None: ctx.browser.new_browser_cdp_session().send("Browser.close")   # leave nothing on screen
    except Exception:
        pass
    try:
        if pw is not None: pw.stop()
    except Exception:
        pass


def goto(page, url):
    for i in range(2):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
        except Exception as e:
            if i: raise Blocker(f"{url} did not load ({str(e).splitlines()[0][:100]})")
            continue
        stop_on_signin(page); return


def _seen(page, sel, ms=1200):
    try: return page.locator(sel).first.is_visible(timeout=ms)
    except Exception: return False


def signed_in(page):
    """-> (True/False/None, why). None: cannot tell (a CAPTCHA, a changed page)."""
    url = page.url.lower()
    if any(h in url for h in SIGNIN_HOSTS): return False, f"sign-in page ({page.url[:80]})"
    if _seen(page, "button:has-text('New project')") or _seen(page, "[contenteditable='true']"): return True, "Flow editor"
    if _seen(page, "img[alt*='Google Account']") or _seen(page, "a[aria-label*='Google Account']"): return True, "account avatar"
    if _seen(page, "button:has-text('Sign in')") or _seen(page, "a:has-text('Sign in')"): return False, "a Sign in button"
    return None, "no sign of the editor"


def gate(page, wait_s=0):
    """Raise Blocker unless Flow is signed in (waiting up to wait_s for the owner, e.g. a CAPTCHA)."""
    page.wait_for_timeout(5000)
    t0 = time.time()
    while True:
        ok, why = signed_in(page)
        if ok:
            if _STATE["signin"] and _STATE["cfg"] is not None: _write_state(_STATE["cfg"], signed_out_at=None, signin_tries=0,
                                                                            signin_opened_at=None)
            return
        if not wait_s: stop_on_signin(page)
        if ok is False and not wait_s:
            # Grok 12-16: only Google's own sign-in page marks the profile signed out (stop_on_signin); a "Sign in" link
            # alone never sets off the guard and the pop-up
            stop_on_signin(page)
            raise Blocker("Video Studio's Flow profile looks signed out - run scripts/flow_signin.py once and sign in")
        if time.time() - t0 >= wait_s:
            raise Blocker(f"Flow sign-in not confirmed ({why})")
        page.wait_for_timeout(5000)


def close_popups(page):
    """'What's new' windows and promos over the editor."""
    for _ in range(3):
        hit = False
        for fr in page.frames:
            for sel in ("button:has-text('Get started')", "button:has-text('Got it')", "button:has-text('Maybe later')",
                        "button:has-text('Not now')", "[role='dialog'] button[aria-label*='close' i]"):
                try:
                    b = fr.locator(sel).first
                    if b.is_visible(timeout=400): b.click(timeout=3000); hit = True; page.wait_for_timeout(1200); break
                except Exception:
                    continue
            if hit: break
        if not hit: return


def _new_project_button(page):
    """The 'New project' control. 2026-12-15 Flow redesign (Koda's research, 12-16): the home page is a prompt box with
    Quick Flows / Projects / Academy tabs, and New project moved under the Projects tab. -> locator or None."""
    def find():
        for role in ("button", "link"):
            b = page.get_by_role(role, name=re.compile(r"new project", re.I)).first
            if b.count(): return b
        return None
    b = find()
    if b: return b
    for role in ("tab", "button", "link"):
        # the tab's name carries its icon ligature ("grid_view Projects") and may grow a count ("Projects (3)") - Grok 12-16
        t = page.get_by_role(role, name=re.compile(r"\bprojects\b", re.I)).first
        if t.count():
            press(page, t); page.wait_for_timeout(4000); close_popups(page)
            return find()
    return None


def press(page, loc):
    """Click a control even under Flow's home walkthrough. Live check 2026-12-16: the walkthrough overlay
    (#home-walkthrough-step-text in .cdk-overlay-container) intercepts pointer events, so a plain click times out; focusing
    the control and pressing Enter works, a synthetic click is the last try. Grok 12-16: dismiss the walkthrough first (Escape, then its
    Skip/Close/Got it button). -> how it was pressed."""
    dismiss_walkthrough(page)
    try:
        loc.click(timeout=6000); how = "click"
    except Exception:
        try:
            loc.focus(timeout=3000); page.keyboard.press("Enter"); page.wait_for_timeout(1200); how = "enter"
        except Exception:
            loc.dispatch_event("click"); how = "dispatch"
    stop_on_signin(page)
    return how


WALKTHROUGH = "#home-walkthrough-step-text"


def dismiss_walkthrough(page):
    """Flow's home walkthrough overlay, if shown: Escape, then a Skip / Close / Got it button inside the walkthrough's OWN
    overlay pane (Grok 12-16: Flow's menus and dialogs share .cdk-overlay-container; never press their buttons). -> bool."""
    if not _seen(page, WALKTHROUGH, 600): return False
    try: page.keyboard.press("Escape"); page.wait_for_timeout(800)
    except Exception: pass
    if not _seen(page, WALKTHROUGH, 400): return True
    pane = page.locator(WALKTHROUGH).first.locator("xpath=ancestor::*[contains(@class,'cdk-overlay-pane')][1]")
    for name in ("skip", "close", "got it", "dismiss"):
        try:
            b = pane.get_by_role("button", name=re.compile(rf"^\W*{name}\b", re.I)).first
            if b.count() and b.is_visible(timeout=400):
                b.click(timeout=3000); page.wait_for_timeout(800)
                if not _seen(page, WALKTHROUGH, 400): return True
        except Exception:
            continue
    return False


def new_project(page):
    goto(page, FLOW_HOME); page.wait_for_timeout(6000)
    b = page.get_by_role("button", name=re.compile("create with (google )?flow", re.I)).first
    if b.count():
        b.click(); page.wait_for_timeout(6000)
    gate(page); close_popups(page)
    np_ = _new_project_button(page)
    if not np_: raise Blocker("no 'New project' button on Flow's home page or its Projects tab")
    press(page, np_); page.wait_for_timeout(9000)
    if "/project/" not in page.url: raise Blocker(f"New project did not open a project (at {page.url[:100]})")
    close_popups(page)
    return page.url


def open_project(page, url):
    """-> the project URL, or None when it did not open (the caller starts a new project)."""
    try:
        goto(page, url); page.wait_for_timeout(6000); gate(page); close_popups(page)
        return page.url if "/project/" in page.url else None
    except Flagged:
        raise
    except Blocker as e:
        if "signed out" in str(e): raise
        return None


def _agent_box(page):
    tog = page.get_by_role("button", name=re.compile(r"^flow agent$", re.I)).first
    try:
        if tog.count() and tog.get_attribute("aria-pressed") != "true": tog.click(); page.wait_for_timeout(3000)
    except Exception:
        pass
    boxes = page.locator("textarea, [contenteditable='true'], [role='textbox']").filter(visible=True)
    best, best_x = None, -1
    for i in range(boxes.count()):
        b = boxes.nth(i)
        try:
            if re.search("describe your goal", b.get_attribute("aria-label") or "", re.I): return b
            x = b.bounding_box()["x"]
            if x > best_x: best, best_x = b, x   # the Agent panel is the right-most box
        except Exception:
            continue
    if best is None: raise Blocker("Flow's Agent message box was not found")
    return best


def _box_text(box):
    try: return box.input_value()
    except Exception:
        try: return box.inner_text()
        except Exception: return ""


def send(page, text):
    """The whole batch as ONE Agent message (pasted in one insert, never typed prompt by prompt)."""
    box = _agent_box(page); box.click()
    page.keyboard.insert_text(text); page.wait_for_timeout(1200)
    page.keyboard.press("Enter"); page.wait_for_timeout(3000)
    for _ in range(6):   # the send arrow can ignore Enter while the Agent is still writing its welcome
        if len(_box_text(box).strip()) < 40: return
        for sel in SEND_BUTTONS:
            try:
                b = page.locator(sel).last
                if b.is_visible(timeout=600) and b.is_enabled(): b.click(timeout=4000); break
            except Exception:
                continue
        page.wait_for_timeout(2500)
    if len(_box_text(box).strip()) >= 40: raise Blocker("the batch was typed into Flow but not sent")


def tiles(page):
    """Every media tile of the project: [{key (its image src), label, video}]."""
    return page.evaluate("""() => [...document.querySelectorAll('flow-grid-tile-container')].map(t => {
        const im = t.querySelector('img'), v = t.querySelector('video');
        return {key: im ? (im.currentSrc || im.src) : (v ? (v.currentSrc || v.src || v.poster) : ''),
                label: t.getAttribute('aria-label') || '', video: !!v || !!(im && /video/i.test(im.alt || ''))};
    }).filter(x => x.key)""")


def video_src(page, key):
    """A Veo tile shows a poster; its clip URL is on the <video> that appears when the tile is hovered."""
    tile = page.locator("flow-grid-tile-container").filter(has=page.locator(f"img[src='{key}']")).first
    try:
        tile.hover(); page.wait_for_timeout(1500)
        return tile.evaluate("t => { const v = t.querySelector('video'); return v ? (v.currentSrc || v.src) : '' }") or None
    except Exception:
        return None


# 2026-12-11 (owner's 15-min job, Short batch 0 of 11): Flow's agent stopped to ASK ("Veo 3.1 - Lite only supports 8-second
# clips ... would you like to: 1. ... 2. ...? Once you confirm, I'll generate all 9 still images") and made nothing while we
# waited. A question in its reply is answered once: the first option, go ahead with everything, don't ask again.
QUESTION = re.compile(r"(?i)would you like|once you confirm|please confirm|shall i\b|do you want|which (option|one)\b.*\?|"
                      r"let me know (if|which|whether)|before i (start|generate|proceed)|should i\b")
ANSWER = ("Yes - take the first option you offered (for video clips, use the length the model supports, for example Veo 3.1 - "
          "Lite at 8 seconds) and go ahead now with every scene in my message: all the still images and all the video clips. "
          "Please don't ask again: whenever something isn't supported, pick the closest option yourself and continue.")


def agent_question(page, our_text=""):
    """-> the agent's question (text around it) when its reply asks us something, else None. Our own message is taken out."""
    for fr in page.frames:
        try: txt = fr.locator("body").inner_text()
        except Exception: continue
        if our_text: txt = txt.replace(our_text, " ")
        txt = txt.replace(ANSWER, " ")
        m = QUESTION.search(txt)
        if m: return " ".join(txt[max(0, m.start() - 160): m.end() + 200].split())
    return None


def answer_question(page, our_text=""):
    """Answer the agent's question once (ANSWER). -> the question it asked, or None when it asked nothing."""
    q = agent_question(page, our_text)
    if not q: return None
    send(page, ANSWER)
    log(f"  Flow's agent asked: \"{q[:300]}\" - answered: first option, go ahead with everything")
    return q


QUOTA = re.compile(r"only have \d+ (?:images? )?left on \W*([^.(]+?)\s*\(", re.I)   # 12-12 evening: "only have 8 left on 🍌 Nano Banana 3"


def quota_choice(page):
    """owner 2026-12-12 (job 20261212_064527: 0 of 20 back): Flow's daily image allowance ran short and it asked "You
    requested 18 images, but you only have 8 images left on Nano Banana 3 ... Switch to Nano Banana 2.1 / Generate 8
    images". Pick the switch (every scene still gets its picture, no upgrade, no credits), else generate what is left.
    -> what was pressed, or None."""
    try:
        text = page.locator("body").inner_text(timeout=5000)
    except Exception:
        return None
    m = QUOTA.search(text or "")
    if not m: return None
    for pat in (r"^\W*switch to\W*nano banana", r"^\W*generate \d+ images?"):   # labels may carry a 🍌
        for b in page.get_by_role("button", name=re.compile(pat, re.I)).all():
            try:
                if b.is_visible():
                    label = " ".join(b.inner_text().split())
                    b.click(); log(f"  Flow: daily allowance short on {m.group(1).strip()} - pressed \"{label}\""); return label
            except Exception:
                continue
    log(f"  Flow: daily allowance short on {m.group(1).strip()}, but no choice button was found")
    return None


def approve(page):
    """Flow quotes credits for Veo clips: its plain 'Approve' once, never 'Always approve'. -> True when pressed."""
    for b in page.get_by_role("button", name=re.compile(r"^approve$", re.I)).all():
        try:
            if b.is_visible(): b.click(); log("  Flow asked to approve the Veo clips - approved once"); return True
        except Exception:
            continue
    return False


def _is_image(d): return bool(d) and len(d) > 2000 and (d[:3] == b"\xff\xd8\xff" or d[:8] == b"\x89PNG\r\n\x1a\n" or d[8:12] == b"WEBP")
def _is_video(d): return bool(d) and len(d) > 10000 and (d[4:8] == b"ftyp" or d[:4] == b"\x1a\x45\xdf\xa3")


def download(src, ctx, page, kind="image"):
    """A result URL -> bytes: the signed-in browser context first, then a fetch inside the page (blob: URLs). -> None."""
    ok = _is_video if kind == "video" else _is_image
    if src.startswith("http"):
        try:
            d = ctx.request.get(src, timeout=180000).body()
            if ok(d): return d
        except Exception:
            pass
    for fr in page.frames:
        try:
            b64 = fr.evaluate("""async (u) => { const r = await fetch(u); const b = new Uint8Array(await r.arrayBuffer());
                let s = ''; for (let i = 0; i < b.length; i += 32768) s += String.fromCharCode.apply(null, b.subarray(i, i + 32768));
                return btoa(s); }""", src)
            d = base64.b64decode(b64)
            if ok(d): return d
        except Exception:
            continue
    return None


def check_session(page, our_text=""):
    """Raises Flagged on a rate-limit / unusual-activity notice; -> a quoted prompt refusal, or None. Our own message is
    taken out first so a script word ('violation') never reads as Flow's."""
    for fr in page.frames:
        try: txt = fr.locator("body").inner_text()
        except Exception: continue
        if our_text: txt = txt.replace(our_text, " ")
        low = txt.lower()
        for w in FLAG_WORDS:
            i = low.find(w)
            if i != -1: raise Flagged("Google flagged this browser session: \"" + txt[max(0, i - 40): i + 160].strip() + "\"")
        for w in REFUSAL_WORDS:
            i = low.find(w)
            if i != -1: return txt[max(0, i - 40): i + 160].strip()
    return None


def scene_lines(rows):
    out = []
    for s in rows:
        label = f"Scene {s['n']} (VIDEO CLIP)" if s["mode"] == "video" else f"Scene {s['n']}"
        line = f"{label}, title \"S{s['n']:02d}\": {s['prompt']}"
        if s.get("narration"): line += f"\nNARRATION: {s['narration']}"
        out.append(line)
    return "\n\n".join(out)


def match(rows, got):
    """rows [{asset, n, mode}], got: new tiles -> {asset: tile} by the 'S03 ...' titles Flow was asked to give (a still
    only to a still scene, a clip only to a clip scene)."""
    out, used = {}, set()
    for t in got:
        m = re.match(r"\s*S\s*0*(\d+)\b", t.get("label") or "", re.I)
        if not m: continue
        for r in rows:
            if r["n"] == int(m.group(1)) and r["asset"] not in out and (r["mode"] == "video") == bool(t.get("video")):
                out[r["asset"]] = t; used.add(t["key"]); break
    return out
