"""
Unit tests for the `_value_label_for` helper in `mpos.ui.settings_activity`.

The helper maps a stored pref value to its human-readable display label
using the setting's `ui_options` list. This is what lets the row in a
SettingsActivity list show "Lightning Piggy" / "Bright" / "Dark" instead
of the raw pref value "lightningpiggy" / "light" / "dark".

Motivating case: Lightning Piggy's Customise screen with a Hero Image
row using `ui: "radiobuttons"` — the value_label was rendering
"lightningpiggy" before this helper was added.

Usage:
"""

import unittest

from mpos.ui.settings_activity import _row_value_text, _value_label_for


class TestValueLabelFor(unittest.TestCase):

    def test_matched_value_returns_label(self):
        setting = {
            "ui_options": [
                ("Lightning Piggy", "lightningpiggy"),
                ("Lightning Penguin", "lightningpenguin"),
                ("None", "none"),
            ],
        }
        self.assertEqual(_value_label_for(setting, "lightningpiggy"), "Lightning Piggy")
        self.assertEqual(_value_label_for(setting, "lightningpenguin"), "Lightning Penguin")
        self.assertEqual(_value_label_for(setting, "none"), "None")

    def test_unmatched_value_passes_through(self):
        # A stored value that's not in ui_options (e.g. a stale value from
        # before the option set changed) returns unchanged rather than
        # disappearing into "(not set)". Lets users still see what's
        # actually stored, even if it's not a current valid option.
        setting = {
            "ui_options": [("A", "a"), ("B", "b")],
        }
        self.assertEqual(_value_label_for(setting, "legacy_value"), "legacy_value")

    def test_setting_without_ui_options_passes_through(self):
        # Plain textarea / freeform settings have no ui_options — the raw
        # value is the right thing to display.
        setting = {}
        self.assertEqual(_value_label_for(setting, "some_value"), "some_value")
        # None ui_options should also pass through, not raise.
        self.assertEqual(_value_label_for({"ui_options": None}, "v"), "v")

    def test_empty_ui_options_passes_through(self):
        # Edge case: ui_options = [] (degenerate). Same fall-through as None.
        self.assertEqual(_value_label_for({"ui_options": []}, "v"), "v")

    def test_none_stored_value_passes_through(self):
        # The caller (SettingsActivity row-render code) handles the "None"
        # case separately with "(not set)" — this helper should never be
        # asked about None, but be defensive: don't crash.
        setting = {"ui_options": [("Yes", True), ("No", False)]}
        # None doesn't match any option → return None unchanged.
        self.assertIsNone(_value_label_for(setting, None))

    def test_first_match_wins_with_duplicate_values(self):
        # Duplicate values in ui_options (config bug) — first match wins.
        # Documents the precedence so callers know what to expect.
        setting = {
            "ui_options": [("First", "x"), ("Second", "x")],
        }
        self.assertEqual(_value_label_for(setting, "x"), "First")


class TestRowValueTextNonStringValues(unittest.TestCase):
    """Prefs are JSON: a value stored as int (older app versions, numeric
    ui_options values) must still render as text, not raise in set_text."""

    def test_int_stored_value_becomes_text(self):
        self.assertEqual(_row_value_text({"key": "n"}, 6), "6")

    def test_int_stored_value_maps_to_option_label(self):
        setting = {"key": "n", "ui_options": [("Six", 6), ("Eight", 8)]}
        self.assertEqual(_row_value_text(setting, 8), "Eight")

    def test_int_default_value_is_shown_as_text(self):
        self.assertEqual(_row_value_text({"key": "n", "default_value": 6}, None), "(defaults to 6)")

    def test_string_values_unchanged(self):
        self.assertEqual(_row_value_text({"key": "n"}, "abc"), "abc")


class TestCheckboxesLabelMapping(unittest.TestCase):

    def test_checkboxes_maps_comma_separated_values_to_labels(self):
        setting = {
            "key": "wake_sources",
            "ui": "checkboxes",
            "ui_options": [
                ("Power button", "power_button"),
                ("Touch", "touch"),
                ("Wrist raise", "wrist_raise"),
            ],
        }
        self.assertEqual(
            _value_label_for(setting, "wrist_raise,power_button"),
            "Power button, Wrist raise",
        )
        self.assertEqual(_value_label_for(setting, "touch"), "Touch")
        self.assertEqual(_value_label_for(setting, ""), "(none)")
        self.assertEqual(_row_value_text(setting, ""), "(none)")
        setting_with_default = dict(setting)
        setting_with_default["default_value"] = "power_button,touch"
        self.assertEqual(
            _row_value_text(setting_with_default, None),
            "(defaults to Power button, Touch)",
        )


class TestShouldShow(unittest.TestCase):

    def _should_show(self, setting):
        if "should_show" in setting:
            should_show = setting["should_show"]
            if callable(should_show):
                should_show = should_show(setting)
            if not should_show:
                return False
        return True

    def test_callable_returns_true(self):
        self.assertTrue(self._should_show({"should_show": lambda s: True}))

    def test_callable_returns_false(self):
        self.assertFalse(self._should_show({"should_show": lambda s: False}))

    def test_callable_returns_truthy_object(self):
        self.assertTrue(self._should_show({"should_show": lambda s: "buzzer"}))

    def test_callable_returns_none(self):
        self.assertFalse(self._should_show({"should_show": lambda s: None}))

    def test_no_should_show_key_shows(self):
        self.assertTrue(self._should_show({}))

    def test_should_show_true_shows(self):
        self.assertTrue(self._should_show({"should_show": True}))

    def test_should_show_false_hides(self):
        self.assertFalse(self._should_show({"should_show": False}))

    def test_should_show_none_hides(self):
        self.assertFalse(self._should_show({"should_show": None}))

    def test_should_show_truthy_object_shows(self):
        self.assertTrue(self._should_show({"should_show": "some_output"}))

    def test_callable_receives_setting_dict(self):
        captured = []
        self._should_show({"should_show": lambda s: captured.append(s) or True, "key": "mykey"})
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0]["key"], "mykey")


class TestRowValueText(unittest.TestCase):

    def test_dont_persist_with_default_shows_defaults_to(self):
        # USB Host Mode case: dont_persist (single source of truth lives
        # elsewhere) + live default_value re-read on every open.
        setting = {
            "dont_persist": True,
            "default_value": "on",
            "ui_options": [("On", "on"), ("Off", "off")],
        }
        self.assertEqual(_row_value_text(setting, None), "(defaults to On)")

    def test_dont_persist_with_default_no_options(self):
        setting = {"dont_persist": True, "default_value": "off"}
        self.assertEqual(_row_value_text(setting, None), "(defaults to off)")

    def test_dont_persist_without_default_keeps_old_text(self):
        # One-shot actions (bootloader, format) have no meaningful value.
        setting = {"dont_persist": True}
        self.assertEqual(_row_value_text(setting, None), "(not persisted)")
        self.assertEqual(_row_value_text(setting, "anything"), "(not persisted)")

    def test_activity_shows_placeholder(self):
        setting = {"activity_class": object(), "placeholder": "Scan Wi-Fi"}
        self.assertEqual(_row_value_text(setting, None), "Scan Wi-Fi")
        setting = {"activity_class": object()}
        self.assertEqual(_row_value_text(setting, None), "")

    def test_stored_value_maps_to_label(self):
        setting = {"key": "theme", "ui_options": [("Light", "light")]}
        self.assertEqual(_row_value_text(setting, "light"), "Light")

    def test_unset_with_default_shows_defaults_to(self):
        setting = {"key": "theme", "default_value": "dark"}
        self.assertEqual(_row_value_text(setting, None), "(defaults to dark)")

    def test_unset_without_default_shows_not_set(self):
        self.assertEqual(_row_value_text({"key": "x"}, None), "(not set)")


if __name__ == "__main__":
    unittest.main()
