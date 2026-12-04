#!/usr/bin/env python3
"""CPython tests for scripts/release_notes.py.

The repair path needs a real GitHub release, so the body composition is what is
covered here: the CHANGELOG section, and where GitHub's generated notes go
relative to the hand-written sections.

Run with:
    python3 tests/cpython_release_notes.py
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from scripts import release_notes  # noqa: E402

GENERATED = (
    "## What's Changed\n"
    "* Fix the thing by @someone in "
    "https://github.com/MicroPythonOS/MicroPythonOS/pull/1\n"
    "\n"
    "**Full Changelog**: "
    "https://github.com/MicroPythonOS/MicroPythonOS/compare/1.2.2...1.2.3\n"
)


class ChangelogBodyTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "CHANGELOG.md"
        self.path.write_text(
            "Future release (next version)\n=====\n\n"
            "1.2.3\n=====\n\n"
            "Frameworks:\n- A thing changed\n\n"
            "1.2.2\n=====\n\n"
            "Frameworks:\n- Older\n"
        )

    def test_starts_at_the_first_section(self):
        body = release_notes.changelog_body("1.2.3", self.path)
        self.assertTrue(body.startswith("Frameworks:"))
        self.assertNotIn("1.2.3", body)
        self.assertNotIn("1.2.2", body)

    def test_ends_with_a_blank_line_for_the_generated_notes(self):
        body = release_notes.changelog_body("1.2.3", self.path)
        self.assertTrue(body.endswith("A thing changed\n"))

    def test_reports_a_missing_version(self):
        with self.assertRaises(release_notes.ReleaseNotesError):
            release_notes.changelog_body("9.9.9", self.path)


class PaginationTests(unittest.TestCase):
    """The generated notes go below the CHANGELOG and above the OTA note."""

    def test_appends_when_the_body_has_no_manual_section(self):
        body = release_notes.with_generated_notes("Frameworks:\n- A thing\n", GENERATED)
        self.assertEqual(
            body,
            "Frameworks:\n- A thing\n\n" + GENERATED.strip("\n") + "\n")

    def test_inserts_above_the_ota_validation_note(self):
        body = ("Frameworks:\n- A thing\n\n"
                "## OTA validation\n\n`1.2.2 -> 1.2.3` passed.\n")
        composed = release_notes.with_generated_notes(body, GENERATED)
        self.assertLess(composed.index("A thing"), composed.index("## What's Changed"))
        self.assertLess(composed.index("Full Changelog"),
                        composed.index("## OTA validation"))
        self.assertTrue(composed.rstrip("\n").endswith("passed."))

    def test_is_idempotent(self):
        once = release_notes.with_generated_notes("Frameworks:\n- A thing\n", GENERATED)
        twice = release_notes.with_generated_notes(once, GENERATED)
        self.assertEqual(once, twice)
        self.assertEqual(twice.count("**Full Changelog**"), 1)

    def test_keeps_an_existing_generated_block(self):
        body = "Frameworks:\n- A thing\n\n" + GENERATED + "\n## OTA validation\n\nok\n"
        self.assertEqual(release_notes.with_generated_notes(body, GENERATED), body)

    def test_rejects_empty_notes(self):
        with self.assertRaises(release_notes.ReleaseNotesError):
            release_notes.with_generated_notes("Frameworks:\n- A thing\n", "")


if __name__ == "__main__":
    unittest.main()
