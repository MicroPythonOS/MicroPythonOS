// libm helper for the ESP32-P4 native module.
//
// The P4 toolchain's libm is newlib, whose archives are non-PIC and cannot be
// linked into a native module by mpy_ld. The engine only needs fabs() from
// libm, so it is implemented here with a sign-bit clear (no double arithmetic).
// Everything else comes from the Debian riscv64-unknown-elf libgcc, which is
// built PC-relative and mpy_ld can relocate.

#if defined(__riscv) && (__riscv_xlen == 32)

double fabs(double x) {
    union {
        double d;
        unsigned long long u;
    } v;
    v.d = x;
    v.u &= 0x7fffffffffffffffull;
    return v.d;
}

#endif
