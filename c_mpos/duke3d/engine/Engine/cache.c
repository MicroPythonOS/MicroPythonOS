/*
 * "Build Engine & Tools" Copyright (c) 1993-1997 Ken Silverman
 * Ken Silverman's official web site: "http://www.advsys.net/ken"
 * See the included license file "BUILDLIC.TXT" for license info.
 * This file has been modified from Ken Silverman's original release
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <fcntl.h>

#include <sys/types.h>
#include <sys/stat.h>
#include <inttypes.h>

#include "platform.h"
#include "display.h"

#include "fixedPoint_math.h"
#include "cache.h"
#include "build.h"

#include <rg_system.h>
#include "cvar_defs.h"

#include "types.h"

#include "esp_attr.h"

/*
 *   This module keeps track of a standard linear cacheing system.
 *   To use this module, here's all you need to do:
 *
 *   Step 1: Allocate a nice BIG buffer, like from 1MB-4MB and
 *           Call initcache(int32_t cachestart, int32_t cachesize) where
 *
 *              cachestart = (int32_t )(pointer to start of BIG buffer)
 *              cachesize = length of BIG buffer
 *
 *   Step 2: Call allocache(int32_t *bufptr, int32_t bufsiz, uint8_t  *lockptr)
 *              whenever you need to allocate a buffer, where:
 *
 *              *bufptr = pointer to 4-byte pointer to buffer
 *                 Confused?  Using this method, cache2d can remove
 *                 previously allocated things from the cache safely by
 *                 setting the 4-byte pointer to 0.
 *              bufsiz = number of bytes to allocate
 *              *lockptr = pointer to locking uint8_t  which tells whether
 *                 the region can be removed or not.  If *lockptr = 0 then
 *                 the region is not locked else its locked.
 *
 *   Step 3: If you need to remove everything from the cache, or every
 *           unlocked item from the cache, you can call uninitcache();
 *              Call uninitcache(0) to remove all unlocked items, or
 *              Call uninitcache(1) to remove everything.
 *           After calling uninitcache, it is still ok to call allocache
 *           without first calling initcache.
 */

#ifdef CONFIG_IDF_TARGET_ESP32
#define MAXCACHEOBJECTS 4096
#else
#define MAXCACHEOBJECTS 20000
#endif

static int32_t cachesize = 0;
int32_t cachecount = 0;
uint8_t  zerochar = 0;
uint8_t* cachestart = NULL;
int32_t cacnum = 0, agecount = 0;

/* Diagnostics: the tile-cache profile is only actionable if it says how often
 * the allocator had to take blocks away from the renderer, and how much. */
int cache_evictions = 0;
int cache_evicted_bytes = 0;
int cache_alloc_failures = 0;

int32_t cache_size_bytes(void)
{
    return cachesize;
}

typedef struct { 
    uint8_t** hand;
    int32_t leng;
    uint8_t  *lock; } 
cactype;

EXT_RAM_BSS_ATTR cactype cac[MAXCACHEOBJECTS];
EXT_RAM_BSS_ATTR int32_t lockrecip[200];

void cache_usage(int32_t *used, int32_t *free_bytes, int32_t *largest_free)
{
    int32_t u = 0, f = 0, largest = 0, run = 0, i;
    for (i = 0; i < cacnum; i++)
    {
        if (cac[i].lock != NULL && *cac[i].lock == 0) {
            f += cac[i].leng;
            run += cac[i].leng;
            if (run > largest) largest = run;
        } else {
            u += cac[i].leng;
            run = 0;
        }
    }
    if (used != NULL) *used = u;
    if (free_bytes != NULL) *free_bytes = f;
    if (largest_free != NULL) *largest_free = largest;
}

// TC game directory
char  game_dir[512] = { RG_BASE_PATH_ROMS "/duke3d" };

void initcache(uint8_t* dacachestart, int32_t dacachesize)
{
	printf("Initcache: %"PRId32" bytes, at: %p (aligned: %d)\n",dacachesize, dacachestart, ((uintptr_t)dacachestart % 16 == 0));
	int32_t i;

	for(i=1;i<200;i++) lockrecip[i] = (1<<28)/(200-i);

	cachestart = dacachestart;
	cachesize = dacachesize;

	cac[0].leng = cachesize;
	cac[0].lock = &zerochar;
	cacnum = 1;
}

/* Is this pointer (and the whole block) inside the tile cache? A stale
 * handle that points somewhere else must never be memset through: the write
 * lands in the engine's globals and the next draw faults on the wreckage. */
int cache_contains(uint8_t *ptr, int32_t size)
{
    if (ptr == NULL || size <= 0) return 0;
    return ptr >= cachestart && ptr + size <= cachestart + cachesize;
}

void allocache (uint8_t** newhandle, int32_t newbytes, uint8_t  *newlockptr)
{
	int32_t i, z, zz, bestz=0, daval, bestval, besto=0, o1, o2, sucklen, suckz;
	int attempt;

    /* On failure this leaves *newhandle NULL. Callers (loadtile) then give
     * the tile a 1x1 transparent stand-in, so a full cache costs one
     * invisible texture instead of the whole frame or the app. */
    *newhandle = NULL;

	newbytes = (newbytes + 15) & ~15; // Align size to 16 bytes

	if ((uint32_t)newbytes > (uint32_t)cachesize)
	{
		static int too_big_logged;
		if (too_big_logged < 4) {
			too_big_logged++;
			RG_LOGW("allocache: %d bytes do not fit a %d byte cache; using a fallback tile",
			        (int)newbytes, (int)cachesize);
		}
		cache_alloc_failures++;
		return;
	}

	if (*newlockptr == 0)
	{
		RG_LOGW("allocache: called with a lock of 0");
		return;
	}

		/* Find best place; if every block is locked, clear the stale locks
		 * once and look again. */
	bestval = 0x7fffffff;
	for (attempt = 0; attempt < 2; attempt++)
	{
		bestval = 0x7fffffff; o1 = cachesize;
		for(z=cacnum-1;z>=0;z--)
		{
			o1 -= cac[z].leng;
			o2 = o1+newbytes; if (o2 > cachesize) continue;

			daval = 0;
			for(i=o1,zz=z;i<o2;i+=cac[zz++].leng)
			{
				if (*cac[zz].lock == 0) continue;
				if (*cac[zz].lock >= 200) { daval = 0x7fffffff; break; }
				daval += (int32_t ) mulscale32(cac[zz].leng+65536,lockrecip[*cac[zz].lock]);
				if (daval >= bestval) break;
			}
			if (daval < bestval)
			{
				bestval = daval; besto = o1; bestz = z;
				if (bestval == 0) break;
			}
		}
		if (bestval != 0x7fffffff) break;
		if (attempt == 1) break;

		{
			int unlocked = 0;
			for (z = 0; z < cacnum; z++)
			{
				if (cac[z].lock != NULL && *cac[z].lock > 0 && *cac[z].lock < 200)
				{
					*cac[z].lock = 0;
					unlocked++;
				}
			}
			if (unlocked == 0) break;
			RG_LOGW("allocache: cache was fully locked, unlocked %d stale blocks for %d bytes",
			        unlocked, (int)newbytes);
		}
	}

	if (bestval == 0x7fffffff) {
		static int locked_logged;
		if (locked_logged < 4) {
			locked_logged++;
			RG_LOGW("allocache: no evictable block for %d bytes (cache %d); using a fallback tile",
			        (int)newbytes, (int)cachesize);
		}
		cache_alloc_failures++;
		return;
	}

		/* Suck things out */
	for(sucklen=-newbytes,suckz=bestz;sucklen<0;sucklen+=cac[suckz++].leng)
    {
        if (suckz >= cacnum) {
            RG_LOGE("allocache: suckz (%"PRId32") >= cacnum (%"PRId32")!", suckz, cacnum);
            break;
        }
		if (*cac[suckz].lock) {
            if (cac[suckz].hand == NULL) {
                RG_LOGE("allocache: block %"PRId32 " has lock but hand is NULL!", suckz);
            } else {
                *cac[suckz].hand = 0;
            }
            cache_evictions++;
            cache_evicted_bytes += cac[suckz].leng;
        }
    }

		/* Remove all blocks except 1 */
	suckz -= (bestz+1); cacnum -= suckz;
	copybufbyte(&cac[bestz+suckz],&cac[bestz],(cacnum-bestz)*sizeof(cactype));
	cac[bestz].hand = newhandle;
    *newhandle = cachestart+besto;
	cac[bestz].leng = newbytes;
	cac[bestz].lock = newlockptr;
	cachecount++;

		/* Add new empty block if necessary. If the object table is full the
		 * allocation itself stands; only the free tail is lost. */
	if (sucklen <= 0) return;

	bestz++;
	if (bestz == cacnum)
	{
		if (cacnum + 1 > MAXCACHEOBJECTS) {
			RG_LOGW("allocache: object table full, dropping the free tail");
			return;
		}
		cacnum++;
		cac[bestz].leng = sucklen;
		cac[bestz].lock = &zerochar;
		return;
	}

	if (*cac[bestz].lock == 0) { cac[bestz].leng += sucklen; return; }

	if (cacnum + 1 > MAXCACHEOBJECTS) {
		RG_LOGW("allocache: object table full, dropping the free tail");
		return;
	}
	cacnum++;
	for(z=cacnum-1;z>bestz;z--) cac[z] = cac[z-1];
	cac[bestz].leng = sucklen;
	cac[bestz].lock = &zerochar;
}

void suckcache (int32_t *suckptr)
{
	int32_t i;

		/* Can't exit early, because invalid pointer might be same even though lock = 0 */
	for(i=0;i<cacnum;i++)
		if ((int32_t )(*cac[i].hand) == (int32_t )suckptr)
		{
			if (*cac[i].lock) *cac[i].hand = 0;
			cac[i].lock = &zerochar;
			cac[i].hand = 0;

				/* Combine empty blocks */
			if ((i > 0) && (*cac[i-1].lock == 0))
			{
				cac[i-1].leng += cac[i].leng;
				cacnum--; copybuf(&cac[i+1],&cac[i],(cacnum-i)*sizeof(cactype));
			}
			else if ((i < cacnum-1) && (*cac[i+1].lock == 0))
			{
				cac[i+1].leng += cac[i].leng;
				cacnum--; copybuf(&cac[i+1],&cac[i],(cacnum-i)*sizeof(cactype));
			}
		}
}

IRAM_ATTR void agecache(void)
{
	int32_t cnt;
	uint8_t  ch;

	if (agecount >= cacnum) agecount = cacnum-1;
	assert(agecount >= 0);

	for(cnt=(cacnum>>4);cnt>=0;cnt--)
	{
		ch = (*cac[agecount].lock);
		if (((ch-2)&255) < 198)
			(*cac[agecount].lock) = (uint8_t ) (ch-1);

		agecount--; if (agecount < 0) agecount = cacnum-1;
	}
}

void reportandexit(char  *errormessage)
{
	int32_t i, j;

	printf("Cachesize = %"PRId32"\n",cachesize);
	printf("Cacnum = %"PRId32"\n",cacnum);
	printf("ERROR: %s",errormessage);
	j = 0;
	for(i=0;i<cacnum;i++)
	{
		if(cac[i].hand != NULL)
		{
			// printf("%"PRId32"- ptr: %p, leng: %"PRId32", lock: %d\n", i, *cac[i].hand, cac[i].leng, *cac[i].lock);
			j += cac[i].leng;
		}
	}
	printf("Cache length sum = %"PRId32"\n",j);
    RG_PANIC(errormessage);
}

