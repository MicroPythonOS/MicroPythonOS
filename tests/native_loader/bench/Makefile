MPY_DIR ?= $(abspath $(CURDIR)/../../../lvgl_micropython/lib/micropython)
SRC = $(MOD).c
LINK_RUNTIME = 1
CFLAGS_EXTRA += -O2
ARCHES = xtensawin
ifeq ($(ARCH),)
all:
	$(MAKE) -f Makefile ARCH=xtensawin MOD=bench_small BUILD=build_small MPY_DIR=$(MPY_DIR)
else
include $(MPY_DIR)/py/dynruntime.mk
endif