"""
test_appstore_last_updated.py - Verify "Last updated" date on AppStore details.

Tests:
- badgehub_app_to_mpos_app keeps the index published_at date
- download_app_index patches published_at on installed apps
- fetch_badgehub_project_details reads version.published_at
- AppDetail._update_version_labels shows/hides the date label
"""

import json
import sys
import unittest

sys.path.insert(0, "builtin/apps/com.micropythonos.appstore")

from mpos import App


class TestPublishedAtExtraction(unittest.TestCase):

    def test_badgehub_app_to_mpos_app_stores_published_at(self):
        from appstore import AppStore

        data = {
            "slug": "com.test.app",
            "name": "TestApp",
            "description": "A test app",
            "version": "1.2.3",
            "published_at": "2027-01-02T18:13:17.763Z",
            "categories": ["Utility"],
        }
        app = AppStore.badgehub_app_to_mpos_app(data)
        self.assertEqual(app._published_at, "2027-01-02T18:13:17.763Z")

    def test_badgehub_app_to_mpos_app_without_date(self):
        from appstore import AppStore

        data = {
            "slug": "com.test.app",
            "name": "TestApp",
            "description": "A test app",
            "categories": ["Utility"],
        }
        app = AppStore.badgehub_app_to_mpos_app(data)
        self.assertFalse(hasattr(app, "_published_at"))


class TestIndexPatchesPublishedAtOnInstalled(unittest.TestCase):

    def setUp(self):
        import asyncio
        asyncio.new_event_loop()

    def test_phase2_sets_published_at_on_installed_app(self):
        from appstore import AppStore
        from mpos import AppManager
        import asyncio
        import mpos.net.download_manager as dm

        installed = App("TestApp", "Pub", "desc", "", "", "", "com.test.app", "1.0")
        orig_list = AppManager._app_list
        AppManager._app_list = [installed]

        json_data = json.dumps([
            {
                "slug": "com.test.app",
                "name": "TestApp",
                "description": "desc",
                "version": "2.0",
                "published_at": "2027-01-02T18:13:17.763Z",
                "categories": ["Utility"],
            },
        ])

        async def _fake_download(url):
            return json_data

        orig_dl = dm.DownloadManager.download_url
        dm.DownloadManager.download_url = staticmethod(_fake_download)
        try:
            store = AppStore()
            store.prefs = type("Prefs", (), {"get_string": lambda self, k, d: d})()
            store.please_wait_label = type("Lbl", (), {
                "add_flag": lambda s, f: None,
                "remove_flag": lambda s, f: None,
            })()
            store.update_all_button = type("Btn", (), {
                "add_flag": lambda s, f: None,
                "remove_flag": lambda s, f: None,
                "has_flag": lambda s, f: False,
            })()
            store.main_screen = type("Scr", (), {})()
            store.create_apps_list = lambda: None
            store._update_category_dropdown = lambda: None
            store._refresh_in_progress = False
            store._data_loaded = False
            store._builtin_fullnames = set()
            store._wip_apps = []
            store._has_foreground = True
            loop = asyncio.get_event_loop()
            loop.run_until_complete(
                store.download_app_index("https://badgehub.eu/api/v3/project-summaries?badge=mpos_api_0")
            )
            self.assertEqual(installed._published_at, "2027-01-02T18:13:17.763Z")
        finally:
            dm.DownloadManager.download_url = orig_dl
            AppManager._app_list = orig_list


class TestProjectDetailsPublishedAt(unittest.TestCase):

    def setUp(self):
        import asyncio
        asyncio.new_event_loop()

    def test_fetch_details_returns_version_published_at(self):
        import asyncio
        import mpos.net.download_manager as dm
        from appstore_core import fetch_badgehub_project_details

        fixture = (
            '{"slug":"com.test.app",'
            '"version":{'
            '"revision":42,'
            '"published_at":"2027-01-02T18:13:17.763Z",'
            '"files":[{"name":"app.mpk","ext":".mpk","full_path":"app.mpk",'
            '"url":"https://badgehub.eu/rev/files/app.mpk","size_of_content":1000}],'
            '"app_metadata":{"version":"1.0","author":"Test","long_description":"desc"}}}'
        )

        async def fake_download(url, **kwargs):
            return fixture

        orig = dm.DownloadManager.download_url
        dm.DownloadManager.download_url = staticmethod(fake_download)
        try:
            loop = asyncio.get_event_loop()
            result = loop.run_until_complete(
                fetch_badgehub_project_details("https://example.com/projects/com.test.app")
            )
        finally:
            dm.DownloadManager.download_url = orig

        self.assertEqual(result["published_at"], "2027-01-02T18:13:17.763Z")


class TestAppDetailUpdatedLabel(unittest.TestCase):

    def setUp(self):
        import asyncio
        asyncio.new_event_loop()

    class _FakeLabel:
        def __init__(self):
            self._text = ""
            self.hidden = False

        def set_text(self, text):
            self._text = text

        def get_text(self):
            return self._text

        def add_flag(self, flag):
            self.hidden = True

        def remove_flag(self, flag):
            self.hidden = False

    def _make_detail(self, published_at):
        from app_detail import AppDetail

        detail = AppDetail()
        detail.app = type("App", (), {})()
        detail.app.fullname = "com.test.app"
        detail.app.version = None
        if published_at:
            detail.app._published_at = published_at
        detail.version_label = self._FakeLabel()
        detail.installed_version_label = self._FakeLabel()
        detail.updated_label = self._FakeLabel()
        detail._read_installed_version = lambda fullname: None
        return detail

    def test_shows_date_under_version(self):
        detail = self._make_detail("2027-01-02T18:13:17.763Z")
        detail._update_version_labels()
        self.assertEqual(detail.updated_label.get_text(), "Last updated: 2027-01-02")
        self.assertFalse(detail.updated_label.hidden)

    def test_hides_when_no_date(self):
        detail = self._make_detail(None)
        detail._update_version_labels()
        self.assertTrue(detail.updated_label.hidden)

    def test_shows_installed_version_with_available(self):
        detail = self._make_detail("2027-01-02T18:13:17.763Z")
        detail.app.version = "2.0.0"
        detail._read_installed_version = lambda fullname: "1.5.0"
        detail._update_version_labels()
        self.assertEqual(
            detail.version_label.get_text(),
            "Available: 2.0.0 (Installed: 1.5.0)",
        )
        self.assertTrue(detail.installed_version_label.hidden)

    def test_available_only_when_not_installed(self):
        detail = self._make_detail(None)
        detail.app.version = "2.0.0"
        detail._update_version_labels()
        self.assertEqual(detail.version_label.get_text(), "Available: 2.0.0")
        self.assertTrue(detail.installed_version_label.hidden)

    def test_rejects_non_iso_value(self):
        self.assertIsNone(detail_format("not-a-date"))
        self.assertIsNone(detail_format(None))
        self.assertEqual(detail_format("2027-01-02T18:13:17.763Z"), "2027-01-02")


def detail_format(value):
    from app_detail import AppDetail
    return AppDetail._format_published_date(value)
