#!/usr/bin/env python3
"""CPython tests for scripts/release_metadata.py.

The updates and install repos are prepared from small stand-in assets: the
script only copies them, so their content does not matter.

Run with:
    python3 tests/cpython_release_metadata.py
"""

import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from scripts import release_metadata  # noqa: E402


class NeededAssetsTests(unittest.TestCase):
    def test_every_repo_is_prepared_by_default(self):
        names = release_metadata.needed_assets("1.2.3")
        self.assertIn("MicroPythonOS_esp32s3_1.2.3.bin", names)
        self.assertIn("MicroPythonOS_esp32s3_1.2.3.ota", names)
        self.assertNotIn("MicroPythonOS_web_1.2.3.zip", names)

    def test_both_esp32p4_images_are_needed(self):
        names = release_metadata.needed_assets("1.2.3")
        for target in ("esp32p4", "esp32p4-rev3"):
            self.assertIn("MicroPythonOS_%s_1.2.3.bin" % target, names)
            self.assertIn("MicroPythonOS_%s_1.2.3.ota" % target, names)

    def test_web_only_needs_only_the_web_zip(self):
        names = release_metadata.needed_assets(
            "1.2.3", include_install=False, include_updates=False, include_web=True)
        self.assertEqual(names, ["MicroPythonOS_web_1.2.3.zip"])


class JsonChangelogTests(unittest.TestCase):
    """The OTA changelog must not repeat the version the app already shows."""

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
        self._orig = release_metadata.CHANGELOG
        release_metadata.CHANGELOG = self.path
        self.addCleanup(setattr, release_metadata, "CHANGELOG", self._orig)

    def test_starts_at_the_first_section(self):
        value = release_metadata.json_changelog("1.2.3")
        self.assertTrue(value.startswith("Frameworks:"))
        self.assertNotIn("1.2.3", value)

    def test_escapes_the_section(self):
        value = release_metadata.json_changelog("1.2.3")
        self.assertIn("\\n", value)
        self.assertNotIn("1.2.2", value)


def write_changelog(test, root, version):
    path = root / "CHANGELOG.md"
    path.write_text("%s\n%s\n\nFrameworks:\n- A thing changed\n"
                    % (version, "=" * len(version)))
    original = release_metadata.CHANGELOG
    release_metadata.CHANGELOG = path
    test.addCleanup(setattr, release_metadata, "CHANGELOG", original)


def write_assets(assets_dir, version):
    assets_dir.mkdir(exist_ok=True)
    for name in release_metadata.needed_assets(version):
        (assets_dir / name).write_text(name)


class ReleaseWithoutRev3Tests(unittest.TestCase):
    """0.24.0 and older have no esp32p4-rev3 files."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.assets_dir = Path(self._tmp.name) / "assets"
        sizes = {name: len(name) for name in release_metadata.needed_assets("1.2.0")
                 if "rev3" not in name}
        self.addCleanup(setattr, release_metadata, "release_assets",
                        release_metadata.release_assets)
        release_metadata.release_assets = lambda version: sizes

    def test_download_names_the_missing_files_and_fetches_nothing(self):
        with self.assertRaises(release_metadata.ReleaseError) as raised:
            release_metadata.download_assets("1.2.0", self.assets_dir)
        self.assertIn("MicroPythonOS_esp32p4-rev3_1.2.0.bin", str(raised.exception))
        self.assertIn("MicroPythonOS_esp32p4-rev3_1.2.0.ota", str(raised.exception))
        self.assertFalse(self.assets_dir.exists())

    def test_a_local_file_does_not_stand_in_for_a_missing_asset(self):
        write_assets(self.assets_dir, "1.2.0")
        with self.assertRaises(release_metadata.ReleaseError) as raised:
            release_metadata.verify_assets(self.assets_dir, "1.2.0")
        self.assertIn("MicroPythonOS_esp32p4-rev3_1.2.0.bin", str(raised.exception))


class UpdateUpdatesRepoTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.updates_dir = root / "updates"
        self.updates_dir.mkdir()
        self.assets_dir = root / "assets"
        write_changelog(self, root, "1.3.0")
        write_assets(self.assets_dir, "1.3.0")

    def test_each_esp32p4_image_has_its_own_update_file(self):
        release_metadata.update_updates_repo(
            self.updates_dir, "1.3.0", self.assets_dir)

        for target in ("esp32p4", "esp32p4-rev3"):
            data = json.loads(
                (self.updates_dir / ("osupdate_%s.json" % target)).read_text())
            name = "MicroPythonOS_%s_1.3.0.ota" % target
            self.assertEqual(data["version"], "1.3.0")
            self.assertEqual(
                data["download_url"],
                "%s/%s/%s" % (release_metadata.UPDATES_BASE_URL, target, name))
            self.assertEqual(
                (self.updates_dir / "releases" / target / name).read_text(), name)


class UpdateInstallRepoTests(unittest.TestCase):
    """The installer page for a release after 1.2.0, the last one without the
    esp32p4-rev3 image."""

    ENTRY = (
        '                         <label><input type="radio" name="device" '
        'value="/manifests/%s/MicroPythonOS_%s_1.2.x.json" onchange="updateManifest()">\n'
        "                            <p>%s: version 1.2.0%s</p>\n"
        "                        </label>\n")
    P4_NOTE = ". Only for ESP32-P4 chip revisions v0.x and v1.x, not v3.x."

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.install_dir = self.root / "install"
        self.index = self.install_dir / "index.html"
        for target in ("esp32s3", "esp32", "esp32p4"):
            manifests = self.install_dir / "manifests" / target
            manifests.mkdir(parents=True)
            (manifests / ("MicroPythonOS_%s_1.2.x.json" % target)).write_text(
                json.dumps({
                    "version": "1.2.0",
                    "builds": [{
                        "chipFamily": "chip of " + target,
                        "parts": [{"path": "/old.bin", "offset": 0}],
                    }],
                }))
        self.index.write_text(
            "<div>\n"
            + self.ENTRY % ("esp32s3", "esp32s3", "S3", "")
            + self.ENTRY % ("esp32", "esp32", "ESP32", "")
            + self.ENTRY % ("esp32p4", "esp32p4", "P4", self.P4_NOTE)
            + release_metadata.OLD_RELEASES_LABEL + "Old releases</div>\n"
            + "</div>\n")

    def release(self, version):
        assets_dir = self.root / ("assets_" + version)
        write_assets(assets_dir, version)
        release_metadata.update_install_repo(self.install_dir, version, assets_dir)
        current, old = self.index.read_text().split(
            release_metadata.OLD_RELEASES_LABEL)
        return current, old

    def manifest(self, target, minor):
        path = (self.install_dir / "manifests" / target
                / ("MicroPythonOS_%s_%s.x.json" % (target, minor)))
        return json.loads(path.read_text())

    def test_first_release_of_the_rev3_image(self):
        current, old = self.release("1.3.0")

        manifest = self.manifest("esp32p4-rev3", "1.3")
        self.assertEqual(manifest["version"], "1.3.0")
        self.assertEqual(manifest["builds"], [{
            "chipFamily": "chip of esp32p4",
            "parts": [{
                "path": "/firmware_images/esp32p4-rev3/MicroPythonOS_esp32p4-rev3_1.3.0.bin",
                "offset": 0,
            }],
        }])
        self.assertEqual(
            self.manifest("esp32p4", "1.3")["builds"][0]["parts"][0]["path"],
            "/firmware_images/esp32p4/MicroPythonOS_esp32p4_1.3.0.bin")

        self.assertEqual(current.count("/MicroPythonOS_esp32p4_1.3.x.json"), 1)
        self.assertEqual(current.count("/MicroPythonOS_esp32p4-rev3_1.3.x.json"), 1)
        self.assertEqual(current.count("version 1.3.0"), 4)
        self.assertEqual(current.count("<label>"), current.count("</label>"))
        self.assertIn("version 1.3.0. Only for ESP32-P4 chip revision v3.x", current)
        # 1.2.0 had no rev3 image to list.
        self.assertIn("/MicroPythonOS_esp32p4_1.2.x.json", old)
        self.assertNotIn("rev3", old)

    def test_preparing_the_same_release_again_adds_nothing(self):
        self.release("1.3.0")
        first = self.index.read_text()
        self.release("1.3.0")
        self.assertEqual(self.index.read_text(), first)

    def test_later_releases_archive_both_images(self):
        self.release("1.3.0")
        self.release("1.3.1")
        current, old = self.release("1.4.0")

        for target in ("esp32p4", "esp32p4-rev3"):
            self.assertEqual(
                current.count("/MicroPythonOS_%s_1.4.x.json" % target), 1)
            self.assertNotIn("/MicroPythonOS_%s_1.3.x.json" % target, current)
            self.assertEqual(
                old.count("/MicroPythonOS_%s_1.3.x.json" % target), 1)
        self.assertIn("version 1.3.1. Only for ESP32-P4 chip revisions v0.x and v1.x", old)
        self.assertIn("version 1.3.1. Only for ESP32-P4 chip revision v3.x", old)
        self.assertEqual(self.manifest("esp32p4-rev3", "1.3")["version"], "1.3.1")
        self.assertEqual(self.manifest("esp32p4-rev3", "1.4")["version"], "1.4.0")


class UpdateWebRepoTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.web_dir = self.root / "web"
        self.assets_dir = self.root / "assets"
        self.web_dir.mkdir()
        self.assets_dir.mkdir()

    def _write_zip(self, files):
        asset = self.assets_dir / "MicroPythonOS_web_1.2.3.zip"
        with zipfile.ZipFile(asset, "w") as archive:
            for name, content in files.items():
                archive.writestr(name, content)
        return asset

    def test_extracts_the_build_over_the_working_copy(self):
        self._write_zip({
            "index.html": "new index",
            "micropython.wasm": "new wasm",
        })
        (self.web_dir / "index.html").write_text("old index")

        release_metadata.update_web_repo(self.web_dir, "1.2.3", self.assets_dir)

        self.assertEqual((self.web_dir / "index.html").read_text(), "new index")
        self.assertEqual((self.web_dir / "micropython.wasm").read_text(), "new wasm")

    def test_rejects_a_nested_path(self):
        self._write_zip({"sub/index.html": "nested"})
        with self.assertRaises(release_metadata.ReleaseError):
            release_metadata.update_web_repo(self.web_dir, "1.2.3", self.assets_dir)

    def test_reports_a_missing_asset(self):
        with self.assertRaises(release_metadata.ReleaseError):
            release_metadata.update_web_repo(self.web_dir, "1.2.3", self.assets_dir)


if __name__ == "__main__":
    unittest.main()
