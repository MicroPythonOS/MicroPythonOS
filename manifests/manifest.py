# Freeze at -O3. The code is written for it (AGENTS.md: a debug call inside
# `if __debug__:` is expected to disappear from a release build), and it is
# what keeps the classic esp32 image inside its 3.5 MB app slot: without it
# every one of the tree's 751 `if __debug__:` blocks and every docstring sits
# in flash. It only drops __debug__ code, docstrings and asserts.
OPT = 3
import os

freeze('../internal_filesystem/', 'main.py', OPT) # Hardware initialization
# Test-only and desktop-only Python libraries are not frozen into ESP32
# firmware: the image shares a fixed app slot, and the test runner stages the
# unittest/mocks it needs on flash for device runs.
if os.getenv("MPOS_LEAN_FROZEN"):
    _lib = '../internal_filesystem/lib'
    _skip = {
        "drivers/indev/sdl_keyboard.py",
        "mpos/board/linux.py",
        "mpos/coverage.py",
        "mpos/testing/mocks.py",
        "unittest/__init__.py",
    }
    _files = []
    for _root, _dirs, _names in os.walk(_lib, followlinks=True):
        for _name in _names:
            if not _name.endswith((".py", ".mpy")):
                continue
            _rel = os.path.relpath(os.path.join(_root, _name), _lib).replace(os.sep, "/")
            if _rel not in _skip:
                _files.append(_rel)
    _files.sort()
    freeze(_lib, _files, OPT) # Additional libraries
else:
    freeze('../internal_filesystem/lib', '', OPT) # Additional libraries
freeze('../freezeFS/', 'freezefs_mount_builtin.py', OPT) # Built-in apps
# USB host builds (MPOS_NO_USBDEV=1, see scripts/build_mpos.sh
# --usb) compile out the TinyUSB *device* stack, so its pure-Python
# framework would be dead flash. Nothing in the tree imports it.
if not os.getenv("MPOS_NO_USBDEV"):
    package("usb", base_path="../lvgl_micropython/lib/micropython/lib/micropython-lib/micropython/usb/usb-device", opt=OPT)
    package("usb", base_path="../lvgl_micropython/lib/micropython/lib/micropython-lib/micropython/usb/usb-device-midi", opt=OPT)
