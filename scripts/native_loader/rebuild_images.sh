#!/bin/bash
# Rebuild the S3 test/bare/production images and compile-check P4 and ESP32.
# The 64-slot core-buffer change is test-only and is always reverted.
set -euo pipefail
. "$(dirname "$0")/config.sh"
cd "$ROOT"
if ! git diff --quiet -- c_mpos/src/core_loader.c; then
    echo "c_mpos/src/core_loader.c has local changes; refusing to build" >&2
    exit 1
fi
restore_core_loader() {
    git checkout -- c_mpos/src/core_loader.c
}
trap restore_core_loader EXIT
sed -i 's/#define MPOS_CORE_MAX_BUFFERS 4/#define MPOS_CORE_MAX_BUFFERS 64/' \
    c_mpos/src/core_loader.c
MPOS_NO_CLEAN=1 ./scripts/build_mpos.sh esp32s3 --no-preload-fs \
    > "$WORK/build_final_test.log" 2>&1
cp "$MPY_DIR/ports/esp32/build-ESP32_GENERIC_S3-SPIRAM_OCT/micropython.bin" \
   "$WORK/micropython_test.bin"
"$ROOT/scripts/native_loader/build_test_firmware.sh" "$WORK/micropython_bare.bin"
restore_core_loader
trap - EXIT
MPOS_NO_CLEAN=1 ./scripts/build_mpos.sh esp32s3 --no-preload-fs \
    > "$WORK/build_final_production.log" 2>&1
cp "$MPY_DIR/ports/esp32/build-ESP32_GENERIC_S3-SPIRAM_OCT/micropython.bin" \
   "$WORK/micropython_production.bin"
MPOS_NO_CLEAN=1 ./scripts/build_mpos.sh esp32p4 --no-preload-fs \
    > "$WORK/build_final_p4.log" 2>&1
MPOS_NO_CLEAN=1 ./scripts/build_mpos.sh esp32 --no-preload-fs \
    > "$WORK/build_final_esp32.log" 2>&1
git diff --quiet -- c_mpos/src/core_loader.c
echo "FINAL IMAGES REBUILT"