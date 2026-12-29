"""
Graphical tests for adding a network in the Wi-Fi settings app: the Scan QR
and Add manually buttons below the list of networks.

Usage:
"""

import unittest

import lvgl as lv
import mpos.ui
from mpos import (
    AppManager,
    CameraActivity,
    CameraManager,
    WifiService,
    click_button,
    find_button_with_text,
    get_widget_coords,
    verify_text_present,
    wait_for_render,
    wait_for_widget,
)
from mpos.ui.view import screen_stack

WIFI_QR = "WIFI:T:WPA;S:Office 5G;P:correct horse;H:true;;"


class TestGraphicalWifiSettingsScanQR(unittest.TestCase):

    def setUp(self):
        self.original_cameras = CameraManager._cameras
        self.original_save_network = WifiService.save_network
        self.saved = []
        WifiService.save_network = lambda ssid, password, hidden=False: self.saved.append(
            (ssid, password, hidden)
        )
        self.depth = len(screen_stack)

    def tearDown(self):
        CameraManager._cameras = self.original_cameras
        WifiService.save_network = self.original_save_network
        while len(screen_stack) > max(self.depth, 1):
            if not mpos.ui.back_screen():
                break
            wait_for_render(10)

    def _open(self, camera=True):
        CameraManager._cameras = (self.original_cameras or [object()]) if camera else []
        self.assertTrue(AppManager.start_app("com.micropythonos.settings.wifi"))
        activity = screen_stack[-1][0]
        self.assertEqual(type(activity).__name__, "WiFiSettings")
        self.assertTrue(
            wait_for_widget(
                lambda: not activity.busy_scanning
                and not activity.scan_button.has_state(lv.STATE.DISABLED),
                timeout=10,
            ),
            "Initial scan did not finish",
        )
        wait_for_render(10)
        return activity

    def _scan(self, activity, data):
        started = []
        activity.startActivityForResult = lambda intent, callback: started.append((intent, callback))
        self.assertTrue(click_button("Scan QR"), "Could not find Scan QR button")
        del activity.startActivityForResult
        self.assertEqual(len(started), 1)
        intent, callback = started[0]
        self.assertIs(intent.activity_class, CameraActivity)
        self.assertTrue(intent.extras.get("scanqr_intent"))
        callback({"result_code": True, "data": data})
        wait_for_render(20)

    def _assert_buttons_apart(self, texts):
        width = lv.screen_active().get_width()
        boxes = []
        for text in texts:
            button = find_button_with_text(lv.screen_active(), text)
            self.assertIsNotNone(button, "No %s button" % text)
            box = get_widget_coords(button)
            self.assertTrue(box["x1"] >= 0 and box["x2"] < width, "%s is cut off" % text)
            for other, seen in boxes:
                apart = (
                    box["x1"] > seen["x2"]
                    or seen["x1"] > box["x2"]
                    or box["y1"] > seen["y2"]
                    or seen["y1"] > box["y2"]
                )
                self.assertTrue(apart, "%s overlaps %s" % (text, other))
            boxes.append((text, box))

    def test_buttons_below_the_list(self):
        activity = self._open()
        self._assert_buttons_apart(("Scan QR", "Add manually", "Rescan"))
        activity.scan_button_label.set_text("Connecting...")
        wait_for_render(5)
        self._assert_buttons_apart(("Scan QR", "Add manually", "Connecting..."))

    def test_no_scan_qr_without_a_camera(self):
        self._open(camera=False)
        self.assertIsNone(find_button_with_text(lv.screen_active(), "Scan QR"))
        self._assert_buttons_apart(("Add manually", "Rescan"))

    def test_scanned_network_is_filled_in_and_connects(self):
        activity = self._open()
        connected = []
        activity.start_attempt_connecting = lambda ssid, password: connected.append((ssid, password))

        self._scan(activity, WIFI_QR)

        edit = screen_stack[-1][0]
        self.assertEqual(type(edit).__name__, "EditNetwork")
        self.assertTrue(verify_text_present(lv.screen_active(), "Office 5G"))
        self.assertEqual(edit.password_ta.get_text(), "correct horse")
        self.assertTrue(edit.hidden_cb.has_state(lv.STATE.CHECKED))
        self.assertEqual(self.saved, [])

        self.assertTrue(click_button("Connect"), "Could not find Connect button")
        wait_for_render(20)
        self.assertEqual(self.saved, [("Office 5G", "correct horse", True)])
        self.assertEqual(connected, [("Office 5G", "correct horse")])

    @unittest.skipIf(not CameraManager.has_camera(), "Opens the camera screen")
    def test_network_page_opens_when_the_camera_closes(self):
        self._open()
        self.assertTrue(click_button("Scan QR"), "Could not find Scan QR button")
        wait_for_render(20)
        camera = screen_stack[-1][0]
        self.assertIs(type(camera), CameraActivity)
        camera.setResult(True, WIFI_QR)
        camera.finish()
        self.assertTrue(
            wait_for_widget(
                lambda: verify_text_present(lv.screen_active(), "Office 5G"), timeout=5
            ),
            "The network page is not on the screen",
        )
        wait_for_render(60)
        self.assertEqual(type(screen_stack[-1][0]).__name__, "EditNetwork")
        self.assertEqual(screen_stack[-1][1], lv.screen_active())
        self.assertTrue(click_button("Close"), "Could not find Close button")
        wait_for_render(60)
        self.assertEqual(type(screen_stack[-1][0]).__name__, "WiFiSettings")
        self.assertEqual(self.saved, [])

    def test_scanned_open_network_has_no_password(self):
        activity = self._open()
        self._scan(activity, "WIFI:T:nopass;S:Cafe;;")
        edit = screen_stack[-1][0]
        self.assertEqual(type(edit).__name__, "EditNetwork")
        self.assertTrue(verify_text_present(lv.screen_active(), "Cafe"))
        self.assertEqual(edit.password_ta.get_text(), "")
        self.assertFalse(edit.hidden_cb.has_state(lv.STATE.CHECKED))

    def test_other_qr_code_says_so(self):
        activity = self._open()
        self._scan(activity, "https://micropythonos.com")
        self.assertIs(screen_stack[-1][0], activity)
        self.assertTrue(
            wait_for_widget(
                lambda: not activity.error_label.has_flag(lv.obj.FLAG.HIDDEN), timeout=5
            ),
            "No message for a QR code without a network",
        )
        self.assertIn("Wi-Fi QR code", activity.error_label.get_text())

    def test_add_manually_page_has_no_scan_qr(self):
        self._open()
        self.assertTrue(click_button("Add manually"), "Could not find Add manually button")
        wait_for_render(20)
        self.assertEqual(type(screen_stack[-1][0]).__name__, "EditNetwork")
        self.assertIsNone(find_button_with_text(lv.screen_active(), "Scan QR"))
        self.assertIsNone(find_button_with_text(lv.screen_active(), "Forget"))
        self._assert_buttons_apart(("Close", "Connect"))


if __name__ == "__main__":
    pass
