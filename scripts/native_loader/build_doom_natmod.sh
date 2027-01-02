#!/bin/sh
# Build the Xtensa Doom natmod used by the loader tests.
set -eu
. "$(dirname "$0")/config.sh"
make -C "$ROOT/c_mpos/doom" -f Makefile ARCH=xtensawin \
    MOD=module_xtensawin BUILD=build_xtensawin -B -j4 >/dev/null
ls -l "$ROOT/c_mpos/doom/module_xtensawin.mpy"