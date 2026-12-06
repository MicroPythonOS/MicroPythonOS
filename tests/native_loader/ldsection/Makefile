MPY_DIR ?= $(abspath $(CURDIR)/../../../lvgl_micropython/lib/micropython)
MOD = ldsection
SRC = main.c a.c b.c
LINK_RUNTIME = 1
CFLAGS_EXTRA += -O2
ARCHES = xtensawin
ifeq ($(ARCH),)
all:
	$(MAKE) -f Makefile ARCH=xtensawin MOD=ldsection BUILD=build_xtensawin MPY_DIR=$(MPY_DIR)
else
include $(MPY_DIR)/py/dynruntime.mk
endif