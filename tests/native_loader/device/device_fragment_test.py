import gc
import mpos_core

bufs = []
try:
    for i in range(64):
        bufs.append(mpos_core.buffer(262144))
except MemoryError:
    pass
n = len(bufs)

# IDF's aligned allocator reserves an alignment gap, so one 64 KiB page needs a
# 192 KiB free block. Free every other 256 KiB buffer: each hole can hold one
# page, and no hole is large enough for the whole module, so the native loader
# must assemble its nine pages from several physical runs.
gc_start = max(0, n - 3)
for i in range(0, gc_start, 2):
    mpos_core.buffer_free(bufs[i])
    bufs[i] = None
# Leave one contiguous 768 KiB hole for the Python heap area the module's code
# buffer needs (that allocation is contiguous whatever this loader does).
for i in range(gc_start, n):
    mpos_core.buffer_free(bufs[i])
    bufs[i] = None

gc.collect()
print("FRAG_READY", n)
import bench_duke
print("FRAG_OK", bench_duke.bench_hot(200000))
for b in bufs:
    if b is not None:
        mpos_core.buffer_free(b)
print("FRAG_CLEAN")
