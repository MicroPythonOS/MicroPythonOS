# AudioManager - Core Audio Management Service
# Registry-based audio routing with device descriptors and session control

import _thread
import logging
import math
import os
import sys

from ..shared_preferences import SharedPreferences
from ..task_manager import TaskManager
from . import playback_turn

logger = logging.getLogger(__name__)


class StereoNotSupported(Exception):
    pass


class AudioManager:
    """
    Centralized audio management service with device registry and session control.

    Usage:
        from mpos import AudioManager

        AudioManager.add(AudioManager.Output(...))
        AudioManager.add(AudioManager.Input(...))

        player = AudioManager.player(file_path="music.wav")
        player.start()
    """

    STREAM_MUSIC = 0
    STREAM_NOTIFICATION = 1
    STREAM_ALARM = 2

    _instance = None

    class Output:
        def __init__(
            self,
            name,
            kind,
            channels=1,
            i2s_pins=None,
            buzzer_pin=None,
            buzzer_gain=800,
            buzzer_carrier=0,
            buzzer_emphasis=0,
            buzzer_mod=0,
            preferred_sample_rate=None,
            on_open=None,
            on_close=None,
            warm_ms=0,
        ):
            """warm_ms: keep the I2S clocks running and the codec unmuted for this
            many ms after a clip ends, so back-to-back clips start click-free
            (codecs such as the ES8311 click on every clock restart / unmute).
            0 (default) closes the output after every clip. The warm output is
            also released by WAVStream.release_warm() and before recording."""
            if kind not in ("i2s", "buzzer"):
                raise ValueError("Output.kind must be 'i2s' or 'buzzer'")
            if channels not in (1, 2):
                raise ValueError("Output.channels must be 1 or 2")

            self.name = name
            self.kind = kind
            self.channels = channels
            self.buzzer_gain = int(buzzer_gain)
            self.buzzer_carrier = int(buzzer_carrier)
            self.buzzer_emphasis = int(buzzer_emphasis)
            self.buzzer_mod = int(buzzer_mod)
            self.preferred_sample_rate = preferred_sample_rate
            self.on_open = on_open
            self.on_close = on_close
            self.warm_ms = int(warm_ms or 0)

            if kind == "i2s":
                if not i2s_pins:
                    raise ValueError("Output.i2s_pins required for i2s output")
                self._validate_i2s_pins(i2s_pins)
                self.i2s_pins = dict(i2s_pins)
                self.buzzer_pin = None
            else:
                if buzzer_pin is None:
                    raise ValueError("Output.buzzer_pin required for buzzer output")
                self.buzzer_pin = buzzer_pin
                self.i2s_pins = None

        @staticmethod
        def _validate_i2s_pins(i2s_pins):
            allowed = {"sck", "ws", "sd", "mck"}
            for key in i2s_pins:
                if key not in allowed:
                    raise ValueError("Invalid i2s_pins key for output: %s" % key)
            for key in ("ws", "sd"):
                if key not in i2s_pins:
                    raise ValueError("i2s_pins must include '%s'" % key)

        def __repr__(self):
            return "<AudioOutput %s kind=%s>" % (self.name, self.kind)

    class Input:
        def __init__(
            self,
            name,
            kind,
            channels=1,
            i2s_pins=None,
            adc_mic_pin=None,
            pdm_pins=None,
            preferred_sample_rate=None,
            on_open=None,
            on_close=None,
        ):
            if kind not in ("i2s", "adc", "pdm"):
                raise ValueError("Input.kind must be 'i2s', 'adc', or 'pdm'")
            if channels != 1:
                raise StereoNotSupported("Input channels=2 not supported yet")

            self.name = name
            self.kind = kind
            self.channels = channels
            self.preferred_sample_rate = preferred_sample_rate
            self.on_open = on_open
            self.on_close = on_close

            if kind == "i2s":
                if not i2s_pins:
                    raise ValueError("Input.i2s_pins required for i2s input")
                self._validate_i2s_pins(i2s_pins)
                self.i2s_pins = dict(i2s_pins)
                self.adc_mic_pin = None
                self.pdm_pins = None
            elif kind == "pdm":
                if not pdm_pins:
                    raise ValueError("Input.pdm_pins required for pdm input")
                self._validate_pdm_pins(pdm_pins)
                self.pdm_pins = dict(pdm_pins)
                self.i2s_pins = None
                self.adc_mic_pin = None
            else:
                if adc_mic_pin is None:
                    raise ValueError("Input.adc_mic_pin required for adc input")
                self.adc_mic_pin = adc_mic_pin
                self.i2s_pins = None
                self.pdm_pins = None

        @staticmethod
        def _validate_i2s_pins(i2s_pins):
            allowed = {"sck_in", "sck", "ws", "sd_in", "mck"}
            for key in i2s_pins:
                if key not in allowed:
                    raise ValueError("Invalid i2s_pins key for input: %s" % key)
            for key in ("ws", "sd_in"):
                if key not in i2s_pins:
                    raise ValueError("i2s_pins must include '%s'" % key)

        @staticmethod
        def _validate_pdm_pins(pdm_pins):
            allowed = {"sck_in", "sck", "sd_in"}
            for key in pdm_pins:
                if key not in allowed:
                    raise ValueError("Invalid pdm_pins key for input: %s" % key)
            if "sd_in" not in pdm_pins:
                raise ValueError("pdm_pins must include 'sd_in'")

        def __repr__(self):
            return "<AudioInput %s kind=%s>" % (self.name, self.kind)

    def __init__(self):
        if getattr(self, "_initialized", False):
            return

        AudioManager._instance = self
        self._outputs = []
        self._inputs = []
        self._default_output = None
        self._default_input = None
        self._audio_prefs = SharedPreferences("com.micropythonos.settings.audio")
        self._active_sessions = []
        self._volume = max(0, min(100, self._audio_prefs.get_int("volume", 50)))
        self._initialized = True

    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    @classmethod
    def get(cls):
        # __new__ caches the singleton before __init__ runs, so a constructor
        # call that raises (a wrong keyword argument, a preferences read that
        # fails at boot) would leave a half-built instance behind every later
        # caller. Rebuild one that never finished initialising.
        if cls._instance is None or not getattr(cls._instance, "_initialized", False):
            cls._instance = None
            cls._instance = cls()
        return cls._instance

    @classmethod
    def add(cls, device):
        return cls.get()._add_device(device)

    def _add_device(self, device):
        if isinstance(device, AudioManager.Output):
            self._outputs.append(device)
            if device.kind == "buzzer":
                self._reserve_buzzer_driver()
                self._load_buzzer_tuning(device)
            if self._default_output is None:
                self._default_output = device
            return device
        if isinstance(device, AudioManager.Input):
            self._inputs.append(device)
            if self._default_input is None:
                self._default_input = device
            return device
        raise ValueError("Unsupported device type")

    @classmethod
    def get_outputs(cls):
        return list(cls.get()._outputs)

    @classmethod
    def get_inputs(cls):
        return list(cls.get()._inputs)

    @staticmethod
    def _reserve_buzzer_driver():
        """Reserve the piezo PCM driver's timer interrupt.

        Registering a buzzer output happens at boot, while CPU interrupt
        vectors are still available; by the time an app actually plays a file
        the low/medium pool can be exhausted by the rest of the firmware. The
        driver keeps the vector for the lifetime of the firmware, so reserving
        it here makes playback fail-proof.
        """
        if sys.platform != "esp32":
            return
        try:
            import buzzer

            buzzer.reserve()
        except Exception as e:
            logger.warning("could not reserve the buzzer driver: %s", e)

    @classmethod
    def get_default_output(cls):
        return cls.get()._resolve_default_output()

    @classmethod
    def get_default_input(cls):
        return cls.get()._resolve_default_input()

    @classmethod
    def open_pcm(cls, rate, channels=1, output=None):
        """A ``write(buf)`` sink for audio the app synthesises itself.

        The app says "here are samples"; the device is the user's choice in
        Settings -> Audio unless the app names one (an ``Output`` or its name),
        because an app should not have to know whether this board has a DAC, a
        piezo, or both.
        """
        from mpos.audio.pcm_stream import PcmSink

        if isinstance(output, str):
            output = cls.find_output_by_name(output)
        if output is None:
            output = cls.get_default_output()
        return PcmSink(rate, channels=channels, output=output)

    @classmethod
    def set_default_output(cls, output):
        cls.get()._default_output = output
        if output is not None:
            cls.get()._save_audio_pref("output_device", output.name)

    @classmethod
    def set_default_input(cls, input_device):
        cls.get()._default_input = input_device
        if input_device is not None:
            cls.get()._save_audio_pref("input_device", input_device.name)

    @classmethod
    def set_volume(cls, volume):
        manager = cls.get()
        try:
            volume_int = int(round(volume))
        except (TypeError, ValueError):
            return manager._volume
        volume_int = max(0, min(100, volume_int))
        manager._volume = volume_int

        for session in list(manager._active_sessions):
            stream = getattr(session, "_stream", None)
            if stream and hasattr(stream, "set_volume"):
                try:
                    stream.set_volume(volume_int)
                except Exception:
                    pass

        return volume_int

    @classmethod
    def get_volume(cls):
        return cls.get()._volume

    @classmethod
    def set_default_volume(cls, volume):
        if cls.get()._audio_prefs.get_int("volume", None) is None:
            cls.set_volume(volume)

    @classmethod
    def save_volume(cls):
        manager = cls.get()
        if manager._audio_prefs.get_int("volume", -1) != manager._volume:
            manager._save_audio_pref("volume", str(manager._volume))

    def _save_audio_pref(self, key, value):
        try:
            editor = self._audio_prefs.edit()
            editor.put_string(key, value)
            editor.commit()
        except Exception as exc:
            logger.error("Could not persist %s: %s", key, exc)

    # Buzzer-as-speaker tuning knobs, exposed by the audio settings app and
    # persisted in the audio preferences (name -> (min, max)):
    #   buzzer_gain     source overdrive before the PWM; 100 keeps the samples
    #                   untouched, higher values hard-clip them into the square
    #                   waves a piezo disc can reproduce
    #   buzzer_carrier  PWM carrier as a multiple of the sample rate (0 = auto,
    #                   which is one multiple, or more when that is below
    #                   16 kHz). It has to be a whole multiple: a carrier that
    #                   is not (78 kHz for a 22.05 kHz file) makes the duty
    #                   updates drift against the carrier and the disc squeals
    #   buzzer_emphasis pre-emphasis (high-pass) strength in percent, 0..90
    #   buzzer_mod      ring-modulation frequency in Hz; 0 = off, moves the
    #                   baseband into the disc's resonance window
    BUZZER_TUNING = {
        "buzzer_gain": (0, 3200),
        "buzzer_carrier": (0, 8),
        "buzzer_emphasis": (0, 90),
        "buzzer_mod": (0, 8000),
    }

    @classmethod
    def set_buzzer_tuning(cls, key, value):
        """Set one tuning knob on every buzzer output and persist it.

        Returns the clamped value, or None when the value is not a number.
        """
        limits = cls.BUZZER_TUNING.get(key)
        if limits is None:
            raise ValueError("unknown buzzer tuning: %s" % key)
        try:
            value = int(value)
        except (TypeError, ValueError):
            return None
        value = max(limits[0], min(limits[1], value))
        manager = cls.get()
        for output in manager._outputs:
            if output.kind == "buzzer":
                setattr(output, key, value)
        manager._save_audio_pref(key, str(value))
        return value

    def _load_buzzer_tuning(self, device):
        for key, limits in self.BUZZER_TUNING.items():
            stored = self._audio_prefs.get_string(key, "")
            if not stored:
                continue
            try:
                value = int(stored)
            except (TypeError, ValueError):
                logger.warning("Ignoring invalid %s preference: %s", key, stored)
                continue
            setattr(device, key, max(limits[0], min(limits[1], value)))

    @classmethod
    def get_buzzer_tuning(cls, key):
        if key not in cls.BUZZER_TUNING:
            raise ValueError("unknown buzzer tuning: %s" % key)
        output = cls.find_output_by_kind("buzzer")
        return getattr(output, key, None) if output else None

    @classmethod
    def set_buzzer_gain(cls, gain):
        return cls.set_buzzer_tuning("buzzer_gain", gain)

    @classmethod
    def get_buzzer_gain(cls):
        return cls.get_buzzer_tuning("buzzer_gain")

    @classmethod
    def find_output_by_name(cls, name):
        for output in cls.get()._outputs:
            if output.name == name:
                return output
        return None

    @classmethod
    def find_input_by_name(cls, name):
        for input_device in cls.get()._inputs:
            if input_device.name == name:
                return input_device
        return None

    @classmethod
    def find_output_by_kind(cls, kind):
        for output in cls.get()._outputs:
            if output.kind == kind:
                return output
        return None

    @classmethod
    def find_input_by_kind(cls, kind):
        for input in cls.get()._inputs:
            if input.kind == kind:
                return input
        return None

    def _resolve_default_output(self):
        stored_name = self._audio_prefs.get_string("output_device", "")
        if stored_name:
            output = self.find_output_by_name(stored_name)
            if output:
                self._default_output = output
                return output
            if self._outputs:
                logger.warning("Preferred output '%s' not found; using '%s'", stored_name, self._outputs[0].name)
        if self._outputs:
            self._default_output = self._outputs[0]
            return self._default_output
        return None

    def _resolve_default_input(self):
        stored_name = self._audio_prefs.get_string("input_device", "")
        if stored_name:
            input_device = self.find_input_by_name(stored_name)
            if input_device:
                self._default_input = input_device
                return input_device
            if self._inputs:
                logger.warning("Preferred input '%s' not found; using '%s'", stored_name, self._inputs[0].name)
        if self._inputs:
            self._default_input = self._inputs[0]
            return self._default_input
        return None

    @classmethod
    def get_active_player(cls, stream_type=None, file_path=None):
        manager = cls.get()
        manager._cleanup_inactive()
        for session in list(manager._active_sessions):
            if isinstance(session, Player):
                if stream_type is not None and session.stream_type != stream_type:
                    continue
                if file_path is not None and session.file_path != file_path:
                    continue
                if session.is_playing():
                    return session
        return None

    @classmethod
    def get_active_track(cls, stream_type=None):
        player = cls.get_active_player(stream_type=stream_type)
        if player and player.file_path:
            return player.file_path
        return None

    @classmethod
    def player(
        cls,
        file_path=None,
        rtttl=None,
        stream_type=None,
        on_complete=None,
        output=None,
        sample_rate=None,
        volume=None,
    ):
        return Player(
            manager=cls.get(),
            file_path=file_path,
            rtttl=rtttl,
            stream_type=stream_type,
            on_complete=on_complete,
            output=output,
            sample_rate=sample_rate,
            volume=volume,
        )

    @classmethod
    def rtttl_player(cls, rtttl, **kwargs):
        return cls.player(rtttl=rtttl, **kwargs)

    @classmethod
    def recorder(
        cls,
        file_path,
        input=None,
        sample_rate=None,
        on_complete=None,
        duration_ms=None,
        **adc_config
    ):
        return Recorder(
            manager=cls.get(),
            file_path=file_path,
            input_device=input,
            sample_rate=sample_rate,
            on_complete=on_complete,
            duration_ms=duration_ms,
            adc_config=adc_config,
        )

    # ----------------------------------------------------------------------
    #  Private recording helpers (shared by stream_record_* modules)
    # ----------------------------------------------------------------------
    @staticmethod
    def _record_makedirs(path):
        if not path:
            return
        parts = path.split("/")
        current = ""
        for part in parts:
            if not part:
                continue
            current = current + "/" + part if current else part
            try:
                os.mkdir(current)
            except OSError:
                pass

    @staticmethod
    def _record_create_wav_header(sample_rate, num_channels, bits_per_sample, data_size):
        byte_rate = sample_rate * num_channels * (bits_per_sample // 8)
        block_align = num_channels * (bits_per_sample // 8)
        file_size = data_size + 36

        header = bytearray(44)
        header[0:4] = b"RIFF"
        header[4:8] = file_size.to_bytes(4, "little")
        header[8:12] = b"WAVE"
        header[12:16] = b"fmt "
        header[16:20] = (16).to_bytes(4, "little")
        header[20:22] = (1).to_bytes(2, "little")
        header[22:24] = num_channels.to_bytes(2, "little")
        header[24:28] = sample_rate.to_bytes(4, "little")
        header[28:32] = byte_rate.to_bytes(4, "little")
        header[32:34] = block_align.to_bytes(2, "little")
        header[34:36] = bits_per_sample.to_bytes(2, "little")
        header[36:40] = b"data"
        header[40:44] = data_size.to_bytes(4, "little")
        return bytes(header)

    @staticmethod
    def _record_update_wav_header(file_path, data_size):
        file_size = data_size + 36
        f = open(file_path, "r+b")
        f.seek(4)
        f.write(file_size.to_bytes(4, "little"))
        f.seek(40)
        f.write(data_size.to_bytes(4, "little"))
        f.close()

    @staticmethod
    def _record_generate_sine_wave_chunk(sample_rate, chunk_size, sample_offset):
        frequency = 440
        amplitude = 16000
        num_samples = chunk_size // 2
        buf = bytearray(chunk_size)

        for i in range(num_samples):
            t = (sample_offset + i) / sample_rate
            sample = int(amplitude * math.sin(2 * math.pi * frequency * t))
            if sample > 32767:
                sample = 32767
            elif sample < -32768:
                sample = -32768
            buf[i * 2] = sample & 0xFF
            buf[i * 2 + 1] = (sample >> 8) & 0xFF

        return buf, num_samples

    @classmethod
    def record_wav_adc(
        cls,
        file_path,
        duration_ms=None,
        sample_rate=None,
        adc_pin=None,
        on_complete=None,
        **adc_config
    ):
        manager = cls.get()
        from mpos.audio.stream_record_adc import ADCRecordStream

        stream = ADCRecordStream(
            file_path=file_path,
            duration_ms=duration_ms,
            sample_rate=sample_rate,
            adc_pin=adc_pin,
            on_complete=on_complete,
            **adc_config,
        )
        session = _ADCRecorderSession(manager, stream)
        manager._resolve_conflicts(session)
        manager._register_session(session)

        _thread.stack_size(TaskManager.good_stack_size())
        _thread.start_new_thread(session._record_thread, ())
        return True

    @classmethod
    def stop(cls):
        return cls.get()._stop_all()

    def _stop_all(self):
        for session in list(self._active_sessions):
            session.stop()
        self._active_sessions = []

    def _register_session(self, session):
        self._active_sessions.append(session)

    def _session_finished(self, session):
        if session in self._active_sessions:
            self._active_sessions.remove(session)

    def _cleanup_inactive(self):
        active = []
        for session in self._active_sessions:
            if session.is_active():
                active.append(session)
        self._active_sessions = active

    def _resolve_conflicts(self, new_session):
        self._cleanup_inactive()
        to_stop = []
        for session in self._active_sessions:
            if self._sessions_conflict(session, new_session):
                to_stop.append(session)
        for session in to_stop:
            session.stop()
            if session in self._active_sessions:
                self._active_sessions.remove(session)

    @staticmethod
    def _pins_compatible(existing_signal, new_signal):
        if existing_signal == new_signal and existing_signal in ("ws", "sck"):
            return True
        return False

    def _sessions_conflict(self, existing, new_session):
        existing_pins = existing.pin_usage()
        new_pins = new_session.pin_usage()
        shared_clock = False

        for pin, new_signal in new_pins.items():
            if pin in existing_pins:
                existing_signal = existing_pins[pin]
                if self._pins_compatible(existing_signal, new_signal):
                    shared_clock = True
                    continue
                return True

        if shared_clock:
            if existing.sample_rate is None or new_session.sample_rate is None:
                return True
            if existing.sample_rate != new_session.sample_rate:
                return True

        return False

    def _start_player(self, player):
        if player.output is None:
            player.output = self._resolve_default_output()
        if player.output is None:
            raise ValueError("No output device registered")

        if player.stream_type is None:
            player.stream_type = (
                self.STREAM_NOTIFICATION if player.rtttl else self.STREAM_MUSIC
            )

        if player.output.kind == "buzzer" and not player.rtttl and not player.file_path:
            raise ValueError("RTTTL string or file_path required for buzzer output")
        if player.output.kind == "i2s" and not player.file_path:
            raise ValueError("file_path required for i2s output")

        player.sample_rate = self._determine_player_rate(player)

        self._resolve_conflicts(player)
        self._register_session(player)

        _thread.stack_size(TaskManager.good_stack_size())
        playback_turn.begin()
        try:
            _thread.start_new_thread(player._play_thread, ())
        except Exception:
            playback_turn.end()
            raise

    def _start_recorder(self, recorder):
        if recorder.input_device is None:
            recorder.input_device = self._resolve_default_input()
        if recorder.input_device is None:
            raise ValueError("No input device registered")

        recorder.sample_rate = self._determine_recorder_rate(recorder)

        self._resolve_conflicts(recorder)
        self._register_session(recorder)

        _thread.stack_size(TaskManager.good_stack_size())
        _thread.start_new_thread(recorder._record_thread, ())

    def _determine_player_rate(self, player):
        if player.output.kind != "i2s":
            return None

        preferred = player.sample_rate or player.output.preferred_sample_rate

        from mpos.audio.stream_wav import WAVStream

        if player.file_path.lower().endswith(".mp3"):
            from mpos.audio.mp3 import get_info

            original_rate = get_info(player.file_path)["sample_rate"]
        else:
            original_rate = WAVStream.get_wav_info(player.file_path)["sample_rate"]
        playback_rate, _ = WAVStream.compute_playback_rate(original_rate, preferred)
        return playback_rate

    def _determine_recorder_rate(self, recorder):
        if recorder.sample_rate:
            return recorder.sample_rate
        if recorder.input_device and recorder.input_device.preferred_sample_rate:
            return recorder.input_device.preferred_sample_rate
        return 16000


class _ADCRecorderSession:
    def __init__(self, manager, stream):
        self._manager = manager
        self._stream = stream
        self.sample_rate = stream.sample_rate

    def start(self):
        self._manager._resolve_conflicts(self)
        self._manager._register_session(self)

        _thread.stack_size(TaskManager.good_stack_size())
        _thread.start_new_thread(self._record_thread, ())

    def stop(self):
        if self._stream:
            self._stream.stop()
        self._manager._session_finished(self)

    def is_active(self):
        return self.is_recording()

    def is_recording(self):
        return self._stream is not None and self._stream.is_recording()

    def pin_usage(self):
        adc_pin = getattr(self._stream, "adc_pin", None)
        if adc_pin is None:
            return {}
        return {adc_pin: "adc"}

    def _record_thread(self):
        try:
            self._stream.record()
        finally:
            self._manager._session_finished(self)


class Player:
    def __init__(
        self,
        manager,
        file_path=None,
        rtttl=None,
        stream_type=None,
        on_complete=None,
        output=None,
        sample_rate=None,
        volume=None,
    ):
        self._manager = manager
        self.file_path = file_path
        self.rtttl = rtttl
        self.stream_type = stream_type
        self.on_complete = on_complete
        self.output = output
        self.sample_rate = sample_rate
        self.volume = volume
        self._repeat_count = 1
        self._stream = None
        self._buzzer = None

    def start(self):
        self._manager._start_player(self)

    def stop(self):
        if self._stream:
            self._stream.stop()
        if self._buzzer:
            try:
                from machine import Pin
                self._buzzer.deinit()
                Pin(self.output.buzzer_pin, Pin.IN)  # reconfigure buzzer_pin as INPUT to disassociate it from PWM
                self._buzzer = None
            except Exception:
                pass
        self._manager._session_finished(self)

    def pause(self):
        if self._stream and hasattr(self._stream, "pause"):
            self._stream.pause()

    def resume(self):
        if self._stream and hasattr(self._stream, "resume"):
            self._stream.resume()

    def seek(self, position_ms):
        """Jump to position_ms when the stream supports seeking."""
        if self._stream and hasattr(self._stream, "seek"):
            return self._stream.seek(position_ms)
        return False

    def set_repeat(self, count):
        try:
            count = int(count)
        except (TypeError, ValueError):
            return
        if count < 0:
            count = 0
        self._repeat_count = count
        if self._stream and hasattr(self._stream, "set_repeat"):
            self._stream.set_repeat(count)

    def is_active(self):
        return self.is_playing()

    def is_playing(self):
        return self._stream is not None and self._stream.is_playing()

    def get_progress_percent(self):
        if self._stream and hasattr(self._stream, "get_progress_percent"):
            return self._stream.get_progress_percent()
        return None

    def get_progress_ms(self):
        if self._stream and hasattr(self._stream, "get_progress_ms"):
            return self._stream.get_progress_ms()
        return None

    def get_duration_ms(self):
        if self._stream and hasattr(self._stream, "get_duration_ms"):
            return self._stream.get_duration_ms()
        return None

    def pin_usage(self):
        if not self.output:
            return {}
        if self.output.kind == "buzzer":
            return {self.output.buzzer_pin: "buzzer"}
        if self.output.kind == "i2s":
            return _pin_map_i2s_output(self.output.i2s_pins)
        return {}

    def _play_thread(self):
        try:
            if self.output.kind == "buzzer" and self.rtttl:
                self._play_rtttl()
            else:
                self._play_wav()
        finally:
            playback_turn.end()
            if not (self._stream and getattr(self._stream, "runs_async", False)):
                if self._buzzer:
                    try:
                        from machine import Pin
                        self._buzzer.deinit()
                        Pin(self.output.buzzer_pin, Pin.IN)  # reconfigure buzzer_pin as INPUT to disassociate it from PWM
                        self._buzzer = None
                    except Exception:
                        pass
                self._manager._session_finished(self)

    def _play_rtttl(self):
        from mpos.audio.stream_rtttl import DesktopRTTTLStream, RTTTLStream, WebRTTTLStream

        is_web = False
        if sys.platform != "esp32":
            try:
                __import__("_webio")
                is_web = True
            except ImportError:
                pass

        if sys.platform != "esp32" and not is_web:
            self._stream = DesktopRTTTLStream(
                rtttl_string=self.rtttl,
                stream_type=self.stream_type,
                volume=self.volume if self.volume is not None else self._manager._volume,
                on_complete=self.on_complete,
            )
            self._stream.set_repeat(self._repeat_count)
            self._stream.play()
            return

        from machine import PWM

        self._buzzer = PWM(self.output.buzzer_pin, duty_u16=0)

        on_complete = self.on_complete
        stream_class = RTTTLStream
        if is_web:
            stream_class = WebRTTTLStream

            def on_complete(message):
                try:
                    if self.on_complete:
                        self.on_complete(message)
                finally:
                    if self._buzzer:
                        try:
                            self._buzzer.deinit()
                            self._buzzer = None
                        except Exception:
                            pass
                    self._manager._session_finished(self)

        self._stream = stream_class(
            rtttl_string=self.rtttl,
            stream_type=self.stream_type,
            volume=self.volume if self.volume is not None else self._manager._volume,
            buzzer_instance=self._buzzer,
            on_complete=on_complete,
        )
        self._stream.set_repeat(self._repeat_count)
        self._stream.play()

    def _play_wav(self):
        if self.output.kind == "buzzer":
            self._play_buzzer_pcm()
            return

        if self.file_path.lower().endswith(".mp3"):
            from mpos.audio.stream_mp3 import MP3Stream

            stream_class = MP3Stream
        else:
            from mpos.audio.stream_wav import WAVStream

            stream_class = WAVStream

        on_complete = self.on_complete
        try:
            __import__("_webio")

            def on_complete(message):
                try:
                    if self.on_complete:
                        self.on_complete(message)
                finally:
                    self._manager._session_finished(self)
        except ImportError:
            pass

        self._stream = stream_class(
            file_path=self.file_path,
            stream_type=self.stream_type,
            volume=self.volume if self.volume is not None else self._manager._volume,
            i2s_pins=self.output.i2s_pins,
            on_complete=on_complete,
            requested_sample_rate=self.sample_rate,
            on_open=getattr(self.output, "on_open", None),
            on_close=getattr(self.output, "on_close", None),
            warm_ms=getattr(self.output, "warm_ms", 0),
            repeat_count=self._repeat_count,
        )
        self._stream.play()

    def _play_buzzer_pcm(self):
        """Play a WAV/MP3 file through a piezo buzzer instead of an I2S codec."""
        if self.file_path.lower().endswith(".mp3"):
            from mpos.audio.stream_buzzer import BuzzerMP3Stream

            stream_class = BuzzerMP3Stream
        else:
            from mpos.audio.stream_buzzer import BuzzerStream

            stream_class = BuzzerStream

        on_complete = self.on_complete
        self._stream = stream_class(
            file_path=self.file_path,
            stream_type=self.stream_type,
            volume=self.volume if self.volume is not None else self._manager._volume,
            buzzer_pin=self.output.buzzer_pin,
            buzzer_gain=getattr(self.output, "buzzer_gain", 800),
            buzzer_carrier=getattr(self.output, "buzzer_carrier", 0),
            buzzer_emphasis=getattr(self.output, "buzzer_emphasis", 0),
            buzzer_mod=getattr(self.output, "buzzer_mod", 0),
            on_complete=on_complete,
            repeat_count=self._repeat_count,
        )
        self._stream.play()


class Recorder:
    def __init__(
        self,
        manager,
        file_path,
        input_device=None,
        sample_rate=None,
        on_complete=None,
        duration_ms=None,
        adc_config=None,
    ):
        self._manager = manager
        self.file_path = file_path
        self.input_device = input_device
        self.sample_rate = sample_rate
        self.on_complete = on_complete
        self.duration_ms = duration_ms
        self.adc_config = adc_config or {}
        self._stream = None

    def start(self):
        self._manager._start_recorder(self)

    def stop(self):
        if self._stream:
            self._stream.stop()
        self._manager._session_finished(self)

    def pause(self):
        if self._stream and hasattr(self._stream, "pause"):
            self._stream.pause()

    def resume(self):
        if self._stream and hasattr(self._stream, "resume"):
            self._stream.resume()

    def is_active(self):
        return self.is_recording()

    def is_recording(self):
        return self._stream is not None and self._stream.is_recording()

    def get_duration_ms(self):
        if self._stream and hasattr(self._stream, "get_duration_ms"):
            return self._stream.get_duration_ms()
        if self._stream and hasattr(self._stream, "get_elapsed_ms"):
            return self._stream.get_elapsed_ms()
        return None

    def pin_usage(self):
        if not self.input_device:
            return {}
        if self.input_device.kind == "adc":
            return {self.input_device.adc_mic_pin: "adc"}
        if self.input_device.kind == "i2s":
            return _pin_map_i2s_input(self.input_device.i2s_pins)
        if self.input_device.kind == "pdm":
            return _pin_map_pdm_input(self.input_device.pdm_pins)
        return {}

    def _record_thread(self):
        try:
            if self.input_device.kind == "adc":
                self._record_adc()
            elif self.input_device.kind == "pdm":
                self._record_pdm()
            else:
                self._record_i2s()
        finally:
            self._manager._session_finished(self)

    def _record_i2s(self):
        from mpos.audio.stream_record_i2s import RecordStream

        self._stream = RecordStream(
            file_path=self.file_path,
            duration_ms=self.duration_ms,
            sample_rate=self.sample_rate,
            i2s_pins=self.input_device.i2s_pins,
            on_complete=self.on_complete,
            on_open=getattr(self.input_device, "on_open", None),
            on_close=getattr(self.input_device, "on_close", None),
        )
        self._stream.record()

    def _record_adc(self):
        from mpos.audio.stream_record_adc import ADCRecordStream

        self._stream = ADCRecordStream(
            file_path=self.file_path,
            duration_ms=self.duration_ms,
            sample_rate=self.sample_rate,
            adc_pin=self.input_device.adc_mic_pin,
            on_complete=self.on_complete,
            **self.adc_config,
        )
        self._stream.record()

    def _record_pdm(self):
        from mpos.audio.stream_record_pdm import PDMRecordStream

        self._stream = PDMRecordStream(
            file_path=self.file_path,
            duration_ms=self.duration_ms,
            sample_rate=self.sample_rate,
            pdm_pins=self.input_device.pdm_pins,
            on_complete=self.on_complete,
        )
        self._stream.record()


def _pin_map_i2s_output(i2s_pins):
    pins = {}
    if i2s_pins.get("sck") is not None:
        pins[i2s_pins["sck"]] = "sck"
    pins[i2s_pins["ws"]] = "ws"
    pins[i2s_pins["sd"]] = "sd"
    if i2s_pins.get("mck") is not None:
        pins[i2s_pins["mck"]] = "mck"
    return pins


def _pin_map_i2s_input(i2s_pins):
    pins = {}
    sck_pin = i2s_pins.get("sck_in", i2s_pins.get("sck"))
    if sck_pin is not None:
        pins[sck_pin] = "sck"
    pins[i2s_pins["ws"]] = "ws"
    pins[i2s_pins["sd_in"]] = "sd_in"
    return pins



def _pin_map_pdm_input(pdm_pins):
    pins = {}
    sck_pin = pdm_pins.get("sck_in", pdm_pins.get("sck"))
    if sck_pin is not None:
        pins[sck_pin] = "sck"
    pins[pdm_pins["sd_in"]] = "sd_in"
    return pins
