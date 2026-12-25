"""ticket-flow stage 3 security review: conditional, read-only, findings land in the one stage-3 report. Wording checks
only: prompt text cannot be behaviour-tested."""
import os, re, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "core", "guard"))
import review_report
FLOW_DIR = os.path.join(ROOT, "core", "skills", "ticket-flow")


def read(name):
    with open(os.path.join(FLOW_DIR, name), encoding="utf-8") as f:
        return f.read()


def flat(text):
    return re.sub(r"\s+", " ", text).lower()


def section(text, start):
    m = re.search(r"^" + re.escape(start) + r".*$", text, re.M)
    if not m:
        raise AssertionError(f"no heading starting with: {start}")
    nxt = re.search(r"^## ", text[m.end():], re.M)
    return text[m.start():m.end() + nxt.start()] if nxt else text[m.start():]


class SkillStage3(unittest.TestCase):
    def setUp(self):
        self.text = read("SKILL.md")
        self.stage = flat(section(self.text, "## 3 · Verify"))

    def test_stage_3_reads_security_md_every_time(self):
        self.assertIn("**security review:** read `security.md` at every stage 3, to decide whether it runs and how.",
                      self.stage)
        first = read("security.md").splitlines()[0].lower()
        self.assertIn("read at every stage 3", first)

    def test_stage_3_does_not_repeat_security_md(self):
        for gone in ("tier is high", "git diff --name-only", "in doubt", "turn 1", "turn 2", "security review: ran",
                     "security review: skipped", "security review: not run"):
            self.assertNotIn(gone, self.stage)

    def test_trigger_is_high_tier_or_a_sensitive_path(self):
        text = flat(read("security.md"))
        for needle in ("tier high (repo's `agents.md` \"risk tiers\"): run it, trigger `tier`",
                       "`git diff --name-only` matches a sensitive path: run it, trigger `path`"):
            self.assertIn(needle, text)

    def test_sequencing_turn_1_then_turn_2(self):
        self.assertIn("turn 1: `leaf-verify` ‖ the security review. turn 2: `sub-review`, with the findings in its brief. "
                      "with no security review, `sub-review` runs in turn 1 with `leaf-verify`", flat(read("security.md")))

    def test_judgment_when_no_path_matches(self):
        self.assertIn("no match: read the diff against the categories; when in doubt, run it", flat(read("security.md")))

    def test_receipt_lines(self):
        text = flat(read("security.md"))
        self.assertIn("security review: ran (trigger: path|judgment|tier) · findings: <counts per severity>", text)
        self.assertIn("security review: skipped (no sensitive path)", text)

    def test_tool_without_the_skill_says_so_in_the_receipt(self):
        text = flat(read("security.md"))
        self.assertIn("/security-review", text)
        self.assertIn("security review: not run (no /security-review)", text)

    def test_a_sensitive_path_turns_the_security_review_on_at_gate_1(self):
        gate = flat(section(self.text, "## ⛔ GATE 1"))
        self.assertIn("high risk, or the allowlist or diff touches a sensitive path (`security.md`)", gate)

    def test_stage_4_has_the_rerun_rule(self):
        text = flat(read("post-pr.md"))
        self.assertIn("security review: `security.md` (\"re-run\") says whether it runs again.", text)
        self.assertNotIn("sensitive path", text)


class SecurityMd(unittest.TestCase):
    def setUp(self):
        self.text = flat(read("security.md"))
        self.raw = read("security.md")

    def test_categories_and_override(self):
        for needle in ("storage format", "parsers of external text", "network code", "server/worker handlers",
                       "csp/headers", "deploy/ci config", "dependency manifests",
                       "`security-sensitive paths`", "overrides"):
            self.assertIn(needle, self.text)

    def test_judgment_when_no_path_matches(self):
        self.assertIn("when in doubt, run it (trigger `judgment`)", self.text)

    def test_read_only_and_untracked_files(self):
        self.assertIn("read-only", self.text)
        self.assertIn("git add -n", self.text)
        self.assertIn("index only: no content staged, no commit", self.text)

    def test_a_missing_security_review_is_visible_in_the_receipt(self):
        self.assertIn("security review: not run (no /security-review)", self.text)

    def test_findings_are_security_rows_in_the_same_table(self):
        for needle in ("only `sub-review` writes", "same issues table", "no new column", "`file:line`",
                       "failure scenario", "at most `minor`"):
            self.assertIn(needle, self.text)

    def test_brief_tells_sub_review_to_prefix_problem_with_security(self):
        self.assertIn("whose `problem` cell starts with `security:`", self.text)

    def test_brief_header_is_the_one_sub_review_writes(self):
        with open(os.path.join(ROOT, "core", "agents", "sub-review.md"), encoding="utf-8") as f:
            header = re.search(r"header row is `(\| severity[^`]*)`", f.read()).group(1)
        self.assertEqual(header, SIX_COLUMNS)
        self.assertIn(f"`{SIX_COLUMNS}`", self.raw.replace("\n", " "))

    def test_rerun_rule(self):
        for needle in ("round 2", "stage 4", "fix diff touches a sensitive path",
                       "an earlier round had a `blocking` or `major` row whose `problem` starts with `security:`"):
            self.assertIn(needle, self.text)


SIX_COLUMNS = "| severity | triage | reason | file:line | problem | fix |"
REPORT = f"""# Review
Verdict: NEEDS CHANGES

{SIX_COLUMNS}
|---|---|---|---|---|---|
| major | fix_now | exploitable | a.py:3 | security: unvalidated path reaches open() | validate |
| minor | defer | no scenario | b.py:9 | security: possible weak hash | review |
| minor | fix_now | wrong | c.py:1 | off by one | fix |
| nit | reject | style | d.py:2 | naming | none |
"""


class SecurityRowsAreCountedUnchanged(unittest.TestCase):
    """Criterion 4: security findings are plain rows of the 6-column issues table (`problem` starts with `security:`);
    review_report.py counts them with no change."""

    def test_security_rows_count_under_their_severity(self):
        self.assertEqual(review_report.findings(REPORT), {"major": 1, "minor": 2, "nit": 1})

    def test_security_rows_keep_their_marker_in_the_problem_cell(self):
        rows = [r for r in REPORT.splitlines() if "| security:" in r]
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r.split("|")[5].strip().startswith("security:") for r in rows))

    def test_a_security_blocking_row_is_counted(self):
        text = f"{SIX_COLUMNS}\n|---|---|---|---|---|---|\n| blocking | fix_now | rce | x.py:1 | security: rce | patch |\n"
        self.assertEqual(review_report.findings(text), {"blocking": 1})

    def _stage_rounds(self, found_by_round):
        with tempfile.TemporaryDirectory() as dev:
            os.makedirs(os.path.join(dev, "logs"))
            with open(os.path.join(dev, "logs", "reviews.log"), "w", encoding="utf-8") as f:
                for n, found in found_by_round:  # same field layout as review_report.log
                    f.write("\t".join(["2026-01-01T00:00:00", "?", "HEAD", str(n), "3", "NEEDS CHANGES", found, "none"]) + "\n")
            with mock.patch.object(review_report, "git", return_value=None):  # no git: repo "?", branch "HEAD"
                return review_report.stage_rounds(dev, dev, 3)

    def test_an_open_security_major_keeps_stage_3_open_and_stops_at_round_2(self):
        found = " ".join(f"{k}={v}" for k, v in review_report.findings(REPORT).items())
        self.assertEqual(self._stage_rounds([(1, found), (2, found)]), "stage=3 rounds=2 open=1 stop=yes")

    def test_security_findings_at_most_minor_do_not_keep_it_open(self):
        self.assertEqual(self._stage_rounds([(1, "minor=1"), (2, "minor=2")]), "stage=3 rounds=2 open=0 stop=no")


class Rerun(unittest.TestCase):
    def setUp(self):
        self.text = flat(read("security.md"))

    def test_skipped_only_when_no_trigger_matches(self):
        self.assertIn("otherwise skip it", self.text)

    def test_rerun_is_conditional_not_unconditional(self):
        self.assertIn("run it again only if", self.text)

    def test_read_only_runs_with_leaf_verify_before_sub_review(self):
        self.assertIn("read-only: it never edits files; `git add -n` only marks new files in the index", self.text)
        self.assertIn("turn 1: `leaf-verify` ‖ the security review. turn 2: `sub-review`, with the findings in its brief", self.text)


if __name__ == "__main__":
    unittest.main()
