"""
Unit tests for setting the clock over NTP, and for trying again when that fails.

Usage:
    python3 scripts/test_runner.py tests/test_time_sync.py
"""

import asyncio
import sys
import unittest

import mpos.time
from mpos import task_manager
from mpos.net import wifi_service
from mpos.time_zone import TimeZone


class FakeNtptime:
    """Stands in for ntptime: each settime() takes the next result, True or an error."""

    host = None
    timeout = 1

    def __init__(self, results):
        self.results = results
        self.timeouts = []

    def settime(self):
        self.timeouts.append(self.timeout)
        result = self.results.pop(0) if self.results else True
        if result is not True:
            raise result


class FakeWifiService(wifi_service.WifiService):
    """is_connected() answers from a list, and stays at its last answer."""

    states = [True]

    @staticmethod
    def is_connected():
        states = FakeWifiService.states
        return states.pop(0) if len(states) > 1 else states[0]


def fake_task_manager(**methods):
    """A TaskManager for mpos.time only: the running system keeps the real one."""
    fake = type("FakeTaskManager", (task_manager.TaskManager,), {})
    for name, function in methods.items():
        setattr(fake, name, staticmethod(function))
    return fake


def timed_out():
    return OSError(116, "ETIMEDOUT")


class TimeSyncTestCase(unittest.TestCase):

    def setUp(self):
        self._saved = (
            sys.modules.get("ntptime"),
            wifi_service.WifiService,
            wifi_service.HAS_NETWORK_MODULE,
            task_manager.TaskManager,
            TimeZone.timezone_preference,
            mpos.time._synced,
        )
        mpos.time._synced = False
        wifi_service.WifiService = FakeWifiService
        FakeWifiService.states = [True]
        self.slept = []

        async def sleep(seconds):
            self.slept.append(seconds)
            if len(self.slept) > 20:
                raise RuntimeError("still trying after 20 waits")

        task_manager.TaskManager = fake_task_manager(sleep=sleep)

    def tearDown(self):
        ntptime, wifi, has_network, tasks, timezone, synced = self._saved
        if ntptime is None:
            sys.modules.pop("ntptime", None)
        else:
            sys.modules["ntptime"] = ntptime
        wifi_service.WifiService = wifi
        wifi_service.HAS_NETWORK_MODULE = has_network
        task_manager.TaskManager = tasks
        TimeZone.timezone_preference = timezone
        mpos.time._synced = synced

    def use_ntp(self, *results):
        ntp = FakeNtptime(list(results))
        sys.modules["ntptime"] = ntp
        return ntp


class TestSyncTime(TimeSyncTestCase):

    def test_reports_success(self):
        self.use_ntp(True)
        self.assertTrue(mpos.time.sync_time())
        self.assertTrue(mpos.time._synced)

    def test_reports_failure(self):
        self.use_ntp(timed_out())
        self.assertFalse(mpos.time.sync_time())
        self.assertFalse(mpos.time._synced)

    def test_later_failure_does_not_undo_a_sync(self):
        self.use_ntp(True, timed_out())
        mpos.time.sync_time()
        self.assertFalse(mpos.time.sync_time())
        self.assertTrue(mpos.time._synced)


class TestRetryTimeSync(TimeSyncTestCase):

    def test_tries_again_until_it_works(self):
        ntp = self.use_ntp(timed_out(), timed_out(), timed_out(), True)
        mpos.time.sync_time()
        asyncio.run(mpos.time.retry_time_sync())
        self.assertTrue(mpos.time._synced)
        self.assertEqual(len(ntp.timeouts), 4)
        self.assertEqual(self.slept, [2, 4, 8])

    def test_retries_wait_longer_for_an_answer(self):
        ntp = self.use_ntp(timed_out(), True)
        mpos.time.sync_time()
        asyncio.run(mpos.time.retry_time_sync())
        self.assertEqual(ntp.timeouts, [1, 5])

    def test_waits_get_longer_up_to_five_minutes(self):
        self.use_ntp(*[timed_out() for _ in range(11)])
        asyncio.run(mpos.time.retry_time_sync())
        self.assertEqual(self.slept, [2, 4, 8, 16, 32, 64, 128, 256, 300, 300, 300, 300])

    def test_does_not_ask_without_a_connection(self):
        ntp = self.use_ntp(True)
        FakeWifiService.states = [False, False, False, True]
        asyncio.run(mpos.time.retry_time_sync())
        self.assertEqual(len(ntp.timeouts), 1)
        self.assertEqual(self.slept, [2, 2, 2, 2])

    def test_starts_with_short_waits_after_a_lost_connection(self):
        self.use_ntp(timed_out(), timed_out(), timed_out(), True)
        FakeWifiService.states = [True, True, False, True]
        asyncio.run(mpos.time.retry_time_sync())
        self.assertEqual(self.slept, [2, 4, 8, 2, 4])

    def test_does_not_ask_again_when_the_clock_was_set_meanwhile(self):
        ntp = self.use_ntp(True)

        async def sleep(seconds):
            self.slept.append(seconds)
            mpos.time.sync_time()

        task_manager.TaskManager = fake_task_manager(sleep=sleep)
        asyncio.run(mpos.time.retry_time_sync())
        self.assertEqual(self.slept, [2])
        self.assertEqual(len(ntp.timeouts), 1)

    def test_no_thread_available_is_tried_again(self):
        ntp = self.use_ntp(True)
        real = mpos.time._thread

        class NoThreadAtFirst:
            failures = 2
            stack_size = staticmethod(real.stack_size)

            @staticmethod
            def start_new_thread(function, args):
                if NoThreadAtFirst.failures:
                    NoThreadAtFirst.failures -= 1
                    raise OSError("can't create thread")
                return real.start_new_thread(function, args)

        mpos.time._thread = NoThreadAtFirst
        try:
            asyncio.run(mpos.time.retry_time_sync())
        finally:
            mpos.time._thread = real
        self.assertEqual(self.slept, [2, 4, 8])
        self.assertEqual(len(ntp.timeouts), 1)

    def test_other_tasks_run_during_a_slow_answer(self):
        import time
        ntp = self.use_ntp(True)
        ntp.settime = lambda: time.sleep(0.5)
        ticks = []

        async def ticker():
            while not mpos.time._synced and len(ticks) < 200:
                ticks.append(1)
                await asyncio.sleep_ms(20)

        async def both():
            await asyncio.gather(mpos.time.retry_time_sync(), ticker())

        asyncio.run(both())
        self.assertTrue(len(ticks) >= 10, "only %d ticks" % len(ticks))


class TestTimeSyncBootService(TimeSyncTestCase):

    def start_service(self, has_network):
        from mpos.app.system_services import TimeSyncBootService
        started = []
        wifi_service.HAS_NETWORK_MODULE = has_network
        task_manager.TaskManager = fake_task_manager(create_supervised_task=started.append)
        TimeSyncBootService().onStart(None)
        return started

    def test_starts_the_retry_task_on_a_device(self):
        self.assertEqual(self.start_service(True), [mpos.time.retry_time_sync])

    def test_leaves_the_clock_of_a_desktop_alone(self):
        self.assertEqual(self.start_service(False), [])

    def test_is_started_at_boot(self):
        from mpos.app.system_services import TimeSyncBootService
        from mpos.content.app_manager import AppManager
        services = AppManager._service_registry["boot_completed"]
        self.assertTrue(("com.micropythonos.system", TimeSyncBootService) in services)


if __name__ == "__main__":
    unittest.main()
