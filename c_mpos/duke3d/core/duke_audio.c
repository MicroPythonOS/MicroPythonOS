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
#include "SDL_audio.h"

#define MPOS_AUDIO_RATE 11025
#define MPOS_AUDIO_RING 8192  /* samples, ~740 ms at 11025 Hz */
#define MPOS_AUDIO_MAX_MS 250 /* a stalled frame does not dump seconds of PCM */

/* int16 samples; a power of two, indexed with a mask. */
static int16_t s_ring[MPOS_AUDIO_RING];
static volatile uint32_t s_head; /* written by the engine task */
static volatile uint32_t s_tail; /* written by the MicroPython task */
static volatile int s_wanted;    /* the host has pulled audio at least once */

static void (*s_callback)(void *userdata, Uint8 *stream, int len);
static void *s_userdata;
static uint32_t s_last_ms;
static int s_clocked;

void mpos_audio_reset(void) {
    s_head = 0;
    s_tail = 0;
    s_wanted = 0;
    s_clocked = 0;
    s_callback = NULL;
    s_userdata = NULL;
}

int mpos_audio_wanted(void) {
    return s_wanted;
}

void mpos_audio_stop(void) {
    // Release the voices and the decoded ADPCM samples into the engine's heap
    // while it is still the heap they came from. A natmod relaunch resets that
    // heap, and freeing the old pointers afterwards corrupts the new one.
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

/* -- music is the next step ------------------------------------------------- */
/* The engine asks for these from its menus and from sounds.c even while
 * MusicDevice is NumSoundCards; they stay silent until the OPL player is
 * ported (see the audio plan). */

char *MUSIC_ErrorString(int ErrorNumber) {
    (void)ErrorNumber;
    return (char *)"no music device";
}
int MUSIC_Init(int SoundCard, int Address) {
    (void)SoundCard; (void)Address;
    return MUSIC_Ok;
}
int MUSIC_Shutdown(void) { return MUSIC_Ok; }
void MUSIC_SetMaxFMMidiChannel(int channel) { (void)channel; }
void MUSIC_SetVolume(int volume) { (void)volume; }
void MUSIC_SetMidiChannelVolume(int channel, int volume) {
    (void)channel; (void)volume;
}
void MUSIC_ResetMidiChannelVolumes(void) {}
int MUSIC_GetVolume(void) { return 0; }
void MUSIC_SetLoopFlag(int loopflag) { (void)loopflag; }
int MUSIC_SongPlaying(void) { return 0; }
void MUSIC_Continue(void) {}
void MUSIC_Pause(void) {}
int MUSIC_StopSong(void) { return MUSIC_Ok; }
int MUSIC_PlaySong(char *songData, int loopflag) {
    (void)songData; (void)loopflag;
    return MUSIC_Ok;
}
void MUSIC_SetContext(int context) { (void)context; }
int MUSIC_GetContext(void) { return 0; }
void MUSIC_SetSongTick(uint32_t PositionInTicks) { (void)PositionInTicks; }
void MUSIC_SetSongTime(uint32_t milliseconds) { (void)milliseconds; }
void MUSIC_SetSongPosition(int measure, int beat, int tick) {
    (void)measure; (void)beat; (void)tick;
}
void MUSIC_GetSongPosition(songposition *pos) { (void)pos; }
void MUSIC_GetSongLength(songposition *pos) { (void)pos; }
int MUSIC_FadeVolume(int tovolume, int milliseconds) {
    (void)tovolume; (void)milliseconds; return MUSIC_Ok;
}
int MUSIC_FadeActive(void) { return 0; }
void MUSIC_StopFade(void) {}
void MUSIC_RerouteMidiChannel(int channel,
                              int (*function)(int event, int c1, int c2)) {
    (void)channel; (void)function;
}
void MUSIC_RegisterTimbreBank(unsigned char *timbres) { (void)timbres; }
void PlayMusic(char *filename) { (void)filename; }
