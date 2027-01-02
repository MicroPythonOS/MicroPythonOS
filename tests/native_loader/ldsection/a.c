#include "py/dynruntime.h"
static const char *const names_a[] = {"A"};
static mp_obj_t get_a(void) {
    return mp_obj_new_str(names_a[0], 1);
}
static MP_DEFINE_CONST_FUN_OBJ_0(get_a_obj, get_a);
void a_init(void) {
    mp_store_global(MP_QSTR_get_a, MP_OBJ_FROM_PTR(&get_a_obj));
}
