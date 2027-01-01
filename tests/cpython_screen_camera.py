#!/usr/bin/env python3
"""CPython tests for scripts/mpos_screen_camera.py — no camera or device needed.

Builds a synthetic framebuffer, simulates a webcam view with a known
scale/rotation/blur/JPEG compression, and checks that the alignment and the
quality metrics behave as expected. Skipped when numpy/opencv are missing.

Usage:
    python3 tests/cpython_screen_camera.py
"""

import base64
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

try:
    import cv2
    import numpy as np
except ImportError:  # pragma: no cover - depends on the host
    cv2 = None
    np = None

from scripts import mpos_screen_camera as cam  # noqa: E402


HAVE_IMAGE_LIBS = cv2 is not None and np is not None


def make_reference(width=320, height=240, seed=1234):
    """A framebuffer-like launcher: coloured icon tiles with small labels."""
    rng = np.random.default_rng(seed)
    image = np.full((height, width, 3), 238, np.uint8)
    for row in range(4):
        for col in range(5):
            x = 14 + col * 60
            y = 12 + row * 55
            color = [int(value) for value in rng.integers(20, 210, 3)]
            cv2.rectangle(image, (x, y), (x + 42, y + 34), color, -1)
            cv2.rectangle(image, (x, y), (x + 42, y + 34), (30, 30, 30), 1)
            cv2.putText(image, "I%d%d" % (row, col), (x + 2, y + 47),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.33, (20, 20, 20), 1, cv2.LINE_AA)
    return image


def simulate_camera(reference, scale=1.6, angle_deg=4.0, sigma=1.0, jpeg_quality=85,
                    canvas=(1920, 1080)):
    height, width = reference.shape[:2]
    matrix = cv2.getRotationMatrix2D((width / 2.0, height / 2.0), angle_deg, scale)
    matrix[0, 2] += (canvas[0] - width * scale) / 2.0
    matrix[1, 2] += (canvas[1] - height * scale) / 2.0
    frame = cv2.warpAffine(reference, matrix, canvas, flags=cv2.INTER_LINEAR,
                           borderValue=(24, 24, 24))
    if sigma > 0:
        frame = cv2.GaussianBlur(frame, (0, 0), sigma)
    ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, jpeg_quality])
    if ok:
        frame = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    return frame


@unittest.skipUnless(HAVE_IMAGE_LIBS, "numpy/opencv-python-headless not installed")
class TestScreenCamera(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.reference = make_reference()

    def test_align_recovers_simulated_view(self):
        frame = simulate_camera(self.reference, scale=1.6, angle_deg=4.0, sigma=1.0)
        result = cam.align(self.reference, frame)
        self.assertIsNotNone(result, "SIFT alignment failed on a synthetic view")
        self.assertGreaterEqual(result.inliers, 20)
        self.assertAlmostEqual(result.scale, 1.6, delta=0.25)
        self.assertLess(min(abs(result.rotation_deg - 4.0), abs(result.rotation_deg + 4.0)), 3.0)
        measured = cam.metrics(self.reference, result.aligned, result.quad)
        self.assertGreater(measured["ncc_gray"], 0.85)
        self.assertGreater(measured["ncc_gradient"], 0.60)
        self.assertGreater(measured["cell_ncc_min"], 0.50)
        self.assertAlmostEqual(measured["eff_px_per_screen_px"], 1.6, delta=0.25)

    def test_metrics_identical_image(self):
        measured = cam.metrics(self.reference, self.reference, None)
        self.assertEqual(measured["ncc_gray"], 1.0)
        self.assertEqual(measured["ncc_gradient"], 1.0)
        self.assertEqual(measured["cell_ncc_min"], 1.0)

    def test_flat_cells_are_ignored(self):
        reference = np.full((240, 320, 3), 200, np.uint8)
        cv2.rectangle(reference, (8, 8), (150, 230), (30, 60, 200), -1)
        cv2.putText(reference, "ABC", (20, 130), cv2.FONT_HERSHEY_SIMPLEX, 1.2,
                    (255, 255, 255), 2)
        aligned = reference.copy()
        noise = np.random.default_rng(1).normal(0, 6, (240, 160, 3))
        aligned[:, 160:] = np.clip(aligned[:, 160:] + noise, 0, 255).astype(np.uint8)
        measured = cam.metrics(reference, aligned, None)
        self.assertIn("cell_ncc_min", measured)
        self.assertGreater(measured["cell_ncc_min"], 0.5)

    def test_metrics_without_structure_skip_cells(self):
        flat = np.full((240, 320, 3), 128, np.uint8)
        measured = cam.metrics(flat, flat, None)
        self.assertNotIn("cell_ncc_min", measured)
        _, failures = cam.check_thresholds(measured)
        self.assertNotIn("cell_ncc_min", failures)

    def test_sharpness_drops_with_blur(self):
        values = []
        for sigma in (0.0, 1.0, 2.5, 4.0):
            blurred = cv2.GaussianBlur(self.reference, (0, 0), sigma) if sigma else self.reference
            measured = cam.metrics(self.reference, blurred, None)
            values.append(measured["laplacian_var"])
        self.assertGreater(values[0], values[1])
        self.assertGreater(values[1], values[2])
        self.assertGreater(values[2], values[3])

    def test_align_rejects_featureless_frame(self):
        blank = np.full((1080, 1920, 3), 128, np.uint8)
        self.assertIsNone(cam.align(self.reference, blank))

    def test_focus_sweep_picks_sharpest(self):
        focus_frames = {
            0: cv2.GaussianBlur(self.reference, (0, 0), 4.0),
            10: cv2.GaussianBlur(self.reference, (0, 0), 2.0),
            20: cv2.GaussianBlur(self.reference, (0, 0), 0.5),
        }
        state = {"focus": None}

        def apply_fn(config):
            state["focus"] = config.focus

        def capture_fn():
            return focus_frames[state["focus"]]

        best, rows = cam.focus_sweep(
            config=cam.CameraConfig(), reference_bgr=self.reference,
            values=[0, 10, 20], repeats=1, settle=0.0,
            capture_fn=capture_fn, apply_fn=apply_fn,
        )
        self.assertEqual(best, 20, "focus sweep should pick the sharpest frame")
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["focus"], 0)

    def test_thresholds(self):
        measured = {"inliers": 100, "ncc_gray": 0.9, "ncc_gradient": 0.8,
                    "cell_ncc_min": 0.85, "eff_px_per_screen_px": 1.2}
        ok, failures = cam.check_thresholds(measured)
        self.assertTrue(ok)
        self.assertEqual(failures, {})
        bad = dict(measured, inliers=5)
        ok, failures = cam.check_thresholds(bad)
        self.assertFalse(ok)
        self.assertIn("inliers", failures)

    def test_config_roundtrip(self):
        config = cam.CameraConfig(device="/dev/video9", focus=45, auto_focus=False,
                                  exposure=389, auto_exposure=False, wb_temperature=4300,
                                  gain=49, zoom=150, out_dir="tmp/camtests")
        restored = cam.CameraConfig.from_dict(config.to_dict())
        self.assertEqual(restored, config)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "camera.json")
            cam.save_config(path, config)
            self.assertEqual(cam.load_config(path), config)
            with open(path) as handle:
                self.assertEqual(json.load(handle)["focus"], 45)

    def test_save_artifacts(self):
        frame = simulate_camera(self.reference)
        result = cam.align(self.reference, frame)
        self.assertIsNotNone(result)
        measured = cam.metrics(self.reference, result.aligned, result.quad)
        measured["ok"] = True
        with tempfile.TemporaryDirectory() as tmp:
            paths = cam.save_artifacts(tmp, "unit", self.reference, frame, result.aligned, measured)
            for path in paths.values():
                self.assertTrue(os.path.isfile(path), path)
            jsonl = os.path.join(tmp, "metrics.jsonl")
            self.assertTrue(os.path.isfile(jsonl))
            with open(jsonl) as handle:
                self.assertEqual(json.loads(handle.readline())["label"], "unit")

    def test_list_devices_shape(self):
        devices = cam.list_devices()
        self.assertIsInstance(devices, list)
        for entry in devices:
            self.assertIn("device", entry)
            self.assertIn("name", entry)

    def _two_screen_frame(self, left_ref, right_ref=None, half=(960, 1080)):
        right_ref = self.reference if right_ref is None else right_ref
        left = simulate_camera(left_ref, scale=1.6, angle_deg=3.0, sigma=1.0, canvas=half)
        right = simulate_camera(right_ref, scale=1.6, angle_deg=-3.0, sigma=1.0, canvas=half)
        return np.hstack([left, right])

    def test_region_aligns_each_screen_in_a_two_screen_frame(self):
        frame = self._two_screen_frame(self.reference)
        left = cam.align(self.reference, frame, region=[0, 0, 960, 1080])
        right = cam.align(self.reference, frame, region=[960, 0, 960, 1080])
        self.assertIsNotNone(left)
        self.assertIsNotNone(right)
        left_center = left.quad.mean(axis=0)
        right_center = right.quad.mean(axis=0)
        self.assertLess(left_center[0], 960.0)
        self.assertGreater(right_center[0], 960.0)
        self.assertGreaterEqual(left.inliers, 20)
        self.assertGreaterEqual(right.inliers, 20)

    def test_region_rejects_out_of_bounds(self):
        frame = np.zeros((100, 200, 3), np.uint8)
        with self.assertRaises(cam.CameraError):
            cam.crop_region(frame, [150, 0, 100, 100])
        with self.assertRaises(cam.CameraError):
            cam._parse_region("1,2,3")
        with self.assertRaises(cam.CameraError):
            cam._parse_region("1,2,0,4")

    def test_measure_region_scores_the_right_screen(self):
        other = make_reference(seed=99)
        frame = self._two_screen_frame(self.reference, other)
        with tempfile.TemporaryDirectory() as tmp:
            cfg = cam.CameraConfig(region=[0, 0, 960, 1080], out_dir=tmp,
                                   thresholds={"min_inliers": 20, "min_ncc_gray": 0.55,
                                               "min_ncc_gradient": 0.55, "min_eff_px_per_screen_px": 0.70})
            measured = cam.measure(config=cfg, reference=self.reference, frame=frame,
                                   label="left", out_dir=tmp)
            self.assertTrue(measured["ok"], measured.get("failures"))
            self.assertGreater(measured["ncc_gray"], 0.85)
            self.assertAlmostEqual(measured["eff_px_per_screen_px"], 1.6, delta=0.25)

    def test_rig_config_and_screen_overrides(self):
        rig = cam.RigConfig.from_dict({
            "device": "/dev/video0",
            "capture_size": "2304x1536",
            "thresholds": {"min_inliers": 60, "min_ncc_gray": 0.85},
            "screens": {
                "fri3d": {"port": "/dev/ttyACM1", "region": [0, 0, 1152, 1536],
                          "thresholds": {"min_inliers": 20}},
                "p4": {"port": "/dev/ttyACM0", "region": [1152, 0, 1152, 1536],
                       "thresholds": {"min_eff_px_per_screen_px": 0.70}},
            },
        })
        self.assertEqual(rig.camera.capture_size, "2304x1536")
        fri3d = cam.screen_config(rig, "fri3d")
        self.assertEqual(fri3d.region, [0, 0, 1152, 1536])
        self.assertEqual(fri3d.thresholds["min_inliers"], 20)
        self.assertEqual(fri3d.thresholds["min_ncc_gray"], 0.85)
        self.assertEqual(cam.screen_config(rig, "p4").region, [1152, 0, 1152, 1536])
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "rig.json")
            with open(path, "w") as handle:
                json.dump(rig.to_dict(), handle)
            self.assertEqual(cam.load_rig(path).screens, rig.screens)
        with self.assertRaises(cam.CameraError):
            cam.RigConfig.from_dict({"screens": {"x": {"bogus": 1}}})

    def test_rig_measure_two_screens_in_one_frame(self):
        other = make_reference(seed=99)
        frame = self._two_screen_frame(self.reference, other)
        rig = cam.RigConfig(
            camera=cam.CameraConfig(out_dir="unused",
                                    thresholds={"min_inliers": 20, "min_ncc_gray": 0.55,
                                                "min_ncc_gradient": 0.55, "min_cell_ncc_min": None,
                                                "min_eff_px_per_screen_px": 0.70}),
            screens={
                "left": {"region": [0, 0, 960, 1080]},
                "right": {"region": [960, 0, 960, 1080]},
            },
        )
        with tempfile.TemporaryDirectory() as tmp:
            result = cam.rig_measure(rig, frame=frame,
                                     references={"left": self.reference, "right": other},
                                     out_dir=tmp)
            self.assertTrue(result["ok"], result)
            self.assertTrue(result["screens"]["left"]["ok"])
            self.assertTrue(result["screens"]["right"]["ok"])
            for name in ("left", "right"):
                self.assertTrue(os.path.isfile(result["screens"][name]["artifacts"]["aligned"]))
            only_left = cam.rig_measure(rig, frame=frame, references={"left": self.reference},
                                        out_dir=tmp, screens=["left"])
            self.assertEqual(list(only_left["screens"]), ["left"])

    def test_rig_measure_three_screens_in_one_frame(self):
        refs = {
            "left": self.reference,
            "center": make_reference(width=240, height=240, seed=77),
            "right": make_reference(width=400, height=240, seed=99),
        }
        panels = []
        for name, angle in (("left", 3.0), ("center", -2.0), ("right", 2.0)):
            canvas = (640, 1080)
            panels.append(simulate_camera(refs[name], scale=1.2, angle_deg=angle, sigma=1.0,
                                          canvas=canvas))
        frame = np.hstack(panels)
        rig = cam.RigConfig(
            camera=cam.CameraConfig(out_dir="unused",
                                    thresholds={"min_inliers": 20, "min_ncc_gray": 0.55,
                                                "min_ncc_gradient": 0.55, "min_cell_ncc_min": None,
                                                "min_eff_px_per_screen_px": 0.70}),
            screens={
                "left": {"region": [0, 0, 640, 1080]},
                "center": {"region": [640, 0, 640, 1080]},
                "right": {"region": [1280, 0, 640, 1080]},
            },
        )
        with tempfile.TemporaryDirectory() as tmp:
            result = cam.rig_measure(rig, frame=frame, references=refs, out_dir=tmp)
            self.assertTrue(result["ok"], result)
            for name in ("left", "center", "right"):
                self.assertTrue(result["screens"][name]["ok"], result["screens"][name])
                self.assertTrue(os.path.isfile(result["screens"][name]["artifacts"]["aligned"]))

    def test_rig_measure_reports_dark_screen_per_screen(self):
        frame = self._two_screen_frame(self.reference)
        frame[:, 960:] = 20
        rig = cam.RigConfig(
            camera=cam.CameraConfig(thresholds={"min_inliers": 20, "min_ncc_gray": 0.55,
                                                "min_ncc_gradient": 0.55, "min_cell_ncc_min": None,
                                                "min_eff_px_per_screen_px": 0.70}),
            screens={
                "left": {"region": [0, 0, 960, 1080]},
                "right": {"region": [960, 0, 960, 1080]},
            },
        )
        with tempfile.TemporaryDirectory() as tmp:
            result = cam.rig_measure(rig, frame=frame, references={"left": self.reference,
                                                                  "right": self.reference},
                                     out_dir=tmp)
            self.assertFalse(result["ok"])
            self.assertTrue(result["screens"]["left"]["ok"])
            self.assertFalse(result["screens"]["right"]["ok"])
            self.assertIn("error", result["screens"]["right"])


class TestScreenAwake(unittest.TestCase):

    def test_wake_lock_code_wakes_acquires_and_releases(self):
        calls = []

        class FakeController:
            def exec(self, code, timeout=10):
                calls.append(code)
                return b""

        cam._set_screen_awake(FakeController(), True)
        cam._set_screen_awake(FakeController(), False)
        self.assertIn("PowerManager.wake()", calls[0])
        self.assertIn("acquire_wake_lock", calls[0])
        self.assertIn("release_wake_lock", calls[1])


class TestReadRemoteBytes(unittest.TestCase):

    def test_retries_corrupt_and_short_chunks(self):
        class FakeController:
            def __init__(self):
                self.outputs = [
                    b"MPOSB64QmFkIQ\n",  # corrupt padding
                    b"MPOSB64YWJj\n",     # short chunk (3 of 4 bytes)
                    b"MPOSB64YWJjZA==\n",
                    b"MPOSB64ZWZnaA==\n",
                ]
                self.calls = 0

            def exec(self, code, timeout=120):
                self.calls += 1
                return self.outputs.pop(0)

        controller = FakeController()
        self.assertEqual(cam._read_remote_bytes(controller, "/x", 8, chunk_size=4), b"abcdefgh")
        self.assertEqual(controller.calls, 4)


if __name__ == "__main__":
    unittest.main()
