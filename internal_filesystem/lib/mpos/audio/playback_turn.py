"""
Let the player thread prepare its next piece of audio in time, while LVGL
redraws a busy screen.

A player thread mostly waits inside machine.I2S.write(), without the GIL, and
then needs the GIL for a few milliseconds to read, decode and write the next
chunk. The I2S buffer bridges about 250 ms. MicroPython only switches threads
while no callback is scheduled, and TaskHandler schedules the next LVGL pass
every few milliseconds. With an animation on screen there is always one
pending, so the player did not get the GIL for up to 1.3 s.

Measured with Lightning Piggy's payment sound and confetti on a Waveshare
ESP32-S3-Touch-LCD-3.5: an 8.8 s clip had 1.4 s of silence in it without this,
and none with it, at the same number of redraws.

on_task_handler() runs before every LVGL pass. While a clip plays it first
gives a waiting player thread the GIL, and then skips the pass if that thread
is preparing audio. The next timer tick tries again. A pass is not held back
for longer than HOLD_MS, so a slow SD card cannot freeze the screen.
"""

import sys
import time

HOLD_MS = 250

_players = 0
_preparing = False
_since = 0


def begin():
    """A player starts: call this before its thread is started."""
    global _players
    _players += 1
    preparing()


def end():
    """The player's thread is done."""
    global _players
    if _players > 0:
        _players -= 1
    idle()


def preparing():
    """The player thread needs the GIL now, until it calls idle()."""
    global _preparing, _since
    _since = time.ticks_ms()
    _preparing = True


def idle():
    """The player thread only waits now: for the output, or because it is paused."""
    global _preparing
    _preparing = False


def on_task_handler(event, user_data):
    """TASK_HANDLER_STARTED callback: returning False makes TaskHandler skip
    this pass."""
    if not _players:
        return True
    time.sleep_ms(0)  # releases the GIL, so a waiting thread gets it
    return not (_preparing and time.ticks_diff(time.ticks_ms(), _since) < HOLD_MS)


def install(task_handler, started_event):
    """Called by change_task_handler() in mpos/main.py for every new
    TaskHandler. Other platforms have no GIL or no player thread."""
    if sys.platform == "esp32":
        task_handler.add_event_cb(on_task_handler, started_event)
