#!/bin/bash
# Run on zbox1.  Expects a staging directory with the firmware images and
# test payloads listed below.  The device is left on the production image
# unless --keep-test is given after a successful run.
set -euo pipefail
scratch=${MPOS_SCRATCH:-"$HOME/mpos-psram-test"}
port=${MPOS_PORT:-/dev/ttyUSB1}
keep_test=${MPOS_KEEP_TEST:-0}
if [ "${1:-}" = "--keep-test" ]; then
    keep_test=1
fi
espy=${MPOS_ESPY:-"$HOME/.espressif/python_env/idf5.5_py3.11_env/bin/python"}
mpremote="python3 $scratch/lvgl_micropython/lib/micropython/tools/mpremote/mpremote.py"

for f in micropython_test.bin micropython_bare.bin micropython_production.bin \
         bench_small.mpy bench_duke.mpy bench_double.mpy bench_triple.mpy \
         module_xtensawin.mpy doom1.wad module_x64.mpy doom1.wad.zip \
         psram_loader_test.py device_doom_test.py device_fragment_test.py \
         device_fallback_test.py; do
    [ -f "$scratch/$f" ] || { echo "missing $scratch/$f" >&2; exit 1; }
done

flash() {
    echo "=== flashing $1 ==="
    "$espy" -m esptool --chip esp32s3 -p "$port" -b 460800 \
        --before default_reset --after hard_reset write_flash \
        --flash_mode dio --flash_size 16MB --flash_freq 80m 0x10000 "$1"
}

remove_remote() {
    for f in "$@"; do
        timeout 30 $mpremote connect "$port" fs rm ":$f" >/dev/null 2>&1 || true
    done
}

cleanup_payloads() {
    remove_remote bench_small.mpy bench_duke.mpy bench_double.mpy \
        bench_triple.mpy module_xtensawin.mpy doom1.wad \
        device_doom_test.py device_fragment_test.py device_fallback_test.py \
        _mpos_decode.py _mpos_push.b64 _mpos_push.gz duke3d.log mpos_mem.log
}

# The WAD's verified push needs temporary space for base64 and gzip copies.
# The desktop module and the bundled WAD zip are not used by these tests, so
# move them aside and put them back afterwards.
remove_app_payloads() {
    remove_remote /apps/com.micropythonos.doom/module_x64.mpy \
        /apps/com.micropythonos.doom/doom1.wad.zip
}

restore_app_payloads() {
    # Restore the larger file first, while the most space is free.
    echo "restoring app payloads"
    push "$scratch/doom1.wad.zip" /apps/com.micropythonos.doom/doom1.wad.zip
    push "$scratch/module_x64.mpy" /apps/com.micropythonos.doom/module_x64.mpy
}

restore_production() {
    flash "$scratch/micropython_production.bin" || return 1
    sleep 15
    cleanup_payloads
    restore_app_payloads
}

remote_size() {
    timeout 30 $mpremote connect "$port" exec "import os; print(os.stat('$1')[6])" \
        2>/dev/null | tr -d '\r' | grep -E '^[0-9]+$' | tail -1
}

wait_for_prompt() {
    local deadline=$((SECONDS + 90))
    while [ $SECONDS -lt $deadline ]; do
        if timeout 15 $mpremote connect "$port" exec "print('READY')" \
                2>/dev/null | grep -q READY; then
            return 0
        fi
        sleep 3
    done
    echo "device did not come back to a REPL prompt" >&2
    return 1
}

push() {
    local local_path="$1" remote_path="$2" expected actual attempt stream_flag
    expected=$(stat -c%s "$local_path")
    # On the MaTouch the UART REPL shares stdin with the OS's asyncio REPL,
    # which eats raw-REPL bytes at random offsets; stopping the tasks for the
    # copy is the only reliable path (and a stop resets the board afterwards,
    # hence the wait before the next step). Above 1 MiB the base64 copy no
    # longer fits next to the target, so the file goes in parts (--stream,
    # which implies --stop-tasks).
    stream_flag=""
    [ "$expected" -gt 1048576 ] && stream_flag="--stream"
    wait_for_prompt || return 1
    for attempt in 1 2; do
        if timeout 1800 python3 "$scratch/scripts/mpos_controller.py" push \
                "$local_path" "$remote_path" --serial-port "$port" --no-reset \
                --stop-tasks $stream_flag; then
            wait_for_prompt || true
            return 0
        fi
        wait_for_prompt || true
        # The decode can finish after the CRC line is lost on the serial
        # link.  Accept the file when its size is exactly right.
        actual=$(remote_size "$remote_path" || true)
        if [ "$actual" = "$expected" ]; then
            echo "confirmed $remote_path by size ($actual bytes)"
            return 0
        fi
    done
    echo "push failed: $remote_path" >&2
    return 1
}
trap restore_production EXIT

reset_device() {
    timeout 20 $mpremote connect "$port" exec "import machine; machine.reset()" \
        >/dev/null 2>&1 || true
    sleep 15
}

run_loader_test() {
    MPOS_NATIVE_LOADER_TMP="$scratch" timeout 900 \
        /usr/bin/python3 "$scratch/psram_loader_test.py" --transport serial \
        --port "$port" "$@"
}

# --- normal MPOS image -----------------------------------------------------
flash "$scratch/micropython_test.bin"
sleep 15
cleanup_payloads
remove_app_payloads

push "$scratch/bench_small.mpy" /bench_small.mpy
push "$scratch/bench_duke.mpy" /bench_duke.mpy
push "$scratch/device_doom_test.py" /device_doom_test.py
push "$scratch/device_fragment_test.py" /device_fragment_test.py
push "$scratch/device_fallback_test.py" /device_fallback_test.py

echo "=== MPOS: duke, flash, fragmentation, fallback, deep sleep ==="
run_loader_test --boot mpos --reset hard --reset-first --cycles 1 --only bench_duke \
    --fragment --fallback --skip-doom

remove_remote bench_duke.mpy
push "$scratch/bench_double.mpy" /bench_double.mpy
echo "=== MPOS: double-size module ==="
run_loader_test --boot mpos --reset hard --reset-first --cycles 1 --only bench_double \
    --skip-small --skip-flash --skip-deep-sleep --skip-doom

remove_remote bench_double.mpy
push "$scratch/module_xtensawin.mpy" /module_xtensawin.mpy
push "$scratch/doom1.wad" /doom1.wad
echo "=== MPOS: Doom natmod ==="
run_loader_test --boot mpos --reset hard --reset-first --doom-only

# --- bare image for real soft resets --------------------------------------
remove_remote module_xtensawin.mpy doom1.wad
push "$scratch/bench_duke.mpy" /bench_duke.mpy
flash "$scratch/micropython_bare.bin"
echo "=== bare: soft-reset cycles, fragmentation, fallback ==="
run_loader_test --boot bare --reset soft --reset-first --cycles 3 --only bench_duke \
    --fragment --fallback --skip-doom --skip-deep-sleep

remove_remote bench_duke.mpy
push "$scratch/bench_double.mpy" /bench_double.mpy
echo "=== bare: double-size module ==="
run_loader_test --boot bare --reset soft --reset-first --cycles 1 --only bench_double \
    --skip-small --skip-flash --skip-deep-sleep --skip-doom

remove_remote bench_double.mpy
push "$scratch/bench_triple.mpy" /bench_triple.mpy
echo "=== bare: triple-size module ==="
run_loader_test --boot bare --reset soft --reset-first --cycles 1 --only bench_triple \
    --skip-small --skip-flash --skip-deep-sleep --skip-doom

# --- restore and clean -----------------------------------------------------
if [ "$keep_test" = "1" ]; then
    restore_app_payloads
    trap - EXIT
    echo "LEFT FOR TESTING: bare image, bench_triple.mpy and test payloads"
    echo "MATTOUCH CHECKS PASSED (test state preserved)"
    exit 0
fi
restore_production
trap - EXIT
echo "MATTOUCH CHECKS PASSED"