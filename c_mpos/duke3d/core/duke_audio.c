// Sound effects for the core: the engine's own audiolib, on top of a PCM ring.
//
// The mixer is the DukeNano3D port's fx_man/multivoc stack (see audiolib/),
// not a new one: it already decodes the 2-bit IMA ADPCM WAVs the compacted GRP
// stores, and its pitch/priority/3D-volume rules are the engine's own. What it
// expects from a host is a device that calls back for the next buffer; there is
// none here, so SDL_OpenAudio only records the callback and mpos_audio_produce()
// runs it for the samples the frame's elapsed time needs.
//
// A worker core runs the engine on its own task while the MicroPython task
// presents frames, so the two halves must not share mixer state: the voices,
// the sample pointers into the tile cache and the engine's completion callback
// (TestCallBack, which releases its cache locks) all stay on the engine task.
// The only thing that crosses over is finished PCM, in a ring the host drains.
//
// On a board with no PCM output the host never drains, mpos_audio_wanted()
// stays false and FX_VoiceAvailable() (fx_man.c) refuses every sound, so the
// engine loads, decodes and mixes nothing at all.

#include <stdint.h>
#include <string.h>

#include "duke_audio.h"
#include "duke_platform.h"
#include "fx_man.h"
#include "music.h"
#include "oplplayer.h"
#include "SDL_audio.h"

#define MPOS_AUDIO_RATE 11025
#define MPOS_AUDIO_RING 8192  /* samples, ~740 ms at 11025 Hz */
#define MPOS_AUDIO_MAX_MS 250 /* a stalled frame does not dump seconds of PCM */
#define MPOS_MUSIC_CHUNK 256  /* stereo frames rendered per OPL call */

/* int16 samples; a power of two, indexed with a mask. */
static int16_t s_ring[MPOS_AUDIO_RING];
static volatile uint32_t s_head; /* written by the engine task */
static volatile uint32_t s_tail; /* written by the MicroPython task */
static volatile int s_wanted;    /* the host has pulled audio at least once */

static void (*s_callback)(void *userdata, Uint8 *stream, int len);
static void *s_userdata;
static uint32_t s_last_ms;
static int s_clocked;

/* The OPL player renders stereo; the ring is mono like the engine's mixer.
 * Both channels carry the same signal, so either one is the mix contribution. */
static int16_t s_music[MPOS_MUSIC_CHUNK * 2];

/* A song requested before the first drain; started from mpos_audio_produce()
 * once the host has shown it wants audio. Melodies are short and the engine
 * passes a pointer to its own table, so the name is copied. */
static char s_pending_music[16];

void mpos_audio_reset(void) {
    s_head = 0;
    s_tail = 0;
    s_wanted = 0;
    s_clocked = 0;
    s_callback = NULL;
    s_userdata = NULL;
    s_pending_music[0] = '\0';
}

void mpos_audio_defer_music(const char *name) {
    if (name == NULL) {
        s_pending_music[0] = '\0';
        return;
    }
    int i = 0;
    for (; name[i] != '\0' && i < (int)sizeof(s_pending_music) - 1; i++) {
        s_pending_music[i] = name[i];
    }
    s_pending_music[i] = '\0';
}

int mpos_audio_wanted(void) {
    return s_wanted;
}

void mpos_audio_stop(void) {
    // Release the voices, the decoded ADPCM samples and the current song into
    // the engine's heap while it is still the heap they came from. A natmod
    // relaunch resets that heap, and freeing the old pointers afterwards
    // corrupts the new one.
    MUSIC_Shutdown();
    FX_Shutdown();
    mpos_audio_reset();
}

/* -- the engine side -------------------------------------------------------- */

void mpos_audio_produce(void) {
    if (s_callback == NULL) {
        return;
    }
    const uint32_t now = duke_platform_ticks();
    if (!s_clocked) {
        s_clocked = 1;
        s_last_ms = now;
        return;
    }
    uint32_t elapsed = now - s_last_ms;
    s_last_ms = now;
    if (!s_wanted || elapsed == 0) {
        return;
    }
    if (s_pending_music[0] != '\0') {
        char name[sizeof(s_pending_music)];
        memcpy(name, s_pending_music, sizeof(name));
        s_pending_music[0] = '\0';
        PlayMusic(name);
    }
    if (elapsed > MPOS_AUDIO_MAX_MS) {
        elapsed = MPOS_AUDIO_MAX_MS;
    }
    int frames = (int)((elapsed * MPOS_AUDIO_RATE) / 1000u);
    int space = MPOS_AUDIO_RING - (int)(s_head - s_tail);
    if (frames > space) {
        frames = space;
    }
    while (frames > 0) {
        const uint32_t head = s_head;
        const int index = (int)(head & (MPOS_AUDIO_RING - 1));
        int count = MPOS_AUDIO_RING - index;
        if (count > frames) {
            count = frames;
        }
        s_callback(s_userdata, (Uint8 *)(s_ring + index), count * 2);
        if (MUSIC_SongPlaying()) {
            /* Add the OPL synth's output to the effects the callback just
             * mixed, in the same samples, so the two stay in step. */
            int done = 0;
            while (done < count) {
                int chunk = count - done;
                if (chunk > MPOS_MUSIC_CHUNK) {
                    chunk = MPOS_MUSIC_CHUNK;
                }
                opl_synth_player.render(s_music, (unsigned int)chunk);
                for (int i = 0; i < chunk; i++) {
                    int value = s_ring[index + done + i] + s_music[i * 2];
                    if (value > 32767) {
                        value = 32767;
                    } else if (value < -32768) {
                        value = -32768;
                    }
                    s_ring[index + done + i] = (int16_t)value;
                }
                done += chunk;
            }
        }
        __sync_synchronize();
        s_head = head + (uint32_t)count;
        frames -= count;
    }
}

/* -- the MicroPython side --------------------------------------------------- */

int mpos_audio_drain(int16_t *dst, int frames) {
    if (dst == NULL || frames <= 0) {
        return 0;
    }
    s_wanted = 1;
    const uint32_t head = s_head;
    const uint32_t tail = s_tail;
    int available = (int)(head - tail);
    if (available > frames) {
        available = frames;
    }
    const int index = (int)(tail & (MPOS_AUDIO_RING - 1));
    int first = MPOS_AUDIO_RING - index;
    if (first > available) {
        first = available;
    }
    if (first > 0) {
        memcpy(dst, s_ring + index, (size_t)first * sizeof(int16_t));
    }
    if (available > first) {
        memcpy(dst + first, s_ring,
               (size_t)(available - first) * sizeof(int16_t));
    }
    if (available < frames) {
        memset(dst + available, 0,
               (size_t)(frames - available) * sizeof(int16_t));
    }
    __sync_synchronize();
    s_tail = tail + (uint32_t)available;
    return available;
}

/* -- SDL's audio device, as dsl.c asks for it ------------------------------- */

int SDL_OpenAudio(SDL_AudioSpec *desired, SDL_AudioSpec *obtained) {
    if (desired == NULL || desired->callback == NULL) {
        return -1;
    }
    s_callback = desired->callback;
    s_userdata = desired->userdata;
    s_clocked = 0;
    if (obtained != NULL) {
        *obtained = *desired;
    }
    return 0;
}

void SDL_PauseAudio(int pause_on) { (void)pause_on; }

void SDL_CloseAudio(void) {
    // The engine's ShutDown() frees the mixer's buffers through this call (a
    // menu Quit runs it inside the frame). Drop the callback with them:
    // mpos_audio_produce() runs after the frame and must not re-enter a
    // freed mixer.
    s_callback = NULL;
    s_userdata = NULL;
    s_clocked = 0;
}
void set_overclock_safe(int level) { (void)level; }
