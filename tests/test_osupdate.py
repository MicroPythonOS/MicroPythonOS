import unittest
import sys
import asyncio

# Add parent directory to path so we can import network_test_helper
# When running from unittest.sh, we're in internal_filesystem/, so tests/ is ../tests/
sys.path.insert(0, '../tests')

# Import network test helpers
from network_test_helper import MockNetwork, MockRequests, MockJSON, MockDownloadManager

# Import the real DownloadManager for is_network_error function
from mpos import DownloadManager


class MockPartition:
    """Mock ESP32 Partition for testing UpdateDownloader."""

    RUNNING = 0
    TYPE_APP = 0
    TYPE_DATA = 1

    def __init__(self, partition_type=None, label="ota_0"):
        self.partition_type = partition_type
        self.blocks = {}  # Store written blocks
        self.boot_set = False
        self._label = label

    def info(self):
        """Return mock partition info tuple: (type, subtype, addr, size, label, encrypted)."""
        subtype = 0x10 if self._label == "ota_0" else 0x11
        return (0, subtype, 0, 0x400000, self._label, False)

    @classmethod
    def find(cls, type=-1, subtype=-1, label=None):
        """Return a list with a mock partition matching the given label."""
        return [cls(label=label)]

    def writeblocks(self, block_num, data):
        """Mock writing blocks."""
        self.blocks[block_num] = data

    def set_boot(self):
        """Mock setting boot partition."""
        self.boot_set = True


# Import the actual classes we're testing
# Tests run from internal_filesystem/, so we add the app directory to path
sys.path.append('builtin/apps/com.micropythonos.osupdate')
from osupdate_core import UpdateChecker, UpdateDownloader, round_up_to_multiple, UpdateState, _get_version_comparison, format_set_boot_error


def run_async(coro):
    """Helper to run async coroutines in sync tests."""
    return asyncio.get_event_loop().run_until_complete(coro)


class MockRNG:
    """Mock RNG that returns a fixed value from getrandbits for deterministic tests."""

    def __init__(self, fixed_bits=0):
        self._bits = fixed_bits

    def getrandbits(self, n):
        return self._bits


class TestUpdateChecker(unittest.TestCase):
    """Test UpdateChecker class."""

    def setUp(self):
        self.mock_download_manager = MockDownloadManager()
        self.mock_json = MockJSON()
        self.checker = UpdateChecker(
            download_manager=self.mock_download_manager,
            json_module=self.mock_json
        )

    def test_get_update_url_waveshare(self):
        """Test URL generation for waveshare hardware."""
        url = self.checker.get_update_url("waveshare_esp32_s3_touch_lcd_2")

        self.assertIn(url, (
            "https://updates.micropythonos.com/osupdate_waveshare_esp32_s3_touch_lcd_2.json",
            "https://updates.micropythonos.org/osupdate_waveshare_esp32_s3_touch_lcd_2.json",
        ))

    def test_get_update_url_other_hardware(self):
        """Test URL generation for other hardware."""
        url = self.checker.get_update_url("fri3d_2024")

        self.assertIn(url, (
            "https://updates.micropythonos.com/osupdate_fri3d_2024.json",
            "https://updates.micropythonos.org/osupdate_fri3d_2024.json",
        ))

    def test_fetch_update_info_success(self):
        """Test successful update info fetch."""
        import json
        update_data = {
            "version": "0.3.3",
            "download_url": "https://example.com/update.bin",
            "changelog": "Bug fixes"
        }
        self.mock_download_manager.set_download_data(json.dumps(update_data).encode())

        async def run_test():
            return await self.checker.fetch_update_info("waveshare_esp32_s3_touch_lcd_2")

        result = run_async(run_test())

        self.assertEqual(result["version"], "0.3.3")
        self.assertEqual(result["download_url"], "https://example.com/update.bin")
        self.assertEqual(result["changelog"], "Bug fixes")

    def test_fetch_update_info_http_error(self):
        """Test fetch with HTTP error response."""
        self.mock_download_manager.set_should_fail(True)

        async def run_test():
            return await self.checker.fetch_update_info("waveshare_esp32_s3_touch_lcd_2")

        # MockDownloadManager returns None on failure, which causes an error
        with self.assertRaises(ValueError) as cm:
            run_async(run_test())

        self.assertIn("Invalid JSON", str(cm.exception))

    def test_fetch_update_info_invalid_json(self):
        """Test fetch with invalid JSON."""
        self.mock_download_manager.set_download_data(b"not valid json {")

        async def run_test():
            return await self.checker.fetch_update_info("waveshare_esp32_s3_touch_lcd_2")

        with self.assertRaises(ValueError) as cm:
            run_async(run_test())

        self.assertIn("Invalid JSON", str(cm.exception))

    def test_fetch_update_info_missing_version_field(self):
        """Test fetch with missing version field."""
        import json
        self.mock_download_manager.set_download_data(
            json.dumps({"download_url": "http://example.com", "changelog": "test"}).encode()
        )

        async def run_test():
            return await self.checker.fetch_update_info("waveshare_esp32_s3_touch_lcd_2")

        with self.assertRaises(ValueError) as cm:
            run_async(run_test())

        self.assertIn("missing required fields", str(cm.exception))
        self.assertIn("version", str(cm.exception))

    def test_fetch_update_info_missing_download_url_field(self):
        """Test fetch with missing download_url field."""
        import json
        self.mock_download_manager.set_download_data(
            json.dumps({"version": "1.0.0", "changelog": "test"}).encode()
        )

        async def run_test():
            return await self.checker.fetch_update_info("waveshare_esp32_s3_touch_lcd_2")

        with self.assertRaises(ValueError) as cm:
            run_async(run_test())

        self.assertIn("download_url", str(cm.exception))

    def test_is_update_available_newer_version(self):
        """Test that newer version is detected."""
        result = self.checker.is_update_available("1.2.3", "1.2.2")

        self.assertTrue(result)

    def test_is_update_available_same_version(self):
        """Test that same version is not an update."""
        result = self.checker.is_update_available("1.2.3", "1.2.3")

        self.assertFalse(result)

    def test_is_update_available_older_version(self):
        """Test that older version is not an update."""
        result = self.checker.is_update_available("1.2.2", "1.2.3")

        self.assertFalse(result)

    def test_fetch_update_info_timeout(self):
        """Test fetch with request timeout."""
        self.mock_download_manager.set_should_fail(True)

        async def run_test():
            return await self.checker.fetch_update_info("waveshare_esp32_s3_touch_lcd_2")

        # MockDownloadManager returns None on failure, which causes an error
        with self.assertRaises(ValueError) as cm:
            run_async(run_test())

        self.assertIn("Invalid JSON", str(cm.exception))

    def test_fetch_update_info_connection_refused(self):
        """Test fetch with connection refused."""
        self.mock_download_manager.set_should_fail(True)

        async def run_test():
            return await self.checker.fetch_update_info("waveshare_esp32_s3_touch_lcd_2")

        # MockDownloadManager returns None on failure, which causes an error
        with self.assertRaises(ValueError) as cm:
            run_async(run_test())

        self.assertIn("Invalid JSON", str(cm.exception))

    def test_fetch_update_info_empty_response(self):
        """Test fetch with empty response."""
        self.mock_download_manager.set_download_data(b'')

        async def run_test():
            return await self.checker.fetch_update_info("waveshare_esp32_s3_touch_lcd_2")

        with self.assertRaises(ValueError) as cm:
            run_async(run_test())

        self.assertIn("Invalid JSON", str(cm.exception))

    def test_fetch_update_info_server_error_500(self):
        """Test fetch with 500 server error."""
        self.mock_download_manager.set_should_fail(True)

        async def run_test():
            return await self.checker.fetch_update_info("waveshare_esp32_s3_touch_lcd_2")

        with self.assertRaises(ValueError) as cm:
            run_async(run_test())

        self.assertIn("Invalid JSON", str(cm.exception))

    def test_fetch_update_info_missing_changelog(self):
        """Test fetch with missing changelog field."""
        import json
        self.mock_download_manager.set_download_data(
            json.dumps({"version": "1.0.0", "download_url": "http://example.com"}).encode()
        )

        async def run_test():
            return await self.checker.fetch_update_info("waveshare_esp32_s3_touch_lcd_2")

        try:
            run_async(run_test())
            self.fail("Should have raised exception for missing changelog")
        except ValueError as e:
            self.assertIn("changelog", str(e))

    def test_get_update_url_custom_hardware(self):
        """Test URL generation for custom hardware IDs."""
        url1 = self.checker.get_update_url("custom-device-v1")
        self.assertIn(url1, (
            "https://updates.micropythonos.com/osupdate_custom-device-v1.json",
            "https://updates.micropythonos.org/osupdate_custom-device-v1.json",
        ))

        url2 = self.checker.get_update_url("test-123")
        self.assertIn(url2, (
            "https://updates.micropythonos.com/osupdate_test-123.json",
            "https://updates.micropythonos.org/osupdate_test-123.json",
        ))

    def test_get_update_url_uses_both_mirrors(self):
        """Test that both mirrors can be selected with a mock RNG."""
        seen = set()
        for bit in (0, 1):
            mock_rng = MockRNG(fixed_bits=bit)
            checker = UpdateChecker(
                download_manager=self.mock_download_manager,
                json_module=self.mock_json,
                rng=mock_rng,
            )
            url = checker.get_update_url("waveshare_esp32_s3_touch_lcd_2")
            domain = url.split("/osupdate_")[0]
            seen.add(domain)
        self.assertEqual(seen, {
            "https://updates.micropythonos.com",
            "https://updates.micropythonos.org",
        })

    def test_get_update_url_stores_chosen_mirror(self):
        """Test that chosen_mirror is set after get_update_url call."""
        mock_rng = MockRNG(fixed_bits=0)
        checker = UpdateChecker(
            download_manager=self.mock_download_manager,
            json_module=self.mock_json,
            rng=mock_rng,
        )
        checker.get_update_url("test-device")
        self.assertEqual(checker._chosen_mirror, "https://updates.micropythonos.com")


class TestUpdateDownloader(unittest.TestCase):
    """Test UpdateDownloader class with async DownloadManager."""

    def setUp(self):
        self.mock_download_manager = MockDownloadManager()
        self.mock_partition = MockPartition
        self.downloader = UpdateDownloader(
            partition_module=self.mock_partition,
            download_manager=self.mock_download_manager
        )

    def test_download_and_install_success(self):
        """Test successful download and install."""
        # Create 8KB of test data (2 blocks of 4096 bytes)
        test_data = b'A' * 8192
        self.mock_download_manager.set_download_data(test_data)
        self.mock_download_manager.chunk_size = 4096

        progress_calls = []
        async def progress_cb(percent):
            progress_calls.append(percent)

        async def run_test():
            return await self.downloader.download_and_install(
                "http://example.com/update.bin",
                progress_callback=progress_cb
            )

        result = run_async(run_test())

        self.assertTrue(result['success'])
        self.assertEqual(result['bytes_written'], 8192)
        self.assertIsNone(result['error'])
        # MicroPython unittest doesn't have assertGreater
        self.assertTrue(len(progress_calls) > 0, "Should have progress callbacks")

    def test_download_short_of_announced_size_fails(self):
        """A body shorter than the size the server announced must not be
        reported as a finished download."""
        test_data = b'A' * 8192
        self.mock_download_manager.set_download_data(test_data)
        self.mock_download_manager.chunk_size = 4096
        self.mock_download_manager.reported_total_size = 16384

        async def run_test():
            return await self.downloader.download_and_install(
                "http://example.com/update.bin")

        result = run_async(run_test())

        self.assertFalse(result['success'])
        self.assertIn("incomplete", str(result['error']).lower())

    def test_download_and_install_cancelled(self):
        """Test cancelled download."""
        test_data = b'A' * 8192
        self.mock_download_manager.set_download_data(test_data)
        self.mock_download_manager.chunk_size = 4096

        call_count = [0]
        def should_continue():
            call_count[0] += 1
            return call_count[0] < 2  # Cancel after first chunk

        async def run_test():
            return await self.downloader.download_and_install(
                "http://example.com/update.bin",
                should_continue_callback=should_continue
            )

        result = run_async(run_test())

        self.assertFalse(result['success'])
        self.assertIn("cancelled", result['error'].lower())

    def test_download_with_padding(self):
        """Test that last chunk is properly padded."""
        # 5000 bytes - not a multiple of 4096
        test_data = b'B' * 5000
        self.mock_download_manager.set_download_data(test_data)
        self.mock_download_manager.chunk_size = 4096

        async def run_test():
            return await self.downloader.download_and_install(
                "http://example.com/update.bin"
            )

        result = run_async(run_test())

        self.assertTrue(result['success'])
        # Should be padded to 8192 (2 * 4096)
        self.assertEqual(result['bytes_written'], 8192)

    def test_download_with_network_error(self):
        """Test download with network error during transfer."""
        self.mock_download_manager.set_should_fail(True)

        async def run_test():
            return await self.downloader.download_and_install(
                "http://example.com/update.bin"
            )

        result = run_async(run_test())

        self.assertFalse(result['success'])
        self.assertIsNotNone(result['error'])

    def test_download_with_zero_content_length(self):
        """Test download with missing or zero Content-Length."""
        test_data = b'C' * 1000
        self.mock_download_manager.set_download_data(test_data)
        self.mock_download_manager.chunk_size = 1000

        async def run_test():
            return await self.downloader.download_and_install(
                "http://example.com/update.bin"
            )

        result = run_async(run_test())

        # Should still work, just with unknown total size initially
        self.assertTrue(result['success'])

    def test_download_progress_callback_called(self):
        """Test that progress callback is called during download."""
        test_data = b'D' * 8192
        self.mock_download_manager.set_download_data(test_data)
        self.mock_download_manager.chunk_size = 4096

        progress_values = []
        async def track_progress(percent):
            progress_values.append(percent)

        async def run_test():
            return await self.downloader.download_and_install(
                "http://example.com/update.bin",
                progress_callback=track_progress
            )

        result = run_async(run_test())

        self.assertTrue(result['success'])
        # Should have at least 2 progress updates (for 2 chunks of 4096)
        self.assertTrue(len(progress_values) >= 2)
        # Last progress should be 100%
        self.assertEqual(progress_values[-1], 100)

    def test_download_small_file(self):
        """Test downloading a file smaller than one chunk."""
        test_data = b'E' * 100  # Only 100 bytes
        self.mock_download_manager.set_download_data(test_data)
        self.mock_download_manager.chunk_size = 100

        async def run_test():
            return await self.downloader.download_and_install(
                "http://example.com/update.bin"
            )

        result = run_async(run_test())

        self.assertTrue(result['success'])
        # Should be padded to 4096
        self.assertEqual(result['bytes_written'], 4096)

    def test_download_exact_chunk_multiple(self):
        """Test downloading exactly 2 chunks (no padding needed)."""
        test_data = b'F' * 8192  # Exactly 2 * 4096
        self.mock_download_manager.set_download_data(test_data)
        self.mock_download_manager.chunk_size = 4096

        async def run_test():
            return await self.downloader.download_and_install(
                "http://example.com/update.bin"
            )

        result = run_async(run_test())

        self.assertTrue(result['success'])
        self.assertEqual(result['bytes_written'], 8192)

    def test_network_error_detection_econnaborted(self):
        """Test that ECONNABORTED error is detected as network error."""
        error = OSError(-113, "ECONNABORTED")
        self.assertTrue(DownloadManager.is_network_error(error))

    def test_network_error_detection_econnreset(self):
        """Test that ECONNRESET error is detected as network error."""
        error = OSError(-104, "ECONNRESET")
        self.assertTrue(DownloadManager.is_network_error(error))

    def test_network_error_detection_etimedout(self):
        """Test that ETIMEDOUT error is detected as network error."""
        error = OSError(-110, "ETIMEDOUT")
        self.assertTrue(DownloadManager.is_network_error(error))

    def test_network_error_detection_ehostunreach(self):
        """Test that EHOSTUNREACH error is detected as network error."""
        error = OSError(-118, "EHOSTUNREACH")
        self.assertTrue(DownloadManager.is_network_error(error))

    def test_network_error_detection_by_message(self):
        """Test that network errors are detected by message."""
        self.assertTrue(DownloadManager.is_network_error(Exception("Connection reset by peer")))
        self.assertTrue(DownloadManager.is_network_error(Exception("Connection aborted")))
        self.assertTrue(DownloadManager.is_network_error(Exception("Broken pipe")))

    def test_non_network_error_not_detected(self):
        """Test that non-network errors are not detected as network errors."""
        self.assertFalse(DownloadManager.is_network_error(ValueError("Invalid data")))
        self.assertFalse(DownloadManager.is_network_error(Exception("File not found")))
        self.assertFalse(DownloadManager.is_network_error(KeyError("missing")))

    def test_download_pauses_on_network_error_during_read(self):
        """Test that download pauses when network error occurs during read."""
        # Set up mock to raise network error after first chunk
        test_data = b'G' * 16384  # 4 chunks
        self.mock_download_manager.set_download_data(test_data)
        self.mock_download_manager.chunk_size = 4096
        self.mock_download_manager.set_fail_after_bytes(4096)  # Fail after first chunk

        async def run_test():
            return await self.downloader.download_and_install(
                "http://example.com/update.bin"
            )

        result = run_async(run_test())

        self.assertFalse(result['success'])
        self.assertTrue(result['paused'])
        self.assertEqual(result['bytes_written'], 4096)  # Should have written first chunk
        self.assertIsNone(result['error'])  # Pause, not error

    def test_download_resumes_from_saved_position(self):
        """Test that download resumes from the last written position."""
        # Simulate partial download
        self.downloader.bytes_written_so_far = 8192  # Already downloaded 2 chunks
        self.downloader.total_size_expected = 12288

        # Server should receive Range header - only remaining data
        remaining_data = b'H' * 4096  # Last chunk
        self.mock_download_manager.set_download_data(remaining_data)
        self.mock_download_manager.chunk_size = 4096

        async def run_test():
            return await self.downloader.download_and_install(
                "http://example.com/update.bin"
            )

        result = run_async(run_test())

        self.assertTrue(result['success'])
        self.assertEqual(result['bytes_written'], 12288)
        # Check that Range header was set
        self.assertIsNotNone(self.mock_download_manager.headers_received)
        self.assertIn('Range', self.mock_download_manager.headers_received)
        self.assertEqual(self.mock_download_manager.headers_received['Range'], 'bytes=8192-')

    def test_resume_failure_preserves_state(self):
        """Test that resume failures preserve download state for retry."""
        # Simulate partial download state
        self.downloader.bytes_written_so_far = 245760  # 60 chunks already downloaded
        self.downloader.total_size_expected = 3391488

        # Resume attempt fails immediately with network error
        self.mock_download_manager.set_download_data(b'')
        self.mock_download_manager.set_fail_after_bytes(0)  # Fail immediately

        async def run_test():
            return await self.downloader.download_and_install(
                "http://example.com/update.bin"
            )

        result = run_async(run_test())

        # Should pause, not fail
        self.assertFalse(result['success'])
        self.assertTrue(result['paused'])
        self.assertIsNone(result['error'])

        # Critical: Must preserve progress for next retry
        self.assertEqual(result['bytes_written'], 245760, "Must preserve bytes_written")
        self.assertEqual(result['total_size'], 3391488, "Must preserve total_size")
        self.assertEqual(self.downloader.bytes_written_so_far, 245760, "Must preserve internal state")


def _make_block_data(block_idx):
    """Create a 4096-byte block with block_idx embedded for integrity checking."""
    header = bytes([block_idx & 0xFF, (block_idx >> 8) & 0xFF])
    fill = bytes([(block_idx + j) & 0xFF for j in range(4096 - 2)])
    return header + fill


def _make_test_data(num_blocks):
    return b"".join(_make_block_data(i) for i in range(num_blocks))


def _verify_all_blocks(partition, num_blocks):
    for i in range(num_blocks):
        expected = _make_block_data(i)
        actual = partition.blocks.get(i, b"")
        if actual != expected:
            return False, "block %d mismatch: expected %s, got %s" % (
                i, expected[:4], actual[:4] if actual else b"empty"
            )
    return True, ""


class RangeAwareMockDownloadManager:
    def __init__(self):
        self._data = b""
        self._fail_positions = []
        self._fail_index = 0
        self._chunk_size = 4096
        self._respect_range = True
        self.headers_received = None
        self.url_received = None
        self.call_history = []

    def set_download_data(self, data):
        self._data = data

    def set_fail_positions(self, positions):
        self._fail_positions = list(positions)
        self._fail_index = 0

    def set_should_fail(self, should_fail):
        if should_fail:
            self.set_fail_positions([0])

    def set_fail_after_bytes(self, bytes_count):
        self.set_fail_positions([bytes_count])

    async def download_url(self, url, outfile=None, total_size=None,
                          progress_callback=None, chunk_callback=None, headers=None,
                          speed_callback=None, redact_url=False, size_callback=None):
        from mpos.net.download_manager import DownloadManager

        headers = DownloadManager._merge_headers(headers)
        self.url_received = url
        self.headers_received = headers
        self.call_history.append({
            "url": url,
            "headers": headers,
        })

        start_pos = 0
        if headers and self._respect_range:
            range_val = headers.get("Range", "")
            if range_val and "bytes=" in range_val:
                try:
                    range_part = range_val.split("bytes=")[1]
                    if range_part.endswith("-"):
                        start_pos = int(range_part[:-1])
                    else:
                        parts = range_part.split("-")
                        start_pos = int(parts[0])
                except (ValueError, IndexError):
                    pass

        if outfile or chunk_callback:
            data_to_send = self._data[start_pos:]
            bytes_sent = 0

            for offset in range(0, len(data_to_send), self._chunk_size):
                chunk = data_to_send[offset:offset + self._chunk_size]
                if not chunk:
                    break

                abs_pos = start_pos + bytes_sent
                if self._fail_index < len(self._fail_positions):
                    fail_at = self._fail_positions[self._fail_index]
                    if abs_pos >= fail_at:
                        self._fail_index += 1
                        raise OSError(-113, "ECONNABORTED")

                if chunk_callback:
                    await chunk_callback(chunk)

                bytes_sent += len(chunk)

            return True
        else:
            return self._data


class TestUpdateDownloaderResumeIntegrity(unittest.TestCase):
    def setUp(self):
        self.mock_download_manager = RangeAwareMockDownloadManager()
        self.downloader = UpdateDownloader(
            partition_module=MockPartition,
            download_manager=self.mock_download_manager
        )

    def test_resume_data_integrity_single_pause(self):
        """Pause once then resume: verify every block has correct content."""
        NUM_BLOCKS = 8
        test_data = _make_test_data(NUM_BLOCKS)
        self.mock_download_manager.set_download_data(test_data)
        self.mock_download_manager.set_fail_positions([4096 * 3])

        result = run_async(self.downloader.download_and_install(
            "http://example.com/update.bin"
        ))
        self.assertFalse(result["success"])
        self.assertTrue(result["paused"])
        self.assertEqual(result["bytes_written"], 4096 * 3)
        part = self.downloader._current_partition

        result = run_async(self.downloader.download_and_install(
            "http://example.com/update.bin"
        ))
        self.assertTrue(result["success"])
        self.assertEqual(result["bytes_written"], 4096 * NUM_BLOCKS)

        ok, msg = _verify_all_blocks(part, NUM_BLOCKS)
        self.assertTrue(ok, msg)

    def test_resume_data_integrity_multi_pause(self):
        """Multiple pause/resume cycles: verify blocks after each and at end."""
        NUM_BLOCKS = 12
        test_data = _make_test_data(NUM_BLOCKS)
        self.mock_download_manager.set_download_data(test_data)
        self.mock_download_manager.set_fail_positions(
            [4096 * 2, 4096 * 5, 4096 * 8]
        )

        r = run_async(self.downloader.download_and_install(
            "http://example.com/update.bin"
        ))
        self.assertTrue(r["paused"])
        self.assertEqual(r["bytes_written"], 4096 * 2)
        part = self.downloader._current_partition

        r = run_async(self.downloader.download_and_install(
            "http://example.com/update.bin"
        ))
        self.assertTrue(r["paused"])
        self.assertEqual(r["bytes_written"], 4096 * 5)
        ok, msg = _verify_all_blocks(part, 5)
        self.assertTrue(ok, "after pause 2: " + msg)

        r = run_async(self.downloader.download_and_install(
            "http://example.com/update.bin"
        ))
        self.assertTrue(r["paused"])
        self.assertEqual(r["bytes_written"], 4096 * 8)

        r = run_async(self.downloader.download_and_install(
            "http://example.com/update.bin"
        ))
        self.assertTrue(r["success"])
        self.assertEqual(r["bytes_written"], 4096 * NUM_BLOCKS)

        ok, msg = _verify_all_blocks(part, NUM_BLOCKS)
        self.assertTrue(ok, msg)

    def test_resume_after_buffer_discard(self):
        """Pause mid-block (partial buffer): resume must restore missing bytes."""
        NUM_BLOCKS = 6
        test_data = _make_test_data(NUM_BLOCKS)
        self.mock_download_manager.set_download_data(test_data)
        # fail AFTER the first full block but before buffer reaches next block boundary
        # 4096 * 1 + 2048 = 6144: after block 0 + 2048 bytes of block 1 in buffer
        self.mock_download_manager.set_fail_positions([4096 + 2048])
        self.mock_download_manager._chunk_size = 2048

        result = run_async(self.downloader.download_and_install(
            "http://example.com/update.bin"
        ))
        self.assertFalse(result["success"])
        self.assertTrue(result["paused"])
        # Only block 0 fully written; 2048 bytes of block 1 were in buffer and discarded
        self.assertEqual(result["bytes_written"], 4096)
        part = self.downloader._current_partition

        # Resume: Range header must start from byte 4096, re-sending the lost 2048 bytes
        result = run_async(self.downloader.download_and_install(
            "http://example.com/update.bin"
        ))
        self.assertTrue(result["success"])
        self.assertEqual(result["bytes_written"], 4096 * NUM_BLOCKS)

        ok, msg = _verify_all_blocks(part, NUM_BLOCKS)
        self.assertTrue(ok, msg)

    def test_resume_many_brief_drops(self):
        """Many brief pauses (simulating flaky WiFi): verify final integrity."""
        NUM_BLOCKS = 20
        test_data = _make_test_data(NUM_BLOCKS)
        self.mock_download_manager.set_download_data(test_data)
        drops = [4096 * i for i in range(1, 11)]
        self.mock_download_manager.set_fail_positions(drops)

        for expected_pause in range(10):
            r = run_async(self.downloader.download_and_install(
                "http://example.com/update.bin"
            ))
            self.assertTrue(r["paused"], "pause %d" % expected_pause)
        part = self.downloader._current_partition

        r = run_async(self.downloader.download_and_install(
            "http://example.com/update.bin"
        ))
        self.assertTrue(r["success"])
        self.assertEqual(r["bytes_written"], 4096 * NUM_BLOCKS)

        ok, msg = _verify_all_blocks(part, NUM_BLOCKS)
        self.assertTrue(ok, "after 10 drops: " + msg)

    def test_resume_data_integrity_after_wifi_returns(self):
        """Full download with a pause: after WiFi returns and resume completes,
        every block must contain its own data (no shift or corruption)."""
        NUM_BLOCKS = 8
        test_data = _make_test_data(NUM_BLOCKS)
        self.mock_download_manager.set_download_data(test_data)
        self.mock_download_manager.set_fail_positions([4096 * 3])

        result = run_async(self.downloader.download_and_install(
            "http://example.com/update.bin"
        ))
        self.assertTrue(result["paused"])
        self.assertEqual(result["bytes_written"], 4096 * 3)
        part = self.downloader._current_partition

        # Resume after WiFi returns — server correctly supports Range (206)
        result = run_async(self.downloader.download_and_install(
            "http://example.com/update.bin"
        ))
        self.assertTrue(result["success"])
        self.assertEqual(result["bytes_written"], 4096 * NUM_BLOCKS)

        ok, msg = _verify_all_blocks(part, NUM_BLOCKS)
        self.assertTrue(ok, msg)


class MockLVGLButton:
     """Mock LVGL button for testing button state and text."""
     
     def __init__(self, initial_disabled=True):
         self.disabled = initial_disabled
         self.children = []
         self.hidden = False
     
     def add_state(self, state):
         """Add a state flag (e.g., lv.STATE.DISABLED)."""
         self.disabled = True
     
     def remove_state(self, state):
         """Remove a state flag."""
         self.disabled = False
     
     def add_flag(self, flag):
         """Add a flag (e.g., lv.obj.FLAG.HIDDEN)."""
         self.hidden = True
     
     def remove_flag(self, flag):
         """Remove a flag."""
         self.hidden = False

     def has_flag(self, flag):
         return self.hidden

     def get_y(self):
         return 0

     def get_height(self):
         return 10

     def align_to(self, ref, align, x, y):
         pass

     def set_y(self, y):
         pass

     def set_height(self, h):
         pass
     
     def get_child(self, index):
         """Get child widget by index."""
         if index < len(self.children):
             return self.children[index]
         return None
     
     def is_disabled(self):
         """Check if button is disabled."""
         return self.disabled
     
     def is_hidden(self):
         """Check if button is hidden."""
         return self.hidden
     
     def set_text(self, text):
         """Set button text (for compatibility with direct text setting)."""
         if self.children and hasattr(self.children[0], 'set_text'):
             self.children[0].set_text(text)


class MockLVGLLabel:
    """Mock LVGL label for testing text content."""
    
    def __init__(self):
        self.text = ""
    
    def set_text(self, text):
        """Set label text."""
        self.text = text
    
    def get_text(self):
        """Get label text."""
        return self.text
    
    def center(self):
        """Mock center method (no-op for testing)."""
        pass


class MockUpdateManager:
    def __init__(self):
        self._update_info = None
        self._state_callback = None

    def get_update_info(self):
        return self._update_info

    def set_state_callback(self, cb):
        self._state_callback = cb

    def clear_state_callback(self):
        self._state_callback = None


class TestOSUpdateButtonBehavior(unittest.TestCase):

    def setUp(self):
        from osupdate import OSUpdate
        self.app = OSUpdate()
        self.mock_button = MockLVGLButton(initial_disabled=True)
        self.mock_label = MockLVGLLabel()
        self.mock_button.children = [self.mock_label]
        self.mock_check_again_button = MockLVGLButton(initial_disabled=False)
        self.app.install_button = self.mock_button
        self.app.check_again_button = self.mock_check_again_button
        self.app.status_label = MockLVGLLabel()
        self.mock_um = MockUpdateManager()
        self.app._um = self.mock_um
        self.app.changelog_container = MockLVGLButton(initial_disabled=False)
        self.app._populate_changelog = lambda *a: None

    def test_button_initially_disabled(self):
        self.assertTrue(self.mock_button.is_disabled())

    def test_update_install_button_newer(self):
        self.app._update_install_button("newer")
        label = self.mock_button.get_child(0)
        self.assertEqual(label.get_text(), "Install new version")
        self.assertFalse(self.mock_button.is_disabled())

    def test_update_install_button_same(self):
        self.app._update_install_button("same")
        label = self.mock_button.get_child(0)
        self.assertEqual(label.get_text(), "Install same version")
        self.assertFalse(self.mock_button.is_disabled())

    def test_update_install_button_older(self):
        self.app._update_install_button("older")
        label = self.mock_button.get_child(0)
        self.assertEqual(label.get_text(), "Install old version")
        self.assertFalse(self.mock_button.is_disabled())

    def test_sync_ui_update_available(self):
        self.mock_um._update_info = {
            "version": "1.1.0",
            "download_url": "http://example.com/update.bin",
            "changelog": "Bug fixes",
            "comparison": "newer"
        }
        self.app._sync_ui(UpdateState.UPDATE_AVAILABLE)
        label = self.mock_button.get_child(0)
        self.assertEqual(label.get_text(), "Install new version")
        self.assertFalse(self.mock_button.is_disabled())

    def test_sync_ui_no_update(self):
        self.mock_um._update_info = {
            "version": "1.0.0",
            "download_url": "http://example.com/update.bin",
            "changelog": "Same version",
            "comparison": "same"
        }
        self.app._sync_ui(UpdateState.NO_UPDATE)
        label = self.mock_button.get_child(0)
        self.assertEqual(label.get_text(), "Install same version")
        self.assertFalse(self.mock_button.is_disabled())

    def test_sync_ui_waiting_wifi(self):
        self.app._sync_ui(UpdateState.WAITING_WIFI)
        self.assertIn("Waiting for WiFi", self.app.status_label.get_text())
        self.assertFalse(self.app.check_again_button.is_hidden())

    def test_sync_ui_download_paused_shows_retry(self):
        self.app._sync_ui(UpdateState.DOWNLOAD_PAUSED)
        self.assertIn("paused", self.app.status_label.get_text().lower())
        self.assertFalse(self.app.check_again_button.is_hidden())

    def test_sync_ui_checking_update(self):
        self.app._sync_ui(UpdateState.CHECKING_UPDATE)
        self.assertEqual(self.app.status_label.get_text(), "Checking for OS updates...")
        self.assertFalse(self.app.check_again_button.is_hidden())


class TestOSUpdateRetry(unittest.TestCase):
    """The Retry button must work in every state that can stall: it resumes a
    partial download, and otherwise re-checks and asks WiFi to reconnect."""

    class MockDownloader:
        def __init__(self, partial):
            self.bytes_written_so_far = partial

        def reset(self):
            self.bytes_written_so_far = 0

    class MockConnectivity:
        def __init__(self, link_up=True):
            self.link_up = link_up
            self.reconnect_requested = False

        def is_online(self):
            return self.link_up

        def is_wifi_connected(self):
            return self.link_up

        def request_reconnect(self):
            self.reconnect_requested = True
            return True

    class MockUM:
        def __init__(self, state, partial=0, link_up=True):
            self._state = state
            self._update_info = None
            self.update_downloader = TestOSUpdateRetry.MockDownloader(partial)
            self.connectivity_manager = TestOSUpdateRetry.MockConnectivity(link_up)
            self.check_for_update_now_called = False

        def get_state(self):
            return self._state

        def set_state(self, state):
            self._state = state

        def get_update_info(self):
            return self._update_info

        def check_for_update_now(self):
            self.check_for_update_now_called = True

    def setUp(self):
        from osupdate import OSUpdate
        self.osupdate_module = sys.modules["osupdate"]
        self.app = OSUpdate()
        self.app.status_label = MockLVGLLabel()
        self.app.install_button = MockLVGLButton(initial_disabled=True)
        self.app.install_button.children = [MockLVGLLabel()]
        self.app.check_again_button = MockLVGLButton(initial_disabled=False)
        self.app.check_again_button.children = [MockLVGLLabel()]
        self.app.changelog_container = MockLVGLButton(initial_disabled=False)
        self.app._populate_changelog = lambda *a: None
        self.app.has_foreground = lambda: True

    def _run_click_capturing_tasks(self):
        created = []
        original = self.osupdate_module.TaskManager.create_task

        def _fake_create_task(coro):
            created.append(coro)
            return None

        self.osupdate_module.TaskManager.create_task = _fake_create_task
        try:
            self.app.check_again_click()
        finally:
            self.osupdate_module.TaskManager.create_task = original
        return created

    def test_retry_resumes_partial_download(self):
        self.app._um = self.MockUM(UpdateState.ERROR, partial=1048576)
        self.app._last_url = "http://example.com/update.ota"

        created = self._run_click_capturing_tasks()

        self.assertEqual(len(created), 1)
        self.assertTrue(self.app._downloading)
        self.assertEqual(self.app._um.get_state(), UpdateState.DOWNLOADING)
        self.assertEqual(self.app.install_button.get_child(0).get_text(),
                         "Cancel update")
        self.assertFalse(self.app._um.check_for_update_now_called)
        created[0].close()

    def test_retry_without_partial_download_checks_again_and_reconnects(self):
        self.app._um = self.MockUM(UpdateState.WAITING_WIFI, partial=0,
                                   link_up=False)

        created = self._run_click_capturing_tasks()

        self.assertEqual(created, [])
        self.assertTrue(self.app._um.check_for_update_now_called)
        self.assertTrue(self.app._um.connectivity_manager.reconnect_requested)

    def test_retry_when_wifi_link_up_does_not_reconnect(self):
        self.app._um = self.MockUM(UpdateState.ERROR, partial=0, link_up=True)

        self._run_click_capturing_tasks()

        self.assertTrue(self.app._um.check_for_update_now_called)
        self.assertFalse(self.app._um.connectivity_manager.reconnect_requested)


class TestFormatSetBootError(unittest.TestCase):
    """Test mapping of ESP set_boot errors to user-friendly messages."""

    def test_validate_failed(self):
        raw, friendly = format_set_boot_error(OSError(-5379, "ESP_ERR_OTA_VALIDATE_FAILED"))
        self.assertIn("ESP_ERR_OTA_VALIDATE_FAILED", raw)
        self.assertIn("invalid", friendly.lower())
        self.assertIn("corrupted", friendly.lower())

    def test_partition_conflict(self):
        raw, friendly = format_set_boot_error(OSError(-5377, "ESP_ERR_OTA_PARTITION_CONFLICT"))
        self.assertIn("ESP_ERR_OTA_PARTITION_CONFLICT", raw)
        self.assertIn("running partition", friendly.lower())

    def test_unknown_error_has_fallback(self):
        raw, friendly = format_set_boot_error(OSError("some unexpected failure"))
        self.assertEqual(raw, "some unexpected failure")
        self.assertIn("try again", friendly.lower())


class MockDownloaderUpdateManager:
    """Minimal stand-in for UpdateManager used by _run_download tests."""

    def __init__(self, start_download_result):
        self._start_download_result = start_download_result

    async def start_download(self, *args, **kwargs):
        return self._start_download_result

    def get_update_info(self):
        return {"comparison": "newer", "version": "0.0.0", "download_url": "http://example.com/update.bin", "changelog": ""}


class TestOSUpdateRunDownload(unittest.TestCase):
    """Test _run_download error handling after a successful download stream."""

    def setUp(self):
        import osupdate
        import osupdate_core
        self.osupdate_module = osupdate
        self.osupdate_core_module = osupdate_core

        from osupdate import OSUpdate
        self.app = OSUpdate()
        self.app.has_foreground = lambda: True
        self.app.status_label = MockLVGLLabel()
        self.app.install_button = MockLVGLButton(initial_disabled=True)
        self.app.install_button.children = [MockLVGLLabel()]
        self.app._um = MockDownloaderUpdateManager({"success": True, "bytes_written": 0, "total_size": 0})

        self._original_sleep = osupdate.TaskManager.sleep
        self._original_set_boot = osupdate_core.UpdateDownloader.set_boot_partition_and_restart

        osupdate.TaskManager.sleep = staticmethod(lambda s: asyncio.sleep(0))

    def tearDown(self):
        self.osupdate_module.TaskManager.sleep = self._original_sleep
        self.osupdate_core_module.UpdateDownloader.set_boot_partition_and_restart = self._original_set_boot

    def test_set_boot_failure_updates_ui(self):
        def failing_set_boot(self):
            raise OSError(-5379, "ESP_ERR_OTA_VALIDATE_FAILED")

        self.osupdate_core_module.UpdateDownloader.set_boot_partition_and_restart = failing_set_boot

        run_async(self.app._run_download("http://example.com/update.bin"))

        status_text = self.app.status_label.get_text()
        self.assertIn("Update failed to activate", status_text)
        self.assertIn("ESP_ERR_OTA_VALIDATE_FAILED", status_text)
        self.assertIn("corrupted", status_text.lower())
        self.assertFalse(self.app.install_button.is_disabled())


class MockConnectivityManager:
    def __init__(self, online=True):
        self._online = online

    def is_online(self):
        return self._online

    def is_wifi_connected(self):
        return self._online

    def register_callback(self, cb):
        pass

    def unregister_callback(self, cb):
        pass


class TestOSUpdateCheckForUpdateErrorHandling(unittest.TestCase):

    def setUp(self):
        from osupdate_core import UpdateManager
        UpdateManager._instance = None
        self.um = UpdateManager.get_instance()
        self.um.connectivity_manager = MockConnectivityManager(online=True)
        self.um._notify_update_available = lambda: None
        self.um._clear_update_available_notification = lambda: None
        self.um._check_in_progress = False
        self.um._last_check_ts = None

        async def mock_fetch(hwid):
            raise OSError(-202, "MBEDTLS_ERR_NET_UNKNOWN_HOST")
        self.um.update_checker.fetch_update_info = mock_fetch

    def tearDown(self):
        from osupdate_core import UpdateManager
        UpdateManager._instance = None

    def test_network_error_wifi_online_goes_to_error(self):
        self.um.connectivity_manager._online = True
        run_async(self.um.check_for_update())
        self.assertEqual(self.um.current_state, "error")

    def test_network_error_wifi_offline_goes_to_waiting_wifi(self):
        self.um.connectivity_manager._online = False
        run_async(self.um.check_for_update())
        self.assertEqual(self.um.current_state, "waiting_wifi")

    def test_network_error_no_connectivity_manager_falls_back_to_waiting_wifi(self):
        self.um.connectivity_manager = None
        run_async(self.um.check_for_update())
        self.assertEqual(self.um.current_state, "waiting_wifi")


class TestUpdateId(unittest.TestCase):
    """Which osupdate_<id>.json a board asks for."""

    HARDWARE_ID = "waveshare_esp32_p4_wifi6_touch_lcd_4_3"

    def setUp(self):
        import osupdate_core
        from mpos import DeviceInfo
        self.core = osupdate_core
        self.device_info = DeviceInfo
        self._hardware_id = DeviceInfo.hardware_id
        self._p4_chip_revision = osupdate_core.p4_chip_revision
        DeviceInfo.set_hardware_id(self.HARDWARE_ID)

    def tearDown(self):
        self.core.p4_chip_revision = self._p4_chip_revision
        self.device_info.set_hardware_id(self._hardware_id)
        self.core.UpdateManager._instance = None

    def _id_on(self, revision):
        self.core.p4_chip_revision = lambda: revision
        return self.core.get_update_id()

    def test_boards_without_a_p4_use_their_hardware_id(self):
        self.assertEqual(self._id_on(None), self.HARDWARE_ID)

    def test_p4_before_v3_uses_its_hardware_id(self):
        self.assertEqual(self._id_on((0, 1)), self.HARDWARE_ID)
        self.assertEqual(self._id_on((1, 3)), self.HARDWARE_ID)

    def test_p4_v3_uses_the_rev3_image(self):
        self.assertEqual(self._id_on((3, 0)), "esp32p4-rev3")
        self.assertEqual(self._id_on((3, 2)), "esp32p4-rev3")

    def test_update_check_asks_for_that_id(self):
        self.core.p4_chip_revision = lambda: (3, 2)
        self.core.UpdateManager._instance = None
        manager = self.core.UpdateManager.get_instance()
        manager.connectivity_manager = MockConnectivityManager(online=True)
        manager._notify_update_available = lambda: None
        manager._clear_update_available_notification = lambda: None
        asked = []

        async def mock_fetch(update_id):
            asked.append(update_id)
            raise OSError(-202, "MBEDTLS_ERR_NET_UNKNOWN_HOST")
        manager.update_checker.fetch_update_info = mock_fetch

        run_async(manager.check_for_update())
        self.assertEqual(asked, ["esp32p4-rev3"])


class TestStartDownloadRetries(unittest.TestCase):
    """A server that keeps dropping the body must not retry forever."""

    class AlwaysPausedDownloader:
        def __init__(self):
            self.calls = 0
            self.bytes_written_so_far = 65536
            self.total_size_expected = 1048576

        async def download_and_install(self, url, progress_callback=None,
                                       speed_callback=None,
                                       should_continue_callback=None):
            self.calls += 1
            return {
                'success': False,
                'paused': True,
                'bytes_written': self.bytes_written_so_far,
                'total_size': self.total_size_expected,
                'error': None,
            }

    def setUp(self):
        from osupdate_core import UpdateManager
        UpdateManager._instance = None
        self.um = UpdateManager.get_instance()
        self.um.connectivity_manager = MockConnectivityManager(online=True)
        self.um.update_downloader = self.AlwaysPausedDownloader()
        self.core = sys.modules["osupdate_core"]
        self._orig_sleep = self.core.TaskManager.sleep
        self.core.TaskManager.sleep = staticmethod(lambda s: asyncio.sleep(0))

    def tearDown(self):
        self.core.TaskManager.sleep = self._orig_sleep
        from osupdate_core import UpdateManager
        UpdateManager._instance = None

    def test_gives_up_after_max_consecutive_pauses(self):
        result = run_async(self.um.start_download("http://example.com/update.ota"))

        self.assertTrue(result.get('paused'))
        self.assertEqual(self.um.current_state, "error")
        # initial attempt + MAX_DOWNLOAD_RETRIES retries
        self.assertEqual(self.um.update_downloader.calls,
                         self.um.MAX_DOWNLOAD_RETRIES + 1)


class TestOSUpdateOnResumeConnectivity(unittest.TestCase):

    class MockUMWithConnectivity:
        def __init__(self, online=True):
            self._state = "idle"
            self.connectivity_manager = MockConnectivityManager(online=online)
            self._state_callback = None
            self.suppress_notifications = False
            self.check_for_update_now_called = False

        def get_state(self):
            return self._state

        def set_state(self, state):
            self._state = state
            if self._state_callback:
                self._state_callback(state)

        def set_state_callback(self, cb):
            self._state_callback = cb

        def clear_state_callback(self):
            self._state_callback = None

        def check_for_update_now(self):
            self.check_for_update_now_called = True

        def get_update_info(self):
            return None

    def setUp(self):
        from osupdate import OSUpdate
        self.app = OSUpdate()
        self.app.status_label = MockLVGLLabel()
        self.app.install_button = MockLVGLButton(initial_disabled=True)
        self.app.check_again_button = MockLVGLButton(initial_disabled=False)
        self.app.check_again_button.children = [MockLVGLLabel()]
        self.app.changelog_container = MockLVGLButton(initial_disabled=False)
        self.app._populate_changelog = lambda *a: None
        self.app.has_foreground = lambda: True
        self.mock_um = self.MockUMWithConnectivity(online=True)
        self.app._um = self.mock_um

    def test_on_resume_idle_wifi_offline_sets_waiting_wifi(self):
        self.mock_um._state = "idle"
        self.mock_um.connectivity_manager._online = False

        import lvgl as lv
        mock_screen = MockLVGLButton()
        self.app.onResume(mock_screen)
        self.assertEqual(self.mock_um._state, "waiting_wifi")
        self.assertFalse(self.mock_um.check_for_update_now_called)
        self.assertIn("Waiting for WiFi", self.app.status_label.get_text())

    def test_on_resume_idle_wifi_online_calls_check(self):
        self.mock_um._state = "idle"
        self.mock_um.connectivity_manager._online = True

        import lvgl as lv
        mock_screen = MockLVGLButton()
        self.app.onResume(mock_screen)
        self.assertTrue(self.mock_um.check_for_update_now_called)
        self.assertNotEqual(self.mock_um._state, "waiting_wifi")

    def test_on_resume_idle_no_connectivity_manager_still_calls_check(self):
        self.mock_um._state = "idle"
        self.mock_um.connectivity_manager = None

        import lvgl as lv
        mock_screen = MockLVGLButton()
        self.app.onResume(mock_screen)
        self.assertTrue(self.mock_um.check_for_update_now_called)

    def test_on_resume_checking_update_wifi_online_calls_check(self):
        self.mock_um._state = "checking_update"
        self.mock_um.connectivity_manager._online = True

        import lvgl as lv
        mock_screen = MockLVGLButton()
        self.app.onResume(mock_screen)
        self.assertTrue(self.mock_um.check_for_update_now_called)
        self.assertEqual(self.mock_um._state, "idle")

    def test_on_resume_checking_update_wifi_offline_sets_waiting_wifi(self):
        self.mock_um._state = "checking_update"
        self.mock_um.connectivity_manager._online = False

        import lvgl as lv
        mock_screen = MockLVGLButton()
        self.app.onResume(mock_screen)
        self.assertFalse(self.mock_um.check_for_update_now_called)
        self.assertEqual(self.mock_um._state, "waiting_wifi")

    def _resume_in(self, state, online):
        self.app.install_button.children = [MockLVGLLabel()]
        self.mock_um._state = state
        self.mock_um.connectivity_manager._online = online
        self.app.onResume(MockLVGLButton())

    def test_on_resume_after_no_update_checks_again(self):
        self._resume_in("no_update", online=True)
        self.assertTrue(self.mock_um.check_for_update_now_called)

    def test_on_resume_after_update_available_checks_again(self):
        self._resume_in("update_available", online=True)
        self.assertTrue(self.mock_um.check_for_update_now_called)

    def test_on_resume_after_error_checks_again(self):
        self._resume_in("error", online=True)
        self.assertTrue(self.mock_um.check_for_update_now_called)

    def test_on_resume_waiting_wifi_with_link_up_checks(self):
        self._resume_in("waiting_wifi", online=True)
        self.assertTrue(self.mock_um.check_for_update_now_called)

    def test_on_resume_after_no_update_offline_keeps_result(self):
        self._resume_in("no_update", online=False)
        self.assertFalse(self.mock_um.check_for_update_now_called)
        self.assertEqual(self.mock_um._state, "no_update")

    def test_on_resume_while_downloading_does_not_check(self):
        self._resume_in("downloading", online=True)
        self.assertFalse(self.mock_um.check_for_update_now_called)
        self.assertEqual(self.mock_um._state, "downloading")

    def test_on_resume_while_download_paused_does_not_check(self):
        self._resume_in("download_paused", online=True)
        self.assertFalse(self.mock_um.check_for_update_now_called)
        self.assertEqual(self.mock_um._state, "download_paused")
