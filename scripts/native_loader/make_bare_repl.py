#!/usr/bin/env python3
"""Temporarily make the ESP32 port skip main.py and drop to the friendly REPL.

Used only to build a test image: MPOS's aiorepl/LVGL teardown crashes on soft
reset, while the bare friendly REPL performs the real soft-reset path that
calls esp_native_code_free_all().
"""
import sys

path = sys.argv[1]
src = open(path).read()
old = '''    if (pyexec_mode_kind == PYEXEC_MODE_FRIENDLY_REPL && ret != 0) {
        int ret = pyexec_file_if_exists("main.py");
        if (ret & PYEXEC_FORCED_EXIT) {
            goto soft_reset_exit;
        }
    }
'''
if "#if 0 // PSRAM_EXEC_BARE_TEST" in src:
    print("already bare")
    sys.exit(0)
assert old in src, "main.py block not found"
src = src.replace(old, "#if 0 // PSRAM_EXEC_BARE_TEST\n" + old + "#endif\n", 1)
open(path, "w").write(src)
print("bare test patch applied")