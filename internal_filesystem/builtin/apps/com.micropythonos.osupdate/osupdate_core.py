import logging

import random
import time
import ujson

from mpos import (
    AppManager,
    ConnectivityManager,
    TaskManager,
    DownloadManager,
    DeviceInfo,
    BuildInfo,
    NotificationManager,
    Notification,
    Intent,
)
from mpos.platform import p4_chip_revision

logger = logging.getLogger(__name__)


class UpdateState:
    IDLE = "idle"
    WAITING_WIFI = "waiting_wifi"
    CHECKING_UPDATE = "checking_update"
    UPDATE_AVAILABLE = "update_available"
    NO_UPDATE = "no_update"
    DOWNLOADING = "downloading"
    DOWNLOAD_PAUSED = "download_paused"
    COMPLETED = "completed"
    ERROR = "error"


_SET_BOOT_ERROR_MESSAGES = (
    ("esp_err_ota_validate_failed", "Update is invalid. If it got corrupted during download, please try again."),
    ("esp_err_ota_partition_conflict", "Cannot overwrite the running partition. Please try again."),
    ("esp_err_ota_select_info_invalid", "Update partition information is invalid. Please try again."),
    ("esp_err_ota_small_sec_ver", "This update's security version is too old. Please check for a newer update."),
    ("esp_err_ota_rollback_failed", "Could not activate the update because rollback failed. Please try again."),
    ("esp_err_ota_rollback_invalid_state", "Current update is still pending validation. Please restart and try again."),
)


def format_set_boot_error(e):
    raw = str(e)
    error_lower = raw.lower()
    for marker, message in _SET_BOOT_ERROR_MESSAGES:
        if marker in error_lower:
            return raw, message
    return raw, "Could not activate the update. Please try again."


class UpdateDownloader:
    CHUNK_SIZE = 4096

    def __init__(self, partition_module=None, connectivity_manager=None, download_manager=None):
        self.partition_module = partition_module
        self.connectivity_manager = connectivity_manager
        self.download_manager = download_manager if download_manager else DownloadManager
        self.simulate = False

        self.is_paused = False
        self.bytes_written_so_far = 0
        self.total_size_expected = 0

        self._current_partition = None
        self._block_index = 0
        self._chunk_buffer = b''
        self._should_continue = True
        self._progress_callback = None

        if self.partition_module is None:
            try:
                from esp32 import Partition
                self.partition_module = Partition
            except ImportError:
                if __debug__: logger.debug("Partition module not available, will simulate")
                self.simulate = True

    def _setup_partition(self):
        if not self.simulate and self._current_partition is None:
            from mpos.partitions import get_next_update_partition
            self._current_partition = get_next_update_partition(
                partition_module=self.partition_module
            )
            if __debug__: logger.debug("writing to partition: %s", self._current_partition)

    def reset(self):
        """Forget a partial download (used when the target URL changes)."""
        self.is_paused = False
        self.bytes_written_so_far = 0
        self.total_size_expected = 0
        self._current_partition = None
        self._block_index = 0
        self._chunk_buffer = b''
        self._should_continue = True
        self._total_bytes_received = 0

    async def _process_chunk(self, chunk):
        if not self._should_continue:
            return

        if self.connectivity_manager:
            is_online = self.connectivity_manager.is_online()
        elif ConnectivityManager._instance:
            is_online = ConnectivityManager._instance.is_online()
        else:
            is_online = True

        if not is_online:
            if __debug__: logger.debug("network lost during chunk processing")
            self.is_paused = True
            raise OSError(-113, "Network lost during download")

        self._total_bytes_received += len(chunk)

        self._chunk_buffer += chunk

        while len(self._chunk_buffer) >= self.CHUNK_SIZE:
            block = self._chunk_buffer[:self.CHUNK_SIZE]
            self._chunk_buffer = self._chunk_buffer[self.CHUNK_SIZE:]

            if not self.simulate:
                self._current_partition.writeblocks(self._block_index, block)

            self._block_index += 1
            self.bytes_written_so_far += len(block)

    async def _flush_buffer(self):
        if self._chunk_buffer:
            remaining = len(self._chunk_buffer)
            padded = self._chunk_buffer + b'\xFF' * (self.CHUNK_SIZE - remaining)
            if __debug__: logger.debug("padding final chunk from %d to %d bytes", remaining, self.CHUNK_SIZE)

            if not self.simulate:
                self._current_partition.writeblocks(self._block_index, padded)

            self.bytes_written_so_far += self.CHUNK_SIZE
            self._chunk_buffer = b''

            if self._progress_callback and self.total_size_expected > 0:
                percent = (self.bytes_written_so_far / self.total_size_expected) * 100
                await self._progress_callback(min(percent, 100.0))

    async def download_and_install(self, url, progress_callback=None, speed_callback=None, should_continue_callback=None):
        result = {
            'success': False,
            'bytes_written': 0,
            'total_size': 0,
            'error': None,
            'paused': False
        }

        self._progress_callback = progress_callback
        self._should_continue = True
        self._total_bytes_received = 0

        try:
            self._setup_partition()

            self._block_index = self.bytes_written_so_far // self.CHUNK_SIZE

            headers = None
            if self.bytes_written_so_far > 0:
                headers = {'Range': f'bytes={self.bytes_written_so_far}-'}
                if __debug__: logger.debug("resuming from byte %d", self.bytes_written_so_far)

            dm = self.download_manager

            async def chunk_handler(chunk):
                if should_continue_callback and not should_continue_callback():
                    self._should_continue = False
                    raise Exception("Download cancelled by user")
                await self._process_chunk(chunk)

            async def size_handler(total):
                if total:
                    self.total_size_expected = total

            if self.bytes_written_so_far == 0:
                self.total_size_expected = 0

            if __debug__: logger.debug("starting async download from %s", url)
            success = await dm.download_url(
                url,
                chunk_callback=chunk_handler,
                progress_callback=progress_callback,
                speed_callback=speed_callback,
                headers=headers,
                size_callback=size_handler
            )

            if success:
                await self._flush_buffer()

                if self.total_size_expected and self.bytes_written_so_far < self.total_size_expected:
                    result['error'] = (
                        "Download incomplete: %d of %d bytes"
                        % (self.bytes_written_so_far, self.total_size_expected)
                    )
                    return result

                result['success'] = True
                result['bytes_written'] = self.bytes_written_so_far
                result['total_size'] = self.bytes_written_so_far

                if self._progress_callback:
                    await self._progress_callback(100.0)

                self.is_paused = False
                self.bytes_written_so_far = 0
                self.total_size_expected = 0
                self._current_partition = None
                self._block_index = 0
                self._chunk_buffer = b''
                self._total_bytes_received = 0

                if __debug__: logger.debug("download complete (%d bytes)", result["bytes_written"])
            else:
                result['error'] = "Download failed"
                result['bytes_written'] = self.bytes_written_so_far
                result['total_size'] = self.total_size_expected

        except Exception as e:
            error_msg = str(e)
            if __debug__: logger.debug("error_msg: %s", error_msg)

            if "cancelled" in error_msg.lower():
                result['error'] = error_msg
                result['bytes_written'] = self.bytes_written_so_far
                result['total_size'] = self.total_size_expected
            elif DownloadManager.is_network_error(e):
                logger.warning("network error, pausing download: %s", e)

                if self._chunk_buffer:
                    buffer_len = len(self._chunk_buffer)
                    if __debug__: logger.debug("discarding %d bytes from buffer", buffer_len)
                    self._chunk_buffer = b''

                self.is_paused = True
                result['paused'] = True
                result['bytes_written'] = self.bytes_written_so_far
                result['total_size'] = self.total_size_expected
                if __debug__: logger.debug("will resume from byte %d", self.bytes_written_so_far)
            else:
                result['error'] = error_msg
                result['bytes_written'] = self.bytes_written_so_far
                result['total_size'] = self.total_size_expected
                logger.error("download error: %s", e)

        return result

    def set_boot_partition_and_restart(self):
        if self.simulate:
            if __debug__: logger.debug("simulating restart (desktop mode)")
            return

        try:
            from mpos.partitions import get_next_update_partition
            next_partition = get_next_update_partition(
                partition_module=self.partition_module
            )
            logger.warning("setting boot partition to: %s", next_partition)
            next_partition.set_boot()
            logger.warning("boot partition set, restarting")

            import machine
            machine.reset()
        except Exception as e:
            logger.error("error setting boot partition: %s", e)
            raise


_UPDATE_MIRRORS = (
    "https://updates.micropythonos.com",
    "https://updates.micropythonos.org",
)


def get_update_id():
    """The <id> of this board's osupdate_<id>.json: its hardware id, except on
    an ESP32-P4 of chip revision v3.x.

    Those boards have the same hardware id as the ones with an older chip, but
    cannot start the image that file offers, so they ask for the esp32p4-rev3
    image by name.
    """
    revision = p4_chip_revision()
    if revision is not None and revision[0] >= 3:
        return "esp32p4-rev3"
    return DeviceInfo.hardware_id


class UpdateChecker:

    def __init__(self, download_manager=None, json_module=None, rng=None):
        self.download_manager = download_manager if download_manager else DownloadManager
        self.json = json_module if json_module else ujson
        self.rng = rng if rng else random
        # Track which mirror was used for the current check so that the
        # download_url returned by that mirror is used for the download too.
        self._chosen_mirror = None

    def get_update_url(self, hardware_id):
        idx = self.rng.getrandbits(1) % len(_UPDATE_MIRRORS)
        self._chosen_mirror = _UPDATE_MIRRORS[idx]
        return f"{self._chosen_mirror}/osupdate_{hardware_id}.json"

    async def fetch_update_info(self, hardware_id):
        url = self.get_update_url(hardware_id)
        if __debug__: logger.debug("fetching %s", url)

        try:
            response_data = await self.download_manager.download_url(url)

            try:
                update_data = self.json.loads(response_data)
            except Exception as e:
                raise ValueError(f"Invalid JSON in update file: {e}")

            required_fields = ['version', 'download_url', 'changelog']
            missing_fields = [f for f in required_fields if f not in update_data]
            if missing_fields:
                raise ValueError(
                    f"Update file missing required fields: {', '.join(missing_fields)}"
                )

            if __debug__: logger.debug("version %s, url %s", update_data["version"], update_data["download_url"])

            return update_data

        except Exception as e:
            logger.error("error fetching update info: %s", e)
            raise

    def is_update_available(self, remote_version, current_version):
        return AppManager.compare_versions(remote_version, current_version) > 0


def _get_version_comparison(remote_version, current_version):
    is_newer = AppManager.compare_versions(remote_version, current_version)
    is_older = AppManager.compare_versions(current_version, remote_version)
    if is_newer > 0:
        return "newer"
    elif is_older > 0:
        return "older"
    return "same"


def round_up_to_multiple(n, multiple):
    return ((n + multiple - 1) // multiple) * multiple


class UpdateManager:
    _instance = None

    BOOT_CHECK_INTERVAL = 60 * 60 * 24 # how often to check for updates
    LOOP_POLL_INTERVAL = 60 # granularity for the _run_loop wait loop
    WIFI_WAIT_TIMEOUT = 300
    WIFI_CHECK_INTERVAL = 5
    # A paused download resumes automatically while the link is up, so a
    # server that keeps dropping the body would otherwise retry forever with
    # no way out. After this many consecutive pauses, hand control back to
    # the user with an error and the Retry button.
    MAX_DOWNLOAD_RETRIES = 3

    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self):
        if UpdateManager._instance is not None:
            raise RuntimeError("Use UpdateManager.get_instance()")
        self.update_checker = UpdateChecker()
        self.update_downloader = UpdateDownloader()
        self.current_state = UpdateState.IDLE
        self.connectivity_manager = None
        self._update_info = None
        self._state_callback = None
        self._running = False
        self._check_in_progress = False
        self._last_check_ts = None
        self._suppress_notifications = False

    def set_state_callback(self, callback):
        self._state_callback = callback

    def clear_state_callback(self):
        self._state_callback = None

    @property
    def suppress_notifications(self):
        return self._suppress_notifications

    @suppress_notifications.setter
    def suppress_notifications(self, value):
        self._suppress_notifications = bool(value)

    def set_state(self, new_state):
        if __debug__: logger.debug("state %s -> %s", self.current_state, new_state)
        self.current_state = new_state
        if self._state_callback:
            self._state_callback(new_state)

    def get_state(self):
        return self.current_state

    def get_update_info(self):
        return self._update_info

    def _network_changed(self, online):
        if __debug__: logger.debug("network %s", "ONLINE" if online else "OFFLINE")
        if not online:
            if self.current_state == UpdateState.IDLE or self.current_state == UpdateState.CHECKING_UPDATE:
                self.set_state(UpdateState.WAITING_WIFI)
            elif self.current_state == UpdateState.ERROR:
                self.set_state(UpdateState.WAITING_WIFI)
        else:
            if self.current_state == UpdateState.IDLE or self.current_state == UpdateState.WAITING_WIFI:
                self.set_state(UpdateState.CHECKING_UPDATE)
                TaskManager.create_task(self.check_for_update())
            elif self.current_state == UpdateState.ERROR:
                if __debug__: logger.debug("retrying update check after network came back")
                self.set_state(UpdateState.CHECKING_UPDATE)
                TaskManager.create_task(self.check_for_update())

    def _notify_update_available(self):
        if self._suppress_notifications:
            if __debug__: logger.debug("suppressing notification (OSUpdate in foreground)")
            return
        info = self._update_info or {}
        version = info.get("version")
        details = "Tap to open OS updater"
        if version:
            details = "Version " + str(version) + " is available"

        NotificationManager.notify(
            Notification(
                notification_id="osupdate.update_available",
                icon="M:builtin/apps/com.micropythonos.osupdate/icon_64x64.png",
                title="OS update available",
                text=details,
                priority=Notification.PRIORITY_HIGH,
                intent=Intent(app_fullname="com.micropythonos.osupdate"),
                auto_cancel=True,
                app_fullname="com.micropythonos.osupdate",
            )
        )

    def _clear_update_available_notification(self):
        NotificationManager.cancel("osupdate.update_available")

    def start(self):
        self._running = True
        self.connectivity_manager = ConnectivityManager.get()
        self.connectivity_manager.register_callback(self._network_changed)
        TaskManager.create_task(self._run_loop())

    async def _run_loop(self):
        while self._running:
            if self._check_in_progress:
                await TaskManager.sleep(1)
                continue

            if self.connectivity_manager.is_online():
                await self.check_for_update()
                if self.current_state == UpdateState.UPDATE_AVAILABLE:
                    self._notify_update_available()
            else:
                if __debug__: logger.debug("offline, skipping check")

            for _ in range(self.BOOT_CHECK_INTERVAL // self.LOOP_POLL_INTERVAL):
                if not self._running:
                    return
                await TaskManager.sleep(self.LOOP_POLL_INTERVAL)

    def stop(self):
        if __debug__: logger.debug("stopping")
        self._running = False
        if self.connectivity_manager:
            self.connectivity_manager.unregister_callback(self._network_changed)

    def check_for_update_now(self):
        """Kick off an update check now. Resets any stale check still in flight."""
        self._check_in_progress = False
        self._last_check_ts = None
        TaskManager.create_task(self.check_for_update())

    async def check_for_update(self):
        if self._check_in_progress:
            return
        # deduplicate against _network_changed callback triggering first check
        # before _run_loop initial delay expires; 60s cooldown still allows 24h rechecks.
        # _last_check_ts starts as None: on ESP32 ticks_ms() counts from boot, so
        # treating "never checked" as 0 would block the first check for 60s of uptime.
        now = time.ticks_ms()
        if self._last_check_ts is not None and now - self._last_check_ts < 60000:
            return
        self._last_check_ts = now
        self._check_in_progress = True
        try:
            self.set_state(UpdateState.CHECKING_UPDATE)
            update_id = get_update_id()
            if __debug__: logger.debug("checking for updates (id=%s)", update_id)
            update_info = await self.update_checker.fetch_update_info(update_id)
            comparison = _get_version_comparison(
                update_info["version"],
                BuildInfo.version.release
            )
            self._update_info = {
                "version": update_info["version"],
                "download_url": update_info["download_url"],
                "changelog": update_info["changelog"],
                "comparison": comparison,
            }
            if comparison == "newer":
                self.set_state(UpdateState.UPDATE_AVAILABLE)
                self._notify_update_available()
            else:
                self.set_state(UpdateState.NO_UPDATE)
                self._clear_update_available_notification()
        except ValueError:
            self.set_state(UpdateState.ERROR)
            self._clear_update_available_notification()
        except RuntimeError:
            self.set_state(UpdateState.ERROR)
            self._clear_update_available_notification()
        except Exception as e:
            logger.error("check_for_update got exception: %s", e)
            if DownloadManager.is_network_error(e):
                if self._link_is_up():
                    logger.warning("server unreachable while the WiFi link is up")
                    self.set_state(UpdateState.ERROR)
                else:
                    logger.warning("network error while checking for updates, waiting for WiFi")
                    self.set_state(UpdateState.WAITING_WIFI)
            else:
                self.set_state(UpdateState.ERROR)
            self._clear_update_available_notification()
        finally:
            self._check_in_progress = False

    def _link_is_up(self):
        """True when the WiFi station has a live link, read from the driver.

        is_online() is refreshed by an 8 second timer, so right after a
        reconnect it can still say False while the link is up. Classifying a
        failed fetch with it put the app in "Waiting for WiFi" while the
        status bar showed a connected network.
        """
        if self.connectivity_manager is None:
            return False
        is_wifi_connected = getattr(self.connectivity_manager, "is_wifi_connected", None)
        if is_wifi_connected is not None:
            return bool(is_wifi_connected())
        return bool(self.connectivity_manager.is_online())

    async def start_download(self, url, progress_callback=None, speed_callback=None, should_continue_callback=None):
        pauses = 0
        while True:
            if should_continue_callback and not should_continue_callback():
                return {
                    'success': False,
                    'cancelled': True,
                    'bytes_written': self.update_downloader.bytes_written_so_far,
                    'total_size': self.update_downloader.total_size_expected,
                }

            result = await self.update_downloader.download_and_install(
                url,
                progress_callback=progress_callback,
                speed_callback=speed_callback,
                should_continue_callback=should_continue_callback
            )

            if result['success']:
                self.set_state(UpdateState.COMPLETED)
                return result

            if result.get('paused'):
                pauses += 1
                bytes_written = result.get('bytes_written', 0)
                total_size = result.get('total_size', 0)
                percent = (bytes_written / total_size * 100) if total_size > 0 else 0
                if __debug__: logger.debug("download paused at %.1f%% (%d/%d bytes)", percent, bytes_written, total_size)

                if pauses > self.MAX_DOWNLOAD_RETRIES:
                    logger.warning("download paused %d times in a row, giving up", pauses - 1)
                    self.set_state(UpdateState.ERROR)
                    return result

                self.set_state(UpdateState.DOWNLOAD_PAUSED)

                ok = await self._wait_for_wifi_retry(should_continue_callback)
                if not ok:
                    # Leave a state the UI can offer a Retry for, instead of
                    # sitting in "waiting for WiFi" forever with no action.
                    self.set_state(UpdateState.ERROR)
                    return result
                self.set_state(UpdateState.DOWNLOADING)
                continue

            self.set_state(UpdateState.ERROR)
            return result

    async def _wait_for_wifi_retry(self, should_continue_callback=None):
        if __debug__: logger.debug("waiting for network to return")
        elapsed = 0

        while elapsed < self.WIFI_WAIT_TIMEOUT:
            if should_continue_callback and not should_continue_callback():
                if __debug__: logger.debug("user cancelled while waiting for wifi")
                return False
            if self.connectivity_manager and self.connectivity_manager.is_online():
                if __debug__: logger.debug("network reconnected, waiting for stabilization")
                await TaskManager.sleep(2)
                if __debug__: logger.debug("resuming download")
                return True
            await TaskManager.sleep(self.WIFI_CHECK_INTERVAL)
            elapsed += self.WIFI_CHECK_INTERVAL

        logger.warning("timed out waiting for network")
        return False
