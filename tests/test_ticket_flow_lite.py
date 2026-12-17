"""ticket-flow lite mode and the slimmed flow: one gate before the build, a checklist, lite only on request (or a
proposed low tier), and the quality floor both modes keep. Wording checks only: prompt text cannot be behaviour-tested."""
import os, re, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
TICKET_FLOW = os.path.join(ROOT, "core", "skills", "ticket-flow", "SKILL.md")


def read():
    with open(TICKET_FLOW, encoding="utf-8") as f:
        return f.read()


def flat(text):
    return re.sub(r"\s+", " ", text).lower()


def section(text, start):
    m = re.search(r"^" + re.escape(start) + r".*$", text, re.M)
    if not m:
        raise AssertionError(f"ticket-flow/SKILL.md has no heading starting with: {start}")
    nxt = re.search(r"^## ", text[m.end():], re.M)
    return text[m.start():m.end() + nxt.start()] if nxt else text[m.start():]


class Lite(unittest.TestCase):
    def setUp(self):
        self.text = read()
        self.modes = flat(section(self.text, "## Modes"))

    def test_lite_runs_only_on_request_or_a_confirmed_low_tier(self):
        for needle in ("`lite` runs only when i ask for it (`ticket-flow lite <ticket>`)", "low tier", "propose lite",
                       "wait for my one-line ok", "anything else is full"):
            self.assertIn(needle, self.modes)

    def test_lite_skips_the_heavy_parts(self):
        for needle in ("lite skips:", "the tracker", "the plan critic", "`plan.md`", "`run.json`", "the model switch"):
            self.assertIn(needle, self.modes)

    def test_lite_keeps_the_quality_floor(self):
        for needle in ("never skipped in either mode", "written criteria before code", "the allowlist", "one writer",
                       "test first", "real checks", "one independent review", "the 2-round cap", "my ok before anything external"):
            self.assertIn(needle, self.modes)

    def test_a_lite_ticket_on_protected_paths_switches_to_full(self):
        self.assertIn("a lite ticket whose allowlist touches `protected_paths` switches to full", self.modes)

    def test_lite_bug_still_shows_a_failing_test_first(self):
        self.assertIn("lite: the writer writes that test and shows it failing first", flat(section(self.text, "## 2 · Build")))


class Flow(unittest.TestCase):
    def setUp(self):
        self.text = read()

    def test_one_gate_before_the_build_carries_contract_and_plan(self):
        gate = flat(section(self.text, "## ⛔ GATE 1"))
        self.assertIn("gate 1: contract and plan approval", gate)
        self.assertIn("the contract, the plan summary", gate)
        self.assertNotIn("## 0a", self.text)

    def test_the_contract_sits_on_top_of_the_plan_and_is_enforced_after_the_ok(self):
        plan = flat(section(self.text, "## 1 · Plan"))
        for needle in ("**scope contract**", "(a) allowlist", "(b) remove or avoid", "(c) not touched", "(d) success criteria",
                       "(e) \"my commits\"", "never reworded", "rejects files outside the allowlist"):
            self.assertIn(needle, plan)

    def test_checklist_lists_the_path_in_order(self):
        checklist = section(self.text, "## Checklist")
        steps = re.findall(r"^(\d+)\. ", checklist, re.M)
        self.assertEqual(steps, [str(n) for n in range(1, 9)])
        self.assertIn("then start again at step 1", flat(checklist))

    def test_a_missing_capability_degrades_visibly_instead_of_blocking(self):
        rules = flat(section(self.text, "## Rules"))
        for needle in ("missing capability", "do the reading or the review yourself", "no subagent: <stage>",
                       "ask me to paste the ticket", "never invent context"):
            self.assertIn(needle, rules)

    def test_stage_3b_commits_and_only_lite_on_claude_code_pushes(self):
        stage = flat(section(self.text, "## 3b"))
        self.assertIn("| stage 3b | commit + push `ai/<ticket>` + ci | local commit |", flat(self.text))
        for needle in ("commit on the ticket branch", "`push_allow`", "claude code only",
                       "otherwise (opencode, or no `push_allow`) stop after the commit, like full",
                       "red ci = a stage 3 round, in a new commit (never amend a pushed one)",
                       "push every later fix commit the same way (no force)", "check its ci again before the pr"):
            self.assertIn(needle, stage)

    def test_the_skill_stays_short(self):
        words = len(self.text.split())
        self.assertLess(words, 2250, f"ticket-flow/SKILL.md grew to {words} words; keep the slimmed flow short")

    def test_the_support_files_exist_and_say_when_to_read_them(self):
        for name in ("post-pr.md", "plan-extras.md", "full-ops.md"):
            with open(os.path.join(os.path.dirname(TICKET_FLOW), name), encoding="utf-8") as f:
                self.assertTrue(f.readline().startswith("Read when"), f"{name} must open with a 'Read when' line")

    def test_skill_points_to_the_support_files_and_names_the_pr_call(self):
        text = self.text
        for needle in ("`post-pr.md`", "`plan-extras.md`", "`full-ops.md`", "--pr N"):
            self.assertIn(needle, text)

    def test_run_json_calls_outside_full_ops_carry_the_full_prefix(self):
        # run_json.py is not on PATH: a bare `run_json.py update` fails when full-ops.md is not read.
        prefix = "python3 -I {{AI_SETUP}}/core/guard/run_json.py update <ticket>"
        for name, flag in (("SKILL.md", "--pr N"), ("post-pr.md", "--end")):
            with open(os.path.join(os.path.dirname(TICKET_FLOW), name), encoding="utf-8") as f:
                text = f.read()
            self.assertIn(f"{prefix} {flag}", text, f"{name} must carry the full run_json.py call with {flag}")

    def test_stage_4_pointer_covers_the_same_tree_case(self):
        stage = flat(section(self.text, "## 4 · Post-PR"))
        for needle in ("always at the end of every ticket, same tree included", "`scope.py clear`", "`--end`"):
            self.assertIn(needle, stage)


if __name__ == "__main__":
    unittest.main()
