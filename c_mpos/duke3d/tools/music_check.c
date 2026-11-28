// Music check for the Duke3D core: runs the engine's OPL player on a MIDI
// file from the GRP, without the engine or a badge.
//
//   gcc -O2 -Icore -Iengine/Game -Iengine/SDL -Iaudiolib -o music_check \
//       tools/music_check.c audiolib/{opl_music,oplplayer,opl,dbopl,midifile,
//       gmtimbre}.c
//   ./music_check WATRWLD1.MID 5
//
// It feeds the song through MUSIC_Init/PlayMusic exactly as the engine does,
// renders stereo PCM the way core/duke_audio.c drains it, and prints the RMS
// and the first non-silent sample. The rendered audio goes to music_check.pcm
// (signed 16-bit stereo, 11025 Hz) for an independent decoder to compare.

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>
#include <math.h>

#include "music.h"
#include "oplplayer.h"
#include "duke3d.h"

#define RATE 11025

/* PlayMusic applies the engine's music volume; this is its config default. */
int32_t MusicVolume = 124;

void mpos_duke_log(const char *fmt, ...) {
    va_list args;
    va_start(args, fmt);
    vfprintf(stderr, fmt, args);
    va_end(args);
}

/* The engine reads its songs from the GRP through these; here they are a
 * plain file opened by path. */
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
    if (handle <= 0 || handle >= MAX_FILES || s_files[handle] == NULL) {
        return -1;
    }
    long here = ftell(s_files[handle]);
    fseek(s_files[handle], 0, SEEK_END);
    long size = ftell(s_files[handle]);
    fseek(s_files[handle], here, SEEK_SET);
    return (int32_t)size;
}

int32_t kread(int32_t handle, void *buffer, int32_t leng) {
    if (handle <= 0 || handle >= MAX_FILES || s_files[handle] == NULL) {
        return 0;
    }
    return (int32_t)fread(buffer, 1, (size_t)leng, s_files[handle]);
}

void kclose(int32_t handle) {
    if (handle > 0 && handle < MAX_FILES && s_files[handle] != NULL) {
        fclose(s_files[handle]);
        s_files[handle] = NULL;
    }
}

int main(int argc, char **argv) {
    const char *path = argc > 1 ? argv[1] : "WATRWLD1.MID";
    const int seconds = argc > 2 ? atoi(argv[2]) : 5;

    if (MUSIC_Init(Adlib, 0) != MUSIC_Ok) {
        fprintf(stderr, "MUSIC_Init failed\n");
        return 1;
    }
    PlayMusic((char *)path);
    if (!MUSIC_SongPlaying()) {
        fprintf(stderr, "song did not start: %s\n", path);
        return 1;
    }

    const int total = seconds * RATE;
    int16_t *pcm = malloc((size_t)total * 2 * sizeof(int16_t));
    if (pcm == NULL) {
        return 1;
    }
    int first = -1;
    for (int done = 0; done < total; done += 256) {
        int chunk = total - done;
        if (chunk > 256) {
            chunk = 256;
        }
        opl_synth_player.render(pcm + done * 2, (unsigned int)chunk);
    }
    double sum = 0.0;
    int peak = 0;
    for (int i = 0; i < total * 2; i++) {
        int value = pcm[i];
        if (value != 0 && first < 0) {
            first = i;
        }
        if (value > peak) {
            peak = value;
        } else if (-value > peak) {
            peak = -value;
        }
        sum += (double)value * (double)value;
    }
    FILE *out = fopen("music_check.pcm", "wb");
    if (out != NULL) {
        fwrite(pcm, sizeof(int16_t), (size_t)total * 2, out);
        fclose(out);
    }
    printf("rendered %d frames, rms %.1f, peak %d, first non-zero at %d\n",
           total, sqrt(sum / (total * 2)), peak, first);
    free(pcm);
    MUSIC_Shutdown();
    return 0;
}
