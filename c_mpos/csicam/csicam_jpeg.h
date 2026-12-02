// JPEG encoding for csicam pictures with the ESP32-P4's hardware encoder.
// Kept free of ESP-IDF headers so the MicroPython bindings can include it.

#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "csicam_hw.h"

// Encodes width x height RGB565 (or 8-bit grey) pixels at quality 1-100.
// On success *out points to *out_len bytes of JPEG data that the caller
// releases with csicam_jpeg_free(). Returns CSICAM_OK or a CSICAM_ERR_* code.
int csicam_jpeg_encode(const uint8_t *pixels, size_t len, uint32_t width, uint32_t height, bool gray,
    int quality, uint8_t **out, size_t *out_len);

void csicam_jpeg_free(uint8_t *out);
