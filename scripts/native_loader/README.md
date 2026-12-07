# Native-loader and Xtensa linker tests

These are explicit firmware tests, not desktop unit tests.  They are kept out
of the `test_*.py` discovery glob because they need an ESP32-S3 QEMU build or
the MaTouch on `zbox1`.

## Prerequisites

- a built MicroPythonOS checkout with the patches applied;
- the Xtensa ESP32 toolchain (`XTENSA_BIN`, default
  `~/.espressif/tools/xtensa-esp-elf/esp-14.2.0_20241119/xtensa-esp-elf/bin`);
- `pyelftools` in `MPY_VENV` (default `tmp/venv`);
- for QEMU, `QEMU` (default `../qemu_a159x36/build/qemu-system-xtensa`);
- for hardware, `zbox1`, the MaTouch on `/dev/ttyUSB1`, and the ESP-IDF
  Python environment used by `esptool`.

`MPOS_NATIVE_LOADER_TMP` selects the scratch directory (default
`tmp/native_loader`).  Generated sources, `.mpy` payloads, firmware images and
logs all go there, never into the source tree.

## Build and run

From the repository root:

```sh
make lint
scripts/native_loader/rebuild_images.sh
scripts/native_loader/run_qemu_checks.sh
```

`rebuild_images.sh` builds the 64-slot S3 test image, the bare-REPL image and
the production S3 image, then compile-checks ESP32-P4 and the original ESP32.
The 64-slot `MPOS_CORE_MAX_BUFFERS` change is temporary and is reverted on
exit; it is needed only by the fragmentation/fallback fixtures.

`run_qemu_checks.sh` builds the synthetic modules and linker fixtures, creates
the QEMU images, and checks:

- the old linker produces the known section-GOT and addend failures;
- the patched linker produces `A B` and `42`;
- small modules use internal exec;
- 545,728 / 1,091,216 / 1,636,704-byte modules execute from PSRAM in
  9 / 17 / 25 pages;
- fragmented PSRAM uses multiple physical runs;
- failed allocation frees its pages and raises `MemoryError`;
- code survives flash writes, deep sleep and repeated soft resets;
- the real Doom Xtensa natmod imports and ticks;
- the production-image configuration passes.

For the hardware matrix:

```sh
scripts/native_loader/stage_matouch.sh
ssh user@zbox1 '~/mpos-psram-test/run_matouch_checks.sh'
```

The hardware script restores the production image and removes test payloads
on success and on failure.  `--keep-test` (or `MPOS_KEEP_TEST=1`) preserves
the last test image and payloads only after a successful run.  `MPOS_SCRATCH`,
`MPOS_PORT`, `MPOS_REMOTE` and `MPOS_ESPY` override the lab defaults.

## Layout

- `tests/native_loader/psram_loader_test.py` — QEMU/serial loader checks;
- `tests/native_loader/qemu_linker_test.py` — old-vs-new linker checks;
- `tests/native_loader/bench/` — generated large-code fixtures;
- `tests/native_loader/ldsection/`, `ldaddend/` — linker regressions;
- `tests/native_loader/device/` — on-device fragmentation, fallback and Doom
  scripts;
- `scripts/native_loader/` — build, image, QEMU and hardware runners.