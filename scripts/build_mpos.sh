#!/bin/bash

mydir=$(readlink -f "$0")
mydir=$(dirname "$mydir")
codebasedir=$(readlink -f "$mydir"/..) # build process needs absolute paths

disable_native_viper() {
	echo "Disabling @micropython.native/@micropython.viper for $target build..."
	# Walk through symlinked directories (e.g. lib/nostr -> micropython-nostr/nostr)
	# but skip files that are themselves symlinks: BSD/macOS sed -i.bak refuses
	# to edit symlink paths even when the target is a regular file.
	find -L "$1" -name '*.py' -type f -print0 | while IFS= read -r -d '' f; do
		if [ -L "$f" ]; then
			continue
		fi
		sed -i.bak -E 's/^([[:space:]]*)(@micropython\.(native|viper)[[:space:]]*)$/\1#\2/' "$f"
	done
	# Use rm instead of -delete because find still follows symlinks here.
	find -L "$1" -name '*.py.bak' -type f -exec rm -f {} +
}

restore_native_viper() {
	# Reverse of disable_native_viper: uncomment the decorators it commented
	# out, so a desktop/web build doesn't leave every native/viper-using file
	# in the working tree modified. Invoked via an EXIT trap so the restore
	# also runs when the build fails or is interrupted.
	echo "Restoring @micropython.native/@micropython.viper decorators..."
	find -L "$1" -name '*.py' -type f -print0 | while IFS= read -r -d '' f; do
		if [ -L "$f" ]; then
			continue
		fi
		sed -i.bak -E 's/^([[:space:]]*)#(@micropython\.(native|viper)[[:space:]]*)$/\1\2/' "$f"
	done
	find -L "$1" -name '*.py.bak' -type f -exec rm -f {} +
}

apply_patch() {
	# $1 = dir to patch in, $2 = patch file. Fails the build when a required
	# patch neither applies forward nor is already applied, instead of
	# silently shipping a build without it (see the _webterm output bridge
	# incident: `|| true` swallowed a failed unix_mphal.c patch and the
	# deployed web build had a dead stdout mirror).
	if patch -p1 --forward --batch -d "$1" --dry-run < "$2" >/dev/null 2>&1; then
		patch -p1 --forward --batch -d "$1" < "$2"
	elif patch -p1 --reverse --force -d "$1" --dry-run < "$2" >/dev/null 2>&1; then
		echo "Patch $2 already applied, skipping."
	else
		echo "FATAL: patch $2 does not apply in $1" >&2
		# A checkout that built this target before still has the previous
		# version of a patch that was updated in the repo, so neither direction
		# matches. Name the files to restore, otherwise the failure reads as a
		# broken patch file.
		_patch_files=$(grep '^+++ b/' "$2" 2>/dev/null | sed 's|^+++ b/||' | tr '\n' ' ')
		_patch_files=${_patch_files% }
		if git -C "$1" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
			echo "If an older version of this patch is already applied there, restore the files it touches and build again (this discards local edits to them):" >&2
			if [ -n "$_patch_files" ]; then
				echo "  git -C $1 checkout -- $_patch_files" >&2
			else
				echo "  git -C $1 checkout -- ." >&2
			fi
		fi
		exit 1
	fi
}

reset_web_port_changes() {
	# The web build applies web-port-only patches and copies web-only files into
	# the lvgl_micropython submodule.  These changes must not leak into esp32,
	# unix, or macOS builds, so restore the affected tracked files and remove
	# the web-only untracked files before building anything else.
	echo "Resetting web-port-only changes from lvgl_micropython submodule..."
	local lvgl_dir="$codebasedir"/lvgl_micropython
	local mp_dir="$lvgl_dir"/lib/micropython

	# Remove web-port-only untracked files/directories.
	rm -f "$lvgl_dir"/builder/web.py
	rm -rf "$lvgl_dir"/ext_mod/_webnet
	rm -rf "$lvgl_dir"/ext_mod/_webterm
	rm -rf "$lvgl_dir"/ext_mod/_webio

	# Remove stale patch reject files left by earlier failed/forward patch runs.
	rm -f "$lvgl_dir"/make.py.rej
	rm -f "$lvgl_dir"/ext_mod/lcd_bus/micropython.mk.rej
	rm -f "$lvgl_dir"/ext_mod/lcd_bus/sdl_bus/sdl_bus.h.rej

	# Restore tracked files touched by the web-port patches.
	if [ -e "$lvgl_dir"/.git ]; then
		git -C "$lvgl_dir" checkout -- \
			make.py \
			ext_mod/lcd_bus/micropython.mk \
			ext_mod/lcd_bus/sdl_bus/sdl_bus.h \
			2>/dev/null || true
	fi
	if [ -e "$mp_dir"/.git ]; then
		git -C "$mp_dir" checkout -- \
			ports/unix/gccollect.c \
			2>/dev/null || true
	fi
}

target="$1"
p4_rev3=0
if [ "$target" == "esp32p4-rev3" ]; then
	target=esp32p4
	p4_rev3=1
fi
buildtype="$2"

# USB host support is opt-in and ESP32-S3-only (needs USB OTG):
# ./scripts/build_mpos.sh esp32s3 --usb
usbhost=0
if [[ "$*" == *--usbdisplay* ]]; then
	echo "ERROR: --usbdisplay was renamed to --usb"
	exit 1
fi
if [[ " $* " == *" --usb "* ]]; then
	if [ "$target" == "esp32s3" ]; then
		usbhost=1
	else
		echo "WARNING: --usb is only supported for the esp32s3 target, ignoring it"
	fi
fi

# Full flash images get a preloaded filesystem (sample media plus a handful of
# apps that are normally installed from the AppStore). It is on by default for
# the ESP32-family targets that have room for it; --no-preload-fs (or
# MPOS_PRELOAD_FS=0) produces the old firmware-only image.
preload_fs=1
if [ "${MPOS_PRELOAD_FS:-1}" = "0" ] || [[ " $* " == *" --no-preload-fs "* ]]; then
	preload_fs=0
fi

if [ -z "$target" ]; then
    echo "Usage: $0 target"
    echo "Usage: $0 <esp32 or esp32-small or unix or macOS or web>"
    echo "Example: $0 unix"
    echo "Example: $0 macOS"
    echo "Example: $0 web"
    echo "Example: $0 esp32"
    echo "Example: $0 esp32-small"
    echo "Example: $0 esp32s3"
    echo "Example: $0 esp32s3 --usb (USB host support: display adapters + HID, ESP32-S3 USB host)"
    echo "Example: $0 esp32s3 --no-preload-fs (firmware-only image, no preloaded apps/sample media)"
    echo "Example: $0 esp32p4 (ESP32-P4 + ESP32-C6 Wi-Fi co-processor, e.g. Waveshare ESP32-P4-WIFI6-Touch-LCD boards)"
    echo "Example: $0 esp32p4-rev3 (the same boards with an ESP32-P4 of chip revision v3.x, which cannot run the esp32p4 image)"
    echo "Example: $0 esp32s3-quad (ESP32-S3 with quad PSRAM, e.g. M5Stack CoreS3 SE)"
    echo "Example: $0 unphone"
    echo "Example: $0 lilygo_t4"
    echo "Example: $0 clean"
	exit 1
fi


if [ "$target" == "clean" ]; then
	rm -rf "$mydir"/../lvgl_micropython/lib/micropython/ports/unix/build-standard/
	rm -rf "$mydir"/../lvgl_micropython/lib/micropython/ports/esp32/build-ESP32_GENERIC/
	rm -rf "$mydir"/../lvgl_micropython/lib/micropython/ports/esp32/build-ESP32_GENERIC_S3-SPIRAM_OCT/
	rm -rf "$mydir"/../lvgl_micropython/lib/micropython/ports/esp32/build-ESP32_GENERIC_S3/
	exit 0
fi

check_dangling_symlinks() {
	# A dangling symlink under internal_filesystem/lib is silently skipped by
	# the freezer, which produces a firmware that is missing modules (e.g.
	# nostr) without failing the build. Fail fast and tell the user how to fix
	# it. Apps under internal_filesystem/apps are symlinked to external repos
	# and are not frozen, so they are intentionally out of scope.
	local dangling
	dangling=$(find "$codebasedir/internal_filesystem/lib" -type l ! -exec test -e {} \; -print)
	if [ -n "$dangling" ]; then
		echo "FATAL: dangling symlink(s) in internal_filesystem/lib:" >&2
		while IFS= read -r link; do
			echo "  ${link#$codebasedir/} -> $(readlink "$link")" >&2
		done <<< "$dangling"
		echo "Initialize the git submodules before building:" >&2
		echo "    git submodule update --init --recursive" >&2
		exit 1
	fi
}

# This assumes all the git submodules have been checked out recursively
check_dangling_symlinks


echo "Fetch tags for lib/SDL, otherwise lvgl_micropython's make.py script can't checkout a specific tag..."
pushd "$codebasedir"/lvgl_micropython/lib/SDL
git fetch --unshallow origin 2>/dev/null # will give error if already done
# Or fetch all refs without unshallowing (keeps it shallow but adds refs)
git fetch origin 'refs/tags/*:refs/tags/*'
popd

idfile="$codebasedir"/lvgl_micropython/lib/micropython/ports/esp32/main/idf_component.yml
echo "Patching $idfile"...

# mDNS is disabled in the MicroPython port to save flash; drop the component so
# ESP-IDF does not build and link it.
sed -i '/^[[:space:]]*espressif\/mdns:/d' "$idfile"

echo "Check need to add esp32-camera to $idfile"
if ! grep esp32-camera "$idfile"; then
	echo "Adding esp32-camera to $idfile"
	echo "  mpos/esp32-camera:
    git: https://github.com/MicroPythonOS/esp32-camera" >> "$idfile"
else
	echo "No need to add esp32-camera to $idfile"
fi

echo "Check need to add adc_mic to $idfile"
if ! grep adc_mic "$idfile"; then
	echo "Adding adc_mic to $idfile"
        echo '  espressif/adc_mic: "*"' >> "$idfile"
else
	echo "No need to add adc_mic to $idfile"
fi

echo "Check need to add esp_new_jpeg to $idfile"
if ! grep esp_new_jpeg "$idfile"; then
	echo "Adding esp_new_jpeg to $idfile"
        echo '  espressif/esp_new_jpeg:
    rules:
      - if: "target in [esp32, esp32s2, esp32s3, esp32p4]"
    version: "*"' >> "$idfile"
else
	echo "No need to add esp_new_jpeg to $idfile"
fi

echo "Check need to add esp_video to $idfile"
if ! grep esp_video "$idfile"; then
	echo "Adding esp_video to $idfile"
        echo '  espressif/esp_video:
    rules:
      - if: "target == esp32p4"
    version: "2.6.0"' >> "$idfile"
else
	echo "No need to add esp_video to $idfile"
fi

echo "Resulting $idfile file:"
cat "$idfile"

echo "Check need to add lvgl_micropython manifest to micropython-camera-API's manifest..."
camani="$codebasedir"/micropython-camera-API/src/manifest.py
rellvglmani=../../lvgl_micropython/build/manifest.py
if grep -q '^include("/' "$camani"; then
	# Earlier builds appended an absolute include, which baked this checkout's
	# path into a tracked file. Drop it; manifest includes resolve relative to
	# the manifest doing the including.
	echo "Removing absolute manifest include from $camani"
	sed -i.bak '/^include("\//d' "$camani" && rm -f "$camani".bak
fi
if ! grep "$rellvglmani" "$camani"; then
	echo "Adding include(\"$rellvglmani\") to $camani"
	echo >> "$camani" # needs newline because file doesn't have newline at the end
	echo "include(\"$rellvglmani\") # workaround to prevent micropython-camera-API from overriding the lvgl_micropython manifest..." >> "$camani"
	echo "Resulting file:"
	cat "$camani"
else
	echo "No need to add include(\"$rellvglmani\") to $camani"
fi

echo "Check need to add asyncio..."
manifile="$codebasedir"/lvgl_micropython/lib/micropython/ports/unix/variants/manifest.py
if ! grep asyncio "$manifile"; then
	echo "Adding asyncio to $manifile"
	echo 'include("$(MPY_DIR)/extmod/asyncio") # needed to have asyncio, which is used by aiohttp, which has used by websockets' >> "$manifile"
	echo "Resulting file:"
	cat "$manifile"
else
	echo "No need to add asyncio to $manifile"
fi

echo "Installing customized font sources to lvgl_micropython/lib/lvgl"
if ! cp "$codebasedir"/lvgl_micropython/lib_lvgl_src_font/* "$codebasedir"/lvgl_micropython/lib/lvgl/src/font/ ; then
	echo "Could not install $codebasedir/lvgl_micropython/lib_lvgl_src_fonts/ so you probably need to update or re-clone the lvgl_micropython folder. See https://docs.micropythonos.com/os-development/"
	exit 1
fi
# Remove deprecated simsun CJK fonts from the LVGL source (replaced by source-han-sans-sc).
# They contain #warning directives that fail with -Werror on the unix port.
rm -f "$codebasedir"/lvgl_micropython/lib/lvgl/src/font/lv_font_simsun_14_cjk.c
rm -f "$codebasedir"/lvgl_micropython/lib/lvgl/src/font/lv_font_simsun_16_cjk.c

# unix and macOS builds need these symlinks because make.py doesn't handle USER_C_MODULE arguments for them:
echo "Symlinking secp256k1-embedded-ecdh for unix and macOS builds..."
ln -sf ../../secp256k1-embedded-ecdh "$codebasedir"/lvgl_micropython/ext_mod/secp256k1-embedded-ecdh
echo "Symlinking c_mpos for unix and macOS builds..."
ln -sf ../../c_mpos "$codebasedir"/lvgl_micropython/ext_mod/c_mpos
# The PCM sink for hosts without machine.I2S lives beside it; its .mk picks the
# backend (WebAudio through Emscripten's SDL2 on the web build, ALSA on Linux
# when a static libasound is available).
ln -sf ../../c_mpos/hosted_audio "$codebasedir"/lvgl_micropython/ext_mod/hosted_audio

echo "Applying lvgl_micropython esp32 uart repl enable/disable at runtime patch..."
apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/lvgl_micropython/esp32_uart_repl_runtime.patch

echo "Applying lvgl_micropython mpremote disable auto-soft-reset patch..."
apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/lvgl_micropython/mpremote_no_auto_soft_reset.patch

echo "Applying littlefs2e MicroPython glue patch..."
apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/patches/lfs2e_micropython.patch

echo "Copying littlefs2e sources from third_party/littlefs2e..."
"$mydir"/sync_littlefs2e.sh

echo "Applying littlefs2 block-sized cache patch..."
apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/patches/lfs2_cache_size.patch

# An engine that renders and simulates on the MicroPython task needs its own
# 48 KiB there (Duke); with the engine on a task of its own what is left on this
# stack is an LVGL pass, which needs 24 KiB (16 KiB leaves 32 bytes). See
# c_mpos/duke3d/PERFORMANCE.md for the measurements.
echo "Applying 24 KiB MicroPython task stack patch..."
apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/patches/micropython_task_stack_24k.patch

# On the ESP32-P4 the native games run on the MicroPython task itself (the
# ESP32-S3 gives them the core's 48 KiB worker task), and Duke's deepest path
# needs about 38 KiB, so the P4 board gets 48 KiB.
echo "Applying 48 KiB MicroPython task stack patch for ESP32-P4..."
apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/patches/micropython_task_stack_48k_p4.patch

# A native module's BSS/rodata has to be addressable with 32 bits for engines
# that keep pointers in 32-bit words (Duke3D's Build renderer). On x86_64 the
# unix port maps it below 4 GB and falls back to the heap when that fails.
echo "Applying natmod low-32-bit BSS patch..."
apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/patches/micropython_natmod_bss_low32.patch

# Xtensa natmod linker: section-symbol GOT entries must be per object, and
# R_XTENSA_32 addends must be honoured (e.g. newlib _ctype_+1).
echo "Applying Xtensa mpy_ld GOT fixes..."
apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/patches/mpy_ld_xtensa_got.patch
echo "Applying RISC-V mpy_ld .srodata support..."
apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/patches/mpy_ld_riscv_srodata.patch

echo "Applying lvgl_micropython/lib/lvgl bmp scaling fix patch..."
apply_patch "$codebasedir"/lvgl_micropython/lib/lvgl "$codebasedir"/lvgl_micropython/lib_lvgl_lv_bmp.c.patch

echo "Applying lvgl_micropython/lib/lvgl/src/libs/tjpgd scaling fix patch..."
apply_patch "$codebasedir"/lvgl_micropython/lib/lvgl "$codebasedir"/lvgl_micropython/lib_lvgl_src_libs_tjpgd_fix_scaling.patch

echo "Applying lvgl_micropython/lib/lvgl lodepng error-text guard patch..."
apply_patch "$codebasedir"/lvgl_micropython/lib/lvgl "$codebasedir"/lvgl_micropython/lib_lvgl_lodepng_no_error_text.patch

# USB host support: settle delay before the first hub-port reset,
# so slow-booting devices (DisplayLink needs 1-2s) are not wedged by an
# immediate reset. Inert without -DMPOS_USB_PORT_SETTLE_MS (only --usb
# builds define it), so all other builds are unaffected.
echo "Applying lib/esp-idf USB ext-port settle patch..."
apply_patch "$codebasedir"/lvgl_micropython/lib/esp-idf "$codebasedir"/patches/usb_ext_port_settle.patch

# USB host support: retry hub-port resets (see the
# CONFIG_USB_HOST_EXT_PORT_RESET_RECOVERY_DELAY_MS extra_config above
# for rationale). Scoped to --usb builds via
# MPOS_USB_PORT_SETTLE_MS, inert everywhere else.
echo "Applying lib/esp-idf USB ext-port retries patch..."
apply_patch "$codebasedir"/lvgl_micropython/lib/esp-idf "$codebasedir"/patches/usb_ext_port_retries.patch

# USB enumerator robustness: IDF's enum.c aborts the whole board on any
# "impossible" stage value (8 sites), but surprise removal racing an
# enumeration corrupts the single-thread stage (proven by identical
# abort() crash dumps at enum.c control_request_string on hub replug).
# Downgrade every site to log + cancel-device instead. Same repo
# patch-file convention as above; aborts in other usb/ files are left
# alone (none observed in the field).
echo "Applying lib/esp-idf USB enum no-abort patch..."
apply_patch "$codebasedir"/lvgl_micropython/lib/esp-idf "$codebasedir"/patches/usb_enum_no_abort.patch

# Dynamic USB host support: expose usb_phy_deinit() so the runtime
# host-activation path can delete the device-mode PHY before the host
# stack creates its own. Purely additive, inert everywhere else.
echo "Applying micropython USB PHY deinit patch..."
apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/patches/usb_phy_deinit.patch

# Dynamic USB host support: TinyUSB frees its DWC2 ISR handle on deinit
# without NULLing it, so a deinit→reinit cycle (host deactivate back to
# CDC) double-frees and crashes in esp_intr_disable. Guard + clear.
# The component is fetched at build time, so on a fresh checkout it may
# not exist yet, and fetching it again replaces a patched copy. The ESP32
# build below checks again after building (#352).
_tinyusb_dir="$codebasedir"/lvgl_micropython/lib/micropython/ports/esp32/managed_components/espressif__tinyusb
_tinyusb_dwc2="$_tinyusb_dir"/src/portable/synopsys/dwc2/dwc2_esp32.h
if [ -f "$_tinyusb_dwc2" ]; then
	echo "Applying tinyusb ISR double-free patch..."
	apply_patch "$_tinyusb_dir" "$codebasedir"/patches/tinyusb_isr_double_free.patch
else
	echo "tinyusb component not fetched yet; if the ESP32 build fetches it, the ISR patch is applied after that build and the firmware is built again."
fi

# ESP32-P4: esp_hosted queues a reply that arrives after its request timed
# out, and the next request takes it as its own, so from then on every
# request gets the reply of the one before it until the board restarts (seen
# when Bluetooth asks the C6 for its version during a Wi-Fi scan). The
# component is fetched at build time, like tinyusb above.
_esp_hosted_dir="$codebasedir"/lvgl_micropython/lib/micropython/ports/esp32/managed_components/espressif__esp_hosted
_esp_hosted_rpc="$_esp_hosted_dir"/host/drivers/rpc/core/rpc_core.c
if [ -f "$_esp_hosted_rpc" ]; then
	echo "Applying esp_hosted late RPC reply patch..."
	apply_patch "$_esp_hosted_dir" "$codebasedir"/patches/esp_hosted_late_rpc_reply.patch
	# Also: without internal RAM for a Wi-Fi packet or a request to the C6,
	# it writes to NULL, loses step with the C6 or waits forever. Apply this
	# one second, both patches change rpc_core.c.
	echo "Applying esp_hosted no DMA memory patch..."
	apply_patch "$_esp_hosted_dir" "$codebasedir"/patches/esp_hosted_no_dma_memory.patch
fi

# Fast emoji rendering: bake a codepoint range filter into lv_imgfont so
# non-emoji glyphs bail out in C without invoking the MicroPython path_cb.
# Pre-existence check so MPOS still builds against older pinned
# lvgl_micropython SHAs that don't ship this patch yet (FontManager.py
# degrades gracefully via try/except AttributeError when the setter is
# absent — see internal_filesystem/lib/mpos/ui/font_manager.py).
imgfont_patch="$codebasedir"/lvgl_micropython/imgfont_set_range.patch
if [ -f "$imgfont_patch" ]; then
	echo "Applying lvgl_micropython imgfont_set_range patch..."
	apply_patch "$codebasedir"/lvgl_micropython/lib/lvgl "$imgfont_patch"
fi

echo "Minifying and inlining HTML..."
pushd "$codebasedir"/webrepl/
python3 inline_minify_webrepl.py
result=$?
if [ $result -ne 0 ]; then
	echo "ERROR: webrepl/inline_minify_webrepl.py failed with exit code $result, webrepl won't work"
else
	mv webrepl_inlined_minified.html.gz ../internal_filesystem/builtin/html/
fi
popd

if [ "$target" == "unix" -o "$target" == "macOS" -o "$target" == "web" ]; then
	# Native/viper decorators generate Mach-O sections that break frozen bytecode
	# on macOS and are unsupported on some desktop architectures (e.g. arm64),
	# so disable them before freezing. In CI the unix/macOS build is run after
	# the esp32/esp32s3 builds, so those still get the optimized decorators.
	#
	# Native/viper decorators are unsupported by the WASM/native emitter used for
	# the web port, so disable them before freezing.
	disable_native_viper "$codebasedir/internal_filesystem"
	# The decorators are baked out of the frozen bytecode above; once the
	# build ends the source tree should go back to normal. EXIT trap covers
	# success, build failure, and CTRL-C — without this, every desktop/web
	# build left the native/viper-using files modified in git.
	trap 'restore_native_viper "$codebasedir/internal_filesystem"' EXIT
fi

if [ ! -f "$codebasedir"/lvgl_micropython/lib/micropython/mpy-cross/build/mpy-cross ]; then
	echo "Building mpy-cross first (needed for freezefs)..."
	make -j$(nproc) -C "$codebasedir"/lvgl_micropython/lib/micropython/mpy-cross
fi

echo "Refreshing freezefs..."
if [ "$target" == "esp32" -o "$target" == "esp32s3" -o "$target" == "esp32s3-quad" -o "$target" == "unphone" -o "$target" == "esp32-small" -o "$target" == "lilygo_t4" -o "$target" == "esp32p4" ]; then
	builtin_march="xtensawin"
	[ "$target" == "esp32p4" ] && builtin_march="rv32imc"  # ESP32-P4 is RISC-V
else
	case "$(uname -m)" in
		x86_64|i686|i386|armv6l|riscv64) builtin_march="host" ;;
		*) builtin_march="" ;;
	esac
fi
if [ -n "$builtin_march" ]; then
	"$codebasedir"/scripts/freezefs_mount_builtin.sh -march $builtin_march
else
	"$codebasedir"/scripts/freezefs_mount_builtin.sh
fi
if [ $? -ne 0 ]; then
	echo "scripts/freezefs_mount_builtin.sh -march $builtin_march failed, aborting!"
	exit 1
fi

# If this is not a web build, make sure no web-port-only modifications are
# still present in the lvgl_micropython submodule from a previous web build.
if [ "$target" != "web" ]; then
	reset_web_port_changes
fi

if [ "$target" == "esp32" -o "$target" == "esp32s3" -o "$target" == "esp32s3-quad" -o "$target" == "unphone" -o "$target" == "esp32-small" -o "$target" == "lilygo_t4" -o "$target" == "esp32p4" ]; then
	# Cleanup compiled .py files, otherwise if one from lib/ gets delected, the old .mpy might be used
	rm -r lvgl_micropython/lib/micropython/ports/esp32/build-ESP32_GENERIC-SPIRAM/frozen_mpy 2>/dev/null
	rm -r lvgl_micropython/lib/micropython/ports/esp32/build-ESP32_GENERIC_S3-SPIRAM_OCT/frozen_mpy 2>/dev/null
	rm -r lvgl_micropython/lib/micropython/ports/esp32/build-ESP32_GENERIC_S3/frozen_mpy 2>/dev/null
	rm -r lvgl_micropython/lib/micropython/ports/esp32/build-ESP32_GENERIC_P4-C6_WIFI/frozen_mpy 2>/dev/null

	echo "Applying lvgl_micropython esp32 inisetup warning patch..."
	apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/lvgl_micropython/esp32_inisetup_warn_and_format.patch
	echo "Applying lvgl_micropython esp32 inisetup readsize/progsize patch..."
	apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/lvgl_micropython/esp32_inisetup_readsize_progsize.patch
	echo "Applying lvgl_micropython esp32 network wlan country Japan patch..."
	apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/lvgl_micropython/network_wlan_country_japan.patch
	echo "Applying lvgl_micropython esp32 network wlan config country patch..."
	apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/lvgl_micropython/network_wlan_config_country.patch
	# Guarded: older pinned lvgl_micropython SHAs don't ship these patches yet.
	# Absolute USER_C_MODULES path in builder/esp32.py, so a build from a git
	# worktree whose lib/ is symlinked compiles its own ext_mod (applied in the
	# lvgl_micropython repo itself, like the SDL builder patch).
	usercmod_patch="$codebasedir"/lvgl_micropython/esp32_user_c_modules_abspath.patch
	if [ -f "$usercmod_patch" ]; then
		echo "Applying lvgl_micropython esp32 USER_C_MODULES absolute path patch..."
		apply_patch "$codebasedir"/lvgl_micropython "$usercmod_patch"
	fi
	# Frozen @micropython.native / viper code on RISC-V ESP32s (C3/C6/P4):
	# 4-byte aligned machine-code arrays assembled without relaxation, so no
	# function starts at an odd address (illegal instruction on first call).
	# No effect on Xtensa targets.
	riscv_native_patch="$codebasedir"/lvgl_micropython/esp32_riscv_frozen_native_align.patch
	if [ -f "$riscv_native_patch" ]; then
		echo "Applying lvgl_micropython esp32 RISC-V frozen native alignment patch..."
		apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$riscv_native_patch"
	fi

	# PSRAM executable native modules: scatter-gather MMU mapping + loader.
	echo "Applying lib/esp-idf MMU page-list mapping patch..."
	apply_patch "$codebasedir"/lvgl_micropython/lib/esp-idf "$codebasedir"/patches/esp_idf_mmu_map_pages.patch

	echo "Applying MicroPython PSRAM native-exec loader patch..."
	apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/patches/micropython_psram_native_exec.patch

	# ESP32-P4: the MIPI-CSI camera controls its sensor over the I2C bus that
	# touch and the audio codec share, through ESP-IDF's i2c_master driver, so
	# machine.I2C has to be built on i2c_master too. That is a property of the
	# board, not of the camera module.
	echo "Applying MicroPython ESP32-P4 new I2C driver patch..."
	apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/patches/micropython_p4_new_i2c_driver.patch

	# ESP32-P4: from esp_hosted 2.5.2 on, the ESP32-C6 co-processor keeps its
	# Bluetooth controller off until the host turns it on, which MicroPython
	# never does, so bluetooth.BLE().active(True) timed out. The patch turns
	# it on when the C6 firmware is 2.5.2 or newer. Only compiled in when
	# CONFIG_ESP_HOSTED_ENABLE_BT_NIMBLE is set (C6_WIFI variant).
	echo "Applying MicroPython esp_hosted Bluetooth controller patch..."
	apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/patches/micropython_hosted_bt_controller.patch
	# bluetooth.BLE().active(True) raises OSError instead of crashing the
	# board when ESP-IDF's nimble_port_init() fails (e.g. ESP_ERR_NO_MEM with
	# little internal RAM left). Backport of MicroPython b3d88cf210 (v1.28),
	# with the check widened from "< 0" to "!= 0": most esp_err_t codes,
	# ESP_ERR_NO_MEM included, are positive.
	echo "Applying MicroPython NimBLE init error patch..."
	apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/patches/micropython_nimble_init_error.patch
	echo "Applying MicroPython NimBLE start timeout teardown patch..."
	apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/patches/micropython_nimble_start_timeout_teardown.patch
	echo "Applying MicroPython NimBLE static-state patch (needed with ESP-IDF 5.5.5)..."
	apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/patches/micropython_nimble_static_state.patch

	# The TLS handshake held the GIL during its public key operations, so no
	# other Python thread ran for up to 0.3 s (1.3 s with a certificate
	# check) and playing audio dropped out. See issue #418.
	echo "Applying MicroPython TLS handshake without GIL patch..."
	apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/patches/micropython_tls_handshake_without_gil.patch

	# The Fri3d badge app slot is fixed at 3.5 MiB by the partition table
	# those boards share. ESP-IDF 5.5.5 plus the builtin apps leave no room
	# for the btree module (~21 KiB), and nothing in the OS or its apps uses
	# it (the web port disables it too), so the ESP32-S3 board does not build
	# it.
	echo "Applying MicroPython ESP32-S3 no-btree patch..."
	apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/patches/micropython_esp32s3_no_btree.patch
	# The classic ESP32 app slots are fixed as well, and have no room for it.
	echo "Applying MicroPython ESP32 no-btree patch..."
	apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/patches/micropython_esp32_no_btree.patch

	# mDNS responder and *.local query resolution cost ~21 KiB of flash. No OS
	# or app feature needs them, so both are disabled on ESP32 builds.
	echo "Applying MicroPython disable mDNS patch..."
	apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/patches/micropython_disable_mdns.patch

	# A blocking machine.I2S write held the GIL until its audio had played, up
	# to half a second at a time, so the screen froze while a sound played.
	echo "Applying MicroPython I2S write without GIL patch..."
	apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/patches/micropython_esp32_i2s_write_without_gil.patch

	# Synchronous lcd_bus.tx_color() waits for the display transfer-complete ISR
	# to set trans_done. A non-volatile bool lets the compiler read it once and
	# spin forever (the opt-size build turns the loop into a jump-to-self), and
	# a flag left set by an earlier async transfer can make the first sync call
	# return early. See #390.
	echo "Applying lcd_bus synchronous tx_color patch..."
	apply_patch "$codebasedir"/lvgl_micropython "$codebasedir"/patches/lcd_bus_trans_done_volatile.patch

	partition_size=3670016 # 3.5MiB is enough and is the maximum for the Fri3d 2024/2026 devices due to the partition table
	flash_size="16"
	otasupport="--ota"
	extra_configs=""
	if [ "$target" == "esp32" ]; then
		BOARD=ESP32_GENERIC
		BOARD_VARIANT=SPIRAM
		# Match partitions/esp32_16mb.csv: esp32 builds are ~65 KiB bigger
		# than esp32s3 builds, so the app slots are 0x390000 instead of the
		# badge's 3.5 MiB.
		partition_size=3735552
	elif [ "$target" == "esp32-small" ]; then
		# No PSRAM, so do not set SPIRAM-specific options
		BOARD=ESP32_GENERIC
		BOARD_VARIANT=
		partition_size=3737600 # esp32 builds are ~65 KiB bigger than esp32s3 builds
		flash_size="4"
		otasupport="" # too small for 2 OTA partitions + internal storage
	elif [ "$target" == "lilygo_t4" ]; then
		BOARD=ESP32_GENERIC
		BOARD_VARIANT=SPIRAM
		partition_size=3737600 # esp32 builds are ~65 KiB bigger than esp32s3 builds
		flash_size="4"
		otasupport="" # too small for 2 OTA partitions + internal storage
	elif [ "$target" == "esp32p4" ]; then
		# ESP32-P4 (RISC-V) with an ESP32-C6 Wi-Fi/BLE co-processor over SDIO
		# (esp_hosted + esp_wifi_remote, pulled in by MicroPython's C6_WIFI
		# variant). Boards so far ship 32 MB flash and 32 MB PSRAM, so the
		# app partitions get 4 MiB each instead of the 3.5 MiB legacy size.
		BOARD=ESP32_GENERIC_P4
		BOARD_VARIANT=C6_WIFI
		partition_size=4194304
		flash_size="32"
		# PSRAM at 200 MHz (ESP-IDF 5.5 still labels that speed experimental)
		# and the 256 KB L2 cache with 128-byte lines, as in Waveshare's and
		# Espressif's P4 display examples: the MIPI-DSI panel is scanned out
		# of PSRAM continuously (480x800 RGB565 at 60 Hz is 46 MB/s) and
		# MicroPython's default 20 MHz PSRAM clock cannot feed it.
		# Rev <3.0: from ESP-IDF 5.5.3 on this option defaults to n, which
		# builds a v3-only image and overrides MicroPython's own
		# CONFIG_ESP32P4_REV_MIN_0=y (sdkconfig.p4). ESP-IDF 5.5.1 does not
		# have the option yet, so it is ignored there.
		p4_revision_configs="CONFIG_ESP32P4_SELECTS_REV_LESS_V3=y"
		if [ "$p4_rev3" == "1" ]; then
			echo "Building the esp32p4 image for chip revision v3.x (v3.0 to v3.99)"
			p4_revision_configs="CONFIG_ESP32P4_SELECTS_REV_LESS_V3=n CONFIG_ESP32P4_REV_MIN_300=y"
		fi
		extra_configs="CONFIG_IDF_EXPERIMENTAL_FEATURES=y CONFIG_SPIRAM_SPEED_200M=y CONFIG_CACHE_L2_CACHE_256KB=y CONFIG_CACHE_L2_CACHE_LINE_128B=y CONFIG_SPIRAM_XIP_FROM_PSRAM=y $p4_revision_configs"
		extra_configs="$extra_configs CONFIG_CAMERA_OV5647=y CONFIG_ESP_VIDEO_ENABLE_ISP_PIPELINE_CONTROLLER=y CONFIG_ESP_VIDEO_ENABLE_DVP_VIDEO_DEVICE=n USER_C_MODULE=$codebasedir/c_mpos/csicam/micropython.cmake"
	else # esp32s3, esp32s3-quad or unphone
        if [ "$target" == "unphone" ]; then
            flash_size="8"
            otasupport="" # too small for 2 OTA partitions + internal storage
        fi
        BOARD=ESP32_GENERIC_S3
        BOARD_VARIANT=SPIRAM_OCT
        quad_configs=""
        if [ "$target" == "esp32s3-quad" ]; then
            # MicroPython's board without a variant has quad PSRAM. Octal PSRAM
            # takes GPIO33-37, which quad boards can use for other things.
            BOARD_VARIANT=
            # The 240 MHz setting comes with SPIRAM_OCT. The default is 160 MHz.
            quad_configs="CONFIG_ESP_DEFAULT_CPU_FREQ_MHZ_240=y"
        fi
        # These options disable hardware AES, SHA and MPI because they give warnings in QEMU: [AES] Error reading from GDMA buffer
        # There's a 25% https download speed penalty for this, but that's usually not the bottleneck.
        extra_configs="CONFIG_MBEDTLS_HARDWARE_AES=n CONFIG_MBEDTLS_HARDWARE_SHA=n CONFIG_MBEDTLS_HARDWARE_MPI=n CONFIG_LOG_MAXIMUM_EQUALS_DEFAULT=y CONFIG_ETH_ENABLED=n CONFIG_ETH_USE_SPI_ETHERNET=n CONFIG_ETH_SPI_ETHERNET_DM9051=n CONFIG_ETH_SPI_ETHERNET_W5500=n CONFIG_ETH_SPI_ETHERNET_KSZ8851SNL=n $quad_configs"
        # --py-freertos: add MicroPython FreeRTOS module to expose internals
        #extra_configs="$extra_configs --py-freertos"
        # Enable UART based REPL, in addition to the USB-CDC or JTAG REPL. Can be disabled with esp.uart_repl(False)
        extra_configs="$extra_configs --enable-uart-repl=y"
        if [ "$target" == "esp32s3" -o "$target" == "esp32s3-quad" ]; then
            extra_configs="$extra_configs CONFIG_BT_NIMBLE_MEM_ALLOC_MODE_EXTERNAL=y"
        fi
        if [ "$usbhost" == "1" ]; then
            # USB host (needs the adapter behind a USB hub to
            # enumerate: explicit IDF usb_host external-hub support, off by
            # default -> downstream devices never enumerate).
            # DEBOUNCE_DELAY 2000: root-port settle so a directly attached
            # slow-booting adapter is awake before its first reset (hub
            # downstream ports are covered by the ext-port settle patch).
            extra_configs="$extra_configs CONFIG_USB_HOST_HUBS_SUPPORTED=y CONFIG_USB_HOST_HUB_MULTI_LEVEL=y CONFIG_USB_HOST_DEBOUNCE_DELAY_MS=2000"
            # Retry hub-port resets (Linux parity for fast transients):
            # EXT_PORT_RESET_ATTEMPTS=3 retries a failed port reset instead
            # of permanently disabling the port after one CHECK_SHORT_DEV_DESC
            # failure. Covers the fast-transient window (TT/DWC glitches);
            # slow boots stay owned by the settle patch above plus the
            # watchdog's seconds-later retries, and exhaustion still lands
            # on the watchdog path. Implemented as a patch (not Kconfig):
            # the knob is invisible and needs IDF_EXPERIMENTAL_FEATURES,
            # which we don't want to enable tree-wide; the patch below is
            # scoped to --usb builds via MPOS_USB_PORT_SETTLE_MS.
            # RESET_RECOVERY_DELAY 100 (default 30, visible Kconfig):
            # per-attempt settle.
            extra_configs="$extra_configs CONFIG_USB_HOST_EXT_PORT_RESET_RECOVERY_DELAY_MS=100"
        fi
	fi

	if [ "$BOARD_VARIANT" == "SPIRAM" -o "$BOARD_VARIANT" == "SPIRAM_OCT" ]; then
		# Camera only works on boards configured with spiram, otherwise the build breaks
		extra_configs="$extra_configs USER_C_MODULE=$codebasedir/micropython-camera-API/src/micropython.cmake"
	fi

	# Partition table used for the final flash image (the builder's generated
	# table pads the preamble and puts ota_0 at 0x20000; partitions/ keeps the
	# badge's compact layout and the ~9 MB filesystem). The app and OTA images
	# are partition-offset independent, so building with the generated table
	# and merging with ours is safe.
	partition_csv=""
	if [ "$preload_fs" = "1" ]; then
		case "$target" in
			esp32s3|esp32s3-quad) partition_csv="$codebasedir/partitions/esp32s3_16mb_badge.csv" ;;
			esp32) partition_csv="$codebasedir/partitions/esp32_16mb.csv" ;;
			unphone) partition_csv="$codebasedir/partitions/esp32s3_8mb_unphone.csv" ;;
			esp32p4) partition_csv="$codebasedir/partitions/esp32p4_32mb.csv" ;;
			*)
				echo "NOTE: $target has no preloaded filesystem layout (flash is needed for the OS itself)."
				;;
		esac
	fi

	# Leave test-only mocks out of the firmware image to keep the fixed app
	# slots within budget; the test runner stages them on the device.
	export MPOS_LEAN_FROZEN=1
	manifest=$(readlink -f "$codebasedir"/manifests/manifest.py)
	frozenmanifest="FROZEN_MANIFEST=$manifest" # Comment this out if you want to make a build without any frozen files, just an empty MicroPython + whatever files you have on the internal storage
	echo "Note that you can also prevent the builtin filesystem from being mounted by umounting it and creating a builtin/ folder."
	pushd "$codebasedir"/lvgl_micropython/
	# MPOS_NO_CLEAN=1 skips the build-dir wipe for fast iteration when only
	# frozen .py files changed (ninja rebuilds incrementally). C/CMake/config
	# changes still need a clean build.
	if [ "${MPOS_NO_CLEAN:-0}" != "1" ]; then
		rm -rf lib/micropython/ports/esp32/build-$BOARD${BOARD_VARIANT:+-$BOARD_VARIANT}
	fi

	# For more info on the options, see https://github.com/lvgl-micropython/lvgl_micropython
	# --optimize-size: optimize for size
	# --ota: support Over-The-Air updates
	# --partition size: both OTA partitions are 4MB
	# --flash-size: total flash size is 16MB
	# --debug: enable debugging from ESP-IDF but makes copying files to it very slow so that's not added
	# --dual-core-threads: disabled GIL, run code on both CPUs
	# --task-stack-size={stack size in bytes}
	# CONFIG_* sets ESP-IDF options
	# listing processes on the esp32 still doesn't work because no esp32.vtask_list_threads() or something
	# CONFIG_FREERTOS_USE_TRACE_FACILITY=y
	# CONFIG_FREERTOS_VTASKLIST_INCLUDE_COREID=y
	# CONFIG_FREERTOS_GENERATE_RUN_TIME_STATS=y
	# CONFIG_ADC_MIC_TASK_CORE=1 because with the default (-1) it hangs the CPU
	# CONFIG_SPIRAM_XIP_FROM_PSRAM: load entire firmware into RAM to reduce SD vs PSRAM contention (recommended at https://github.com/MicroPythonOS/MicroPythonOS/issues/17)
	ccache_arg=""
	[ "${MPOS_CCACHE:-0}" = "1" ] && ccache_arg="--ccache"
	# USB host support (./build_mpos.sh esp32s3 --usb):
	# frees the S3 OTG peripheral for the IDF usb_host stack by disabling
	# MicroPython's TinyUSB device mode (USB-serial REPL goes away, console
	# remains over UART REPL / USB-Serial-JTAG). -DESP_PLATFORM is needed by
	# Pico_USB_Disp's platform detection in the QSTR pre-pass too (the real
	# compiles get it via the usermod INTERFACE definition).
	if [ "$usbhost" == "1" ]; then
		# P0 spike: keep TinyUSB compiled in so CDC is available by default.
		# Host mode activates at runtime via tud_deinit() + usb_host_install().
		export CFLAGS_EXTRA="-DESP_PLATFORM -DMPOS_USB_PORT_SETTLE_MS=2000"
		export MPOS_NO_USBDEV=1
		usb_usermod="USER_C_MODULE=$codebasedir/c_mpos/usb/micropython.cmake"
	else
		usb_usermod=""
	fi
	set -x
	# ESP-IDF features no MicroPythonOS board or app uses, dropped from every
	# ESP32-family image to keep the OTA app partitions from overflowing (the
	# native JPEG decoder alone costs ~75 KB):
	# - PPP (network.PPP): no board has a cellular modem or a serial PPP link
	# - DTLS: MicroPython's ssl module never speaks TLS over UDP
	# - TLS server side: nothing serves HTTPS; ssl stays fully functional as a
	#   client, client certificates included
	# - BLE 5 controller features (extended/periodic advertising, 2M/coded PHY):
	#   MicroPython's bluetooth module only does legacy advertising and scanning
	extra_configs="$extra_configs CONFIG_LWIP_PPP_SUPPORT=n CONFIG_LWIP_PPP_PAP_SUPPORT=n CONFIG_LWIP_PPP_CHAP_SUPPORT=n CONFIG_MBEDTLS_SSL_PROTO_DTLS=n CONFIG_MBEDTLS_TLS_SERVER_AND_CLIENT=n CONFIG_MBEDTLS_TLS_CLIENT_ONLY=y CONFIG_BT_NIMBLE_50_FEATURE_SUPPORT=n"
	# - IPv6: the one trim users could notice (sockets are IPv4 only afterwards);
	#   everything the OS and its apps talk to is reachable over IPv4, and it is
	#   worth ~23 KB of flash plus the neighbour-discovery tables in RAM
	extra_configs="$extra_configs CONFIG_LWIP_IPV6=n"
	# - mbedTLS features unused by MicroPython's TLS 1.2 client
	extra_configs="$extra_configs CONFIG_MBEDTLS_PKCS7_C=n CONFIG_MBEDTLS_PEM_WRITE_C=n CONFIG_MBEDTLS_X509_CRL_PARSE_C=n CONFIG_MBEDTLS_X509_CSR_PARSE_C=n CONFIG_MBEDTLS_SERVER_SSL_SESSION_TICKETS=n CONFIG_MBEDTLS_SSL_RENEGOTIATION=n CONFIG_MBEDTLS_FS_IO=n CONFIG_MBEDTLS_KEY_EXCHANGE_ECDH_ECDSA=n CONFIG_MBEDTLS_KEY_EXCHANGE_ECDH_RSA=n CONFIG_MBEDTLS_ECP_DP_SECP192R1_ENABLED=n CONFIG_MBEDTLS_ECP_DP_SECP224R1_ENABLED=n CONFIG_MBEDTLS_ECP_DP_SECP192K1_ENABLED=n CONFIG_MBEDTLS_ECP_DP_SECP224K1_ENABLED=n CONFIG_MBEDTLS_ECP_DP_SECP256K1_ENABLED=n CONFIG_MBEDTLS_ERROR_STRINGS=n"
	esp32_make() {
		python3 make.py $ccache_arg $otasupport --optimize-size --partition-size=$partition_size --flash-size=$flash_size esp32 BOARD=$BOARD BOARD_VARIANT=$BOARD_VARIANT \
			USER_C_MODULE="$codebasedir"/secp256k1-embedded-ecdh/micropython.cmake \
			USER_C_MODULE="$codebasedir"/c_mpos/micropython.cmake \
			$usb_usermod \
			CONFIG_ADC_MIC_TASK_CORE=1 \
			$extra_configs \
			"$frozenmanifest"
	}
	esp32_make
	build_status=$?
	# If this build fetched the tinyusb component (ESP32-S3 and P4 targets),
	# the ISR patch above was skipped or the patched copy was replaced. If
	# the patch isn't in the component now, apply it (apply_patch stops the
	# build if it doesn't fit) and build again, so the firmware has it
	# (#352). --force keeps patch from asking whether to apply it forward.
	_build_again=0
	if [ $build_status -eq 0 ] && [ -f "$_tinyusb_dwc2" ] &&
		! patch -p1 --reverse --force --dry-run -d "$_tinyusb_dir" < "$codebasedir"/patches/tinyusb_isr_double_free.patch >/dev/null 2>&1; then
		echo "Applying tinyusb ISR double-free patch to the fetched component and building again..."
		apply_patch "$_tinyusb_dir" "$codebasedir"/patches/tinyusb_isr_double_free.patch
		_build_again=1
	fi
	# Same for the esp_hosted component that the ESP32-P4 build fetches.
	if [ $build_status -eq 0 ] && [ -f "$_esp_hosted_rpc" ] &&
		! patch -p1 --reverse --force --dry-run -d "$_esp_hosted_dir" < "$codebasedir"/patches/esp_hosted_late_rpc_reply.patch >/dev/null 2>&1; then
		echo "Applying esp_hosted late RPC reply patch to the fetched component and building again..."
		apply_patch "$_esp_hosted_dir" "$codebasedir"/patches/esp_hosted_late_rpc_reply.patch
		_build_again=1
	fi
	if [ $build_status -eq 0 ] && [ -f "$_esp_hosted_rpc" ] &&
		! patch -p1 --reverse --force --dry-run -d "$_esp_hosted_dir" < "$codebasedir"/patches/esp_hosted_no_dma_memory.patch >/dev/null 2>&1; then
		echo "Applying esp_hosted no DMA memory patch to the fetched component and building again..."
		apply_patch "$_esp_hosted_dir" "$codebasedir"/patches/esp_hosted_no_dma_memory.patch
		_build_again=1
	fi
	if [ $_build_again -eq 1 ]; then
		esp32_make
		build_status=$?
	fi
    set +x
    unset CFLAGS_EXTRA
    unset MPOS_NO_USBDEV
	popd

	if [ $build_status -ne 0 ]; then
		echo "ERROR: $target build failed (make.py esp32 exit code $build_status)."
		exit $build_status
	fi

	# Report firmware size vs the OTA partition budget so headroom erosion is
	# visible on every build, not only when the esp-idf size check finally
	# fails at 0 bytes (see #268). Warn when less than 32 KiB remains.
	builddir=build-$BOARD
	[ -n "$BOARD_VARIANT" ] && builddir=build-$BOARD-$BOARD_VARIANT
	fwbin="$codebasedir"/lvgl_micropython/lib/micropython/ports/esp32/$builddir/micropython.bin
	if [ -f "$fwbin" ]; then
		fwsize=$(stat -f%z "$fwbin" 2>/dev/null || stat -c%s "$fwbin")
		headroom=$((partition_size - fwsize))
		echo ""
		echo "=== Firmware size check ($target) ==="
		echo "image:     $fwsize bytes"
		echo "partition: $partition_size bytes"
		echo "headroom:  $headroom bytes"
		if [ "$headroom" -lt 0 ]; then
			echo "ERROR: firmware exceeds the app partition by $((-headroom)) bytes!"
			exit 1
		elif [ "$headroom" -lt 32768 ]; then
			echo "WARNING: less than 32 KiB of partition headroom left!"
		fi
		echo "====================================="
	fi

	if [ -n "$partition_csv" ]; then
		preload_python="${MPOS_PRELOAD_PYTHON:-python3}"
		# The packer is not a Python module: it is the third_party/mklittlefs
		# submodule, which packs native cores as littlefs2e extents (so a
		# sideloaded engine needs no first-launch conversion).
		"$mydir"/build_mklittlefs.sh
		echo ""
		echo "=== Preloaded filesystem ($target) ==="
		"$preload_python" "$mydir"/preload_fs.py all \
			--build-dir "$codebasedir/lvgl_micropython/lib/micropython/ports/esp32/$builddir" \
			--partitions "$partition_csv" \
			--march "$builtin_march" \
			--target device \
			--work-dir "$codebasedir/tmp/preload/$target" \
			--cache-dir "$codebasedir/tmp/preload_cache"
		preload_status=$?
		if [ $preload_status -ne 0 ]; then
			echo "ERROR: preloaded filesystem failed; build with --no-preload-fs to skip it." >&2
			exit $preload_status
		fi
		echo "======================================"
	fi
elif [ "$target" == "unix" -o "$target" == "macOS" ]; then
	# Full cleanup: old .o from upstream MicroPython builds would cause link errors
	rm -rf ./lvgl_micropython/lib/micropython/ports/unix/build-standard/ 2>/dev/null

	if [ "$buildtype" == "coverage" ]; then
		rm -rf ./lvgl_micropython/lib/micropython/ports/unix/build-mpcov/ 2>/dev/null
		mpcov_dir="$codebasedir"/lvgl_micropython/lib/micropython/ports/unix/variants/mpcov
		mkdir -p "$mpcov_dir"
		cp "$codebasedir"/scripts/coverage_variant/mpconfigvariant.h "$mpcov_dir"/
		cp "$codebasedir"/scripts/coverage_variant/mpconfigvariant.mk "$mpcov_dir"/
		cp "$codebasedir"/scripts/coverage_variant/manifest.py "$mpcov_dir"/
	fi

	echo "Applying unix auto-import main patch..."
	apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/lvgl_micropython/unix_autoimport_main.patch

	# Desktop builds on architectures without a native emitter (e.g. macOS on
	# aarch64) can't compile @micropython.native/@micropython.viper decorators
	# in RUNTIME-loaded .py files (apps/, on-disk lib/): the compiler raises
	# "invalid micropython decorator". disable_native_viper only covers frozen
	# code. This patch makes the compiler fall back to bytecode instead.
	# Existence-guarded so MPOS still builds against older pinned
	# lvgl_micropython SHAs that don't ship the patch yet.
	native_fallback_patch="$codebasedir"/lvgl_micropython/unix_native_decorator_fallback.patch
	if [ -f "$native_fallback_patch" ]; then
		echo "Applying unix native-decorator bytecode fallback patch..."
		apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$native_fallback_patch"
	fi

	manifest=$(readlink -f "$codebasedir"/manifests/manifest.py)
	frozenmanifest="FROZEN_MANIFEST=$manifest"

	# Ensure WebREPL and dupterm are enabled for unix/macOS builds.
	mpconfig_unix="$codebasedir"/lvgl_micropython/lib/micropython/ports/unix/mpconfigport.h
	ensure_mpconfig_define() {
		local name="$1"
		if ! grep -q "$name" "$mpconfig_unix"; then
			echo "Enabling $name in $mpconfig_unix"
			python3 "$mydir"/ensure_mpconfig_define.py "$mpconfig_unix" "$name"
		else
			echo "$name already configured in $mpconfig_unix"
		fi
	}
	ensure_mpconfig_define MICROPY_PY_WEBREPL
	ensure_mpconfig_define MICROPY_PY_OS_DUPTERM

	# builder/unix.py force-checks-out SDL release-2.30.2, which no longer
	# compiles on macOS with current Xcode Command Line Tools (SDL_cocoawindow.m
	# messages the forward-declared SDLOpenGLContext when SDL_OPENGL is off;
	# recent clang makes that an error). SDL fixed it on the 2.32 line, so the
	# patch moves the checkout to release-2.32.8. Existence-guarded so MPOS
	# still builds against older pinned lvgl_micropython SHAs without it.
	sdl_patch="$codebasedir"/lvgl_micropython/unix_sdl_release_2_32_8.patch
	if [ -f "$sdl_patch" ]; then
		echo "Applying lvgl_micropython SDL release-2.32.8 checkout patch..."
		apply_patch "$codebasedir"/lvgl_micropython "$sdl_patch"
	fi

	# sdl2 has been removed from Homebrew in favor of sdl2-compat on some runners,
	# but the lvgl_micropython macOS builder still queries the sdl2 formula. Point
	# it at sdl2-compat so the brew info / LDFLAGS / CFLAGS discovery works.
	if [ "$target" == "macOS" ]; then
		macos_builder="$codebasedir"/lvgl_micropython/builder/macOS.py
		if [ -f "$macos_builder" ] && grep -q "brew_path, 'info', 'sdl2'" "$macos_builder" 2>/dev/null; then
			echo "Patching macOS builder for sdl2-compat..."
			sed -i.backup "s/brew_path, 'info', 'sdl2'/brew_path, 'info', 'sdl2-compat'/g" "$macos_builder"
		fi

		# Homebrew 7.0.5 and later changed the `brew info libffi` output that
		# the macOS builder parses for its compiler and linker flags, so the
		# patch gets the Homebrew prefix from `brew --prefix` instead.
		# Existence-guarded so MPOS still builds against older pinned
		# lvgl_micropython SHAs that don't ship it.
		brew_prefix_patch="$codebasedir"/lvgl_micropython/macos_brew_prefix.patch
		if [ -f "$brew_prefix_patch" ]; then
			echo "Applying lvgl_micropython macOS brew --prefix patch..."
			apply_patch "$codebasedir"/lvgl_micropython "$brew_prefix_patch"
		fi
	fi

	# Suppress warnings that newer Clang (17+) treats as errors on macOS.
	# GCC on Linux doesn't have -Wgnu-folding-constant so this must be skipped there.
	# -Wno-unknown-warning-option prevents Clang from erroring on GCC-only flag names
	# (e.g. -Wno-error=unterminated-string-initialization is GCC-only; Clang 21 rejects
	# it with -Werror,-Wunknown-warning-option which kills the build).
	unix_makefile="$codebasedir"/lvgl_micropython/lib/micropython/ports/unix/Makefile

	# Ensure the socket module is compiled into the unix binary. The web-port
	# patch removes modsocket.c from SRC_C; if those changes linger (or a clean
	# checkout ships the socket-less Makefile), restore it here.
	if grep -q '^[[:space:]]*modsocket\.c[[:space:]]*\\$' "$unix_makefile"; then
		echo "modsocket.c already present in $unix_makefile"
	else
		echo "Restoring modsocket.c in $unix_makefile"
		sed -i '/^[[:space:]]*fatfs_port\.c[[:space:]]*\\$/a\'$'\t''modsocket.c \\' "$unix_makefile"
	fi

	if [ "$(uname -s)" = "Darwin" ]; then
		echo "Temporarily suppressing Clang warnings for macOS build..."
		sed -i.backup 's/^CWARN = -Wall -Werror$/CWARN = -Wall -Werror -Wno-unknown-warning-option -Wno-error=gnu-folding-constant -Wno-error=missing-field-initializers -Wno-error=unterminated-string-initialization/' "$unix_makefile"
	fi

	# The desktop build is linked dynamically so the bundled SDL can carry its
	# ALSA backend (a static binary cannot link libasound, and a static alsa-lib
	# was measured unusable: config-parser spin, exclusive card access).
	echo "Applying lvgl_micropython unix dynamic-link patch..."
	apply_patch "$codebasedir"/lvgl_micropython "$codebasedir"/patches/unix_desktop_dynamic.patch

	# select.poll() crashed the desktop binary when a 5th socket was polled
	# together with an object that has no file descriptor, such as a TLS socket.
	# Only the unix port compiles this code (it keeps file descriptors in an
	# array for the system's poll()); ESP32 builds don't have it.
	echo "Applying unix poll patch for objects without a file descriptor..."
	apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/patches/micropython_poll_objects_without_fd.patch

	# If it's still running, kill it, otherwise "text file busy"
	pkill -9 -f /lvgl_micropy_unix
	# LV_CFLAGS are passed to USER_C_MODULES (compiler flags only, no linker flags)
	# STRIP= makes it so that debug symbols are kept
	pushd "$codebasedir"/lvgl_micropython/
	# USER_C_MODULE doesn't seem to work properly so there are symlinks in lvgl_micropython/extmod/
	# To avoid X11/Wayland being loaded dynamically at runtime, you can use: -DSDL_LOADSO=OFF
	# but then those need to be provided at compile time, or excluded by using: -DSDL_WAYLAND=OFF -DSDL_X11=OFF
	# -march=host tells mpy-cross to generate native code for the host arch.
	# Only supported on architectures where mpy-cross has a native emitter:
	# x86, x64, armv6 (no Thumb2), riscv64. On aarch64/other, skip it — the
	# viper/native decorators will still work (bytecode fallback).
	mpy_cross_arch=""
	case "$(uname -m)" in
		x86_64|i686|i386|armv6l|riscv64) mpy_cross_arch="host" ;;
	esac
	[ -n "$mpy_cross_arch" ] && mpy_cross_flags="-O3 -march=$mpy_cross_arch" || mpy_cross_flags="-O3"
	variant_arg=""
	if [ "$buildtype" == "coverage" ]; then
		variant_arg="VARIANT=mpcov"
	fi
	python3 make.py "$target" \
		$variant_arg \
		LV_CFLAGS="-g -O0 -ggdb" \
		STRIP= \
		DISPLAY=sdl_display \
		INDEV=sdl_pointer \
		SDL_FLAGS="-DSDL_OPENGL=OFF -DSDL_OPENGLES=OFF -DSDL_VULKAN=OFF -DSDL_KMSDRM=OFF -DSDL_IBUS=OFF -DSDL_DBUS=OFF -DSDL_ALSA=ON -DSDL_PULSEAUDIO=OFF -DSDL_SNDIO=OFF -DSDL_LIBSAMPLERATE=OFF" \
		MPY_CROSS_FLAGS="\"$mpy_cross_flags\"" \
		"$frozenmanifest"
	build_status=$?

	popd

	# Restore original Makefile CWARN (only if we patched it on macOS)
	if [ -f "$unix_makefile".backup ]; then
		echo "Restoring unix Makefile CWARN..."
		mv "$unix_makefile".backup "$unix_makefile"
	fi

	if [ $build_status -ne 0 ]; then
		echo "ERROR: $target build failed (make.py $target exit code $build_status)."
		exit $build_status
	fi
elif [ "$target" == "web" ]; then
	# WebAssembly / Emscripten build.
	# Reuses the unix port (LVGL + SDL display/indev drivers, frozen manifest,
	# ext_mod C modules) but compiles with emcc and links Emscripten's SDL2
	# port, producing web/micropython.{html,js,wasm,data}.

	# Make sure the Emscripten toolchain is available.
	if ! command -v emcc >/dev/null 2>&1; then
		for envsh in "$codebasedir"/../emsdk/emsdk_env.sh "$codebasedir"/../../emsdk/emsdk_env.sh; do
			if [ -f "$envsh" ]; then
				echo "Sourcing Emscripten env from $envsh"
				# shellcheck disable=SC1090
				source "$envsh"
				break
			fi
		done
	fi
	if ! command -v emcc >/dev/null 2>&1; then
		echo "ERROR: emcc not found. Activate the Emscripten SDK first:"
		echo "  source <path-to>/emsdk/emsdk_env.sh"
		exit 1
	fi
	echo "Using $(emcc --version | head -1)"

	# Full cleanup: stale native .o would not relink under emcc.
	rm -rf ./lvgl_micropython/lib/micropython/ports/unix/build-standard/ 2>/dev/null

	echo "Applying unix auto-import main patch..."
	apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$codebasedir"/lvgl_micropython/unix_autoimport_main.patch

	# Same native/viper-decorator bytecode fallback as the unix/macOS build:
	# the wasm build has no native emitter either, so runtime-loaded apps
	# using those decorators would fail to import in the browser.
	native_fallback_patch="$codebasedir"/lvgl_micropython/unix_native_decorator_fallback.patch
	if [ -f "$native_fallback_patch" ]; then
		echo "Applying unix native-decorator bytecode fallback patch..."
		apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$native_fallback_patch"
	fi

	# Apply the web-port modifications to the lvgl_micropython submodule. These
	# live in THIS (MicroPythonOS) repo under scripts/web_port/ so the entire web
	# port is reproducible from a clean submodule checkout without hand-editing
	# submodule sources. `patch --forward` makes re-application a no-op, and the
	# web.py copy is idempotent, so this is safe to run on every build.
	echo "Applying web-port changes to lvgl_micropython submodule..."
	web_port_dir="$mydir"/web_port
	# 1) Emscripten/WebAssembly build backend consumed by lvgl_micropython's make.py.
	cp "$web_port_dir"/web.py "$codebasedir"/lvgl_micropython/builder/web.py
	# 1b) Register the 'web' target in make.py (argparse choices + builder dispatch).
	apply_patch "$codebasedir"/lvgl_micropython "$web_port_dir"/make.py.patch
	# 1c) Gate lcd_bus SDL flags behind MPOS_WEB=1 so the web build uses Emscripten's
	#     bundled SDL2 (-sUSE_SDL=2) instead of linking a natively built SDL2.
	apply_patch "$codebasedir"/lvgl_micropython "$web_port_dir"/lcd_bus_micropython.mk.patch
	# 2) SDL bus struct-layout fix (32-bit/wasm indirect-call type safety).
	apply_patch "$codebasedir"/lvgl_micropython "$web_port_dir"/sdl_bus.h.patch
	# 3) Conservative-GC stack/register scan for wasm (fixes "memory access out of bounds").
	apply_patch "$codebasedir"/lvgl_micropython/lib/micropython "$web_port_dir"/gccollect.c.patch
	# 3b) NOTE: the stdout -> host mirror no longer patches unix_mphal.c. It is
	#     implemented with Emscripten's per-byte Module.stdout hook directly in
	#     web/shell.html (a tracked file), so it cannot silently disappear when a
	#     submodule patch fails to apply.
	# 4) _webnet native user C module (browser fetch() bridge for HTTP networking).
	#    Auto-discovered via USER_C_MODULES; only built when MPOS_WEB=1.
	mkdir -p "$codebasedir"/lvgl_micropython/ext_mod/_webnet
	cp "$web_port_dir"/ext_mod/_webnet/webnet.c "$codebasedir"/lvgl_micropython/ext_mod/_webnet/webnet.c
	cp "$web_port_dir"/ext_mod/_webnet/micropython.mk "$codebasedir"/lvgl_micropython/ext_mod/_webnet/micropython.mk
	# 5) _webterm native user C module (browser <-> MicroPython stdio byte bridge).
	#    Lets an external host (e.g. ViperIDE) drive the asyncio REPL like a serial
	#    device. Auto-discovered via USER_C_MODULES; only built when MPOS_WEB=1.
	mkdir -p "$codebasedir"/lvgl_micropython/ext_mod/_webterm
	cp "$web_port_dir"/ext_mod/_webterm/webterm.c "$codebasedir"/lvgl_micropython/ext_mod/_webterm/webterm.c
	cp "$web_port_dir"/ext_mod/_webterm/micropython.mk "$codebasedir"/lvgl_micropython/ext_mod/_webterm/micropython.mk
	# 6) _webio native user C module (browser badge-peripheral bridge): NeoPixel
	#    LED output to on-page dots + button/joystick input from the on-page
	#    D-pad and X/Y/A/B/MENU controls. Auto-discovered via USER_C_MODULES;
	#    only built when MPOS_WEB=1.
	mkdir -p "$codebasedir"/lvgl_micropython/ext_mod/_webio
	cp "$web_port_dir"/ext_mod/_webio/webio.c "$codebasedir"/lvgl_micropython/ext_mod/_webio/webio.c
	cp "$web_port_dir"/ext_mod/_webio/micropython.mk "$codebasedir"/lvgl_micropython/ext_mod/_webio/micropython.mk

	manifest=$(readlink -f "$codebasedir"/manifests/manifest.py)
	frozenmanifest="FROZEN_MANIFEST=$manifest"

	mkdir -p "$codebasedir"/web

	# The shell template is shared by every release; stamp the version from
	# BuildInfo so the sitebar cannot go stale.
	shell_file="$codebasedir"/tmp/web_shell.html
	mkdir -p "$codebasedir"/tmp
	if ! python3 "$mydir"/web_shell.py \
		"$codebasedir"/internal_filesystem/lib/mpos/build_info.py \
		"$codebasedir"/web/shell.html \
		"$shell_file"; then
		echo "ERROR: could not stamp the web shell with the OS version."
		exit 1
	fi
	staged_fs="$codebasedir"/web/.preload_internal_filesystem
	rm -rf "$staged_fs"
	mkdir -p "$staged_fs"

	# Browser packaging cannot include dangling symlinks. The development tree may
	# contain app symlinks that point to optional sibling repositories not present
	# in this workspace, so stage a copy and prune broken links first.
	if command -v rsync >/dev/null 2>&1; then
		rsync -a "$codebasedir"/internal_filesystem/ "$staged_fs"/
	else
		cp -a "$codebasedir"/internal_filesystem/. "$staged_fs"/
	fi
	# /apps and /data are packaged separately below (see the persistence split).
	rm -rf "$staged_fs"/apps "$staged_fs"/data
	rm -rf "$staged_fs"/prefs "$staged_fs"/sdcard "$staged_fs"/cache_audio "$staged_fs"/tests \
		"$staged_fs"/SDLPointer_2 "$staged_fs"/SDLPointer_3 "$staged_fs"/screenshot-*.bmp

	broken_links=$(find "$staged_fs" -type l ! -exec test -e {} \; -print)
	if [ -n "$broken_links" ]; then
		echo "Pruning dangling symlinks from staged internal_filesystem:"
		echo "$broken_links"
		find "$staged_fs" -type l ! -exec test -e {} \; -delete
	fi

	# Persistence split for the browser build (IDBFS / IndexedDB):
	#   - /data and /apps are mounted from IndexedDB at boot (see web/shell.html)
	#     so app preferences and user-installed apps survive page reloads.
	#   - Those two paths therefore must NOT be baked into the read-only preload
	#     package, or the preload would shadow/conflict with the IDBFS mounts.
	#   - The bundled demo apps still need to ship with the image, so they are
	#     packaged separately at /.bundled_apps and copied into the persistent
	#     /apps store once, on first boot (seedBundledApps() in shell.html).
	#
	# scripts/preload_fs.py is the single source of truth for what ships: the
	# same app list and sample data feed the device littlefs image.
	staged_bundled="$codebasedir"/web/.preload_stage
	rm -rf "$staged_bundled"
	python3 "$mydir"/preload_fs.py stage --out "$staged_bundled" \
		--target web \
		--cache-dir "$codebasedir/tmp/preload_cache"
	staged_bundled_apps="$staged_bundled"/apps
	staged_bundled_data="$staged_bundled"/data

	# The browser build disables native threading (MICROPY_PY_THREAD=0), so the
	# C builtin `_thread` module is absent. MicroPythonOS imports `_thread`
	# widely (TaskManager, threading.py, audio, wifi). Provide a web-only
	# cooperative shim on the staged filesystem so `import _thread` resolves
	# from lib/ (it is not present on real device builds). The shim runs thread
	# bodies as asyncio tasks on the event loop TaskManager already drives, and
	# treats locks as no-ops (a single-threaded cooperative scheduler cannot
	# have true lock contention).
	echo "Injecting web-only cooperative _thread shim into staged lib/..."
	cp "$web_port_dir"/staged_lib/_thread.py "$staged_fs"/lib/_thread.py

	# The browser build also disables native networking (MICROPY_PY_SOCKET=0),
	# so the C builtin `socket` module is absent. MicroPythonOS imports it for
	# the WebREPL/web server, which cannot use raw TCP sockets inside the
	# browser sandbox anyway. Provide a web-only stub so `import socket`
	# succeeds; any actual socket use raises a clear, catchable error instead
	# of crashing the import chain at boot.
	echo "Injecting web-only socket stub into staged lib/..."
	cp "$web_port_dir"/staged_lib/socket.py "$staged_fs"/lib/socket.py

	# Web-only REPL bridge. MicroPythonOS runs an asyncio REPL (aiorepl) that
	# reads sys.stdin, but the browser has no readable stdin, so the stock
	# aiorepl fails with EIO at boot. This staged override replaces aiorepl with
	# a drop-in that reads input from the `_webterm` JS bridge instead, so an
	# external host (e.g. ViperIDE/Fri3d-IDE) can drive the REPL like a serial
	# device. Output still goes through sys.stdout, which the web build mirrors
	# to the host via the Module.stdout hook in web/shell.html.
	# AIOReplService (device source, unchanged) imports aiorepl and calls
	# aiorepl.task(); on web that resolves to this override from lib/.
	echo "Injecting web-only aiorepl (REPL-over-_webterm) shim into staged lib/..."
	cp "$web_port_dir"/staged_lib/aiorepl.py "$staged_fs"/lib/aiorepl.py

	# Web-only badge peripheral emulation backed by the _webio native bridge:
	# - neopixel.py: drop-in NeoPixel that forwards packed RGB buffers to the
	#   on-page LED dots (mpos.lights works unchanged).
	# - web_expander.py: fake Fri3d 2026 expander whose digital/analog
	#   properties read the on-page joystick + X/Y/A/B/MENU button state, so
	#   the real Fri3d2026Expander indev driver runs unchanged.
	echo "Injecting web-only neopixel + web_expander shims into staged lib/..."
	cp "$web_port_dir"/staged_lib/neopixel.py "$staged_fs"/lib/neopixel.py
	cp "$web_port_dir"/staged_lib/web_expander.py "$staged_fs"/lib/web_expander.py

	# WebREPL/WebSocket rely on the native `_webrepl` and `websocket` C modules,
	# which are not built for web and which depend on raw sockets (unavailable
	# in the browser sandbox). The webserver code only instantiates these inside
	# connection handlers that never fire here (sockets are stubbed), so plain
	# import-satisfying stubs are sufficient to let the boot import chain
	# complete.
	echo "Injecting web-only _webrepl and websocket stubs into staged lib/..."
	cp "$web_port_dir"/staged_lib/_webrepl.py "$staged_fs"/lib/_webrepl.py
	cp "$web_port_dir"/staged_lib/websocket.py "$staged_fs"/lib/websocket.py

	# Web-only `aiohttp` shim backed by the _webnet native fetch() bridge.
	# Overwrites only __init__.py in the staged aiohttp package so the real
	# socket-based implementation (which cannot work in the browser) is shadowed
	# while leaving the device tree untouched. Provides the surface MPOS uses:
	# ClientSession + get/post/put/delete returning an async context manager with
	# .status, .headers (dict) and a streaming .content.read(n). WebSocket
	# (ws_connect) is not implemented here yet and raises a clear error.
	echo "Injecting web-only aiohttp (fetch) shim into staged lib/aiohttp/..."
	mkdir -p "$staged_fs"/lib/aiohttp
	cp "$web_port_dir"/staged_lib/aiohttp/__init__.py "$staged_fs"/lib/aiohttp/__init__.py

	# Web-only replacement for the frozen `task_handler` driver. The stock
	# driver in lvgl_micropython drives LVGL from a `machine.Timer` interrupt,
	# but `machine_timer.c` is removed from the web build (no native timers).
	# This shim keeps the exact same public API but drives LVGL from an asyncio
	# task instead, integrating with the asyncio loop that TaskManager.start()
	# runs via asyncio.run(). main.py does `sys.path.insert(0, "lib")`, so this
	# file (in /lib) shadows the frozen module.
	cp "$web_port_dir"/staged_lib/task_handler.py "$staged_fs"/lib/task_handler.py

	# Web-only `machine.Timer` replacement. The native timer (machine_timer.c)
	# is removed from the web build, but MicroPythonOS code (connectivity
	# manager, several apps via `from machine import Timer`) expects the
	# standard periodic/one-shot Timer API. This asyncio-backed implementation
	# provides the same surface and is injected into the native `machine`
	# module at boot (see the staged main.py patch below).
	cp "$web_port_dir"/staged_lib/_web_machine_timer.py "$staged_fs"/lib/_web_machine_timer.py
	cp "$web_port_dir"/staged_lib/_web_machine_pin.py "$staged_fs"/lib/_web_machine_pin.py
	cp "$web_port_dir"/staged_lib/_web_machine_hw.py "$staged_fs"/lib/_web_machine_hw.py

	# Inject machine.Timer into the native `machine` module at the very start of
	# boot, before any MicroPythonOS code runs. Patch the STAGED copy of main.py
	# only (never the source device file). Insert right after the
	# `sys.path.insert(0, "lib")` line so lib/ is importable.
	python3 "$web_port_dir"/inject_web_machine_timer.py "$staged_fs"/main.py

	# Emscripten link-time packaging: bundle internal_filesystem read-only into
	# the virtual FS at "/" (matching the on-device layout, where the internal
	# filesystem is the root). MicroPythonOS' frozen main.py does
	# `sys.path.insert(0, "lib")` and apps use root-relative paths like /apps and
	# /builtin, so the staged tree must live at the root for those to resolve.
	# The bundled demo apps are packaged separately at /.bundled_apps because
	# /apps is a persistent IDBFS mount (see web/shell.html); they are seeded
	# into /apps on first boot.
	export MPOS_WEB_LINK_FLAGS="--preload-file $staged_fs@/ --preload-file $staged_bundled_apps@/.bundled_apps --preload-file $staged_bundled_data@/.bundled_data --shell-file $shell_file"

	pushd "$codebasedir"/lvgl_micropython/
	set -x
	python3 make.py web \
		LV_CFLAGS="-O2" \
		STRIP= \
		DISPLAY=sdl_display \
		INDEV=sdl_pointer \
		MPY_CROSS_FLAGS="-O3" \
		"$frozenmanifest"
	build_status=$?
	set +x
	popd

	if [ $build_status -ne 0 ]; then
		echo "ERROR: web build failed (make.py web exit code $build_status)."
		exit $build_status
	fi

	# Collect canonical Emscripten artifacts into web/.
	for f in micropython.html micropython.js micropython.wasm micropython.data micropython.wasm.map; do
		if [ -f "$codebasedir/lvgl_micropython/build/$f" ]; then
			cp "$codebasedir/lvgl_micropython/build/$f" "$codebasedir/web/$f"
		fi
	done

	# Remove stale renamed wasm/js/data aliases from older builds.
	rm -f "$codebasedir/web/mpos.js" "$codebasedir/web/mpos.wasm" "$codebasedir/web/mpos.data" "$codebasedir/web/mpos.wasm.map"

	# Convenience entry points (served as the entry point and legacy URL).
	if [ -f "$codebasedir/web/micropython.html" ]; then
		cp "$codebasedir/web/micropython.html" "$codebasedir/web/index.html"
		cp "$codebasedir/web/micropython.html" "$codebasedir/web/mpos.html"
		echo "Web build complete. Artifacts in $codebasedir/web/"
		echo "Serve with: python3 -m http.server 8080 -d $codebasedir/web"
	else
		echo "Web build did not produce micropython.html — check the build log above."
	fi
else
	echo "invalid target $target"
	exit 1
fi

