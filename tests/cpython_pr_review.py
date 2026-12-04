#!/usr/bin/env python3
"""CPython tests for scripts/pr_review.py.

Run with:
    python3 tests/cpython_pr_review.py
"""

import contextlib
import io
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from scripts import pr_review  # noqa: E402


def make_pr(**overrides):
    pr = {
        "number": 415,
        "title": "AppStore: add an optional uPyStore source",
        "state": "OPEN",
        "isDraft": False,
        "mergeable": "MERGEABLE",
        "mergeStateStatus": "CLEAN",
        "reviewDecision": "",
        "author": {"login": "yangcong-bit"},
        "body": "Adds a source selector and verified installs.",
        "labels": [],
        "files": [{"path": "store_source.py"}],
        "commits": [{"oid": "abc"}],
        "comments": [],
        "reviews": [],
        "mergedAt": None,
        "closedAt": None,
    }
    pr.update(overrides)
    return pr


def maintainer_comment(body, association="MEMBER", created_at="2026-11-28T08:15:49Z"):
    return {
        "author": {"login": "ThomasFarstrike"},
        "authorAssociation": association,
        "body": body,
        "createdAt": created_at,
    }


class FullThreadTests(unittest.TestCase):
    def test_a_decision_after_200_characters_is_printed_in_full(self):
        praise = "Thank you for this PR. The implementation is careful and well tested. " * 4
        decision = (
            "Before the code review, I would like to discuss where this belongs, "
            "because I think it should live in a separate app."
        )
        body = praise + decision
        self.assertGreater(len(body), 200)
        pr = make_pr(comments=[maintainer_comment(body)])
        output = pr_review.format_pr(pr)
        self.assertIn(body, output)
        self.assertIn(decision, output)

    def test_every_comment_is_printed_without_truncation(self):
        body = "x" * 5000
        pr = make_pr(comments=[maintainer_comment(body)])
        output = pr_review.format_pr(pr)
        self.assertIn(body, output)


class BlockerTests(unittest.TestCase):
    def test_a_maintainer_question_is_a_blocker(self):
        pr = make_pr(comments=[maintainer_comment("Would that work for your team?")])
        blockers = pr_review.find_blockers(pr)
        self.assertEqual(len(blockers), 1)
        self.assertIn("ThomasFarstrike", blockers[0])

    def test_a_maintainer_design_phrase_is_a_blocker(self):
        pr = make_pr(comments=[maintainer_comment("I think it should live in a separate app.")])
        self.assertTrue(pr_review.find_blockers(pr))

    def test_a_contributor_question_is_not_a_blocker(self):
        pr = make_pr(comments=[maintainer_comment("Can you add a test?", association="CONTRIBUTOR")])
        self.assertEqual(pr_review.find_blockers(pr), [])

    def test_a_draft_is_a_blocker(self):
        self.assertTrue(pr_review.find_blockers(make_pr(isDraft=True)))

    def test_a_do_not_merge_label_is_a_blocker(self):
        pr = make_pr(labels=[{"name": "do-not-merge"}])
        self.assertTrue(pr_review.find_blockers(pr))

    def test_changes_requested_is_a_blocker(self):
        pr = make_pr(reviewDecision="CHANGES_REQUESTED")
        self.assertTrue(pr_review.find_blockers(pr))

    def test_a_clean_pr_has_no_blockers(self):
        pr = make_pr(comments=[maintainer_comment("LGTM")])
        self.assertEqual(pr_review.find_blockers(pr), [])

    def test_a_pre_merge_question_on_a_merged_pr_is_a_blocker(self):
        pr = make_pr(
            state="MERGED",
            mergedAt="2026-11-29T01:45:09Z",
            comments=[maintainer_comment("Would that work for your team?")],
        )
        self.assertEqual(len(pr_review.find_blockers(pr)), 1)

    def test_a_post_merge_apology_is_not_a_blocker(self):
        pr = make_pr(
            state="MERGED",
            mergedAt="2026-11-29T01:45:09Z",
            comments=[
                maintainer_comment(
                    "I owe you a sincere apology. What would you like to do?",
                    created_at="2026-12-03T18:57:57Z",
                )
            ],
        )
        self.assertEqual(pr_review.find_blockers(pr), [])


class ExitCodeTests(unittest.TestCase):
    def run_main(self, pr):
        with mock.patch.object(pr_review, "fetch_pr", return_value=pr):
            with contextlib.redirect_stdout(io.StringIO()):
                return pr_review.main(["415"])

    def test_a_blocker_exits_non_zero(self):
        pr = make_pr(comments=[maintainer_comment("Would that work for your team?")])
        self.assertEqual(self.run_main(pr), 1)

    def test_a_clean_pr_exits_zero(self):
        self.assertEqual(self.run_main(make_pr()), 0)


if __name__ == "__main__":
    unittest.main()
