"""2026-12-15 Flow redesign: 'New project' moved under the Projects tab (Koda, 12-16). A fake page; no browser."""
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from studio import flow_web  # noqa: E402


class _Loc:
    def __init__(self, page, key): self.page, self.key = page, key
    @property
    def first(self): return self
    def count(self): return 1 if self.key in self.page.visible() else 0
    def click(self, **kw):
        if self.key in self.page.overlaid: raise TimeoutError("walkthrough intercepts pointer events")
        self.page.clicks.append(self.key)
    def focus(self, **kw): self.page.focused = self.key
    def dispatch_event(self, ev): self.page.clicks.append(self.key)


class _Kb:
    def __init__(self, page): self.page = page
    def press(self, key):
        if key == "Enter" and self.page.focused: self.page.clicks.append(self.page.focused)


class FakePage:
    """controls on the home page; 'New project' appears only after the Projects tab is clicked (redesign)."""
    def __init__(self, home, after_projects=()):
        self.home, self.after, self.clicks, self.url = set(home), set(after_projects), [], "https://flow.google.com/"
        self.overlaid, self.focused, self.keyboard = set(), None, _Kb(self)
    def visible(self):
        return self.home | (self.after if "projects" in self.clicks else set())
    def get_by_role(self, role, name):
        for key, (r, label) in {"new": ("button", "New project"), "projects": ("tab", "grid_view\nProjects")}.items():
            if r == role and name.search(label): return _Loc(self, key)
        return _Loc(self, "none")
    def wait_for_timeout(self, ms): pass


class ProjectsTab(unittest.TestCase):
    def test_old_layout_button_on_home(self):
        p = FakePage({"new"})
        self.assertIsNotNone(flow_web._new_project_button(p)); self.assertEqual(p.clicks, [])

    def test_new_layout_goes_through_the_projects_tab(self):
        p = FakePage({"projects"}, {"new"})
        with patch.object(flow_web, "close_popups"):
            b = flow_web._new_project_button(p)
        self.assertIsNotNone(b); self.assertEqual(p.clicks, ["projects"])

    def test_neither_is_a_clear_blocker(self):
        p = FakePage(set())
        with patch.object(flow_web, "goto"), patch.object(flow_web, "gate"), patch.object(flow_web, "close_popups"):
            with self.assertRaisesRegex(flow_web.Blocker, "Projects tab"):
                flow_web.new_project(p)


if __name__ == "__main__":
    unittest.main()


class Walkthrough(unittest.TestCase):
    def test_overlay_blocks_the_click_and_enter_opens_the_tab(self):
        """Live check 2026-12-16: Flow's home walkthrough overlay intercepted the click on the Projects tab."""
        p = FakePage({"projects"}, {"new"}); p.overlaid = {"projects"}
        with patch.object(flow_web, "close_popups", lambda page: None):
            self.assertIsNotNone(flow_web._new_project_button(p))
        self.assertEqual(p.clicks, ["projects"])

    def test_press_reports_how(self):
        p = FakePage({"new"})
        self.assertEqual(flow_web.press(p, _Loc(p, "new")), "click")
        p.overlaid = {"new"}
        self.assertEqual(flow_web.press(p, _Loc(p, "new")), "enter")

