#!/bin/sh
# Rebuild the synthetic Xtensa natmods with the patched mpy_ld.py.
set -eu
. "$(dirname "$0")/config.sh"
fixture="$ROOT/tests/native_loader/bench"
build="$WORK/bench"
rm -rf "$build"
mkdir -p "$build"
cp "$fixture/Makefile" "$fixture/bench_small.c" "$fixture/gen_bench.py" "$build/"
for spec in "bench_large 768" "bench_duke 11670" \
            "bench_double 23340" "bench_triple 35010"; do
    set -- $spec
    (cd "$build" && python3 ./gen_bench.py "$1" "$2")
done
make -C "$build" -B -j4 MPY_DIR="$MPY_DIR" >/dev/null
for name in bench_large bench_duke bench_double bench_triple; do
    suffix=${name#bench_}
    make -C "$build" -f Makefile ARCH=xtensawin MOD="$name" \
        BUILD="build_$suffix" SRC="${name}_main.c ${name}_fns.c" \
        MPY_DIR="$MPY_DIR" -B -j4 >/dev/null
done
ls -l "$build/bench_small.mpy" "$build/bench_large.mpy" \
    "$build/bench_duke.mpy" "$build/bench_double.mpy" \
    "$build/bench_triple.mpy"