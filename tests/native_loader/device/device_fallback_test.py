import gc
import mpos_core

bufs = []
try:
    for i in range(64):
        bufs.append(mpos_core.buffer(131072))
except MemoryError:
    pass
print("EXHAUSTED", len(bufs))
# Leave one contiguous 1 MiB hole for the module code's Python heap area, so
# the MemoryError comes from the native loader (its PSRAM page list, then
# internal exec, both fail) rather than from the Python heap. The loader frees
# the pages it did map before failing.
for i in range(0, min(8, len(bufs))):
    mpos_core.buffer_free(bufs[i])
    bufs[i] = None
gc.collect()
try:
    import bench_duke
    print("UNEXPECTED_LOAD")
except MemoryError:
    print("EXPECTED_MEMORY_ERROR")
for b in bufs:
    if b is not None:
        mpos_core.buffer_free(b)
print("FREED")
