import sys
import logging
import time

import lvgl as lv

from mpos import Activity, DisplayMetrics, BuildInfo, DeviceInfo, FontManager, add_focus_highlight
import mpos
from mpos.number_format import NumberFormat

class About(Activity):

    logger = logging.getLogger(__file__)
    logger.setLevel(logging.DEBUG) # default is WARNING

    def onCreate(self):
        self._uptime_label = None
        self._timer = None
        wide = DisplayMetrics.width() >= 760
        large = DisplayMetrics.min_dimension() >= 480
        self._gap = 12 if large else 6
        self._header_font = FontManager.getFont(size=28 if large else 18, family="Montserrat")
        self._body_font = FontManager.getFont(size=20 if large else 14, family="Montserrat")
        screen = lv.obj()
        screen.set_style_border_width(0, lv.PART.MAIN)
        screen.set_flex_flow(lv.FLEX_FLOW.COLUMN)
        screen.set_style_pad_all(self._gap * 2 if large else self._gap, lv.PART.MAIN)
        screen.set_style_pad_row(self._gap, lv.PART.MAIN)
        screen.set_scroll_dir(lv.DIR.VER)

        # Logo
        banner = self._layout(screen, wide)
        banner.set_style_flex_cross_place(lv.FLEX_ALIGN.CENTER, lv.PART.MAIN)
        img = lv.image(banner)
        img.set_src("M:builtin/res/MicroPythonOS-logo-white-long-w296.png") # from the MPOS-logo repo
        img.set_blend_mode(lv.BLEND_MODE.DIFFERENCE)
        if DisplayMetrics.width() < 310:
            img.set_width(lv.pct(100))
            img.set_inner_align(lv.image.ALIGN.CENTER)
            img.set_scale((DisplayMetrics.width() - 2 * self._gap) * 256 // 296)

        # Basic OS info
        identity = self._layout(banner)
        if wide:
            identity.set_flex_grow(1)
        for text in (f"Release version: {BuildInfo.version.release}", f"Hardware ID: {DeviceInfo.hardware_id}"):
            label = self._add_label(identity, text)
            label.set_style_text_align(lv.TEXT_ALIGN.RIGHT if wide else lv.TEXT_ALIGN.CENTER, lv.PART.MAIN)

        overview = self._layout(screen, wide)
        system = self._panel(overview, wide)
        self._add_label(system, f"{lv.SYMBOL.HOME}  System", is_header=True)
        self._row(system, "API level", BuildInfo.version.api_level)
        self._row(system, "LVGL", f"{lv.version_major()}.{lv.version_minor()}.{lv.version_patch()}")
        self._row(system, "Platform", sys.platform)

        # Display info
        self._row(system, "Display", f"{DisplayMetrics.width()} x {DisplayMetrics.height()} px")
        self._row(system, "Density", f"{DisplayMetrics.dpi()} dpi")

        # System uptime
        self._uptime_label = self._row(system, "Uptime", self._get_uptime_str())

        # MicroPython and memory info
        import gc
        import micropython
        resources = self._panel(overview, wide)
        self._add_label(resources, f"{lv.SYMBOL.DRIVE}  Memory", is_header=True)
        used, free = gc.mem_alloc(), gc.mem_free()
        self._usage(resources, used, free, used + free)

        # Disk usage info
        self._add_disk_info(resources, "/")
        self._add_disk_info(resources, "/sdcard")

        # Platform info
        runtime = self._panel(screen)
        self._add_label(runtime, f"{lv.SYMBOL.FILE}  MicroPython", is_header=True)
        self._row(runtime, "Version", sys.version)
        self._row(runtime, "Implementation", sys.implementation)
        self._row(runtime, "Byte order", sys.byteorder)
        self._row(runtime, "Max integer", sys.maxsize)
        self._row(runtime, "Optimization", micropython.opt_level())
        self._row(runtime, "sys.path", sys.path)
        self._row(runtime, "mpos.__path__", mpos.__path__) # this will show .frozen if the /lib folder is frozen (prod build)

        # MPY version info
        self._add_label(runtime, f"{lv.SYMBOL.SETTINGS}  Binary MPY format", is_header=True)
        sys_mpy = sys.implementation._mpy
        self._row(runtime, "Version", sys_mpy & 0xff)
        self._row(runtime, "Sub-version", sys_mpy >> 8 & 3)
        arch = [None, "x86", "x64",
            "armv6", "armv6m", "armv7m", "armv7em", "armv7emsp", "armv7emdp",
            "xtensa", "xtensawin", "rv32imc", "rv64imc"][(sys_mpy >> 10) & 0x0F]
        flags = ""
        if arch:
            flags += "-march=" + arch
        if (sys_mpy >> 16) != 0:
            flags += " -march-flags=" + str(sys_mpy >> 16)
        if flags:
            self._row(runtime, "Flags", flags)

        # ESP32 hardware info
        if sys.platform == "esp32":
            hardware = self._panel(screen)
            self._add_label(hardware, f"{lv.SYMBOL.POWER}  ESP32 hardware", is_header=True)
            try:
                import esp32
                self._row(hardware, "Temperature", f"{esp32.mcu_temperature()} °C")
            except Exception as e:
                self.logger.warning(f"Could not get ESP32 hardware info: {e}")

            # Machine info
            try:
                if __debug__: self.logger.debug("Trying to find out additional board info, not available on every platform...")
                import machine
                self._row(hardware, "CPU clock", f"{machine.freq() // 1000000} MHz")
                # Format unique_id as MAC address (AA:BB:CC:DD:EE:FF)
                unique_id = machine.unique_id()
                mac_address = ':'.join(f'{b:02X}' for b in unique_id)
                self._row(hardware, "Device ID", mac_address)
                self._row(hardware, "Wake reason", machine.wake_reason())
                self._row(hardware, "Reset cause", machine.reset_cause())
            except Exception as e:
                error = f"Could not find machine info because: {e}\nIt's normal to get this error on desktop."
                self.logger.warning(error)
                self._add_label(screen, error)

            # Partition info (ESP32 only)
            try:
                from mpos.partitions import get_next_update_partition
                from esp32 import Partition
                current = Partition(Partition.RUNNING).info()
                try:
                    update = get_next_update_partition().info()
                except Exception as e:
                    self.logger.warning(f"Could not find update partition: {e}")
                    update = None
                self._add_partitions(screen, current, update)
            except Exception as e:
                self.logger.warning(f"Could not find partition info: {e}")
                self._add_label(screen, "Partition information unavailable")

        # Network info
        try:
            network = self._panel(screen)
            self._add_label(network, f"{lv.SYMBOL.WIFI}  Network", is_header=True)
            from mpos import WifiService
            ipv4_address = WifiService.get_ipv4_address() or "127.0.0.1"
            ipv4_netmask = WifiService.get_ipv4_netmask() or "255.255.255.0"
            ipv4_gateway = WifiService.get_ipv4_gateway() or ""
            self._row(network, "IPv4 address", ipv4_address)
            self._row(network, "IPv4 netmask", ipv4_netmask)
            self._row(network, "IPv4 gateway", ipv4_gateway or "-")
        except Exception as e:
            error = f"Could not find network info because: {e}"
            self.logger.warning(error)
            self._add_label(screen, error)

        # Freezefs info (production builds only)
        try:
            if __debug__: self.logger.debug("Trying to find out freezefs info")
            import freezefs_mount_builtin
            frozen = self._panel(screen)
            self._add_label(frozen, f"{lv.SYMBOL.DOWNLOAD}  Frozen filesystem", is_header=True)
            self._row(frozen, "Built", freezefs_mount_builtin.date_frozen)
            self._row(frozen, "Files & folders", freezefs_mount_builtin.files_folders)
            self._row(frozen, "Size", self._format_size(freezefs_mount_builtin.sum_size))
            self._row(frozen, "Version", freezefs_mount_builtin.version)
        except Exception as e:
            # This will throw an EEXIST exception if there is already a "/builtin" folder present
            # It will throw "no module named 'freezefs_mount_builtin'" if there is no frozen filesystem
            # It's possible that the user had a dev build with a non-frozen /buitin folder in the vfat storage partition,
            # and then they install a prod build (with OSUpdate) that then is unable to mount the freezefs into /builtin
            # BUT which will still have the frozen-inside /lib folder. So the user will be able to install apps into /builtin
            # but they will not be able to install libraries into /lib.
            error = f"Could not get freezefs_mount_builtin info because: {e}\nIt's normal to get an exception if the internal storage partition contains an overriding /builtin folder."
            self.logger.warning(error)
            self._add_label(screen, error)

        self.setContentView(screen)

    def onResume(self, screen):
        if self._timer is None:
            self._timer = lv.timer_create(self._update_uptime, 1000, None)

    def onPause(self, screen):
        if self._timer is not None:
            self._timer.delete()
            self._timer = None

    def _get_uptime_str(self):
        ms = time.ticks_ms()
        total_seconds = ms // 1000

        years = total_seconds // (365 * 24 * 3600)
        remaining = total_seconds % (365 * 24 * 3600)

        months = remaining // (30 * 24 * 3600)
        remaining %= (30 * 24 * 3600)

        days = remaining // (24 * 3600)
        remaining %= (24 * 3600)

        hours = remaining // 3600
        remaining %= 3600

        minutes = remaining // 60
        seconds = remaining % 60

        parts = []
        if years > 0:
            parts.append(f"{years}y, {months}mo, {days}d")
        elif months > 0:
            parts.append(f"{months}mo, {days}d")
        elif days > 0:
            parts.append(f"{days}d")

        parts.append(f"{hours:02d}:{minutes:02d}:{seconds:02d}")
        return " ".join(parts)

    def _update_uptime(self, event=None):
        if self._uptime_label is not None:
            self._uptime_label.set_text(self._get_uptime_str())

    def _layout(self, parent, horizontal=False):
        box = lv.obj(parent)
        box.remove_style_all()
        box.remove_flag(lv.obj.FLAG.SCROLLABLE)
        box.set_size(lv.pct(100), lv.SIZE_CONTENT)
        box.set_flex_flow(lv.FLEX_FLOW.ROW if horizontal else lv.FLEX_FLOW.COLUMN)
        box.set_style_pad_gap(self._gap, lv.PART.MAIN)
        return box

    def _panel(self, parent, share=False):
        panel = lv.obj(parent)
        panel.remove_flag(lv.obj.FLAG.SCROLLABLE)
        panel.set_size(lv.pct(100), lv.SIZE_CONTENT)
        panel.set_flex_flow(lv.FLEX_FLOW.COLUMN)
        panel.set_style_pad_all(self._gap * 3 // 2, lv.PART.MAIN)
        panel.set_style_pad_row(self._gap, lv.PART.MAIN)
        if share:
            panel.set_flex_grow(1)
        return panel

    def _add_label(self, parent, text, is_header=False):
        """Helper to create and add a label with text."""
        label = lv.label(parent)
        label.set_text(text)
        label.set_width(lv.pct(100))
        label.set_style_text_font(self._header_font if is_header else self._body_font, lv.PART.MAIN)
        # Make labels focusable to allow scroll on devices without touch screen
        label.add_flag(lv.obj.FLAG.SCROLL_ON_FOCUS)
        add_focus_highlight(label)
        return label

    def _row(self, parent, key, value):
        row = self._layout(parent, True)
        name = lv.label(row)
        name.set_text(key)
        name.set_width(lv.pct(37))
        name.set_style_max_width(216, lv.PART.MAIN)
        name.set_style_text_font(self._body_font, lv.PART.MAIN)
        name.set_style_text_opa(lv.OPA._80, lv.PART.MAIN)
        label = self._add_label(row, str(value))
        label.set_flex_grow(1)
        return label

    @staticmethod
    def _format_size(size):
        for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
            if size < 1024 or unit == "TiB":
                return NumberFormat.format_number(size, 2) + " " + unit
            size /= 1024

    def _usage(self, parent, used, free, total):
        percent = round(100 * used / total) if total else 0
        self._add_label(parent, f"{self._format_size(used)} of {self._format_size(total)} used")
        bar = lv.bar(parent)
        bar.set_size(lv.pct(100), self._gap)
        bar.set_value(percent, False)
        self._add_label(parent, f"{self._format_size(free)} free")

    def _add_partitions(self, parent, current, update):
        panel = self._panel(parent)
        self._add_label(panel, f"{lv.SYMBOL.SD_CARD}  Firmware partitions", is_header=True)
        diagram = self._layout(panel, True)
        diagram.set_style_pad_column(0, lv.PART.MAIN)
        total = current[3] + (update[3] if update else 0)
        for slot, title in ((current, "Running partition"), (update, "Next update")):
            if slot:
                kind, subtype, start, size, name, encrypted = slot
                segment = lv.label(diagram)
                segment.set_text(name)
                if slot is current:
                    segment.set_width(lv.pct(round(100 * size / total)))
                else:
                    segment.set_flex_grow(1)
                segment.set_style_text_font(self._body_font, lv.PART.MAIN)
                segment.set_style_text_align(lv.TEXT_ALIGN.CENTER, lv.PART.MAIN)
                segment.set_style_pad_ver(self._gap, lv.PART.MAIN)
                segment.set_style_radius(self._gap, lv.PART.MAIN)
                segment.set_style_bg_color(lv.theme_get_color_primary(None), lv.PART.MAIN)
                segment.set_style_bg_opa(lv.OPA._40 if slot is current else lv.OPA._10, lv.PART.MAIN)
                self._add_label(panel, f"{title}: {name}")
                self._row(panel, self._format_size(size), f"0x{start:X} - 0x{start + size - 1:X}")
                protection = "encrypted" if encrypted else "unencrypted"
                self._row(panel, "Type / subtype", f"{kind} / {subtype}, {protection}")
            else:
                self._add_label(panel, "Next update: unavailable")

    def _add_disk_info(self, screen, path):
        """Helper to add disk usage info for a given path."""
        import shutil
        try:
            usage = shutil.disk_usage(path)
            title = "Storage" if path == "/" else "SD card"
            self._add_label(screen, f"{lv.SYMBOL.SD_CARD}  {title}", is_header=True)
            self._usage(screen, usage.used, usage.free, usage.total)
        except Exception as e:
            self.logger.warning(f"About app could not get info on {path} filesystem: {e}")
