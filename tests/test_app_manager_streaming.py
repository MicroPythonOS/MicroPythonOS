import logging
import os
import shutil
import unittest
import asyncio

from mpos.content.app_manager import AppManager


class _ListHandler(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        # MicroPython reuses the LogRecord object, so snapshot the message now.
        self.records.append(record.message)


class TestAppManagerStreamingInstall(unittest.TestCase):
    DEST = "apps/com.micropythonos.ziptest"
    APP_FULLNAME = "com.micropythonos.ziptest"

    def setUp(self):
        self._rm(self.DEST)

    def tearDown(self):
        self._rm(self.DEST)
        self._rm("data/tmp_ziptest_Xr0.mpk")

    def _rm(self, path):
        try:
            st = os.stat(path)
        except OSError:
            return
        if st[0] & 0x4000:
            shutil.rmtree(path)
        else:
            os.remove(path)

    def _copy_file(self, source, dest):
        with open(source, "rb") as sf:
            with open(dest, "wb") as df:
                while True:
                    chunk = sf.read(1024)
                    if not chunk:
                        break
                    df.write(chunk)

    def _assert_dir(self, path):
        st = os.stat(path)
        self.assertTrue(st[0] & 0x4000)

    def _assert_not_exists(self, path):
        try:
            os.stat(path)
            self.assertTrue(False)
        except OSError:
            pass

    def _assert_file_size(self, path, expected_size):
        st = os.stat(path)
        self.assertTrue(st[0] & 0x8000)
        self.assertEqual(st[6], expected_size)

    def _assert_app_tree_old(self, root):
        self._assert_dir(root)
        self._assert_dir(f"{root}/assets")
        self._assert_dir(f"{root}/META-INF")
        self._assert_dir(f"{root}/res")
        self._assert_dir(f"{root}/res/mipmap-mdpi")
        self._assert_file_size(f"{root}/assets/hello.py", 232)
        self._assert_file_size(f"{root}/META-INF/MANIFEST.JSON", 406)
        self._assert_file_size(f"{root}/res/mipmap-mdpi/icon_64x64.png", 5499)

    def _assert_app_tree_flat(self, root):
        self._assert_dir(root)
        self._assert_dir(f"{root}/assets")
        self._assert_file_size(f"{root}/assets/hello.py", 232)
        self._assert_file_size(f"{root}/MANIFEST.JSON", 406)
        self._assert_file_size(f"{root}/icon_64x64.png", 5499)
        self._assert_not_exists(f"{root}/META-INF")
        self._assert_not_exists(f"{root}/res")
        self._assert_not_exists(f"{root}/res/mipmap-mdpi")

    def _capture_app_logs(self):
        handler = _ListHandler()
        logger = logging.getLogger("mpos.app.app")
        logger.handlers.append(handler)
        return handler, logger

    def _detach_app_logs(self, handler, logger):
        try:
            logger.handlers.remove(handler)
        except ValueError:
            pass

    def _run_streaming_install(self, source_mpk):
        """Mock download by streaming chunks into the extractor (real streaming)."""
        from mpos.net.download_manager import DownloadManager

        async def fake_download(url, outfile=None, total_size=None,
                                progress_callback=None, chunk_callback=None,
                                headers=None, speed_callback=None, redact_url=False,
                                restart_callback=None):
            with open(source_mpk, "rb") as f:
                while True:
                    data = f.read(512)
                    if not data:
                        break
                    if chunk_callback:
                        await chunk_callback(data)
            return True

        orig_download = DownloadManager.download_url
        DownloadManager.download_url = fake_download
        try:
            asyncio.run(
                AppManager.download_and_install_package(
                    f"http://mock/{self.APP_FULLNAME}.mpk",
                    self.APP_FULLNAME,
                )
            )
        finally:
            DownloadManager.download_url = orig_download

    # ---- happy path (new flat layout) --------------------------------

    def test_streaming_flat(self):
        self._run_streaming_install("../tests/com.micropythonos.ziptest_flat_new.mpk")
        self._assert_app_tree_flat(self.DEST)

    def test_streaming_deflated(self):
        self._run_streaming_install("../tests/com.micropythonos.ziptest_flat_new_deflated.mpk")
        self._assert_app_tree_flat(self.DEST)

    def test_streaming_largefirst(self):
        self._run_streaming_install("../tests/com.micropythonos.ziptest_flat_largefirst.mpk")
        self._assert_dir(self.DEST)
        self._assert_dir(f"{self.DEST}/assets")
        self._assert_dir(f"{self.DEST}/META-INF")
        self._assert_dir(f"{self.DEST}/res")

    # ---- backward compatibility (old nested layout) -------------------

    def test_streaming_old_flat(self):
        handler, logger = self._capture_app_logs()
        try:
            self._run_streaming_install("../tests/com.micropythonos.ziptest_flat.mpk")
            AppManager.refresh_apps()
            self._assert_app_tree_old(self.DEST)
            self.assertTrue(any("Deprecated manifest path" in t for t in handler.records), handler.records)
            self.assertTrue(any("Deprecated icon path" in t for t in handler.records), handler.records)
        finally:
            self._detach_app_logs(handler, logger)

    def test_streaming_old_deflated(self):
        self._run_streaming_install("../tests/com.micropythonos.ziptest_flat_deflated.mpk")
        self._assert_app_tree_old(self.DEST)

    # ---- error path --------------------------------------------------

    def test_rejects_flat_first_file_not_dir(self):
        """Package whose first entry is a file (not a directory) is refused."""
        from mpos.net.download_manager import DownloadManager

        async def fake_download(url, outfile=None, total_size=None,
                                progress_callback=None, chunk_callback=None,
                                headers=None, speed_callback=None, redact_url=False,
                                restart_callback=None):
            with open("../tests/com.micropythonos.ziptest_largefirst.mpk", "rb") as f:
                while True:
                    data = f.read(512)
                    if not data:
                        break
                    if chunk_callback:
                        await chunk_callback(data)
            return True

        orig_download = DownloadManager.download_url
        DownloadManager.download_url = fake_download
        try:
            with self.assertRaises(RuntimeError) as ctx:
                asyncio.run(
                    AppManager.download_and_install_package(
                        "http://mock/bad.mpk",
                        self.APP_FULLNAME,
                    )
                )
            self.assertIn("not a directory", str(ctx.exception))
        finally:
            DownloadManager.download_url = orig_download

    def test_rejects_wrong_topdir(self):
        """Package whose top dir does not match the expected fullname is refused."""
        from mpos.net.download_manager import DownloadManager

        async def fake_download(url, outfile=None, total_size=None,
                                progress_callback=None, chunk_callback=None,
                                headers=None, speed_callback=None, redact_url=False,
                                restart_callback=None):
            with open("../tests/com.micropythonos.ziptest_invalid_topdir.mpk", "rb") as f:
                while True:
                    data = f.read(512)
                    if not data:
                        break
                    if chunk_callback:
                        await chunk_callback(data)
            return True

        orig_download = DownloadManager.download_url
        DownloadManager.download_url = fake_download
        try:
            with self.assertRaises(RuntimeError) as ctx:
                asyncio.run(
                    AppManager.download_and_install_package(
                        "http://mock/bad.mpk",
                        "com.micropythonos.ziptest_invalid",
                    )
                )
            self.assertIn("Invalid top-level dir", str(ctx.exception))
        finally:
            DownloadManager.download_url = orig_download

    def test_rejects_insufficient_space(self):
        """download_and_install_package raises RuntimeError when free space is too low."""
        orig_check = AppManager._check_free_space
        def _always_fail(path, req):
            raise RuntimeError("Not enough free space (0 KB available, %d KB needed)" % (req // 1024))
        AppManager._check_free_space = staticmethod(_always_fail)

        from mpos.net.download_manager import DownloadManager

        async def fake_download(url, outfile=None, total_size=None,
                                progress_callback=None, chunk_callback=None,
                                headers=None, speed_callback=None, redact_url=False,
                                restart_callback=None):
            with open("../tests/com.micropythonos.ziptest_flat_new.mpk", "rb") as f:
                while True:
                    data = f.read(512)
                    if not data:
                        break
                    if chunk_callback:
                        await chunk_callback(data)
            return True

        orig_download = DownloadManager.download_url
        DownloadManager.download_url = fake_download
        try:
            with self.assertRaises(RuntimeError) as ctx:
                asyncio.run(
                    AppManager.download_and_install_package(
                        "http://mock/ziptest.mpk",
                        self.APP_FULLNAME,
                    )
                )
            msg = str(ctx.exception)
            self.assertIn("Download failed", msg)
            self.assertIn("Not enough free space", msg)
        finally:
            DownloadManager.download_url = orig_download
            AppManager._check_free_space = orig_check


class TestAppManagerStagedInstall(unittest.TestCase):
    """Staged installs: one copy of the app on flash, old version kept until
    the new one is complete, and recovery after an interrupted install."""

    APP_FULLNAME = "com.micropythonos.ziptest"
    DEST = "apps/com.micropythonos.ziptest"
    STAGE_ROOT = "data/appstore_install"
    STAGE = STAGE_ROOT + "/com.micropythonos.ziptest"
    BACKUP = STAGE_ROOT + "/.backup-com.micropythonos.ziptest"

    def setUp(self):
        try:
            os.mkdir(self.STAGE_ROOT)
        except OSError:
            pass
        self._rm(self.DEST)
        self._rm(self.STAGE)
        self._rm(self.BACKUP)
        self._rm_marker(".ready")
        self._rm_marker(".direct")
        self._rm("data/tmp_ziptest_Xr0.mpk")
        self._orig_free_space = AppManager._free_space
        self._orig_should_stage = AppManager._should_stage_install
        self._orig_download = None

    def tearDown(self):
        AppManager._free_space = self._orig_free_space
        AppManager._should_stage_install = self._orig_should_stage
        if self._orig_download is not None:
            from mpos.net.download_manager import DownloadManager
            DownloadManager.download_url = self._orig_download
        self._rm(self.DEST)
        self._rm(self.STAGE)
        self._rm(self.BACKUP)
        self._rm_marker(".ready")
        self._rm_marker(".direct")
        self._rm("data/tmp_ziptest_Xr0.mpk")

    def _rm(self, path):
        try:
            st = os.stat(path)
        except OSError:
            return
        if st[0] & 0x4000:
            shutil.rmtree(path)
        else:
            os.remove(path)

    def _rm_marker(self, suffix):
        try:
            os.remove(self.STAGE_ROOT + "/" + self.APP_FULLNAME + suffix)
        except OSError:
            pass

    def _assert_not_exists(self, path):
        try:
            os.stat(path)
            self.assertTrue(False)
        except OSError:
            pass

    def _assert_dir(self, path):
        st = os.stat(path)
        self.assertTrue(st[0] & 0x4000)

    def _assert_file_size(self, path, expected_size):
        st = os.stat(path)
        self.assertTrue(st[0] & 0x8000)
        self.assertEqual(st[6], expected_size)

    def _assert_flat_tree(self):
        self._assert_dir(self.DEST)
        self._assert_dir(self.DEST + "/assets")
        self._assert_file_size(self.DEST + "/MANIFEST.JSON", 406)
        self._assert_not_exists(self.DEST + "/META-INF")

    def _assert_no_install_artifacts(self):
        self._assert_not_exists(self.STAGE)
        self._assert_not_exists(self.BACKUP)
        self._assert_not_exists(self.STAGE_ROOT + "/" + self.APP_FULLNAME + ".ready")
        self._assert_not_exists(self.STAGE_ROOT + "/" + self.APP_FULLNAME + ".direct")

    def _make_app(self, path, version):
        self._assert_not_exists(path)
        os.mkdir(path)
        with open(path + "/MANIFEST.JSON", "w") as handle:
            handle.write(
                '{"fullname": "%s", "name": "Test", "version": "%s"}'
                % (self.APP_FULLNAME, version))

    def _write_ready(self, version):
        with open(self.STAGE_ROOT + "/" + self.APP_FULLNAME + ".ready", "w") as handle:
            handle.write(version)

    def _write_direct(self):
        with open(self.STAGE_ROOT + "/" + self.APP_FULLNAME + ".direct", "w") as handle:
            handle.write("")

    def _install(self, fixture, on_chunk=None, fail_after=None, restart_after=None):
        from mpos.net.download_manager import DownloadManager

        async def fake_download(url, outfile=None, total_size=None,
                                progress_callback=None, chunk_callback=None,
                                headers=None, speed_callback=None, redact_url=False,
                                restart_callback=None):
            count = 0
            replayed = False
            with open(fixture, "rb") as handle:
                while True:
                    data = handle.read(512)
                    if not data:
                        break
                    count += 1
                    if fail_after is not None and count > fail_after:
                        raise RuntimeError("network down")
                    if restart_after is not None and not replayed and count > restart_after:
                        # The transport discards what it delivered and replays
                        # the package from byte 0 (a server without Range).
                        replayed = True
                        await restart_callback()
                        handle.seek(0)
                        count = 0
                        continue
                    if on_chunk is not None:
                        on_chunk()
                    if chunk_callback:
                        await chunk_callback(data)
            return True

        if self._orig_download is None:
            self._orig_download = DownloadManager.download_url
        DownloadManager.download_url = fake_download
        asyncio.run(AppManager.download_and_install_package(
            "http://mock/ziptest.mpk", self.APP_FULLNAME))

    def _install_old(self):
        self._install("../tests/com.micropythonos.ziptest_flat.mpk")
        with open(self.DEST + "/sentinel.txt", "w") as handle:
            handle.write("old")

    # ---- staging behaviour -------------------------------------------

    def test_fresh_install_stages_then_renames(self):
        seen_stage = []

        def on_chunk():
            if os.path.isdir(self.STAGE):
                seen_stage.append(True)
                self._assert_not_exists(self.DEST)

        self._install("../tests/com.micropythonos.ziptest_flat_new.mpk", on_chunk=on_chunk)
        self.assertTrue(seen_stage, "install never wrote into the staging folder")
        self._assert_flat_tree()
        self._assert_no_install_artifacts()

    def test_update_keeps_old_version_while_staging(self):
        self._install_old()
        old_seen = []

        def on_chunk():
            if os.path.isdir(self.STAGE):
                old_seen.append(True)
                self._assert_file_size(self.DEST + "/sentinel.txt", 3)

        self._install("../tests/com.micropythonos.ziptest_flat_new.mpk", on_chunk=on_chunk)
        self.assertTrue(old_seen, "update never wrote into the staging folder")
        self._assert_flat_tree()
        self._assert_not_exists(self.DEST + "/sentinel.txt")
        self._assert_no_install_artifacts()

    def test_failed_update_keeps_the_old_version(self):
        self._install_old()
        with self.assertRaises(RuntimeError):
            self._install("../tests/com.micropythonos.ziptest_flat_new.mpk", fail_after=6)
        self._assert_file_size(self.DEST + "/sentinel.txt", 3)
        self._assert_dir(self.DEST + "/META-INF")
        self._assert_no_install_artifacts()

    def test_failed_fresh_install_discards_the_stage(self):
        with self.assertRaises(RuntimeError):
            self._install("../tests/com.micropythonos.ziptest_flat_new.mpk", fail_after=6)
        self._assert_not_exists(self.DEST)
        self._assert_no_install_artifacts()

    def test_low_space_update_installs_in_place(self):
        self._install_old()
        AppManager._should_stage_install = staticmethod(lambda dest, size: False)
        self._install("../tests/com.micropythonos.ziptest_flat_new.mpk")
        self._assert_flat_tree()
        self._assert_no_install_artifacts()

    def test_install_restarts_after_the_server_ignores_range(self):
        # The transport drops mid-package, asks to resume, and the server
        # answers with the whole body from byte 0.  The install must discard
        # the partial tree and unpack the replay, not fail (issue #427).
        self._install(
            "../tests/com.micropythonos.ziptest_flat_new.mpk",
            restart_after=3,
        )
        self._assert_flat_tree()
        self._assert_no_install_artifacts()

    def test_in_place_install_restarts_after_the_server_ignores_range(self):
        self._install_old()
        AppManager._should_stage_install = staticmethod(lambda dest, size: False)
        self._install(
            "../tests/com.micropythonos.ziptest_flat_new.mpk",
            restart_after=3,
        )
        self._assert_flat_tree()
        self._assert_no_install_artifacts()

    def test_should_stage_only_when_the_new_payload_fits(self):
        self.assertTrue(AppManager._should_stage_install(self.DEST, 1024))
        self._install_old()
        self.assertTrue(AppManager._should_stage_install(self.DEST, None))
        AppManager._free_space = staticmethod(lambda path: 100 * 1024)
        self.assertFalse(AppManager._should_stage_install(self.DEST, 1024 * 1024))
        AppManager._free_space = staticmethod(lambda path: 2 * 1024 * 1024)
        self.assertTrue(AppManager._should_stage_install(self.DEST, 1024 * 1024))

    # ---- recovery after an interrupted install ------------------------

    def test_recovery_removes_partial_stage(self):
        self._make_app(self.STAGE, "2.0.0")
        self.assertFalse(AppManager.recover_interrupted_install())
        self._assert_not_exists(self.STAGE)

    def test_recovery_promotes_complete_stage(self):
        self._make_app(self.STAGE, "2.0.0")
        self._write_ready("2.0.0")
        self.assertTrue(AppManager.recover_interrupted_install())
        self._assert_dir(self.DEST)
        self.assertEqual(AppManager._manifest_version(self.DEST), "2.0.0")
        self._assert_not_exists(self.STAGE)
        self._assert_not_exists(self.STAGE_ROOT + "/" + self.APP_FULLNAME + ".ready")

    def test_recovery_finishes_interrupted_update(self):
        self._make_app(self.DEST, "1.0.0")
        self._make_app(self.STAGE, "2.0.0")
        self._write_ready("2.0.0")
        self.assertTrue(AppManager.recover_interrupted_install())
        self.assertEqual(AppManager._manifest_version(self.DEST), "2.0.0")
        self._assert_not_exists(self.STAGE)
        self._assert_not_exists(self.BACKUP)

    def test_recovery_keeps_an_already_swapped_version(self):
        self._make_app(self.DEST, "2.0.0")
        self._make_app(self.STAGE, "2.0.0")
        self._write_ready("2.0.0")
        self._make_app(self.BACKUP, "1.0.0")
        AppManager.recover_interrupted_install()
        self.assertEqual(AppManager._manifest_version(self.DEST), "2.0.0")
        self._assert_not_exists(self.STAGE)
        self._assert_not_exists(self.BACKUP)

    def test_recovery_promotes_after_an_interrupted_swap(self):
        self._make_app(self.STAGE, "2.0.0")
        self._write_ready("2.0.0")
        self._make_app(self.BACKUP, "1.0.0")
        self.assertTrue(AppManager.recover_interrupted_install())
        self.assertEqual(AppManager._manifest_version(self.DEST), "2.0.0")
        self._assert_not_exists(self.STAGE)
        self._assert_not_exists(self.BACKUP)

    def test_recovery_restores_backup_when_app_is_missing(self):
        self._make_app(self.BACKUP, "1.0.0")
        self.assertTrue(AppManager.recover_interrupted_install())
        self.assertEqual(AppManager._manifest_version(self.DEST), "1.0.0")
        self._assert_not_exists(self.BACKUP)

    def test_recovery_removes_a_partial_in_place_install(self):
        self._make_app(self.DEST, "2.0.0")
        self._write_direct()
        self.assertTrue(AppManager.recover_interrupted_install())
        self._assert_not_exists(self.DEST)
        self._assert_not_exists(self.STAGE_ROOT + "/" + self.APP_FULLNAME + ".direct")

    def test_recovery_keeps_a_completed_in_place_install(self):
        self._make_app(self.DEST, "2.0.0")
        self._write_direct()
        self._write_ready("2.0.0")
        AppManager.recover_interrupted_install()
        self.assertEqual(AppManager._manifest_version(self.DEST), "2.0.0")
        self._assert_not_exists(self.STAGE_ROOT + "/" + self.APP_FULLNAME + ".direct")
        self._assert_not_exists(self.STAGE_ROOT + "/" + self.APP_FULLNAME + ".ready")


if __name__ == "__main__":
    unittest.main()
