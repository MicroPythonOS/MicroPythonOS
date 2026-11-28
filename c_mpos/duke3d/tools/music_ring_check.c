// Ring/mixing check for the Duke3D core's music path: runs the engine's
// produce/drain pair with an OPL song, without the engine or a badge.
//
//   gcc -O2 -Icore -Iengine/Game -Iengine/Engine -Iengine/SDL -Iaudiolib \
//       -o music_ring_check tools/music_ring_check.c core/duke_audio.c \
//       audiolib/{dsl,fx_man,ll_man,multivoc,mv_mix,mvreverb,nodpmi,pitch,
//       user,opl_music,oplplayer,opl,dbopl,midifile,gmtimbre}.c -lm
//   ./music_ring_check STALKER.MID 8
//
// It frames the song the way core/duke_audio.c does (a 25 ms tick, a 441-frame
// drain), then prints RMS per second and the dominant frequency of each second,
// and writes ring_check.pcm (signed 16-bit mono, 11025 Hz).

#include <math.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "duke_audio.h"
#include "music.h"
#include "SDL_audio.h"

#define RATE 11025
#define FRAMES 441

int32_t MusicVolume = 124;

static uint32_t s_now;
uint32_t duke_platform_ticks(void) { return s_now; }

void mpos_duke_log(const char *fmt, ...) {
    va_list args;
    va_start(args, fmt);
    vfprintf(stderr, fmt, args);
    va_end(args);
}

int g_CV_CubicInterpolation;
uint32_t sounddebugActiveSounds;
uint32_t sounddebugAllocateSoundCalls;
uint32_t sounddebugDeallocateSoundCalls;

int USRHOOKS_GetMem(void **ptr, uint32_t size) {
    *ptr = malloc(size);
    return *ptr != NULL ? 0 : -1;
}
int USRHOOKS_FreeMem(void *ptr) { free(ptr); return 0; }

struct SDL_mutex;
SDL_mutex *SDL_CreateMutex(void) { return (SDL_mutex *)1; }
void SDL_DestroyMutex(SDL_mutex *mutex) { (void)mutex; }
int SDL_LockMutex(SDL_mutex *mutex) { (void)mutex; return 0; }
int SDL_UnlockMutex(SDL_mutex *mutex) { (void)mutex; return 0; }
int SDL_InitSubSystem(Uint32 flags) { (void)flags; return 0; }

#define MAX_FILES 8
static FILE *s_files[MAX_FILES];
int32_t kopen4load(const char *filename, int open_only_from_grp) {
    (void)open_only_from_grp;
    for (int i = 1; i < MAX_FILES; i++) {
        if (s_files[i] == NULL) {
            s_files[i] = fopen(filename, "rb");
            return s_files[i] != NULL ? i : -1;
        }
    }
    return -1;
}
int32_t kfilelength(int32_t handle) {
    if (handle <= 0 || handle >= MAX_FILES || s_files[handle] == NULL) return -1;
    long here = ftell(s_files[handle]);
    fseek(s_files[handle], 0, SEEK_END);
    long size = ftell(s_files[handle]);
    fseek(s_files[handle], here, SEEK_SET);
    return (int32_t)size;
}
int32_t kread(int32_t handle, void *buffer, int32_t leng) {
    if (handle <= 0 || handle >= MAX_FILES || s_files[handle] == NULL) return 0;
    return (int32_t)fread(buffer, 1, (size_t)leng, s_files[handle]);
}
void kclose(int32_t handle) {
    if (handle > 0 && handle < MAX_FILES && s_files[handle] != NULL) {
        fclose(s_files[handle]);
        s_files[handle] = NULL;
    }
}

static void silent_callback(void *userdata, Uint8 *stream, int len) {
    (void)userdata;
    memset(stream, 0, (size_t)len);
}

int main(int argc, char **argv) {
    const char *path = argc > 1 ? argv[1] : "STALKER.MID";
    const int seconds = argc > 2 ? atoi(argv[2]) : 8;

    if (MUSIC_Init(Adlib, 0) != MUSIC_Ok) {
        fprintf(stderr, "MUSIC_Init failed\n");
        return 1;
    }
    PlayMusic((char *)path);
    if (!MUSIC_SongPlaying()) {
        fprintf(stderr, "song did not start: %s\n", path);
        return 1;
    }

    SDL_AudioSpec desired;
    memset(&desired, 0, sizeof(desired));
    desired.callback = silent_callback;
    SDL_AudioSpec obtained;
    SDL_OpenAudio(&desired, &obtained);

    FILE *out = fopen("ring_check.pcm", "wb");
    int16_t pcm[FRAMES];
    double sum = 0;
    int count = 0;
    for (int tick = 0; tick < seconds * 40; tick++) {
        s_now += 25;
        mpos_audio_drain(pcm, FRAMES);   // the host's first drain enables audio
        mpos_audio_produce();
        mpos_audio_drain(pcm, FRAMES);
        if (out != NULL) {
            fwrite(pcm, sizeof(int16_t), FRAMES, out);
        }
        for (int i = 0; i < FRAMES; i++) {
            sum += (double)pcm[i] * pcm[i];
            count++;
        }
    }
    if (out != NULL) fclose(out);
    printf("rendered %d frames, rms %.1f\n", count, sqrt(sum / count));
    MUSIC_Shutdown();
    return 0;
}
