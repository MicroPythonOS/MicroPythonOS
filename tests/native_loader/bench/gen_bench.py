import sys
from pathlib import Path
name = sys.argv[1]
n = int(sys.argv[2])
main = [' #include "py/dynruntime.h"'.strip(), '#include <stdint.h>',
        'extern uint32_t (* const fns[])(uint32_t);',
        f'''static mp_obj_t bench_spread(mp_obj_t iterations_obj) {{
    uint32_t iterations = (uint32_t)mp_obj_get_int(iterations_obj);
    uint32_t x = 0x12345678;
    for (uint32_t i = 0; i < iterations; i++) x = fns[i % {n}](x);
    return mp_obj_new_int_from_uint(x);
}}
static MP_DEFINE_CONST_FUN_OBJ_1(bench_spread_obj, bench_spread);
static mp_obj_t bench_hot(mp_obj_t iterations_obj) {{
    uint32_t iterations = (uint32_t)mp_obj_get_int(iterations_obj);
    uint32_t x = 0x12345678;
    for (uint32_t i = 0; i < iterations; i++) x = fns[0](x);
    return mp_obj_new_int_from_uint(x);
}}
static MP_DEFINE_CONST_FUN_OBJ_1(bench_hot_obj, bench_hot);
mp_obj_t mpy_init(mp_obj_fun_bc_t *self, size_t n_args, size_t n_kw, mp_obj_t *args) {{
    MP_DYNRUNTIME_INIT_ENTRY
    mp_store_global(MP_QSTR_bench_spread, MP_OBJ_FROM_PTR(&bench_spread_obj));
    mp_store_global(MP_QSTR_bench_hot, MP_OBJ_FROM_PTR(&bench_hot_obj));
    MP_DYNRUNTIME_INIT_EXIT
}}''']
parts = ['#include <stdint.h>', '#define NOINLINE __attribute__((noinline))']
for i in range(n):
    parts.append(f'static NOINLINE uint32_t f{i}(uint32_t x);')
parts.append('uint32_t (* const fns[])(uint32_t) = {')
for i in range(0, n, 16):
    parts.append('    ' + ', '.join(f'f{j}' for j in range(i, min(i + 16, n))) + ',')
parts.append('};')
for i in range(n):
    rot = i % 31 + 1
    shift = i % 7 + 3
    rounds = i % 5
    body = "\n".join("    x ^= x >> %d;" % shift for _ in range(rounds))
    parts.append(f'''static NOINLINE uint32_t f{i}(uint32_t x) {{
    x = x * 1103515245u + 12345u;
    x ^= x >> 13;
    x += 2654435761u;
{body}
    x = (x << {rot}) | (x >> {32-rot});
    return x ^ 2246822519u;
}}''')
Path(f'{name}_main.c').write_text('\n'.join(main))
Path(f'{name}_fns.c').write_text('\n'.join(parts))
