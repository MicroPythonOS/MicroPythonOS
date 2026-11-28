import sys
import unittest

from mpos.platform import engine_names, find_engine, natmod_arch, native_keys, soc

# py/persistentcode.h: MP_NATIVE_ARCH_X64 = 2, MP_NATIVE_ARCH_XTENSAWIN = 10.
NATMOD_NAMES = {
    1: "x86",
    2: "x64",
    9: "xtensa",
    10: "xtensawin",
    11: "rv32imc",
    12: "rv64imc",
}


class TestPlatformKeys(unittest.TestCase):
    def test_desktop_has_no_soc(self):
        if sys.platform == "esp32":
            self.assertIn(soc(), ("esp32", "esp32s2", "esp32s3", "esp32c3",
                                  "esp32c6", "esp32p4"))
        else:
            self.assertIsNone(soc())

    def test_natmod_arch_comes_from_the_mpy_header(self):
        mpy = getattr(sys.implementation, "_mpy", None)
        if mpy is None:
            self.assertIsNone(natmod_arch())
            return
        expected = NATMOD_NAMES.get((mpy >> 10) & 0x2F)
        self.assertEqual(natmod_arch(), expected)

    def test_desktop_is_x64(self):
        if sys.platform == "esp32":
            return
        if natmod_arch() is None:
            # MicroPython's natmod table has no aarch64 entry, so the Linux
            # arm64 runner reports None (and no Doom module is shipped there).
            raise unittest.SkipTest("this desktop has no natmod architecture")
        self.assertEqual(natmod_arch(), "x64")

    def test_native_keys_lists_both_namespaces(self):
        keys = native_keys()
        chip = soc()
        arch = natmod_arch()
        if chip is not None:
            self.assertIn(chip, keys)
        if arch is not None:
            self.assertIn(arch, keys)
        self.assertEqual(len(keys), len(set(keys)))

    def test_engine_names_follow_the_manifest_keys(self):
        # A chip's key is a flash-resident core (`<soc>.xip`), an .mpy
        # architecture's is a native module (`module_<arch>.mpy`) - the same
        # keys a package's manifest "native" map installs under.
        names = engine_names()
        chip = soc()
        arch = natmod_arch()
        if chip is not None:
            self.assertIn(chip + ".xip", names)
        if arch is not None:
            self.assertIn("module_" + arch + ".mpy", names)
        if chip is None and arch is None:
            self.assertEqual(names, [])
        self.assertEqual(len(names), len(set(names)))

    def test_find_engine_reports_a_missing_file_as_none(self):
        # An app that was not installed (or a firmware without the build) gets
        # (None, None) instead of an exception, so it can fall back or say so.
        self.assertEqual(find_engine("/nonexistent-app-directory"),
                         (None, None))


if __name__ == "__main__":
    unittest.main()
