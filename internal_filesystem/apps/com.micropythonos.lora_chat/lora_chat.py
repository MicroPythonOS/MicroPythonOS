try:
    simulation_mode = False
    from machine import Pin
except Exception as e:
    print(f"Activating simulation mode because could not import Pin, SPI from machine: {e}")
    simulation_mode = True

import lvgl as lv

from mpos import Activity, FontManager, MposKeyboard, TaskManager, LoRaManager

class LoRaChat(Activity):

    alltext = ""
    lora_device = None
    _radio_thread_running = False
    _running = False

    # Widgets:
    messages = None

    @staticmethod
    def _format_bytes_python_hex(message):
        parts = []
        for byte in message:
            if 32 <= byte <= 126 and byte not in (34, 92):
                parts.append(chr(byte))
            else:
                parts.append("\\x%02x" % byte)
        return "b\"" + "".join(parts) + "\""

    @staticmethod
    def _ellipsize_center(message, head=8, tail=20):
        if len(message) <= head + tail + 3:
            return message
        return message[:head] + "..." + message[-tail:]

    def onCreate(self):
        self._tx_queue = []
        self._radio_thread_running = False
        self._running = False
        main_content = lv.obj()
        main_content.set_flex_flow(lv.FLEX_FLOW.COLUMN)
        main_content.set_style_pad_gap(10, 0)

        self.input_textarea = lv.textarea(main_content)
        self.input_textarea.set_text_selection(True)
        self.input_textarea.set_placeholder_text("Message input...")
        self.input_textarea.set_one_line(True)
        self.input_textarea.set_style_text_font(lv.font_montserrat_16, lv.PART.MAIN)
        self.input_textarea.set_width(lv.pct(100))
        #self.input_textarea.add_event_cb(self.show_keyboard, lv.EVENT.CLICKED, None)

        self.keyboard = MposKeyboard(main_content)
        self.keyboard.set_textarea(self.input_textarea)
        #self.keyboard.add_event_cb(self.keyboard_cb, lv.EVENT.READY, None)
        self.keyboard.add_flag(lv.obj.FLAG.HIDDEN)

        self.send_button = lv.button(main_content)
        self.send_button.add_event_cb(self.send_callback, lv.EVENT.CLICKED, None)
        send_label = lv.label(self.send_button)
        send_label.set_text("Send It!")

        self.messages = lv.label(main_content)
        self.messages.set_text('Waiting for messages...\n\nNote: this is a quick and dirty LoRa\ndemo app. Don\'t expect too much!\n\nIf you have an issue with your computer,\nhave you tried turning it off and on again?')
        self.messages.set_long_mode(lv.label.LONG_MODE.WRAP)
        self.messages.set_style_text_font(FontManager.getFont(emoji=True), 0)

        self.setContentView(main_content)

    def onResume(self, screen):
        super().onResume(screen)
        print("LoRa Chat foregrounded, starting radio thread")
        if simulation_mode:
            print("Not starting LoRa because simulation mode")
            return
        self._running = True
        if not self._radio_thread_running:
            self._radio_thread_running = True
            import _thread
            _thread.stack_size(TaskManager.good_stack_size())
            _thread.start_new_thread(self.radio_thread, ())

    def onPause(self, screen):
        super().onPause(screen)
        print("LoRa Chat backgrounded, stopping radio thread")
        self._running = False

    def send_callback(self, event):
        message = self.input_textarea.get_text()
        if not message:
            print("Ignore empty input")
            return

        self.input_textarea.set_text("")
        self.alltext += "Sent: " + message + "\n"
        lv.async_call(lambda _: self.messages.set_text(self.alltext), None)

        if isinstance(message, (bytes, bytearray)):
            to_send = bytes(message)
        else:
            to_send = str(message).encode("utf8")
        print(f"Queued {to_send} (type={type(to_send)}, len={len(to_send)})")

        if simulation_mode:
            print("Not actually sending because simulation mode")
            return
        self._tx_queue.append(to_send)

    def _handle_packet(self, packet):
        try:
            raw = bytes(packet)
            print("RX len=%d rssi=%s snr=%s hex=%s" % (
                len(raw), getattr(packet, "rssi", None), getattr(packet, "snr", None), raw.hex()))
            try:
                decoded_msg = raw.decode("utf8")
            except UnicodeError:
                decoded_msg = self._format_bytes_python_hex(raw)
                decoded_msg = self._ellipsize_center(decoded_msg, head=10, tail=20)
            print("decoded_msg repr:", repr(decoded_msg))
            self.alltext += "Received: " + decoded_msg + "\n"
            lv.async_call(lambda _: self.messages.set_text(self.alltext), None)
        except Exception as e:
            print("packet handler got exception:", repr(e), "type:", type(e))

    def radio_thread(self):
        print("starting lora in 1 second")
        import time
        time.sleep(1)
        if not self._running:
            self._radio_thread_running = False
            return
        if simulation_mode:
            print("Not starting LoRa because simulation mode")
            return

        # fri3d_2026 doesn't have a reset pin, instead it has RF_SW
        from mpos import DeviceInfo
        if DeviceInfo.hardware_id == "fri3d_2026":
            rf_sw = Pin(46, Pin.OUT)
            rf_sw.value(1) ; print("RF_SW set to HIGH") # Logic high level means enable receiver mode

        self.lora_device = LoRaManager.radioChip
        if self.lora_device is None:
            print("No LoRa radio available")
            self._radio_thread_running = False
            return

        try:
            # Custom LoRa Chat settings to avoid overlap with Meshtastic and MeshCore:
            # syncWord 0x12 is for peer-to-peer
            # sf=10 for longer range but also longer transmission time
            # cr=8 is 4/8: maximal error correction, but slower
            self.lora_device.configure({
                "freq_khz": 869450,
                "bw": 62.5,
                "sf": 10,
                "coding_rate": 8,
                "syncword": 0x12,
                "preamble_len": 8,
                "output_power": 22,
            })
            self.lora_device.calibrate_image()
            self.lora_device.start_recv(continuous=True)
            print("lora started")
            last_poll = time.ticks_ms()
            while self._running:
                while self._tx_queue:
                    data = self._tx_queue.pop(0)
                    print(f"Sending {data}")
                    try:
                        self.lora_device.prepare_send(data)
                        self.lora_device.start_send()
                        start = time.ticks_ms()
                        limit = self.lora_device.get_time_on_air_us(len(data)) // 1000 + 2000
                        while time.ticks_diff(time.ticks_ms(), start) < limit:
                            result = self.lora_device.poll_send()
                            if result is not True:
                                print(f"send result {result}")
                                break
                            time.sleep_ms(10)
                        self.lora_device.start_recv(continuous=True)
                    except Exception as e:
                        print("send failed:", repr(e))
                if not self._running:
                    break
                now = time.ticks_ms()
                if self.lora_device.irq_triggered() or time.ticks_diff(now, last_poll) >= 500:
                    last_poll = now
                    packet = self.lora_device.poll_recv()
                    if packet is not None and packet is not True and packet is not False:
                        self._handle_packet(packet)
                time.sleep_ms(20)
        except Exception as e:
            print("LoRa radio thread stopped:", repr(e))
        finally:
            self._radio_thread_running = False
            if self.lora_device is not None and not self._running:
                try:
                    self.lora_device.sleep(warm_start=True)
                except Exception as e:
                    print("LoRa sleep failed:", repr(e))
