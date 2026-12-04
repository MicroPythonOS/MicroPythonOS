#!/usr/bin/env python3
"""Print a pull request's full thread and flag decisions that block a merge."""

import argparse
import json
import subprocess
import sys
from datetime import datetime


FIELDS = (
    "number,title,state,isDraft,mergeable,mergeStateStatus,reviewDecision,"
    "author,body,labels,comments,reviews,files,commits,mergedAt,closedAt"
)
MAINTAINER_ASSOCIATIONS = {"OWNER", "MEMBER", "COLLABORATOR"}
BLOCKING_LABELS = {
    "blocked",
    "do not merge",
    "do-not-merge",
    "needs design",
    "needs-design",
}
BLOCKER_PHRASES = (
    "before the code review",
    "do not merge",
    "don't merge",
    "hold off",
    "let's discuss",
    "move it to its own app",
    "needs a design",
    "needs design",
    "not ready",
    "separate app",
    "should be a separate",
    "should live in",
    "where this belongs",
    "would that work",
)


def fetch_pr(number, repo=None):
    command = ["gh", "pr", "view", str(number), "--json", FIELDS]
    if repo:
        command.extend(["--repo", repo])
    return json.loads(subprocess.check_output(command, text=True))


def parse_time(value):
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def decision_cutoff(pr):
    if pr.get("state") == "MERGED":
        return parse_time(pr.get("mergedAt"))
    if pr.get("state") == "CLOSED":
        return parse_time(pr.get("closedAt"))
    return None


def before_cutoff(value, cutoff):
    when = parse_time(value)
    if when is None or cutoff is None:
        return True
    return when <= cutoff


def comment_is_blocking(comment):
    association = (comment.get("authorAssociation") or "").upper()
    if association not in MAINTAINER_ASSOCIATIONS:
        return False
    body = (comment.get("body") or "").strip()
    if not body:
        return False
    lowered = body.lower()
    if "?" in lowered:
        return True
    return any(phrase in lowered for phrase in BLOCKER_PHRASES)


def find_blockers(pr):
    blockers = []
    cutoff = decision_cutoff(pr)
    if pr.get("isDraft"):
        blockers.append("the PR is a draft")
    if pr.get("reviewDecision") == "CHANGES_REQUESTED":
        blockers.append("a review requested changes")
    for label in pr.get("labels") or []:
        name = (label.get("name") or "").strip().lower()
        if name in BLOCKING_LABELS:
            blockers.append("label %r" % label.get("name"))
    for comment in pr.get("comments") or []:
        if not before_cutoff(comment.get("createdAt"), cutoff):
            continue
        if comment_is_blocking(comment):
            author = (comment.get("author") or {}).get("login") or "?"
            blockers.append(
                "a question or design decision from %s (%s)"
                % (author, comment.get("createdAt") or "unknown time")
            )
    for review in pr.get("reviews") or []:
        if not before_cutoff(review.get("submittedAt"), cutoff):
            continue
        if (review.get("state") or "").upper() != "CHANGES_REQUESTED":
            continue
        author = (review.get("author") or {}).get("login") or "?"
        blockers.append("changes requested by %s" % author)
    return blockers


def format_pr(pr):
    author = (pr.get("author") or {}).get("login") or "?"
    labels = ", ".join(label.get("name") or "" for label in pr.get("labels") or []) or "none"
    lines = [
        "PR #%s: %s" % (pr.get("number"), pr.get("title")),
        "Author: %s | State: %s | Draft: %s" % (author, pr.get("state"), pr.get("isDraft")),
        "Mergeable: %s (%s) | Review decision: %s"
        % (pr.get("mergeable"), pr.get("mergeStateStatus"), pr.get("reviewDecision") or "none"),
        "Labels: %s" % labels,
        "Files: %d | Commits: %d" % (len(pr.get("files") or []), len(pr.get("commits") or [])),
        "",
        "BODY",
        pr.get("body") or "(empty)",
        "",
    ]

    comments = pr.get("comments") or []
    lines.append("COMMENTS (%d) - every comment in full" % len(comments))
    if not comments:
        lines.append("(none)")
    for comment in comments:
        comment_author = (comment.get("author") or {}).get("login") or "?"
        association = comment.get("authorAssociation") or "NONE"
        lines.append(
            "--- %s [%s] %s" % (comment_author, association, comment.get("createdAt") or "unknown time")
        )
        lines.append(comment.get("body") or "(empty)")
        lines.append("")

    reviews = pr.get("reviews") or []
    lines.append("REVIEWS (%d)" % len(reviews))
    if not reviews:
        lines.append("(none)")
    for review in reviews:
        review_author = (review.get("author") or {}).get("login") or "?"
        lines.append(
            "--- %s [%s] %s"
            % (review_author, review.get("state") or "?", review.get("submittedAt") or "unknown time")
        )
        lines.append(review.get("body") or "(empty)")
        lines.append("")

    blockers = find_blockers(pr)
    lines.append("BLOCKERS (%d)" % len(blockers))
    if blockers:
        for blocker in blockers:
            lines.append("- %s" % blocker)
        lines.append("Read the full thread before merging or releasing.")
    else:
        lines.append("- none detected; still read the thread.")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Print a pull request's full thread and exit non-zero when a merge is blocked."
    )
    parser.add_argument("number", type=int, help="pull request number")
    parser.add_argument("--repo", help="owner/name, defaults to the current repository")
    args = parser.parse_args(argv)
    try:
        pr = fetch_pr(args.number, args.repo)
    except (OSError, subprocess.CalledProcessError, json.JSONDecodeError) as error:
        print("pr_review: could not read PR #%s: %s" % (args.number, error), file=sys.stderr)
        return 2
    print(format_pr(pr))
    return 1 if find_blockers(pr) else 0


if __name__ == "__main__":
    sys.exit(main())
