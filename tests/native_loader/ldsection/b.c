#include "py/dynruntime.h"
static const char *const names_b[] = {"B"};
static mp_obj_t get_b(void) {
    return mp_obj_new_str(names_b[0], 1);
}
static MP_DEFINE_CONST_FUN_OBJ_0(get_b_obj, get_b);
void b_init(void) {
    mp_store_global(MP_QSTR_get_b, MP_OBJ_FROM_PTR(&get_b_obj));
}
