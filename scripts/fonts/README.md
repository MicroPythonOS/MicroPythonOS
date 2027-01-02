# UI font subsets

Montserrat covers the initial Spanish and French catalogs. The theme and
`FontManager.getFont()` add missing glyphs without changing its metrics.
Direct references to `lv.font_montserrat_*` bypass these fallbacks.

Regenerate the Latin supplement from Noto Sans Regular (Ubuntu
`fonts-noto-core` 20201225-2build1) with fonttools 4.69.1. The SIL Open
Font License and copyright notice ship beside the subset.

```sh
pyftsubset /usr/share/fonts/truetype/noto/NotoSans-Regular.ttf \
    --text='ŒœŸŐőŰű' --output-file=internal_filesystem_data/fonts/latin.ttf \
    --no-hinting --layout-features='' --name-IDs='0,1,2,4,6,13,14'
```

Run `./scripts/test_runner.py tests/test_graphical_font_languages.py` to
check LVGL glyph resolution and the inherited theme font.

The Latin subset uses the size and SHA-256 constants in `font_manager.py`.
Update both after regenerating it.

## Language files and Simplified Chinese

The ESP32 full image and web build preload `fonts/` and `i18n/` from
`internal_filesystem_data/` into `/data/`. The desktop reads the same source tree. An OTA-only
upgrade or a board flashed with `--no-preload-fs` may lack these files.
Copy both directories into `/data/` and restart to enable the languages.
English works without those files. Opening the language picker or selecting
Chinese loads the Chinese font once and updates existing font fallbacks. The
subset stays outside the firmware slot. FontManager validates the file
before passing it to TinyTTF and shares its bytes across all sizes for
the lifetime of the OS.

The Apache 2.0 subset comes from Droid Sans Fallback (Ubuntu
`fonts-droid-fallback` 1:8.1.0r7-1~1.gbp36536bbuild1). Its license and
notice ship in the same directory. The character list includes the
Simplified Chinese system and LightningPiggy wallet catalogs and the
language name. It does not cover arbitrary messages or names.

To extend the subset, preserve existing characters for apps, add the new
ones from the catalogs and rerun fonttools 4.69.1 from the repository root.
Additional app JSON files can be passed as extra arguments to Python.

```sh
python3 - internal_filesystem_data/i18n/zh-Hans.json <<'PY'
import json
from pathlib import Path
import sys

path = Path("scripts/fonts/zh-Hans.txt")
chars = set(path.read_text().strip())
for filename in sys.argv[1:]:
    for value in json.loads(Path(filename).read_text()).values():
        chars.update(c for c in value if ord(c) >= 0x3000)
path.write_text("".join(sorted(chars)) + "\n")
PY
pyftsubset /usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf \
    --text-file=scripts/fonts/zh-Hans.txt --output-file=internal_filesystem_data/fonts/zh-Hans.ttf \
    --no-hinting --layout-features='' --name-IDs='0,1,2,4,6,13,14'
wc -c internal_filesystem_data/fonts/zh-Hans.ttf
sha256sum internal_filesystem_data/fonts/zh-Hans.ttf
```

Update `_CHINESE_FONT_SIZE` and `_CHINESE_FONT_SHA256` in
`internal_filesystem/lib/mpos/ui/font_manager.py` and run the graphical
language test again. It checks every character on desktop.
