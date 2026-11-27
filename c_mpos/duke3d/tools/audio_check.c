// Mixer check for the Duke3D core: runs audiolib's sound effects without the
// engine or a badge.
//
//   gcc -O2 -Icore -Iengine/Game -Iengine/SDL -Iaudiolib -o audio_check \
//       tools/audio_check.c core/duke_audio.c audiolib/{dsl,fx_man,ll_man,
//       multivoc,mv_mix,mvreverb,nodpmi,pitch,user}.c
//   ./audio_check PISTOL.WAV out.pcm 2
//
// It feeds one WAV (a GRP lump, extracted with the GRP index) through
// FX_PlayWAV3D and drains the PCM ring like the host does, then prints the RMS
// and the number of completion callbacks. The rendered audio goes to out.pcm
// (signed 16-bit mono, 11025 Hz) for an independent decoder to compare.

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "duke_audio.h"
#include "fx_man.h"
#include "SDL_audio.h"
#include "SDL_video.h"

/* The test owns the clock and the few engine globals audiolib reads. */
static uint32_t s_now;
uint32_t duke_platform_ticks(void) { return s_now; }
int g_CV_CubicInterpolation;
uint32_t sounddebugActiveSounds;
uint32_t sounddebugAllocateSoundCalls;
uint32_t sounddebugDeallocateSoundCalls;

int USRHOOKS_GetMem(void **ptr, uint32_t size) {
    *ptr = malloc(size);
    return *ptr != NULL ? 0 : -1;
}
int USRHOOKS_FreeMem(void *ptr) {
    free(ptr);
    return 0;
}

struct SDL_mutex;
SDL_mutex *SDL_CreateMutex(void) { return (SDL_mutex *)1; }
void SDL_DestroyMutex(SDL_mutex *mutex) { (void)mutex; }
int SDL_LockMutex(SDL_mutex *mutex) { (void)mutex; return 0; }
int SDL_UnlockMutex(SDL_mutex *mutex) { (void)mutex; return 0; }
int SDL_InitSubSystem(Uint32 flags) { (void)flags; return 0; }

static unsigned s_callbacks;
static uint32_t s_last_value;

static void finished(int32_t value) {
    s_callbacks++;
    s_last_value = (uint32_t)value;
}

static uint8_t *read_file(const char *path, size_t *size) {
    FILE *file = fopen(path, "rb");
    if (file == NULL) {
        return NULL;
    }
    fseek(file, 0, SEEK_END);
    long length = ftell(file);
    fseek(file, 0, SEEK_SET);
    uint8_t *data = malloc((size_t)length);
    if (data == NULL || fread(data, 1, (size_t)length, file) != (size_t)length) {
        free(data);
        fclose(file);
        return NULL;
    }
    fclose(file);
    *size = (size_t)length;
    return data;
}

int main(int argc, char **argv) {
    const char *wav_path = argc > 1 ? argv[1] : "PISTOL.WAV";
    const char *pcm_path = argc > 2 ? argv[2] : "audio_check.pcm";
    const int seconds = argc > 3 ? atoi(argv[3]) : 2;

    size_t wav_size = 0;
    uint8_t *wav = read_file(wav_path, &wav_size);
    if (wav == NULL) {
        fprintf(stderr, "cannot read %s\n", wav_path);
        return 1;
    }

    s_now = 1000;
    mpos_audio_reset();
    int status = FX_Init(SoundScape, 16, 1, 16, 11025);
    printf("FX_Init -> %d\n", status);
    FX_SetCallBack(finished);

    int16_t sink[2048];
    /* The first drain is what tells the core a host exists. */
    if (FX_VoiceAvailable(100) != 0) {
        fprintf(stderr, "gate leaked: audio available before the first drain\n");
        return 1;
    }
    mpos_audio_drain(sink, 512);
    if (FX_VoiceAvailable(100) == 0) {
        fprintf(stderr, "gate stuck: audio unavailable after the first drain\n");
        return 1;
    }

    const int handle = FX_PlayWAV3D(wav, 0, 0, 105, 200, 0xcafe);
    printf("FX_PlayWAV3D -> %d\n", handle);
    if (handle <= FX_Ok) {
        fprintf(stderr, "the mixer refused the sample\n");
        return 1;
    }

    FILE *out = fopen(pcm_path, "wb");
    if (out == NULL) {
        fprintf(stderr, "cannot write %s\n", pcm_path);
        return 1;
    }
    int64_t energy = 0;
    long written = 0;
    for (int i = 0; i < seconds * 30; i++) {
        s_now += 33;
        mpos_audio_produce();
        int frames = mpos_audio_drain(sink, 363);
        for (int j = 0; j < frames; j++) {
            energy += (int64_t)sink[j] * sink[j];
        }
        fwrite(sink, sizeof(int16_t), (size_t)frames, out);
        written += frames;
    }
    fclose(out);
    double rms = written ? __builtin_sqrt((double)energy / (double)written) : 0.0;
    printf("samples %ld, rms %.1f, callbacks %u (value 0x%x)\n", written, rms,
           s_callbacks, (unsigned)s_last_value);

    FX_Shutdown();
    free(wav);
    if (rms < 100.0) {
        fprintf(stderr, "output is silent\n");
        return 1;
    }
    if (s_callbacks == 0 || s_last_value != 0xcafe) {
        fprintf(stderr, "the completion callback did not run\n");
        return 1;
    }
    return 0;
}
