#!/usr/bin/env python3
"""CPython tests for scripts/web_shell.py.

Run with:
    python3 tests/cpython_web_shell.py
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from scripts import web_shell  # noqa: E402


class ReleaseTests(unittest.TestCase):
    def test_reads_the_release_from_build_info(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "build_info.py"
            path.write_text('class BuildInfo:\n    release = "0.23.1"\n')
            self.assertEqual(web_shell.read_release(str(path)), "0.23.1")

    def test_a_missing_release_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "build_info.py"
            path.write_text("class BuildInfo:\n    pass\n")
            with self.assertRaises(ValueError):
                web_shell.read_release(str(path))

    def test_the_news_slug_is_the_minor_release(self):
        self.assertEqual(web_shell.news_slug("0.23.1"), "0.23.0")
        self.assertEqual(web_shell.news_slug("0.24.0"), "0.24.0")
        self.assertEqual(web_shell.news_slug("0.23"), "0.23.0")


class StampTests(unittest.TestCase):
    def test_stamps_both_placeholders(self):
        text = 'release __MPOS_RELEASE__ <a href="news/__MPOS_NEWS__.html">'
        self.assertEqual(
            web_shell.stamp(text, "0.23.1", "0.23.0"),
            'release 0.23.1 <a href="news/0.23.0.html">',
        )

    def test_an_unknown_placeholder_is_an_error(self):
        with self.assertRaises(ValueError):
            web_shell.stamp("__MPOS_OTHER__", "0.23.1", "0.23.0")


class TemplateTests(unittest.TestCase):
    def test_the_committed_template_uses_placeholders(self):
        path = Path(__file__).resolve().parent.parent / "web" / "shell.html"
        text = path.read_text()
        self.assertIn("__MPOS_RELEASE__", text)
        self.assertIn("__MPOS_NEWS__", text)
        self.assertNotRegex(text, r"release \d+\.\d+\.\d+")
        self.assertNotRegex(text, r"news/\d+\.\d+\.\d+\.html")


if __name__ == "__main__":
    unittest.main()
