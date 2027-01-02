// JPEG encoding for csicam pictures (see csicam_jpeg.h).
//
// Skipped in MicroPython's QSTR pre-pass (NO_QSTR): it has no QSTRs.

#ifndef NO_QSTR

#include "csicam_jpeg.h"

#include <string.h>

#include "driver/jpeg_encode.h"
#include "esp_heap_caps.h"
#include "esp_log.h"

#define CSICAM_JPEG_TIMEOUT_MS 1000
#define CSICAM_JPEG_MAX_DIM 4096
// jpeg_encoder_process() puts the JPEG header at the start of the output
// buffer and lets the encoder write up to the given size after it, so the
// size it is given leaves room for that header.
#define CSICAM_JPEG_HEADER_ROOM 2048

static const char *TAG = "csicam";

static jpeg_encoder_handle_t s_encoder;

int csicam_jpeg_encode(const uint8_t *pixels, size_t len, uint32_t width, uint32_t height, bool gray,
    int quality, uint8_t **out, size_t *out_len) {
    *out = NULL;
    *out_len = 0;
    size_t bpp = gray ? 1 : 2;
    if (width == 0 || height == 0 || width > CSICAM_JPEG_MAX_DIM || height > CSICAM_JPEG_MAX_DIM ||
        len < (size_t)width * height * bpp) {
        return CSICAM_ERR_BAD_SIZE;
    }
    if (!s_encoder) {
        jpeg_encode_engine_cfg_t engine = {
            .intr_priority = 0,
            .timeout_ms = CSICAM_JPEG_TIMEOUT_MS,
        };
        esp_err_t err = jpeg_new_encoder_engine(&engine, &s_encoder);
        if (err != ESP_OK) {
            ESP_LOGE(TAG, "jpeg_new_encoder_engine: %d", err);
            s_encoder = NULL;
            return CSICAM_ERR_HW;
        }
    }

    // The encoder reads and writes by DMA: both buffers come from its own
    // allocator, which aligns them for the cache.
    size_t in_size = (size_t)width * height * bpp;
    size_t in_cap = 0, out_cap = 0;
    jpeg_encode_memory_alloc_cfg_t in_cfg = { .buffer_direction = JPEG_ENC_ALLOC_INPUT_BUFFER };
    jpeg_encode_memory_alloc_cfg_t out_cfg = { .buffer_direction = JPEG_ENC_ALLOC_OUTPUT_BUFFER };
    uint8_t *in = jpeg_alloc_encoder_mem(in_size, &in_cfg, &in_cap);
    // Worst case well above any real picture: a byte per pixel plus headers.
    uint8_t *jpg = jpeg_alloc_encoder_mem((size_t)width * height + 8192, &out_cfg, &out_cap);
    if (!in || !jpg || out_cap <= CSICAM_JPEG_HEADER_ROOM) {
        heap_caps_free(in);
        heap_caps_free(jpg);
        return CSICAM_ERR_NO_MEMORY;
    }
    memcpy(in, pixels, in_size);

    jpeg_encode_cfg_t cfg = {
        .width = width,
        .height = height,
        .src_type = gray ? JPEG_ENCODE_IN_FORMAT_GRAY : JPEG_ENCODE_IN_FORMAT_RGB565,
        .sub_sample = gray ? JPEG_DOWN_SAMPLING_GRAY : JPEG_DOWN_SAMPLING_YUV420,
        .image_quality = (uint32_t)(quality < 1 ? 1 : (quality > 100 ? 100 : quality)),
    };
    uint32_t size = 0;
    esp_err_t err = jpeg_encoder_process(s_encoder, &cfg, in, in_size, jpg, out_cap - CSICAM_JPEG_HEADER_ROOM, &size);
    heap_caps_free(in);
    if (err != ESP_OK || size == 0 || size > out_cap) {
        ESP_LOGE(TAG, "jpeg_encoder_process: %d", err);
        heap_caps_free(jpg);
        return CSICAM_ERR_HW;
    }
    *out = jpg;
    *out_len = size;
    return CSICAM_OK;
}

void csicam_jpeg_free(uint8_t *out) {
    heap_caps_free(out);
}

#endif // NO_QSTR
