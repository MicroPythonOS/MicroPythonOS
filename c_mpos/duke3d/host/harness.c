// Host harness for the Duke3D core: the same engine and the same platform
// shims, linked as an ordinary Linux executable.
//
// A core blob cannot run here (it is Xtensa code linked for fixed addresses),
// but everything *above* the ABI can: this harness supplies the callbacks with
// glibc (malloc, a real file for the GRP) and a fake clock, calls the engine's
// start-up exactly as core_init would, and then ticks it. It exists to debug
// start-up and gameplay logic quickly: gdb works, every printf lands on the
// terminal, and a frame can be dumped to a PPM.
//
// Build with ./build_host.sh; run from a directory containing duke3d.grp.

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <sys/mman.h>

// engine/Game/duke3d.h: the CON script, a pointer on a 64-bit host.
#define MAXSCRIPTSIZE 20460
extern int32_t *script;

#include "../../core_abi.h"
#include "../core/duke_platform.h"

// Renamed at compile time on the engine sources (-Dmain=duke_engine_main).
int duke_engine_main(int argc, char **argv);
int duke_run_frame(void);

// The surface the harness presents. 320x200 is the frame as it is; a smaller
// size is the picture sampled down (the fri3d 2024's 296x185), which is how the
// scaled path is checked without a badge.
static int s_width = 320;
static int s_height = 200;

static uint16_t s_frame[320 * 200];
static uint32_t s_now;

// The host harness links glibc's allocator, not core/duke_libc.c's heap, so
// the engine's tile-cache diagnostics need this one answer from it.
size_t mpos_heap_free(void) { return 0; }
size_t mpos_heap_largest(void) { return 0; }
size_t mpos_heap_total(void) { return 0; }
static uint32_t s_frames;
static int s_dump_at;
static const char *s_dump_path;

static void present_band(void *host, int band, int rows, const uint8_t *pixels) {
    (void)host;
    (void)band;
    (void)rows;
    (void)pixels;
}

static void palette(void *host, uint16_t *out, int entries) {
    (void)host;
    for (int i = 0; i < entries; i++) {
        out[i] = 0;
    }
}

static int poll_key(void *host, int *pressed) {
    (void)host;
    (void)pressed;
    return -1;
}

static uint32_t now_ms(void *host) {
    (void)host;
    // Real milliseconds: start-up and the tile preload happen before the first
    // tick, so the fake clock would report every phase as 0 ms.
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint32_t)(ts.tv_sec * 1000u + ts.tv_nsec / 1000000u);
}

static int read_file(void *host, const char *path, uint32_t offset, void *dst,
                     uint32_t len) {
    (void)host;
    FILE *file = fopen(path, "rb");
    if (file == NULL) {
        return -1;
    }
    fseek(file, offset, SEEK_SET);
    size_t got = fread(dst, 1, len, file);
    fclose(file);
    return (int)got;
}

static int file_size(void *host, const char *path) {
    (void)host;
    FILE *file = fopen(path, "rb");
    if (file == NULL) {
        return -1;
    }
    fseek(file, 0, SEEK_END);
    long size = ftell(file);
    fclose(file);
    return (int)size;
}

static void *core_alloc(void *host, uint32_t bytes) {
    (void)host;
    return calloc(1, bytes);
}

static void core_dealloc(void *host, void *ptr) {
    (void)host;
    free(ptr);
}

static void log_line(void *host, const char *text) {
    (void)host;
    if (text[0] == '\x01') {
        return;
    }
    printf("%s\n", text);
}

// The engine's tile cache sizes itself from these.
size_t heap_caps_get_free_size(unsigned caps) {
    (void)caps;
    return 9 * 1024 * 1024;
}

size_t heap_caps_get_largest_free_block(unsigned caps) {
    (void)caps;
    return 8 * 1024 * 1024;
}

void *heap_caps_malloc(size_t size, unsigned caps) {
    (void)caps;
    return malloc(size);
}

void heap_caps_free(void *ptr) {
    free(ptr);
}

static void dump_ppm(const char *path) {
    FILE *file = fopen(path, "wb");
    if (file == NULL) {
        return;
    }
    fprintf(file, "P6\n%d %d\n255\n", s_width, s_height);
    for (int i = 0; i < s_width * s_height; i++) {
        const uint16_t p = s_frame[i];
        const unsigned char rgb[3] = {
            (unsigned char)(((p >> 11) & 0x1F) * 255 / 31),
            (unsigned char)(((p >> 5) & 0x3F) * 255 / 63),
            (unsigned char)((p & 0x1F) * 255 / 31)};
        fwrite(rgb, 1, 3, file);
    }
    fclose(file);
    printf("harness: wrote %s\n", path);
}

int main(int argc, char **argv) {
    int frames = 300;
    if (argc > 1) {
        frames = atoi(argv[1]);
    }
    s_dump_at = frames;
    s_dump_path = argc > 2 ? argv[2] : "frame.ppm";
    if (argc > 3) {
        int w = 0, h = 0;
        if (sscanf(argv[3], "%dx%d", &w, &h) == 2 && w > 0 && h > 0
                && w <= 320 && h <= 200) {
            s_width = w;
            s_height = h;
        }
    }

    static mpos_core_abi_t abi;
    abi.version = MPOS_CORE_ABI_VERSION;
    abi.present_band = present_band;
    abi.palette = palette;
    abi.poll_key = poll_key;
    abi.now_ms = now_ms;
    abi.read_file = read_file;
    abi.file_size = file_size;
    abi.alloc = core_alloc;
    abi.dealloc = core_dealloc;
    abi.log = log_line;
    abi.frame_width = s_width;
    abi.frame_height = s_height;
    abi.frame = s_frame;
    abi.band_rows = 45;

    // The script stores 32-bit addresses; keep it below 4 GB on x64.
    script = (int32_t *)mmap(NULL, MAXSCRIPTSIZE * sizeof(int32_t),
                             PROT_READ | PROT_WRITE,
                             MAP_PRIVATE | MAP_ANONYMOUS | MAP_32BIT, -1, 0);
    if (script == MAP_FAILED) {
        fprintf(stderr, "harness: cannot map the script below 4 GB\n");
        return 1;
    }
    duke_platform_init(&abi);

    char *engine_argv[] = {(char *)"duke3d", NULL};
    int result = duke_engine_main(1, engine_argv);
    printf("harness: init returned %d\n", result);
    // The engine converts a frame into abi.frame (and so into s_frame) only
    // once the host says it is presenting; a core sets this when its init
    // returns, and the harness has to do the same or every dump is black.
    duke_platform_set_running(1);

    // "--level": skip the title menu and start E1L1, so level-load behaviour
    // (the tile preload, the cache) can be measured without a UI.
    if (argc > 4 && strcmp(argv[4], "--level") == 0) {
        extern void newgame(int volume, int level, int skill);
        extern void enterlevel(unsigned char g);
        newgame(0, 0, 2);
        enterlevel(2 /* MODE_GAME */);
        printf("harness: entered E1L1\n");
        if (s_dump_path != NULL) {
            // The loading screen is still the last presented frame here: it is
            // where the preload's bar has to be visible.
            dump_ppm("loading.ppm");
        }
    }

    for (int i = 0; i < frames; i++) {
        s_now += 33;
        s_frames++;
        if (!duke_run_frame()) {
            printf("harness: engine ended at frame %d\n", i);
            break;
        }
        if (i + 1 == s_dump_at && s_dump_path != NULL) {
            dump_ppm(s_dump_path);
        }
    }
    printf("harness: %u frames, now=%u ms\n", (unsigned)s_frames,
           (unsigned)s_now);
    return 0;
}
