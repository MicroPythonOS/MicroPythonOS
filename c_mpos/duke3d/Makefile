MPY_DIR = ../../lvgl_micropython/lib/micropython/

# Duke Nukem 3D as a MicroPython native module (desktop).
#
#   make            -> module_x64.mpy
#
# The engine sources are rewritten into gen/ by tools/prepare.py first, because
# a native module has no data section and no static BSS (see that script). The
# flash-resident core build (build_duke_core.sh) keeps compiling the pristine
# sources: it has a real .data/.bss arena.
#
# MOD is the file name the app imports: module_<mpy-arch>.mpy, the name the
# installer selects from the manifest's "native" map.

CORE = \
	gen/duke_audio.c gen/duke_libc.c gen/duke_platform.c gen/lodepng.c \
	gen/sdl_event.c gen/sdl_input.c gen/sdl_system.c gen/sdl_video.c

# The engine's sound library (audiolib/), as prepare.py rewrote it.
AUDIO = \
	gen/dsl.c gen/fx_man.c gen/ll_man.c gen/multivoc.c gen/mv_mix.c \
	gen/mvreverb.c gen/nodpmi.c gen/pitch.c gen/user.c \
	gen/dbopl.c gen/gmtimbre.c gen/midifile.c gen/opl.c gen/opl_music.c \
	gen/oplplayer.c

GAME = \
	gen/Game/actors.c gen/Game/animlib.c gen/Game/config.c \
	gen/Game/console.c gen/Game/control.c gen/Game/cvar_defs.c \
	gen/Game/cvars.c gen/Game/dummy_audiolib.c gen/Game/game.c \
	gen/Game/gamedef.c gen/Game/global.c gen/Game/keyboard.c \
	gen/Game/menues.c gen/Game/player.c gen/Game/premap.c gen/Game/rts.c \
	gen/Game/scriplib.c gen/Game/sector.c gen/Game/sounds.c

ENGINE = \
	gen/Engine/cache.c gen/Engine/display.c gen/Engine/draw.c \
	gen/Engine/engine.c gen/Engine/filesystem.c \
	gen/Engine/fixedPoint_math.c gen/Engine/mmulti.c \
	gen/Engine/network.c gen/Engine/tiles.c

SRC = natmod.c natmod_libc.c natmod_net.c gen/duke_data_init.c \
	gen/mpos_printf.c gen/mpos_rv32_rt.c $(CORE) $(AUDIO) $(GAME) $(ENGINE)

LINK_RUNTIME = 1

ARCHES = x64 rv32imc

# ESP32-P4 (RISC-V) native module: the engine as a MicroPython native module,
# executed from PSRAM like the x64 one. It is compiled with the Espressif
# RISC-V toolchain (same ILP32F ABI as the P4 firmware), but linked against
# the Debian riscv64-unknown-elf toolchain's libgcc: the Espressif toolchain's
# libgcc is built non-PIC, which mpy_ld cannot relocate into a native module,
# while Debian's rv32imafc/ilp32f objects are PC-relative. libm is not linked
# (mpos_rv32_rt.c provides the only function the engine needs from it). Needs
# the gcc-riscv64-unknown-elf package (or point RISCV64_GCC at its gcc).
RISCV_BIN ?= $(HOME)/.espressif/tools/riscv32-esp-elf/esp-14.2.0_20260121/riscv32-esp-elf/bin
RISCV_CROSS = $(RISCV_BIN)/riscv32-esp-elf-
RISCV64_GCC ?= riscv64-unknown-elf-gcc
RISCV_LIBGCC ?= $(shell $(RISCV64_GCC) -march=rv32imafc -mabi=ilp32f --print-libgcc-file-name 2>/dev/null)
RV32_CFLAGS_ARCH = -march=rv32imafc_zicsr_zifencei -mabi=ilp32f -mno-relax -fpic -fno-common -U_FORTIFY_SOURCE
RV32_MAKE_ARGS = ARCH=rv32imc MOD=module_rv32imc BUILD=build_rv32imc \
	CROSS=$(RISCV_CROSS) CFLAGS_ARCH="$(RV32_CFLAGS_ARCH)" \
	MICROPY_FLOAT_IMPL=float USE_PICOLIBC=0 LIBM_PATH= LIBGCC_PATH=$(RISCV_LIBGCC)

# MPOS_CORE keeps the badge's bounds checks, its direct level start (no Logo
# intro) and its sound-off defaults; MPOS_NATMOD is only for shims that need to
# know the host is a Python module. main() is renamed so natmod.c can call the
# engine's start-up and then drive duke_run_frame() itself.
CFLAGS_EXTRA += -DMPOS_CORE -DMPOS_NATMOD -DLINUX -D_DEFAULT_SOURCE
CFLAGS_EXTRA += -Dmain=duke_engine_main
# -fno-builtin: the compiler otherwise rewrites memcpy/printf into glibc calls
# (or into each other) that a native module does not link.
CFLAGS_EXTRA += -fno-builtin -fno-jump-tables
# mpy_ld handles R_X86_64_GOTPCREL but not the linker-relaxable
# R_X86_64_GOTPCRELX (41); keep the assembler from emitting the relaxed form.
ifeq ($(ARCH),x64)
CFLAGS_EXTRA += -Wa,-mrelax-relocations=no
endif
CFLAGS_EXTRA += -Icore -Iengine/Game -Iengine/Engine -Iengine/SDL -Iaudiolib
CFLAGS_EXTRA += -Igen -I../doom -I../doom/core
# The engine is 1990s C and its warnings are not this build's gate; the host
# harness is where style is checked.
CFLAGS_EXTRA += -w -O2 -std=gnu99
ifeq ($(ARCH),rv32imc)
# The ESP32-P4 toolchain's GCC 14 makes these implicit-declaration diagnostics
# errors by default; build_duke_core.sh passes the same counter-flags.
CFLAGS_EXTRA += -Wno-error=implicit-function-declaration -Wno-error=implicit-int
CFLAGS_EXTRA += -Wno-error=int-conversion -Wno-error=incompatible-pointer-types
CFLAGS_EXTRA += -Wno-error=return-mismatch -Wno-error=pointer-sign
endif

.DEFAULT_GOAL := all

.PHONY: prepare
prepare:
	@python3 tools/prepare.py

ifeq ($(ARCH),)
.PHONY: all $(ARCHES) clean

all:
	$(MAKE) -f $(lastword $(MAKEFILE_LIST)) ARCH=x64 MOD=module_x64 BUILD=build_x64
	$(MAKE) -f $(lastword $(MAKEFILE_LIST)) rv32imc

rv32imc:
	@test -n "$(RISCV_LIBGCC)" || (echo "error: riscv64-unknown-elf-gcc not found; install gcc-riscv64-unknown-elf (its PC-relative libgcc links the ESP32-P4 native module)" >&2; exit 1)
	$(MAKE) -f $(lastword $(MAKEFILE_LIST)) $(RV32_MAKE_ARGS)

clean:
	rm -rf build_x64 build_rv32imc gen *.mpy .mpy_ld_cache

else
include $(MPY_DIR)/py/dynruntime.mk

# Everything compiles from the generated tree, so it has to exist first.
gen/%.c: prepare
	@:
$(CONFIG_H) $(SRC_O): | prepare
endif
