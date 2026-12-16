"""Flow sign-in guard (Grok 12-16): a sign-in page stops the run and marks the profile; later opens refuse until the owner's
sign-in run; a cool-down between opens; the walkthrough is dismissed before a press. No browser is opened."""
import time

import pytest

from app.studio import flow_web as fw


class Page:
    def __init__(self, url=""): self.url = url
    def locator(self, *_a, **_k): raise RuntimeError("no DOM")
    def wait_for_timeout(self, *_): pass


@pytest.fixture
def cfg(tmp_path):
    fw._STATE.update(cfg=None, signin=False)
    yield {"flow_profile_dir": str(tmp_path / "profiles" / "flow")}
    fw._STATE.update(cfg=None, signin=False)


class Stop(Exception):
    pass


def _stop(*_): raise Stop()


def test_signin_page_marks_and_stops(cfg):
    fw._STATE.update(cfg=cfg, signin=False)
    with pytest.raises(fw.SignedOut):
        fw.stop_on_signin(Page("https://accounts.google.com/v3/signin/challenge/recaptcha?x=1"))
    assert fw._read_state(cfg)["signed_out_at"]
    fw.stop_on_signin(Page("https://labs.google/fx/tools/flow/project/abc"))   # Flow itself is fine


def test_marked_profile_refuses_to_open(cfg):
    fw._write_state(cfg, signed_out_at=time.time())
    with pytest.raises(fw.SignedOut):
        fw.open_browser(cfg, sleep=_stop)


def test_owner_signin_run_opens_and_ignores_signin_pages(cfg):
    fw._write_state(cfg, signed_out_at=time.time(), last_open=time.time())
    with pytest.raises(Stop):   # passes the refusal and the cool-down; stops where Chrome would start
        _open_until_chrome(cfg)
    fw.stop_on_signin(Page("https://accounts.google.com/signin"))   # sign-in run: no stop


def _open_until_chrome(cfg):
    orig = fw._cdp_up
    fw._cdp_up = lambda *a, **k: (_ for _ in ()).throw(Stop())
    try: fw.open_browser(cfg, signin=True, sleep=_stop)
    finally: fw._cdp_up = orig


def test_cooldown_waits_since_last_open(cfg):
    fw._write_state(cfg, last_open=time.time() - 30)
    slept = []
    def sl(s): slept.append(s); raise Stop()
    with pytest.raises(Stop):
        fw.open_browser(dict(cfg, flow_web_cooldown_s=90), sleep=sl)
    assert 55 < slept[0] <= 60


def test_press_without_walkthrough_still_clicks():
    class Loc:
        def click(self, timeout=0): self.clicked = True
    loc = Loc()
    assert fw.press(Page("https://labs.google/fx/tools/flow"), loc) == "click" and loc.clicked


def test_walkthrough_escape_first_never_touches_other_buttons():
    pressed = []
    class Loc:
        def __init__(self, page): self.page = page
        @property
        def first(self): return self
        def is_visible(self, timeout=0): return self.page.shown
        def locator(self, *_a): raise AssertionError("no button search when Escape worked")
    class Kb:
        def __init__(self, page): self.page = page
        def press(self, key): pressed.append(key); self.page.shown = False
    class P(Page):
        shown = True
        def __init__(self): super().__init__("https://labs.google/fx/tools/flow"); self.keyboard = Kb(self)
        def locator(self, *_a, **_k): return Loc(self)
    assert fw.dismiss_walkthrough(P()) is True and pressed == ["Escape"]


def test_signed_out_opens_signin_window_once(cfg, monkeypatch):
    opened = []
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(fw.subprocess, "Popen", lambda cmd, **k: opened.append(cmd))
    fw._write_state(cfg, signed_out_at=time.time())
    for _ in range(2):
        with pytest.raises(fw.SignedOut):
            fw.open_browser(cfg, sleep=_stop)
    assert len(opened) == 1 and opened[0][-1].endswith("flow_signin.py")   # backoff: the next one waits an hour
    fw._write_state(cfg, signin_opened_at=time.time() - 3700)
    assert fw.request_signin(cfg) and len(opened) == 2
    fw._write_state(cfg, signin_opened_at=time.time() - 3700)
    assert not fw.request_signin(cfg)                                        # then 4 h
    assert fw.request_signin(dict(cfg, flow_signin_auto_open=False)) is False


def test_no_signin_window_under_tests(cfg):
    assert fw.request_signin(cfg) is False
