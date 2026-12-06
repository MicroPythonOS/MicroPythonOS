MPY_DIR ?= $(abspath $(CURDIR)/../../../lvgl_micropython/lib/micropython)
MOD = ldaddend
SRC = main.c ctype_def.c ctype_use.c
LINK_RUNTIME = 1
CFLAGS_EXTRA += -O2
ARCHES = xtensawin
ifeq ($(ARCH),)
all:
	$(MAKE) -f Makefile ARCH=xtensawin MOD=ldaddend BUILD=build_xtensawin MPY_DIR=$(MPY_DIR)
else
include $(MPY_DIR)/py/dynruntime.mk
endif