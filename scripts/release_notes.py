#!/usr/bin/env python3
"""Write the release body for a version, and repair a release that lost it.

The release workflow creates the draft with GitHub's generated notes
("What's Changed" and the compare link). The CHANGELOG section has to sit
above them, and the OTA validation note below, which is why the body was
assembled by hand: pasting the section over the draft replaced the generated
notes, and 0.21.1, 0.23.0 and 0.23.1 shipped without them.

Usage:
    scripts/release_notes.py 0.24.0 --output tmp/release-notes.md
    scripts/release_notes.py 0.23.0 --repair
    scripts/release_notes.py 0.23.0 --repair --dry-run

--output writes the version's CHANGELOG section (without the version heading,
which is the release title) so the workflow can pass it as the release body;
GitHub prepends a given body to the notes it generates.

--repair fetches that release's current body, inserts the generated notes it
is missing above the first "## " section (the hand-written OTA validation
note) and patches the release. A release that already has the notes is left
alone, so a repair can be re-run after a failed one.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import release_metadata  # noqa: E402

REPO_ROOT = release_metadata.REPO_ROOT
GENERATED_NOTES_MARKER = re.compile(r"\*\*Full (?:Changelog|diff)\*\*")
MANUAL_SECTION = re.compile(r"^## ", re.MULTILINE)


class ReleaseNotesError(release_metadata.ReleaseError):
    pass


def log(message):
    print(message, flush=True)


def changelog_body(version, changelog=None):
    """The release body from CHANGELOG.md: the section, no version heading."""
    try:
        section = release_metadata.changelog_section(version, changelog)
    except release_metadata.ReleaseError as error:
        raise ReleaseNotesError(str(error))
    if not section:
        raise ReleaseNotesError("the %s CHANGELOG section is empty" % version)
    return section + "\n"


def has_generated_notes(body):
    """Whether the body already carries GitHub's notes (either marker text)."""
    return GENERATED_NOTES_MARKER.search(body) is not None


def with_generated_notes(body, generated):
    """Put the generated notes above the hand-written sections of the body."""
    body = body.strip("\n")
    generated = generated.strip("\n")
    if not generated:
        raise ReleaseNotesError("GitHub generated no release notes")
    if has_generated_notes(body):
        return body + "\n"
    match = MANUAL_SECTION.search(body)
    if match is None:
        return body + "\n\n" + generated + "\n"
    return body[:match.start()] + generated + "\n\n" + body[match.start():] + "\n"


def gh(arguments, payload=None):
    completed = subprocess.run(
        ["gh"] + arguments, capture_output=True, text=True,
        input=None if payload is None else json.dumps(payload))
    if completed.returncode != 0:
        detail = completed.stderr.strip() or "gh %s failed" % " ".join(arguments)
        raise ReleaseNotesError(detail)
    return completed.stdout


def repo_slug():
    return gh(["repo", "view", "--json", "nameWithOwner",
               "-q", ".nameWithOwner"]).strip()


def repair_release(version, previous_tag=None, dry_run=False):
    slug = repo_slug()
    release = json.loads(gh(["api", "repos/%s/releases/tags/%s" % (slug, version)]))
    body = release.get("body") or ""
    if has_generated_notes(body):
        log("%s already carries the generated notes; nothing to do." % version)
        return 0

    payload = {"tag_name": version}
    if previous_tag is not None:
        payload["previous_tag_name"] = previous_tag
    generated = json.loads(gh(
        ["api", "-X", "POST",
         "repos/%s/releases/generate-notes" % slug, "--input", "-"],
        payload))["body"]

    new_body = with_generated_notes(body, generated)
    if dry_run:
        log("Dry run: %s would become:" % version)
        log(new_body)
        return 0

    gh(["api", "-X", "PATCH",
        "repos/%s/releases/%d" % (slug, release["id"]), "--input", "-"],
       {"body": new_body})
    log("%s: inserted the generated notes above the hand-written sections." % version)
    log("  https://github.com/%s/releases/tag/%s" % (slug, version))
    return 0


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("version")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--output", metavar="PATH",
                        help="write the CHANGELOG section to this file")
    action.add_argument("--repair", action="store_true",
                        help="insert the generated notes into an existing release")
    parser.add_argument("--previous-tag", default=None,
                        help="comparison base for --repair (default: GitHub's choice)")
    parser.add_argument("--changelog", default=None,
                        help="CHANGELOG.md to read (default: this checkout's)")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    version = args.version
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ReleaseNotesError("expected a version like 0.24.0, got %r" % version)

    if args.output is not None:
        body = changelog_body(version, args.changelog)
        if args.dry_run:
            log(body)
        else:
            Path(args.output).write_text(body)
            log("Wrote the %s section to %s" % (version, args.output))
        return 0

    return repair_release(version, args.previous_tag, args.dry_run)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except release_metadata.ReleaseError as error:
        sys.stderr.write("release_notes: %s\n" % error)
        sys.exit(1)
