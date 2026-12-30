"""
Closing a websocket must end its connection, also when the server says nothing.

The websocket code and the server are real here, over the loopback address.
The desktop does not close sockets when their memory is freed, so a socket
that nobody closes shows up as an open connection on the server.

Usage:
    python3 scripts/test_runner.py tests/test_websocket_close.py
"""

import asyncio
import binascii
import hashlib
import unittest

from uaiowebsocket import WebSocketApp

PORT = 18781


class Server:
    """answer: "nothing", "refuse" (HTTP 403), "open" (a websocket that never
    speaks again) or "close" (a websocket that answers the close frame)."""

    def __init__(self, answer):
        self.answer = answer
        self.made = 0
        self.open = 0
        self.received = b""

    async def _serve(self, reader, writer):
        self.made += 1
        self.open += 1
        try:
            request = b""
            while not request.endswith(b"\r\n\r\n"):
                line = await reader.readline()
                if not line:
                    break
                request += line
                if line.lower().startswith(b"sec-websocket-key:"):
                    key = line.split(b":", 1)[1].strip()
            if self.answer == "refuse":
                await writer.awrite(b"HTTP/1.1 403 Forbidden\r\n\r\n")
            elif self.answer in ("open", "close") and request:
                digest = hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest()
                await writer.awrite(
                    b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                    b"Connection: Upgrade\r\nSec-WebSocket-Accept: "
                    + binascii.b2a_base64(digest)[:-1] + b"\r\n\r\n")
            while True:
                data = await reader.read(256)
                if not data:
                    break
                self.received += data
                if self.answer == "close" and data[0] == 0x88:
                    await writer.awrite(b"\x88\x00")
        except OSError:
            pass
        self.open -= 1
        writer.close()
        await writer.wait_closed()


class TestWebSocketClose(unittest.TestCase):

    def play(self, answer, scenario):
        self.server = Server(answer)
        self.events = []
        self.app = WebSocketApp(
            "ws://127.0.0.1:%d" % PORT,
            on_open=lambda app: self.events.append("open"),
            on_error=lambda app, error: self.events.append("error"),
            on_close=lambda app, status, message: self.events.append("close"),
        )

        async def play():
            server = await asyncio.start_server(self.server._serve, "127.0.0.1", PORT)
            try:
                await scenario()
            finally:
                await self.app.close()
                server.close()
                await server.wait_closed()

        asyncio.run(play())

    async def until(self, condition, ms=3000):
        while not condition() and ms > 0:
            await asyncio.sleep_ms(20)
            ms -= 20
        return condition()

    def test_while_the_server_does_not_answer(self):
        async def scenario():
            await self.app.run_forever()
            self.assertTrue(await self.until(lambda: self.server.open == 1))
            await self.app.close()
            self.assertTrue(await self.until(lambda: self.server.open == 0))
            self.assertTrue(await self.until(lambda: self.events == ["close"]))
        self.play("nothing", scenario)

    def test_when_the_server_ignores_the_close_frame(self):
        async def scenario():
            await self.app.run_forever()
            self.assertTrue(await self.until(lambda: self.events == ["open"]))
            await self.app.close()
            self.assertTrue(await self.until(lambda: self.server.open == 0))
            self.assertEqual(self.server.received[0], 0x88)
            self.assertTrue(await self.until(lambda: self.events == ["open", "close"]))
        self.play("open", scenario)

    def test_when_the_server_answers_the_close_frame(self):
        async def scenario():
            await self.app.run_forever()
            self.assertTrue(await self.until(lambda: self.events == ["open"]))
            await self.app.close()
            self.assertTrue(await self.until(lambda: self.server.open == 0, 500))
            self.assertTrue(await self.until(lambda: self.events == ["open", "close"], 500))
        self.play("close", scenario)

    def test_while_waiting_to_try_again(self):
        async def scenario():
            await self.app.run_forever(reconnect=60)
            self.assertTrue(await self.until(lambda: self.events == ["error"]))
            await self.app.close()
            self.assertTrue(await self.until(lambda: self.events == ["error", "close"]))
        self.play("refuse", scenario)

    def test_a_refused_connection_does_not_stay_open(self):
        async def scenario():
            await self.app.run_forever(reconnect=60)
            self.assertTrue(await self.until(lambda: self.events == ["error"]))
            self.assertTrue(await self.until(lambda: self.server.open == 0))
        self.play("refuse", scenario)

    def test_both_when_started_twice(self):
        async def scenario():
            for errors in (["error"], ["error", "error"]):
                await self.app.run_forever(reconnect=60)
                self.assertTrue(await self.until(lambda: self.events == errors))
            await self.app.close()
            self.assertTrue(await self.until(lambda: self.events[2:] == ["close", "close"]))
        self.play("refuse", scenario)


if __name__ == "__main__":
    unittest.main()
