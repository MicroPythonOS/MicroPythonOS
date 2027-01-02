# WAVStream - WAV File Playback Stream for AudioManager
# Supports 8/16/24/32-bit PCM, mono+stereo, auto-upsampling.
# Uses synchronous playback in a separate thread for non-blocking operation.

import asyncio
import errno
import gc
import logging
import machine
import micropython
import os
import sys
import time
from mpos.audio import adpcm_ima, playback_turn

logger = logging.getLogger(__name__)


def _detect_desktop_player():
    """
    Detect which OS audio player is available for desktop (non-ESP32) playback.

    Returns:
        str: player name ('afplay', 'ffplay', 'aplay', 'paplay') or None if none found.
    """
    if sys.platform == "darwin":
        return "afplay"
    for candidate in ("ffplay", "aplay", "paplay"):
        if os.system("command -v %s >/dev/null 2>&1" % candidate) == 0:
            return candidate
    return None


def _shell_quote(path):
    """
    Safely single-quote a file path for use in shell commands.

    Replaces each embedded single-quote with '"'"' then wraps in outer single quotes.

    Args:
        path: File path string to quote.

    Returns:
        str: Shell-safe single-quoted path.
    """
    return "'" + path.replace("'", "'\"'\"'") + "'"


def _stop_desktop_player(pid_file, kill):
    """Stop a backgrounded desktop player by its recorded PID.

    Killing the exact PID (vs `pkill -f <path>`) avoids matching unrelated
    processes or cross-killing another player of the same file. Only called to
    kill on an explicit stop; on natural completion the player has already
    exited (so we just remove the pid file, which also dodges PID reuse).
    """
    if kill:
        try:
            with open(pid_file) as f:
                pid = int(f.read().strip())
            os.system("kill %d >/dev/null 2>&1" % pid)
        except Exception:
            pass
    try:
        os.remove(pid_file)
    except OSError:
        pass


class WAVStream:
    """
    WAV file playback stream with I2S output.
    Supports 8/16/24/32-bit PCM, mono and stereo, auto-upsampling to >=8000 Hz.
    """

    WAVE_FORMAT_PCM = 0x1
    WAVE_FORMAT_ADPCM = 0x0011
    WAVE_FORMAT_EXTENSIBLE = 0xFFFE # often used for 24 and 32 bits per sample

    # Subclasses that feed their own PCM sink (the piezo buzzer driver) set
    # this so the normal playback loop also runs on desktop, where the default
    # behaviour is to hand the file to an external player instead.
    force_pcm = False

    # Warm output (opt-in per board via AudioManager.Output(warm_ms=N)): after a
    # clip ends, the MCLK PWM and I2S peripheral keep running and the codec stays
    # unmuted for N ms, so the next clip starts without the click that restarting
    # the clocks and re-unmuting the DAC produces on every press (ES8311 boards).
    # Released by the idle timer, by release_warm(), or by a recorder that needs
    # the I2S peripheral.
    _warm = None          # {"i2s", "mck", "rate", "fmt", "pins", "on_close"}
    _warm_busy = False    # a clip is currently playing through the warm output
    _warm_timer = None    # machine.Timer(-1) one-shot idle release

    @classmethod
    def release_warm(cls):
        """Mute the codec and stop the clocks kept warm between clips."""
        cls._cancel_warm_timer()
        warm = cls._warm
        if not warm:
            return
        cls._warm = None
        cls._warm_busy = False
        try:
            if warm.get("on_close"):
                warm["on_close"]()
            time.sleep_ms(12)  # let the soft-mute ramp settle before the clocks stop
        except Exception as e:
            logger.error("release_warm on_close failed: %s", e)
        for key in ("i2s", "mck"):
            try:
                if warm.get(key):
                    warm[key].deinit()
            except Exception as e:
                logger.error("release_warm %s deinit failed: %s", key, e)

    # Virtual timer where the port has one (rp2, ...); ESP32 only has hardware
    # timers 0-3 and the LVGL task handler owns 0, so fall back to 3.
    _WARM_TIMER_IDS = (-1, 3)

    @classmethod
    def _arm_warm_timer(cls, warm_ms):
        try:
            if cls._warm_timer is None:
                for timer_id in cls._WARM_TIMER_IDS:
                    try:
                        cls._warm_timer = machine.Timer(timer_id)
                        break
                    except ValueError:
                        continue
                if cls._warm_timer is None:
                    raise ValueError("no usable machine.Timer")
            cls._warm_timer.init(mode=machine.Timer.ONE_SHOT, period=warm_ms,
                                 callback=cls._warm_timer_cb)
        except Exception as e:
            # No timer available: the output stays warm until release_warm()
            # is called explicitly (or a recorder takes the peripheral).
            logger.error("warm idle timer failed: %s", e)

    @classmethod
    def _cancel_warm_timer(cls):
        # Drop the object as well: a deinit'd ESP32 hardware timer is not
        # reliably re-armed by init(), so the next arm creates a fresh one.
        timer, cls._warm_timer = cls._warm_timer, None
        if timer:
            try:
                timer.deinit()
            except Exception:
                pass

    @classmethod
    def _warm_timer_cb(cls, _timer=None):
        if cls._warm_busy:
            return  # a clip is playing; its finally block re-arms the timer
        cls.release_warm()

    _VOLUME_TO_SHIFT = (
        16, 7, 6, 6, 5, 5, 5, 4, 4, 4,
        4, 4, 4, 3, 3, 3, 3, 3, 3, 3,
        3, 3, 3, 3, 3, 2, 2, 2, 2, 2,
        2, 2, 2, 2, 2, 2, 2, 2, 2, 2,
        2, 2, 2, 2, 2, 2, 2, 2, 2, 2,
        1, 1, 1, 1, 1, 1, 1, 1, 1, 1,
        1, 1, 1, 1, 1, 1, 1, 1, 1, 1,
        1, 1, 1, 1, 1, 1, 1, 1, 1, 1,
        1, 1, 1, 1, 1, 1, 1, 1, 1, 1,
        1, 1, 1, 1, 1, 1, 1, 1, 1, 1,
        0,
    )

    def __init__(
        self,
        file_path,
        stream_type,
        volume,
        i2s_pins,
        on_complete,
        requested_sample_rate=None,
        on_open=None,
        on_close=None,
        repeat_count=1,
        warm_ms=0,
        on_sample_rate=None,
    ):
        """
        Initialize WAV stream.

        Args:
            file_path: Path to WAV file
            stream_type: Stream type (STREAM_MUSIC, STREAM_NOTIFICATION, STREAM_ALARM)
            volume: Volume level (0-100)
            i2s_pins: Dict with 'sck', 'ws', 'sd' pin numbers
            on_complete: Callback function(message) when playback finishes
            requested_sample_rate: Optional negotiated sample rate for shared clocks
            on_open: Optional callable invoked after MCLK starts, before I2S init
            on_close: Optional callable invoked before I2S deinit (after audio drains),
                or when a warm output is finally released
            repeat_count: Total number of times to play the file (default: 1)
            warm_ms: Keep the I2S clocks running and the codec unmuted for this
                many ms after the clip ends so the next clip starts click-free
                (0 = close the output after every clip)
            on_sample_rate: Optional callable invoked with the I2S sample rate
                before on_open, for an amplifier that has to be told the rate.
                It can return a slightly different rate to run I2S at
        """
        self.file_path = file_path
        self.stream_type = stream_type
        self.volume = volume
        self.i2s_pins = i2s_pins
        self.on_complete = on_complete
        self.requested_sample_rate = requested_sample_rate
        self.on_open = on_open
        self.on_close = on_close
        self.repeat_count = repeat_count if repeat_count is not None else 1
        self.warm_ms = int(warm_ms or 0)
        self.on_sample_rate = on_sample_rate
        self._repeat_played = 0
        self._keep_running = True
        self._is_playing = False
        self._paused = False
        self._seek_ms = None
        self._i2s = None
        self._i2s_ibuf = None  # size of the I2S buffer that was opened
        self._mck_pwm = None
        self._web_audio = False
        self.runs_async = False
        self._progress_samples = 0
        self._total_samples = 0
        self._duration_ms = None
        self._playback_rate = None
        self._original_rate = None
        self._channels = None
        self._bits_per_sample = None
        self._data_size = None
        self._format_tag = 0
        self._block_align = 0
        self._bytes_per_sample = 0
        self._upsample_factor = 1
        self._spb = 0
        self._adpcm_chunk_blocks = 0

    def is_playing(self):
        """Check if stream is currently playing."""
        return self._is_playing

    def stop(self):
        """Stop playback."""
        self._keep_running = False
        if self._web_audio:
            try:
                import _webio

                _webio.audio_stop()
            except ImportError:
                pass

    def pause(self):
        """Pause playback without releasing the output."""
        self._paused = True

    def resume(self):
        """Continue a paused stream."""
        self._paused = False

    def is_paused(self):
        return self._paused

    def seek(self, position_ms):
        """Ask the playback loop to jump to a position (milliseconds).

        The jump happens on the audio thread at the next chunk boundary, so a
        caller can seek while the stream is paused and the new position shows
        up before playback resumes.
        """
        try:
            position_ms = int(position_ms)
        except (TypeError, ValueError):
            return False
        if position_ms < 0:
            position_ms = 0
        self._seek_ms = position_ms
        return True

    def get_progress_percent(self):
        if self._total_samples <= 0:
            return None
        return int((self._progress_samples / self._total_samples) * 100)

    def get_progress_ms(self):
        # _progress_samples always counts source frames, so report it against
        # the source rate even when the sink runs upsampled.
        if self._original_rate:
            return int((self._progress_samples / self._original_rate) * 1000)
        return None

    def get_duration_ms(self):
        return self._duration_ms

    def _set_progress_ms(self, position_ms):
        """Record a position while the desktop player is in charge."""
        rate = self._original_rate or self._playback_rate
        if rate:
            samples = int(position_ms * rate / 1000)
            if self._total_samples and samples > self._total_samples:
                samples = self._total_samples
            self._progress_samples = samples


    # ----------------------------------------------------------------------
    #  WAV header parser - returns bit-depth and format info
    # ----------------------------------------------------------------------
    @staticmethod
    def _find_data_chunk(f):
        """
        Parse WAV header and find data chunk.

        Returns:
            tuple: (data_start, data_size, sample_rate, channels,
                    bits_per_sample, format_tag, block_align, total_samples_frames)
        """
        f.seek(0)
        if f.read(4) != b'RIFF':
            raise ValueError("Not a RIFF (standard .wav) file")

        file_size = int.from_bytes(f.read(4), 'little') + 8

        if f.read(4) != b'WAVE':
            raise ValueError("Not a WAVE (standard .wav) file")

        pos = 12
        sample_rate = None
        channels = None
        bits_per_sample = None
        format_tag = None
        block_align = None
        total_samples_frames = None
        data_start = None
        data_size = None

        while pos < file_size:
            f.seek(pos)
            chunk_id = f.read(4)
            if len(chunk_id) < 4:
                break

            chunk_size = int.from_bytes(f.read(4), 'little')

            if chunk_id == b'fmt ':
                fmt = f.read(chunk_size)
                if len(fmt) < 16:
                    raise ValueError("Invalid fmt chunk")

                format_tag = int.from_bytes(fmt[0:2], 'little')
                if format_tag not in (WAVStream.WAVE_FORMAT_PCM, WAVStream.WAVE_FORMAT_EXTENSIBLE, WAVStream.WAVE_FORMAT_ADPCM):
                    raise ValueError("Unsupported WAV format tag: 0x%04x" % format_tag)

                channels = int.from_bytes(fmt[2:4], 'little')
                if channels not in (1, 2):
                    raise ValueError("Only mono or stereo supported")

                sample_rate = int.from_bytes(fmt[4:8], 'little')
                block_align = int.from_bytes(fmt[12:14], 'little')
                bits_per_sample = int.from_bytes(fmt[14:16], 'little')

                if format_tag == WAVStream.WAVE_FORMAT_ADPCM:
                    if bits_per_sample not in (4, 16):
                        raise ValueError("ADPCM WAV must have 4 or 16 bits per sample")
                else:
                    if bits_per_sample not in (8, 16, 24, 32):
                        raise ValueError("Only 8/16/24/32-bit PCM supported")

            elif chunk_id == b'fact':
                if chunk_size >= 4:
                    total_samples_frames = int.from_bytes(f.read(4), 'little')

            elif chunk_id == b'data':
                data_start = f.tell()
                data_size = chunk_size

            pos += 8 + chunk_size
            if chunk_size % 2:
                pos += 1

        if data_start is None:
            raise ValueError("No 'data' chunk found")

        if format_tag == WAVStream.WAVE_FORMAT_PCM or format_tag == WAVStream.WAVE_FORMAT_EXTENSIBLE:
            total_samples_frames = data_size // (channels * (bits_per_sample // 8))
        elif total_samples_frames is None:
            spb = 1 + (block_align - 4 * channels) * 2 // channels
            total_samples_frames = (data_size // block_align) * spb

        return (data_start, data_size, sample_rate, channels,
                bits_per_sample, format_tag, block_align, total_samples_frames)

    # ----------------------------------------------------------------------
    #  WAV info helpers
    # ----------------------------------------------------------------------
    @staticmethod
    def get_wav_info(file_path):
        with open(file_path, 'rb') as f:
            data_start, data_size, sample_rate, channels, bits_per_sample, format_tag, block_align, total_samples_frames = (
                WAVStream._find_data_chunk(f)
            )
        return {
            "data_start": data_start,
            "data_size": data_size,
            "sample_rate": sample_rate,
            "channels": channels,
            "bits_per_sample": bits_per_sample,
            "format_tag": format_tag,
            "block_align": block_align,
            "total_samples_frames": total_samples_frames,
        }

    @staticmethod
    def compute_playback_rate(original_rate, requested_rate=None):
        if requested_rate:
            if requested_rate <= original_rate:
                return original_rate, 1
            upsample_factor = (requested_rate + original_rate - 1) // original_rate
            return original_rate * upsample_factor, upsample_factor

        minimal_rate = 8000
        if original_rate >= minimal_rate:
            return original_rate, 1
        upsample_factor = (minimal_rate + original_rate - 1) // original_rate
        return original_rate * upsample_factor, upsample_factor

    # The I2S buffer comes from the internal RAM, of which a board has little
    # left when a network app runs, so a clip gets no more than it needs.
    _I2S_BUFFER_MS = 250
    _I2S_BUFFER_MIN = 8192
    _I2S_BUFFER_MAX = 8192 * 4

    @classmethod
    def compute_i2s_buffer_size(cls, playback_rate, channels):
        """Bytes of 16-bit audio to buffer: 250 ms, within the limits above."""
        size = playback_rate * channels * 2 * cls._I2S_BUFFER_MS // 1000
        return min(max(size, cls._I2S_BUFFER_MIN), cls._I2S_BUFFER_MAX)

    @staticmethod
    def compute_drain_ms(played_ms, elapsed_ms):
        """How much longer queued audio needs to finish playing, given the
        duration of the audio queued so far and the wall-clock time spent
        queueing it."""
        drain_ms = int(played_ms) - int(elapsed_ms)
        return drain_ms if drain_ms > 0 else 0

    # ----------------------------------------------------------------------
    #  Bit depth conversion functions
    # ----------------------------------------------------------------------
    @staticmethod
    @micropython.native
    def _convert_8_to_16(buf):
        """Convert 8-bit unsigned PCM to 16-bit signed PCM."""
        out = bytearray(len(buf) * 2)
        j = 0
        for i in range(len(buf)):
            u8 = buf[i]
            s16 = (u8 - 128) << 8
            out[j] = s16 & 0xFF
            out[j + 1] = (s16 >> 8) & 0xFF
            j += 2
        return out

    @staticmethod
    @micropython.native
    def _convert_24_to_16(buf):
        """Convert 24-bit PCM to 16-bit PCM."""
        samples = len(buf) // 3
        out = bytearray(samples * 2)
        j = 0
        for i in range(samples):
            b0 = buf[j]
            b1 = buf[j + 1]
            b2 = buf[j + 2]
            s24 = (b2 << 16) | (b1 << 8) | b0
            if b2 & 0x80:
                s24 -= 0x1000000
            s16 = s24 >> 8
            out[i * 2] = s16 & 0xFF
            out[i * 2 + 1] = (s16 >> 8) & 0xFF
            j += 3
        return out

    @staticmethod
    @micropython.native
    def _convert_32_to_16(buf):
        """Convert 32-bit PCM to 16-bit PCM."""
        samples = len(buf) // 4
        out = bytearray(samples * 2)
        j = 0
        for i in range(samples):
            b0 = buf[j]
            b1 = buf[j + 1]
            b2 = buf[j + 2]
            b3 = buf[j + 3]
            s32 = (b3 << 24) | (b2 << 16) | (b1 << 8) | b0
            if b3 & 0x80:
                s32 -= 0x100000000
            s16 = s32 >> 16
            out[i * 2] = s16 & 0xFF
            out[i * 2 + 1] = (s16 >> 8) & 0xFF
            j += 4
        return out

    @staticmethod
    def _get_freq_duty(sample_rate):
        return (sample_rate * 256, 32768) # sensible defaults
        '''
        # These frequencies and duty cycles don't wake up the Fri3d Communicator when playing to headset, but that will be fixed so no need:
        if sample_rate == 8000:
            return (640000,1365)
        elif sample_rate == 11025:
            return (1060800,1024)
        elif sample_rate == 16000:
            return (512000,512)
        elif sample_rate == 22050:
            return (705600,1024)
        elif sample_rate == 32000:
            return (1024000,1024)
        elif sample_rate == 44100:
            return (1411200,2048)
        else:
            if __debug__: logger.debug("Uncommon sample rate %s, using default", sample_rate)
            return (sample_rate * 256, 32768)
        '''

    # ----------------------------------------------------------------------
    #  Upsampling (zero-order-hold)
    # ----------------------------------------------------------------------
    @staticmethod
    @micropython.native
    def _upsample_buffer(raw, factor):
        """Upsample 16-bit buffer by repeating samples."""
        if factor == 1:
            return raw

        upsampled = bytearray(len(raw) * factor)
        out_idx = 0
        for i in range(0, len(raw), 2):
            lo = raw[i]
            hi = raw[i + 1]
            for _ in range(factor):
                upsampled[out_idx] = lo
                upsampled[out_idx + 1] = hi
                out_idx += 2
        return upsampled

    @staticmethod
    @micropython.native
    def _volume_percent_to_shift(volume):
        """Convert 0-100 volume percent to a 0-16 right-shift amount."""
        if volume <= 0:
            return 16
        if volume >= 100:
            return 0
        return WAVStream._VOLUME_TO_SHIFT[volume]

    # ----------------------------------------------------------------------
    #  Read/decode one chunk from the WAV file to 16-bit PCM
    # ----------------------------------------------------------------------
    def _read_decode_chunk(self, f, total_orig):
        """Read one chunk from file, decode/convert/upsample to 16-bit PCM.

        Returns:
            tuple: (bytearray of 16-bit PCM data, original bytes read)
        """
        if self._format_tag == WAVStream.WAVE_FORMAT_ADPCM:
            remaining_compressed = self._data_size - total_orig
            remaining_compressed -= remaining_compressed % self._block_align
            if remaining_compressed <= 0:
                return None, 0
            max_blocks = min(self._adpcm_chunk_blocks, remaining_compressed // self._block_align)
            to_read = max_blocks * self._block_align
            if to_read <= 0:
                return None, 0
            raw_compressed = bytearray(f.read(to_read))
            if not raw_compressed:
                return None, 0
            decoded_size = max_blocks * self._spb * 2 * self._channels
            raw = bytearray(decoded_size)
            compressed_view = memoryview(raw_compressed)
            for block_idx in range(max_blocks):
                src_off = block_idx * self._block_align
                dst_off = block_idx * self._spb * 2 * self._channels
                adpcm_ima.decode_block_into(
                    compressed_view[src_off:src_off + self._block_align],
                    self._channels,
                    self._block_align,
                    raw,
                    dst_off,
                )
        else:
            bytes_per_second = self._original_rate * self._bytes_per_sample
            chunk_size = int(bytes_per_second / 10.7) # chunk_size of 8192 worked great with 22050hz stereo 16 bit so 88200 bytes per sample so fator 10.7
            to_read = min(chunk_size, self._data_size - total_orig)
            to_read -= to_read % self._bytes_per_sample
            if to_read <= 0:
                return None, 0
            raw = bytearray(f.read(to_read))
            if not raw:
                return None, 0
            if self._bits_per_sample == 8:
                raw = self._convert_8_to_16(raw)
            elif self._bits_per_sample == 24:
                raw = self._convert_24_to_16(raw)
            elif self._bits_per_sample == 32:
                raw = self._convert_32_to_16(raw)
        if self._upsample_factor > 1:
            raw = self._upsample_buffer(raw, self._upsample_factor)
        return raw, to_read

    # ----------------------------------------------------------------------
    #  Desktop playback (non-ESP32)
    # ----------------------------------------------------------------------
    def _desktop_player(self):
        """Name of the external player to use, or None to simulate timing."""
        return _detect_desktop_player()

    def _desktop_audio_path(self):
        """Path handed to the external player (overridden for decoded formats)."""
        return self.file_path

    def _play_desktop(self):
        """Play audio on desktop platforms via web audio or shell player."""
        webio = None
        try:
            import _webio

            webio = _webio
        except ImportError:
            pass

        if webio:
            self._web_audio = bool(webio.audio_play(self.file_path, self.volume))
            self.runs_async = True
            asyncio.get_event_loop().create_task(self._monitor_web_audio(webio))
            return

        player = self._desktop_player()
        quoted = _shell_quote(self._desktop_audio_path())

        if player is None:
            logger.warning("Desktop audio: no player found (afplay/ffplay/aplay/paplay); simulating timing")

        # Honor repeat_count like the I2S path does. repeat_count is re-read
        # every pass so set_repeat() changes apply mid-playback.
        self._repeat_played = 0
        while self._keep_running:
            if self._repeat_played >= self.repeat_count:
                break
            self._repeat_played += 1
            self._progress_samples = 0

            if player is None:
                if self._duration_ms is None:
                    break
                elapsed_ms = 0
                while self._keep_running:
                    if self._seek_ms is not None:
                        elapsed_ms = self._seek_ms
                        if elapsed_ms > self._duration_ms:
                            elapsed_ms = self._duration_ms
                        self._seek_ms = None
                        self._set_progress_ms(elapsed_ms)
                    if self._paused:
                        time.sleep_ms(20)
                        continue
                    time.sleep_ms(100)
                    elapsed_ms += 100
                    rate = self._original_rate or self._playback_rate
                    if rate:
                        self._progress_samples = min(
                            int(elapsed_ms / 1000.0 * rate),
                            self._total_samples
                        )
                    if elapsed_ms >= self._duration_ms:
                        break
            else:
                pid_file = "/tmp/mpos_audio_%d.pid" % id(self)
                qpid = _shell_quote(pid_file)
                if player == "afplay":
                    cmd = "afplay -v %.2f %s >/dev/null 2>&1 & echo $! > %s" % (
                        max(0.0, min(1.0, self.volume / 100.0)),
                        quoted,
                        qpid
                    )
                elif player == "ffplay":
                    cmd = "ffplay -nodisp -autoexit -loglevel quiet -volume %d %s >/dev/null 2>&1 & echo $! > %s" % (
                        self.volume,
                        quoted,
                        qpid
                    )
                elif player == "aplay":
                    cmd = "aplay -q %s >/dev/null 2>&1 & echo $! > %s" % (quoted, qpid)
                elif player == "mpg123":
                    cmd = "mpg123 -q -f %d %s >/dev/null 2>&1 & echo $! > %s" % (
                        int(self.volume * 327.68), quoted, qpid
                    )
                else:
                    cmd = "paplay %s >/dev/null 2>&1 & echo $! > %s" % (quoted, qpid)

                os.system(cmd)

                start_ticks = time.ticks_ms()
                paused_ms = 0
                paused_at = None
                while self._keep_running:
                    if self._seek_ms is not None:
                        # The external players used here cannot be seeked in
                        # place; drop the request rather than lie about it.
                        self._seek_ms = None
                    if self._paused:
                        if paused_at is None:
                            paused_at = time.ticks_ms()
                            os.system("kill -STOP $(cat %s)" % qpid)
                        time.sleep_ms(50)
                        continue
                    if paused_at is not None:
                        paused_ms += time.ticks_diff(time.ticks_ms(), paused_at)
                        paused_at = None
                        os.system("kill -CONT $(cat %s)" % qpid)
                    time.sleep_ms(100)
                    elapsed_ms = time.ticks_diff(time.ticks_ms(), start_ticks) - paused_ms
                    rate = self._original_rate or self._playback_rate
                    if rate:
                        self._progress_samples = min(
                            int(elapsed_ms / 1000.0 * rate),
                            self._total_samples
                        )
                    if elapsed_ms >= (self._duration_ms or 0):
                        break

                _stop_desktop_player(pid_file, not self._keep_running)

        if self.on_complete:
            self.on_complete("Finished: %s" % self.file_path)

    async def _monitor_web_audio(self, webio):
        try:
            # The first pass was already started by _play_desktop(). Honor
            # repeat_count like the I2S path; it is re-read every pass so
            # set_repeat() changes apply mid-playback.
            self._repeat_played = 1
            while self._keep_running:
                start_ticks = time.ticks_ms()
                self._progress_samples = 0
                while self._keep_running:
                    await asyncio.sleep_ms(100)
                    elapsed_ms = time.ticks_diff(time.ticks_ms(), start_ticks)
                    rate = self._original_rate or self._playback_rate
                    if rate:
                        self._progress_samples = min(
                            int(elapsed_ms / 1000.0 * rate),
                            self._total_samples
                        )
                    if elapsed_ms >= (self._duration_ms or 0):
                        break
                if not self._keep_running or self._repeat_played >= self.repeat_count:
                    break
                self._repeat_played += 1
                webio.audio_play(self.file_path, self.volume)
            if not self._keep_running:
                webio.audio_stop()
            if self.on_complete:
                self.on_complete("Finished: %s" % self.file_path)
        except Exception as e:
            logger.error("Error: %s", e)
            if self.on_complete:
                self.on_complete("Error: %s" % e)
        finally:
            self._is_playing = False
            if self.on_close:
                try:
                    self.on_close()
                except Exception as e:
                    logger.error("on_close failed: %s", e)

    # ----------------------------------------------------------------------
    #  Main playback routine
    # ----------------------------------------------------------------------
    def _apply_seek(self, f, data_start, data_size, bytes_per_sample,
                    format_tag, block_align):
        """Jump the file to the pending seek position; returns the new offset.

        Returns None when there was nothing to do or the position cannot be
        represented for this format (the request is then dropped).
        """
        ms = self._seek_ms
        self._seek_ms = None
        if ms is None or not self._original_rate:
            return None
        target_sample = ms * self._original_rate // 1000
        if format_tag == WAVStream.WAVE_FORMAT_ADPCM:
            if block_align <= 0 or self._spb <= 0:
                return None
            offset = (target_sample // self._spb) * block_align
            if offset > data_size:
                offset = (data_size // block_align) * block_align
            self._progress_samples = (offset // block_align) * self._spb
        else:
            if bytes_per_sample <= 0:
                return None
            offset = target_sample * bytes_per_sample
            offset -= offset % bytes_per_sample
            if offset > data_size:
                offset = (data_size // bytes_per_sample) * bytes_per_sample
            self._progress_samples = offset // bytes_per_sample
        try:
            f.seek(data_start + offset)
        except OSError:
            return None
        return offset

    def play(self):
        """Main synchronous playback routine (runs in separate thread)."""
        self._is_playing = True

        try:
            with open(self.file_path, 'rb') as f:
                st = os.stat(self.file_path)
                file_size = st[6]
                if __debug__: logger.debug("Playing %s (%s bytes)", self.file_path, file_size)

                # Parse WAV header
                data_start, data_size, original_rate, channels, bits_per_sample, format_tag, block_align, total_samples_frames = \
                    self._find_data_chunk(f)

                self._original_rate = original_rate
                self._channels = channels
                self._bits_per_sample = bits_per_sample
                self._data_size = data_size
                self._format_tag = format_tag
                self._block_align = block_align

                playback_rate, upsample_factor = self.compute_playback_rate(
                    original_rate,
                    self.requested_sample_rate,
                )

                self._playback_rate = playback_rate
                self._upsample_factor = upsample_factor

                # This influences how long it takes for the audio to start; low values: more responsive, high values: slow start but smoother
                # ibuf = playback_rate # doesnt account for stereo vs mono...
                #ibuf = 8192 * 1 # more jitters when playing audio and doing other things like updating the UI
                ibuf = self.compute_i2s_buffer_size(playback_rate, channels)
                #ibuf = 8192 * 8 # 64KiB seems to help for reducing stutter while playing music + QuasiBird

                if __debug__: logger.debug("%s Hz, %s-bit, %s-ch", original_rate, bits_per_sample, channels)
                if __debug__: logger.debug("Playback at %s Hz (upsample factor %s)", playback_rate, upsample_factor)

                if data_size > file_size - data_start:
                    data_size = file_size - data_start
                    self._data_size = data_size

                bytes_per_sample = (bits_per_sample // 8) * channels
                self._bytes_per_sample = bytes_per_sample
                if format_tag == WAVStream.WAVE_FORMAT_ADPCM or bytes_per_sample > 0:
                    self._total_samples = total_samples_frames
                    self._duration_ms = int((self._total_samples / original_rate) * 1000)

                if __debug__: logger.debug("I2S init params: requested_rate=%s, playback_rate=%s, original_rate=%s, channels=%s, bits=16, i2s_pins=%s", self.requested_sample_rate, playback_rate, original_rate, channels, self.i2s_pins)

                if sys.platform != "esp32" and not self.force_pcm:
                    self._play_desktop()
                    return

                # Initialize I2S (always 16-bit output), or reuse a warm one.
                self._i2s_ibuf = ibuf
                try:
                    self._open_or_reuse_i2s(playback_rate, channels, ibuf, self.warm_ms > 0)
                except Exception as e:
                    logger.error("I2S init failed: %s", e)
                    return
                ibuf = self._i2s_ibuf

                if __debug__: logger.debug("Playing %s bytes (volume %s%%)", data_size, self.volume)

                self._repeat_played = 0
                play_start_ms = time.ticks_ms()
                played_ms = 0

                # Chunk decode moved to _read_decode_chunk method.

                if format_tag == WAVStream.WAVE_FORMAT_ADPCM:
                    self._spb = adpcm_ima.samples_per_block(block_align, channels)
                    decoded_bytes_per_block = self._spb * 2 * channels
                    self._adpcm_chunk_blocks = max(
                        1,
                        (playback_rate * 2 * channels // 10) // decoded_bytes_per_block,
                    )

                while self._keep_running:
                    if self._repeat_played >= self.repeat_count:
                        break
                    self._repeat_played += 1
                    self._progress_samples = 0
                    total_original = 0
                    f.seek(data_start)

                    while total_original < data_size and self._keep_running:
                        if self._seek_ms is not None:
                            seeked = self._apply_seek(
                                f, data_start, data_size, bytes_per_sample,
                                format_tag, block_align)
                            if seeked is not None:
                                total_original = seeked
                                continue
                        if self._paused:
                            playback_turn.idle()
                            time.sleep_ms(10)
                            continue
                        chunk, to_read = self._read_decode_chunk(f, total_original)
                        if chunk is None:
                            break

                        if self.volume < 100:
                            volume_shift = self._volume_percent_to_shift(self.volume)
                            if self._i2s and volume_shift > 0:
                                self._i2s.shift(buf=chunk, bits=16, shift=-volume_shift)

                        if self._i2s:
                            self._write_i2s(memoryview(chunk))
                        else:
                            num_samples = len(chunk) // (2 * channels)
                            time.sleep(num_samples / playback_rate)

                        total_original += to_read
                        if format_tag == WAVStream.WAVE_FORMAT_ADPCM:
                            self._progress_samples = (total_original // block_align) * self._spb
                        else:
                            self._progress_samples = total_original // bytes_per_sample

                        if self._keep_running:
                            time.sleep_ms(1)

                    if original_rate > 0:
                        played_ms += self._progress_samples * 1000 // original_rate

                playback_turn.idle()
                if self._i2s and self._keep_running:
                    # Wait for queued audio to finish playing: sleep until the
                    # wall clock catches up with the duration that was queued.
                    # A fixed ibuf/bytes_per_second estimate overshoots badly
                    # at low byte rates (2 extra seconds at 8 kHz mono).
                    elapsed_ms = time.ticks_diff(time.ticks_ms(), play_start_ms)
                    drain_ms = WAVStream.compute_drain_ms(played_ms, elapsed_ms)
                    # A seek skips over source time, so the samples-written
                    # estimate can exceed what the ring actually holds. The
                    # ring is the real upper bound.
                    max_drain_ms = ibuf * 1000 // (playback_rate * channels * 2)
                    if drain_ms > max_drain_ms:
                        drain_ms = max_drain_ms
                    if drain_ms > 0:
                        time.sleep_ms(drain_ms)

                if __debug__: logger.debug("Finished playing %s", self.file_path)
                if self.on_complete:
                    self.on_complete(f"Finished: {self.file_path}")

        except Exception as e:
            logger.error("Error: %s", e)
            if self.on_complete:
                self.on_complete(f"Error: {e}")

        finally:
            if not self.runs_async:
                self._is_playing = False
                self._teardown_i2s()

    def _open_or_reuse_i2s(self, playback_rate, channels, ibuf, keep_warm):
        """Start I2S for this format, or reuse a matching warm output."""
        i2s_format = machine.I2S.MONO if channels == 1 else machine.I2S.STEREO
        if __debug__: logger.debug("I2S config: format=%s, ibuf=%s, has_sck=%s, mck_pin=%s, warm_ms=%s", 'MONO' if channels == 1 else 'STEREO', ibuf, bool(self.i2s_pins.get('sck')), self.i2s_pins.get('mck'), self.warm_ms)
        pins_key = (self.i2s_pins.get('mck'), self.i2s_pins.get('sck'),
                    self.i2s_pins.get('ws'), self.i2s_pins.get('sd'))
        warm = WAVStream._warm
        if keep_warm and warm and warm["rate"] == playback_rate \
                and warm["fmt"] == i2s_format and warm["pins"] == pins_key:
            # Same clocks and format as the previous clip: reuse them. No
            # MCLK/I2S restart and no DAC re-unmute, so nothing clicks.
            WAVStream._warm_busy = True
            WAVStream._cancel_warm_timer()
            self._i2s = warm["i2s"]
            self._i2s_ibuf = warm["ibuf"]
            self._mck_pwm = warm["mck"]
            if __debug__: logger.debug("Reusing warm I2S/MCLK")
        else:
            if warm:
                WAVStream.release_warm()
            self._open_i2s_output(playback_rate, i2s_format, ibuf, keep_warm)
            if keep_warm and self._i2s:
                WAVStream._warm = {"i2s": self._i2s, "mck": self._mck_pwm,
                                   "ibuf": self._i2s_ibuf,
                                   "rate": playback_rate, "fmt": i2s_format,
                                   "pins": pins_key, "on_close": self.on_close}
                WAVStream._warm_busy = True

    def _teardown_i2s(self):
        """Close I2S, or leave a matching warm output running."""
        warm = WAVStream._warm
        if warm and self._i2s is warm["i2s"]:
            # Warm output: leave the clocks running and the codec unmuted;
            # the idle timer (or release_warm()) tears them down later.
            self._i2s = None
            self._mck_pwm = None
            WAVStream._warm_busy = False
            WAVStream._arm_warm_timer(self.warm_ms)
        else:
            if self.on_close:
                try:
                    self.on_close()
                except Exception as e:
                    logger.error("on_close failed: %s", e)
            if self._i2s:
                if __debug__: logger.debug("Done playing, doing i2s deinit")
                self._i2s.deinit() # disabling this does not fix the "play just once" issue
                self._i2s = None
            if self._mck_pwm:
                try:
                    if __debug__: logger.debug("Done playing, stopping MCLK PWM")
                    self._mck_pwm.deinit()
                finally:
                    self._mck_pwm = None

    def _open_i2s_output(self, playback_rate, i2s_format, ibuf, keep_warm):
        """Start MCLK, notify the codec and open I2S TX.

        Default order: MCLK -> on_open -> I2S, so on_open runs before
        machine.I2S() binds the pins (boards that mux pins in on_open rely on
        this). Warm order: MCLK -> I2S -> prime with silence -> on_open, so the
        codec is unmuted only once the clocks are stable and carrying silence.
        """
        if 'mck' in self.i2s_pins:
            from mpos.audio import mclk
            try:
                freq, duty = WAVStream._get_freq_duty(playback_rate)
                self._mck_pwm = mclk.start(self.i2s_pins['mck'], freq, duty)
                if __debug__: logger.debug("MCLK PWM started at %s Hz with duty cycle %s/65535", freq, duty)
            except Exception as e:
                logger.error("MCLK PWM init failed: %s", e)
        if self.on_sample_rate:
            try:
                playback_rate = self.on_sample_rate(playback_rate) or playback_rate
            except Exception as e:
                logger.error("on_sample_rate failed: %s", e)
        if not keep_warm:
            self._call_on_open()
        if self.i2s_pins.get("sck"):
            self._i2s = self._create_i2s(
                sck=machine.Pin(self.i2s_pins['sck'], machine.Pin.OUT),
                ws=machine.Pin(self.i2s_pins['ws'], machine.Pin.OUT),
                sd=machine.Pin(self.i2s_pins['sd'], machine.Pin.OUT),
                mode=machine.I2S.TX, bits=16, format=i2s_format,
                rate=playback_rate, ibuf=ibuf)
        else:
            self._i2s = self._create_i2s(
                ws=machine.Pin(self.i2s_pins['ws'], machine.Pin.OUT),
                sd=machine.Pin(self.i2s_pins['sd'], machine.Pin.OUT),
                mode=machine.I2S.TX, bits=16, format=i2s_format,
                rate=playback_rate, ibuf=ibuf)
        if keep_warm:
            try:
                self._i2s.write(bytearray(1024))
            except Exception as e:
                logger.error("I2S prime failed: %s", e)
            time.sleep_ms(8)
            self._call_on_open()
            time.sleep_ms(10)

    def _write_i2s(self, remaining):
        """Write a memoryview of samples; this takes about as long as they play."""
        while remaining:
            playback_turn.idle()
            written = self._i2s.write(remaining)
            playback_turn.preparing()
            if written is None:
                written = len(remaining)
            if written <= 0:
                time.sleep_ms(1)
                continue
            remaining = remaining[written:]

    def _create_i2s(self, ibuf, **kwargs):
        """machine.I2S, with a smaller buffer if the internal RAM is too full:
        that may stutter while the board is busy, but it is not silent."""
        collected = False
        while True:
            try:
                i2s = machine.I2S(0, ibuf=ibuf, **kwargs)
                self._i2s_ibuf = ibuf
                return i2s
            except OSError as e:
                if not e.args or e.args[0] != errno.ENOMEM:
                    raise
                if not collected:
                    # Closed TLS connections keep internal RAM until then.
                    gc.collect()
                    collected = True
                elif ibuf > self._I2S_BUFFER_MIN:
                    ibuf = max(ibuf // 2, self._I2S_BUFFER_MIN)
                    logger.warning("internal RAM is low, using a %s byte I2S buffer", ibuf)
                else:
                    raise

    def _call_on_open(self):
        if self.on_open:
            try:
                self.on_open()
            except Exception as e:
                logger.error("on_open failed: %s", e)

    def set_repeat(self, count):
        """Set total number of times to play the file."""
        try:
            count = int(count)
        except (TypeError, ValueError):
            return
        if count < 0:
            count = 0
        self.repeat_count = count

    def set_volume(self, vol):
        self.volume = vol
        if self._web_audio:
            try:
                import _webio

                _webio.audio_volume(vol)
            except ImportError:
                pass
