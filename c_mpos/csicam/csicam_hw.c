// MIPI-CSI camera backend for the ESP32-P4: esp_video's V4L2 device
// /dev/video0 (CSI controller + ISP + esp_cam_sensor auto-detect).
//
// The whole file is skipped in MicroPython's QSTR pre-pass (NO_QSTR), which
// does not have the esp_video include paths and finds no QSTRs here anyway.

#ifndef NO_QSTR

#include "csicam_hw.h"

#include <errno.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/time.h>

#include "esp_err.h"
#include "esp_log.h"
#include "driver/i2c_master.h"
#include "esp_video_init.h"
#include "esp_video_device.h"
#include "esp_video_ioctl.h"
#include "esp_cam_sensor.h"
#include "linux/videodev2.h"

#define CSICAM_BUFFERS 2
#define CSICAM_SCCB_FREQ 100000

static const char *TAG = "csicam";

static bool s_video_ready;
static int s_fd = -1;
static bool s_streaming;
static uint8_t *s_buf[CSICAM_BUFFERS];
static size_t s_buf_len[CSICAM_BUFFERS];
static char s_err[96];

static int fail(const char *what, int code) {
    snprintf(s_err, sizeof(s_err), "%s (%d)", what, code);
    ESP_LOGE(TAG, "%s", s_err);
    return CSICAM_ERR_HW;
}

const char *csicam_hw_last_error(void) {
    return s_err;
}

// Registers the esp_video devices: this detects the sensor and attaches it
// to the I2C bus as a device, until video_deinit().
static int video_init(int i2c_port) {
    i2c_master_bus_handle_t bus = NULL;
    esp_err_t err = i2c_master_get_bus_handle((i2c_port_num_t)i2c_port, &bus);
    if (err != ESP_OK || !bus) {
        return fail("no i2c_master bus on this I2C port", err);
    }

    esp_video_init_csi_config_t csi_cfg;
    memset(&csi_cfg, 0, sizeof(csi_cfg));
    csi_cfg.sccb_config.init_sccb = false;
    csi_cfg.sccb_config.i2c_handle = bus;
    csi_cfg.sccb_config.freq = CSICAM_SCCB_FREQ;
    csi_cfg.reset_pin = -1;
    csi_cfg.pwdn_pin = -1;
    // The MIPI D-PHYs share LDO channel 3 (2.5 V), which the DSI display
    // already holds for as long as the OS runs.
    csi_cfg.dont_init_ldo = true;

    esp_video_init_config_t cfg;
    memset(&cfg, 0, sizeof(cfg));
    cfg.csi = &csi_cfg;

    err = esp_video_init(&cfg);
    if (err != ESP_OK) {
        return fail("esp_video_init failed", err);
    }
    s_video_ready = true;
    return CSICAM_OK;
}

static void video_deinit(void) {
    if (s_video_ready) {
        esp_video_deinit();
        s_video_ready = false;
    }
}

static void unmap_buffers(void) {
    for (int i = 0; i < CSICAM_BUFFERS; i++) {
        if (s_buf[i]) {
            munmap(s_buf[i], s_buf_len[i]);
            s_buf[i] = NULL;
            s_buf_len[i] = 0;
        }
    }
}

void csicam_hw_close(void) {
    if (s_fd >= 0) {
        if (s_streaming) {
            int type = V4L2_BUF_TYPE_VIDEO_CAPTURE;
            ioctl(s_fd, VIDIOC_STREAMOFF, &type);
            s_streaming = false;
        }
        unmap_buffers();
        close(s_fd);
        s_fd = -1;
    }
    video_deinit();
}

int csicam_hw_open(int i2c_port, csicam_hw_info_t *info) {
    s_err[0] = 0;
    csicam_hw_close();

    int r = video_init(i2c_port);
    if (r) {
        return r;
    }

    // esp_video_init() succeeds without a sensor too: the device is then
    // missing.
    s_fd = open(ESP_VIDEO_MIPI_CSI_DEVICE_NAME, O_RDONLY);
    if (s_fd < 0) {
        r = fail("no camera sensor found (open " ESP_VIDEO_MIPI_CSI_DEVICE_NAME " failed)", errno);
        goto err;
    }

    memset(info, 0, sizeof(*info));

    // Sensor id and device name (best effort).
    esp_cam_sensor_id_t chip_id = {0};
    struct v4l2_ext_control ctrl = {
        .id = ESP_CAM_SENSOR_IOC_G_CHIP_ID,
        .size = sizeof(chip_id),
        .p_u8 = (uint8_t *)&chip_id,
    };
    struct v4l2_ext_controls ctrls = {
        .ctrl_class = V4L2_CTRL_CLASS_ESP_CAM_IOCTL,
        .count = 1,
        .controls = &ctrl,
    };
    if (ioctl(s_fd, VIDIOC_G_EXT_CTRLS, &ctrls) == 0) {
        info->sensor_pid = chip_id.pid;
    }
    struct v4l2_capability cap;
    memset(&cap, 0, sizeof(cap));
    if (ioctl(s_fd, VIDIOC_QUERYCAP, &cap) == 0) {
        snprintf(info->device, sizeof(info->device), "%.*s", (int)sizeof(info->device) - 1, (const char *)cap.card);
    }

    // Keep the sensor's default mode (OV5647: 800x800 RAW8 50 fps) and let
    // the ISP turn it into RGB565.
    struct v4l2_format fmt;
    memset(&fmt, 0, sizeof(fmt));
    fmt.type = V4L2_BUF_TYPE_VIDEO_CAPTURE;
    if (ioctl(s_fd, VIDIOC_G_FMT, &fmt) != 0) {
        r = fail("VIDIOC_G_FMT failed", errno);
        goto err;
    }
    fmt.fmt.pix.pixelformat = V4L2_PIX_FMT_RGB565;
    if (ioctl(s_fd, VIDIOC_S_FMT, &fmt) != 0) {
        r = fail("VIDIOC_S_FMT RGB565 failed", errno);
        goto err;
    }
    info->width = fmt.fmt.pix.width;
    info->height = fmt.fmt.pix.height;
    info->pixfmt = fmt.fmt.pix.pixelformat;
    info->stride = fmt.fmt.pix.bytesperline ? fmt.fmt.pix.bytesperline : fmt.fmt.pix.width * 2;

    struct v4l2_requestbuffers req;
    memset(&req, 0, sizeof(req));
    req.count = CSICAM_BUFFERS;
    req.type = V4L2_BUF_TYPE_VIDEO_CAPTURE;
    req.memory = V4L2_MEMORY_MMAP;
    if (ioctl(s_fd, VIDIOC_REQBUFS, &req) != 0) {
        r = fail("VIDIOC_REQBUFS failed", errno);
        goto err;
    }

    for (int i = 0; i < CSICAM_BUFFERS; i++) {
        struct v4l2_buffer buf;
        memset(&buf, 0, sizeof(buf));
        buf.type = V4L2_BUF_TYPE_VIDEO_CAPTURE;
        buf.memory = V4L2_MEMORY_MMAP;
        buf.index = i;
        if (ioctl(s_fd, VIDIOC_QUERYBUF, &buf) != 0) {
            r = fail("VIDIOC_QUERYBUF failed", errno);
            goto err;
        }
        s_buf[i] = (uint8_t *)mmap(NULL, buf.length, PROT_READ | PROT_WRITE, MAP_SHARED, s_fd, buf.m.offset);
        if (!s_buf[i] || s_buf[i] == MAP_FAILED) {
            s_buf[i] = NULL;
            r = fail("mmap failed", errno);
            goto err;
        }
        s_buf_len[i] = buf.length;
        if (ioctl(s_fd, VIDIOC_QBUF, &buf) != 0) {
            r = fail("VIDIOC_QBUF failed", errno);
            goto err;
        }
    }

    int type = V4L2_BUF_TYPE_VIDEO_CAPTURE;
    if (ioctl(s_fd, VIDIOC_STREAMON, &type) != 0) {
        r = fail("VIDIOC_STREAMON failed", errno);
        goto err;
    }
    s_streaming = true;
    return CSICAM_OK;

err:
    csicam_hw_close();
    return r;
}

int csicam_hw_get_frame(uint32_t timeout_ms, const uint8_t **data, size_t *len, int *index) {
    if (s_fd < 0 || !s_streaming) {
        return CSICAM_ERR_HW;
    }
    struct timeval tv = {
        .tv_sec = timeout_ms / 1000,
        .tv_usec = (timeout_ms % 1000) * 1000,
    };
    ioctl(s_fd, VIDIOC_S_DQBUF_TIMEOUT, &tv);

    struct v4l2_buffer buf;
    memset(&buf, 0, sizeof(buf));
    buf.type = V4L2_BUF_TYPE_VIDEO_CAPTURE;
    buf.memory = V4L2_MEMORY_MMAP;
    if (ioctl(s_fd, VIDIOC_DQBUF, &buf) != 0) {
        return CSICAM_ERR_NO_FRAME;
    }
    if (buf.index >= CSICAM_BUFFERS) {
        return CSICAM_ERR_HW;
    }
    *data = s_buf[buf.index];
    *len = buf.bytesused;
    *index = (int)buf.index;
    return CSICAM_OK;
}

int csicam_hw_put_frame(int index) {
    if (s_fd < 0 || index < 0 || index >= CSICAM_BUFFERS) {
        return CSICAM_ERR_HW;
    }
    struct v4l2_buffer buf;
    memset(&buf, 0, sizeof(buf));
    buf.type = V4L2_BUF_TYPE_VIDEO_CAPTURE;
    buf.memory = V4L2_MEMORY_MMAP;
    buf.index = index;
    if (ioctl(s_fd, VIDIOC_QBUF, &buf) != 0) {
        return CSICAM_ERR_HW;
    }
    return CSICAM_OK;
}

#endif // NO_QSTR
