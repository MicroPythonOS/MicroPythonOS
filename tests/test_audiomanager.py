# Unit tests for AudioManager service
import unittest
import sys

# Import centralized mocks
from mpos.testing import (
    MockMachine,
    MockThread,
    inject_mocks,
)
from mpos.testing.mocks import MockSharedPreferences, create_mock_module

# Inject mocks before importing AudioManager
inject_mocks({
    "machine": MockMachine(),
    "_thread": MockThread,
    "mpos.shared_preferences": create_mock_module("mpos.shared_preferences", SharedPreferences=MockSharedPreferences),
})

# Now import the module to test
from mpos.audio.audiomanager import AudioManager
from mpos.audio import audiomanager as _audiomanager

# mpos/__init__.py imports AudioManager before the mocks above are installed,
# so audiomanager already holds a reference to the real _thread module.
_audiomanager._thread = MockThread


class TestAudioManager(unittest.TestCase):
    """Test cases for AudioManager service."""

    def setUp(self):
        """Initialize AudioManager before each test."""
        self.buzzer_pin = 46
        self.i2s_pins = {"sck": 2, "ws": 47, "sd": 16}

        # Reset singleton instance for each test
        AudioManager._instance = None
        MockSharedPreferences.reset_all()

        AudioManager()
        AudioManager.add(AudioManager.Output("speaker", "i2s", i2s_pins=self.i2s_pins))
        AudioManager.add(AudioManager.Output("buzzer", "buzzer", buzzer_pin=self.buzzer_pin))

        # Reset volume to default after creating instance
        AudioManager.set_volume(70)

    def tearDown(self):
        """Clean up after each test."""
        AudioManager.stop()

    def test_initialization(self):
        """Test that AudioManager initializes correctly."""
        am = AudioManager.get()
        self.assertEqual(len(am._outputs), 2)
        self.assertEqual(am._outputs[0].i2s_pins, self.i2s_pins)
        self.assertEqual(am._outputs[1].buzzer_pin, self.buzzer_pin)

    def test_get_outputs(self):
        """Test that get_outputs() returns configured outputs."""
        outputs = AudioManager.get_outputs()
        self.assertEqual(len(outputs), 2)
        self.assertEqual(outputs[0].kind, "i2s")
        self.assertEqual(outputs[1].kind, "buzzer")

    def test_default_output(self):
        """Test default output selection."""
        default_output = AudioManager.get_default_output()
        self.assertIsNotNone(default_output)
        self.assertEqual(default_output.kind, "i2s")

    def test_stream_types(self):
        """Test stream type constants and priority order."""
        self.assertEqual(AudioManager.STREAM_MUSIC, 0)
        self.assertEqual(AudioManager.STREAM_NOTIFICATION, 1)
        self.assertEqual(AudioManager.STREAM_ALARM, 2)

        # Higher number = higher priority
        self.assertTrue(AudioManager.STREAM_MUSIC < AudioManager.STREAM_NOTIFICATION)
        self.assertTrue(AudioManager.STREAM_NOTIFICATION < AudioManager.STREAM_ALARM)

    def test_volume_control(self):
        """Test volume get/set operations."""
        # Set volume
        AudioManager.set_volume(50)
        self.assertEqual(AudioManager.get_volume(), 50)

        # Test clamping to 0-100 range
        AudioManager.set_volume(150)
        self.assertEqual(AudioManager.get_volume(), 100)

        AudioManager.set_volume(-10)
        self.assertEqual(AudioManager.get_volume(), 0)

    def test_volume_persistence(self):
        original = _audiomanager.SharedPreferences
        try:
            _audiomanager.SharedPreferences = MockSharedPreferences
            AudioManager._instance = None
            AudioManager.set_default_volume(40)
            self.assertEqual(AudioManager.get_volume(), 40)
            AudioManager.set_volume(0)
            AudioManager.save_volume()
            AudioManager.set_volume(93)
            AudioManager._instance = None
            AudioManager.set_default_volume(40)
            self.assertEqual(AudioManager.get_volume(), 0)
            prefs = MockSharedPreferences("com.micropythonos.settings.audio")
            for stored, expected in (("-10", 0), ("123", 100), ("bad", 50)):
                editor = prefs.edit()
                editor.put_string("volume", stored)
                editor.commit()
                AudioManager._instance = None
                self.assertEqual(AudioManager.get_volume(), expected)
        finally:
            _audiomanager.SharedPreferences = original
            AudioManager._instance = None

    def test_no_hardware_rejects_playback(self):
        """Test that no hardware rejects all playback requests."""
        # Re-initialize with no hardware
        AudioManager._instance = None
        AudioManager()

        with self.assertRaises(ValueError):
            AudioManager.player(file_path="test.wav").start()

        with self.assertRaises(ValueError):
            AudioManager.player(rtttl="Test:d=4,o=5,b=120:c").start()

    def test_i2s_only_rejects_rtttl(self):
        """Test that I2S-only config rejects buzzer playback."""
        # Re-initialize with I2S only
        AudioManager._instance = None
        AudioManager()
        AudioManager.add(AudioManager.Output("speaker", "i2s", i2s_pins=self.i2s_pins))

        with self.assertRaises(ValueError):
            AudioManager.player(rtttl="Test:d=4,o=5,b=120:c").start()

    def test_buzzer_accepts_wav_via_pcm_driver(self):
        """A buzzer output now plays WAV/MP3 through the PCM driver."""
        AudioManager._instance = None
        AudioManager()
        AudioManager.add(AudioManager.Output("buzzer", "buzzer", buzzer_pin=self.buzzer_pin))

        player = AudioManager.player(file_path="test.wav")
        player.start()
        self.assertEqual(len(MockThread._started_threads), 1)

    def test_buzzer_rejects_playback_without_a_source(self):
        AudioManager._instance = None
        AudioManager()
        AudioManager.add(AudioManager.Output("buzzer", "buzzer", buzzer_pin=self.buzzer_pin))

        with self.assertRaises(ValueError):
            AudioManager.player().start()

    def test_is_playing_initially_false(self):
        """Test that is_playing() returns False initially."""
        # Reset to ensure clean state
        AudioManager._instance = None
        AudioManager()
        AudioManager.add(AudioManager.Output("speaker", "i2s", i2s_pins=self.i2s_pins))
        self.assertFalse(AudioManager.player(file_path="test.wav").is_playing())

    def test_stop_with_no_playback(self):
        """Test that stop() can be called when nothing is playing."""
        # Should not raise exception
        AudioManager.stop()

    def test_volume_default_value(self):
        """Test that default volume is reasonable."""
        # After init, volume should be at default (50)
        AudioManager._instance = None
        AudioManager()
        self.assertEqual(AudioManager.get_volume(), 50)


class TestAudioManagerRecording(unittest.TestCase):
    """Test cases for AudioManager recording functionality."""

    def setUp(self):
        """Initialize AudioManager with microphone before each test."""
        # I2S pins with microphone input
        self.i2s_pins_with_mic = {"sck": 2, "ws": 47, "sd_in": 15}
        self.pdm_pins_with_mic = {"sck_in": 44, "sd_in": 47}

        # Reset singleton instance for each test
        AudioManager._instance = None
        MockSharedPreferences.reset_all()

        AudioManager()
        AudioManager.add(AudioManager.Input("mic", "i2s", i2s_pins=self.i2s_pins_with_mic))

        # Reset volume to default after creating instance
        AudioManager.set_volume(70)

    def tearDown(self):
        """Clean up after each test."""
        AudioManager.stop()

    def test_get_inputs(self):
        """Test get_inputs() returns configured inputs."""
        inputs = AudioManager.get_inputs()
        self.assertEqual(len(inputs), 1)
        self.assertEqual(inputs[0].kind, "i2s")

    def test_add_pdm_input(self):
        AudioManager.add(AudioManager.Input("pdm_mic", "pdm", pdm_pins=self.pdm_pins_with_mic))
        inputs = AudioManager.get_inputs()
        self.assertEqual(len(inputs), 2)
        self.assertEqual(inputs[1].kind, "pdm")

    def test_default_input(self):
        """Test default input selection."""
        default_input = AudioManager.get_default_input()
        self.assertIsNotNone(default_input)
        self.assertEqual(default_input.kind, "i2s")

    def test_is_recording_initially_false(self):
        """Test that is_recording() returns False initially."""
        recorder = AudioManager.recorder(file_path="test.wav")
        self.assertFalse(recorder.is_recording())

    def test_record_wav_no_microphone(self):
        """Test that recorder() fails when no microphone is configured."""
        AudioManager._instance = None
        AudioManager()
        with self.assertRaises(ValueError):
            AudioManager.recorder(file_path="test.wav").start()

    def test_record_wav_no_i2s(self):
        AudioManager._instance = None
        AudioManager()
        AudioManager.add(AudioManager.Input("mic", "adc", adc_mic_pin=4))
        recorder = AudioManager.recorder(file_path="test.wav")
        self.assertFalse(recorder.is_recording())

    def test_stop_with_no_recording(self):
        """Test that stop() can be called when nothing is recording."""
        # Should not raise exception
        AudioManager.stop()


class TestAudioManagerPreferences(unittest.TestCase):
    """Test cases for AudioManager preference-based selection."""

    def setUp(self):
        self.i2s_pins = {"sck": 2, "ws": 47, "sd": 16}
        self.i2s_pins_with_mic = {"sck": 2, "ws": 47, "sd_in": 15}
        AudioManager._instance = None
        MockSharedPreferences.reset_all()

        AudioManager()
        AudioManager.add(AudioManager.Output("speaker", "i2s", i2s_pins=self.i2s_pins))
        AudioManager.add(AudioManager.Output("buzzer", "buzzer", buzzer_pin=46))
        AudioManager.add(AudioManager.Input("mic", "i2s", i2s_pins=self.i2s_pins_with_mic))
        AudioManager.add(AudioManager.Input("mic2", "adc", adc_mic_pin=4))
        self._prefs = MockSharedPreferences("com.micropythonos.settings.audio")
        AudioManager.get()._audio_prefs = self._prefs

    def tearDown(self):
        AudioManager.stop()

    def test_pref_selects_output(self):
        editor = self._prefs.edit()
        editor.put_string("output_device", "buzzer")
        editor.commit()
        default_output = AudioManager.get_default_output()
        self.assertIsNotNone(default_output)
        self.assertEqual(default_output.name, "buzzer")

    def test_pref_selects_input(self):
        editor = self._prefs.edit()
        editor.put_string("input_device", "mic2")
        editor.commit()
        default_input = AudioManager.get_default_input()
        self.assertIsNotNone(default_input)
        self.assertEqual(default_input.name, "mic2")

    def test_pref_missing_output_falls_back(self):
        editor = self._prefs.edit()
        editor.put_string("output_device", "missing")
        editor.commit()
        default_output = AudioManager.get_default_output()
        self.assertIsNotNone(default_output)
        self.assertEqual(default_output.name, "speaker")

    def test_pref_missing_input_falls_back(self):
        editor = self._prefs.edit()
        editor.put_string("input_device", "missing")
        editor.commit()
        default_input = AudioManager.get_default_input()
        self.assertIsNotNone(default_input)
        self.assertEqual(default_input.name, "mic")


class TestBuzzerTuning(unittest.TestCase):
    """The piezo-as-speaker tuning knobs exposed by the audio settings app."""

    def setUp(self):
        AudioManager._instance = None
        MockSharedPreferences.reset_all()
        AudioManager()
        self._prefs = MockSharedPreferences("com.micropythonos.settings.audio")
        AudioManager.get()._audio_prefs = self._prefs
        self.buzzer = AudioManager.add(AudioManager.Output("buzzer", "buzzer", buzzer_pin=46))

    def tearDown(self):
        AudioManager.stop()

    def test_default_gain_is_audible(self):
        self.assertEqual(self.buzzer.buzzer_gain, 800)

    def test_set_gain_applies_to_buzzer_outputs_and_persists(self):
        self.assertEqual(AudioManager.set_buzzer_gain(1600), 1600)
        self.assertEqual(self.buzzer.buzzer_gain, 1600)
        self.assertEqual(self._prefs.get_string("buzzer_gain"), "1600")
        self.assertEqual(AudioManager.get_buzzer_gain(), 1600)

    def test_gain_is_clamped(self):
        self.assertEqual(AudioManager.set_buzzer_gain(99999), 3200)
        self.assertEqual(self.buzzer.buzzer_gain, 3200)
        self.assertEqual(AudioManager.set_buzzer_gain(-5), 0)
        self.assertEqual(self.buzzer.buzzer_gain, 0)

    def test_invalid_gain_is_ignored(self):
        self.assertIsNone(AudioManager.set_buzzer_gain("loud"))
        self.assertEqual(self.buzzer.buzzer_gain, 800)

    def test_carrier_emphasis_and_mod_are_applied_and_persisted(self):
        self.assertEqual(AudioManager.set_buzzer_tuning("buzzer_carrier", 2), 2)
        self.assertEqual(AudioManager.set_buzzer_tuning("buzzer_emphasis", 55), 55)
        self.assertEqual(AudioManager.set_buzzer_tuning("buzzer_mod", 3000), 3000)
        self.assertEqual(self.buzzer.buzzer_carrier, 2)
        self.assertEqual(self.buzzer.buzzer_emphasis, 55)
        self.assertEqual(self.buzzer.buzzer_mod, 3000)
        self.assertEqual(self._prefs.get_string("buzzer_carrier"), "2")
        self.assertEqual(self._prefs.get_string("buzzer_emphasis"), "55")
        self.assertEqual(self._prefs.get_string("buzzer_mod"), "3000")
        self.assertEqual(AudioManager.get_buzzer_tuning("buzzer_mod"), 3000)

    def test_tuning_is_clamped_to_its_range(self):
        self.assertEqual(AudioManager.set_buzzer_tuning("buzzer_emphasis", 1000), 90)
        self.assertEqual(AudioManager.set_buzzer_tuning("buzzer_mod", -10), 0)
        self.assertEqual(AudioManager.set_buzzer_tuning("buzzer_carrier", 99999999), 8)

    def test_unknown_tuning_key_is_rejected(self):
        with self.assertRaises(ValueError):
            AudioManager.set_buzzer_tuning("buzzer_something", 1)
        with self.assertRaises(ValueError):
            AudioManager.get_buzzer_tuning("buzzer_something")

    def test_output_accepts_the_tuning_parameters(self):
        output = AudioManager.Output(
            "buzzer2", "buzzer", buzzer_pin=46,
            buzzer_gain=1600, buzzer_carrier=3, buzzer_emphasis=30, buzzer_mod=2500)
        self.assertEqual(output.buzzer_gain, 1600)
        self.assertEqual(output.buzzer_carrier, 3)
        self.assertEqual(output.buzzer_emphasis, 30)
        self.assertEqual(output.buzzer_mod, 2500)

    def test_stored_gain_is_applied_when_the_output_is_registered(self):
        AudioManager._instance = None
        AudioManager()
        prefs = MockSharedPreferences("com.micropythonos.settings.audio")
        AudioManager.get()._audio_prefs = prefs
        editor = prefs.edit()
        editor.put_string("buzzer_gain", "3200")
        editor.put_string("buzzer_emphasis", "75")
        editor.put_string("buzzer_mod", "2500")
        editor.put_string("buzzer_carrier", "4")
        editor.commit()
        output = AudioManager.add(AudioManager.Output("buzzer", "buzzer", buzzer_pin=46))
        self.assertEqual(output.buzzer_gain, 3200)
        self.assertEqual(output.buzzer_emphasis, 75)
        self.assertEqual(output.buzzer_mod, 2500)
        self.assertEqual(output.buzzer_carrier, 4)


class TestAudioManagerFindMethods(unittest.TestCase):
    def setUp(self):
        AudioManager._instance = None
        MockSharedPreferences.reset_all()
        AudioManager()
        AudioManager.add(AudioManager.Output("speaker", "i2s", i2s_pins={"sck": 2, "ws": 47, "sd": 16}))
        AudioManager.add(AudioManager.Output("buzzer", "buzzer", buzzer_pin=46))
        AudioManager.add(AudioManager.Input("mic", "i2s", i2s_pins={"sck": 2, "ws": 47, "sd_in": 15}))
        AudioManager.add(AudioManager.Input("linein", "adc", adc_mic_pin=4))

    def tearDown(self):
        AudioManager.stop()

    def test_find_output_by_name_success(self):
        output = AudioManager.find_output_by_name("buzzer")
        self.assertIsNotNone(output)
        self.assertEqual(output.name, "buzzer")
        self.assertEqual(output.kind, "buzzer")

    def test_find_output_by_name_not_found(self):
        self.assertIsNone(AudioManager.find_output_by_name("nonexistent"))

    def test_find_input_by_name_success(self):
        input = AudioManager.find_input_by_name("linein")
        self.assertIsNotNone(input)
        self.assertEqual(input.name, "linein")
        self.assertEqual(input.kind, "adc")

    def test_find_input_by_name_not_found(self):
        self.assertIsNone(AudioManager.find_input_by_name("nonexistent"))

    def test_find_output_by_kind_success(self):
        output = AudioManager.find_output_by_kind("buzzer")
        self.assertIsNotNone(output)
        self.assertEqual(output.name, "buzzer")

    def test_find_output_by_kind_not_found(self):
        self.assertIsNone(AudioManager.find_output_by_kind("pdmi2s"))

    def test_find_input_by_kind_success(self):
        input = AudioManager.find_input_by_kind("adc")
        self.assertIsNotNone(input)
        self.assertEqual(input.name, "linein")

    def test_find_input_by_kind_not_found(self):
        self.assertIsNone(AudioManager.find_input_by_kind("pdmi2s"))


class TestOutputWarmMs(unittest.TestCase):

    def test_default_is_zero(self):
        out = AudioManager.Output(name="spk", kind="i2s", i2s_pins={"ws": 1, "sd": 2})
        self.assertEqual(out.warm_ms, 0)

    def test_value_is_stored(self):
        out = AudioManager.Output(name="spk", kind="i2s", i2s_pins={"ws": 1, "sd": 2}, warm_ms=30000)
        self.assertEqual(out.warm_ms, 30000)
