Future release (next version)
=====

Board Support:
- M5Stack CoreS3 SE: new board, detected automatically. Display, touch, speaker, microphones, battery level and charging, the BM8563 RTC, backlight levels and waking from deep sleep by touch. It has quad PSRAM, so it needs the new `esp32s3-quad` image.

Build:
- `esp32s3-quad`: new build target for ESP32-S3 boards with quad PSRAM. The `esp32s3` image is for octal PSRAM, which takes GPIO33-37.

Frameworks:
- AudioManager: `Output` has an optional `on_sample_rate` callback, for amplifiers that have to be told the sample rate.
- aiohttp: request writes are bounded by the request timeout, so a stalled TLS handshake or request body no longer hangs for minutes.

Platform:
- ESP32 display: synchronous `lcd_bus.tx_color()` no longer hangs forever. `trans_done` is volatile now, so the wait loop re-reads it, and the flag is cleared before a synchronous transfer so an earlier asynchronous transfer cannot make it return early.

0.26.0
======

Board Support:
- Fri3d 2026: the display reports its backlight level, so a USB display suspend/resume keeps the brightness instead of restoring -1.
- LilyGO T-Watch-2020 v1: basic board support with display, touch, AXP202 power and the PCF8563 RTC; detected automatically.
- Squixl: the fuel gauge empty alert fires at 5% and emits `PowerManager`'s `battery_low` event; the haptic feedback is now an event listener.
- Waveshare ESP32-P4 4.3-inch boards poll touch every 8 ms. The GT911 driver reuses its read buffers.
- Waveshare ESP32-S3-Touch-LCD-3.5: the camera switches off when an app closes it. Before, it kept running until the power was cut, which used current and could disturb board detection after a restart.
- Waveshare ESP32-S3-Touch-LCD-3.5: no more click before a sound. The audio codec's master clock keeps running, because the codec clicks when it starts again after a pause.
- Waveshare ESP32-S3-Touch-LCD-3.5: no longer starts up as a LilyGO T-Deck after a restart in which its camera holds GPIO18 low or keeps changing it. Board detection asks again before it believes that an I2C device answered, and the T-Deck's touch chip has to give its product id.
- Waveshare ESP32-S3-Touch-LCD-3.5: the power button in the drawer switches the board off, and PWR starts it again. Before, only RESET could wake it.
- Waveshare ESP32-S3-Touch-LCD-3.5: added the PCF85063 external RTC driver so the clock is restored at boot and updated on NTP sync.

Builtin Apps:
- About fits narrow displays and shows memory, storage and firmware slot usage.
- WiFi: "Scan QR" is next to the list of networks instead of on the page behind "Add network", which is now called "Add manually". A scanned network opens with its name and password filled in, and a QR code without a network says so.
- Settings groups light and dark mode and theme colours under Appearance and adds a Lightning Piggy palette.
- WiFi: names and passwords with `;`, `:`, `,`, `"` or a backslash are read correctly from a QR code. Before, a password was cut off at a semicolon.
- Settings groups startup, sensor and storage controls under Advanced.

Build:
- ESP32: `btree` is not built (`MICROPY_PY_BTREE=0`) on the classic ESP32 boards either, so the image fits their fixed 0x390000 app slot; the OS and its apps do not use it.
- ESP32: test-only `mpos.testing.mocks`/`unittest` and desktop-only `drivers.indev.sdl_keyboard`/`mpos.board.linux`/`mpos.coverage` are no longer frozen into the firmware, keeping the fixed app slots within budget; the test runner stages `unittest` and the mocks on the device for on-device runs.
- ESP32: the driver for the AXP2101 power chip only keeps what the OS needs, which makes the images about 28 KB smaller. `BatteryManager.pmu` therefore has fewer functions.
- `mpy_ld` accepts RISC-V `.srodata` sections, so the ESP32-P4 native modules of Doom and Duke Nukem 3D can link the Debian `riscv64-unknown-elf` toolchain's PC-relative `libgcc`; the Espressif toolchain's own `libgcc` is not position-independent for a native module.

Frameworks:
- Settings lets you choose the Back swipe distance. The default is 10% of the screen width.
- BLEManager: new framework for Bluetooth Low Energy — shared radio ownership (`acquire`/`release`), scanning with filters and combined advertisement/scan-response results, connectable advertising with automatic restart, a multi-service GATT server with self-healing registration and 32-bit UUID support, a GATT client with automatic discovery and cancelled-connect cleanup, and a desktop simulation mode (`BLEManager.Simulation`).
- DisplayManager: new framework in `mpos` owning display brightness and backlight capability (`get_brightness()`, `set_brightness()`, `has_brightness_control()`, `has_brightness_levels()`, `reload_settings()`). It drives the saved brightness, detects on/off and level backlights, and is shared by the Settings Display Brightness row and the drawer slider. Its backlight probe waits for the level to settle, so boards whose PWM updates asynchronously still report level control on every boot.
- PowerManager: new framework in `mpos` owning display power state (`wake()`, `dim()`, `sleep_now()`, `reload_settings()`, `acquire_wake_lock()`/`release_wake_lock()`, `power_off()`). The screen dims after 30 seconds and turns off after 1 minute of inactivity, both configurable in Settings; the first touch or key wakes it without activating the control underneath, and an activity can keep the screen on with `keep_screen_on = True` (the camera does). Settings also gain Screen Dim and Screen Off rows.
- Notifications show the sending app’s icon when available and a bell otherwise.
- PowerManager: PMU events (`power_key_short`, `power_key_long`, `charger_inserted`, `charger_removed`, `battery_low`) are delivered through `add_event_listener()`/`remove_event_listener()`. A low-battery notification appears at 5% and clears when the battery recovers. The T-Watch S3 Plus PWR key now toggles the screen through `PowerManager`, and its AXP2101 warn threshold is set to 5%.
- BatteryManager: `is_charging()` and `is_usb_present()` report charging and external-power state, returning `None` when the board has no hardware for it. AXP2101 boards (T-Watch S3 Plus, Waveshare ESP32-S3-Touch-LCD-3.5) expose `isCharging()`/`isVbusIn()`; the unPhone exposes its power-management chip's USB status.
- Going Home from the drawer reveals the launcher without briefly showing the previous app.
- PowerManager: a board can declare `can_pmu_off` and `can_wake_after_pmu_off`; when both are true and its `power_off()` hook succeeds, the PMU shutdown replaces the deep-sleep fallback. The unPhone's power-off hook now uses its power switch/shipping-mode path.
- PowerManager: `screen_off` and `screen_on` events plus `Activity.onScreenOff()`/`onScreenOn()` callbacks. `NativeDisplay.flush()` skips rendering work while the screen is off, and the notification-bar timers pause until the screen wakes.
- PowerManager: `suspend(duration_ms)` and `deep_sleep(until)` own the deep-sleep path and let the board arm its wake sources through a `prepare_suspend()` hook. The T-Watch S3 Plus arms its PMU interrupt pin for PWR wake, and the Waveshare 1.54 and unPhone arm their power-switch wake pins.
- PowerManager: configurable wake sources (`register_wake_source()`, `get_available_wake_sources()`, `get_enabled_wake_sources()`, `is_wake_source_enabled()`), IMU wrist-raise wake while the screen is off, and wake-cause reporting (`woke_from_deep_sleep()`, `get_wake_cause()`, `is_time_valid()`). Settings shows a multi-select **Wake Sources** row (`ui: "checkboxes"`) whenever the board declares wake sources; the always-available **Power reset** is shown checked and disabled, and touch still wakes the screen when neither Touch nor Power button is enabled.
- PowerManager: deep-sleep wake fast path. When waking from deep sleep with an App configured under **Settings → Auto Start App**, the OS skips the boot splash and launcher and starts that app directly; if the app is missing or fails to start, it falls back to the normal boot sequence.
- InputActivity / SettingsActivity: new `"checkboxes"` UI type for multi-select settings, stored as a comma-separated string of option values.
- Navigation: the Home button frees the images of the screens it closes. Before, every press kept the launcher's previous icons in LVGL's image cache, about 180 KB with 15 apps installed, until the cache was full (3.6 MB).
- Time: when setting the clock over NTP fails as Wi-Fi connects, it is tried again until it works. Before, the clock stayed at 2000-01-01, and apps that wait for the time, such as Nostr wallets, kept waiting.
- Wi-Fi: the network monitor starts at boot and retries an offline connection once after about 24 seconds, then at the normal interval, so a device recovers without an app having to open the manager.
- WebSocketApp (`uaiowebsocket`): `close()` always ends the connection. Before, a server that accepted it but never answered kept it open, so a few of those used up an ESP32's connections until a restart. A connection attempt that fails is closed right away too.
- The power button in the drawer runs the board's `power_off()` before deep sleep. It was skipped, so the PWR button of the Waveshare ESP32-S3-Touch-LCD-1.54 could not wake it.
- LoRa: Fri3d 2026 and LilyGO T-Deck use the upstream micropython-lib SX1262 driver through a hardware-chip-select SPI adapter that sends each command as one transfer, replacing the forked driver.
- TimeZone: `get_abbreviation()` returns the abbreviation in effect, such as `MST` or `MDT`.
- `mpos.platform`: an ESP32-P4 of chip revision v3.x uses `esp32p4-rev3` as its platform key for native app files, the same split as the firmware images; v0.x/v1.x keep `esp32p4`. A `rv32imc` native module serves both chip revisions.
- CameraActivity: a scanned QR code with non-ASCII text, such as an accented letter, is returned as text instead of hexadecimal numbers.

Platform:
- Serial console: pasted code that has `await` only in a nested `async def`, a comment or a string keeps its definitions. Before, they were lost, so `MPOSController.ota_install()` waited 600 s without sending the update request.
- Desktop: polling 5 or more sockets together with an object that has no file descriptor, such as a TLS connection, no longer crashes the process. When MicroPython's `select.poll()` enlarged its list of file descriptors, such an object got an invalid pointer. ESP32 boards don't have this code.
- ESP32-P4: the MicroPython task stack is 48 KiB instead of 24 KiB, so the native-module ports of Doom and Duke Nukem 3D have the engine's stack space (Duke's CON compiler overflowed 24 KiB).

Testing:
- `scripts/mpos_screen_camera.py` can verify several boards from one webcam frame: `--region x,y,w,h` limits alignment to one panel, and `rig-verify --rig rig.json` scores every named screen from a single capture (waking each display first so the dim/off timer does not fail the check).
- `scripts/mpos_screen_camera.py` reads the framebuffer reference through the REPL in small base64 chunks instead of `mpremote fs cp`, so boards whose UART REPL shares stdin with the OS's async REPL (Waveshare ESP32-P4 4.3) work too, while large prints over USB-CDC no longer cut off the reference. It holds a wake lock while reading and capturing, so the screen timeout does not turn the display off during an OTA validation.
- `test_webserver.py`, `test_multi_connect.py` and `test_multi_websocket_with_bad_ones.py` wait until their thread has left the asyncio event loop. Before, the thread could still be in it when the OS resumed the same loop, and the desktop binary crashed (SIGSEGV) after the test had passed; the web server test did so in about half of the runs on macOS.

0.25.0
======

Board Support:
- Fri3d 2026: the LoRa radio's chip select is driven by the SPI hardware and its bus runs at 8 MHz (one-shot transfers misread at 16 MHz), so a display refresh can no longer be shifted into the radio between the bytes of a command.
- LilyGO T-Deck / T-Deck Plus: new board, detected automatically. Display (320x240 landscape, 80 MHz SPI), GT911 touch, the I2C keyboard and the trackball (roll moves the focus, click is Enter, a long click goes back), speaker, ES7210 microphone, TF card, battery level, SX1262 LoRa and the Plus's GPS (38400 baud).
- LilyGO T-Deck: the original T-Deck, which has no GPS, runs the same firmware; the board file sets up the GPS only when a module drives its UART line.
- LilyGO T-Deck: the two display buffers are 28 800 bytes each instead of 38 400, which leaves 19 KB more internal RAM for app threads; a MeshCore app could not start its radio thread ("can't create thread").
- Waveshare ESP32-P4-WIFI6-Touch-LCD-4.3: the MIPI-CSI camera connector works with an OV5647 module — a live preview and pictures, which the P4's hardware encoder saves as JPEG (480x480: about 30 KB in 0.2 s, where the raw frame is 461 KB).

Builtin Apps:
- OSUpdate: an ESP32-P4 of chip revision v3.x is offered the `esp32p4-rev3` image instead of the `esp32p4` one, which that chip cannot start.

Build:
- ESP32-P4: the new `csicam` module and Espressif's esp_video 2.6.0 are built in (+169 KB, 452 KB of headroom left), and `machine.I2C` uses ESP-IDF's `i2c_master` driver (`MICROPY_HW_ESP_NEW_I2C_DRIVER`), because the camera sensor is controlled over the bus that touch and the audio codec use.
- ESP32 targets are built with ESP-IDF v5.5.5 instead of v5.5.1, which ESP32-P4 chips of revision v3.x need. A MicroPython patch keeps Bluetooth working with it.
- `esp32p4-rev3` target: an image for ESP32-P4 chip revision v3.x, which cannot run the `esp32p4` image. CI builds it as `MicroPythonOS_esp32p4-rev3_<version>.bin` and `.ota`.
- Releases: the `esp32p4-rev3` image is published to the update server and the web installer, and a release without its files is stopped.
- ESP32-S3: `btree` is not built (`MICROPY_PY_BTREE=0`), because the OS and its apps do not use it and the image has to fit the Fri3d badge's fixed 3.5 MiB app slot.

Frameworks:
- AudioManager: WAV and MP3 clips play when a network app leaves little internal RAM. The I2S buffer fits the clip (8 KB instead of 32 KB for 16 kHz mono) and gets smaller if it still does not fit; before, the clip was silent (`ENOMEM`).
- AudioManager: a WAV or MP3 clip plays without gaps while the screen is busy, such as Lightning Piggy's payment sound with its confetti. The player gets its turn before every redraw, and the MP3 decoder no longer waits for one after every frame.
- CameraActivity: a picture is saved a chunk at a time with a progress percentage instead of blocking the UI until it is written, and a failed write no longer leaves a partial file.
- CameraActivity: the screen stays responsive at any preview size — a camera's `capture()` may return `None` when it has no newer frame, and the capture timer slows down when a capture plus redraw takes long, so taps still get through.
- CameraManager: a `Camera` can give a `default_resolution` for the preview and an `encode_jpeg` function; with one, a picture is saved as `.jpg` instead of `.raw`.
- CameraSettingsActivity: Erase, Cancel and Save are in a bar below the tabs, so they are on screen on every tab without scrolling.
- DownloadManager: when a resumed transfer gets the whole file back (HTTP 200 from a server without `Range` support, such as BadgeHub), the download restarts from byte 0 instead of failing, so one dropped connection no longer aborts an AppStore install. An `osupdate` resume still fails, because replaying an OTA image from the start would corrupt it.
- DownloadManager: an HTTPS request no longer checks the server's certificate, which takes about a second on an ESP32-S3. No CA certificates are loaded, so the result was always ignored.
- LoRaManager: a board can set the radio's TCXO voltage (`tcxoVoltage`, 3.0 V unless the board says otherwise); LoRa Chat uses it, so its radio tunes on the T-Deck (1.8 V).
- MposKeyboard: typing and backspace work at the cursor, so a tap in the middle of a text edits it there instead of at the end, and the cursor stays visible while the keyboard is open.
- `NativeActivity`: a native game's failures (starting the engine, a frame, the audio sink, a repaint) are logged at error level instead of printed, so they reach both the RAM log and the UART.
- SX1262 LoRa driver: with `cs_pin=None` (the SPI.Device created with `cs=<pin>`) each command goes out as one SPI transfer, so a display flush on a shared bus can no longer land between its bytes; commands from two threads now wait for each other. The T-Deck uses this: its radio answered status 0x00 and transmits failed (`ERR_SPI_CMD_FAILED`) while the screen was redrawing. Boards that pass a CS pin keep driving it from the driver.
- Navigation: going back from an app keeps the app's screen visible while the previous screen slides in, instead of half a second of blank background.

Platform:
- ESP32: `bluetooth.BLE().active(True)` raises `OSError` instead of resetting the board when ESP-IDF cannot start NimBLE: `ENOMEM` when the Bluetooth controller cannot get its internal RAM, `EIO` for other failures, such as host buffers that do not fit (seen on the Waveshare ESP32-S3-Touch-LCD-2 with Lightning Piggy running). Backport of MicroPython b3d88cf210, widened to ESP-IDF's positive error codes such as `ESP_ERR_NO_MEM`.
- ESP32: a `bluetooth.BLE().active(True)` that times out (`ETIMEDOUT`, for example when the NimBLE host task cannot get its stack) shuts NimBLE down and gives back its memory. Before, the controller and every NimBLE buffer stayed allocated (about 32 KB of internal RAM) and each later start failed with `EIO` until a reset. On the ESP32-P4, when the co-processor's Bluetooth controller is off, the next `active(True)` reset the board. A host task that is still busy stops in the background; until it has, `active(True)` raises `EBUSY`.
- ESP32-S3: the NimBLE host's buffers (message pools, HCI transport, GATT tables) are allocated in PSRAM, so a Bluetooth session needs about 39 KB of internal RAM instead of about 60 KB.
- ESP32-P4: a board that goes back to a pre-5.5.5 image (an older release, or a bootloader rollback) fails every TLS handshake until it is power-cycled: ESP-IDF 5.5.5 powers the ECC block down, and a software reset keeps that state.
- ESP32: the screen, touch and network keep going while a sound plays. A blocking `machine.I2S` write held up all other Python threads until its audio had played, up to half a second at a time.
- ESP32-P4: Bluetooth starts when the ESP32-C6 co-processor runs esp_hosted 2.5.2 or newer. That firmware keeps the C6's Bluetooth controller off until the host turns it on, which MicroPython never did, so `bluetooth.BLE().active(True)` timed out with `OSError(ETIMEDOUT)`. A patch now turns the controller on when Bluetooth starts and off again in `active(False)`. Older C6 firmware, which starts the controller by itself, is left alone; it does not answer the version check, so there every `active(True)` waits up to 1 s for it. Only an answered version is kept, so a C6 that is busy when Bluetooth starts is asked again next time.
- ESP32-P4: Wi-Fi traffic that uses up the internal RAM makes transfers slower instead of resetting the board or stopping Wi-Fi until a restart. esp_hosted went on without the buffer or semaphore it did not get; a patch handles that.
- ESP32-P4: Wi-Fi keeps working after a reply from the ESP32-C6 arrives late, for example when Bluetooth starts during a Wi-Fi scan. esp_hosted gave every later request the reply of the request before it, so scans failed and the Wi-Fi status was wrong until a restart. A patch drops such late replies.
- ESP32: other threads keep running during a TLS handshake, so playing audio no longer drops out when an HTTPS connection starts.
- ESP32-P4: the firmware runs from PSRAM (`CONFIG_SPIRAM_XIP_FROM_PSRAM`), so the MIPI-DSI display no longer blinks while the flash is written. This uses about 3.5 MiB of the 32 MiB PSRAM.
- LVGL: an allocation the heap cannot satisfy now gives LVGL NULL, as any C allocator does, instead of raising MemoryError from inside LVGL's C code. An image too large to decode is skipped; before, the display stopped redrawing for good and the next widget change hung.
- LVGL: `lv.image.cache_drop(src)` drops a decoded image and its cached header from LVGL's image cache, so an app can free that memory right away; `None` drops every image. `lv.image.header_cache_drop(src)` drops only the header.

Testing:
- `scripts/native_loader/`: the MaTouch matrix runs end-to-end unattended — a push stops the OS tasks for the copy, and REPL commands are sent in small chunks with a retry, so the board's shared UART REPL no longer drops them.

0.24.0
======

Board Support:
- MaTouch ESP32-S3 SPI 2.8": the BOOT button is a keypad input (still the back key) and declares itself as the board's button, so Doom and Duke 3D can use it to fire. The camera's touch repair no longer grabs whichever input device happens to be first when it re-creates the GT911.

Builtin Apps:
- AppStore: the uPyStore source is removed, because uPyStore will be a separate app of its own.
- uPyStore (`com.freakstudio.upystore`) is preloaded from BadgeHub as its own app, so a fresh image has both the built-in AppStore and the FreakStudio storefront.

Build:
- 16 MB ESP32-S3 badge images: the reserved `retro-core` and `duke3d-go` app slots are removed now that native engines live as littlefs2e extents in the app directory, so the filesystem grows from 7 MB to 9 MB (`0x710000` to the end of flash).
- Preloaded sample data: the Fri3d badge theme (`fri3d_badge_of_honor.wav`), `farts.wav` and a kitten image join the existing samples and video.
- Web bundle: the sitebar shows the build's real OS version and news link, stamped from `build_info.py` at build time instead of a hardcoded release.

Frameworks:
- AppManager: App Store installs stream into a staging folder and are renamed into `apps/` only after the whole package validated, so a failed or interrupted update keeps the installed version. The package is never written to flash, so an install needs room for one copy of the app instead of the `.mpk` plus the extracted result; a reset mid-install is finished or cleaned up at boot.
- `logging`: the log is kept in a RAM ring buffer and read with `mpos.logcat()` (or the controller's `logcat` action); only errors still go to the UART. A badge without a cable therefore keeps its recent history, and routine boot warnings no longer interleave with a host's raw-REPL session on a board whose UART REPL is shared with the asyncio REPL.
- `InputManager`: `register_indev(..., button_keys=...)` lets a board declare the keys its buttons can send, and `button_keys()` reports them, so a game can pick a control from what the hardware has instead of assuming a badge layout.
- `KeyHolds` (native games): each input source is released on its own, so a touch band and a physical button can hold the same action at once; lifting a thumb no longer cancels a trigger that is still down.
- `mpos_core`: ABI 12 appends direct file callbacks (`write_file`, `remove_file`, `rename_file`, `make_dir`) that a core running on the MicroPython task can use to write files of its own; `start()` accepts them as four optional trailing arguments.
- `mpos_core`: ABI 13 adds the touch-menu API (`menu_active`, `menu_item`, `menu_tap`, `menu_scroll`), so a host can tap a menu row and drag a list by finger travel. A core built before ABI 13 keeps running with gameplay touch only.

Platform:
- ESP32-S3/P4: native modules can execute from PSRAM through page-list MMU mappings, with internal-exec fallback. Original ESP32 and no-PSRAM builds keep the internal-only path.
- Xtensa natmod linker: section-symbol GOT entries are keyed per object and `R_XTENSA_32` addends are honoured, fixing silent corruption in multi-object modules.

Testing:
- `scripts/native_loader/`: permanent QEMU and MaTouch coverage for the PSRAM loader and the old-vs-new Xtensa linker behavior.
- `scripts/mpos_controller.py push`: `--stop-tasks` and `--stream` let a board whose UART REPL shares stdin with the OS's asyncio REPL receive a multi-megabyte file, in parts, with a device-side CRC check.

0.23.1
======

Board Support:
- Waveshare ESP32-S3-Touch-LCD-3.5: the ST7796 init sequence enables display inversion (INVON), so the panel renders positive colours instead of everything in negative.

Builtin Apps:
- OSUpdate: opening the app checks the server again, instead of showing the result of the last background check (made after boot and then once a day)

Frameworks:
- ConnectivityManager: `is_online()` reads the driver's live link state instead of the last 8-second timer sample, so an AppStore install or an OS update download started right after boot, or after a brief WiFi drop, is no longer refused as "offline" while the status bar shows a connected network.

Testing:
- `validate_ota_release.py`: flashes at an explicit 460800 baud and allows 15 minutes, so a 16 MB factory image no longer dies at the old 300 s timeout before the upgrade is even tried
- `mpos_controller`: paste-mode payloads are written in 64-byte chunks, so a device that is also rendering (the MaTouch) no longer drops bytes and turns a multi-line exec into a SyntaxError at the end marker

0.23.0
======

Board Support:
- Fri3d 2024: the face buttons, START/MENU and both joystick axes are independent inputs, so the keypad reports every key that is down instead of the first one it finds — holding B to fire no longer makes the stick dead, and a native game gets the whole set through `InputManager.held_keys()`.
- MaTouch: the panel takes 80 MHz after all (the 40 MHz figure was conservative): a 200x320 frame's transfer drops from 29.2 to 24.7 ms, which is 19 -> 21 fps in game.

Build:
- App bundles: `MANIFEST.JSON` sits right after the top-level entry (the installer streams and needs the native map before the files it names), and stale `__pycache__` stays out of the `.mpk`.
- ESP32 builds: the MicroPython task stack is 24 KiB, as a patch, because 16 KiB left 32 bytes once an LVGL pass ran from a native activity's frame loop; an engine that needs more now gets a task of its own instead.
- Frozen bytecode: `.py` files are compiled at -O3, which drops docstrings, `__debug__` blocks and asserts — the classic esp32 image fits its 3.5 MB slot again (3,741,392 -> 3,663,168 B, 72 KB of headroom, was 5.8 KB over) and the S3 and P4 builds get the same saving.
- Preload: a native core is packed as a littlefs2e extent with the fork's mklittlefs, so a preinstalled engine no longer defragments on its first launch; release images carry no timestamps (so a build is reproducible) and CI needs no Python venv to pack.

Builtin Apps:
- AppStore: Store Source adds uPyStore next to BadgeHub, which stays the default; a uPyStore install is staged and verified (size and SHA256, a matching top-level app directory, safe archive paths, Python syntax and one intent filter with both main and launcher) before it replaces anything, and the same preference drives the background update service.
- AppStore: an install that has to defragment says so — "Defragmenting storage... 60%" while room is made, with the UI running between defrag steps, instead of the bar sitting on the download's last percentage for 18 s.
- OSUpdate: an update check tries the remaining mirror when the first one is unreachable.
- OSUpdate: Retry is available while waiting for WiFi, after a pause and after any failure, and resumes a partial download from the offset already written and asks WiFi to rejoin; a download shows as in progress instead of leaving the "update available" text up, a failed check while the link is up is reported as a server problem, and a download that keeps failing gives up after three resumes instead of retrying forever.

Frameworks:
- Activity: `system_gestures_enabled = False` takes the OS edge-swipe strips out of the hit test for the foreground activity, where a drag that began near the edge opened the drawer instead of turning, and `onBackPressed()` lets an app consume back so a stray ESC no longer closes a game mid-level.
- AppManager: a `native` map in `MANIFEST.JSON` selects the files per platform, so one package serves badges and desktops — a `.xip` installs straight into a littlefs2e extent and `module_<arch>.mpy` is extracted normally, and an archive that ends inside a `.xip` fails the install instead of keeping a partial extent.
- AppManager: starting the app that is already in front now does nothing, instead of starting a second copy of an activity that stops and re-maps the engine under the running one (the double tap on an icon, or Doom started from the shell while it was playing).
- AudioManager: `open_pcm(rate)` hands an app a `write(buf)` sink for audio it synthesises, resolved from the output chosen in Settings -> Audio, so no app deals with I2S pins, MCLK or device kinds, and a board whose chosen output cannot be opened still gets the buzzer sink.
- ConnectivityManager: `is_wifi_connected()` reports the driver's live link state (it was never updated after init) and `request_reconnect()` rejoins a saved network on demand, which is what the update Retry path asks for.
- cryptography: AES encryption no longer prints the plaintext to the console — NIP-04 direct messages and Nostr Wallet Connect request bodies were written there in hex.
- Desktop keyboard: presses and releases are queued and the navigation hook fires on the press edge, so one arrow press moves the focus once, a key pressed while another is held still gets its own press, and Home opens the drawer like the badge's MENU button.
- Doom and Duke Nukem 3D: the two engines that prove the native path — Doom plays from a 350 KB core at 18-19 fps on a MaTouch, and Duke Nukem 3D, the larger port, runs at 20-22 fps on its own task with its own mixer and an OPL3 player for its five MIDI songs.
- DownloadManager: a response body that ends before the size it promised (Content-Length, Content-Range total, or the caller's total size) is a dropped connection, not a finished download: it reconnects with a Range request instead of returning success, so a truncated OS update is re-fetched rather than written to the partition and rejected later. Measured on a MaTouch: the old code returned ok=True for a response promising 100,000 bytes and delivering 50,000.
- hosted_audio: one PCM sink for every host — WebAudio in the browser and ALSA on the desktop, whose binary now links dynamically — and a native activity opens it on resume, pulls the samples its frame's elapsed time needs and closes it on pause.
- Input: a key released after the screen changed is swallowed instead of clicking the new screen's focused widget, so quitting a game from its own menu no longer starts whichever app the launcher had focused.
- InputActivity: a text setting's `scan_check(text)` runs after a QR code is scanned into the field and shows a warning when the data has the wrong format (the scan is still filled in and Save is not blocked), and the warning no longer pushes the keyboard up under the finger when it clears.
- littlefs2e: contiguous extent files are an immutable 64 KiB-aligned run of raw blocks that is mapped from flash, so an engine runs straight from the filesystem (XIP) with no copy and no partition; `mpos.extent` creates and verifies them, and a committed or aborted extent drops the allocator's lookahead so the next file no longer overwrites its blocks. Images stay on the stock littlefs 2.1 disk version, but stock littlefs sees an extent's blocks as free space, so stock tools must be read-only on them.
- littlefs2e: the defragmenter is one C step machine that moves files and directory metadata, compacting a metadata pair into a fresh block and repointing its parent, so a 48-block window on a fragmented 7 MB filesystem takes 18 s instead of 43 s; it is driven a step at a time, which is what lets an install show how far it has got instead of freezing.
- littlefs2e: the mount caches a whole block instead of a quarter, which halves metadata scans (48-block window: 18 -> 11 s) at 6 KiB more RAM at mount and about 3 KiB per open file.
- micropython-nostr: NIP-44 is about 100 times faster on MicroPython with a Viper ChaCha20 core — an 11 KB payload takes 33 ms on an ESP32-S3 instead of 3.6 s — so a wallet or chat message no longer stalls the UI for seconds.
- mpos_core: an engine can live in its own flash partition and run from there through the cache, with no IRAM and no Python heap, so it no longer has to fit the ~7 KB of executable RAM a booted S3 has free — which is what kept a Doom-class engine out before.
- mpos_core: a core can run on a FreeRTOS task of its own (ABI 9), with C-only services for its input, its asset, its log and its clock, so the 48 KiB stack moves off the MicroPython task and the OS goes back to 24 KiB: Duke went from 17.4 fps with 340 bytes of stack left to 20-22 fps with 11 KiB spare.
- mpos_core: a worker core asks the host for files (ABI 10), so an engine's config and savegames reach the app's prefs directory through a request answered from the frame loop, one at a time, with the core's own buffer passed by reference — a copy of a 100 KB block cost about 1 MB of PSRAM per save.
- mpos_core: a worker core reports its start-up progress (ABI 11): a phase and a permille, copied from the core's task and forwarded by the host's task while it waits, so a 22 s Duke launch reads "Textures 6%" through "Textures 40%" instead of showing a still picture.
- multitouch: the GT911 and FT6x36 read every point they report and keep its slot id, a second finger stays gesture-only so a pinch cannot click the widget under it, and `MultiTouchGesture` adds pinch scale, rotation, centre and pan, pairing the points by position because the FT6x36 reorders its two records arbitrarily.
- NativeActivity: one base class for native games (screen and event handlers, surface lifecycle, pacing and fps, hint and message labels rotated with the picture, `to_game()` for touch coordinates, one quit path); a black non-scrolling screen, `screen_transition_ms = 0` and `show_progress()` mean a launch step is visible instead of a frozen or sliding picture.
- NativeActivity: `surface_for_display()` is one surface rule for every engine — the landscape frame as it is when the display holds it, a quarter turn only for a narrower display, the middle of the frame otherwise — and a narrower panel crops the outer columns instead of resampling, so a 296x240 panel shows 296x200 of the engine's own pixels and a 240x240 one keeps 240x200 rather than a quarter scale.
- NativeActivity: `touch_fingers` and `key_state` give a game two thumbs through `TouchMonitor`/`ThumbZones` and the physically held keys through `InputManager.held_keys()`, so firing while running works and a held direction no longer stops for 230 ms waiting for the first key repeat; a one-point panel forwards its pointer as finger 0, so an app implements one hook either way.
- NativeDisplay: presents only the changed bands of an RGB565 surface and leaves LVGL the only writer of the panel, with the next band's blit overlapping the current band's transfer (Breakout: 7.6 -> 56 fps); `flush()` defers to LVGL's refresh timer when the stack is nearly full, because a pass on top of an engine's C frames needs another 5-7 KB of a 16 KB task stack.

Testing:
- native rendering: `NativeDisplay` band geometry, invalidation and the flush contract, and Breakout's dirty-band loop with per-band row offsets (a band-offset bug passes a naive "some pixels changed" check).
- screen camera: `cell_ncc_min` skips single-colour cells, so a mostly blank screen (the About app the OTA gate checks) no longer fails webcam verification on the correlation of camera noise.
- test runner: desktop tests run headless by default (SDL's dummy video driver), so a suite run no longer takes the keyboard focus; `--show-window` or `MPOS_TEST_SHOW_WINDOW=1` brings the window back, and a full-suite comparison gave identical results with and without it.
- test runner: a device run stages `lib/unittest` first, because release firmware freezes bytecode at -O3 and a stripped `assert` passes every test vacuously, and installs its asyncio wrappers once instead of per test (stacking them per file hit the recursion limit).
- test runner: the MaTouch's 115200 UART works — the UI task handler is frozen for the run and the runner snippet is staged like the test body, leaving a one-line exec to paste.

0.22.0
======

Boards:
- Add D-Shell ESP32-S3 N16R8 support: ST7789V display, GT911 touch, keys, WS2812 LEDs, QMI8658 IMU, MAX98357A audio and buzzer, with automatic board detection.

Frameworks:
- AudioManager: WAV and MP3 streams support pause/resume and seeking — sample-accurate for WAV (ADPCM rounds to a block), frame-accurate for MP3 including VBR — and the native mixer keeps its progress across a seek.
- Chooser: picking a handler closes the chooser before launching the target, so the target is not popped by the chooser's own `finish()`.
- aiorepl: the console no longer freezes every asyncio task when a host program opens the USB-CDC port and writes bytes that are not a REPL session (device-detection probes send CBOR such as `0xA6` + `get_version_info` and then hold the port, previously stalling the loop for ~28 s per probe). Such bytes are discarded instead of echoing and blocking a text-mode read (#297).
- FileExplorerActivity: in pick mode, tapping a folder now enters it instead of selecting it, so a picker can reach nested folders; long-pressing an entry selects it (a folder as a whole), and the release that follows a long press no longer navigates. Confirming without a selection still returns the current folder.
- fonts: the two most used Montserrat faces (12px, the theme default, and 16px) are no longer RLE-compressed. Compression costs a per-glyph decode on every draw: measured on the badge, 0.062 -> 0.037ms per glyph at 12px and 0.056 -> 0.034ms at 16px, so a full text screen (about 800 glyphs) redraws 20ms faster. Firmware grows by 6.7KB; the other sizes stay compressed.
- adpcm_ima: also keeps a plain-Python reference decoder and picks it when the `@micropython.viper` decorator is not in effect (CI comments those decorators out), so the module no longer raises `NameError: ptr8` there.
- adpcm_ima: IMA ADPCM WAV decoding is about 17x faster on the badge (33.6 -> 1.9 us per sample, i.e. 42 ms of CPU per second of audio instead of 741 ms): the per-sample `@native` helpers are replaced by one viper loop over byte-table copies of the step and index tables, so a 4-bit sidecar costs 2.3 ms of each 320x240 video frame instead of 49. Output is bit-identical to the reference vectors and a truncated block still raises `IndexError`.
- AudioManager: MP3 playback through the native `mp3dec` module (minimp3) — MPEG-1/2/2.5 Layer III, CBR and VBR, mono/stereo, 8-48 kHz. Decoding releases the GIL so the UI keeps rendering, the file's own sample rate is used (no resampling), and volume is applied as a fixed-point right shift. ID3v2/ID3v1 tags are skipped. `get_info()` reads rate, channels and duration in pure Python, and the music player lists `.mp3` files when the firmware has `mp3dec`. On desktop, MP3 is played by `ffplay`/`mpg123`/`afplay`, or decoded to a temporary WAV when only `aplay`/`paplay` exists.
- st7789: the panel init sequence is selectable with `DisplayDriver.init(type=N)`. The default matches upstream again; the Waveshare-tuned sequence that every ST7789 board used implicitly moved to `PROFILE_LEGACY` with identical commands (no behavior change), and `PROFILE_ST7789V` adds the `0xB4` inversion command used by ST7789V panels.
- DisplayMetrics: `density_bucket()` and `density_factor()` let an app pick a bitmap variant for its screen (mdpi/hdpi, chosen by the shorter screen dimension, so portrait and landscape variants of the same panel resolve identically). The table is data-driven, mdpi art stays the universal fallback, and launcher icons and resource resolution are unchanged (#289).
- AppManager: every flat app gets its own same-named helper modules. Before importing an app, cached `sys.modules` entries for the bare names it provides are dropped when they came from another directory, and install/update/uninstall drop the modules loaded from that app's directory, so two apps with their own `lora.py` no longer share the first one and an updated app stops running the previous version's helper code (#262).
- AppStore: the list re-syncs installed state from the refreshed app cache when it resumes, so an app uninstalled from its detail page leaves the Installed category and a newly installed one appears (#255); and the install button regains focus when the detail fetch rebuilds the button row, so keypad users can still press A to install (#256).
- MposKeyboard: the selected key is highlighted for keypad users — `FOCUS_KEY` is set once the user navigates with direction keys, and on a touch-opened keyboard that is then driven with buttons, so touch-only use keeps a clean keyboard (#274).
- AudioManager: a passive piezo buzzer is now a playback output. A native `buzzer` module drives an LEDC channel at 78 kHz from an 8 KB int16 ring refilled by a timer ISR, so WAV and MP3 play on the badge's buzzer; because the disc only responds near ~4 kHz, an optional per-output piezo exciter (`buzzer_gain`) overdrives harmonic-poor material. Apps that pace their own PCM can open the same streaming sink the video player uses, the audio settings expose the tuning knobs, and the interrupt/pin/duty bugs that made the first bring-up silent are fixed.

Testing:
- media player: playback, pause/resume, seek, loop, playlist advance, sidecar and embedded audio, AVI demuxing, and readable errors for an unsupported container, codec or soundtrack.
- ESP32 on-device suite: host-only tests skip on `esp32`, and a reset without the relay drains the boot log instead of blocking in `print()`.
- preload: `tests/cpython_preload_fs.py` covers the shared app list parser, BadgeHub `.mpk` extraction (including path traversal), staging, and a littlefs round-trip.
- video: tap-to-pause and resume, the control bar showing while paused and hiding after its timeout, the play/pause icon, deferred close, loop and seek (a loop restarts the clip, a seek extra starts mid-clip and presents roughly half the frames), engine and pacer tests, AVI demuxing (chunk order, drop seeks, PCM/IMA extraction, 8-bit widening, and the readable errors for a non-AVI file, a non-MJPEG codec and an unsupported soundtrack), WAV sidecar parsing and decoding (8/16/24/32-bit PCM, IMA ADPCM, rejected MS ADPCM/MP3), ring-buffer regressions for a queue drained to its very end and for a refill that no longer fits, intent handling, desktop playback with a streamed sidecar and with the audio inside an AVI, and the viper IMA decoder checked against the ffmpeg reference sidecars.
- acoustic checks: one microphone is enough for both the buzzer and the DAC/speaker — `mpos_buzzer_acoustic.py` and `mpos_dac_acoustic.py` default to a USB microphone (the webcam one sees the desk) instead of the on-board line input, and `--channels` follows the device because USB microphones refuse mono. Measured on zbox1: the C925e at 15 cm passes both the buzzer note sequence and the DAC tones (worst frequency error 0.01%, no cable to the badge).
- mpos_controller: `write_file` gets a payload-scaled timeout, so pushing a multi-MB test asset no longer dies at the old 60 s cap.
- mp3: frame-accurate streaming decoder tests over five generated fixtures (MPEG-1/2/2.5, CBR/VBR, mono/stereo, 8/22.05/44.1/48 kHz) that must give identical frame and sample totals for any feed chunk size, a CPython header/Xing/ID3 parser test checked against ffprobe, AudioManager `.mp3` routing tests, and `--file` support in the DAC acoustic check.
- buzzer: acoustic verification from a host USB microphone — the badge plays a known note sequence and `scripts/mpos_buzzer_acoustic.py` segments the recording and folds each strongest spectral peak to the expected harmonic, so low notes work despite the piezo resonance; manual entry point `tests/manual_test_buzzer.py`, synthetic tests `tests/cpython_buzzer_acoustic.py`, and `MPOSController.buzzer_acoustic_measure/verify()`.
- dac: acoustic verification of the headphone/DAC jack through a host capture input — `scripts/mpos_dac_acoustic.py` renders a tone WAV on the badge, plays it through an i2s output and checks the recording (optionally `--file` to score an existing audio file); manual entry point `tests/manual_test_dac.py`, synthetic tests `tests/cpython_dac_acoustic.py`, and `MPOSController.dac_acoustic_measure/verify()`.

Build:
- Full flash images ship a filesystem: `scripts/preload_fs.py` stages the sample media and a shared set of apps, precompiles them and packs them into a littlefs image merged into the vfs partition. The same staging feeds the web bundle. `--no-preload-fs` (`MPOS_PRELOAD_FS=0`) builds a firmware-only image; the 4 MB targets skip it.
- Partition tables: full images use the compact badge preamble and a 7 MB filesystem at `0x900000` on the 16 MB layout; `.ota` images stay partition-offset independent, so in-place updates keep working.
- The preloaded filesystem is packed by the `third_party/mklittlefs` submodule instead of littlefs-python, so the build needs no Python package for it. Native cores (`*.xip`) are written as littlefs2e extents: one contiguous, 64 KiB aligned run, so a preinstalled engine starts without a first-launch defragmentation and conversion.
- ESP32-P4: images stay compatible with rev <3.0 chips — the esp32p4 build sets `CONFIG_ESP32P4_SELECTS_REV_LESS_V3=y` (a no-op on ESP-IDF 5.5.1; from 5.5.3 its default would build a v3-only image and a v1.x board would refuse the OTA update), and lvgl_micropython lets ESP-IDF pick the MIPI-DSI PHY PLL reference clock, which a rev 3.x LL build no longer accepts and would abort on (#376).
- App releases: `bundle_apps.sh --app <fullname>` packages only the named apps and merges just their entries into the existing index, preserving index-only fixes and every other entry; `make check-app-versions` and a CI job for PRs touching `internal_filesystem/apps/` report apps with commits after their last `MANIFEST.JSON` version bump (and uncommitted edits), so a source change can no longer miss users silently (#388).

0.21.2
======

Builtin Apps:
- Emoji Sort: generating a level no longer freezes the UI or the USB-CDC console for ~23 s on ESP32 (#347)

Testing:
- Add a hardware OTA release-validation gate (webcam-verified) and make it a required release step; includes a local updates-metadata server and make targets
- Cover cold-cache emoji paths and document render-time rules
- AppStore placeholder icon test now scales to the actual display metrics

Build:
- Fail before building when a symlink under internal_filesystem/lib dangles, instead of silently shipping firmware without nostr/camera modules (#149)

0.21.1
======

Frameworks:
- FontManager: an emoji that is first looked up while LVGL is drawing, such as in a textarea placeholder, no longer hangs the whole system (the snapshot that scales it waited for the draw that asked for it); it is scaled once the frame is done and shows on the next one

0.21.0
======

Board Support:
- Fri3d 2026: B/Y buttons are also delivered to apps as ord('B')/ord('Y') KEY events, while still doing NEXT/PREV focus navigation (like the fri3d 2024 badge and desktop SDL).

Frameworks:
- localPTZtime: time zones with half-hour offsets east of UTC (India, Sri Lanka, Iran, Afghanistan, Nepal, central Australia) were an hour or more behind; explicit DST offsets are now read as POSIX defines them, so Dublin is no longer an hour ahead in winter.
- time_zones: updated to IANA tz 2026e (Morocco on UTC+0, western Canada stays on daylight time).
- qrdecode: faster scanning with bit-identical results (kept decoder, PSRAM only, in-place frame, cheaper finder/alignment scans), rounded finder patterns (#313), 32-bit overflow check, and errors that no longer skip the caller's exception handler.
- Camera: stopping the camera twice no longer deletes the capture timer twice.
- MposKeyboard: set_textarea() no longer stacks a show-keyboard handler per field switch.
- secp256k1: Schnorr verification works in -O3 frozen builds (macOS desktop, web), so Nostr no longer drops every relay event.
- SensorManager: IMU reads use a 20 ms I2C timeout, probe at most once per 5 s and no longer print tracebacks (#294).
- WifiService: a scan that comes back empty right after a radio restart is retried 5 s later (#309), so auto-connect and the Wi-Fi app recover on P4/C6.
- SharedPreferences: in-place changes to a nested dict or list are written by the next commit()/apply() (#315).

Builtin Apps:
- Nostr Chat: NIP-17 private group chats (up to 10 members, optional subject, hashed room files); every message is also gift-wrapped to yourself; group sends yield between recipients with progress; new chats stay open; decrypted content is no longer logged; stored wraps are not unwrapped again.

Testing:
- unittest: exceptions from setUp/tearDown/cleanups/class fixtures are reported as skips or errors instead of aborting the file; assert helpers raise AssertionError explicitly so they work in -O3 builds; updated to micropython-lib unittest 0.11.0 (smaller .mpy, default messages only built on failure); test_runner's self-check also covers self.fail().
- test_graphical_notification_bar and test_osupdate: assertions that were swallowed by `except Exception` can now fail.
- screen camera: a host tool verifies the physical display by SIFT-aligning a webcam view to the device framebuffer (NCC, sharpness and per-icon-cell metrics, focus sweep, pass/fail thresholds); available as scripts/mpos_screen_camera.py and MPOSController.screen_camera_*().

OS:
- Displays (ESP32): flush-ready is signalled from C in the DMA-done ISR (lcd_bus.FlushReadyCallback), with safer stack handling for Python callbacks that still run there.
- ESP32: skip LVGL passes when less than 9 KB of stack is left, fixing hard resets when an app starts from the REPL, mpremote or boot (render_guard).
- binascii/base64: stop shadowing the C base64 functions with the O(n^2) Python copies (3000-byte round-trip 13.6 ms -> 0.026 ms on desktop); binascii.Error/ValueError and non-ASCII input now match CPython, and urlsafe_b64decode() is implemented.
- Build: web builds leave desktop-run files out, run_web.sh passes 'web' explicitly, deploy_web_pages.sh builds through build_mpos.sh, apply_patch no longer prompts, and the tinyusb ISR patch is applied after the component fetch.

0.20.0
======

Board Support:
- Add Waveshare ESP32-P4-WIFI6-Touch-LCD-4.3: first esp32p4 target, MIPI-DSI display, touch, speaker
- Add Waveshare ESP32-S3-Touch-LCD-1.54: 1.54' 240x240 ST7789, CST816S touch, ES8311 speaker + ES7210 microphone, TF card slot
- Waveshare ESP32-S3-Touch-LCD-3.5: keep the ES8311 speaker output warm for 30 s after a clip (warm_ms) so rapid back-to-back clips play without a click
- Fri3d 2024/2026: increase display SPI frequency from 40Mhz to 80Mhz (like Waveshare ESP32-S3-Touch-LCD-3.5) for higher framerate
- ESP32-S3-Touch-LCD-2: increase display SPI frequency from 40Mhz to 80Mhz (like Waveshare ESP32-S3-Touch-LCD-3.5) for higher framerate

Frameworks:
- AudioManager (desktop): RTTTL playback renders one pass of the tune and lets WAVStream repeat it, so a .rtttl file opened in the Music Player (Repeat is on by default) plays straight away instead of silently pre-rendering 1,000,000 repeats into /tmp at ~10 MB/s; set_repeat() now reaches the playing stream
- AudioManager/WAVStream: opt-in warm output (Output(warm_ms=N)) keeps the I2S clocks running and the codec unmuted between clips so back-to-back playback doesn't click on codecs such as the ES8311; released after N ms idle, by WAVStream.release_warm(), or before I2S recording
- InputActivity: optional `selected_callback(value)` setting key for radiobuttons/dropdown, fired on every pick before Save (re-tapping the active radio fires again) so pickers can preview a choice live, e.g. play a sound effect. `changed_callback` semantics unchanged
- SettingsActivity: fix a TypeError ('can't convert 'int' object to str implicitly', surfaced as the 'app threw an exception' dialog) when a setting's stored value is a number instead of a string
- CameraManager: apply the Manual Exposure, Manual Gain and WB Mode camera settings when their Auto switch is turned off. They were never applied, because the Auto switches always have a value (defaults), and the manual gain check was also inverted

Builtin Apps:
- Optimize PNGs to reduce build size by 7KiB
- Settings: the Notification sound picker plays each option as you tap it (via InputActivity selected_callback), so you can hear a sound before saving

OS:
- uaiowebsocket: stop trying to send a second pong on incoming pings (aiohttp already replies; the call raised and logged 'Failed to send pong' on every relay ping, #299)

Testing:
- mpos_controller: on macOS, only kill orphaned MPOS desktop processes (parent gone or reparented to launchd) when a test run starts, instead of `killall -9` on every lvgl_micropy_macOS, which crashed concurrent test runs and open desktop apps
- mpos_controller: on Linux, really kill orphaned lvgl_micropy_unix processes when a test run starts. The kernel cuts /proc/<pid>/comm to 15 characters ('lvgl_micropy_un'), so the exact name match never hit; a truncated comm is now confirmed against argv[0] from /proc/<pid>/cmdline

0.19.0
======

Board Support:
- ESP32-S3: add setting to (de)activate USB host mode at runtime using USB On-The-Go to allow for USB HUBs, mice, keyboards and display adapters instead of the default USB-CDC (serial console) mode
- ESP32-S3: add USB hub and hub-behind-hub support (these do count as 1 or 2 USB devices, taking away from the maximum of 3 on ESP32-S3)
- ESP32-S3: add USB display adapter support (DisplayLink DL-1xx, e.g. DL-165/DL-195 fully validated; T6/MS91xx protocol code vendored for ESP32-P4 but untested)
- ESP32-S3: add USB Human Interface Device (HID) keyboard support
- ESP32-S3: add USB Human HID mice support with theme-aware cursor

Frameworks:
- SettingsActivity: `dont_persist` entries with a `default_value` now show '(defaults to X)' in the list instead of '(not persisted)'
- topmenu: fix swipe-up-to-close never firing — the close gesture only listened for SCROLL events (which require drawer content taller than the viewport) while real drags deliver PRESSED/PRESSING/RELEASED; the drawer now tracks the press drag and closes once it moves upward past the notification-bar height, with per-event debug logging of position and target
- topmenu: drawer now extends from below the notification bar all the way to the bottom screen edge instead of a fixed 90% height, closing the tappable strip of the underlying app that stayed visible beneath it

OS:
- ESP32-S3: cap ESP-IDF log strings at the ERROR default (LOG_MAXIMUM_EQUALS_DEFAULT), saving ~42 KB of app flash (micropython.bin 3,666,864 → 3,624,784 B); MicroPython logging is unaffected, C logs can no longer be raised above ERROR at runtime
- ESP32-S3: disable Ethernet (ETH_ENABLED=n plus the SPI-Ethernet drivers, which would otherwise force-select it back on), saving ~24 KB of app flash (micropython.bin 3,624,784 → 3,600,688 B); no supported S3 board has an Ethernet PHY

0.18.1
======

Builtin Apps:
- AppStore: speedup loading from 18 to 6 seconds
- AppStore: load list icons lazily for visible rows only (250ms viewport loader, capped per-tick work) instead of rendering every icon upfront

Frameworks:
- InfiniteList: dynamic initial list sizing instead of hard-coded 18 items

0.18.0
======

Board Support:
- Add Waveshare ESP32-S3-Touch-LCD-3.5 (3.5' 320x480 ST7796 over SPI with LCD reset/CS on a PCA9554 IO expander, FT6336 touch, QMI8658 IMU, AXP2101 battery management); vendors the st7796 display driver and adds a PCA9554 expander driver
- UNIHIKER K10: improve two-button navigation, correct camera preview orientation, and restore button input after camera operations
- unix/macOS/web: compiler fallback to bytecode on architectures without a native emitter (e.g. macOS on Apple Silicon) instead of runtime-loaded apps using @micropython.native/@micropython.viper failing to import with SyntaxError 'invalid micropython decorator'
- Waveshare ESP32-S3-Touch-LCD-3.5: ES8311 audio support (speaker output + microphone input over I2S, DAC volume default tuned by ear on hardware)

Builtin Apps:
- AppStore and OSUpdate: defer boot service import and start by 120s and 90s respectively via delay_s in manifest intent_filter, moving their module imports out of the boot path
- AppStore and OSUpdate: fix cooldown blocking the first update check for 60s after boot on ESP32 (ticks_ms counts from boot)
- AppStore: add 'Scan QR' button that opens an app's detail screen from a scanned app link (https://badgehub.eu/page/project/APP_ID, micropythonos://app/APP_ID or mpos://app/APP_ID)
- AppStore: fix insert_app_list_item not hiding items that don't match the selected category filter, causing remote-only apps to leak into the 'Installed' view
- AppStore: guard against segfault when the activity leaves the foreground during an async download (e.g. back_screen() while the index is downloading)
- AppStore: open a QR deep link's app detail screen immediately when the app is already known locally, instead of waiting for the index download

Frameworks:
- AppManager: apps can declare URL handlers via 'urlPattern' in manifest intent_filters; patterns matching the official store host, mpos:// or micropythonos:// are reserved and rejected; multiple matching handlers open the chooser
- AppManager: boot services can declare delay_s in their intent_filter; services with delay_s > 0 are imported and started asynchronously after the delay, keeping non-critical module imports out of the boot path
- AudioManager: WAVStream on desktop and web now honors set_repeat()/repeat_count (was ESP32-only), so the MusicPlayer Repeat checkbox works across all platforms
- AudioManager: WAVStream on ESP32 drains remaining I2S audio by wall-clock instead of a fixed sleep, fixing on_complete delays of up to 2s for low-sample-rate clips
- Camera: after decoding a QR code in free-scan mode, show an 'Open in App Store' / 'Open link' chip when the code is an app link the OS can open
- Camera: gracefully handle boards with no camera hardware (e.g. fri3d_2026) — show a 'No camera found' status instead of crashing on get_cameras()[0]
- DeepLink: new mpos.content.deeplink module with strict app-link parsing (exact host allowlist, identity-only links) and URL dispatch
- DNS (async_dns): single-flight lookups per name with a synchronous fallback when no worker thread can be spawned (e.g. boot-time thread pressure), so concurrent websocket/download connections no longer fail with 'can't create thread'
- FileExplorer: pick mode with a path_pattern now lists only matching files (directories stay listed) — non-matching files could never be selected and taps on them were silently ignored, so listing them was pure clutter; browse mode still lists everything
- focus_direction: skip stale widgets from inactive screens during navigation
- FontManager: cache emoji codepoints for keyboard input by @fdb
- FontManager: stop leaking an app's TTF and emoji fonts after the app closes by @fdb
- fs_driver: widen callback exception handling from OSError to Exception, supporting non-seekable streams like DeflateIO
- Nostr: surface NIP-47 (NWC) error replies through the error callback instead of silently discarding them. An UNAUTHORIZED reply (e.g. a retired wallet connection) previously left apps stuck on their connecting state forever, indistinguishable from a dead relay; identical repeated errors are forwarded once, and an error reply now also resets the relay silence watchdog since the wallet service is demonstrably answering
- Screenshot: move the BMP encoder out of the web server into mpos.ui.testing.encode_bmp(), which both now share, and add save_screenshot_bmp() to capture the screen straight into a file
- SharedPreferences: get_dict_item() and get_list_item_dict() now return copies, fixing silent write loss when mutating returned items
- TaskManager: add create_supervised_task(restart_on_return=True) and use it for the aiorepl console, so it is restarted when it exits
- TaskManager: create_task returns None when the task manager is disabled, preventing C-level crashes from asyncio.create_task on ESP32 when called from a disabled test runner context
- topmenu: close_drawer() now accepts an animate parameter, matching the existing close_bar() API
- topmenu: replace group.remove_all_objs() + rebuild with per-object lv.group_remove_obj() in _remove_focusables_from_group, avoiding DEFOCUSED event dispatch mid-cleanup and eliminating repeated linked-list node allocations that fragmented the LVGL heap
- View: clear the shared default focus group before the screen is deleted to prevent dangling LVGL pointer accumulation across activity transitions

OS:
- aiorepl: stop Ctrl-D in the non-raw REPL loop from shutting asyncio down; it now ends the line like Ctrl-C
- aiorepl: survive stdin EOF (host disconnect) by polling for reconnection instead of exiting, so the serial console no longer dies permanently after mpremote/raw-REPL connection attempts
- boot: disable the Ctrl-C interrupt character while mpos.main boots (restored on the REPL fallback paths), so hosts connecting over serial mid-boot (e.g. mpremote entering raw REPL) can no longer silently abort the boot scripts and leave the OS half-started at the REPL
- builtin: compress the frozen /builtin filesystem archive (freezefs --compress), saving ~39 KB of firmware flash, and strip development junk (__pycache__, .DS_Store, backup files) from it during the build (#268)
- lvgl_micropython: add general-punctuation glyphs to Montserrat fonts
- lvgl_micropython: add native-decorator bytecode fallback for builds without a native emitter like the unix port on aarch64 (Apple Silicon macOS) and the wasm/web port
- lvgl_micropython: compress Montserrat 10-18 fonts to save ~19 KB of flash space
- main.py: skip the lib/ override when lib/mpos is from a different release than the frozen firmware, instead of letting a stale lib/ (as flashed by the web installer) shadow the new frozen modules after an OTA update and crash the launcher at boot (#239)
- nostr: improve connection management, watchdog, error management
- sdl_keyboard: CTRL-SHIFT-S (CMD-SHIFT-S on macOS) saves a timestamped BMP screenshot in the current directory, at the screen's own pixel size instead of the scaled SDL window

Testing:
- howto_app: clear auto_start_app_early SharedPreferences in setUp so the 'Don't show again' checkbox reliably starts unchecked
- mpos.ui.testing: simulate_click() now pumps simulated-indev reads during the hold, so LONG_PRESSED fires even when the scheduler is blocked
- mpos_controller: click_button() now clicks the innermost clickable widget containing the text, instead of the outermost ancestor that sent clicks to the screen center
- mpos_controller: write paste-mode payloads in chunks, draining echoed input between chunks to avoid PTY-buffer deadlock
- on-device: increase timeouts for about_app (10→15s), launcher_splash dialog (8→15s), and fs_driver image loading (5→15s with upfront render wait) to account for device latency
- on-device: relax timing thresholds for infinite_list (scroll drags, render waits, set_data) and navigation_leaks (32→2048 bytes/round) on ESP32 where the slower CPU exceeds desktop expectations
- on-device: skip websocket (requires internet), nostr_local_relay (WebSocket on localhost unreliable), and scan_bluetooth simulation-mode detection (BLE-dependent)
- test_battery_voltage: skip ADC/caching/voltage classes on boards that override BatteryManager to read the io_expander (no battery ADC, e.g. fri3d_2026)
- test_calibration_check_bug: use the real IMU (auto-detected) instead of hardware mocks; save/restore calibration
- test_runner/mpos_controller: self-check that unittest assertions aren't no-ops from an -O3 build; auto-repair from lib/unittest when possible, and fail loudly with a diagnostic when not — previously stripped assertions reported vacuously green
- test_runner: catch subprocess timeout when a device freezes mid-test so the runner can retry (with --reset) instead of crashing
- test_runner: disable notification sound on macOS/darwin in the settings because it causes a hang on headless CI runners
- test_runner: save/restore asyncio.core globals around nested event loops, preventing segfaults when tests run inside the TaskManager's paste-mode event loop
- test_runner: USB device unbind/rebind and automatic recovery when relay reset fails to bring the device back; also CDC PID polling (0x4001/0x1001) for ESP32-S3 USB enumeration

0.17.3
======

Board Support:
- WebAssembly: expose WebExpander (= simulated Fri3d expander) through mpos.io_expander like on fri3d_2026 board by @DrSkunk

Builtin Apps:
- AppStore: apply dropdown filter when adding to list so apps don't show up unnecessarily (less glitchy)

Frameworks:
- View: fix two LVGL memory leaks in activity navigation by @fdb

0.17.2
======

Builtin Apps:
- AppStore: fix 'Update N Apps' button and 'Updates (0)' dropdown behavior when opened before the background update check has run

0.17.1
======

Builtin Apps:
- AppStore: fix 'Update' button in app detail activity
- AppStore: improve 'Update N Apps' button behavior

Frameworks:
- View: fix crash when navigating back from an app launched via notification drawer

0.17.0
======

Board Support:
- Fri3d 2026: update CH32 firmware to 2.0.3 which fixes issue with 2 consecutive i2c register writes (fixes #224)
- Adapt freenove_esp32s3_display, fri3d_2024, fri3d_2026, lilygo_t4, lilygo_t_hmi, matouch_esp32_s3_spi_ips_2_8_with_camera_ov3660 and squixl to SDCardManager API changes

Builtin Apps:
- AppStore: add new 'Installed' category and show it by default (or 'All' if there are no apps installed)
- AppStore: fix double update check (when network established + some time after boot)
- OSUpdate: fix double update check (when network established + some time after boot)
- OSUpdate: randomly select between update mirrors (updates.micropythonos.com and updates.micropythonos.org) for redundancy
- OSUpdate: if wifi is connected but update check fails (due to server error, for example) don't go into 'Waiting for WiFi' state

Frameworks:
- SDCardManager integrates the old 'sdcard' functionality, which has been removed
- AudioManager: fix buzzer buzzing along when PWM instance is created and fix clicking sound on PWM init (#233) by @cheops
- DownloadManager: resumption offset after connection loss that could prevent over-the-air update (ESP_ERR_OTA_VALIDATE_FAILED) if wifi was lost during update download
- InputManager: add back screen and drawer menu disable/enable APIs so apps receive those keys as regular lv.KEY.ESC / lv.KEY.HOME press
- InfiniteList: add new `mpos.ui.InfiniteList` virtual-scrolling list widget that only renders visible items, keeping memory and render cost bounded even with thousands of entries
- SDCardManager: integrate 'sdcard' module functionality and cleanup legacy module
- Focus: add_focus_highlight with mode='bg' now defaults to 100% background opacity, was 30%
- Focus: bg-mode focus handler now scrolls the focused widget into view (matching the border-mode handler)

OS:
- Optimize status bar clock to reduce allocations from ~4.5 KB/s to ~224 B/s (#244) by @fdb
- SPI: expose Device.lock()/unlock() for shared-bus arbitration between multiple drivers
- SPI: fix MicroPython's ESP32 SPI driver DMA failures due to incorrect txdata/rxdata flags
- WiFi: set default country code to Japan instead of World to support channel 12, 13 and 14 (including active scan, meaning hidden SSIDs)

0.16.1
======

Board Support:
- Linux and WebAssembly: initialize mock IMU sensor if no real IMU sensor is present
- Fri3d 2026: increase LoRa SPI frequency from 500 kHz to 16 Mhz to speed up transfers and reduce bus collisions

Builtin Apps:
- AppStore: add special 'Updates' category, opened by default when update notification is pressed
- AppStore: add app ratings support
- AppStore: make app version and description focusable so they can be scrolled using arrow keys
- OSUpdate: improve update progress UI

OS:
- Add simple way to force DeviceInfo.hardware_id, skip board detection, and customize hardware board initialization #215
- App class: support multiple categories in MANIFEST.JSON (`'categories'` array), normalize to title-case `self.categories` list with `category` property for backward compatibility
- Fix WiFi network switch not actually changing network — disconnect from current network before connecting to new one #220
- Focus restoration fix: navigating back now correctly restores the previously focused widget
- sdl_keyboard: fix CTRL-C and CTRL-V on textarea
- aiowebsocket: reduce reconnect frequency to reduce performance impact
- Tweak TaskHandler's period from 1ms to 2ms to improve asyncio performance at the cost of slightly increased callback latency
- micropython-nostr: log background relay connection failures at INFO instead of ERROR to avoid REPL pollution breaking file transfers

Development:
- mpos_controller: give --serial-port to mpremote, so file transfers, screenshots and widget trees use the selected device instead of the first device that mpremote finds
- Add Python-level line coverage via sys.settrace (mpcov build variant)
- Add `--coverage` flag to test_runner.py for collecting per-file line coverage
- Add `make build-mpos-unix-coverage` target
- Add HTML coverage report with expandable inline source (scripts/coverage_report.py)
- Add scripts/coverage.sh for automated coverage runs with clustered/partial test support
- Add scripts/cyclonatic_complexity.sh for per-function cyclomatic complexity reports
- build_mpos.sh: restore @micropython.native/@micropython.viper decorators after desktop/web builds (via EXIT trap) so local builds no longer leave the working tree modified
- WAVStream: refactor play() to reduce cyclomatic complexity (69→42) by extracting read_decode_chunk() and play_desktop()

0.16.0
======

Builtin Apps:
- AppStore: add category filter
- AppStore: add 'Work in Progress' filter
- AppStore: hide work_in_progress apps by default (toggle with setting)
- AppStore: ignore punctuation when alphabetically sorting apps
- AppStore: report app install to BadgeHub report/install API for statistics
- AppStore: optimize icon display and add blurhash support
- AppStore: show 'Loading details...' instead of 'Unknown' while loading app details
- OSUpdate: make long changelog scrollable with arrow keys

Frameworks:
- App: don't search for local icons if app isn't installed locally to reduce storage access time
- AppManager: cleanup /prefs/appfullname and /cache/appfullname when uninstalling app
- DownloadManager: add post_url() for HTTP POST requests (needed for BadgeHub report/install API call)
- DownloadManager: reduce log level of missing Content-Length from warning to info to avoid polluting REPL

OS:
- aiowebsocket: add exponential reconnect backoff so unreachable relays stop exhausting the thread pool (#191) by @jnuyens
- async_dns: resolve .local domains synchronously on desktop because mDNS is not thread safe

0.15.1
======

- LightsManager: simplify API to 'from mpos import LightsManager'

0.15.0
======

Board Support:
- WebAssembly: fix mobile touch input by properly converting SDL's normalized touch coordinates to actual window pixel coordinates by @DrSkunk
- WebAssembly: Add fake machine.Pin and machine peripherals for WebAssembly build by @DrSkunk

Builtin Apps:
- About: show correct netmask (thanks @lebeno !)
- About, HowTo, Launcher, WiFi Settings: migrate to add_focus_highlight()

Frameworks:
- Focus: rename add_focus_border() to add_focus_highlight(), add mode='bg' so widgets with borders can show focus via background tint instead; keep old name as compatibility wrapper
- Focus: don't clear borders when focus-nav was never active
- App: change 'no icon' log level from warning to info
- AudioManager: add find_input_by_kind() and find_output_by_kind()
- AudioManager: add find_input_by_name() and find_input_by_kind()
- InputManager: add has_haptic_feedback() class method
- Lights: re-export mpos.lights from the top-level mpos package by @tjorim
- WifiService: fix get_ipv4_netmask to get the netmask (not the address) by @lebeno

OS:
- Settings: add 'Startup sound' to mute bootup buzzer by @DrSkunk
- Settings: gate 'Startup sound' by AudioManager having a 'buzzer' output
- Settings: gate 'Haptic feedback' by InputManager having haptic feedback support

0.14.2
======

Builtin Apps:
- AppStore: use one backend list call to check for updates instead of per-app detail fetches

Frameworks:
- NotificationManager: support emojis in notifications
- Topmenu: close notification bar when launching app from notification drawer

0.14.1
======

Builtin Apps:
- AppStore: improve responsiveness by skipping download of icons in list view (generate image based on SHA1 hash)
- AppStore: use new version field in BadgeHub.eu's /project-summaries
- New MPOS-AppLogos icons by @QuasiKili
- Appstore, OSUpdate, Settings: remove redundant assets/ folder

Frameworks:
- MposKeyboard: don't show NEWLINE button when the linked textarea is set_one_line(True)
- Code cleanups

OS:
- Reduce max concurrent DNS resolving threads from 4 to 2 to be on the safe side

0.14.0
======

Board Support:
- DFRobot UniHiker K10: add board support (ST7789 display, XL9535 GPIO expander, GC2145 camera, on-board sensors, RGB LED) by @woodhead-tech
- Fri3d 2026: repeat buttons when pressed
- Add new 'web' target by @DrSkunk to run in a webbrowser using WebAssembly!

Builtin Apps:
- About: fix logo not showing
- AppStore: download the correct .mpk from BadgeHub.eu if there are multiple versions
- File Manager: fix browsing SD card (FAT32) folders and files not showing
- OSUpdate: show raw ESP error and a user-friendly message when the update fails to activate

Frameworks:
- AppManager: add support for apps as Python packages
- AudioManager: support for desktop audio by @jnuyens
- DownloadManager and aiohttp: various connection handling improvements by @jnuyens
- File Explorer: add support for deleting directories
- Focus: `add_focus_border()` highlights stay hidden until the user navigates by direction
- FontManager: fallback to included lips for various variations
- NotificationManager: add buzzer sound notifications with setting
- SDCard: tolerate trailing slashes when listing SD card contents
- StreamingUnzip: tolerate trailing slashes when creating directories
- FontManager: tolerate trailing slashes when listing directories
- WifiService: increase connection timeout from 10 to 13 seconds, reduce log levels to avoid polluting REPL shell

OS:
- Increase size of esp32-small and lilygo_t4 partitions to 3800000 to accomodate esp32 builds
- shutil: tolerate trailing slashes in `rmtree()`, `copytree()`, and `move()`
- os.path: fix `exists()`, `isdir()`, and `isfile()` for directories ending with `/` on FAT32
- micropython-nostr: add NIP-17 and NIP-44 support
- DNS lookups in separate thread to prevent UI hang on esp32 by @jnuyens
- Strip trailing slashes from directory paths before filesystem calls to support both LittleFS and FAT32 (SD card)

0.13.0
======

Builtin Apps:
- Add File Manager to builtin apps, with support for dispatching an implicit 'view' intent to open files
- AppStore: make BadgeHub.eu the default backend, with Apps.MicroPythonOS.com second, cleanups
- AppStore: prioritize display of known icons, show installed apps first (no network needed)
- OSUpdate: show 'OS Update' instead of 'OTA Update' during progress

Board Support:
- Fri3d 2024/2026: correct IR TX pin for SAO IO13/IO21 (not IO10 badge link) so Mini Blaster / Noisy Cricket works with IR Remote app
- Fri3d 2026: add support for headset-only audio output (without simulteneous communicator output)

Drivers:
- ST7789 display controller: tune up VCOMS, VRHS for improved contrast; raise frame rate to 90 Hz to prevent tearing effect; update positive and negative gamma curves for better colors

Frameworks:
- Add generic `InputActivity` for reusable single-value input UI; `SettingActivity` is now a thin wrapper that launches `InputActivity` and persists the result
- FontManager: add a few more emojis and have `getEmojiStrings()` return complete emoji sequences (e.g. flag pairs) for visual emoji lists
- Add new `add_focus_border` utility and migrate all focus/defocus border handlers (ImageView, MusicPlayer, ShowFonts, About, HowTo, Launcher, WiFi Settings, Connect4, SettingsActivity, topmenu) to use it
- Add new builtin File Explorer Activity with picker
- AppManager: add support to install/update mpk/zip packages with 0-byte files (like IR Remote)
- AppManager: move to new 'flat' mpk structure to reduce directory overhead by LittleFS
- AppManager: add file-type association support (mimeType/pathPattern intent filters) and an 'Open With' chooser
- AudioManager: add support for compressed 4-bit ADPCM IMA WAV format
- ActivityNavigator: dispatch implicit file intents to installed apps with proper app context and status-bar handling
- Fix ChooserActivity, ViewActivity, and ShareActivity for LVGL 9.x and remove undefined references
- ViewActivity fallback now displays the filename plus the first 512 bytes of the file's contents
- Activity: add `onBackPressed()` hook so an activity can intercept the back/close gesture and stay foreground until it decides to close
- View: split the explicit `finish_current_activity()` path from `back_screen()` so `Activity.finish()` no longer re-triggers `onBackPressed()`
- SharedPreferences: migrate and store preferences to /prefs/<appname> instead of /<appname>

OS:
- Add BMP bitmap image support (with fix for LVGL 9.4 bmp scaling)
- Fix tjpgd JPEG scaling in LVGL
- Move MicroPythonOS-logo-white-long-w296.png to /builtin/res/

0.12.2
======

Board Support:
- lilygo_t_display_s3.py: remove old LVGL 9.2 workaround for button repeat handling
- m5stack_fire.py: remove old LVGL 9.2 workaround for button repeat handling
- esp32-small and lilygo_t4: reduce app partition size from 3.9M to 3.7M
- Fix import logging error in 9 boards

Builtin Apps:
- AppStore: fix focus border around action button
- AppStore: wait at least 2 minutes before checking for app updates
- HowTo: fix checkbox being persisted unnecessarily
- Launcher: speed up by removing icon image hasing
- OSUpdate: improve layout, focus handling, UI
- OSUpdate: wait at least 2 minutes before checking for app updates

Frameworks:
- AppManager: look for apps with both absolute and relative paths

OS:
- Increase LV_IMAGE_HEADER_CACHE_DEF_CNT from 24 to 64 to fit enough app icons
- fs_driver.py: fix one failed M:/ load from breaking all future M: loads
- Logging: add timestamp (milliseconds since startup) for improved performance debugging
- Mount LittleFS2 internal filesystem progsize=256 to match the ESP32 SPI flash hardware page, avoiding read-modify-write cycles.
- Mount LittleFS2 internal filesystem with readsize=256 to align flash reads for better efficiency.
- Move Nostr userlist from internal_filesystem/lib/userlist.py micropython-nostr/userlist.py
- Print warning about limited aiorepl and how to enable full REPL shell
- macOS/unix builds: auto import main (like on ESP32) so it works without any internal_filesystem directory

0.12.1
======

Board Support:
- Fri3d 2024: cleanup key repeat workaround for old LVGL 9.2
- Fri3d 2026: add button repeat on long press
- Fri3d 2026: switch audio to final pin assigments (keep IO0/START pressed to use old prototype pin assigments)

Builtin Apps:
- Launcher: fix splash screen remaining visible when app fails to start
- Use logger/logging with `__debug__` guard for smaller build size

Frameworks:
- CameraActivity: use QR symbol for QR decoding
- DownloadManager: print stack trace in case of download error
- DownloadManager: include User-Agent HTTP header
- FontManager: optimize emoji PNG sizes with optipng and zopflipng to reduce build size by ~14KiB
- FontManager: add popular 'Smiling Face with Three Hearts' emoji that was missing from the frequency table
- WidgetAnimator: fix animations with large values (like a large on-chain balance in LightningPiggy) not being animated

OS:
- aiohttp: add support for relative HTTP redirects (in addition to absolute HTTP redirects)
- Drawer menu: close when home button is clicked
- Optional override of builtin boot splash image by /data/images/boot_splash.png
- Compile Python code with -O3 to optimize for speed and size
- Use logger/logging with `__debug__` guard for smaller build size

0.12.0
======

Board Support:
- New board: LilyGo T4
- New board: SQUiXL device by Unexpected Maker - https://squixl.io

Builtin Apps:
- About: use shutil.disk_usage()
- About: add LVGL version info
- AppStore: add 'Update All' functionality, redesign with split between UI and Service logic
- Launcher: show splash screen (app icon centered) while starting an app
- OSUpdate: redesign with split between UI and Service logic
- Settings: new 'Haptic feedback' enable/disable setting

Frameworks:
- Add Services with intent filter boot_completed
- AppManager: buffer .mpk/.zip in RAM instead of ROM before extracting (less space required, less flash wear, faster)
- AppManager: check sufficient free storage space before installing app package
- FontManager: switch openmoji to noto-emoji
- FontManager: add 10 additional emojis
- FontManager: switch from 20x20 to 32x32 emojis to improve quality (same filesize!)
- FontManager: delegate emoji image scaling to LVGL (native C)
- FontManager: speed up and simplify emoji scaling
- NotificationManager: new framework to notify the user
- SettingActivity: add new optional 'note' field for inline informational text about a setting
- WebServer: add fast one-layer screenshot view in addition to slower all-layer mode

OS:
- Gesture navgation:  use lv.SYMBOL.NEW_LINE for the swipe from the left edge to go back
- build_mpos.sh: suppress Clang 21's -Wunterminated-string-initialization so the macOS build doesn't fail compiling secp256k1
- Create WifiBoot-, WebServerBoot- and AIOReplService
- Restyle drawer menu to accomodate notifications
- shutil: add move, copyfile, and copytree() functions
- Focus direction: rewrite algorithm for speed and widget reachability
- Show warning if an app throws an exception (with optional details)
- Require top-level directory in .mpk files that matches the app name

Known issues:
- Animations with large values (like a large on-chain balance in LightningPiggy) are not animated

0.11.2
======

Frameworks:
- Fix SharedPreferences no-op guard silently discarding writes (affects all settings, not just WiFi)
- Switch Fri3d Communicator Add-On 2026 Keyboard to polling mode to work around spotty IRQ


0.11.1
======

Builtin Apps:
- About: cleanup unnecessary code

Board Support:
- Fri3d 2024: register i2c with DeviceManager for add-ons
- Fri3d 2024 and 2026: detect and initialize Fri3d Communicator 2024 or 2026 Keyboard
- Fri3d Communicator Add-On: improve UART handling
- Fri3d Communicator Add-On Keyboard: new input device (indev) for LVGL with IRQ mode, polling mode, key repeat, escape and arrows for navigation

Frameworks:
- AudioManager: tweak WAV input buffer to reduce glitches
- FontManager: default to non-emoji font unless emoji=True to improve performance
- FontManager: add a few more emojis


0.11.0
======

Builtin Apps:
- About: show system uptime, use FontManager
- Compile builtin apps to bytecode .mpy files to reduce build size by 60KiB and improve startup performance
- HowTo app: make import lvgl as lv explicit

Frameworks:
- AppManager: try .mpy after .py and use import instead of explicit compile
- AppManager: require explicit import lvgl for clarity
- FontManager: new framework that provides font listing, TTF support, emoji support
- InputManager: mark emulate_focus_obj(group,o) as deprecated in favor of lv.group_focus_obj(o)
- MposKeyboard: add support for typing a few basic emojis
- SharedPreferences: avoid writing default-only configs at boot and prune empty config dirs/files

OS:
- Add os.path functionality like in CPython
- c_mpos/quirc: fix compilation warnings
- Disable unused OS facilities (FreeRTOS internals, tracing, INFO logging, broken GIF, Pinyin IME, LVGL window, BMP) to reduce build size by 109KiB
- Simplify focusgroup handling
- Re-enable UART REPL again BUT add esp.uart_repl(False) functionality to disable/enable it at runtime
- Format internal storage if mounting fails instead of hanging (even if not empty)

Board Support:
- Freenove's ESP32-S3 display board by @Rohansi

0.10.0
======

OS:
- Synchronize with upstream https://github.com/lvgl-micropython/lvgl_micropython 14ad6ce to bring ESP-IDF: 5.4 to 5.5.1 and MicroPython: 1.25 to 1.27
- Split lvgl_micropython customizations into topic branches for easier rebasing: topic/fonts, topic/lv-conf, topic/platform, topic/error-handling

0.9.6
=====

Builtin Apps:
- About: show correct next update partition instead of always using get_next_update()
- OSUpdate: restrict OTA update flip-flop target to ota_0/ota_1 instead of all ota_N partitions (via shared partition helper)

Frameworks:
- Add mpos.partitions.get_next_update_partition() helper that alternates between ota_0 and ota_1 only
- DownloadManager: add 'redact' argument to replace sensitive info with REDACTED in log output
- SettingActivity: support slider UI for integer settings
- SettingActivity: show human-readable value instead of internally used option

Board Support:
- Fri3d 2026: access expander.analog as property instead of function

OS:
- Disable the repl on hardware uart for esp32s3 targets (USB serial still works)
- Remove big, rarely used font Montserrat 34, 40 and 48 to reduce build size by 218KiB, while apps can still upscale or load fonts at runtime

0.9.5
=====

Builtin Apps:
- Optimize PNGs to reduce build size by 8KiB

Frameworks:
- WebServer: tweak webREPL UI and serve gzipped HTML to reduce total build size by 60KiB

Board Support:
- Fri3d 2026: update CH32 firmware to 1.2.2 release
- Fri3d 2026: remove workarounds for CH32 firmware 1.2.1

0.9.4
=====

Board Support:
- Fri3d 2026: add CH32 LCD backlight setting
- Fri3d 2026: fix virgin CH32 coprocessor firmware installation

OS:
- Patch esp-idf for to workaround sporadic SD card slowness (espressif/esp-idf/issues/16909)


0.9.3
=====

Builtin Apps:
- AppStore: fallback to .zip file if no .mpk file found in filelist
- AppStore: fetch new long_description from BadgeHub details API
- Settings - Wi-Fi: don't print password on serial port

Frameworks:
- Add new GPSManager framework
- Add new IRManager framework
- Add new LoRaManager framework
- Add new DeviceManager framework
- Add mpos.ui.change_task_handler() function for improving IR timing accuracy
- AppearanceManager: fix set_light_mode() and set_primary_color()
- AppManager: support .mpk/.zip files with compression and a redundant top-level directory
- AppManager: export 'mpos' global to apps for convenience
- Camera activity: use QR symbol for QR decoding, tweak fonts
- LightsManager: allow changing number of LEDs after initialization
- SettingActivity: add `allow_deselect` option (default False) to radiobuttons
- SharedPreferences: don't print potentially sensitive values on serial port
- WebServer: add basic 'View Screen' functionality to view the device's display remotely

OS:
- aioREPL: use >>> prompt (for ViperIDE)
- Drawer menu: reload apps when Launch(er) is (re)started
- Export 'lv' and 'mpos' globals to aioREPL and apps for convenience
- Compress largest fonts to reduce build size by ~208KiB
- Rename font_montserrat_28_compressed to font_montserrat_28 for uniformity
- LilyGo T-Watch S3 Plus: add support for IR Remote app TX
- LilyGo T-Watch S3 Plus: add support for UART GPS
- Fri3d 2024: add support for IR remote app (RX only)
- Fri3d 2026: add CH32 coprocessor firmware handling (credit @bertouttier)
- Fri3d 2026: add CH32 indev driver (credit @bertouttier)
- Fri3d 2026: add calibrated battery voltage measurements using CH32


0.9.2
=====

Builtin Apps:
- Settings: new Audio subsection to choose default output and input device, for boards with multiple audio devices

Frameworks:
- Activity: add appFullName property
- AudioManager: load and apply configured default_output and default_input devices
- AudioManager: fix final 1-2 seconds of WAV files not being played
- AudioManager: add support for PDM microphones
- AudioManager: fix 24 and 32 bits per sample WAV support
- SensorManager: add BMA423 IMU support
- TimeZone: set Real Time Clock if present

OS:
- Fix lvgl_micropython UI hang when lv.event_handler() throws exception from timers or callbacks
- Fix notification bar hiding after swipe up in Launcher apps
- Increase default heapsize from 8MB to 16MB on desktop to fix sporadic segfault
- Fri3d 2026: don't provide unnecessary SCLK/BCLK to CJC4334 DAC
- LilyGo T-Watch S3 Plus: fix power button sporadically becoming unresponsive
- LilyGo T-Watch S3 Plus: add battery charge level support
- LilyGo T-Watch S3 Plus: add IMU accelerometer support so IMU app works
- LilyGo T-Watch S3 Plus: enable audio input (PDM microphone) and output (I2S speaker)
- LilyGo T-Watch S3 Plus: enable Real Time Clock to keep time when powered off
- LilyGo T-Watch S3 Plus: power down/up display and touch screen upon power button press


0.9.1
=====

Builtin Apps:
- AppStore: use BadgeHub.eu filter mpos_api_0 instead of device-specific hardware ID
- HowTo: add padding
- Settings: add Number Format setting

Frameworks:
- Add new NumberFormat framework for decimal and thousands separators
- DownloadManager: add connection timeout to DownloadManager session.get()

OS:
- New board support: LilyGo T-HMI
- New board support: M5Stack Core2
- LilyGo T-Watch S3 Plus: initialize Power Management Unit at startup
- LilyGo T-Watch S3 Plus: power button short press for display backlight on/off, long press for power down
- Add driver for LoRa SX1262 with lvgl_micropython-style (= split Bus/Device) hardware SPI
- Add drivers for LoRa SX126X with SoftSPI (and default MicroPython hardware SPI)
- Add esp32-component-rvswd and MicroPython bindings to flash WCH's CH32 microcontrollers
- Add glyphs to fonts: diacritics 0x7F-0xFF, Bitcoin symbol ₿ 0x20BF, italic satoshi symbol 丯 0x4E2F and regular satoshi symbol 丰 0x4E30
- Add LVGL symbols to fonts: 0xf002,0xf004,0xf005,0xf00e,0xf010,0xf029,0xf030 for search, heart, star, search-plus, search-minus, qrcode, camera
- Add LVGL symbols to fonts: 0xf15a,0xf164,0xf165,0xf1e0 for btc (without circle), thumbs-up, thumbs-down, share-alt
- Add LVGL symbols to fonts: 0xf2ea,0xf379,0xf58f for undo-alt, bitcoin (in circle), headphones-alt
- Improve handling of 'mpos.main' errors
- Fix empty black window issue on macOS desktop
- Fix macOS/unix desktop build with newer Clang (17+)

0.9.0
=====

Builtin Apps:
- AppStore: update BadgeHub.eu URL
- About: show netmask separately, make labels focusable
- HowTo: new onboarding app with auto-start handling to explain controls
- Settings: add sub-groups of setings as separate apps, including WiFi app
- Settings: add Hotspot sub-group (SSID, password, security)
- Settings: add WebServer sub-group (autostart, port, password)
- Launcher: ignore launchers and MPOS settings (except WiFi)

Frameworks:
- Audio streams: WAV playback/recording improvements (duration/progress, hardware volume control)
- AudioManager: registry/session model, multi-speaker/mic routing, ADC-based mic (adc_mic)
- DownloadManager: explicit certificate handling
- InputManager: pointer detection helpers and board registrations
- SensorManager: refactor to IMU drivers with magnetometer support and desktop IIO fallback
- SharedPreferences: fix None handling
- WebServer: new framework with Linux/macOS fixes and no background thread
- WifiService: hotspot support, IP address helpers, simplified connect/auto-connect
- Websocket library: renamed to uaiowebsocket to avoid conflicts

OS:
- ESP32 boards: bundle WebREPL (not started by default) to offer remote MicroPython shell over the network, accessible through webbrowser
- New board support: LilyGo T-Display-S3 (physical and emulated by QEMU)
- New board support: LilyGo T-Watch S3 Plus
- New board support: M5Stack Fire
- New board support: ODroid Go
- New board support: unPhone 9
- Fri3d 2024/2026 updates: display reset support using CH32 microcontroller, communicator/expander drivers
- ADC microphone C module and tests
- Build system: switch to static builds for desktop systems to bundle LIBC and fix LIBC version issue
- Build system: add linux-arm64 and macos-intel GitHub workflows to support more precompiled binaries
- Add FreeRTOS module for low-level ESP32 functions

0.8.0
=====

Builtin Apps:
- About: use logger framework
- AppStore: mark BadgeHub backend as 'beta'
- Launcher: improve layout on different screen width sizes
- OSUpdate: remove 'force update' checkbox not in favor of varying button labels

Frameworks:
- SDCard: add support for SDIO/SD/MMC mode
- CameraManager and CameraActivity: work fully camera-agnostic

OS:
- Add board support: Makerfabs MaTouch ESP32-S3 SPI IPS 2.8' with Camera OV3660
- Scale MicroPythonOS boot logo down if necessary
- Don't show battery icon if battery is not supported
- Move logging.py to subdirectory

0.7.1
=====

Builtin Apps:
- Update icons for AppStore, Settings, and Wifi apps

Frameworks:
- Fix issue with multiple DownloadManager.download_url's on ESP32 due to SSL session sharing/corruption

0.7.0
=====

Builtin Apps:
- Redesign all app icons from scratch for a more consistent style
- About app: show MicroPythonOS logo at the top
- AppStore app: fix BadgeHub backend handling
- OSUpdate app: eliminate requests library
- Settings app: make 'Cancel' button more 'ghost-y' to discourage accidental misclicks

Frameworks:
- Harmonize frameworks to use same coding patterns
- Rename AudioFlinger to AudioManager framework
- Rename PackageManager to AppManager framework
- Add new AppearanceManager framework
- Add new BatteryManager framework
- Add new DeviceInfo framework
- Add new DisplayMetrics framework
- Add new InputManager framework
- Add new TimeZone framework
- Add new VersionInfo framework
- ActivityNavigator: support pre-instantiated activities so an activity can close a child activity
- SensorManager: add support for LSM6DSO

OS:
- Show new MicroPythonOS logo at boot
- Replace all compiled binary .mpy files by source copies for transparency (they get compiled during the build, so performance won't suffer)
- Remove dependency on micropython-esp32-ota library
- Remove dependency on traceback library
- Additional board support: Fri3d Camp 2026 (untested)

0.6.0
=====
- About app: make more beautiful
- AppStore app: add Settings screen to choose backend
- Camera app and QR scanning: fix aspect ratio for higher resolutions
- WiFi app: check 'hidden' in EditNetwork
- Wifi app: add support for scanning wifi QR codes to 'Add Network'
- Create new SettingsActivity and SettingActivity framework so apps can easily add settings screens with just a few lines of code
- Create CameraManager framework so apps can easily check whether there is a camera available etc.
- Simplify and unify most frameworks to make developing apps easier
- Improve robustness by catching unhandled app exceptions
- Improve robustness with custom exception that does not deinit() the TaskHandler
- Improve robustness by removing TaskHandler callback that throws an uncaught exception
- Don't rate-limit update_ui_threadsafe_if_foreground
- Make 'Power Off' button on desktop exit completely

0.5.2
=====
- Fri3d Camp 2024 Board: add I2S microphone as found on the communicator add-on
- API: add TaskManager that wraps asyncio
- API: add DownloadManager that uses TaskManager
- API: use aiorepl to eliminate another thread
- AudioFlinger API: add support for I2S microphone recording to WAV
- AudioFlinger API: optimize WAV volume scaling for speed and immediately set volume
- Rearrange automated testing facilities
- About app: add mpy format info
- AppStore app: eliminate all threads by using TaskManager
- AppStore app: add experimental support for BadgeHub backend (not enabled)
- MusicPlayer app: faster volume slider action
- OSUpdate app: show download speed
- SoundRecorder app: created to test AudioFlinger's new recording feature!
- WiFi app: new 'Add network' functionality for out-of-range networks
- WiFi app: add support for hidden networks
- WiFi app: add 'Forget' button to delete networks

0.5.1
=====
- Fri3d Camp 2024 Board: add startup light and sound
- Fri3d Camp 2024 Board: workaround ADC2+WiFi conflict by temporarily disable WiFi to measure battery level
- Fri3d Camp 2024 Board: improve battery monitor calibration to fix 0.1V delta
- Fri3d Camp 2024 Board: add WSEN-ISDS 6-Axis Inertial Measurement Unit (IMU) support (including temperature)
- API: improve and cleanup animations
- API: SharedPreferences: add erase_all() function
- API: add defaults handling to SharedPreferences and only save non-defaults
- API: restore sys.path after starting app
- API: add AudioFlinger for audio playback (i2s DAC and buzzer)
- API: add LightsManager for multicolor LEDs
- API: add SensorManager for generic handling of IMUs and temperature sensors
- UI: back swipe gesture closes topmenu when open (thanks, @Mark19000 !)
- About app: add free, used and total storage space info
- AppStore app: remove unnecessary scrollbar over publisher's name
- Camera app: massive overhaul!
    - Lots of settings (basic, advanced, expert)
    - Enable decoding of high density QR codes (like Nostr Wallet Connect) from small sizes (like mobile phone screens)
    - Even dotted, logo-ridden and scratched *pictures* of QR codes are now decoded properly!
- ImageView app: add delete functionality
- ImageView app: add support for grayscale images
- OSUpdate app: pause download when wifi is lost, resume when reconnected
- Settings app: fix un-checking of radio button
- Settings app: add IMU calibration
- Wifi app: simplify on-screen keyboard handling, fix cancel button handling

0.5.0
=====
- ESP32: one build to rule them all; instead of 2 builds per supported board, there is now one single build that identifies and initializes the board at runtime!
- MposKeyboard: fix q, Q, 1 and ~ button unclickable bug
- MposKeyboard: increase font size from 16 to 20
- MposKeyboard: use checkbox instead of newline symbol for 'OK, Ready'
- MposKeyboard: bigger space bar
- OSUpdate app: simplify by using ConnectivityManager
- OSUpdate app: adapt to new device IDs
- ImageView app: improve error handling
- Settings app: tweak font size
- Settings app: add 'format internal data partition' option
- Settings app: fix checkbox handling with buttons
- UI: pass clicks on invisible 'gesture swipe start' are to underlying widget
- UI: only show back and down gesture icons on swipe, not on tap
- UI: double size of back and down swipe gesture starting areas for easier gestures
- UI: increase navigation gesture sensitivity
- UI: prevent visual glitches in animations
- API: add facilities for instrumentation (screengrabs, mouse clicks)
- API: move WifiService to mpos.net
- API: remove fonts to reduce size
- API: replace font_montserrat_28 with font_montserrat_28_compressed to reduce size
- API: improve SD card error handling
- WifiService: connect to strongest networks first

0.4.0
=====
- Add custom MposKeyboard with more than 50% bigger buttons, great for tiny touch screens!
- Apply theme changes (dark mode, color) immediately after saving
- About app: add a bit more info
- Camera app: fix one-in-two 'camera image stays blank' issue
- OSUpdate app: enable scrolling with joystick/arrow keys
- OSUpdate app: Major rework with improved reliability and user experience
    - add WiFi monitoring - shows 'Waiting for WiFi...' instead of error when no connection
    - add automatic pause/resume on WiFi loss during downloads using HTTP Range headers
    - add user-friendly error messages with specific guidance for each error type
    - add 'Check Again' button for easy retry after errors
    - add state machine for better app state management
    - add comprehensive test coverage (42 tests: 31 unit tests + 11 graphical tests)
    - refactor code into testable components (NetworkMonitor, UpdateChecker, UpdateDownloader)
    - improve download error recovery with progress preservation
    - improve timeout handling (5-minute wait for WiFi with clear messaging)
- Tests: add test infrastructure with mock classes for network, HTTP, and partition operations
- Tests: add graphical test helper utilities for UI verification and screenshot capture
- API: change 'display' to mpos.ui.main_display
- API: change mpos.ui.th to mpos.ui.task_handler
- waveshare-esp32-s3-touch-lcd-2: power off camera at boot to conserve power
- waveshare-esp32-s3-touch-lcd-2: increase touch screen input clock frequency from 100kHz to 400kHz

0.3.2
=====
- Settings app: add 'Auto Start App' setting
- Tweak gesture navigation to trigger back and top menu more easily
- Rollback OTA update if launcher fails to start
- Rename 'Home' to 'Launch' in top menu drawer
- Fri3d-2024 Badge: use same SPI freq as Waveshare 2 inch for uniformity
- ESP32: reduce drawing frequency by increasing task_handler duration from 1ms to 5ms
- Rework MicroPython WebSocketApp websocket-client library using uasyncio
- Rework MicroPython python-nostr library using uasyncio
- Update aiohttp_ws library to 0.0.6
- Add fragmentation support for aiohttp_ws library

Known issues:
- Fri3d-2024 Badge: joystick arrow up ticks a radio button (workaround: un-tick the radio button)

0.3.1
=====
- OSUpdate app: fix typo that prevented update rollback from being cancelled
- Fix 'Home' button in top menu not stopping all apps
- Update micropython-nostr library to fix epoch time on ESP32 and NWC event kind

0.3.0
=====
- OSUpdate app: now gracefully handles the user closing the app mid-update instead of freezing
- Launcher app: much faster thanks to PackageManager + UI only rebuilt when apps actually change
- AppStore app: improved stability + icons for already-installed apps are shown instantly (no download needed)
- API: Add SDCardManager for SD Card support
- API: add PackageManager to (un)install MPK packages
- API: split mpos.ui into logical components
- Remove 'long press IO0 button' to activate bootloader mode; either use the Settings app (very convenient) or keep it pressed while plugging in the USB cable (or briefly pressing the reset button)
- Increase framerate on ESP32 by lowering task_handler duration from 5ms to 1ms
- Throttle per-frame async_call() to prevent apps from overflowing memory
- Overhaul build system and docs: much simplier (single clone and script run), add MacOS support, build with GitHub Workflow, automatic tests, etc.

0.2.1
=====
- Settings app: fix stray /cat in Europe/Brussels timezone
- Launcher app: fix handling of empty filesystem without apps

0.2.0
=====
- Fix KeyPad focus handling for devices without touch screen like the Fri3d Camp 2024 Badge
- Use direction arrows for more intuitive navigation instead of Y/A or pageup/pagedown for previous/next
- About app: enable scrolling using arrow keys so off-screen info can be viewed
- About app: add info about freezefs compiled-in filesystem
- AppStore app: don't update UI after the user has closed the app
- Launcher app: improve error handling
- Wifi app: cleanup and improve keyboard and focus handling
- Wifi app: improve different screensize handling

0.1.1
=====
- Update to MicroPython 1.25.0 and LVGL 9.3.0
- About app: add info about over-the-air partitions
- OSUpdate app: check update depending on current hardware identifier, add 'force update' option, improve user feedback
- AppStore, Camera, Launcher, Settings: adjust for compatibility with LVGL 9.3.0

0.0.11
======
- Merge official Fri3d Camp 2024 Badge support

0.0.10
======
- About app: add machine.freq, unique_id, wake_reason and reset_cause
- Reduce timezones from 400 to 150 to reduce scrolling
- Experimental Fri3d Camp 2024 Badge support

0.0.9
=====
- UI: add visual cues during back/top swipe gestures
- UI: prevent menu drawer button clicks while swiping
- Settings: add Timezone configuration
- Draw: new app for simple drawing on a canvas
- IMU: new app for showing data from the Intertial Measurement Unit ('Accellerometer')
- Camera: speed up QR decoding 4x - thanks @kdmukai!


0.0.8
=====
- Move wifi icon to the right-hand side
- Power off camera after boot and before deepsleep to conserve power
- Settings: add 20 common theme colors in dropdown list

0.0.7
=====
- Update battery icon every 5 seconds depending on VBAT/BAT_ADC
- Add 'Power' off button in menu drawer

0.0.6
=====
- Scale button size in drawer for bigger screens
- Show 'Brightness' text in drawer
- Add builtin 'Settings' app with settings for Light/Dark Theme, Theme Color, Restart to Bootloader
- Add 'Settings' button to drawer that opens settings app
- Save and restore 'Brightness' setting
- AppStore: speed up app installs
- Camera: scale camera image to fit screen on bigger displays
- Camera: show decoded result on-display if QR decoded

0.0.5
=====
- Improve focus group handling while in deskop keyboard mode
- Add filesystem driver for LVGL
- Implement CTRL-V to paste on desktop
- Implement Escape key for back button on desktop
- WiFi: increase size of on-screen keyboard for easier password entry
- WiFi: prevent concurrent operation of auto-connect and Wifi app

0.0.4
=====
- Add left edge swipe gesture for back screen action
- Add animations
- Add support for QR decoding by porting quirc
- Add support for Nostr by porting python-nostr
- Add support for Websockets by porting websocket-client's WebSocketApp 
- Add support for secp256k1 with ecdh by porting and extending secp256k1-embedded
- Change theme from dark to light
- Improve display refresh rate
- Fix aiohttp_ws bug that caused partial websocket data reception
- Add support for on Linux desktop
- Add support for VideoForLinux2 devices (webcams etc) on Linux
- Improve builtin apps: Launcher, WiFi, AppStore and OSUpdate

0.0.3
=====
- appstore: add 'update' button if a new version of an app is available
- appstore: add 'restore' button to restore updated built-in apps to their original built-in version
- launcher: don't show launcher apps and sort alphabetically
- osupdate: show info about update and 'Start OS Update' before updating
- wificonf: scan and connect to wifi in background thread so app stays responsive
- introduce MANIFEST.JSON format for apps
- improve notification bar behavior

0.0.2
=====
- Handle IO0 'BOOT button' so long-press starts bootloader mode for updating firmware over USB

0.0.1
=====
- Initial release
