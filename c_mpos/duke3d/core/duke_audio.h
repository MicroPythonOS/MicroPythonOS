#ifndef MPOS_DUKE_AUDIO_H
#define MPOS_DUKE_AUDIO_H

#include <stdint.h>

/* The engine task fills a PCM ring; the MicroPython task drains it. There is
 * no shared mixer state: the voices, the sample pointers and the engine's
 * completion callbacks all stay on the engine's own thread. */
void mpos_audio_produce(void);
int mpos_audio_drain(int16_t *dst, int frames);
void mpos_audio_reset(void);
/* Shut the engine's mixer down while its heap blocks are still valid; a
 * relaunch in the same process resets the heap, so the previous session's
 * voices and their decoded samples must be released before that. */
void mpos_audio_stop(void);

/* True once the host has pulled audio at least once. FX_VoiceAvailable() uses
 * it to refuse every sound before that, so a board with no PCM output never
 * loads or decodes a sample. */
int mpos_audio_wanted(void);

/* The engine asks for a level's song as the level loads, before the host has
 * pulled audio for the first time. Hold the name until the ring is drained,
 * then start it on the engine task from mpos_audio_produce(): starting it
 * directly would allocate and parse a song on a board that has no sink. */
void mpos_audio_defer_music(const char *name);

#endif
