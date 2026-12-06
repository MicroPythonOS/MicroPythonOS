#!/bin/sh
# Full QEMU verification.  Requires the three firmware app images built by
# rebuild_images.sh (or supplied in $MPOS_NATIVE_LOADER_TMP).
set -eu
. "$(dirname "$0")/config.sh"
for image in micropython_test.bin micropython_bare.bin micropython_production.bin; do
    [ -f "$WORK/$image" ] || {
        echo "missing $WORK/$image; run scripts/native_loader/rebuild_images.sh" >&2
        exit 1
    }
done
"$ROOT/scripts/native_loader/build_bench_modules.sh" >/dev/null
"$ROOT/scripts/native_loader/build_ld_tests.sh" >/dev/null
"$ROOT/scripts/native_loader/build_doom_natmod.sh" >/dev/null
APP_BIN="$WORK/micropython_test.bin" \
    "$ROOT/scripts/native_loader/rebuild_qemu_image.sh" \
    "$WORK/qemu_image_test.bin" >/dev/null
APP_BIN="$WORK/micropython_bare.bin" \
    "$ROOT/scripts/native_loader/rebuild_qemu_image.sh" \
    "$WORK/qemu_bare_test.bin" >/dev/null
APP_BIN="$WORK/micropython_production.bin" \
    "$ROOT/scripts/native_loader/rebuild_qemu_image.sh" \
    "$WORK/qemu_image_production.bin" >/dev/null
QEMU_IMAGE="$WORK/qemu_image_test.bin" /usr/bin/python3 \
    "$ROOT/tests/native_loader/qemu_linker_test.py"
/usr/bin/python3 "$ROOT/tests/native_loader/psram_loader_test.py" \
    --transport qemu --boot bare --image "$WORK/qemu_bare_test.bin" \
    --cycles 3 --fragment --fallback
/usr/bin/python3 "$ROOT/tests/native_loader/psram_loader_test.py" \
    --transport qemu --boot mpos --image "$WORK/qemu_image_test.bin" --cycles 1
/usr/bin/python3 "$ROOT/tests/native_loader/psram_loader_test.py" \
    --transport qemu --boot mpos --image "$WORK/qemu_image_production.bin" --cycles 1
echo "ALL QEMU CHECKS PASSED"