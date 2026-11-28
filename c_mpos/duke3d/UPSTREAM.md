# Upstream: off-screen tile views overflow the screen tables (ESP32 profile)

Status: **the death view was fixed upstream in `9c46dd9e`; the remaining
bounds are proposed in
[DynaMight1124/retro-go#31](https://github.com/DynaMight1124/retro-go/pull/31).**
Upstream tree: `/home/user/sources/DukeNano3D/retro-go-for-DukeNano3D/duke3d-go`
(the DukeNano3D fork of Chocolate Duke3D / BUILD).

## What breaks

Duke draws a few things into a **tile**, not the screen:

* the security camera's monitor (`xyzmirror()` in `Game/premap.c`, a
  `VIEWSCREEN` sprite — 96x96);
* the screen-tilt view used while the player is dead (`Game/game.c`,
  `displayrooms()` — 200x320 upright, **320x320** once tilted);
* the save thumbnail (100x160).

They all call `setviewtotile()`, which sets the view from the **tile's**
dimensions:

```c
void setviewtotile(short tilenume, int32_t tileWidth, int32_t tileHeight) {
    ...
    setview(0,0,tileHeight-1,tileWidth-1);   // x extent = tileHeight, y = tileWidth
    ...
    for (i=0; i<=tileWidth; i++) { ylookup[i] = j; j += tileHeight; }
}
```

On the ESP32 profile (`components/duke3d/Engine/build.h`) `MAXXDIM` is **320**
and `MAXYDIM` was **240** until `9c46dd9e` raised it to `INTERNAL_RES_W`
(320). The renderer's tables are:

* `ylookup` is `int32_t ylookup[MAXYDIM+1]` (321 entries now, 241 before);
* `lastx` is `int32_t lastx[MAXYDIM]` (320 entries now, 240 before);
* `uwall`/`dwall`/`swal`/`lwal`/`swplc`/`lplc`/`uplc`/`dplc`/`umost`/`dmost`
  are `[MAXXDIM+1]` (321 entries).

With `MAXYDIM` at 240 the 320-row tilt view wrote 80 entries past both tables:

1. `setviewtotile()` writes `ylookup[241..320]`, which lands in
   `numpages`/`ydim`/`xdim`/`tsprite` (the symbols immediately after
   `ylookup`), corrupting the renderer's view size;
2. `setviewback()` rebuilds `ylookup` up to `max(bakxsiz)` (`bakxsiz` is
   `max(xdimen, tileWidth)`, 320 for the tilt view), repeating the overflow;
3. `drawalls()` stores `lastx[y2++]` for `y2` up to the view height (`dmost`
   is `windowy2+1`), so the 320-row view wrote 80 entries past `lastx` into
   `globalhoriz`/`horizycent`/`horizlookup2`;
4. the next ordinary frame reads the corrupted tables: `hline()` indexes
   `horizlookup2` out of range, `hlineasm4()` gets a garbage texture pointer,
   and `setaspect()` divides by a zeroed `xdim`.

On the badge that looked like four different crashes from one overflow:
`LoadProhibited` in `hline`/`hlineasm4`, `Dbus write to cache rejected` in
`vlineasm4`, `LoadStoreError`, and `IntegerDivideByZero` in `setaspect`. The
MicroPythonOS port hit the same view but crashed rather than just corrupted,
for two reasons: its BSS puts `globalhoriz` 240 bytes after `lastx` (the
native build puts `bakdmost`/`bakumost` there), and its engine copy predates
`9c46dd9e`, so it kept `MAXYDIM` at 240.

`9c46dd9e` ("Fixed death glitch and also FPS cap", DynaMight) removed the
80-entry overrun by sizing the tables for the tilt view. Two smaller issues
remain, and are what PR #31 fixes:

* the scans store at `dmost`, i.e. `windowy2+1`, so a full-height view still
  writes one row past `lastx`;
* a tile view larger than the screen (a GRP or mod with a bigger
  camera/monitor texture) is still unchecked, and `setviewback()` then
  rebuilds `ylookup` past its table.

**The compacted GRP.** It keeps `TILE095.PNG` at 128x400 (the original ART's
tile 95 has the same size), and the port primes tile dimensions from the PNG
header, but that tile is a map texture, not a tile-view target; the compacted
ART sets themselves have no entry taller than 240.

## Reproduction

Any ESP32 build with the pre-`9c46dd9e` tables does it:

* play and die with screen tilting on (the default): `setviewtotile(...,
  320, 320)` runs on every frame while the tilt view is up;
* or give the engine a GRP whose camera/monitor texture (`VIEWSCREEN`) is
  larger than the screen;
* saving a game uses the 100x160 thumbnail, which fits.

On MicroPythonOS the panic dump plus
`xtensa-esp32-elf-addr2line -e c_mpos/duke3d/build_core/duke_core.elf <addr>`
named `hline`/`drawalls`; `c_mpos/duke3d/PERFORMANCE.md` and the Duke app log
have the frame context.

## Proposed patch

Keep the tile's own dimensions and pixels, but clamp the **view** to what the
screen-sized arrays can hold. This is what the MicroPythonOS port does (in
`c_mpos/duke3d/engine/Engine/tiles.c`), and what PR #31 applies upstream:

```c
void setviewtotile(short tilenume, int32_t tileWidth, int32_t tileHeight)
{
    int32_t i, j;
    int32_t viewRows = tileWidth;  /* the view's y extent (the tile's height) */
    int32_t viewCols = tileHeight; /* the view's x extent (the tile's width) */

    if (viewRows > MAXYDIM) viewRows = MAXYDIM;
    if (viewCols > MAXXDIM) viewCols = MAXXDIM;
    if (viewCols > MAXYDIM) viewCols = MAXYDIM; /* ylookup is column-indexed */

    tiles[tilenume].dim.width = tileWidth;      // the tile keeps its size
    tiles[tilenume].dim.height = tileHeight;
    bakxsiz[setviewcnt] = max(xdimen, viewCols);
    bakysiz[setviewcnt] = max(ydimen, viewRows);
    ...
    setview(0, 0, viewCols-1, viewRows-1);
    ...
    for (i = 0; i <= viewCols; i++) { ylookup[i] = j; j += tileHeight; }
    ...
}
```

and in `setviewback()` clamp the rebuild to the table and restore the span
offset:

```c
if (k > MAXYDIM) k = MAXYDIM;
for (i=0; i<=k; i++) ylookup[i] = j, j += bytesperline;
viewoffset = windowy1*bytesperline + windowx1;
frameoffset = frameplace+viewoffset;
```

Two smaller hardening changes, also in the port:

* `lastx[MAXYDIM]` → `lastx[MAXYDIM+1]` (the scan stores at `y2 == dmost`,
  which is `windowy2+1`);
* bound the `lastx[y1--]`/`lastx[y2++]` stores in `drawalls()` (and the
  `ny1`/`ny2` variants) to `0 .. MAXYDIM`.

The port now follows the PR's shape exactly (clamped view, `ylookup[MAXYDIM+1]`,
`lastx[MAXYDIM+1]`, clamped `setviewback()`), so a future merge only has to
reconcile the port's own extras, which are listed in the next section. One
alternative was tried first and dropped: sizing `ylookup` for the largest tile
dimension (`MAXYLOOKUP 1024`). It covers the tilt view but a tile wider than
`MAXXDIM` still has to be clamped, so it bought a bigger table without making
the views safe.

## Port-only extras (not upstream)

These live in the MicroPythonOS copy and are candidates for a separate PR:

* **Palette PNG overrides are decoded as palette** (`lodepng_decode` with
  `color_convert = 0` + a 256-entry lookup). Every override in the compacted
  GRP is a palette PNG, and decoding to RGBA needs four times the memory and a
  nearest-colour search per pixel.
* **`parascan()` paints a flat sky when its slice tiles disagree.** The
  compacted GRP supplies one 128x400 sky image for tiles 89-93 and 95; a slice
  that cannot be decoded is replaced by the 1x1 stand-in, and the mismatch
  between the base tile's stride and a slice's size produced vertical bands of
  garbage.
* **The span guard in `vlineasm4`/`mvlineasm4` is bounded by `frameplace` and
  `ydimen`**, not by `frameoffset`: during a tile view the offset points into
  the tile while the HUD and menus are drawn to `frameplace`.
* **Per-store `lastx` bounds in `drawalls()`** (`0 .. MAXYDIM`) as a second net
  under the clamp. Upstream relies on the clamp alone; the port's BSS puts
  `globalhoriz` right after `lastx`, so an off-by-one there is a fault.

## Where this copy stands

The engine in `engine/` is the `Duke3D` branch of
`DukeNano3D/retro-go-for-DukeNano3D`, imported into the core and adapted to the
MPOS shims. It carries:

* the tile-view bounds in the shape of
  [DynaMight1124/retro-go#31](https://github.com/DynaMight1124/retro-go/pull/31);
* the palette fill-expand fix for the 6-bit to RGB565 conversion;
* the cheats menu under Options > Game Options, the PNG retry throttle and the
  dynamic tile-cache sizing.

It does **not** carry the optimisation pass (`cc042b62`, `OPTIMISATION.md`) or
the megapack restructure (`265695ca`). The optimisation pass is built around
Retro-Go's double-buffered indexed surfaces - it renders into two stable
surfaces and syncs only the HUD - which is the opposite of this port's model
(one `NativeDisplay` surface, band by band), so taking it means redoing its
display half rather than merging files. The megapack is board/data support for
Retro-Go's own targets. A merge of either should start from the upstream tree
and re-apply the MPOS shims, not from this copy.

## Notes

* **`RG_PANIC` is not the upstream bug.** Upstream defines it as
  `rg_system_panic(...)` which calls `abort()` (components/retro-go/rg_system.c),
  so `reportandexit()` stops. The MicroPythonOS port originally stubbed
  `RG_PANIC` as a log call, which let `allocache` continue with an invalid best
  fit and corrupt `cac[]`; the port now aborts there and recovers from a full
  cache with a 1x1 transparent tile. No upstream change needed for that.
* The missing `tiles000.art` in the compacted GRP is a **data** issue (tiles
  89/92/93 in E1L2 are covered by PNG overrides or nothing). The 1x1
  transparent fallback is a port hardening, not an upstream requirement.
* Upstream owners: the engine fork is in `components/duke3d/Engine/` of
  `retro-go-for-DukeNano3D`; Duke support itself is
  [ducalex/retro-go#289](https://github.com/ducalex/retro-go/pull/289), and the
  tile-view patch is
  [DynaMight1124/retro-go#31](https://github.com/DynaMight1124/retro-go/pull/31).

## Verification after patching

1. Die with screen tilting on: the death view and the pause menu over it reach
   the screen, with no `hline` or `setaspect` fault.
2. A GRP whose camera texture is larger than the screen renders clipped, with
   no corruption.
3. Add a canary around `ylookup`/`lastx` in a debug build and assert the view
   never writes outside them (or run a profile with a small `MAXYDIM` to
   reproduce).

## audiolib (sound effects)

`audiolib/` carries the mixer from the same upstream tree
(`components/audiolib/`) in the form DukeNano3D builds for ESP32:
`fx_man.c`, `multivoc.c`, `mv_mix.c`, `mvreverb.c`, `pitch.c`, `dsl.c`,
`ll_man.c`, `user.c`, `nodpmi.c`. `usrhooks.c` is not included because the
engine's own `Game/sounds.c` already defines `USRHOOKS_GetMem/FreeMem`.
`multivoc.c`'s `MV_DecodeWAVIMAADPCM` is what decodes the compacted GRP's
2-bit IMA ADPCM WAVs (`duke3d_compact_grp.py --adpcmwav --adpcmwidth 2`).

Local changes, all needed by a core with no DOS and no device:

* `fx_man.c`: `FX_VoiceAvailable()` refuses every sound until
  `mpos_audio_wanted()` (`core/duke_audio.c`) says the host has drained the
  PCM ring, so a board with no output loads and decodes nothing;
* `dsl.c`, `multivoc.c`, `mvreverb.c`: include `esp_attr.h` (the core's
  `IRAM_ATTR` is empty; the headers they pull in do not define it);
* `nodpmi.c`: the DOS-memory shim keeps a handle table instead of storing the
  pointer in the `int` descriptor (a 64-bit host cannot fit in one), and
  reports a failed `malloc` as `DPMI_Error`.

* `opl_music.c`, `midifile.c`, `opl.c`, `dbopl.c`, `gmtimbre.c`,
  `oplplayer.c`: the engine's music device. The only changes are
  `opl_music.c` starting the player lazily (and applying `MusicVolume`) and
  unregistering the song in `MUSIC_Shutdown()` so a relaunch does not free the
  previous session's buffers from the new heap; `dbopl_tables.h` replaces the
  `pow()`/`sin()` table generation because the core links no libm; and
  `oplplayer.c` logs through the core's `rg_system.h` shim. `opl_queue.c` is
  not built (the stream player does not use the callback queue, and the
  header's `opl_callback_t` is not in this `opl.h`).
