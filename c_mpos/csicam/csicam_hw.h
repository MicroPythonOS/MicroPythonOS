// MIPI-CSI camera backend (ESP32-P4, esp_video V4L2 devices).
// Kept free of ESP-IDF headers so the MicroPython bindings can include it.

#pragma once

#include <stddef.h>
#include <stdint.h>

// Return values of the csicam_* functions.
enum {
    CSICAM_OK = 0,
    CSICAM_ERR_BAD_SIZE = -1,   // frame size or rotation out of range
    CSICAM_ERR_BUSY = -2,       // the worker task did not stop
    CSICAM_ERR_HW = -3,         // see csicam_hw_last_error()
    CSICAM_ERR_NO_MEMORY = -4,
    CSICAM_ERR_NO_FRAME = -5,   // no frame within the timeout
};

typedef struct {
    uint32_t width;     // frame width delivered by the ISP
    uint32_t height;    // frame height delivered by the ISP
    uint32_t stride;    // bytes per frame line
    uint32_t pixfmt;    // V4L2 fourcc of the frames (RGB565)
    uint16_t sensor_pid;
    char device[24];    // V4L2 device name
} csicam_hw_info_t;

// i2c_port: the I2C port whose i2c_master bus drives the sensor's SCCB pins
// (shared with touch and audio). The bus must exist already. Detects the
// sensor and starts streaming. Returns CSICAM_OK or a CSICAM_ERR_* code.
int csicam_hw_open(int i2c_port, csicam_hw_info_t *info);

// Blocks up to timeout_ms for the next frame. On success *data/*len point to
// the frame and *index must be handed back to csicam_hw_put_frame(). Called
// from the worker task: it does not touch the last error text.
int csicam_hw_get_frame(uint32_t timeout_ms, const uint8_t **data, size_t *len, int *index);
int csicam_hw_put_frame(int index);

// Stops streaming, releases the buffers and takes the sensor off the I2C
// bus again, so the bus can be deleted or re-created while the camera is
// closed.
void csicam_hw_close(void);

// Text of the last csicam_hw_open() error, for exceptions.
const char *csicam_hw_last_error(void);
