"""
Unit tests for the MicroPythonOS webserver.
"""

import _thread
import asyncio
import sys
import time
import unittest

import deflate
import io

sys.path.insert(0, "../internal_filesystem/lib")

from mpos import TaskManager
from mpos.net.download_manager import DownloadManager
from mpos.webserver.webserver import WebServer


class TestWebServer(unittest.TestCase):
    """Test cases for WebServer."""

    def setUp(self):
        self._orig_disabled = TaskManager.disabled
        TaskManager.enable()
        self._page = None
        self._error = None
        self._loop_ended = False

    def tearDown(self):
        """Ensure the webserver is stopped after tests."""
        if WebServer.is_started():
            WebServer.stop()
        TaskManager.disabled = self._orig_disabled

    async def _download_page(self):
        last_error = None
        for url in ("http://localhost:7890/", "http://127.0.0.1:7890/"):
            for _ in range(20):
                try:
                    return await DownloadManager.download_url(url)
                except Exception as exc:
                    last_error = exc
                    await TaskManager.sleep(0.5)
        raise last_error

    def _run_event_loop(self):
        try:
            self._page = asyncio.run(asyncio.wait_for(self._download_page(), 30))
        except Exception as exc:
            self._error = exc
        finally:
            self._loop_ended = True

    def test_webserver_serves_webrepl_page(self):
        """Webserver should serve the WebREPL HTML page on root."""

        # asyncio has one task queue for the whole process, and the OS runs it in
        # this thread again as soon as the test returns. Two threads in it at once
        # corrupt it (SIGSEGV on desktop, which has no GIL). So queue the server's
        # task before the thread starts, and wait until the thread has left the
        # event loop before going on.
        self.assertTrue(WebServer.start(), "WebServer failed to start")

        _thread.stack_size(TaskManager.good_stack_size())
        _thread.start_new_thread(self._run_event_loop, ())

        start_time = time.time()
        while not self._loop_ended and (time.time() - start_time) < 40:
            time.sleep(0.1)
        self.assertTrue(self._loop_ended, "The event loop thread did not end")

        if self._page is None:
            self.fail(f"WebServer response unavailable: {repr(self._error)}")

        with deflate.DeflateIO(io.BytesIO(self._page), deflate.GZIP, 15) as gzip_stream:
            response_text = gzip_stream.read().decode("utf-8", "replace")
        self.assertIn("<title>MicroPythonOS WebREPL</title>", response_text)

        WebServer.stop()
        self.assertFalse(WebServer.is_started())
