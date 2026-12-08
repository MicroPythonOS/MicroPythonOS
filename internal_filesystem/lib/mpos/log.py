"""The OS log: every record in RAM, only errors on the UART.

A badge rarely has a cable attached, so a warning that scrolls past on the
UART is lost. Android's logcat keeps the lines and hands them over when asked;
this is the same idea with a fixed ring buffer. The UART still gets errors (and
anything a developer raises the level to), so a board that cannot start at all
still says why.
"""

import logging

# Enough history for a screenful of context around a failure, small enough to
# keep in RAM on every board.
MAX_LINES = 128
MAX_LINE_BYTES = 512


class MemoryHandler(logging.Handler):
    """Keep the most recent records, newest last."""

    def __init__(self, max_lines=MAX_LINES, level=logging.NOTSET):
        super().__init__(level)
        self.lines = []
        self.max_lines = max_lines

    def emit(self, record):
        if record.levelno < self.level:
            return
        try:
            line = self.format(record)
        except Exception:
            # A handler that cannot format must not break the app that logged.
            line = "%s:%s" % (record.levelname, record.message)
        if len(line) > MAX_LINE_BYTES:
            line = line[:MAX_LINE_BYTES]
        self.lines.append(line)
        if len(self.lines) > self.max_lines:
            del self.lines[0]

    def dump(self):
        return "\n".join(self.lines)

    def clear(self):
        del self.lines[:]


_memory = None


def setup(uart_level=logging.ERROR, memory_level=logging.INFO, uart_stream=None):
    """Install the RAM log and the UART handler; safe to call again.

    ``uart_level`` is the only thing the cable carries, so the default keeps
    the boot log and every other routine line off it. ``memory_level`` is what
    the RAM buffer accepts; it is also the level the apps are filtered at.
    """
    global _memory
    root = logging.getLogger()
    root.handlers = []
    root.setLevel(memory_level)

    formatter = logging.Formatter()
    if _memory is None:
        _memory = MemoryHandler(level=memory_level)
    _memory.setLevel(memory_level)
    _memory.setFormatter(formatter)

    uart = logging.StreamHandler(uart_stream)
    uart.setLevel(uart_level)
    uart.setFormatter(formatter)

    root.addHandler(_memory)
    root.addHandler(uart)
    return _memory


def memory():
    """The RAM handler, or None before :func:`setup` ran."""
    return _memory


def logcat():
    """The recent log lines, newest last."""
    return _memory.dump() if _memory is not None else ""


def clear():
    if _memory is not None:
        _memory.clear()
