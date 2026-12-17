"""Post-PR re-review: after commit + push + PR, ticket-flow re-reviews the committed change against criteria.md only when
the commit's tree differs from the reviewed one (or the tier is high); otherwise the stage 3 report stands.
Wording checks only: prompt text cannot be behaviour-tested."""
import os, re, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
TICKET_FLOW = os.path.join(ROOT, "core", "skills", "ticket-flow", "SKILL.md")

POST_PR = os.path.join(ROOT, "core", "skills", "ticket-flow", "post-pr.md")


def flat(path):
    """File text lowercased with whitespace collapsed, so line wrapping does not matter."""
    with open(path, encoding="utf-8") as f:
        return re.sub(r"\s+", " ", f.read()).lower()


class PostPrReview(unittest.TestCase):
    def assert_all(self, *needles, path=TICKET_FLOW):
        text = flat(path)
        for needle in needles:
            self.assertIn(needle.lower(), text, f"ticket-flow/{os.path.basename(path)} lacks: {needle}")

    def test_0_runs_only_when_the_tree_changed_or_the_tier_is_high(self):
        self.assert_all(
            "4 · post-pr re-review (only when needed)", "git rev-parse head^{tree}", "`tree:` line of `<dev root>/reviews/<repo>/<branch>.md`",
            "**same tree** (nothing changed after the stage 3 review, with a report that has a `tree:` line) and not high tier: no re-review; the stage 3 report stands",
        "a missing report, or one with no `tree:` line (the degraded route), counts as a different tree",
            "**different tree (either mode), or high tier:**",
        )

    def test_0b_the_stage_3_report_already_satisfies_the_merge_gate_when_the_tree_matches(self):
        self.assert_all("if the commit has the same tree, the merge gate already takes it as fresh")

    def test_1_sub_review_on_committed_change_against_criteria_with_report(self):
        self.assert_all(
            "python3 -i {{ai_setup}}/core/guard/review_report.py",
        )
        self.assert_all(
            "`sub-review` on the committed change against `criteria.md`", "only slice k's criteria",
            "review_report.py log --dir <worktree> --stage 4", path=POST_PR,
        )

    def test_2_blocking_or_major_stops_and_user_decides(self):
        self.assert_all(
            "blocking or major: stop and show it", "whether a fix commit goes in the same pr", "nothing is fixed or pushed on its own",
            path=POST_PR,
        )

    def test_3_ok_at_gate_2_to_post_comment_nits_do_not_block(self):
        self.assert_all(
            "ok at a follow-up gate 2 message to post the result as a pr comment", "`gh pr comment`", "only after my ok",
            "nits go in that comment and do not block",
            path=POST_PR,
        )

    def test_5_stage_3_reviews_against_criteria_and_plan(self):
        self.assert_all("`sub-review` on the diff against `criteria.md` and, in full, `plan.md`")

    def test_6_brief_carries_only_commit_criteria_path_and_report_path(self):
        self.assert_all(
            "its brief carries only the commit, the path to `criteria.md`, the report path, \"slice k\" when there are slices",
            "no summary of what was built or passed",
            path=POST_PR,
        )

    def test_7_worktree_deleted_only_after_stage_4(self):
        self.assert_all("the worktree stays until stage 4 is done. then, if you created the worktree, delete it", path=POST_PR)

    def test_9_fix_commit_reruns_the_stage_on_the_new_commit(self):
        self.assert_all("then this stage runs again on the new commit, within the 2-round cap", path=POST_PR)

    def test_10_earlier_report_is_kept(self):
        self.assert_all("`header` keeps the stage 3 report as `<branch>.r<n>.md`", path=POST_PR)

    def test_11_stage_4_fix_commit_is_exception_to_no_intermediate_commits(self):
        self.assert_all("(the one exception to \"no intermediate commits\")", path=POST_PR)


if __name__ == "__main__":
    unittest.main()
