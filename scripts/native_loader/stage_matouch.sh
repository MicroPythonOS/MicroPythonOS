#!/bin/bash
# Stage the PSRAM loader test payloads on zbox1 for the MaTouch run.
# Run this from the workstation.  It does not flash the badge.
set -euo pipefail
. "$(dirname "$0")/config.sh"
remote=${MPOS_REMOTE:-user@zbox1}
scratch=${MPOS_SCRATCH:-mpos-psram-test}
cd "$ROOT"
[ -f "$WORK/doom1.wad" ] || \
    "$ROOT/scripts/native_loader/rebuild_qemu_image.sh" "$WORK/qemu_image_test.bin" >/dev/null
ssh "$remote" "mkdir -p '$scratch/scripts'"
scp "$WORK/micropython_test.bin" \
    "$WORK/micropython_bare.bin" \
    "$WORK/micropython_production.bin" \
    "$WORK/bench/bench_small.mpy" \
    "$WORK/bench/bench_duke.mpy" \
    "$WORK/bench/bench_double.mpy" \
    "$WORK/bench/bench_triple.mpy" \
    "$ROOT/c_mpos/doom/module_xtensawin.mpy" \
    "$WORK/doom1.wad" \
    "$ROOT/internal_filesystem/apps/com.micropythonos.doom/module_x64.mpy" \
    "$ROOT/internal_filesystem/apps/com.micropythonos.doom/doom1.wad.zip" \
    "$ROOT/tests/native_loader/psram_loader_test.py" \
    "$ROOT/tests/native_loader/device/device_doom_test.py" \
    "$ROOT/tests/native_loader/device/device_fragment_test.py" \
    "$ROOT/tests/native_loader/device/device_fallback_test.py" \
    "$ROOT/scripts/native_loader/run_matouch_checks.sh" \
    "$remote:$scratch/"
scp "$ROOT/scripts/mpos_controller.py" "$remote:$scratch/scripts/"
ssh "$remote" "ln -sfn ~/MicroPythonOS/lvgl_micropython '$scratch/lvgl_micropython'"
echo "staged."
echo "run: ssh $remote 'chmod +x $scratch/run_matouch_checks.sh && $scratch/run_matouch_checks.sh'"