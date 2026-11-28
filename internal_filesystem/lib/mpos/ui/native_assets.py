"""What a native game needs from the host: its data in RAM, and a place for its files.

The two native games (``com.micropythonos.doom`` and ``com.micropythonos.duke3d``)
have the same host-side problem twice:

* their data file ships deflated and is inflated into a buffer at launch, never
  written to storage, because the engine reads it through the core's file
  callbacks (or the module reads it from memory);
* the engine writes its own files (config, savegames) into a private directory
  under ``prefs/``, so uninstalling the app takes them with it.

Both answers live here so they stay the same answer.

Why a C buffer instead of a bytearray
-------------------------------------
A multi-megabyte ``bytearray`` makes MicroPython's split GC heap add an *area*,
and an area is never handed back to the IDF heap even after the object is gone.
The engine's own blocks (a zone, an arena, a texture cache) come from that heap
and want one large contiguous piece of it, so on a host that has ``mpos_core``
the asset is C memory with an explicit :func:`free_asset_buffer`. Elsewhere (a
desktop) a bytearray is fine and costs nothing.
"""

import os


def absolute(path):
    """An absolute VFS path, resolved against the current directory."""
    if path.startswith("/"):
        return path
    cwd = os.getcwd()
    if cwd.endswith("/"):
        return cwd + path
    return cwd + "/" + path


def make_dirs(path):
    """Create ``path`` and its missing parents; existing ones are left alone."""
    parts = path.split("/")
    accumulated = ""
    for part in parts:
        if not part:
            continue
        accumulated += "/" + part
        try:
            os.mkdir(accumulated)
        except OSError:
            pass


def prefs_directory(app_full_name):
    """The app's own directory under ``prefs/``, absolute and created.

    This is where an engine keeps its config and savegames - the same place
    ``SharedPreferences`` reads and writes - so an uninstall takes them along.
    """
    path = absolute("prefs/" + app_full_name)
    make_dirs(path)
    return path


def asset_buffer(size):
    """RAM for an inflated asset, outside MicroPython's garbage collector.

    Falls back to a bytearray when the host has no ``mpos_core`` (a desktop has
    no PSRAM pressure to relieve).
    """
    try:
        import mpos_core
    except ImportError:
        return bytearray(size)
    alloc = getattr(mpos_core, "buffer", None)
    if alloc is None:
        return bytearray(size)
    return alloc(size)


def free_asset_buffer(buffer):
    """Release a buffer from :func:`asset_buffer`.

    Accepts one buffer or a list of chunks (a fragmented heap can hold the
    asset in pieces when it cannot find one block), and does nothing for a
    plain bytearray, which the collector owns.
    """
    if buffer is None:
        return
    try:
        import mpos_core
    except ImportError:
        return
    free = getattr(mpos_core, "buffer_free", None)
    if free is None:
        return
    parts = buffer if isinstance(buffer, (list, tuple)) else (buffer,)
    for part in parts:
        try:
            free(part)
        except Exception as error:
            print("cannot free an asset buffer: %s" % (error,))
