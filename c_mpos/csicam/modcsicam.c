// csicam: MIPI-CSI camera for MicroPythonOS on the ESP32-P4.
//
//   import csicam
//   info = csicam.init(i2c_port, width, height, grayscale=False, rotation=0)
//   frame = csicam.capture()   # bytearray, width*height*2 (RGB565) or width*height (L8),
//                              # or None when no newer frame is ready yet
//   jpg = csicam.encode_jpeg(frame, width, height, grayscale=False, quality=85)
//   csicam.set_flip(hmirror, vflip)
//   csicam.frames()            # frames converted since init
//   csicam.deinit()
//
// i2c_port is the port of the machine.I2C that drives the sensor's SCCB pins
// (it must exist already). The sensor runs in its default mode (OV5647:
// 800x800 at 50 fps) and the ISP delivers RGB565; a task on the other CPU
// core crops, scales, turns (clockwise) and mirrors every frame into one of
// three buffers, so capture() only hands over the newest finished one and
// never blocks the UI. capture() raises OSError once the camera has delivered
// nothing for CSICAM_STALL_MS.

#include <string.h>

#include "py/runtime.h"
#include "py/obj.h"
#include "py/objarray.h"
#include "py/mphal.h"
#include "py/mpthread.h"

#include "csicam_hw.h"
#include "csicam_jpeg.h"
#include "csicam_worker.h"

#define CSICAM_STALL_MS 3000

// The camera shares machine.I2C's i2c_master bus, which only exists when the
// port is built with MICROPY_HW_ESP_NEW_I2C_DRIVER (micropython.cmake sets
// it). The QSTR pass does not see usermod's definitions.
#if !defined(NO_QSTR) && !MICROPY_HW_ESP_NEW_I2C_DRIVER
#error "csicam needs machine.I2C on ESP-IDF's i2c_master driver (MICROPY_HW_ESP_NEW_I2C_DRIVER)"
#endif

// One open camera. It holds the three output buffers as bytearrays (by
// reference: the buffers are C allocations owned by the worker, not GC
// memory) and has a finaliser, which a soft reset runs when it sweeps the
// heap: the worker task and the stream would otherwise outlive the VM.
typedef struct {
    mp_obj_base_t base;
    uint32_t id;    // 0: not open (yet, or any more)
    mp_obj_t frames[CSICAM_OUT_BUFFERS];
} csicam_session_obj_t;

MP_REGISTER_ROOT_POINTER(mp_obj_t csicam_session);

static csicam_hw_info_t s_info;
// The id of the open session, 0 while the camera is closed. The root pointer
// is only valid while this is non-zero: mp_init() does not clear it.
static uint32_t s_open_id;
static uint32_t s_last_id;
static uint32_t s_last_frame_ms;

// Stops the worker and closes the device. Touches no Python object.
static void shut_down(void) {
    if (csicam_worker_stop()) {
        csicam_hw_close();
    }
    s_open_id = 0;
}

static void close_all(void) {
    if (s_open_id) {
        // The worker frees the buffers: empty the bytearrays first, so a
        // frame that Python code still holds reads as empty instead of freed
        // memory.
        csicam_session_obj_t *session = MP_OBJ_TO_PTR(MP_STATE_VM(csicam_session));
        for (size_t i = 0; i < CSICAM_OUT_BUFFERS; i++) {
            mp_obj_array_t *frame = MP_OBJ_TO_PTR(session->frames[i]);
            frame->len = 0;
            frame->items = NULL;
        }
        session->id = 0;
    }
    MP_STATE_VM(csicam_session) = MP_OBJ_NULL;
    MP_THREAD_GIL_EXIT();
    shut_down();
    MP_THREAD_GIL_ENTER();
}

static mp_obj_t csicam_session_del(mp_obj_t self_in) {
    csicam_session_obj_t *self = MP_OBJ_TO_PTR(self_in);
    if (self->id && self->id == s_open_id) {
        // Still open while the heap is swept (soft reset). The bytearrays
        // are swept with it: leave them alone.
        shut_down();
        MP_STATE_VM(csicam_session) = MP_OBJ_NULL;
    }
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_1(csicam_session_del_obj, csicam_session_del);

static const mp_rom_map_elem_t csicam_session_locals_table[] = {
    { MP_ROM_QSTR(MP_QSTR___del__), MP_ROM_PTR(&csicam_session_del_obj) },
};
static MP_DEFINE_CONST_DICT(csicam_session_locals, csicam_session_locals_table);

static MP_DEFINE_CONST_OBJ_TYPE(
    csicam_session_type,
    MP_QSTR_csicam_session,
    MP_TYPE_FLAG_NONE,
    locals_dict, &csicam_session_locals
    );

static void raise_error(int code) {
    if (code == CSICAM_ERR_NO_MEMORY) {
        mp_raise_msg(&mp_type_MemoryError, MP_ERROR_TEXT("csicam: out of memory"));
    } else if (code == CSICAM_ERR_BAD_SIZE) {
        mp_raise_ValueError(MP_ERROR_TEXT("csicam: bad frame size"));
    } else if (code == CSICAM_ERR_BUSY) {
        mp_raise_msg(&mp_type_OSError, MP_ERROR_TEXT("csicam: the camera task is stuck, reset the board"));
    } else {
        const char *msg = csicam_hw_last_error();
        mp_raise_msg_varg(&mp_type_OSError, MP_ERROR_TEXT("csicam: %s"), (msg && msg[0]) ? msg : "error");
    }
}

static mp_obj_t csicam_init(size_t n_args, const mp_obj_t *pos_args, mp_map_t *kw_args) {
    enum { ARG_i2c_port, ARG_width, ARG_height, ARG_grayscale, ARG_rotation };
    static const mp_arg_t allowed_args[] = {
        { MP_QSTR_i2c_port, MP_ARG_REQUIRED | MP_ARG_INT, {.u_int = 0} },
        { MP_QSTR_width, MP_ARG_REQUIRED | MP_ARG_INT, {.u_int = 0} },
        { MP_QSTR_height, MP_ARG_REQUIRED | MP_ARG_INT, {.u_int = 0} },
        { MP_QSTR_grayscale, MP_ARG_BOOL, {.u_bool = false} },
        { MP_QSTR_rotation, MP_ARG_INT, {.u_int = 0} },
    };
    mp_arg_val_t args[MP_ARRAY_SIZE(allowed_args)];
    mp_arg_parse_all(n_args, pos_args, kw_args, MP_ARRAY_SIZE(allowed_args), allowed_args, args);

    mp_int_t w = args[ARG_width].u_int;
    mp_int_t h = args[ARG_height].u_int;
    mp_int_t rot = args[ARG_rotation].u_int;
    if (w <= 0 || h <= 0) {
        mp_raise_ValueError(MP_ERROR_TEXT("csicam: bad frame size"));
    }
    if (rot != 0 && rot != 90 && rot != 180 && rot != 270) {
        mp_raise_ValueError(MP_ERROR_TEXT("csicam: rotation must be 0, 90, 180 or 270"));
    }

    close_all();

    // Everything that can raise MemoryError comes before the camera opens.
    csicam_session_obj_t *session = mp_obj_malloc_with_finaliser(csicam_session_obj_t, &csicam_session_type);
    session->id = 0;
    for (size_t i = 0; i < CSICAM_OUT_BUFFERS; i++) {
        session->frames[i] = MP_OBJ_NULL;
    }
    for (size_t i = 0; i < CSICAM_OUT_BUFFERS; i++) {
        session->frames[i] = mp_obj_new_bytearray_by_ref(0, NULL);
    }

    uint8_t *bufs[CSICAM_OUT_BUFFERS];
    size_t len = 0;
    int r;
    MP_THREAD_GIL_EXIT();
    if (!csicam_worker_stop()) {
        // A stuck task still reads the device: do not reopen it.
        r = CSICAM_ERR_BUSY;
    } else {
        r = csicam_hw_open((int)args[ARG_i2c_port].u_int, &s_info);
        if (r == CSICAM_OK) {
            r = csicam_worker_start(&s_info, (uint32_t)w, (uint32_t)h, args[ARG_grayscale].u_bool, (int)rot, bufs, &len);
            if (r != CSICAM_OK) {
                csicam_hw_close();
            }
        }
    }
    MP_THREAD_GIL_ENTER();
    if (r != CSICAM_OK) {
        raise_error(r);
    }

    for (size_t i = 0; i < CSICAM_OUT_BUFFERS; i++) {
        mp_obj_array_t *frame = MP_OBJ_TO_PTR(session->frames[i]);
        frame->items = bufs[i];
        frame->len = len;
    }
    if (++s_last_id == 0) {
        s_last_id = 1;
    }
    session->id = s_last_id;
    MP_STATE_VM(csicam_session) = MP_OBJ_FROM_PTR(session);
    s_open_id = session->id;
    s_last_frame_ms = (uint32_t)mp_hal_ticks_ms();

    mp_obj_t items[4] = {
        mp_obj_new_str(s_info.device, strlen(s_info.device)),
        MP_OBJ_NEW_SMALL_INT(s_info.sensor_pid),
        MP_OBJ_NEW_SMALL_INT(s_info.width),
        MP_OBJ_NEW_SMALL_INT(s_info.height),
    };
    return mp_obj_new_tuple(4, items);
}
static MP_DEFINE_CONST_FUN_OBJ_KW(csicam_init_obj, 3, csicam_init);

static mp_obj_t csicam_capture(void) {
    if (!s_open_id) {
        mp_raise_msg(&mp_type_OSError, MP_ERROR_TEXT("csicam: not initialised"));
    }
    bool fresh;
    int idx = csicam_worker_take(&fresh);
    uint32_t now = (uint32_t)mp_hal_ticks_ms();
    if (fresh && idx >= 0) {
        s_last_frame_ms = now;
        csicam_session_obj_t *session = MP_OBJ_TO_PTR(MP_STATE_VM(csicam_session));
        return session->frames[idx];
    }
    if ((uint32_t)(now - s_last_frame_ms) > CSICAM_STALL_MS) {
        mp_raise_msg(&mp_type_OSError, MP_ERROR_TEXT("csicam: no frame from the camera"));
    }
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_0(csicam_capture_obj, csicam_capture);

static mp_obj_t csicam_deinit(void) {
    close_all();
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_0(csicam_deinit_obj, csicam_deinit);

static mp_obj_t csicam_encode_jpeg(size_t n_args, const mp_obj_t *pos_args, mp_map_t *kw_args) {
    enum { ARG_buffer, ARG_width, ARG_height, ARG_grayscale, ARG_quality };
    static const mp_arg_t allowed_args[] = {
        { MP_QSTR_buffer, MP_ARG_REQUIRED | MP_ARG_OBJ, {.u_obj = MP_OBJ_NULL} },
        { MP_QSTR_width, MP_ARG_REQUIRED | MP_ARG_INT, {.u_int = 0} },
        { MP_QSTR_height, MP_ARG_REQUIRED | MP_ARG_INT, {.u_int = 0} },
        { MP_QSTR_grayscale, MP_ARG_BOOL, {.u_bool = false} },
        { MP_QSTR_quality, MP_ARG_INT, {.u_int = 85} },
    };
    mp_arg_val_t args[MP_ARRAY_SIZE(allowed_args)];
    mp_arg_parse_all(n_args, pos_args, kw_args, MP_ARRAY_SIZE(allowed_args), allowed_args, args);
    mp_buffer_info_t bufinfo;
    mp_get_buffer_raise(args[ARG_buffer].u_obj, &bufinfo, MP_BUFFER_READ);
    mp_int_t w = args[ARG_width].u_int;
    mp_int_t h = args[ARG_height].u_int;
    if (w <= 0 || h <= 0) {
        mp_raise_ValueError(MP_ERROR_TEXT("csicam: bad frame size"));
    }
    uint8_t *jpg = NULL;
    size_t jpg_len = 0;
    int r;
    MP_THREAD_GIL_EXIT();
    r = csicam_jpeg_encode(bufinfo.buf, bufinfo.len, (uint32_t)w, (uint32_t)h, args[ARG_grayscale].u_bool,
        (int)args[ARG_quality].u_int, &jpg, &jpg_len);
    MP_THREAD_GIL_ENTER();
    if (r == CSICAM_ERR_BAD_SIZE) {
        mp_raise_ValueError(MP_ERROR_TEXT("csicam: bad frame size, or buffer smaller than width x height"));
    } else if (r == CSICAM_ERR_NO_MEMORY) {
        mp_raise_msg(&mp_type_MemoryError, MP_ERROR_TEXT("csicam: no memory for JPEG encoding"));
    } else if (r != CSICAM_OK) {
        mp_raise_msg(&mp_type_OSError, MP_ERROR_TEXT("csicam: JPEG encoding failed"));
    }
    // The JPEG buffer is a C allocation: free it too when making the bytes
    // object runs out of memory.
    nlr_buf_t nlr;
    if (nlr_push(&nlr) == 0) {
        mp_obj_t result = mp_obj_new_bytes(jpg, jpg_len);
        nlr_pop();
        csicam_jpeg_free(jpg);
        return result;
    }
    csicam_jpeg_free(jpg);
    nlr_jump(nlr.ret_val);
}
static MP_DEFINE_CONST_FUN_OBJ_KW(csicam_encode_jpeg_obj, 3, csicam_encode_jpeg);

static mp_obj_t csicam_frames_count(void) {
    return mp_obj_new_int_from_uint(csicam_worker_frames());
}
static MP_DEFINE_CONST_FUN_OBJ_0(csicam_frames_obj, csicam_frames_count);

static mp_obj_t csicam_set_flip(mp_obj_t hmirror, mp_obj_t vflip) {
    csicam_worker_set_flip(mp_obj_is_true(hmirror), mp_obj_is_true(vflip));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_2(csicam_set_flip_obj, csicam_set_flip);

static const mp_rom_map_elem_t csicam_module_globals_table[] = {
    { MP_ROM_QSTR(MP_QSTR___name__), MP_ROM_QSTR(MP_QSTR_csicam) },
    { MP_ROM_QSTR(MP_QSTR_capture), MP_ROM_PTR(&csicam_capture_obj) },
    { MP_ROM_QSTR(MP_QSTR_deinit), MP_ROM_PTR(&csicam_deinit_obj) },
    { MP_ROM_QSTR(MP_QSTR_encode_jpeg), MP_ROM_PTR(&csicam_encode_jpeg_obj) },
    { MP_ROM_QSTR(MP_QSTR_frames), MP_ROM_PTR(&csicam_frames_obj) },
    { MP_ROM_QSTR(MP_QSTR_init), MP_ROM_PTR(&csicam_init_obj) },
    { MP_ROM_QSTR(MP_QSTR_set_flip), MP_ROM_PTR(&csicam_set_flip_obj) },
};
static MP_DEFINE_CONST_DICT(csicam_module_globals, csicam_module_globals_table);

const mp_obj_module_t csicam_module = {
    .base = { &mp_type_module },
    .globals = (mp_obj_dict_t *)&csicam_module_globals,
};

MP_REGISTER_MODULE(MP_QSTR_csicam, csicam_module);
