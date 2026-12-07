#!/usr/bin/env python3
"""Stamp the web shell template with the OS release and news page."""

import argparse
import re


RELEASE_RE = re.compile(r'^\s*release\s*=\s*"([^"]+)"', re.MULTILINE)


def read_release(build_info):
    with open(build_info, "r", encoding="utf-8") as source:
        text = source.read()
    match = RELEASE_RE.search(text)
    if not match:
        raise ValueError('no release = "..." line in %s' % build_info)
    return match.group(1)


def news_slug(release):
    parts = release.split(".")
    if len(parts) < 2:
        raise ValueError("unexpected release version %r" % release)
    return "%s.%s.0" % (parts[0], parts[1])


def stamp(text, release, news):
    stamped = text.replace("__MPOS_RELEASE__", release).replace("__MPOS_NEWS__", news)
    if "__MPOS_" in stamped:
        raise ValueError("the shell template still has an __MPOS_ placeholder")
    return stamped


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Stamp the web shell template with the OS release and news page."
    )
    parser.add_argument("build_info", help="internal_filesystem/lib/mpos/build_info.py")
    parser.add_argument("template", help="web/shell.html")
    parser.add_argument("output", help="stamped shell file for the emcc build")
    args = parser.parse_args(argv)
    release = read_release(args.build_info)
    with open(args.template, "r", encoding="utf-8") as source:
        template = source.read()
    with open(args.output, "w", encoding="utf-8") as target:
        target.write(stamp(template, release, news_slug(release)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
