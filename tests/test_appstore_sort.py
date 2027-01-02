"""
test_appstore_sort.py - Verify AppStore sorting modes and installs parsing.

Tests:
- badgehub_app_to_mpos_app keeps the installs count
- A-Z sorting strips punctuation and lowercases
- rating sorting puts highest rated first, unrated last
- installs sorting puts most installed first
- recent sorting puts newest published_at first
- smart sorting combines rating, installs and recency
"""

import sys
import unittest

sys.path.insert(0, "builtin/apps/com.micropythonos.appstore")

from mpos import App


def _make_app(name, rating=None, count=0, installs=0, published=None):
    app = App(name, "Pub", "desc", "long", None, None, "com.test." + name.lower(), "1.0", "Utility", [])
    app.rating_average = rating
    app.rating_count = count
    app._installs = installs
    if published:
        app._published_at = published
    return app


class TestInstallsExtraction(unittest.TestCase):

    def test_badgehub_app_to_mpos_app_stores_installs(self):
        from appstore import AppStore

        data = {
            "slug": "com.test.app",
            "name": "TestApp",
            "description": "A test app",
            "version": "1.0",
            "installs": 42,
            "categories": ["Utility"],
        }
        app = AppStore.badgehub_app_to_mpos_app(data)
        self.assertEqual(app._installs, 42)

    def test_badgehub_app_to_mpos_app_defaults_installs_to_zero(self):
        from appstore import AppStore

        data = {
            "slug": "com.test.app",
            "name": "TestApp",
            "description": "A test app",
            "categories": ["Utility"],
        }
        app = AppStore.badgehub_app_to_mpos_app(data)
        self.assertEqual(app._installs, 0)


class TestSortingModes(unittest.TestCase):

    def _make_store(self, mode):
        from appstore import AppStore

        store = AppStore()
        store._sort_mode = mode
        return store

    def test_az_sort(self):
        store = self._make_store("az")
        apps = [
            _make_app("Zulu"),
            _make_app("!Alpha"),
            _make_app("mike"),
        ]
        names = [a.name for a in store._sorted_apps(apps)]
        self.assertEqual(names, ["!Alpha", "mike", "Zulu"])

    def test_rating_sort_highest_first_unrated_last(self):
        store = self._make_store("rating")
        apps = [
            _make_app("Unrated"),
            _make_app("Low", rating=2.0, count=5),
            _make_app("High", rating=4.8, count=3),
        ]
        names = [a.name for a in store._sorted_apps(apps)]
        self.assertEqual(names, ["High", "Low", "Unrated"])

    def test_ratings_sort_highest_count_first(self):
        store = self._make_store("ratings")
        apps = [
            _make_app("FewVotes", rating=5.0, count=2),
            _make_app("ManyVotes", rating=4.0, count=30),
            _make_app("SomeVotes", rating=4.5, count=10),
        ]
        names = [a.name for a in store._sorted_apps(apps)]
        self.assertEqual(names, ["ManyVotes", "SomeVotes", "FewVotes"])

    def test_installs_sort_highest_first(self):
        store = self._make_store("installs")
        apps = [
            _make_app("Few", installs=2),
            _make_app("Many", installs=120),
            _make_app("Some", installs=15),
        ]
        names = [a.name for a in store._sorted_apps(apps)]
        self.assertEqual(names, ["Many", "Some", "Few"])

    def test_recent_sort_newest_first(self):
        store = self._make_store("recent")
        apps = [
            _make_app("Old", published="2026-01-01T00:00:00.000Z"),
            _make_app("New", published="2027-01-02T18:13:17.763Z"),
            _make_app("NoDate"),
        ]
        names = [a.name for a in store._sorted_apps(apps)]
        self.assertEqual(names, ["New", "Old", "NoDate"])

    def test_smart_sort_combines_rating_installs_and_recency(self):
        import time

        store = self._make_store("smart")
        lt = time.localtime()
        recent_date = "%04d-%02d-%02dT00:00:00.000Z" % (lt[0], lt[1], lt[2])
        apps = [
            _make_app("Plain"),
            _make_app("Good", rating=4.8, count=8, installs=80, published=recent_date),
            _make_app("Popular", installs=500),
        ]
        names = [a.name for a in store._sorted_apps(apps)]
        self.assertEqual(names[0], "Good")
        self.assertEqual(names[-1], "Plain")

    def test_invalid_dates_sort_last(self):
        store = self._make_store("recent")
        apps = [
            _make_app("Bad", published="not-a-date"),
            _make_app("Good", published="2027-01-02T18:13:17.763Z"),
        ]
        names = [a.name for a in store._sorted_apps(apps)]
        self.assertEqual(names, ["Good", "Bad"])


class TestSortSelection(unittest.TestCase):

    def test_sort_changed_saves_pref_and_rebuilds(self):
        from appstore import AppStore

        store = AppStore()
        store._sort_mode = "smart"
        store._data_loaded = True
        saved = {}
        store.prefs = type("Prefs", (), {
            "edit": lambda self: type("Editor", (), {
                "put_string": lambda self, k, v: saved.update({k: v}),
                "commit": lambda self: None,
            })(),
        })()
        rebuilds = []
        store.create_apps_list = lambda: rebuilds.append(1)
        selected = [1]
        store.sort_dropdown = type("DD", (), {"get_selected": lambda self: selected[0]})()
        store._sort_changed(None)
        self.assertEqual(store._sort_mode, "az")
        self.assertEqual(saved.get("sort_mode"), "az")
        self.assertEqual(len(rebuilds), 1)

    def test_sort_setting_syncs_dropdown_and_rebuilds(self):
        from appstore import AppStore

        store = AppStore()
        store._sort_mode = "smart"
        store._data_loaded = True
        rebuilds = []
        store.create_apps_list = lambda: rebuilds.append(1)
        selected = [0]

        class FakeDropdown:
            def get_selected(self):
                return selected[0]

            def set_selected(self, idx):
                selected[0] = idx

        store.sort_dropdown = FakeDropdown()
        store._sort_mode_changed("ratings")
        self.assertEqual(store._sort_mode, "ratings")
        self.assertEqual(selected[0], store._SORT_MODES.index("ratings"))
        self.assertEqual(len(rebuilds), 1)
