"""Owner 2026-12-12 (job 20261212_064527): Flow's daily Nano Banana 3 allowance ran short; it asked to switch to Nano Banana
2.1 or generate what was left, and the batch waited 5 min for nothing. The driver now presses the switch."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import flow_web as fw  # noqa: E402

TEXT = ("You requested 18 images, but you only have 8 images left on Nano Banana 3 (resets in about 14 hours). You can wait "
        "for the reset, upgrade to raise your limit, or choose an option below.")


class Btn:
    def __init__(self, label, pressed): self.label, self.pressed = label, pressed
    def is_visible(self): return True
    def inner_text(self): return self.label
    def click(self): self.pressed.append(self.label)


class Page:
    def __init__(self, text, labels):
        self.text, self.pressed = text, []
        self.btns = [Btn(l, self.pressed) for l in labels]
    def locator(self, sel):
        page = self
        class L:
            def inner_text(self, timeout=None): return page.text
        return L()
    def get_by_role(self, role, name=None):
        page = self
        class R:
            def all(self): return [b for b in page.btns if name.search(b.label)]
        return R()


def test_switch_is_pressed_when_the_allowance_is_short():
    p = Page(TEXT, ["Generate 8 images with Nano Banana 3", "Switch to Nano Banana 2.1", "upgrade"])
    assert fw.quota_choice(p) == "Switch to Nano Banana 2.1" and p.pressed == ["Switch to Nano Banana 2.1"]


def test_generate_what_is_left_when_there_is_no_switch():
    p = Page(TEXT, ["Generate 8 images with Nano Banana 3", "upgrade"])
    assert fw.quota_choice(p).startswith("Generate 8") and "upgrade" not in p.pressed


def test_nothing_pressed_without_the_allowance_message():
    p = Page("All 20 images are ready.", ["Switch to Nano Banana 2.1"])
    assert fw.quota_choice(p) is None and not p.pressed
