#!/bin/bash
# Build a bare-REPL ESP32-S3 firmware for soft-reset loader tests.
# The production loader patch must already be applied to ports/esp32/main.c
# (scripts/build_mpos.sh does that).  The normal firmware is rebuilt afterwards
# by the caller; this script leaves main.c restored but the build dir holding
# the bare image.
set -euo pipefail
. "$(dirname "$0")/config.sh"
mp_dir="$ROOT/lvgl_micropython"
main_c="$MPY_DIR/ports/esp32/main.c"
out=${1:-"$WORK/micropython_bare.bin"}
case "$out" in
    /*) ;;
    *) out="$ROOT/$out" ;;
esac
backup="$WORK/main.c.before_bare"
cp "$main_c" "$backup"
restore() { cp "$backup" "$main_c"; }
trap restore EXIT
python3 "$ROOT/scripts/native_loader/make_bare_repl.py" "$main_c"
cd "$mp_dir"
python3 make.py --ota --optimize-size --partition-size=3670016 --flash-size=16 esp32 \
    BOARD=ESP32_GENERIC_S3 BOARD_VARIANT=SPIRAM_OCT \
    USER_C_MODULE="$ROOT/secp256k1-embedded-ecdh/micropython.cmake" \
    USER_C_MODULE="$ROOT/c_mpos/micropython.cmake" \
    CONFIG_ADC_MIC_TASK_CORE=1 \
    CONFIG_MBEDTLS_HARDWARE_AES=n CONFIG_MBEDTLS_HARDWARE_SHA=n CONFIG_MBEDTLS_HARDWARE_MPI=n \
    CONFIG_LOG_MAXIMUM_EQUALS_DEFAULT=y CONFIG_ETH_ENABLED=n \
    CONFIG_ETH_USE_SPI_ETHERNET=n CONFIG_ETH_SPI_ETHERNET_DM9051=n \
    CONFIG_ETH_SPI_ETHERNET_KSZ8851SNL=n \
    --enable-uart-repl=y \
    USER_C_MODULE="$ROOT/micropython-camera-API/src/micropython.cmake" \
    CONFIG_LWIP_PPP_SUPPORT=n CONFIG_LWIP_PPP_PAP_SUPPORT=n CONFIG_LWIP_PPP_CHAP_SUPPORT=n \
    CONFIG_MBEDTLS_SSL_PROTO_DTLS=n CONFIG_MBEDTLS_TLS_SERVER_AND_CLIENT=n \
    CONFIG_MBEDTLS_TLS_CLIENT_ONLY=y CONFIG_BT_NIMBLE_50_FEATURE_SUPPORT=n \
    CONFIG_LWIP_IPV6=n \
    FROZEN_MANIFEST="$ROOT/manifests/manifest.py" \
    > "$WORK/build_bare_test.log" 2>&1
cp "$MPY_DIR/ports/esp32/build-ESP32_GENERIC_S3-SPIRAM_OCT/micropython.bin" "$out"
echo "$out"