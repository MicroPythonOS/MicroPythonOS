"""test_select_poll_mixed.py - select.poll() with sockets and an object without a file descriptor.

The desktop build keeps the file descriptors of a poll set in an array that
grows by 4 entries. When the array had to move, objects without a file
descriptor (a TLS socket, or a Python io.IOBase such as asyncio's
ThreadSafeFlag) got a garbage pointer, so the 5th socket in the same poll set
crashed the whole process with a segfault.
Fixed by patches/micropython_poll_objects_without_fd.patch.

A regression shows up as the desktop process dying in this file, not as a
failed assertion.

Usage:
"""

import io
import select
import sys
import unittest

try:
    import socket
except ImportError:
    socket = None

_IOCTL_POLL = 3

# The array moves when the 5th and the 9th socket are added.
_SOCKETS = 10


class _NoFileDescriptor(io.IOBase):
    """A pollable object that answers MP_STREAM_POLL and nothing else."""

    def __init__(self):
        self.ready = 0
        self.asked = None

    def ioctl(self, req, arg):
        if req != _IOCTL_POLL:
            return -1
        self.asked = arg
        return self.ready & arg


@unittest.skipIf(socket is None or sys.platform == "esp32",
                 "needs more sockets than a board has")
class TestPollSocketsAndObjectWithoutFd(unittest.TestCase):

    def setUp(self):
        self.poller = select.poll()
        self.sockets = []

    def tearDown(self):
        for s in self.sockets:
            s.close()

    def _add_socket(self):
        # An unconnected UDP socket is always writable and needs no network.
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sockets.append(s)
        self.poller.register(s, select.POLLOUT)

    def _ready(self):
        """Poll once; returns {id(object): events}."""
        return {id(obj): events for obj, events in self.poller.ipoll(0)}

    def _assert_all_sockets_writable(self, ready):
        for s in self.sockets:
            self.assertEqual(ready.get(id(s)), select.POLLOUT)

    def test_idle_object_registered_before_the_sockets(self):
        """The array moves while the object is in the set, and it stays 'not ready'."""
        obj = _NoFileDescriptor()
        self.poller.register(obj, select.POLLIN)
        for count in range(1, _SOCKETS + 1):
            self._add_socket()
            ready = self._ready()
            self._assert_all_sockets_writable(ready)
            self.assertEqual(len(ready), count)

    def test_ready_object_is_still_reported(self):
        """The object is polled with its own event mask after the array moved."""
        obj = _NoFileDescriptor()
        obj.ready = select.POLLIN
        self.poller.register(obj, select.POLLIN)
        for count in range(1, _SOCKETS + 1):
            self._add_socket()
            obj.asked = None
            ready = self._ready()
            self.assertEqual(obj.asked, select.POLLIN)
            self.assertEqual(ready.get(id(obj)), select.POLLIN)
            self._assert_all_sockets_writable(ready)
            self.assertEqual(len(ready), count + 1)

    def test_modify_and_unregister_after_the_array_moved(self):
        """modify() and unregister() write through the same pointer."""
        obj = _NoFileDescriptor()
        obj.ready = select.POLLIN | select.POLLOUT
        self.poller.register(obj, select.POLLIN)
        for _ in range(_SOCKETS):
            self._add_socket()

        self.poller.modify(obj, select.POLLOUT)
        ready = self._ready()
        self.assertEqual(obj.asked, select.POLLOUT)
        self.assertEqual(ready.get(id(obj)), select.POLLOUT)
        self._assert_all_sockets_writable(ready)

        self.poller.unregister(obj)
        ready = self._ready()
        self.assertFalse(id(obj) in ready)
        self._assert_all_sockets_writable(ready)
        self.assertEqual(len(ready), _SOCKETS)


if __name__ == "__main__":
    unittest.main()
