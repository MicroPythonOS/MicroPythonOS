#!/bin/sh
# Build a QEMU image from a firmware app image and the loader test payloads.
set -eu
. "$(dirname "$0")/config.sh"
out=${1:-"$WORK/qemu_image_test.bin"}
app=${APP_BIN:-"$WORK/micropython_test.bin"}
tool="$ROOT/third_party/mklittlefs/mklittlefs"
stage="$WORK/qemu_vfs"
vfs="$WORK/qemu_vfs.bin"
[ -f "$app" ] || { echo "missing $app; run rebuild_images.sh first" >&2; exit 1; }
[ -x "$tool" ] || "$ROOT/scripts/build_mklittlefs.sh"
[ -f "$WORK/bench/bench_small.mpy" ] || "$ROOT/scripts/native_loader/build_bench_modules.sh" >/dev/null
[ -f "$WORK/ldsection/ldsection.mpy" ] || "$ROOT/scripts/native_loader/build_ld_tests.sh" >/dev/null
if [ ! -f "$ROOT/c_mpos/doom/module_xtensawin.mpy" ]; then
    "$ROOT/scripts/native_loader/build_doom_natmod.sh" >/dev/null
fi
wad="$WORK/doom1.wad"
if [ -n "${DOOM_WAD:-}" ]; then
    cp "$DOOM_WAD" "$wad"
elif [ ! -f "$wad" ]; then
    if [ -f "$ROOT/internal_filesystem/doom1.wad" ]; then
        cp "$ROOT/internal_filesystem/doom1.wad" "$wad"
    else
        wad_dir="$WORK/wad"
        mkdir -p "$wad_dir"
        python3 - "$ROOT/internal_filesystem/apps/com.micropythonos.doom/doom1.wad.zip" "$wad_dir" <<'PY'
import sys, zipfile
with zipfile.ZipFile(sys.argv[1]) as archive:
    archive.extract("doom1.wad", sys.argv[2])
PY
        cp "$wad_dir/doom1.wad" "$wad"
    fi
fi
rm -rf "$stage"
mkdir -p "$stage"
cp "$WORK/bench/bench_small.mpy" "$WORK/bench/bench_large.mpy" \
   "$WORK/bench/bench_duke.mpy" "$WORK/bench/bench_double.mpy" \
   "$WORK/bench/bench_triple.mpy" "$stage/"
cp "$WORK/ldsection/ldsection.mpy" "$WORK/ldsection/ldsection_old.mpy" \
   "$WORK/ldaddend/ldaddend.mpy" "$WORK/ldaddend/ldaddend_old.mpy" "$stage/"
cp "$ROOT/tests/native_loader/device/device_doom_test.py" \
   "$ROOT/tests/native_loader/device/device_fragment_test.py" \
   "$ROOT/tests/native_loader/device/device_fallback_test.py" "$stage/"
cp "$ROOT/c_mpos/doom/module_xtensawin.mpy" "$stage/"
cp "$wad" "$stage/doom1.wad"
"$tool" -b 4096 -c "$stage" -s 0x700000 "$vfs" >/dev/null
python3 "$ROOT/scripts/native_loader/make_qemu_image.py" \
    --app "$app" --vfs "$vfs" --output "$out"
echo "$out"