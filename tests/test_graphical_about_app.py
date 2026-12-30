"""
Graphical test for the About app.

This test verifies that the About app displays correct information,
specifically that the Hardware ID shown matches the actual hardware ID.

This is a proof of concept for graphical testing that:
1. Starts an app programmatically
2. Verifies UI content via direct widget inspection
3. Works on both desktop and device

Usage:
"""

import unittest
import lvgl as lv
import mpos.ui
from mpos import (
    wait_for_text,
    find_label_with_text,
    verify_text_present,
    print_screen_labels,
    DeviceInfo,
    BuildInfo,
    AppManager,
)


class TestGraphicalAboutApp(unittest.TestCase):
    """Test suite for About app graphical verification."""

    def setUp(self):
        """Set up test fixtures before each test method."""
        self.hardware_id = DeviceInfo.hardware_id
        print(f"Testing with hardware ID: {self.hardware_id}")

    def tearDown(self):
        """Clean up after each test method."""
        try:
            mpos.ui.back_screen()
        except:
            pass

    def test_logo_fits_portrait_banner(self):
        from mpos import DisplayMetrics
        display = lv.display_get_default()
        original = DisplayMetrics.width(), DisplayMetrics.height()
        try:
            display.set_resolution(240, 320)
            DisplayMetrics.set_resolution(240, 320)
            self.assertTrue(AppManager.start_app("com.micropythonos.about"))
            self.assertTrue(wait_for_text("Hardware ID:", timeout=10))
            screen = lv.screen_active()
            screen.update_layout()
            banner = screen.get_child(0)
            logo = banner.get_child(0)
            self.assertTrue(logo.get_width() <= screen.get_content_width())
            self.assertEqual(logo.get_inner_align(), lv.image.ALIGN.CENTER)
        finally:
            display.set_resolution(*original)
            DisplayMetrics.set_resolution(*original)

    def test_about_app_shows_correct_hardware_id(self):
        """
        Test that About app displays the correct Hardware ID.
        """
        print("\n=== Starting About app test ===")

        result = AppManager.start_app("com.micropythonos.about")
        self.assertTrue(result, "Failed to start About app")

        self.assertTrue(
            wait_for_text("Hardware ID:", timeout=10),
            "About app did not load within timeout",
        )

        screen = lv.screen_active()
        print("\nLabels found on screen:")
        print_screen_labels(screen)

        hardware_id_label = find_label_with_text(screen, "Hardware ID:")
        self.assertIsNotNone(
            hardware_id_label,
            "Could not find 'Hardware ID:' label on screen"
        )

        hardware_id_text = hardware_id_label.get_text()
        print(f"\nHardware ID label text: {hardware_id_text}")

        expected_text = f"Hardware ID: {self.hardware_id}"
        self.assertEqual(
            hardware_id_text,
            expected_text,
            f"Hardware ID mismatch. Expected '{expected_text}', got '{hardware_id_text}'"
        )

        self.assertTrue(
            wait_for_text(self.hardware_id, timeout=5),
            f"Hardware ID '{self.hardware_id}' not found on screen"
        )

        print("\n=== About app test completed successfully ===")

    def test_about_usage_and_partition_sizes(self):
        self.assertTrue(AppManager.start_app("com.micropythonos.about"))
        self.assertTrue(wait_for_text("Hardware ID:", timeout=10))
        about, screen, _, _ = mpos.ui.screen_stack[-1]
        self.assertEqual(about._format_size(0), "0 B")
        self.assertEqual(about._format_size(1024), "1 KiB")
        self.assertEqual(about._format_size(1048576), "1 MiB")
        self.assertEqual(about._format_size(1073741824), "1 GiB")
        self.assertIsNotNone(find_label_with_text(screen, "free"))
        about._add_partitions(screen, (0, 16, 65536, 1048576, "test_a", False),
                              (0, 17, 1114112, 3145728, "test_b", False))
        self.assertIsNotNone(find_label_with_text(screen, "Running partition: test_a"))
        self.assertIsNotNone(find_label_with_text(screen, "Next update: test_b"))
        self.assertIsNotNone(find_label_with_text(screen, "3 MiB"))
        screen.update_layout()
        first = find_label_with_text(screen, "test_a")
        second = find_label_with_text(screen, "test_b")
        self.assertTrue(abs(second.get_width() - 3 * first.get_width()) <= 4)
        about._add_partitions(screen, (0, 0, 65536, 1048576, "factory", True), None)
        self.assertIsNotNone(find_label_with_text(screen, "Next update: unavailable"))

    def test_about_app_shows_os_version(self):
        """
        Test that About app displays the OS version.
        """
        print("\n=== Starting About app OS version test ===")

        result = AppManager.start_app("com.micropythonos.about")
        self.assertTrue(result, "Failed to start About app")

        self.assertTrue(
            wait_for_text("Release version:", timeout=15),
            "About app did not load within timeout",
        )

        os_version = BuildInfo.version.release
        self.assertTrue(
            wait_for_text(os_version, timeout=10),
            f"OS version '{os_version}' not found on screen"
        )

        print(f"Found OS version: {os_version}")
        print("=== OS version test completed successfully ===")
