"""
A relay that accepts the connection but never answers must not use up the
network connections of the device: an ESP32 has only a few.

The websocket, the relay classes and the server are real here, only
NostrManager's own waits are shorter.

Usage:
    python3 scripts/test_runner.py tests/test_nostr_silent_relay.py
"""

import asyncio
import sys
import unittest

sys.path.append("apps")

from com_micropythonos_nostr import nostr_service
from com_micropythonos_nostr.nostr_service import NostrManager

PORT = 18782


class SilentServer:

    def __init__(self):
        self.made = 0
        self.open = 0
        self.most = 0

    async def serve(self, reader, writer):
        self.made += 1
        self.open += 1
        self.most = max(self.most, self.open)
        try:
            while await reader.read(256):
                pass
        except OSError:
            pass
        self.open -= 1
        writer.close()
        await writer.wait_closed()


class FastTaskManager:
    """Sleeps 100 times shorter."""

    @staticmethod
    def create_task(coro):
        return asyncio.create_task(coro)

    @staticmethod
    async def sleep(s):
        await asyncio.sleep_ms(max(1, int(s * 10)))

    @staticmethod
    async def sleep_ms(ms):
        await FastTaskManager.sleep(ms / 1000)


class TestSilentRelay(unittest.TestCase):

    def setUp(self):
        self._task_manager = nostr_service.TaskManager
        nostr_service.TaskManager = FastTaskManager
        self.server = SilentServer()
        self.manager = NostrManager()
        self.manager._default_relays = ["ws://127.0.0.1:%d" % PORT]
        self.manager._nwc_relays = []
        self.manager._nwc_configured = False
        self.manager.keep_running = True

    def tearDown(self):
        nostr_service.TaskManager = self._task_manager

    async def until(self, condition, ms=5000):
        while not condition() and ms > 0:
            await asyncio.sleep_ms(20)
            ms -= 20
        return condition()

    def play(self, scenario):
        async def play():
            server = await asyncio.start_server(self.server.serve, "127.0.0.1", PORT)
            try:
                await scenario()
            finally:
                self.manager.keep_running = False
                server.close()
                await server.wait_closed()
        asyncio.run(play())

    def test_giving_up_closes_the_connection(self):
        async def scenario():
            errors = []
            self.manager.set_error_callback(errors.append)
            for attempt in (1, 2):
                self.manager.keep_running = True
                self.manager._ensure_main_task()
                self.assertTrue(await self.until(lambda: len(errors) == attempt))
                self.assertTrue(await self.until(lambda: self.server.open == 0))
            self.assertEqual(self.server.made, 2)
        self.play(scenario)

    def test_stopping_closes_the_connection(self):
        async def scenario():
            self.manager._ensure_main_task()
            self.assertTrue(await self.until(lambda: self.server.open == 1))
            self.manager.stop()
            self.assertTrue(await self.until(lambda: self.server.open == 0))
            self.assertTrue(await self.until(lambda: self.manager._cleanup_done))
        self.play(scenario)

    def test_the_watchdog_closes_the_old_connection(self):
        async def scenario():
            self.manager.relay_manager = nostr_service.RelayManager()
            self.manager.relay_manager.add_relay(self.manager._default_relays[0])
            for _ in range(4):
                await self.manager._reconnect_relay()
            self.assertEqual(self.server.made, 4)
            self.assertTrue(await self.until(lambda: self.server.open == 1))
        self.play(scenario)


if __name__ == "__main__":
    unittest.main()
