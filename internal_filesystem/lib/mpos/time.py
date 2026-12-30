import _thread
import logging
import time
from .time_zone import TimeZone

import localPTZtime

logger = logging.getLogger(__name__)

NTP_TIMEOUT_S = 1
NTP_RETRY_TIMEOUT_S = 5
NTP_FIRST_RETRY_S = 2
NTP_MAX_RETRY_S = 300

_synced = False

def epoch_seconds():
    import sys
    if sys.platform == "esp32":
        # on esp32, it needs this correction:
        return time.time() + 946684800
    else:
        return round(time.time())

def sync_time(timeout=NTP_TIMEOUT_S):
    global _synced
    import ntptime
    if __debug__: logger.debug("Synchronizing clock...")
    # Set the NTP server and sync time
    ntptime.host = 'pool.ntp.org'  # Set NTP server
    ntptime.timeout = timeout
    try:
        if __debug__: logger.debug("Syncing time with %s", ntptime.host)
        ntptime.settime()  # Fetch and set time (in UTC)
        _synced = True
        if __debug__: logger.debug("Time sync'ed successfully")
        if hasattr(TimeZone, "rtc"):
            if __debug__: logger.debug("Real Time Clock (RTC) found, setting it")
            try: # RTC driver might throw an exception
                import time
                lt = time.localtime() # (year, month, mday, hour, minute, second, weekday, yearday)
                TimeZone.rtc.datetime((lt[0],lt[1],lt[2],lt[6],lt[3],lt[4],lt[5])) # weekday order is different
            except Exception as e:
                logger.error("Exception while setting RTC time: %s", e)
        TimeZone.refresh_timezone_preference() # if the time was sync'ed, then it needs refreshing
        return True
    except Exception as e:
        logger.error("Failed to sync time: %s", e)
        return False

async def _sync_time_in_thread(timeout):
    from .task_manager import TaskManager
    done = []

    def worker():
        try:
            sync_time(timeout)
        finally:
            done.append(True)

    previous_stack_size = _thread.stack_size(TaskManager.good_stack_size())
    try:
        _thread.start_new_thread(worker, ())
    except Exception as e:
        logger.warning("No thread for syncing the time: %s", e)
        return
    finally:
        _thread.stack_size(previous_stack_size)
    while not done:
        await TaskManager.sleep_ms(100)

async def retry_time_sync():
    """Set the clock over NTP if that failed when Wi-Fi connected.

    Runs until the clock is set. The waits between tries double, and start
    short again after a lost connection.
    """
    from .net.wifi_service import WifiService
    from .task_manager import TaskManager
    delay = NTP_FIRST_RETRY_S
    while not _synced:
        await TaskManager.sleep(delay)
        if _synced:
            return
        if not WifiService.is_connected():
            delay = NTP_FIRST_RETRY_S
            continue
        await _sync_time_in_thread(NTP_RETRY_TIMEOUT_S)
        delay = min(delay * 2, NTP_MAX_RETRY_S)

# Cached because localtime() is called once a second to update the status bar
# clock, and the full POSIX-TZ computation allocates ~3 KB per call. The cache
# holds (ptz, offset, isdst, valid_from, valid_until) and is reused while the
# timezone matches and valid_from <= now < valid_until. tzoffset() reports the
# exact interval its offset is valid for (DST transitions, new year), so the
# cache can never return a stale offset.
_tz_cache = (None, 0, 0, 0, 0)  # (ptz, offset_seconds, isdst, valid_from, valid_until)

def localtime():
    global _tz_cache
    if not TimeZone.timezone_preference: # if it's the first time, then it needs refreshing
        TimeZone.refresh_timezone_preference()
    ptz = TimeZone.timezone_to_posix_time_zone(TimeZone.timezone_preference)
    t = time.time()
    cptz, offset, isdst, valid_from, valid_until = _tz_cache
    if cptz != ptz or not (valid_from <= t < valid_until):
        try:
            offset, isdst, valid_from, valid_until = localPTZtime.tzoffset(t, ptz)
        except Exception:
            return time.localtime()
        _tz_cache = (ptz, offset, isdst, valid_from, valid_until)
    lt = time.gmtime(int(t) + offset)
    return (lt[0], lt[1], lt[2], lt[3], lt[4], lt[5], lt[6], lt[7], isdst)
