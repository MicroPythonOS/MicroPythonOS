"""DownloadManager must not pay for a certificate check it cannot use.

No CA certificates are loaded, so checking the server's chain can only end in
"not trusted", which CERT_OPTIONAL then ignores. On an ESP32-S3 that check took
about a second per HTTPS request (issue #418).
"""

import asyncio
import ssl
import sys
import unittest

# unittest.sh initializes mpos and sets up sys.path before inlining this file.
from mpos import DownloadManager


class _FakeContent:
    def __init__(self, body):
        self._body = body

    async def read(self, n=-1):
        body, self._body = self._body, b""
        return body


class _FakeResponse:
    status = 200

    def __init__(self, body):
        self.headers = {"Content-Length": str(len(body))}
        self.content = _FakeContent(body)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class TestTlsContext(unittest.TestCase):
    """The ssl context that DownloadManager gives to aiohttp."""

    def setUp(self):
        contexts = self.contexts = []

        class _FakeClientSession:
            def get(self, url, ssl=None, **kwargs):
                contexts.append(ssl)
                return _FakeResponse(b"got")

            def post(self, url, ssl=None, **kwargs):
                contexts.append(ssl)
                return _FakeResponse(b"posted")

            async def close(self):
                pass

        class _FakeAiohttp:
            ClientSession = _FakeClientSession

        self._old_aiohttp = sys.modules.get("aiohttp")
        sys.modules["aiohttp"] = _FakeAiohttp

    def tearDown(self):
        if self._old_aiohttp is None:
            del sys.modules["aiohttp"]
        else:
            sys.modules["aiohttp"] = self._old_aiohttp

    def test_https_download_skips_the_unusable_certificate_check(self):
        body = asyncio.run(DownloadManager._download_url_async("https://fake.invalid/f"))
        self.assertEqual(body, b"got")
        self.assertEqual(len(self.contexts), 1)
        self.assertEqual(self.contexts[0].verify_mode, ssl.CERT_NONE)

    def test_https_post_skips_the_unusable_certificate_check(self):
        body = asyncio.run(DownloadManager._post_url_async("https://fake.invalid/f", data=b"x"))
        self.assertEqual(body, b"posted")
        self.assertEqual(len(self.contexts), 1)
        self.assertEqual(self.contexts[0].verify_mode, ssl.CERT_NONE)

    def test_http_uses_no_tls(self):
        asyncio.run(DownloadManager._download_url_async("http://fake.invalid/f"))
        asyncio.run(DownloadManager._post_url_async("http://fake.invalid/f", data=b"x"))
        self.assertEqual(self.contexts, [None, None])


if __name__ == "__main__":
    unittest.main()
