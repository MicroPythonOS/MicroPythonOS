#include "py/dynruntime.h"
void ctype_init(void);
void ctype_use_init(void);
mp_obj_t mpy_init(mp_obj_fun_bc_t *self, size_t n_args, size_t n_kw, mp_obj_t *args) {
    MP_DYNRUNTIME_INIT_ENTRY
    ctype_init();
    ctype_use_init();
    MP_DYNRUNTIME_INIT_EXIT
}
