#!/bin/sh
# Build the linker fixtures twice: once with the patched linker and once with
# the original, so the QEMU test can prove both regressions.
set -eu
. "$(dirname "$0")/config.sh"
patch_file="$ROOT/patches/mpy_ld_xtensa_got.patch"
old_tree="$WORK/old_linker"
rm -rf "$old_tree"
mkdir -p "$old_tree/tools"
cp "$MPY_DIR/tools/mpy_ld.py" "$MPY_DIR/tools/ar_util.py" "$old_tree/tools/"
cp "$MPY_DIR/py/makeqstrdata.py" "$old_tree/tools/"
if (cd "$old_tree" && patch -R --dry-run -p1 < "$patch_file" >/dev/null 2>&1); then
    (cd "$old_tree" && patch -R -p1 < "$patch_file" >/dev/null)
elif (cd "$old_tree" && patch --dry-run -p1 < "$patch_file" >/dev/null 2>&1); then
    :
elif [ -f "$MPY_DIR/tools/mpy_ld_orig.py" ]; then
    cp "$MPY_DIR/tools/mpy_ld_orig.py" "$old_tree/tools/mpy_ld.py"
else
    echo "cannot derive the unpatched mpy_ld.py" >&2
    exit 1
fi
libgcc=$(realpath "$(xtensa-esp32-elf-gcc -print-libgcc-file-name)")
libm=$(realpath "$(xtensa-esp32-elf-gcc -print-file-name=libm.a)")
for name in ldsection ldaddend; do
    fixture="$ROOT/tests/native_loader/$name"
    build="$WORK/$name"
    rm -rf "$build"
    mkdir -p "$build"
    cp "$fixture"/* "$build/"
    make -C "$build" -B -j4 MPY_DIR="$MPY_DIR" >/dev/null
    (
        cd "$build"
        objs=$(find build_xtensawin -maxdepth 1 -name '*.o' -printf '%p ')
        python3 "$old_tree/tools/mpy_ld.py" --arch xtensawin \
            --qstrs "build_xtensawin/$name.config.h" \
            -l"$libgcc" -l"$libm" \
            -o "build_xtensawin/${name}_old.native.mpy" $objs >/dev/null
        python3 "$MPY_DIR/tools/mpy-tool.py" --merge \
            -o "${name}_old.mpy" \
            "build_xtensawin/${name}_old.native.mpy"
    )
done
ls -l "$WORK/ldsection/ldsection.mpy" "$WORK/ldsection/ldsection_old.mpy" \
    "$WORK/ldaddend/ldaddend.mpy" "$WORK/ldaddend/ldaddend_old.mpy"