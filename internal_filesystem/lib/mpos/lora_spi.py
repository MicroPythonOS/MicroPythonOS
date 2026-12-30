# Adapter between MicroPythonOS's SPI.Device API and the upstream lora SX126x driver.
#
# The adapter expects an SPI.Device configured with hardware chip select, as the board
# files do: each write_readinto() is then one chip-select-asserted transaction. Upstream
# _cmd() splits command plus FIFO payload into separate write_readinto()/write()/readinto()
# calls, so this adapter buffers those calls between _cs(0)/_cs(1) and sends them as one
# transfer. On boards where the radio shares its SPI bus with another peripheral (for
# example the display), that keeps the other peripheral's transfer out of a radio command.

try:
    from _thread import allocate_lock as _allocate_lock
    try:
        from _thread import get_ident as _get_ident
    except (ImportError, AttributeError):
        def _get_ident():
            return 0
except ImportError:
    class _NoLock:
        def acquire(self):
            return True

        def release(self):
            return None

    def _allocate_lock():
        return _NoLock()

    def _get_ident():
        return 0


# Upstream _wakeup() holds CS low for 20 us without clocking SPI. With hardware CS the
# pulse has to be an actual transfer; 40 fill bytes give ~40 us at the 8 MHz clock the
# board files use. Use 0xFF rather than NOP 0x00: a 40-byte 0x00-filled transfer was
# measured on Fri3d 2026 to leave the radio unable to enter RX, while 0xFF does not.
_WAKEUP_BYTES = 40
_WAKEUP_FILL = 0xFF


class _CommandLock:
    # Serialises complete commands across threads while allowing the recursive _cmd()
    # calls made by upstream's _wakeup() on the same thread.
    def __init__(self):
        self._lock = _allocate_lock()
        self._owner = None
        self._depth = 0

    def __enter__(self):
        tid = _get_ident()
        if self._depth and self._owner == tid:
            self._depth += 1
            return self
        self._lock.acquire()
        self._owner = tid
        self._depth = 1
        return self

    def __exit__(self, *exc):
        self._depth -= 1
        if self._depth == 0:
            self._owner = None
            self._lock.release()
        return False


class LoraSPIAdapter:
    def __init__(self, spi_device):
        self._dev = spi_device
        self._in_cs = False
        self._has_ops = False
        self._tx = None
        self._base_len = 0
        self._base_rd = None
        self._read_tasks = []

    def cs(self, level):
        if level == 0:
            self._start()
        else:
            self._flush()

    def _start(self):
        if self._in_cs:
            raise RuntimeError("nested LoRa chip select")
        self._in_cs = True
        self._has_ops = False
        self._tx = bytearray()
        self._base_len = 0
        self._base_rd = None
        self._read_tasks = []

    def _reset(self):
        self._in_cs = False
        self._has_ops = False
        self._tx = None
        self._base_rd = None
        self._read_tasks = []

    def abort(self):
        self._reset()

    def _write_buf(self, buf, offset, data):
        n = len(data)
        if n == 0:
            return
        try:
            buf[offset:offset + n] = data
        except (TypeError, ValueError):
            view = memoryview(buf)
            for i in range(n):
                view[offset + i] = data[i]

    def _flush(self):
        if not self._in_cs:
            return
        tx = self._tx
        base_rd = self._base_rd
        base_len = self._base_len
        read_tasks = self._read_tasks
        try:
            if not self._has_ops:
                tx = bytearray(_WAKEUP_BYTES)
                for i in range(_WAKEUP_BYTES):
                    tx[i] = _WAKEUP_FILL
                rx = bytearray(len(tx))
                self._dev.write_readinto(tx, rx)
                return
            rx = bytearray(len(tx))
            self._dev.write_readinto(tx, rx)
            if base_rd is not None:
                self._write_buf(base_rd, 0, rx[:base_len])
            for offset, buf in read_tasks:
                self._write_buf(buf, 0, rx[offset:offset + len(buf)])
        finally:
            self._reset()

    def write_readinto(self, wr_buf, rd_buf):
        if not self._in_cs:
            self._dev.write_readinto(wr_buf, rd_buf)
            return
        self._has_ops = True
        self._base_len = len(wr_buf)
        self._base_rd = rd_buf
        self._tx.extend(wr_buf)

    def write(self, buf):
        if not self._in_cs:
            self._dev.write(buf)
            return
        self._has_ops = True
        self._tx.extend(buf)

    def readinto(self, buf, fill=0x00):
        if not self._in_cs:
            self._dev.readinto(buf, fill)
            return
        self._has_ops = True
        offset = len(self._tx)
        self._read_tasks.append((offset, buf))
        fill = fill & 0xFF
        for _ in range(len(buf)):
            self._tx.append(fill)


def _pin(value, machine, mode):
    if value is None:
        return None
    if isinstance(value, int):
        return machine.Pin(value, mode)
    return value


def make_radio(
    spi_device,
    *,
    irq,
    busy,
    reset=None,
    dio2_rf_sw=True,
    tcxo_millivolts=None,
    tcxo_start_time_us=1000,
    lora_cfg=None,
    ant_sw=None,
):
    import machine
    from lora import SX1262

    adapter = LoraSPIAdapter(spi_device)
    irq_pin = _pin(irq, machine, machine.Pin.IN)
    busy_pin = _pin(busy, machine, machine.Pin.IN)
    reset_pin = _pin(reset, machine, machine.Pin.OUT)

    class _HardwareCSRadio(SX1262):
        def __init__(self):
            self._command_lock = _CommandLock()
            self._init_radio()

        def _init_radio(self):
            super().__init__(
                spi=adapter,
                cs=adapter.cs,
                busy=busy_pin,
                dio1=irq_pin,
                dio2_rf_sw=dio2_rf_sw,
                dio3_tcxo_millivolts=tcxo_millivolts,
                dio3_tcxo_start_time_us=tcxo_start_time_us,
                reset=reset_pin,
                lora_cfg=lora_cfg,
                ant_sw=ant_sw,
            )

        def reinit(self):
            # Re-run the constructor setup after an external hardware reset (for example
            # the Fri3d CH32 expander resetting the radio) cleared the chip's configuration.
            with self._command_lock:
                adapter.abort()
                self._init_radio()

        def _cmd(self, *args, **kwargs):
            with self._command_lock:
                try:
                    return super()._cmd(*args, **kwargs)
                finally:
                    adapter.abort()

    return _HardwareCSRadio()
