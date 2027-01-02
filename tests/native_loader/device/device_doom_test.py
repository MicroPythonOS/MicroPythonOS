import os
import time
import module_xtensawin

try:
    os.mkdir("/prefs")
except OSError:
    pass
module_xtensawin.create("/doom1.wad", 4, "/prefs")
buf = bytearray(320 * 200 * 2)
module_xtensawin.surface(buf, 320, 200, 45, lambda y, rows: None)
t = time.ticks_ms()
for i in range(300):
    module_xtensawin.tick(i * 28)
print("DOOM_OK", time.ticks_diff(time.ticks_ms(), t), module_xtensawin.quit_requested())