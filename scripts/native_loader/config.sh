# Shared paths for the explicit native-loader test suite.  These tests are
# not part of the desktop test discovery; see README.md.
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
WORK=${MPOS_NATIVE_LOADER_TMP:-"$ROOT/tmp/native_loader"}
MPY_DIR="$ROOT/lvgl_micropython/lib/micropython"
QEMU=${QEMU:-"$(dirname "$ROOT")/qemu_a159x36/build/qemu-system-xtensa"}
XTENSA_BIN=${XTENSA_BIN:-"$HOME/.espressif/tools/xtensa-esp-elf/esp-14.2.0_20241119/xtensa-esp-elf/bin"}
MPY_VENV=${MPY_VENV:-"$ROOT/tmp/venv"}
export PATH="$MPY_VENV/bin:$XTENSA_BIN:$PATH"
mkdir -p "$WORK"