"""Tests for the comment reporter: what it renders, and what it does next.

The reporter turns a run's findings into one pull-request comment. It is
advisory, so the cases that matter are the ones where a comment must *not* be
written or must be taken back: a clean run, a finding that was fixed since, and a
comment that belongs to somebody else.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[0]))

import importlib.util

spec = importlib.util.spec_from_file_location(
    "report_comment",
    Path(__file__).resolve().parents[0] / "report-comment.py",
)
report_comment = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report_comment)

RUN = "https://github.com/elecnix/dotfiles/actions/runs/46360899386"

FINDINGS = """\
The description has 2 formatting findings, 1 per pattern:

  hard-newline-in-paragraph
    line 3: the parser reads the schema's version from the header,
"""


class RenderTest(unittest.TestCase):
    def test_a_clean_run_writes_nothing(self):
        self.assertIsNone(
            report_comment.render(
                [
                    ("Formatting", 0, "no PR-body formatting violations"),
                    ("Prose", 0, "prose: clean against this repository's rules."),
                ],
                RUN,
            )
        )

    def test_only_the_failing_section_is_quoted(self):
        body = report_comment.render(
            [
                ("Formatting", 1, FINDINGS),
                ("Prose", 0, "prose: clean against this repository's rules."),
            ],
            RUN,
        )

        self.assertIn("hard-newline-in-paragraph", body)
        self.assertIn("**Formatting**", body)
        self.assertNotIn("**Prose**", body)

    def test_the_marker_comes_first_so_the_next_run_finds_it(self):
        body = report_comment.render([("Formatting", 1, FINDINGS)], RUN)

        self.assertTrue(body.startswith(report_comment.MARKER))
        self.assertEqual(report_comment.owned_by_action(body), True)

    def test_the_run_is_linked_so_a_reader_can_see_the_whole_output(self):
        body = report_comment.render([("Formatting", 1, FINDINGS)], RUN)

        self.assertIn(f"]({RUN})", body)

    def test_findings_are_fenced_so_a_mention_or_a_command_is_inert(self):
        # The findings quote the author's own body. A fenced block is what makes
        # an `@mention` not notify and a `::error::` line not a workflow command.
        body = report_comment.render(
            [("Formatting", 1, "@octocat ::error::spoofed\nhard-newline-in-paragraph")],
            RUN,
        )

        self.assertIn("```text\n@octocat ::error::spoofed\n", body)
        self.assertEqual(body.count("```"), 2)

    def test_a_very_long_finding_is_truncated_rather_than_rejected(self):
        body = report_comment.render([("Formatting", 1, "x" * 80000)], RUN)

        self.assertLessEqual(len(body), report_comment.MAX_CHARS)
        self.assertIn("truncated", body)
        self.assertEqual(body.count("```"), 2)

    def test_a_read_failure_is_reported_like_a_finding(self):
        # rc 2 means a checker never ran. The action fails the job for it, and the
        # comment must carry it too, or the pull request would show green with no
        # verdict at all.
        body = report_comment.render([("Prose", 2, "vale could not run")], RUN)

        self.assertIn("vale could not run", body)


class PlanTest(unittest.TestCase):
    def test_clean_with_no_comment_does_nothing(self):
        self.assertEqual(report_comment.plan(None, None), "none")

    def test_clean_with_a_comment_from_before_removes_it(self):
        # A finding that was fixed and left standing names a defect the body no
        # longer has, which is worse than no comment at all.
        self.assertEqual(report_comment.plan(1234, None), "delete")

    def test_a_finding_with_no_comment_creates_one(self):
        self.assertEqual(report_comment.plan(None, "body"), "create")

    def test_a_finding_with_a_comment_rewrites_it(self):
        self.assertEqual(report_comment.plan(1234, "body"), "update")


class OwnedTest(unittest.TestCase):
    def test_a_comment_without_the_marker_is_not_ours(self):
        self.assertFalse(report_comment.owned_by_action("### PR body findings"))

    def test_a_mention_of_the_marker_in_prose_still_counts(self):
        # The marker is an HTML comment; someone quoting the action's output can
        # legitimately carry it, and rewriting their comment is the risk this
        # check accepts in exchange for finding ours after a re-run.
        self.assertTrue(report_comment.owned_by_action(f"see {report_comment.MARKER}"))


if __name__ == "__main__":
    unittest.main()
