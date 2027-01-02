// Background frame conversion for csicam: a task on the other CPU core takes
// frames from the camera, crops/scales/rotates them into one of three output
// buffers, and hands the newest finished one to MicroPython on request.
// Kept free of ESP-IDF headers so the MicroPython bindings can include it.

#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "csicam_hw.h"

#define CSICAM_OUT_BUFFERS 3

// Starts converting frames to dw x dh (RGB565, or 8-bit grey) turned
// clockwise by rotation (0, 90, 180 or 270). bufs receives the output
// buffers, each *len bytes. Returns CSICAM_OK or a CSICAM_ERR_* code.
int csicam_worker_start(const csicam_hw_info_t *info, uint32_t dw, uint32_t dh, bool gray, int rotation,
    uint8_t *bufs[CSICAM_OUT_BUFFERS], size_t *len);

// Mirrors the turned frames left-right and/or top-bottom from the next frame
// on. Done here rather than in the sensor, whose mirror and flip bits shift
// its colour filter pattern under the ISP. Both are off after a start.
void csicam_worker_set_flip(bool hmirror, bool vflip);

// Index of the newest finished buffer, now owned by the caller until the next
// call; the same index again if nothing newer is ready. *fresh tells whether
// the frame is newer than the previous call's. CSICAM_ERR_NO_FRAME while no
// frame has been delivered yet. Never blocks.
int csicam_worker_take(bool *fresh);

// Frames converted since start.
uint32_t csicam_worker_frames(void);

// Stops the task and frees the buffers. False if the task did not stop: the
// buffers are then kept, and the device must stay open.
bool csicam_worker_stop(void);
