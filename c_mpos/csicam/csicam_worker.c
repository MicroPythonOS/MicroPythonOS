// Background frame conversion for csicam (see csicam_worker.h).
//
// Skipped in MicroPython's QSTR pre-pass (NO_QSTR): it has no QSTRs and the
// pre-pass does not have the esp_video include paths.

#ifndef NO_QSTR

#include "csicam_worker.h"

#include <string.h>

#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "freertos/idf_additions.h"
#include "esp_heap_caps.h"
#include "esp_log.h"

#define CSICAM_MAX_DIM 1280
#define CSICAM_TASK_CORE 0          // MicroPython runs on core 1
#define CSICAM_TASK_PRIO 4
#define CSICAM_TASK_STACK 6144
#define CSICAM_DQBUF_TIMEOUT_MS 100
#define CSICAM_STOP_TIMEOUT_MS 2000
#define CSICAM_ALIGN 128            // L2 cache line (CONFIG_CACHE_L2_CACHE_LINE_128B)

static const char *TAG = "csicam";

static uint16_t s_xmap[CSICAM_MAX_DIM + 1];
static uint32_t s_acc[CSICAM_MAX_DIM * 3];

static csicam_hw_info_t s_info;
static uint32_t s_dw, s_dh;
static bool s_gray;
static int s_rotation;
static volatile bool s_hmirror, s_vflip;
static size_t s_len;
static uint8_t *s_out[CSICAM_OUT_BUFFERS];
static uint8_t *s_scratch;          // the frame before it is rotated or flipped

static portMUX_TYPE s_lock = portMUX_INITIALIZER_UNLOCKED;
static int s_front;                 // owned by MicroPython
static int s_ready;                 // newest finished frame, or -1
static int s_spare;                 // being written by the task
static bool s_delivered;
static volatile bool s_run;
static volatile uint32_t s_frames;
static TaskHandle_t s_task;
static SemaphoreHandle_t s_exited;

// Centre-crop src (sw x sh RGB565, stride bytes per line) to the aspect of
// dst and scale it to dw x dh, as RGB565 or 8-bit luma.
//
// The ISP's output carries a faint 2x2 pattern (each 2x2 cell's pixels differ
// by a few percent, from the sensor's colour filter), so every output pixel
// averages a whole number of 2x2 cells: any resampling step that is not a
// multiple of 2 would otherwise beat with it into a visible grid. Shrinking by
// 2x or more averages the output pixel's whole block, with block edges on even
// rows and columns (which also averages the sensor noise out); smaller factors
// and enlarging average the 2x2 window at the sampled position.
static void convert(const uint8_t *src, uint32_t sw, uint32_t sh, uint32_t stride,
    uint8_t *dst, uint32_t dw, uint32_t dh, bool gray) {
    uint32_t cw = sw, ch = sh;
    if ((uint64_t)sw * dh > (uint64_t)sh * dw) {
        cw = (uint32_t)((uint64_t)sh * dw / dh);
    } else {
        ch = (uint32_t)((uint64_t)sw * dh / dw);
    }
    uint32_t x0 = (sw - cw) / 2, y0 = (sh - ch) / 2;

    if (cw < 2 * dw || ch < 2 * dh) {
        for (uint32_t x = 0; x < dw; x++) {
            uint32_t sx = x0 + (uint32_t)((uint64_t)x * cw / dw);
            s_xmap[x] = (uint16_t)(sx + 1 < sw ? sx : sw - 2);
        }
        for (uint32_t y = 0; y < dh; y++) {
            uint32_t sy = y0 + (uint32_t)((uint64_t)y * ch / dh);
            if (sy + 1 >= sh) {
                sy = sh - 2;
            }
            const uint16_t *l0 = (const uint16_t *)(src + (size_t)sy * stride);
            const uint16_t *l1 = (const uint16_t *)(src + (size_t)(sy + 1) * stride);
            for (uint32_t x = 0; x < dw; x++) {
                uint32_t sx = s_xmap[x];
                uint32_t a = l0[sx], b = l0[sx + 1], c = l1[sx], d = l1[sx + 1];
                uint32_t r = (a >> 11) + (b >> 11) + (c >> 11) + (d >> 11);
                uint32_t g = ((a >> 5) & 0x3f) + ((b >> 5) & 0x3f) + ((c >> 5) & 0x3f) + ((d >> 5) & 0x3f);
                uint32_t bl = (a & 0x1f) + (b & 0x1f) + (c & 0x1f) + (d & 0x1f);
                if (gray) {
                    dst[(size_t)y * dw + x] = (uint8_t)((r * 630 + g * 608 + bl * 240) >> 10);
                } else {
                    ((uint16_t *)dst)[(size_t)y * dw + x] =
                        (uint16_t)((((r + 2) >> 2) << 11) | (((g + 2) >> 2) << 5) | ((bl + 2) >> 2));
                }
            }
        }
        return;
    }

    // s_xmap[x]..s_xmap[x + 1] is output column x's source span; spans start
    // and end on even offsets, so each is a whole number of 2x2 cells wide.
    for (uint32_t x = 0; x <= dw; x++) {
        s_xmap[x] = (uint16_t)(x0 + ((uint32_t)((uint64_t)x * cw / dw) & ~1u));
    }
    for (uint32_t y = 0; y < dh; y++) {
        uint32_t ys = y0 + ((uint32_t)((uint64_t)y * ch / dh) & ~1u);
        uint32_t ye = y0 + ((uint32_t)((uint64_t)(y + 1) * ch / dh) & ~1u);
        memset(s_acc, 0, sizeof(s_acc[0]) * 3 * dw);
        for (uint32_t sy = ys; sy < ye; sy++) {
            const uint16_t *line = (const uint16_t *)(src + (size_t)sy * stride);
            uint32_t *acc = s_acc;
            for (uint32_t x = 0; x < dw; x++, acc += 3) {
                uint32_t r = 0, g = 0, b = 0;
                for (uint32_t sx = s_xmap[x]; sx < s_xmap[x + 1]; sx++) {
                    uint32_t p = line[sx];
                    r += p >> 11;
                    g += (p >> 5) & 0x3f;
                    b += p & 0x1f;
                }
                acc[0] += r;
                acc[1] += g;
                acc[2] += b;
            }
        }
        uint32_t rows = ye - ys;
        const uint32_t *acc = s_acc;
        for (uint32_t x = 0; x < dw; x++, acc += 3) {
            uint32_t n = rows * (uint32_t)(s_xmap[x + 1] - s_xmap[x]);
            uint32_t r = (acc[0] + n / 2) / n;
            uint32_t g = (acc[1] + n / 2) / n;
            uint32_t b = (acc[2] + n / 2) / n;
            if (gray) {
                dst[(size_t)y * dw + x] = (uint8_t)((r * 630 + g * 608 + b * 240) >> 8);
            } else {
                ((uint16_t *)dst)[(size_t)y * dw + x] = (uint16_t)((r << 11) | (g << 5) | b);
            }
        }
    }
}


// Pixel (x, y) of src turned clockwise by rot comes from src pixel (*u, *v).
static void turned_from(uint32_t x, uint32_t y, uint32_t sw, uint32_t sh, int rot, uint32_t *u, uint32_t *v) {
    if (rot == 90) {
        *u = y;
        *v = sh - 1 - x;
    } else if (rot == 180) {
        *u = sw - 1 - x;
        *v = sh - 1 - y;
    } else if (rot == 270) {
        *u = sw - 1 - y;
        *v = x;
    } else {
        *u = x;
        *v = y;
    }
}

// Turn src (sw x sh, bpp bytes per pixel) clockwise by rot into dst, then
// mirror the result left-right (hmirror) and top-bottom (vflip).
static void transform(const uint8_t *src, uint32_t sw, uint32_t sh, uint8_t *dst, int bpp, int rot,
    bool hmirror, bool vflip) {
    bool quarter = (rot == 90 || rot == 270);
    uint32_t dw = quarter ? sh : sw;
    uint32_t dh = quarter ? sw : sh;
    for (uint32_t y = 0; y < dh; y++) {
        // Along an output line the source position moves by a fixed step.
        uint32_t ty = vflip ? dh - 1 - y : y;
        uint32_t u0, v0, u1 = 0, v1 = 0;
        turned_from(hmirror ? dw - 1 : 0, ty, sw, sh, rot, &u0, &v0);
        if (dw > 1) {
            turned_from(hmirror ? dw - 2 : 1, ty, sw, sh, rot, &u1, &v1);
        } else {
            u1 = u0;
            v1 = v0;
        }
        ptrdiff_t pos = (ptrdiff_t)v0 * sw + u0;
        ptrdiff_t step = ((ptrdiff_t)v1 - (ptrdiff_t)v0) * (ptrdiff_t)sw + ((ptrdiff_t)u1 - (ptrdiff_t)u0);
        if (bpp == 2) {
            uint16_t *out = (uint16_t *)dst + (size_t)y * dw;
            const uint16_t *in = (const uint16_t *)src;
            for (uint32_t x = 0; x < dw; x++, pos += step) {
                out[x] = in[pos];
            }
        } else {
            uint8_t *out = dst + (size_t)y * dw;
            for (uint32_t x = 0; x < dw; x++, pos += step) {
                out[x] = src[pos];
            }
        }
    }
}

static void worker(void *arg) {
    (void)arg;
    bool quarter = (s_rotation == 90 || s_rotation == 270);
    uint32_t cw = quarter ? s_dh : s_dw;    // size before rotating
    uint32_t chh = quarter ? s_dw : s_dh;
    size_t need = (size_t)s_info.stride * (s_info.height - 1) + s_info.width * 2;
    while (s_run) {
        const uint8_t *src;
        size_t len;
        int idx;
        if (csicam_hw_get_frame(CSICAM_DQBUF_TIMEOUT_MS, &src, &len, &idx) != CSICAM_OK) {
            vTaskDelay(1);
            continue;
        }
        bool ok = len >= need;
        int spare = s_spare;
        if (ok) {
            bool hmirror = s_hmirror, vflip = s_vflip;
            if (s_rotation || hmirror || vflip) {
                convert(src, s_info.width, s_info.height, s_info.stride, s_scratch, cw, chh, s_gray);
                transform(s_scratch, cw, chh, s_out[spare], s_gray ? 1 : 2, s_rotation, hmirror, vflip);
            } else {
                convert(src, s_info.width, s_info.height, s_info.stride, s_out[spare], s_dw, s_dh, s_gray);
            }
        }
        csicam_hw_put_frame(idx);
        if (!ok) {
            continue;
        }
        taskENTER_CRITICAL(&s_lock);
        s_ready = spare;
        s_spare = (CSICAM_OUT_BUFFERS * (CSICAM_OUT_BUFFERS - 1) / 2) - s_front - spare;
        taskEXIT_CRITICAL(&s_lock);
        s_frames++;
    }
    xSemaphoreGive(s_exited);
    vTaskDelete(NULL);
}

static void free_buffers(void) {
    for (int i = 0; i < CSICAM_OUT_BUFFERS; i++) {
        heap_caps_free(s_out[i]);
        s_out[i] = NULL;
    }
    heap_caps_free(s_scratch);
    s_scratch = NULL;
}

bool csicam_worker_stop(void) {
    if (s_task) {
        s_run = false;
        if (xSemaphoreTake(s_exited, pdMS_TO_TICKS(CSICAM_STOP_TIMEOUT_MS)) != pdTRUE) {
            // The task may still write the buffers and read the device:
            // keep both rather than free them under it.
            ESP_LOGE(TAG, "worker did not stop");
            return false;
        }
        s_task = NULL;
    }
    free_buffers();
    return true;
}

int csicam_worker_start(const csicam_hw_info_t *info, uint32_t dw, uint32_t dh, bool gray, int rotation,
    uint8_t *bufs[CSICAM_OUT_BUFFERS], size_t *len) {
    if (!csicam_worker_stop()) {
        return CSICAM_ERR_BUSY;
    }
    if (dw == 0 || dh == 0 || dw > CSICAM_MAX_DIM || dh > CSICAM_MAX_DIM ||
        (rotation != 0 && rotation != 90 && rotation != 180 && rotation != 270)) {
        return CSICAM_ERR_BAD_SIZE;
    }
    s_info = *info;
    s_dw = dw;
    s_dh = dh;
    s_gray = gray;
    s_rotation = rotation;
    s_hmirror = false;
    s_vflip = false;
    s_len = (size_t)dw * dh * (gray ? 1 : 2);
    for (int i = 0; i < CSICAM_OUT_BUFFERS; i++) {
        s_out[i] = heap_caps_aligned_calloc(CSICAM_ALIGN, 1, s_len, MALLOC_CAP_SPIRAM);
    }
    s_scratch = heap_caps_aligned_alloc(CSICAM_ALIGN, s_len, MALLOC_CAP_SPIRAM);
    if (!s_out[0] || !s_out[1] || !s_out[2] || !s_scratch) {
        free_buffers();
        return CSICAM_ERR_NO_MEMORY;
    }
    if (!s_exited) {
        s_exited = xSemaphoreCreateBinary();
        if (!s_exited) {
            free_buffers();
            return CSICAM_ERR_NO_MEMORY;
        }
    }
    xSemaphoreTake(s_exited, 0);
    s_front = 0;
    s_spare = 1;
    s_ready = -1;
    s_delivered = false;
    s_frames = 0;
    s_run = true;
    if (xTaskCreatePinnedToCore(worker, "csicam", CSICAM_TASK_STACK, NULL, CSICAM_TASK_PRIO, &s_task, CSICAM_TASK_CORE) != pdPASS) {
        s_task = NULL;
        s_run = false;
        free_buffers();
        return CSICAM_ERR_NO_MEMORY;
    }
    for (int i = 0; i < CSICAM_OUT_BUFFERS; i++) {
        bufs[i] = s_out[i];
    }
    *len = s_len;
    return CSICAM_OK;
}

void csicam_worker_set_flip(bool hmirror, bool vflip) {
    s_hmirror = hmirror;
    s_vflip = vflip;
}

int csicam_worker_take(bool *fresh) {
    *fresh = false;
    if (!s_task) {
        return CSICAM_ERR_NO_FRAME;
    }
    int front = CSICAM_ERR_NO_FRAME;
    taskENTER_CRITICAL(&s_lock);
    if (s_ready >= 0) {
        s_front = s_ready;
        s_ready = -1;
        s_delivered = true;
        *fresh = true;
    }
    if (s_delivered) {
        front = s_front;
    }
    taskEXIT_CRITICAL(&s_lock);
    return front;
}

uint32_t csicam_worker_frames(void) {
    return s_frames;
}

#endif // NO_QSTR
