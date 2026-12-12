#!/usr/bin/env python3
"""Functional checks for the PSRAM native-code loader (QEMU or serial).

Boot modes:
  mpos  normal MicroPythonOS image; reset with machine.reset() (hard).
  bare  test image whose main.py is skipped; reset with Ctrl-D (soft), which
        runs esp_native_code_free_all() in the ESP32 port.
"""
import argparse
import os
import queue
import re
import serial
import signal
import subprocess
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WORK = os.environ.get(
    "MPOS_NATIVE_LOADER_TMP", os.path.join(ROOT, "tmp", "native_loader"))
QEMU = os.environ.get(
    "QEMU",
    os.path.join(os.path.dirname(ROOT), "qemu_a159x36", "build",
                 "qemu-system-xtensa"),
)
DEFAULT_IMAGE = os.path.join(WORK, "qemu_image_test.bin")
os.makedirs(WORK, exist_ok=True)

MODULES = [
    # name, code bytes, pages, bench_hot(200000), bench_spread(200000)
    ("bench_duke", 545728, 9, 3266899423, 985210620),
    ("bench_double", 1091216, 17, 3266899423, 341344194),
    ("bench_triple", 1636704, 25, 3266899423, 4133778564),
]


class QemuTarget:
    def __init__(self, image):
        self.image = image
        self.proc = None
        self.ser = None
        self.log = open(os.path.join(WORK, "qemu_loader_test.log"), "wb")
        self.lines = queue.Queue()

    def start(self):
        cmd = [
            QEMU, "-machine", "esp32s3", "-m", "8M",
            "-drive", "file=%s,if=mtd,format=raw" % self.image,
            "-nic", "user,model=esp32_wifi",
            "-display", "none", "-parallel", "none", "-monitor", "none",
            "-serial", "pty",
        ]
        self.proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True
        )

        def reader():
            for line in self.proc.stdout:
                self.log.write(line)
                self.log.flush()
                self.lines.put(line)

        threading.Thread(target=reader, daemon=True).start()
        pty = None
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                line = self.lines.get(timeout=0.5)
            except queue.Empty:
                continue
            m = re.search(rb"char device redirected to (/dev/\S+)", line)
            if m:
                pty = m.group(1).decode()
                break
        if not pty:
            raise RuntimeError("QEMU did not expose a serial pty")
        self.ser = serial.Serial(pty, 115200, timeout=0.1)

    def close(self):
        if self.ser:
            self.ser.close()
        if self.proc:
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        self.log.close()


class SerialTarget:
    def __init__(self, port):
        self.ser = serial.Serial(port, 115200, timeout=0.1)

    def start(self):
        pass

    def close(self):
        self.ser.close()


def read_until(ser, token, timeout):
    if isinstance(token, str):
        token = token.encode()
    buf = b""
    deadline = time.time() + timeout
    while time.time() < deadline:
        chunk = ser.read(16384)
        if chunk:
            buf += chunk
            if token in buf:
                return buf
        else:
            time.sleep(0.02)
    return buf


def wait_boot(ser, boot_mode, timeout=90, allow_existing=True):
    # The device may already be at a prompt (hardware staging leaves it
    # booted); only wait for a boot banner if it is not.  After a reset or
    # deep sleep the caller must pass allow_existing=False, otherwise the
    # pre-reset prompt can be mistaken for the new boot.
    if allow_existing:
        ser.write(b"\r\n")
        out = read_until(ser, b">>> ", 2)
        if b">>> " in out:
            return out
    else:
        out = b""
    token = b"Starting asyncio REPL" if boot_mode == "mpos" else b">>> "
    out2 = read_until(ser, token, timeout)
    if token not in out2:
        raise RuntimeError("boot timeout (%s): %r" % (boot_mode, (out + out2)[-2000:]))
    if boot_mode == "mpos":
        time.sleep(0.5)
        ser.write(b"\r\n")
        out3 = read_until(ser, b">>> ", 10)
        if b">>> " not in out3:
            raise RuntimeError("no REPL prompt after boot: " + repr((out + out2 + out3)[-2000:]))
        return out + out2 + out3
    return out + out2


def write_line(ser, text, chunk_size=24, chunk_delay=0.02):
    # The MaTouch's UART REPL shares stdin with the OS's asyncio REPL. While
    # the OS is busy (a native module import, LVGL frames) its input can
    # overflow and the line arrives truncated: a 151-byte flash-write command
    # was seen cut after ~100 bytes.  Small chunks leave the reader time to
    # drain the UART between them; the line is short enough that the extra
    # 0.1-0.2 s does not matter.
    data = text.encode()
    for start in range(0, len(data), chunk_size):
        ser.write(data[start:start + chunk_size])
        time.sleep(chunk_delay)
    ser.write(b"\r\n")


def command(ser, text, timeout=30):
    out = b""
    for attempt in (0, 1):
        if attempt:
            # Clear whatever partial line is sitting in the REPL and get a
            # fresh prompt before resending.
            ser.write(b"\x03\r\n")
            read_until(ser, b">>> ", 3)
        write_line(ser, text)
        out += read_until(ser, b">>> ", timeout)
        if b">>> " in out:
            return out
    raise RuntimeError("command timeout: %r\n%s" % (text, out[-4000:].decode(errors="replace")))


def command_exec(ser, code, timeout=30):
    """Run a multi-line snippet through the REPL's Ctrl-E paste mode."""
    ser.write(b"\x05")
    banner = read_until(ser, b"===", 2)
    ser.write(code.encode() + b"\x04")
    out = read_until(ser, b">>> ", timeout)
    if b">>> " not in out:
        raise RuntimeError("paste command timeout:\n%s" % (banner + out)[-4000:].decode(errors="replace"))
    return banner + out


def reset_target(ser, boot_mode, reset_mode):
    if reset_mode == "soft":
        if boot_mode != "bare":
            raise RuntimeError("soft reset is only safe on the bare test image")
        ser.write(b"\x04")
        out = read_until(ser, b">>> ", 15)
        if b"MPY: soft reboot" not in out or b">>> " not in out:
            raise RuntimeError("soft reset failed: " + repr(out[-2000:]))
        return out
    ser.write(b"import machine; machine.reset()\r\n")
    return wait_boot(ser, boot_mode, allow_existing=False)


def check_small(ser):
    out = command(ser, "import bench_small; print('SMALL_OK')", timeout=30)
    if b"SMALL_OK" not in out:
        raise RuntimeError("small module failed: " + out[-4000:].decode(errors="replace"))
    if not re.search(rb"native code: \d+ bytes in internal exec", out):
        raise RuntimeError("small module did not use internal exec: " + out[-4000:].decode(errors="replace"))
    print("ok bench_small (internal)")


def check_module(ser, name, code_bytes, pages, hot, spread, require_pages):
    out = command(
        ser,
        "import %s; print('HOT', %s.bench_hot(200000)); "
        "print('SPREAD', %s.bench_spread(200000))" % (name, name, name),
        timeout=60,
    )
    text = out.decode(errors="replace")
    if ("HOT %d" % hot) not in text or ("SPREAD %d" % spread) not in text:
        raise RuntimeError("%s wrong result:\n%s" % (name, text[-4000:]))
    if require_pages:
        m = re.search(
            r"native code: %d bytes in PSRAM at \S+ \(%d pages, (\d+) runs\)"
            % (code_bytes, pages),
            text,
        )
        if not m:
            raise RuntimeError("%s missing page-list mapping log:\n%s" % (name, text[-4000:]))
        if int(m.group(1)) < 1:
            raise RuntimeError("%s invalid run count" % name)
    print("ok", name, "pages", pages)


def check_flash_write(ser):
    # Separate short lines instead of one 151-byte command: the MaTouch's
    # shared UART REPL can truncate a long line while the OS is busy, and a
    # truncated line runs as a syntax error instead of the check (see the
    # write_line() comment).
    command(ser, "import esp32", timeout=30)
    command(ser, "p=esp32.Partition(esp32.Partition.RUNNING).get_next_update()", timeout=30)
    command(ser, "b=bytearray(4096)", timeout=30)
    command(ser, "p.readblocks(0,b)", timeout=30)
    out = command(ser, "p.writeblocks(0,b); print('FLASH_OK')", timeout=30)
    if b"FLASH_OK" not in out:
        raise RuntimeError("flash write failed: " + out[-4000:].decode(errors="replace"))
    out = command(ser, "print('AFTER_FLASH', bench_duke.bench_hot(200000))", timeout=30)
    if b"AFTER_FLASH 3266899423" not in out:
        raise RuntimeError("code did not survive flash write: " + out[-4000:].decode(errors="replace"))
    print("ok flash write")


def check_deep_sleep(ser, boot_mode):
    ser.write(b"import machine; machine.deepsleep(1000)\r\n")
    out = wait_boot(ser, boot_mode, timeout=90, allow_existing=False)
    out = command(ser, "import bench_duke; print('AFTER_SLEEP', bench_duke.bench_hot(200000))", timeout=60)
    if b"AFTER_SLEEP 3266899423" not in out:
        raise RuntimeError("code did not survive deep sleep: " + out[-4000:].decode(errors="replace"))
    print("ok deep sleep")


def check_fragmented(ser, require_pages):
    out = command(ser, "exec(open('/device_fragment_test.py').read())", timeout=120)
    if b"FRAG_OK 3266899423" not in out or b"FRAG_CLEAN" not in out:
        raise RuntimeError("fragmented PSRAM load failed: " + out[-4000:].decode(errors="replace"))
    if require_pages:
        m = re.search(rb"native code: 545728 bytes in PSRAM at \S+ \(9 pages, (\d+) runs\)", out)
        if not m or int(m.group(1)) < 2:
            raise RuntimeError("fragmented load did not use multiple physical runs: " + out[-4000:].decode(errors="replace"))
    print("ok fragmented PSRAM")


def check_fallback(ser, boot_mode, reset_mode, require_pages):
    # Exhaust PSRAM so the large module's PSRAM attempt fails.  The internal
    # attempt must then fail too and m_malloc_fail() must raise MemoryError,
    # not crash or silently return a bad pointer.
    out = command(ser, "exec(open('/device_fallback_test.py').read())", timeout=120)
    if b"EXPECTED_MEMORY_ERROR" not in out or b"FREED" not in out:
        raise RuntimeError("large-module fallback did not raise MemoryError: " + out[-4000:].decode(errors="replace"))
    # A failed attempt must have released every page it allocated.
    reset_target(ser, boot_mode, reset_mode)
    check_module(ser, "bench_duke", 545728, 9, 3266899423, 985210620, require_pages)
    print("ok fallback and cleanup")


def check_doom(ser):
    out = command(ser, "exec(open('/device_doom_test.py').read())", timeout=180)
    if b"DOOM_OK" not in out or b"False" not in out:
        raise RuntimeError("Doom natmod failed: " + out[-4000:].decode(errors="replace"))
    print("ok Doom natmod")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--transport", choices=("qemu", "serial"), default="qemu")
    parser.add_argument("--image", default=DEFAULT_IMAGE)
    parser.add_argument("--port", default="/dev/ttyUSB1")
    parser.add_argument("--boot", choices=("mpos", "bare"), default="mpos")
    parser.add_argument("--reset", choices=("soft", "hard"), default=None)
    parser.add_argument("--cycles", type=int, default=3)
    parser.add_argument("--only", default=None,
                        help="comma-separated subset of bench_duke,bench_double,bench_triple")
    parser.add_argument("--doom-only", action="store_true")
    parser.add_argument("--reset-first", action="store_true",
                        help="reset once after connecting, before the first check")
    parser.add_argument("--no-require-pages", action="store_true")
    parser.add_argument("--fragment", action="store_true")
    parser.add_argument("--fallback", action="store_true")
    parser.add_argument("--skip-small", action="store_true")
    parser.add_argument("--skip-flash", action="store_true")
    parser.add_argument("--skip-doom", action="store_true")
    parser.add_argument("--skip-deep-sleep", action="store_true")
    args = parser.parse_args()
    require_pages = not args.no_require_pages
    reset_mode = args.reset or ("soft" if args.boot == "bare" else "hard")
    if reset_mode == "soft" and args.boot != "bare":
        parser.error("--reset soft requires --boot bare")

    modules = MODULES
    if args.only:
        wanted = set(args.only.split(","))
        modules = [m for m in MODULES if m[0] in wanted]

    target = QemuTarget(args.image) if args.transport == "qemu" else SerialTarget(args.port)
    try:
        target.start()
        ser = target.ser
        wait_boot(ser, args.boot)
        if args.reset_first:
            reset_target(ser, args.boot, reset_mode)
        if args.doom_only:
            check_doom(ser)
            print("PASS")
            return 0
        if not args.skip_small:
            check_small(ser)
        first = True
        for cycle in range(args.cycles):
            for name, code_bytes, pages, hot, spread in modules:
                if not first:
                    reset_target(ser, args.boot, reset_mode)
                first = False
                check_module(ser, name, code_bytes, pages, hot, spread, require_pages)
        if not args.skip_flash:
            reset_target(ser, args.boot, reset_mode)
            command(ser, "import bench_duke", timeout=60)
            check_flash_write(ser)
        if args.fragment:
            reset_target(ser, args.boot, reset_mode)
            check_fragmented(ser, require_pages)
        if args.fallback:
            reset_target(ser, args.boot, reset_mode)
            check_fallback(ser, args.boot, reset_mode, require_pages)
        if not args.skip_deep_sleep:
            reset_target(ser, args.boot, reset_mode)
            check_deep_sleep(ser, args.boot)
        if not args.skip_doom:
            reset_target(ser, args.boot, reset_mode)
            check_doom(ser)
        print("PASS")
        return 0
    finally:
        target.close()


if __name__ == "__main__":
    sys.exit(main())