#!/usr/bin/env python3
"""QEMU regression test for the two Xtensa mpy_ld GOT fixes.

Expects ldsection(.mpy|_old.mpy) and ldaddend(.mpy|_old.mpy) in the image.
"""
import os
import re
import serial
import signal
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WORK = os.environ.get(
    "MPOS_NATIVE_LOADER_TMP", os.path.join(ROOT, "tmp", "native_loader"))
QEMU = os.environ.get(
    "QEMU",
    os.path.join(os.path.dirname(ROOT), "qemu_a159x36", "build",
                 "qemu-system-xtensa"),
)
image = os.path.abspath(os.environ.get(
    "QEMU_IMAGE", os.path.join(WORK, "qemu_image_test.bin")))
cmd = [
    QEMU,
    "-machine", "esp32s3", "-m", "8M",
    "-drive", "file=%s,if=mtd,format=raw" % image,
    "-nic", "user,model=esp32_wifi",
    "-display", "none", "-parallel", "none", "-monitor", "none",
    "-serial", "pty",
]
p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
failures = []
try:
    pty = None
    deadline = time.time() + 20
    while time.time() < deadline:
        line = p.stdout.readline()
        if not line:
            break
        m = re.search(rb"char device redirected to (/dev/\S+)", line)
        if m:
            pty = m.group(1).decode()
            break
    if not pty:
        raise SystemExit("NO PTY")
    ser = serial.Serial(pty, 115200, timeout=0.2)

    def rd(t):
        end = time.time() + t
        buf = b""
        while time.time() < end:
            chunk = ser.read(16384)
            if chunk:
                buf += chunk
            else:
                time.sleep(0.02)
        return buf

    def send(text, wait=2):
        ser.write(text.encode())
        out = rd(wait)
        print(out.decode(errors="replace")[-3000:])
        return out

    def expect(label, text, needle):
        if needle not in text:
            failures.append("%s: missing %r" % (label, needle))

    rd(12)
    send("\r\n", 1)
    out = send('import ldsection; print("SECTION_FIXED", ldsection.get_a(), ldsection.get_b())\r\n', 3)
    expect("section fixed", out, b"SECTION_FIXED A B")
    out = send('import ldsection_old; print("SECTION_OLD", ldsection_old.get_a(), ldsection_old.get_b())\r\n', 3)
    expect("section old", out, b"SECTION_OLD A A")
    out = send('import ldaddend; print("ADDEND_FIXED", ldaddend.get_ctype1(97))\r\n', 3)
    expect("addend fixed", out, b"ADDEND_FIXED 42")
    out = send('import ldaddend_old; print("ADDEND_OLD", ldaddend_old.get_ctype1(97))\r\n', 3)
    expect("addend old", out, b"ADDEND_OLD 0")
finally:
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except Exception:
        pass

if failures:
    print("FAIL")
    for failure in failures:
        print(" ", failure)
    sys.exit(1)
print("PASS linker regressions")
sys.exit(0)