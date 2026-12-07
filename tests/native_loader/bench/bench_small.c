#include "py/dynruntime.h"
#include <stdint.h>
static uint32_t f(uint32_t x) {
    x = x * 1103515245u + 12345u;
    x ^= x >> 13;
    x += 2654435761u;
    x = (x << 7) | (x >> 25);
    return x ^ 2246822519u;
}
static mp_obj_t bench(mp_obj_t iterations_obj) {
    uint32_t iterations = (uint32_t)mp_obj_get_int(iterations_obj);
    uint32_t x = 0x12345678;
    for (uint32_t i = 0; i < iterations; i++) {
        x = f(x);
    }
    return mp_obj_new_int_from_uint(x);
}
static MP_DEFINE_CONST_FUN_OBJ_1(bench_obj, bench);
mp_obj_t mpy_init(mp_obj_fun_bc_t *self, size_t n_args, size_t n_kw, mp_obj_t *args) {
    MP_DYNRUNTIME_INIT_ENTRY
    mp_store_global(MP_QSTR_bench_hot, MP_OBJ_FROM_PTR(&bench_obj));
    MP_DYNRUNTIME_INIT_EXIT
}
