"""Regression tests for keeping topmenu internal to the OS.

The notification bar and drawer are system chrome owned by SystemUI, not app
API.  The old ``mpos`` and ``mpos.ui`` re-exports of ``open_bar``,
``close_bar``, ``open_drawer`` and ``drawer_open`` must stay removed, while
internal callers keep working through ``mpos.ui.topmenu``.
"""

import unittest

import mpos
import mpos.ui
from mpos.ui import topmenu


OLD_PUBLIC_EXPORTS = ("open_bar", "close_bar", "open_drawer", "drawer_open")


class TestTopMenuNotPublic(unittest.TestCase):

    def test_mpos_does_not_export_topmenu(self):
        for name in OLD_PUBLIC_EXPORTS:
            self.assertFalse(hasattr(mpos, name), "mpos.%s should not exist" % name)
            self.assertFalse(name in mpos.__all__, "mpos.__all__ still lists %s" % name)

    def test_mpos_ui_does_not_export_topmenu(self):
        for name in OLD_PUBLIC_EXPORTS:
            self.assertFalse(hasattr(mpos.ui, name), "mpos.ui.%s should not exist" % name)
            self.assertFalse(name in mpos.ui.__all__, "mpos.ui.__all__ still lists %s" % name)


class _FakeBarPanel:
    def __init__(self):
        self.shown = 0
        self.hidden = 0
        self.last_animate = None

    def show(self):
        self.shown += 1

    def hide(self, animate=True):
        self.hidden += 1
        self.last_animate = animate


class TestTopMenuInternalControls(unittest.TestCase):

    def test_internal_module_provides_controls(self):
        for name in ("open_bar", "close_bar", "open_drawer", "close_drawer", "toggle_drawer"):
            self.assertTrue(callable(getattr(topmenu, name)), "topmenu.%s missing" % name)
        self.assertTrue(isinstance(topmenu.drawer_open, bool))

    def test_open_and_close_bar_still_work(self):
        saved_panel = topmenu._bar_panel
        saved_open = topmenu.bar_open
        saved_focusables = topmenu._bar_focusables
        saved_add = topmenu._add_focusables_to_group
        saved_remove = topmenu._remove_focusables_from_group
        panel = _FakeBarPanel()
        try:
            topmenu._bar_panel = panel
            topmenu.bar_open = False
            topmenu._bar_focusables = []
            topmenu._add_focusables_to_group = lambda focusables: None
            topmenu._remove_focusables_from_group = lambda focusables: None

            topmenu.open_bar()
            self.assertTrue(topmenu.bar_open)
            self.assertEqual(panel.shown, 1)

            topmenu.open_bar()
            self.assertEqual(panel.shown, 1)

            topmenu.close_bar(animate=False)
            self.assertFalse(topmenu.bar_open)
            self.assertEqual(panel.hidden, 1)
            self.assertEqual(panel.last_animate, False)
        finally:
            topmenu._bar_panel = saved_panel
            topmenu.bar_open = saved_open
            topmenu._bar_focusables = saved_focusables
            topmenu._add_focusables_to_group = saved_add
            topmenu._remove_focusables_from_group = saved_remove


if __name__ == "__main__":
    unittest.main()
