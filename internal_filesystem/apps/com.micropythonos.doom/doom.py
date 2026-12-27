"""Doom: one activity, one engine per host.

The engine is doomgeneric, built twice because the two hosts need different
things from it:

* a badge gets the **flash-resident core** (``<soc>.xip``): the engine is
  linked for a fixed address, stored as a littlefs2e extent in the app
  directory and mapped from flash through the cache (``c_mpos/core_abi.h``), so
  a Doom-sized engine never has to fit in executable RAM (~7 KB on an S3);
* a desktop gets the **native module** (``module_<arch>.mpy``), an ordinary
  MicroPython module, because there is no MMU window to map a flash partition
  into and the blob is Xtensa code anyway.

Both adapters below are the same seven-method shape (``surface_size``,
``start``, ``tick``, ``key``, ``resume``, ``pause``, ``stop`` plus a ``quit``
flag), so everything above them is shared: ``mpos.ui.native_activity`` owns the
surface, the pacing, the labels and the frame loop, and this file is the game's
own business - which engine, which WAD, which controls.

The WAD ships deflated (``doom1.wad.zip``) and is inflated into a host buffer at
launch - never written to storage. The core reads it through the host's file
callbacks, the native module reads it from memory, and the buffer is freed
when the session ends so the core's zone gets that heap back.

Controls - touch (any touch panel). Hold the device sideways while playing:
the left thumb gets a joystick and the right thumb three bands.

    left half       joystick: drag left/right to turn, up/down to walk
    right, bottom   fire (hold to keep shooting)
    right, middle   use / open
    right, top      menu / back (hold it for the licenses)

Controls - keyboard, mouse and badge buttons:

    arrows / joystick   turn and walk
    Enter / A           use / open doors, and select in menus
    B or space          fire, and select in menus (the same button does both,
                        as on a console pad)
    Y                   Doom's menu
    Esc                 back to the launcher - the OS takes this one before
                        Doom sees it (on a badge that is the X button)
"""

import logging
import os
import sys
import time

import lvgl as lv

from mpos import DisplayMetrics
from mpos.ui.input_manager import InputManager
from mpos.ui.native_activity import (
    NativeActivity, TOUCH_EVENTS, surface_for_display)
from mpos.ui.native_assets import (
    absolute, asset_buffer, free_asset_buffer, prefs_directory)
from mpos.ui.native_input import MenuSwipe, ThumbZones
from doom_overlay import TouchOverlay

try:
    # The host's platform keys (mpos.platform): which engine file this firmware
    # installs. A firmware before it cannot run a multi-platform package.
    from mpos import platform as mpos_platform
except ImportError:
    mpos_platform = None

try:
    from mpos import extent
except ImportError:
    extent = None

try:
    from mpos import zipasset
except ImportError:
    zipasset = None

logger = logging.getLogger(__name__)

GAME_WIDTH = 320
GAME_HEIGHT = 200

# The partition the core loader reads the extent from. The app's extent lives
# in the littlefs partition, not in a dedicated core partition.
CORE_PARTITION = "vfs"

# Doom's own tic rate is 35, and the present is what limits a full-screen frame
# to ~30fps on the badge.
TARGET_FPS = 35

# The native module wants a zone heap. Three MB is what the flash core asks for
# too, and on a badge it has to fit beside LVGL's buffers: a 4 MB block is not
# available after an engine session, so the module refused to start.
ZONE_MB = 3

# The core's mixer rate (core_sound.c), which is Doom's own 11025 Hz.
SAMPLE_RATE = 11025

# Doom's own key codes (doomkeys.h), not ASCII. Both engines take these.
KEY_LEFT = 0xAC
KEY_RIGHT = 0xAE
KEY_UP = 0xAD
KEY_DOWN = 0xAF
KEY_USE = 0xA2
KEY_FIRE = 0xA3
KEY_ENTER = 13
KEY_ESCAPE = 27

# The button a pad without a fire key of its own acts with (see
# Doom._action_key), best first. A pad that can send one of FIRE_KEYS already
# has a fire button - the fri3d badges send "B" - so its use button keeps its
# documented meaning, and its menu button keeps opening the menu.
ACTION_KEYS = (lv.KEY.ENTER, lv.KEY.ESC, lv.KEY.NEXT, lv.KEY.PREV)
FIRE_KEYS = (ord("B"), ord("b"), ord(" "))

HINT_TEXT = "Hold sideways: the outlined areas are touch controls"
# The zone map is a hint, not chrome: it is shown at start and whenever the
# menu opens, then hidden so a heavy frame keeps its whole refresh slot.
TOUCH_HINT_MS = 6000
# Which execution path is running is the point of a demo image, so it is named
# on screen for a few seconds before the controls hint takes over.
ENGINE_HINT_MS = 3000
# Holding the menu band instead of tapping it opens the licenses screen.
LICENSE_HOLD_MS = 600
# How often the panel is polled between frames while a menu is open. The
# touch driver is read by LVGL every LV_DEF_REFR_PERIOD (33 ms); polling the
# same cache faster than the frame loop (about 55 ms in game) means a swipe
# that is in the cache for only one driver read is still seen.
MENU_POLL_MS = 20
# The demo's tuned scroll step. The badge firmware's frozen framework may
# still have the older default, so the app does not rely on it.
MENU_SWIPE_STEP = 32

WAD_ZIP_NAME = "doom1.wad.zip"
APP_NAME = "com.micropythonos.doom"


def _app_directory():
    path = globals().get("__file__")
    if path and "/" in path:
        return path.rsplit("/", 1)[0]
    return "apps/" + APP_NAME


WAD_CANDIDATES = (
    "/sdcard/doom1.wad",
    "/sdcard/doom/doom1.wad",
    "/roms/doom/doom1.wad",
    "/doom1.wad",
    "doom1.wad",
    _app_directory() + "/doom1.wad",
)

# The two engine kinds, in the order the demo chooser offers them.
ENGINE_KINDS = ("core", "natmod")
ENGINE_LABELS = {"core": "Flash XIP", "natmod": "PSRAM natmod"}


def _engine_kind(name):
    """``core`` for a flash-resident core, ``natmod`` for a native module."""
    if name.endswith(".xip"):
        return "core"
    if name.startswith("module_") and name.endswith(".mpy"):
        return "natmod"
    return None


def _engine_files():
    """(kind, path, name) for the engines this host installs and has present."""
    directory = absolute(_app_directory())
    files = []
    for name in mpos_platform.engine_names():
        kind = _engine_kind(name)
        if kind is None:
            continue
        path = directory + "/" + name
        try:
            open(path, "rb").close()
        except OSError:
            continue
        files.append((kind, path, name))
    return files


def available_engines():
    """The engine kinds installed next to the app, in the platform's order."""
    if mpos_platform is None:
        return []
    return [kind for kind, _path, _name in _engine_files()]


def find_engine(preferred=None):
    """(path, file name) of the installed engine, or a RuntimeError saying why.

    ``preferred`` is ``None`` for the platform default, or ``"core"`` /
    ``"natmod"`` to demand that kind. A requested kind is never replaced by the
    other one: a demo that asked for the PSRAM engine must hear that it is
    missing, not quietly run the flash one.
    """
    if mpos_platform is None:
        raise RuntimeError(
            "Doom needs a newer MicroPythonOS (mpos.platform is missing)")
    if preferred is not None and preferred not in ENGINE_KINDS:
        raise RuntimeError(
            "unknown Doom engine '%s'; use %s"
            % (preferred, " or ".join(ENGINE_KINDS)))
    for kind, path, name in _engine_files():
        if preferred is None or kind == preferred:
            return path, name
    if preferred is not None:
        raise RuntimeError(
            "Doom's %s engine (%s) is not installed; reinstall Doom"
            % (ENGINE_LABELS[preferred], ", ".join(
                name for name in mpos_platform.engine_names()
                if _engine_kind(name) == preferred) or preferred))
    raise RuntimeError(
        "Doom's engine (%s) is not installed; reinstall Doom"
        % (", ".join(mpos_platform.engine_names()),))


def find_wad(intent=None):
    """First WAD that exists, as an absolute path, or None."""
    if intent is not None:
        try:
            extra = intent.extras.get("wad") if hasattr(intent, "extras") else None
        except Exception:
            extra = None
        if extra:
            return absolute(extra)
    for path in WAD_CANDIDATES:
        if path.startswith("/sdcard/"):
            try:
                from mpos import SDCardManager
                if not SDCardManager.mounted:
                    continue
            except Exception:
                continue
        try:
            open(absolute(path), "rb").close()
            return absolute(path)
        except Exception:
            continue
    return None


class _WadSource:
    """The WAD the engine reads: a real file, or a buffer served by the host.

    The core's file callbacks are answered from ``buffer`` when it is set, so
    the engine reads the WAD from PSRAM; ``name`` is the path it asks for. The
    native module has no callbacks and always needs ``path``.
    """

    def __init__(self, name, size, path=None, buffer=None):
        self.name = name
        self.size = size
        self.path = path
        self.buffer = buffer

    def read_into(self, offset, into):
        """Serve ``into`` from the buffer; returns the byte count."""
        if offset < 0 or offset >= self.size:
            return 0
        count = self.size - offset
        if count > len(into):
            count = len(into)
        into[:count] = self.buffer[offset:offset + count]
        return count


def _wad_source_from_file(path):
    try:
        size = os.stat(path)[6]
    except OSError:
        return None
    return _WadSource(path, size, path=path)


def _wad_zip():
    path = absolute(_app_directory() + "/" + WAD_ZIP_NAME)
    try:
        open(path, "rb").close()
    except OSError:
        return None
    return path


# The core's engine asks for a 3 MiB zone (`c_mpos/doom/core/doom_core.c`), and
# its libc's exit() only records the request instead of unwinding, so a failed
# allocation makes I_Error recurse until the stack dies and the badge resets.
# Refuse the launch here instead. Below the preferred size the engine can still
# fall back, but a block this small means something else is holding PSRAM.
ZONE_BYTES = 3 * 1024 * 1024


def _largest_free_block():
    """The biggest free block on the C heap (``None`` when unknown)."""
    try:
        import esp32
    except ImportError:
        return None
    try:
        largest = 0
        for entry in esp32.idf_heap_info(esp32.HEAP_DATA):
            # (total, free, largest_free, ...); small entries are internal RAM.
            if entry[0] > 1024 * 1024 and entry[2] > largest:
                largest = entry[2]
        return largest or None
    except Exception:
        return None


def _require_ram(size):
    """Refuse a launch that cannot fit, before the allocator fails mid-way."""
    needed = size + ZONE_BYTES
    largest = _largest_free_block()
    if largest is not None:
        if largest < needed:
            raise RuntimeError(
                "Not enough free RAM. Doom needs %d KB in one block, "
                "but only %d KB is available. Close other apps or restart "
                "the device." % ((needed + 1023) // 1024, largest // 1024))
        return
    try:
        import gc
        free = gc.mem_free()
    except Exception:
        return
    if free and free < needed:
        raise RuntimeError(
            "not enough free RAM for the WAD (%d KB free, %d KB needed plus "
            "the engine's zone)" % (free // 1024, size // 1024))


def prepare_wad(intent, loading):
    """The WAD source for this launch, or None when there is no WAD at all.

    A plain ``doom1.wad`` next to the app or on the SD card wins (it needs no
    extraction). Otherwise the bundled ``doom1.wad.zip`` is inflated into a
    buffer for this session and never written to storage: the core reads it
    through the host's file callbacks, the native module straight from memory.
    """
    path = find_wad(intent)
    if path is not None:
        return _wad_source_from_file(path)

    archive = _wad_zip()
    if archive is None:
        return None
    if zipasset is None:
        raise RuntimeError(
            "Doom needs a newer MicroPythonOS (no zipasset support)")

    size = zipasset.entry_size(archive)
    # The WAD and the zone have to fit at once, so refuse before the
    # three-second inflate rather than after it.
    _require_ram(size)

    def progress(done, total):
        loading("Unpacking WAD", done, total)

    progress(0, size)
    buffer = asset_buffer(size)
    try:
        buffer, size = zipasset.load(archive, progress=progress, buffer=buffer)
    except Exception:
        free_asset_buffer(buffer)
        raise
    return _WadSource(WAD_ZIP_NAME[:-4], size, buffer=buffer)


def prefs_dir():
    """The engine's config/save directory, absolute and created."""
    return prefs_directory(APP_NAME)


class _CoreEngine:
    """The engine as a littlefs2e extent (badge).

    The blob is a contiguous extent in the app directory; mpos_core maps the
    run at the address it was linked for, so it executes from flash with no
    copy and no executable RAM. The core draws straight into the surface
    buffer one display band at a time and calls back for the panel transfer,
    so the previous band's SPI transfer runs while the next one is being
    converted. It reads the WAD through MicroPython file objects and mixes its
    own sound, which the host pulls.
    """

    name = "core"
    quit = False
    frame_size = (GAME_WIDTH, GAME_HEIGHT)
    # (x, y, width, height) of the frame the surface shows, when the panel is
    # too small for all of it. None means the whole frame is on screen.
    frame_window = None

    def __init__(self, preferred=None):
        import mpos_core
        self._core = mpos_core
        self._preferred = preferred
        self._surface = None
        # The activity's progress hook, set before start().
        self.progress = None
        self._keys = []
        self._files = {}
        self._wad = None
        # ABI 13 added the menu API; an older core keeps gameplay touch only.
        self._quit_query = getattr(mpos_core, "quit_requested", None)
        self._menu_active = getattr(mpos_core, "menu_active", None)
        self._menu_tap = getattr(mpos_core, "menu_tap", None)
        self._menu_scroll = getattr(mpos_core, "menu_scroll", None)

    def surface_size(self, display):
        # The engine presents a landscape 320x200 surface as the frame itself
        # (cropped when the panel is smaller), and a 200x320 one as the frame
        # turned a quarter turn - the badge held sideways. Both are the rule in
        # mpos.ui.native_activity.surface_for_display(), so the desktop module
        # and the flash-resident core ask for the same surface.
        width, height, self.frame_window = surface_for_display(
            display, GAME_WIDTH, GAME_HEIGHT, "Doom")
        return width, height

    def start(self, wad, surface):
        self._surface = surface
        # An earlier session may have left the core mapped (an activity torn
        # down by an exception never reaches onStop).
        try:
            self._core.stop()
        except Exception:
            pass
        if extent is None or not extent.available():
            raise RuntimeError(
                "Doom needs a newer MicroPythonOS (no littlefs2e extent support)")
        # The WAD (if it was inflated) is in RAM by now, so this is the last
        # point at which a hopeless zone allocation can be turned into a
        # message instead of the engine's error path resetting the board.
        _require_ram(0)
        path, name = find_engine(self._preferred)
        if not name.endswith(".xip"):
            raise RuntimeError("Doom has no XIP core for this SoC")
        # MicroPython does not trace C statics, so the callbacks live here for
        # as long as the core does.
        self._callbacks = (
            self._present_band, self._palette, self._poll_key,
            self._read_file, self._file_size, self._log)
        # The file operations are appended to start() after config_dir: they
        # are ABI 12, and an older core simply never calls them.
        self._file_callbacks = (
            self._write_file, self._remove_file, self._rename_file,
            self._make_dir)
        # A sideloaded (or older-installer) engine is a normal file: convert it
        # once. The AppStore writes it as an extent at install time.
        offset, length, crc = extent.ensure(
            path, align=extent.XIP_ALIGN_BLOCKS, defrag_first=True,
            progress=self.progress)
        self._core_file = path
        self._wad = wad
        # The engine writes .default.cfg and .savegame/ here; it is absolute,
        # so the engine never needs the process working directory.
        self._config_dir = prefs_dir()
        self._core.start(
            CORE_PARTITION, offset, length,
            *self._callbacks,
            wad.name, surface.width, surface.height,
            surface.buffer, surface.rows_per_band, crc, self._config_dir,
            *self._file_callbacks)
        logger.info("doom: core %s extent at 0x%x, %d bytes (crc %08x), "
                    "mapped 0x%x, %d bytes, wad %s",
                    path, offset, length, crc,
                    self._core.mapped(), self._core.mapped_size(), wad.name)

    # -- the engine's own files (ABI 12) ------------------------------------
    #
    # The core cannot open a file by itself: these callbacks are its file
    # operations. Only the app's private directory is writable, so a misbuilt
    # core cannot touch the rest of the filesystem.

    def _writable(self, path):
        base = self._config_dir
        if base is None or not isinstance(path, str):
            return False
        if path != base and not path.startswith(base + "/"):
            return False
        return "/../" not in path + "/" and not path.endswith("/..")

    def _write_file(self, path, offset, data):
        if not self._writable(path):
            return -1
        try:
            if offset == 0:
                # A new save starts from an empty file: a shorter save must
                # not leave the old file's tail behind.
                handle = open(path, "wb")
            else:
                handle = open(path, "r+b")
            try:
                handle.seek(offset)
                return handle.write(data)
            finally:
                handle.close()
        except Exception:
            # Nothing may unwind out of a C callback and through the engine.
            return -1

    def _remove_file(self, path):
        if not self._writable(path):
            return -1
        try:
            os.remove(path)
            return 0
        except Exception:
            return -1

    def _rename_file(self, old, new):
        if not self._writable(old) or not self._writable(new):
            return -1
        try:
            os.rename(old, new)
            return 0
        except Exception:
            return -1

    def _make_dir(self, path):
        if not self._writable(path):
            return -1
        try:
            os.mkdir(path)
            return 0
        except Exception:
            # An existing directory is what the engine wanted.
            try:
                os.stat(path)
                return 0
            except Exception:
                return -1

    def resume(self):
        pass

    def pause(self):
        # A core is not ticked while the activity is paused, so anything still
        # queued here would be replayed on resume.
        self._keys = []

    def tick(self, now):
        self._core.tick(now)
        if self._quit_query is not None and self._quit_query():
            self.quit = True

    def audio_mix(self, buffer):
        self._core.audio_mix(buffer)

    def key(self, code, pressed):
        self._keys.append((code, pressed))

    def menu_active(self):
        query = self._menu_active
        return bool(query()) if query is not None else False

    def menu_tap(self, x, y):
        tap = self._menu_tap
        return bool(tap(x, y)) if tap is not None else False

    def menu_scroll(self, steps):
        scroll = self._menu_scroll
        return bool(scroll(steps)) if scroll is not None else False

    def stop(self):
        try:
            self._core.stop()
        except Exception:
            pass
        for file in self._files.values():
            try:
                file.close()
            except Exception:
                pass
        self._files = {}
        self._keys = []
        self._wad = None

    # -- ABI callbacks ----------------------------------------------------

    def _present_band(self, y, rows, data):
        """A band is ready: copy it (if the core sent pixels) and flush it.

        The core draws straight into ``surface.buffer`` and only announces the
        band, so this is where the panel transfer is started - before the core
        converts the next band.
        """
        if data is not None:
            start = y * self._surface.width * 2
            self._surface.buffer[start:start + len(data)] = data
        if not self._surface._active:
            return
        self._surface.invalidate_band(y // self._surface.rows_per_band)
        self._surface.flush()

    def _palette(self, entries):
        # The core converts its own palette; this is here for completeness.
        return bytes(entries * 2)

    def _poll_key(self):
        if not self._keys:
            return -1
        code, pressed = self._keys.pop(0)
        return (code & 0xFF) | (0x100 if pressed else 0)

    def _read_file(self, path, offset, into):
        if self._wad is not None and path == self._wad.name and self._wad.buffer is not None:
            return self._wad.read_into(offset, into)
        file = self._files.get(path)
        if file is None:
            try:
                file = open(path, "rb")
            except Exception:
                return -1
            self._files[path] = file
        try:
            file.seek(offset)
            return file.readinto(into)
        except Exception:
            return -1

    def _file_size(self, path):
        if self._wad is not None and path == self._wad.name and self._wad.buffer is not None:
            return self._wad.size
        try:
            return os.stat(path)[6]
        except Exception:
            return -1

    @staticmethod
    def _log(line):
        # The core logs through this one callback with no level: keep the
        # lines in the RAM log, not on a UART nothing is reading.
        logger.info("doom: %s", line)


# The native module is kept loaded for the whole boot: the PSRAM loader commits
# its code once per boot. AppManager re-executes this file and drops the app's
# modules between launches, so the module is kept under its own sys.modules name
# instead of a global here, which a re-executed file would start over.
_NATMOD_CACHE = "_doom_natmod_module"


class _NatmodEngine:
    """The engine as a MicroPython native module (desktop).

    Same shape as the core: the module keeps an 8-bit paletted framebuffer,
    converts each display band to RGB565 in C and calls back so the host can
    flush that band before the next one is converted. Nothing about the frame
    path is Python's business any more.
    """

    name = "natmod"
    frame_size = (GAME_WIDTH, GAME_HEIGHT)
    # (x, y, width, height) of the frame the surface shows, when the panel is
    # too small for all of it. None means the whole frame is on screen.
    frame_window = None

    def __init__(self, preferred=None):
        self._doom = sys.modules.get(_NATMOD_CACHE)
        if self._doom is None:
            path, name = find_engine(preferred)
            if not name.startswith("module_") or not name.endswith(".mpy"):
                raise RuntimeError("Doom has no native module for this platform")
            module = name[:-4]
            # AppManager only keeps the app directory on sys.path for the import
            # of this activity and restores it afterwards, so the module has to
            # be looked up next to the file find_engine just found.
            directory = path.rsplit("/", 1)[0]
            sys.path.insert(0, directory)
            try:
                self._doom = __import__(module)
            finally:
                try:
                    sys.path.remove(directory)
                except ValueError:
                    pass
            sys.modules[_NATMOD_CACHE] = self._doom
        # destroy() is what lets a session hand its zone back, so an older
        # module copy (one without it) keeps the GC-heap zone it was built for.
        self._zone_supported = getattr(self._doom, "destroy", None) is not None
        self._zone = None
        self._surface = None
        # ABI 13 added the menu API; an older module keeps gameplay touch only.
        self._menu_active = getattr(self._doom, "menu_active", None)
        self._menu_tap = getattr(self._doom, "menu_tap", None)
        self._menu_scroll = getattr(self._doom, "menu_scroll", None)
        # The module holds the callback in C, which the collector does not
        # trace: keep the bound method alive here for as long as it is set.
        self._present = None
        self.quit = False

    def surface_size(self, display):
        # The module presents the same shapes the core does (a 200x320 surface
        # is the frame turned a quarter turn, anything smaller is cropped), so
        # the desktop asks for the same surface as the badge.
        width, height, self.frame_window = surface_for_display(
            display, GAME_WIDTH, GAME_HEIGHT, "Doom")
        return width, height

    def start(self, wad, surface):
        self._surface = surface
        self._config_dir = prefs_dir()
        # A C-heap zone (mpos_core.buffer) stays out of the collector, so a
        # collection does not scan three megabytes of lump data. The module
        # takes it as a fourth argument; a desktop has no mpos_core and keeps
        # the GC-heap path inside the module.
        self._zone = self._new_zone()
        try:
            if wad.buffer is not None:
                # The WAD was inflated for this session; the module keeps the
                # bytes in memory instead of opening a file.
                self._doom.create_from_memory(
                    wad.buffer, ZONE_MB, self._config_dir, *self._zone_arg())
            elif wad.path is not None:
                self._doom.create(
                    wad.path, ZONE_MB, self._config_dir, *self._zone_arg())
            else:
                raise RuntimeError(
                    "the native Doom engine needs the WAD in memory or on disk")
        except Exception:
            # The engine may have taken the zone before the failure: tear the
            # module down before its buffer goes back to the C heap.
            self._teardown()
            raise
        self._present = self._present_band
        self._doom.surface(surface.buffer, surface.width, surface.height,
                           surface.rows_per_band, self._present)
        logger.info("doom: native module, wad %s, zone %s",
                    wad.path, "C heap" if self._zone is not None else "GC heap")

    def _new_zone(self):
        """RAM for the engine's zone, outside the collector, or None."""
        if self._zone is not None:
            # A previous session was started again without a stop; the module
            # is still using this buffer, so keep it rather than leaking it.
            return self._zone
        if not self._zone_supported:
            return None
        try:
            import mpos_core
        except ImportError:
            return None
        alloc = getattr(mpos_core, "buffer", None)
        if alloc is None:
            return None
        _require_ram(0)
        return alloc(ZONE_BYTES)

    def _zone_arg(self):
        if self._zone is None:
            return ()
        return (self._zone,)

    def _teardown(self):
        """Stop the module (if it can be stopped) and release the zone."""
        released = True
        destroy = getattr(self._doom, "destroy", None)
        if destroy is not None:
            try:
                destroy()
            except Exception as error:
                # The engine may still hold the zone: leaking it is safe, a
                # freed buffer the engine still points at is not.
                released = False
                logger.error("doom: engine teardown failed: %s", error)
        else:
            try:
                self._doom.surface(None, 0, 0, 0, None)
            except Exception:
                pass
            try:
                # Drop the engine's pointer before the app frees the buffer.
                self._doom.clear_wad()
            except Exception:
                pass
        self._present = None
        self._surface = None
        self._config_dir = None
        zone = self._zone
        self._zone = None
        if zone is not None and released:
            free_asset_buffer(zone)

    def resume(self):
        pass

    def pause(self):
        pass

    def tick(self, now):
        self._doom.tick(now)
        if self._doom.quit_requested():
            self.quit = True

    def audio_mix(self, buffer):
        self._doom.audio_mix(buffer)

    def key(self, code, pressed):
        self._doom.key(code, pressed)

    def menu_active(self):
        query = self._menu_active
        return bool(query()) if query is not None else False

    def menu_tap(self, x, y):
        tap = self._menu_tap
        return bool(tap(x, y)) if tap is not None else False

    def menu_scroll(self, steps):
        scroll = self._menu_scroll
        return bool(scroll(steps)) if scroll is not None else False

    def stop(self):
        self._teardown()

    def _present_band(self, y, rows):
        # y is the row offset of the band the module just drew into the buffer.
        self._surface.invalidate_band(y // self._surface.rows_per_band)
        self._surface.flush()


def _make_engine(preferred=None):
    """The engine this host can run, or a RuntimeError saying why not.

    ``preferred`` chooses the execution path explicitly (the demo chooser and
    the ``engine`` launch extra); ``None`` keeps the platform default.
    """
    if mpos_platform is None:
        raise RuntimeError(
            "Doom needs a newer MicroPythonOS (mpos.platform is missing)")
    if preferred is not None and preferred not in ENGINE_KINDS:
        raise RuntimeError(
            "unknown Doom engine '%s'; use %s"
            % (preferred, " or ".join(ENGINE_KINDS)))
    if preferred is None:
        # A one-engine package has no chooser, so its only engine is the
        # default even on a host whose usual preference is the other kind.
        installed = available_engines()
        if len(installed) == 1:
            preferred = installed[0]
    if preferred == "core":
        try:
            return _CoreEngine(preferred)
        except Exception as error:
            raise RuntimeError(
                "cannot start Doom's flash engine (%s)" % (error,))
    if preferred == "natmod":
        try:
            return _NatmodEngine(preferred)
        except Exception as error:
            raise RuntimeError(
                "cannot load Doom's native engine (%s)" % (error,))
    if sys.platform == "esp32":
        try:
            return _CoreEngine()
        except Exception as error:
            raise RuntimeError(
                "no Doom engine in this firmware (%s); update MicroPythonOS"
                % (error,))
    try:
        return _NatmodEngine()
    except Exception as error:
        raise RuntimeError("cannot load the Doom engine (%s)" % (error,))


class Doom(NativeActivity):

    target_fps = TARGET_FPS
    hint_text = HINT_TEXT
    # The game covers the screen and owns the edges: the OS's top/left swipes
    # would otherwise steal the menu band and the joystick's outer edge.
    system_gestures_enabled = False
    # Both thumbs at once: walk with the left one and fire with the right one.
    touch_fingers = True
    # A keypad press is only a press (LVGL has no key release), so without this
    # holding the joystick turns for 180 ms and then waits for the keypad's
    # first repeat at 400 ms. The drivers that can report their real state make
    # it a continuous hold with no repeat delay.
    key_state = True
    # Both engines export the same 11025 Hz mixer; a piezo is refused because
    # Doom's broadband effects become a screech on one.
    audio_rate = SAMPLE_RATE
    audio_output_kind = "i2s"

    _wad = None
    _last_touch = None
    overlay = None
    _overlay_until = 0
    # The letter a button sent, when the board sends both the letter and the
    # NEXT/PREV it rides on (see on_key_event).
    _letter_key = None
    # When the menu band went down, for the licenses long press.
    _menu_since = 0
    # The finger driving an open menu and what its touch means. A menu is
    # latched per touch: a thumb that was walking when the menu opened keeps
    # its game zone, and a second finger cannot fight it for the list.
    _menu_finger = None
    _menu_action = None
    _menu_swipe = None
    _menu_timer = None
    # The demo chooser, empty once nothing is left to offer.
    _chooser = ()
    _chooser_visible = False
    _launch_failed = False
    # The execution path a launch asked for (an intent extra or the chooser),
    # and whether this activity instance has already picked one.
    _engine_preference = None
    _engine_chosen = False
    # The engine's name is shown for a few seconds, then the controls hint.
    _engine_hint_pending = False
    _engine_hint_until = 0

    def onCreate(self):
        # The intent is set before onCreate, so the demo's explicit choice is
        # known before the first onResume (which setContentView triggers).
        intent = getattr(self, "intent", None)
        extras = getattr(intent, "extras", None) if intent is not None else None
        try:
            self._engine_preference = extras.get("engine") if extras else None
        except Exception:
            self._engine_preference = None
        super().onCreate()

    def onResume(self, screen):
        # A package with both engines is a demo image: ask which one to run,
        # and only start a NativeActivity session once it is chosen.
        if self._chooser_visible:
            return
        if (not self._started and not self._engine_chosen
                and self._engine_preference is None
                and self._both_engines_available()):
            self._show_engine_chooser()
            return
        super().onResume(screen)

    @staticmethod
    def _both_engines_available():
        kinds = available_engines()
        return "core" in kinds and "natmod" in kinds

    def _show_engine_chooser(self):
        self._chooser_visible = True
        column = lv.obj(self.screen)
        column.set_size(lv.pct(100), lv.pct(100))
        column.set_style_bg_opa(lv.OPA.TRANSP, lv.PART.MAIN)
        column.set_style_border_width(0, lv.PART.MAIN)
        column.set_style_pad_all(DisplayMetrics.pct_of_width(4), lv.PART.MAIN)
        column.set_style_pad_row(DisplayMetrics.pct_of_height(3), lv.PART.MAIN)
        column.set_flex_flow(lv.FLEX_FLOW.COLUMN)
        column.set_style_flex_main_place(lv.FLEX_ALIGN.CENTER, lv.PART.MAIN)
        column.set_style_flex_cross_place(lv.FLEX_ALIGN.CENTER, lv.PART.MAIN)

        title = lv.label(column)
        title.set_text("Choose the Doom engine")
        title.set_style_text_color(lv.color_hex(0xFFFFFF), lv.PART.MAIN)

        buttons = []
        for kind in ENGINE_KINDS:
            button = lv.button(column)
            button.set_size(DisplayMetrics.pct_of_width(70),
                            DisplayMetrics.pct_of_height(12))
            button.add_event_cb(
                lambda event, chosen=kind: self._choose_engine(chosen),
                lv.EVENT.CLICKED, None)
            label = lv.label(button)
            label.set_text(ENGINE_LABELS[kind])
            label.center()
            buttons.append(button)
        self._chooser = (column, buttons)
        group = lv.group_get_default()
        if group is not None:
            group.add_obj(buttons[0])
            group.add_obj(buttons[1])
            lv.group_focus_obj(buttons[0])

    def _clear_chooser(self):
        column, buttons = self._chooser
        self._chooser = ()
        group = lv.group_get_default()
        if group is not None:
            for button in buttons:
                try:
                    group.remove_obj(button)
                except Exception:
                    pass
        try:
            column.delete()
        except Exception:
            pass

    def _choose_engine(self, kind):
        if kind not in ENGINE_KINDS:
            raise RuntimeError("unknown Doom engine '%s'" % (kind,))
        if self._chooser:
            self._clear_chooser()
        self._chooser_visible = False
        self._engine_preference = kind
        self._engine_chosen = True
        super().onResume(self.screen)

    def onBackPressed(self, screen):
        """Keep the OS's back from ending a game in progress.

        A fri3d 2024 badge sends its X button as ESC and its board driver also
        calls ``back_screen()`` for it, so without this the X button would
        close the game the first time it is pressed; the engine's own menu
        (X or Y, then Quit) is the way out. The engine chooser has no game to
        keep, and neither does a failed launch.
        """
        return not (self._chooser_visible or self._launch_failed)

    def show_message(self, text):
        """Give a failed launch an exit even when there is no game menu."""
        if self._ready:
            return super().show_message(text)

        # A refused WAD returns False without setting NativeActivity.error.
        # Let Back work even if memory is too tight to build the dialog.
        self._launch_failed = True
        self._clear_hint()
        dialog = None
        try:
            dialog = lv.msgbox(self.screen)
            dialog.set_width(lv.pct(92))
            dialog.set_style_max_width(480, 0)
            dialog.set_style_max_height(lv.pct(94), 0)
            dialog.add_title("Doom cannot start")
            self.hint = dialog.add_text(text)
            self._hint_until = 0
            ok = dialog.add_footer_button("OK")
            ok.set_style_min_height(44, 0)
            ok.set_style_min_width(96, 0)
            ok.add_event_cb(lambda event: self.finish(), lv.EVENT.CLICKED, None)
            group = lv.group_get_default()
            if group is not None:
                group.add_obj(ok)
                lv.group_focus_obj(ok)
            dialog.center()
        except MemoryError:
            if dialog is not None:
                dialog.delete()
            self.hint = None
            return super().show_message(text)
        self._repaint()

    # -- engine -----------------------------------------------------------

    def make_engine(self):
        engine = _make_engine(self._engine_preference)
        logger.info("doom: engine %s", engine.name)
        return engine

    def _extent_progress(self, phase, percent):
        """Repaint the launch message while an extent is defragmented."""
        if phase == extent.PHASE_SPACE or percent <= 0:
            self.show_progress("Defragmenting storage...")
        else:
            self.show_progress("Defragmenting storage... %d%%" % percent)

    def start_engine(self, surface):
        self.show_progress("Checking the Doom engine")
        try:
            wad = prepare_wad(
                getattr(self, "intent", None), self.show_progress)
        except Exception as error:
            self.show_message(str(error))
            return False
        if wad is None:
            self.show_message(
                "Doom needs a WAD file.\n"
                "Reinstall Doom, or put doom1.wad at /doom1.wad.")
            return False
        self._wad = wad
        self.show_progress("Starting the engine")
        self.engine.progress = self._extent_progress
        try:
            self.engine.start(wad, surface)
        except Exception:
            # Nothing will read the WAD again, and the message the base class
            # puts up can stay: give the RAM back before the player reads it.
            self._wad = None
            try:
                self.engine.stop()
            except Exception:
                pass
            free_asset_buffer(wad.buffer)
            raise
        self._engine_hint_pending = True
        if self.hint is not None:
            self._clear_hint()
            self.show_hint(self.hint_text)
        if InputManager.has_pointer():
            self.overlay = TouchOverlay(
                self, self.zones, GAME_WIDTH, GAME_HEIGHT)
            self._show_touch_hints()
        return True

    # -- input ------------------------------------------------------------

    def on_screen(self, screen):
        # A firmware before the framework owns a black native screen still
        # hands the activity the theme's white, scrollable one: paint it here
        # so the letterbox is black and a drag the game ignores cannot scroll
        # the picture out of place. (Harmless where NativeActivity already
        # did the same thing.)
        screen.set_style_bg_color(lv.color_hex(0x000000), lv.PART.MAIN)
        screen.set_style_bg_opa(lv.OPA.COVER, lv.PART.MAIN)
        screen.remove_flag(lv.obj.FLAG.SCROLLABLE)
        screen.set_scrollbar_mode(lv.SCROLLBAR_MODE.OFF)
        self.zones = ThumbZones({
            "left": KEY_LEFT, "right": KEY_RIGHT,
            "up": KEY_UP, "down": KEY_DOWN,
            "menu": KEY_ESCAPE, "use": KEY_USE, "fire": KEY_FIRE,
        }, self.holds)
        self._menu_swipe = MenuSwipe(step=MENU_SWIPE_STEP)
        self._menu_finger = None
        self._menu_action = None
        # The driver cache only changes when LVGL reads the controller (every
        # LV_DEF_REFR_PERIOD), and the engine's frame is slower than that, so a
        # quick swipe can appear in the cache and be cleared again between two
        # frame polls. Read the same cache between frames while a menu is up;
        # _poll_touch() skips its own poll then, so no sample is doubled.
        self._menu_timer = lv.timer_create(self._menu_input, MENU_POLL_MS, None)

    def _show_touch_hints(self, ms=TOUCH_HINT_MS):
        if self.overlay is not None:
            self.overlay.set_visible(True)
            self._overlay_until = time.ticks_add(time.ticks_ms(), ms)

    def on_resumed(self):
        # Returning from a dialog or the launcher is a good moment for the map.
        self._show_touch_hints()
        if self._engine_hint_pending:
            self._engine_hint_pending = False
            self.show_hint("Engine: %s" % (self._engine_label(),),
                           ms=ENGINE_HINT_MS)
            self._engine_hint_until = time.ticks_add(
                time.ticks_ms(), ENGINE_HINT_MS)

    def _engine_label(self):
        if self.engine is None:
            return "unknown"
        return ENGINE_LABELS.get(self.engine.name, self.engine.name)

    def on_paused(self):
        # No frame loop runs while paused, so no finger is down when the game
        # comes back: a hold that straddles the pause must not continue.
        self.zones.reset()
        self._menu_finger = None
        self._menu_action = None
        if self._menu_swipe is not None:
            self._menu_swipe.reset()

    def onStop(self, screen):
        # The engine drops its own WAD reference first, then the buffer goes
        # back to the heap the core's zone has to come from.
        timer = self._menu_timer
        self._menu_timer = None
        if timer is not None:
            try:
                timer.delete()
            except Exception:
                pass
        super().onStop(screen)
        # The chooser's widgets belong to this screen, which is about to go.
        self._chooser = ()
        self._chooser_visible = False
        if self._wad is not None:
            free_asset_buffer(self._wad.buffer)
            self._wad = None

    def on_frame(self, now):
        # A letter and the NEXT/PREV it rides on arrive in one input read, so
        # the flag only has to survive until the frame that read belongs to.
        self._letter_key = None
        if (self._engine_hint_until
                and time.ticks_diff(now, self._engine_hint_until) >= 0):
            self._engine_hint_until = 0
            self.show_hint(self.hint_text)
        if (self.overlay is not None and self._overlay_until
                and time.ticks_diff(now, self._overlay_until) >= 0):
            self.overlay.set_visible(False)
            self._overlay_until = 0
        self.engine.tick(now)

    def _action_key(self):
        """The key a pad's only button sends, when that pad has no fire key.

        A board declares which keys its buttons can send
        (``InputManager.button_keys``). A pad that can produce a fire key of
        its own keeps every button as documented; one whose buttons only open
        doors, open the menu or turn gets the remaining one as its action
        button. A board that declared nothing - the desktop, a touch-only
        panel - is unknown and keeps the defaults.
        """
        getter = getattr(InputManager, "button_keys", None)
        keys = getter() if getter is not None else None
        if keys is None:
            return None
        for key in FIRE_KEYS:
            if key in keys:
                return None
        for key in ACTION_KEYS:
            if key in keys:
                return key
        return None

    def _action_button(self, key):
        """One button: fire in the game, confirm in the engine's menu.

        Doom's menus and its save-name prompt only take Enter, so every action
        also taps Enter; a held button opens doors (USE) and keeps shooting
        (FIRE) for as long as the hardware reports it down. Firing while a menu
        is open would only waste a shot when the player meant to select, so the
        trigger is held only in the game; the menu band on the touch screen
        opens and closes the menu. A keypad that synthesizes repeats must not
        tap Enter on each one, or a held button would step through a menu.
        """
        if not self.holds.is_held(KEY_USE):
            self.holds.tap(KEY_ENTER)
        self.holds.hold(KEY_USE, key)
        if not self._menu_open():
            self.holds.hold(KEY_FIRE, key)

    def on_key_event(self, key):
        action = self._action_key()
        if action is not None and key == action:
            self._action_button(key)
            return
        if key == lv.KEY.LEFT:
            self.holds.hold(KEY_LEFT, key)
        elif key == lv.KEY.RIGHT:
            self.holds.hold(KEY_RIGHT, key)
        elif key == lv.KEY.UP:
            self.holds.hold(KEY_UP, key)
        elif key == lv.KEY.DOWN:
            self.holds.hold(KEY_DOWN, key)
        elif key == lv.KEY.NEXT:
            # The fri3d 2026 expander reports B as NEXT *and* as the letter
            # "B", because LVGL takes NEXT for focus tabbing and the app would
            # otherwise never hear it. The letter arrives first, in the same
            # input read: when it did, this is the B button, not a bare NEXT.
            # Firing is already handled there, and turning as well would make
            # one button do two things (in a menu, NEXT also means "down", so
            # B would move and select at once - this is why confirm felt
            # different from fire).
            if self._letter_key is None:
                self.holds.hold(KEY_RIGHT, key)
        elif key == lv.KEY.PREV:
            # Same for Y: the letter opens the menu, PREV would also turn left.
            if self._letter_key is None:
                self.holds.hold(KEY_LEFT, key)
        elif key in (lv.KEY.ENTER, ord("A"), ord("a")):
            # Enter selects in a menu (the engine acts on the event itself) and
            # opens doors in game, where the key has to stay down for at least
            # one tic: a press and a release drained in the same frame cancel
            # out before the tic is built. A keyboard gets the same action on
            # "A", which is the badge's use button.
            self.holds.tap(KEY_ENTER)
            self.holds.hold(KEY_USE, key)
        elif key == ord("B") or key == ord("b") or key == 0x20:
            self._letter_key = key
            # Fire also confirms: Doom's menus and the save-name prompt only
            # take Enter, and a gamepad player has one "action" button. Enter
            # is harmless while playing; a key repeat must not repeat it, or a
            # held button would step through a whole menu.
            if not self.holds.is_held(KEY_FIRE):
                self.holds.tap(KEY_ENTER)
            self.holds.hold(KEY_FIRE, key)
        elif key in (lv.KEY.ESC, ord("Y"), ord("y"), lv.KEY.END):
            if key in (ord("Y"), ord("y")):
                self._letter_key = key
            # Esc would be the natural Doom menu key, but the OS claims it as
            # "back" on the desktop (board/linux.py) and on the 2026 badge, so
            # it never arrives here. Y is the menu, as on the badge.
            self._show_touch_hints()
            self.holds.tap(KEY_ESCAPE)

    def on_pointer(self, event_code, x, y):
        # A single-point panel (or the desktop mouse): one finger, number 0.
        self._touch(0, event_code, x, y)

    def on_touch_finger(self, finger, event_code, x, y):
        # A multi-point panel: the left thumb keeps its own direction while the
        # right one fires, because every finger has its own zone state.
        self._touch(finger, event_code, x, y)

    def _touch(self, finger, event_code, x, y):
        sx, sy = self.to_game(x, y)
        if self._menu_touch(finger, event_code, sx, sy):
            return
        if event_code == lv.EVENT.PRESSED:
            zone = self.zones.pressed(sx, sy, finger)
            self._last_touch = (finger, "p", x, y, sx, sy)
            if zone == "menu":
                self._menu_since = time.ticks_ms()
                self._show_touch_hints()
            if zone == "fire":
                # Every touch control that means "act" also means Enter, so a
                # save name can be confirmed without a keyboard.
                self.holds.tap(KEY_ENTER)
        elif event_code == lv.EVENT.PRESSING:
            self.zones.moving(sx, sy, finger)
        elif event_code == lv.EVENT.RELEASED:
            zone = self.zones.released(sx, sy, finger)
            self._last_touch = (finger, "r", zone, x, y, sx, sy)
            if (zone == "menu" and self._menu_since
                    and time.ticks_diff(time.ticks_ms(), self._menu_since)
                    >= LICENSE_HOLD_MS):
                self._menu_since = 0
                self._show_licenses()
            if zone == "menu":
                self._menu_since = 0

    def _menu_touch(self, finger, event_code, sx, sy):
        """Route a touch to the engine's menu while one is open.

        Returns True when the event belongs to the menu, so it never reaches
        the game controls. The menu band keeps its in-game meaning - it opens
        and closes the menu - and a thumb that was walking before the menu
        opened keeps its zone.
        """
        if event_code == lv.EVENT.PRESSED:
            if not self._menu_open() or self._menu_band(sx, sy):
                return False
            if self._menu_finger is not None:
                return True
            self._menu_finger = finger
            if sx >= self.zones.stick_width:
                # The button side confirms, so a save name or a message that
                # wants a key can be answered without a keyboard.
                self._menu_action = "confirm"
                self.holds.tap(KEY_ENTER)
            else:
                self._menu_action = "list"
                self._menu_swipe.pressed(finger, sy)
            return True

        if finger == self._menu_finger:
            if event_code == lv.EVENT.PRESSING:
                if self._menu_action == "list":
                    self._menu_scroll(self._menu_swipe.moving(finger, sy))
            elif event_code == lv.EVENT.RELEASED:
                action = self._menu_action
                self._menu_finger = None
                self._menu_action = None
                if action == "list":
                    steps, scrolled = self._menu_swipe.released(finger, sy)
                    self._menu_scroll(steps)
                    # A drag moves the cursor; only a touch that never crossed
                    # a row also activates the row it ends on.
                    if not scrolled:
                        self.engine.menu_tap(sx, sy)
            return True

        if self.zones.zone(finger) is not None:
            return False
        return self._menu_open()

    def _menu_open(self):
        engine = self.engine
        return engine is not None and engine.menu_active()

    def _menu_polling(self):
        """True while the menu owns the panel, so the frame loop leaves it."""
        return self._menu_open() or self._menu_finger is not None

    def _menu_input(self, timer=None):
        """Poll the panel between frames while a menu is open."""
        if (self._paused or self._surface is None
                or self.touch is None or not self.touch.available):
            return
        if not self._menu_polling():
            return
        for finger, phase, x, y in self.touch.poll():
            self.on_touch_finger(finger, TOUCH_EVENTS[phase], x, y)

    def _poll_touch(self):
        # The menu timer owns the panel while a menu is up; polling it here
        # as well would read the same report twice and invent a double step.
        if self._menu_polling():
            return
        super()._poll_touch()

    def _menu_band(self, sx, sy):
        return sx >= self.zones.stick_width and sy < self.zones.menu_bottom

    def _menu_scroll(self, steps):
        if steps and self.engine is not None:
            self.engine.menu_scroll(steps)

    def _show_licenses(self):
        try:
            import doom_legal
            doom_legal.start(self)
        except Exception as error:
            self.show_message("Cannot show the licenses: %s" % (error,))

    # -- measurements -----------------------------------------------------

    def get_stats(self):
        stats = self.native_stats()
        stats["engine"] = self.engine.name if self.engine else None
        stats["wad"] = self._wad.name if self._wad else None
        stats["touch"] = self._last_touch
        return stats
