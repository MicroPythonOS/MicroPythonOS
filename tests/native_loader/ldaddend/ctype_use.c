#include "py/dynruntime.h"
#include <ctype.h>
static mp_obj_t get_ctype1(mp_obj_t c_obj) {
    int c = mp_obj_get_int(c_obj);
    return mp_obj_new_int(isalpha((unsigned char)c) ? 42 : 0);
}
static MP_DEFINE_CONST_FUN_OBJ_1(get_ctype1_obj, get_ctype1);
void ctype_use_init(void) {
    mp_store_global(MP_QSTR_get_ctype1, MP_OBJ_FROM_PTR(&get_ctype1_obj));
}
