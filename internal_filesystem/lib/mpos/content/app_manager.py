import os

'''
Initialized at boot.
Typical users: appstore, launcher

Allows users to:
- list installed apps (including all app data like icon, version, etc)
- install app from .zip file
- uninstall app
- check if an app is installed + which version

Why this exists:
- the launcher was listing installed apps, reading them, loading the icons, starting apps
- the appstore was also listing installed apps, reading them, (down)loading the icons, starting apps
- other apps might also want to do so
Previously, some functionality was deduplicated into apps.py
But the main issue was that the list of apps was built by both etc.

Question: does it make sense to cache the database?
=> No, just read/load them at startup and keep the list in memory, and load the icons at runtime.

'''

import logging
logger = logging.getLogger(__name__)

# A staged install lives outside apps/ so a half-written tree is never listed
# by the launcher.  The .ready marker is written only after the archive has
# finished extracting and its manifest has been validated; see
# AppManager.recover_interrupted_install().
_INSTALL_ROOT = "data/appstore_install"
_READY_SUFFIX = ".ready"
_DIRECT_SUFFIX = ".direct"
_BACKUP_PREFIX = ".backup-"
# Room for littlefs metadata on top of the package size, so a staged update is
# not started when it would just fail on the last block.
_INSTALL_MARGIN = 16 * 1024

class HandlerInfo:
    """Lightweight descriptor returned by resolve_activity().

    Attributes:
        activity_class: The Activity subclass that can handle the intent.
        app_fullname: The fullname of the installed app that owns the handler,
            or None for framework-level handlers (e.g. ViewActivity).
    """

    def __init__(self, activity_class, app_fullname=None):
        self.activity_class = activity_class
        self.app_fullname = app_fullname


class AppManager:

    _registry = {}          # action → [ActivityClass, ...]
    _service_registry = {}  # action → [(fullname_or_None, ServiceClass), ...]

    # File-type intent handlers discovered from app manifests.
    # action → [{app_fullname, entrypoint, classname, mime_type, path_pattern}, ...]
    _file_handler_specs = {}

    # URL intent handlers discovered from app manifests ("urlPattern" filters).
    # [{app_fullname, entrypoint, classname, url_pattern}, ...]
    _url_handler_specs = []

    # Manifest-declared service specs collected during refresh_apps().
    # action → [{fullname, entrypoint, classname, delay_s}, ...]
    _service_specs = {}

    # Lazily imported handler classes: (app_fullname, entrypoint, classname) → class
    _handler_class_cache = {}

    # Map from handler class back to its owning app fullname (populated lazily).
    _handler_app_fullname = {}

    @classmethod
    def register_activity(cls, action, activity_cls):
        """Called by each activity module to register itself."""
        if action not in cls._registry:
            cls._registry[action] = []
        if activity_cls not in cls._registry[action]:
            cls._registry[action].append(activity_cls)

    @classmethod
    def register_service(cls, action, service_cls, fullname=None):
        if action not in cls._service_registry:
            cls._service_registry[action] = []
        entry = (fullname, service_cls)
        if entry not in cls._service_registry[action]:
            cls._service_registry[action].append(entry)

    @classmethod
    def _register_file_handler_spec(cls, action, app_fullname, entrypoint, classname,
                                     mime_type=None, path_pattern=None):
        """Store a manifest-declared file-type handler for lazy resolution."""
        if action not in cls._file_handler_specs:
            cls._file_handler_specs[action] = []
        cls._file_handler_specs[action].append({
            "app_fullname": app_fullname,
            "entrypoint": entrypoint,
            "classname": classname,
            "mime_type": mime_type,
            "path_pattern": path_pattern,
        })

    @classmethod
    def _register_url_handler_spec(cls, app_fullname, entrypoint, classname, url_pattern):
        """Store a manifest-declared URL handler after validating its pattern.

        Patterns matching the official store host or the micropythonos:// or mpos://
        scheme are reserved and rejected here, so no installed app can
        shadow system deep links. Returns True if registered.
        """
        from . import deeplink
        error = deeplink.validate_handler_pattern(url_pattern)
        if error:
            logger.warning("app %s declares invalid urlPattern %s: %s",
                           app_fullname, url_pattern, error)
            return False
        cls._url_handler_specs.append({
            "app_fullname": app_fullname,
            "entrypoint": entrypoint,
            "classname": classname,
            "url_pattern": url_pattern,
        })
        return True

    @classmethod
    def resolve_url_handlers(cls, url):
        """Return HandlerInfo objects for manifest URL handlers matching url."""
        from . import deeplink
        results = []
        for spec in cls._url_handler_specs:
            if deeplink.url_matches_pattern(spec["url_pattern"], url):
                activity_cls = cls._import_handler_class(spec)
                if activity_cls is not None:
                    results.append(HandlerInfo(activity_cls, spec["app_fullname"]))
        return results

    @staticmethod
    def _is_valid_identifier(s):
        if not s:
            return False

        def _is_alpha(ch):
            o = ord(ch)
            return (o >= 97 and o <= 122) or (o >= 65 and o <= 90)

        def _is_alnum(ch):
            o = ord(ch)
            return _is_alpha(ch) or (o >= 48 and o <= 57)

        first = s[0]
        if not (_is_alpha(first) or first == "_"):
            return False
        for c in s[1:]:
            if not (_is_alnum(c) or c == "_"):
                return False
        return True

    @staticmethod
    def _has_init_module(path):
        import os
        return os.path.isfile(path + "/__init__.py") or os.path.isfile(path + "/__init__.mpy")

    @staticmethod
    def _drop_py_extension(s):
        if s.endswith(".py"):
            return s[:-3]
        if s.endswith(".mpy"):
            return s[:-4]
        return s

    @classmethod
    def _package_info(cls, app, entrypoint):
        """Return (parent_dir, dotted_module_name) if app should load as a package.

        Package loading is opt-in: the app root must contain __init__.py or __init__.mpy
        and every directory on the path to the entrypoint must also contain one.
        This lets old-style apps keep loading as flat modules while new apps can
        use packages to avoid namespace collisions between apps.
        """
        root = app.installed_path
        if not cls._has_init_module(root):
            return None
        parts = entrypoint.split("/")
        for i in range(len(parts) - 1):
            sub = root + "/" + "/".join(parts[:i + 1])
            if not cls._has_init_module(sub):
                return None
        for part in app.fullname.split("."):
            if not cls._is_valid_identifier(part):
                return None
        module_name = app.fullname + "." + cls._drop_py_extension(".".join(parts))
        parent = "/".join(root.split("/")[:-1])
        return parent, module_name

    @staticmethod
    def _del_module_tree(module_name):
        """Remove a module and any cached submodules from sys.modules."""
        import sys
        keys = [k for k in sys.modules if k == module_name or k.startswith(module_name + ".")]
        for k in keys:
            del sys.modules[k]

    @staticmethod
    def _module_names_in(path):
        """Return the bare module names of the .py/.mpy files in ``path``."""
        names = []
        try:
            entries = os.listdir(path)
        except OSError:
            return names
        for entry in entries:
            if entry.endswith(".py") or entry.endswith(".mpy"):
                name = entry.rsplit(".", 1)[0]
                if AppManager._is_valid_identifier(name):
                    names.append(name)
        return names

    @staticmethod
    def _del_shadowed_modules(module_dir):
        """Drop cached modules that the app is about to import under a bare name.

        Flat (non-package) apps import their helpers by bare module name, and
        MicroPython checks sys.modules before sys.path. So once one app has
        imported its ``lora.py``, every later app with a ``lora.py`` of its own
        would silently get the first one. Deleting the cached entries for the
        names this app provides makes the next import read this app's file.
        Modules already part of this app are kept, so state a still-running
        app holds stays intact.
        """
        import sys
        if not module_dir:
            return
        prefix = module_dir.rstrip("/") + "/"
        for name in AppManager._module_names_in(module_dir):
            module = sys.modules.get(name)
            if module is None:
                continue
            path = getattr(module, "__file__", None)
            if not path or not path.startswith(prefix):
                del sys.modules[name]

    @staticmethod
    def _del_modules_from_dir(app_dir):
        """Drop every cached module that was imported from ``app_dir``.

        Called when an app is installed, updated or uninstalled so the next
        launch imports the new files instead of the previously cached modules.
        Object instances that are still running keep their references.
        """
        import sys
        if not app_dir:
            return
        prefix = app_dir.rstrip("/") + "/"
        for name in list(sys.modules):
            module = sys.modules[name]
            path = getattr(module, "__file__", None) if module is not None else None
            if path and path.startswith(prefix):
                del sys.modules[name]

    @classmethod
    def _import_handler_class(cls, spec):
        """Import the activity class for a file-handler spec, caching the result."""
        key = (spec["app_fullname"], spec["entrypoint"], spec["classname"])
        cached = cls._handler_class_cache.get(key)
        if cached is not None:
            cls._handler_app_fullname[cached] = spec["app_fullname"]
            return cached

        import sys
        app = cls.get(spec["app_fullname"])
        if app is None or not app.installed_path:
            return None

        path_before = sys.path[:]
        pkg = cls._package_info(app, spec["entrypoint"])
        if pkg:
            parent, module_name = pkg
            try:
                if parent and parent not in sys.path:
                    sys.path.insert(0, parent)
                cls._del_module_tree(module_name)
                module = __import__(module_name, None, None, [spec["classname"]])
                activity_cls = getattr(module, spec["classname"], None)
                if activity_cls is not None:
                    cls._handler_class_cache[key] = activity_cls
                    cls._handler_app_fullname[activity_cls] = spec["app_fullname"]
                return activity_cls
            except Exception as e:
                logger.error("failed to import file handler %s from %s: %s",
                             spec["classname"], spec["app_fullname"], e)
                return None
            finally:
                sys.path = path_before

        entrypoint_path = app.installed_path + "/" + spec["entrypoint"]
        cwd = app.installed_path
        if "/" in spec["entrypoint"]:
            cwd = entrypoint_path.rsplit("/", 1)[0]

        module_name = spec["entrypoint"].rsplit("/", 1)[-1].rsplit(".", 1)[0]
        cls._del_shadowed_modules(cwd)
        previous_module = sys.modules.get(module_name, None)
        had_previous_module = module_name in sys.modules
        try:
            if cwd and cwd not in sys.path:
                sys.path.insert(0, cwd)
            if had_previous_module:
                del sys.modules[module_name]
            module = __import__(module_name)
            activity_cls = getattr(module, spec["classname"], None)
            if activity_cls is not None:
                cls._handler_class_cache[key] = activity_cls
                cls._handler_app_fullname[activity_cls] = spec["app_fullname"]
            return activity_cls
        except Exception as e:
            logger.error("failed to import file handler %s from %s: %s",
                         spec["classname"], spec["app_fullname"], e)
            return None
        finally:
            sys.path = path_before
            if had_previous_module:
                sys.modules[module_name] = previous_module
            elif module_name in sys.modules:
                del sys.modules[module_name]

    @staticmethod
    def _path_matches(path_pattern, path):
        """Check whether a file path matches a pathPattern like *.wav or [".png", ".jpg"]."""
        if not path_pattern:
            return True
        if isinstance(path_pattern, str):
            patterns = [path_pattern]
        else:
            patterns = path_pattern
        lower_path = path.lower()
        for pat in patterns:
            pat = pat.strip().lower()
            if pat.startswith("*"):
                pat = pat[1:]
            if lower_path.endswith(pat):
                return True
        return False

    @classmethod
    def _file_specific_handlers(cls, action, data):
        """Return HandlerInfo objects for manifest handlers that match the file path."""
        results = []
        for spec in cls._file_handler_specs.get(action, []):
            if cls._path_matches(spec.get("path_pattern"), data):
                activity_cls = cls._import_handler_class(spec)
                if activity_cls is not None:
                    results.append(HandlerInfo(activity_cls, spec["app_fullname"]))
        return results

    @classmethod
    def resolve_activity(cls, intent):
        """Return a list of HandlerInfo objects that can handle the intent."""
        generic = [
            HandlerInfo(activity_cls)
            for activity_cls in cls._registry.get(intent.action, [])
        ]

        if intent.data and isinstance(intent.data, str):
            specific = cls._file_specific_handlers(intent.action, intent.data)
            if specific:
                return specific
            # Fall back to generic handlers if no specific file handler matched.
            return generic

        return generic

    @classmethod
    def query_intent_activities(cls, intent):
        """Same as resolve_activity – more Android-like name."""
        return cls.resolve_activity(intent)

    @classmethod
    def get_handler_display_name(cls, activity_class):
        """Return a human-readable name for a resolved handler class."""
        fullname = cls._handler_app_fullname.get(activity_class)
        if fullname:
            app = cls.get(fullname)
            if app:
                return app.name
        return activity_class.__name__

    """Registry of all discovered apps.

    * AppManager.get_app_list()          -> list of App objects (sorted by name)
    * AppManager[fullname]               -> App (raises KeyError if missing)
    * AppManager.get(fullname)           -> App or None
    """

    _app_list = []                     # sorted by app.name
    _by_fullname = {}                  # fullname -> App

    @classmethod
    def get_app_list(cls):
        if not cls._app_list:
            cls.refresh_apps()
        return cls._app_list

    def __class_getitem__(cls, fullname):
        try:
            return cls._by_fullname[fullname]
        except KeyError:
            raise KeyError("No app with fullname='{}'".format(fullname))

    @classmethod
    def get(cls, fullname):
        if not cls._app_list:
            cls.refresh_apps()
        return cls._by_fullname.get(fullname)

    @classmethod
    def get_launcher(cls):
        for app in cls.get_app_list():
            if app.is_valid_launcher():
                if __debug__: logger.debug("Found launcher %s", app.fullname)
                return app

    @classmethod
    def clear(cls):
        """Empty the internal caches.  Call ``get_app_list()`` afterwards to repopulate."""
        cls._app_list = []
        cls._by_fullname = {}
        cls._file_handler_specs = {}
        cls._url_handler_specs = []
        cls._service_specs = {}
        cls._handler_class_cache = {}
        cls._handler_app_fullname = {}

    @classmethod
    def _register_app_handlers_and_services(cls, app):
        for act in app.activities:
            entrypoint = act.get("entrypoint")
            classname = act.get("classname")
            if not entrypoint or not classname:
                continue
            for f in act.get("intent_filters", []):
                action = f.get("action")
                if not action:
                    continue
                mime_type = f.get("mimeType")
                path_pattern = f.get("pathPattern")
                if mime_type or path_pattern:
                    cls._register_file_handler_spec(
                        action, app.fullname, entrypoint, classname,
                        mime_type=mime_type, path_pattern=path_pattern,
                    )
                url_pattern = f.get("urlPattern")
                if url_pattern:
                    cls._register_url_handler_spec(
                        app.fullname, entrypoint, classname, url_pattern,
                    )

        for svc in app.services:
            svc_entrypoint = svc.get("entrypoint")
            svc_classname = svc.get("classname")
            if not svc_entrypoint or not svc_classname:
                continue
            for svc_filter in svc.get("intent_filters", []):
                svc_action = svc_filter.get("action")
                if not svc_action:
                    continue
                spec = {
                    "fullname": app.fullname,
                    "entrypoint": svc_entrypoint,
                    "classname": svc_classname,
                    "delay_s": svc_filter.get("delay_s", 0),
                }
                if svc_action not in cls._service_specs:
                    cls._service_specs[svc_action] = []
                cls._service_specs[svc_action].append(spec)

    @classmethod
    def refresh_apps(cls):
        if __debug__: logger.debug("Finding apps...")

        cls.clear()
        seen = set()
        apps_dir         = "apps"
        apps_dir_builtin = "builtin/" + apps_dir
        for base in (apps_dir, apps_dir_builtin, "/" + apps_dir_builtin):
            try:
                st = os.stat(base)
                if not (st[0] & 0x4000):
                    continue

                for name in os.listdir(base):
                    full_path = "{}/{}".format(base, name)

                    try:
                        st = os.stat(full_path)
                        if not (st[0] & 0x4000):
                            continue
                    except Exception as e:
                        logger.error("stat of %s got exception: %s", full_path, e)
                        continue

                    fullname = name

                    if fullname in seen:
                        continue
                    seen.add(fullname)

                    try:
                        from ..app.app import App
                        app = App.from_manifest(full_path)
                    except Exception as e:
                        logger.error("parsing %s failed: %s", full_path, e)
                        continue

                    if app.fullname == "Unknown":
                        logger.warning("skipping %s: missing or invalid MANIFEST.JSON", full_path)
                        continue

                    cls._app_list.append(app)
                    cls._by_fullname[fullname] = app

                    cls._register_app_handlers_and_services(app)

            except Exception as e:
                logger.error("handling %s got exception: %s", base, e)

        cls._app_list.sort(key=lambda a: a.name.lower())

    @staticmethod
    async def download_and_install_package(download_url, fullname, download_url_size=None,
                                           progress_callback=None, space_callback=None):
        """Download an .mpk package and install it into apps/<fullname>.

        The download is fed directly into a streaming ZIP extractor so no
        temporary .mpk is written to storage, and the install needs only one
        copy of the installed app on flash.

        A fresh install is extracted into a staging folder outside ``apps/``
        and renamed into place after the whole archive has validated.  An
        update does the same when the new payload fits next to the installed
        version; otherwise the old version is removed first and the package is
        streamed into its place, reusing its blocks.  Either way the space
        needed is one copy of the installed app, never a downloaded package
        plus an extracted copy.

        ``space_callback`` is awaited as ``(phase, percent)`` while an extent
        reservation defragments the filesystem, so the caller can keep the UI
        alive and report progress.

        Raises an exception on failure so the caller can handle UI feedback.
        Returns True on success.
        """
        dest_folder = "apps/" + fullname

        AppManager.recover_interrupted_install()

        staged = AppManager._should_stage_install(dest_folder, download_url_size)
        try:
            await AppManager._stream_package(
                download_url, fullname, dest_folder, staged,
                download_url_size=download_url_size,
                progress_callback=progress_callback,
                space_callback=space_callback,
            )
        except RuntimeError as error:
            # The package size was unknown and the staged attempt did not fit
            # next to the old version.  The old version is still intact, so an
            # in-place attempt can reuse its blocks.
            if not (staged and AppManager._path_exists(dest_folder)
                    and AppManager._is_space_error(error)):
                raise
            if __debug__:
                logger.debug("staged install of %s did not fit; retrying in place", fullname)
            await AppManager._stream_package(
                download_url, fullname, dest_folder, False,
                download_url_size=download_url_size,
                progress_callback=progress_callback,
                space_callback=space_callback,
            )

        if __debug__: logger.debug("installed %s successfully", fullname)
        AppManager._del_modules_from_dir(dest_folder)
        return True

    @staticmethod
    async def _stream_package(download_url, fullname, dest_folder, staged,
                              download_url_size=None, progress_callback=None,
                              space_callback=None):
        """Stream one download into its install target and commit it.

        ``staged`` writes into ``data/appstore_install/<fullname>`` and renames
        the finished tree into ``apps/``.  The in-place path removes the old
        version first so its blocks can be reused.
        """
        from .. import extent as extent_files
        from ..net.download_manager import DownloadManager
        from .streaming_unzip import StreamingUnzip

        AppManager._ensure_install_root()
        stage = _INSTALL_ROOT + "/" + fullname
        ready_path = AppManager._marker_path(fullname, _READY_SUFFIX)
        direct_path = AppManager._marker_path(fullname, _DIRECT_SUFFIX)

        AppManager._remove_tree(stage)
        AppManager._remove_file(ready_path)
        if staged:
            target = stage
        else:
            # The old version's blocks are the room this install needs.  The
            # marker lets a reset remove a partial tree instead of leaving it
            # listed by the launcher.
            AppManager._remove_existing(dest_folder)
            AppManager._write_file(direct_path, b"")
            target = dest_folder

        if __debug__: logger.debug("streaming download+install %s -> %s", download_url, target)

        def make_extractor():
            return StreamingUnzip(
                target,
                expected_app_name=fullname,
                free_space_limit=lambda req: AppManager._check_free_space(".", req),
            )

        extractor = make_extractor()

        async def _space_handler(length, align):
            return await extent_files.open_writer(
                length, align, defrag_first=True, progress=space_callback)

        async def _chunk_callback(chunk):
            await extractor.feed_async(chunk, _space_handler)

        async def _restart_callback():
            # The server ignored Range and is sending the whole package again
            # from byte 0.  Throw away what the first body extracted so the
            # replay unpacks into an empty target.
            nonlocal extractor
            extractor.abort()
            AppManager._remove_tree(target)
            extractor = make_extractor()

        try:
            result = await DownloadManager.download_url(
                download_url,
                chunk_callback=_chunk_callback,
                total_size=download_url_size,
                progress_callback=progress_callback,
                restart_callback=_restart_callback,
            )
        except Exception as e:
            logger.error("download exception for %s: %s", fullname, e)
            AppManager._discard_attempt(staged, stage, dest_folder, fullname)
            raise RuntimeError(f"Download failed for {fullname}: {e}")

        if result is not True:
            AppManager._discard_attempt(staged, stage, dest_folder, fullname)
            raise RuntimeError(f"Download failed for {fullname}")

        try:
            extractor.finish()
            version = AppManager._stage_version(target, fullname)
            AppManager._write_file(ready_path, (version or "").encode())
            if staged:
                AppManager._promote_stage(stage, dest_folder, fullname)
        except Exception as e:
            logger.error("install exception for %s: %s", fullname, e)
            AppManager._discard_attempt(staged, stage, dest_folder, fullname)
            raise RuntimeError(f"Download failed for {fullname}: {e}")

        AppManager._remove_file(ready_path)
        AppManager._remove_file(direct_path)

    @staticmethod
    def _free_space(path):
        """Return the free bytes on the filesystem holding *path*, or None.

        MicroPython ``os.statvfs`` returns a tuple where index 0 is the block
        size and index 4 the free blocks available to an unprivileged user.
        """
        try:
            st = os.statvfs(path)
            return st[0] * st[4]
        except (OSError, AttributeError, IndexError):
            # statvfs not available or wrong shape – cannot check.
            return None

    @staticmethod
    def _check_free_space(path, required_bytes):
        """Raise RuntimeError if there is not enough free space."""
        free = AppManager._free_space(path)
        if free is None:
            return
        if free < required_bytes:
            pretty = required_bytes // 1024
            raise RuntimeError(
                "Not enough free space (%d KB available, %d KB needed)"
                % (free // 1024, pretty)
            )

    @staticmethod
    def _should_stage_install(dest_folder, download_url_size):
        """Decide whether an install can keep the old version in place.

        A fresh install always stages.  An update stages only when the free
        space covers the new payload next to the installed version; otherwise
        the old version has to be removed first so its blocks can be reused.
        """
        if not AppManager._path_exists(dest_folder):
            return True
        try:
            if not download_url_size or download_url_size <= 0:
                # Unknown size: try the safe path and fall back if it does not
                # fit (see download_and_install_package).
                return True
        except TypeError:
            return True
        free = AppManager._free_space(".")
        if free is None:
            return True
        return free >= download_url_size + _INSTALL_MARGIN

    @staticmethod
    def _is_space_error(error):
        return "Not enough free space" in str(error)

    @staticmethod
    def _path_exists(path):
        try:
            os.stat(path)
            return True
        except OSError:
            return False

    @staticmethod
    def _remove_existing(path):
        """Remove a directory, file or symlink at *path*, if present."""
        import shutil
        try:
            st = os.stat(path)
        except OSError:
            st = None
        if st is not None:
            try:
                if st[0] & 0x4000:
                    shutil.rmtree(path)
                    if __debug__: logger.debug("Removed existing folder: %s", path)
                else:
                    os.remove(path)
                    if __debug__: logger.debug("Removed existing file: %s", path)
                return
            except OSError:
                pass
        try:
            os.remove(path)
            if __debug__: logger.debug("Removed symlink: %s", path)
        except OSError:
            pass

    @staticmethod
    def _remove_tree(path):
        import shutil
        try:
            shutil.rmtree(path)
        except OSError:
            pass

    @staticmethod
    def _remove_file(path):
        try:
            os.remove(path)
        except OSError:
            pass

    @staticmethod
    def _write_file(path, data):
        with open(path, "wb") as handle:
            handle.write(data)

    @staticmethod
    def _marker_path(fullname, suffix):
        return _INSTALL_ROOT + "/" + fullname + suffix

    @staticmethod
    def _ensure_install_root():
        for path in ("data", _INSTALL_ROOT):
            try:
                os.mkdir(path)
            except OSError:
                pass

    @staticmethod
    def _read_manifest(path):
        """Return ``(fullname, version)`` from an app directory, or (None, None).

        An empty string means the manifest was readable but did not declare
        that field; real packages declare both.
        """
        try:
            import json
            manifest_path = path + "/MANIFEST.JSON"
            try:
                with open(manifest_path, "r") as handle:
                    data = json.load(handle)
            except OSError:
                with open(path + "/META-INF/MANIFEST.JSON", "r") as handle:
                    data = json.load(handle)
            return data.get("fullname") or "", data.get("version") or ""
        except Exception:
            return None, None

    @staticmethod
    def _stage_version(path, fullname):
        got_fullname, version = AppManager._read_manifest(path)
        if got_fullname is None:
            raise RuntimeError("staged install has no readable manifest for %s" % fullname)
        if got_fullname and got_fullname != fullname:
            raise RuntimeError(
                "staged install is for %s, expected %s" % (got_fullname, fullname))
        return version

    @staticmethod
    def _manifest_version(path):
        return AppManager._read_manifest(path)[1]

    @staticmethod
    def _promote_stage(stage, dest_folder, fullname):
        """Move a complete stage into place, keeping the old tree until then."""
        backup = _INSTALL_ROOT + "/" + _BACKUP_PREFIX + fullname
        had_old = AppManager._path_exists(dest_folder)
        if had_old:
            # A leftover backup cannot be the current version; the
            # destination is.
            AppManager._remove_tree(backup)
            os.rename(dest_folder, backup)
        try:
            os.rename(stage, dest_folder)
        except Exception:
            if had_old and not AppManager._path_exists(dest_folder):
                try:
                    os.rename(backup, dest_folder)
                except OSError:
                    pass
            raise
        AppManager._remove_tree(backup)

    @staticmethod
    def _discard_attempt(staged, stage, dest_folder, fullname):
        """Remove the artifacts of a failed install, keeping the old version."""
        if staged:
            AppManager._remove_tree(stage)
        else:
            AppManager._remove_tree(dest_folder)
        AppManager._remove_file(AppManager._marker_path(fullname, _READY_SUFFIX))
        AppManager._remove_file(AppManager._marker_path(fullname, _DIRECT_SUFFIX))
        backup = _INSTALL_ROOT + "/" + _BACKUP_PREFIX + fullname
        if not AppManager._path_exists(backup):
            return
        if AppManager._path_exists(dest_folder):
            AppManager._remove_tree(backup)
            return
        try:
            os.rename(backup, dest_folder)
        except OSError as e:
            logger.error("could not restore %s after a failed install: %s", fullname, e)

    @staticmethod
    def recover_interrupted_install():
        """Finish or discard an install interrupted by a reset or power loss.

        A ``.ready`` marker means the archive finished extracting and its
        manifest validated, so the staged tree can be promoted.  Without it
        the stage is partial and is deleted.  The in-place fallback writes a
        ``.direct`` marker so a half-written ``apps/`` tree is removed instead
        of being listed by the launcher.

        Returns True when an installed app changed, so the caller can refresh
        the app list.
        """
        root = _INSTALL_ROOT
        try:
            names = os.listdir(root)
        except OSError:
            return False

        apps = set()
        for name in names:
            if name.endswith(_READY_SUFFIX):
                apps.add(name[:-len(_READY_SUFFIX)])
            elif name.endswith(_DIRECT_SUFFIX):
                apps.add(name[:-len(_DIRECT_SUFFIX)])
            elif name.startswith(_BACKUP_PREFIX):
                apps.add(name[len(_BACKUP_PREFIX):])
            else:
                apps.add(name)

        changed = False
        for fullname in apps:
            stage = root + "/" + fullname
            backup = root + "/" + _BACKUP_PREFIX + fullname
            dest = "apps/" + fullname
            ready_path = AppManager._marker_path(fullname, _READY_SUFFIX)
            direct_path = AppManager._marker_path(fullname, _DIRECT_SUFFIX)
            ready = AppManager._path_exists(ready_path)
            direct = AppManager._path_exists(direct_path)

            if ready:
                if not AppManager._path_exists(stage):
                    # The in-place path, or a swap that already completed,
                    # wrote .ready; there is nothing to promote.
                    pass
                else:
                    try:
                        version = AppManager._stage_version(stage, fullname)
                    except Exception as e:
                        logger.warning("discarding unreadable staged install %s: %s", fullname, e)
                        version = None
                    if version is None:
                        AppManager._remove_existing(stage)
                    elif version and AppManager._manifest_version(dest) == version:
                        # The swap completed before the marker was removed.
                        AppManager._remove_existing(stage)
                    else:
                        logger.warning("finishing interrupted install of %s", fullname)
                        AppManager._promote_stage(stage, dest, fullname)
                        changed = True
            elif direct:
                if AppManager._path_exists(dest):
                    logger.warning("removing partial in-place install of %s", fullname)
                    AppManager._remove_tree(dest)
                    changed = True
            else:
                AppManager._remove_existing(stage)

            if AppManager._path_exists(backup):
                if AppManager._path_exists(dest):
                    AppManager._remove_tree(backup)
                else:
                    try:
                        os.rename(backup, dest)
                        changed = True
                    except OSError as e:
                        logger.error("could not restore %s from backup: %s", fullname, e)

            AppManager._remove_file(ready_path)
            AppManager._remove_file(direct_path)

        return changed

    @staticmethod
    def uninstall_app(app_fullname):
        import shutil
        try:
            shutil.rmtree(f"apps/{app_fullname}") # never in builtin/apps because those can't be uninstalled
        except Exception as e:
            logger.error("Removing app_folder apps/%s got error: %s", app_fullname, e)
        try:
            shutil.rmtree(f"prefs/{app_fullname}")
        except Exception as e:
            if __debug__:
                logger.debug("Removing prefs/%s got error: %s", app_fullname, e)
        try:
            shutil.rmtree(f"cache/{app_fullname}")
        except Exception as e:
            if __debug__:
                logger.debug("Removing cache/%s got error: %s", app_fullname, e)
        AppManager._remove_tree(_INSTALL_ROOT + "/" + app_fullname)
        AppManager._remove_tree(_INSTALL_ROOT + "/" + _BACKUP_PREFIX + app_fullname)
        AppManager._remove_file(AppManager._marker_path(app_fullname, _READY_SUFFIX))
        AppManager._remove_file(AppManager._marker_path(app_fullname, _DIRECT_SUFFIX))
        AppManager._del_modules_from_dir(f"apps/{app_fullname}")
        AppManager.refresh_apps()

    @staticmethod
    def install_mpk(temp_zip_path, dest_folder):
        import shutil
        import os
        from .. import extent as extent_files
        from .streaming_unzip import StreamingUnzip

        try:
            # Step 1: Remove any existing (possibly partial) install or symlink
            AppManager._remove_existing(dest_folder)

            # Step 2: Stream-extract the file in chunks
            if __debug__: logger.debug("Unzipping to: %s", dest_folder)

            dest_name = dest_folder.rstrip(os.sep).split(os.sep)[-1]
            extractor = StreamingUnzip(
                dest_folder,
                expected_app_name=dest_name,
                free_space_limit=lambda req: AppManager._check_free_space(".", req),
            )

            f = open(temp_zip_path, "rb")
            try:
                def _space_handler(length, align):
                    # Reserving an extent may defragment the filesystem, which
                    # moves files. An open handle would then read blocks that
                    # the move freed, so close the archive around the call and
                    # resume from the same position afterwards. No UI to
                    # yield to here: this path is synchronous.
                    nonlocal f
                    position = f.tell()
                    f.close()
                    try:
                        return extent_files.Writer(length, align)
                    finally:
                        f = open(temp_zip_path, "rb")
                        f.seek(position)

                while True:
                    chunk = f.read(4096)
                    if not chunk:
                        break
                    extractor.feed_all(chunk, _space_handler)
            finally:
                f.close()
            extractor.finish()

            if __debug__: logger.debug("Unzipped successfully")
            # Step 3: Clean up
            os.remove(temp_zip_path)
            if __debug__: logger.debug("Removed temporary .mpk file")
        except Exception as e:
            logger.error("install_mpk got exception, will attempt cleanup: %s", e)
            try:
                import shutil
                shutil.rmtree(dest_folder)
            except Exception:
                pass
            try:
                os.remove(temp_zip_path)
            except Exception as e:
                logger.error("install_mpk got os.remove exception: %s", e)
                import sys
                sys.print_exception(e)
            raise
        AppManager._del_modules_from_dir(dest_folder)
        AppManager.refresh_apps()

    @staticmethod
    def compare_versions(ver1: str, ver2: str) -> bool:
        """Compare two version numbers (e.g., '1.2.3' vs '4.5.6').
        Returns True if ver1 is greater than ver2, False otherwise.
        Invalid or empty version numbers also result in False."""
        try:
            v1_parts = [int(x) for x in ver1.split('.')]
            v2_parts = [int(x) for x in ver2.split('.')]
        except ValueError as e:
            logger.error("Invalid input, got error: %s", e)
            return False
        for i in range(max(len(v1_parts), len(v2_parts))):
            v1 = v1_parts[i] if i < len(v1_parts) else 0
            v2 = v2_parts[i] if i < len(v2_parts) else 0
            if v1 > v2:
                return True
            if v1 < v2:
                return False
        return False

    @staticmethod
    def is_builtin_app(app_fullname):
        return AppManager.is_installed_by_path(f"builtin/apps/{app_fullname}")

    @staticmethod
    def is_overridden_builtin_app(app_fullname):
        return AppManager.is_installed_by_path(f"apps/{app_fullname}") and AppManager.is_installed_by_path(f"builtin/apps/{app_fullname}")

    @staticmethod
    def is_update_available(app_fullname, new_version):
        appdir = f"apps/{app_fullname}"
        builtinappdir = f"builtin/apps/{app_fullname}"
        installed_app=AppManager.get(app_fullname)
        if not installed_app:
            return False
        return AppManager.compare_versions(new_version, installed_app.version)

    @staticmethod
    def is_installed_by_path(dir_path):
        try:
            if os.stat(dir_path)[0] & 0x4000:
                if __debug__: logger.debug("is_installed_by_path: %s found, checking manifest...", dir_path)
                for manifest in (f"{dir_path}/MANIFEST.JSON", f"{dir_path}/META-INF/MANIFEST.JSON"):
                    try:
                        if os.stat(manifest)[0] & 0x8000:
                            return True
                    except OSError:
                        continue
        except OSError:
            if __debug__: logger.debug("is_installed_by_path got OSError for %s", dir_path)
            pass # Skip if directory or manifest doesn't exist
        return False

    @staticmethod
    def is_installed_by_name(app_fullname):
        if __debug__: logger.debug("Checking if app %s is installed...", app_fullname)
        return AppManager.is_installed_by_path(f"apps/{app_fullname}") or AppManager.is_installed_by_path(f"builtin/apps/{app_fullname}")

    @staticmethod
    def execute_script(script_source, classname, cwd=None, app_fullname=None, intent=None, result_callback=None):
        """Run an app entrypoint file by importing its module. Returns True if successful."""
        import utime # for timing read and compile
        import _thread
        import sys

        def _start_activity(main_activity, source_name):
            if main_activity:
                from mpos.activity_navigator import ActivityNavigator
                from .intent import Intent

                if intent is None:
                    launch_intent = Intent(activity_class=main_activity, app_fullname=app_fullname)
                else:
                    launch_intent = intent
                    launch_intent.activity_class = main_activity
                    launch_intent.app_fullname = app_fullname

                start_time = utime.ticks_ms()
                ActivityNavigator._launch_activity(launch_intent, result_callback=result_callback)
                end_time = utime.ticks_diff(utime.ticks_ms(), start_time)
                if __debug__: logger.debug("_launch_activity took %sms (%s)", end_time, source_name)
                return True
            logger.warning("could not find app's main_activity %s", classname)
            return False

        thread_id = _thread.get_ident()
        compile_name = script_source
        executed_name = compile_name
        if cwd and cwd != "/":
            cwd = cwd.rstrip("/")
        if __debug__: logger.debug("Thread %s: executing script with cwd: %s", thread_id, cwd)
        try:
            if __debug__: logger.debug("Thread %s: starting script", thread_id)
            path_before = sys.path[:]  # Make a copy, not a reference
            path_to_add = cwd
            is_package = False
            app = None
            if app_fullname:
                app = AppManager.get(app_fullname)
            if app and app.installed_path and script_source.startswith(app.installed_path + "/"):
                entrypoint = script_source[len(app.installed_path) + 1:]
                pkg = AppManager._package_info(app, entrypoint)
                if pkg:
                    parent, module_name = pkg
                    path_to_add = parent
                    is_package = True

            if path_to_add:
                if path_to_add in sys.path:
                    sys.path.remove(path_to_add)
                sys.path.insert(0, path_to_add)
            if not is_package:
                AppManager._del_shadowed_modules(path_to_add)
            try:
                if is_package:
                    try:
                        AppManager._del_module_tree(module_name)
                        start_time = utime.ticks_ms()
                        module = __import__(module_name, None, None, [classname])
                        import_time = utime.ticks_diff(utime.ticks_ms(), start_time)
                        executed_name = getattr(module, "__file__", script_source)
                        if __debug__: logger.debug("importing module %s took %sms", module_name, import_time)
                        return _start_activity(getattr(module, classname, None), executed_name)
                    except Exception as import_error:
                        logger.warning(
                            "failed importing app module %s from %s: %s", module_name, compile_name, import_error
                        )
                        sys.print_exception(import_error)
                        from mpos.ui.errordialog import show_app_error_dialog
                        show_app_error_dialog(
                            app_fullname, import_error, is_lifecycle=False
                        )
                        return False
                else:
                    module_name = script_source.rsplit("/", 1)[-1]
                    if "." in module_name:
                        module_name = module_name.rsplit(".", 1)[0]
                    previous_module = sys.modules.get(module_name, None)
                    had_previous_module = module_name in sys.modules
                    try:
                        if had_previous_module:
                            del sys.modules[module_name]
                        start_time = utime.ticks_ms()
                        module = __import__(module_name)
                        import_time = utime.ticks_diff(utime.ticks_ms(), start_time)
                        executed_name = getattr(module, "__file__", script_source)
                        if __debug__: logger.debug("importing module %s took %sms", module_name, import_time)
                        return _start_activity(getattr(module, classname, None), executed_name)
                    except Exception as import_error:
                        logger.warning(
                            "failed importing app module %s from %s: %s", module_name, compile_name, import_error
                        )
                        sys.print_exception(import_error)
                        from mpos.ui.errordialog import show_app_error_dialog
                        show_app_error_dialog(
                            app_fullname, import_error, is_lifecycle=False
                        )
                        return False
                    finally:
                        if had_previous_module:
                            sys.modules[module_name] = previous_module
                        elif module_name in sys.modules:
                            del sys.modules[module_name]
            except Exception as e:
                logger.error("Thread %s: exception during execution:", thread_id)
                sys.print_exception(e)
                from mpos.ui.errordialog import show_app_error_dialog
                show_app_error_dialog(
                    app_fullname, e, is_lifecycle=False
                )
                return False
            finally:
                # Always restore sys.path, even if we return early or raise an exception
                if __debug__: logger.debug("Thread %s: script %s finished, restoring sys.path from %s to %s", thread_id, executed_name, sys.path, path_before)
                sys.path = path_before
        except Exception as e:
            logger.error("Thread %s: error:", thread_id)
            import sys
            sys.print_exception(e)
            return False

    @staticmethod
    def start_app(fullname, intent=None, result_callback=None):
        """Start an app by fullname. Returns True if successful.

        If ``intent`` is provided, the app's main launcher activity receives it
        (typically via Activity.getIntent()). This is how "Open With" passes a
        file path to the target app.

        If ``result_callback`` is provided, it is attached to the launched
        activity so the app can return a result via Activity.finish().
        """
        import utime
        start_time = utime.ticks_ms()
        app = AppManager.get(fullname)
        if not app:
            logger.warning("start_app can't find app %s", fullname)
            return False
        if not app.installed_path:
            logger.warning("start_app can't start %s because no it doesn't have an installed_path", fullname)
            return False
        if not app.main_launcher_activity:
            logger.error("app %s has no main_launcher_activity in manifest; cannot start", fullname)
            return False
        entrypoint = app.main_launcher_activity.get('entrypoint')
        classname = app.main_launcher_activity.get("classname")
        if not entrypoint or not classname:
            logger.error("app %s main_launcher_activity is missing entrypoint or classname", fullname)
            return False
        entrypoint_path = app.installed_path + "/" + entrypoint
        entrypoint_dir = app.installed_path
        if "/" in entrypoint:
            entrypoint_dir = entrypoint_path.rsplit("/", 1)[0]
        # Starting the activity that is already in front would run a second
        # copy of it. For an app with a native engine that means stopping the
        # core and remapping it under the copy that is still ticking, which
        # crashes the board. Only the top activity is skipped: a start of an
        # app that is further down the stack is how it is brought back, and a
        # start that carries an intent is how a file is opened in one.
        if intent is None and result_callback is None:
            import mpos.ui.view as view
            running = view.screen_stack[-1][0] if view.screen_stack else None
            if (getattr(running, "appFullName", None) == fullname
                    and type(running).__name__ == classname):
                logger.warning(
                    "start_app: %s %s is already in front",
                    fullname, classname)
                return True
        result = AppManager.execute_script(
            entrypoint_path,
            classname,
            entrypoint_dir,
            app_fullname=fullname,
            intent=intent,
            result_callback=result_callback,
        )
        # Launchers have the bar, other apps don't have it
        import mpos.ui
        if app.is_valid_launcher():
            mpos.ui.topmenu.open_bar()
        else:
            mpos.ui.topmenu.close_bar()
        end_time = utime.ticks_diff(utime.ticks_ms(), start_time)
        if __debug__: logger.debug("start_app() took %sms", end_time)
        return result

    @classmethod
    def _import_service_from_spec(cls, spec):
        app = cls.get(spec["fullname"])
        if app is None or not app.installed_path:
            return None
        import sys
        entrypoint = spec["entrypoint"]
        classname = spec["classname"]
        path_before = sys.path[:]
        try:
            pkg = cls._package_info(app, entrypoint)
            if pkg:
                parent, module_name = pkg
                if parent and parent not in sys.path:
                    sys.path.insert(0, parent)
                cls._del_module_tree(module_name)
                module = __import__(module_name, None, None, [classname])
            else:
                entrypoint_path = app.installed_path + "/" + entrypoint
                cwd = entrypoint_path.rsplit("/", 1)[0] if "/" in entrypoint else app.installed_path
                if cwd and cwd not in sys.path:
                    sys.path.insert(0, cwd)
                module_name = entrypoint.rsplit("/", 1)[-1].rsplit(".", 1)[0]
                module = __import__(module_name)
            return getattr(module, classname, None)
        except Exception as e:
            logger.error("failed to import service %s from %s: %s", classname, app.fullname, e)
            return None
        finally:
            sys.path = path_before

    @classmethod
    def get_services_for_action(cls, action):
        """Returns list of (app_fullname, ServiceClass) for services matching action."""
        results = []
        for spec in cls._service_specs.get(action, []):
            service_cls = cls._import_service_from_spec(spec)
            if service_cls:
                results.append((spec["fullname"], service_cls))
        for fullname, service_cls in cls._service_registry.get(action, []):
            results.append((fullname, service_cls))
        return results

    @classmethod
    def _start_service_instance(cls, fullname, service_cls):
        from .intent import Intent

        boot_intent = Intent(action="boot_completed")
        instance = service_cls()
        instance.appFullName = fullname
        instance.onCreate()
        instance.onStart(boot_intent)
        if __debug__: logger.debug("started %s from %s", service_cls.__name__, fullname)
        return instance

    @classmethod
    async def _run_deferred_boot_service(cls, spec):
        import asyncio
        await asyncio.sleep(spec["delay_s"])
        service_cls = cls._import_service_from_spec(spec)
        if service_cls is None:
            return
        try:
            cls._start_service_instance(spec["fullname"], service_cls)
        except Exception as e:
            logger.error("failed to start deferred service %s from %s: %s",
                         spec["classname"], spec["fullname"], e)
            import sys
            sys.print_exception(e)

    @classmethod
    def start_boot_services(cls):
        import sys
        from mpos.task_manager import TaskManager

        specs = cls._service_specs.get("boot_completed", [])
        framework_services = cls._service_registry.get("boot_completed", [])

        deferred = [s for s in specs if s.get("delay_s", 0) > 0]
        immediate = [s for s in specs if s.get("delay_s", 0) == 0]

        if not immediate and not framework_services and not deferred:
            if __debug__: logger.debug("no boot services found")
            return

        for spec in immediate:
            try:
                service_cls = cls._import_service_from_spec(spec)
                if service_cls:
                    cls._start_service_instance(spec["fullname"], service_cls)
            except Exception as e:
                logger.error("failed to start %s from %s: %s",
                             spec["classname"], spec["fullname"], e)
                sys.print_exception(e)

        for fullname, service_cls in framework_services:
            try:
                cls._start_service_instance(fullname, service_cls)
            except Exception as e:
                logger.error("failed to start %s from %s: %s",
                             service_cls.__name__, fullname, e)
                sys.print_exception(e)

        if deferred:
            if __debug__: logger.debug("scheduling %d deferred boot services", len(deferred))
            for spec in deferred:
                TaskManager.create_task(cls._run_deferred_boot_service(spec))

    @staticmethod
    def restart_launcher():
        """Restart the launcher by stopping all activities and starting the launcher app."""
        import mpos.ui
        if __debug__: logger.debug("restart_launcher")
        # Stop all apps
        mpos.ui.remove_and_stop_all_activities()
        # No need to stop the other launcher first, because it exits after building the screen
        return AppManager.start_app(AppManager.get_launcher().fullname)
