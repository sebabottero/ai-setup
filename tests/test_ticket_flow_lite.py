"""ticket-flow is one flow: one gate before the build, a checklist, extras added by risk and named in the Gate 1
message, and a quality floor that is never skipped. Wording checks only: prompt text cannot be behaviour-tested."""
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


SKILL_DIR = os.path.dirname(TICKET_FLOW)


def skill_files():
    """Every markdown file of the skill, flattened, by name."""
    out = {}
    for name in sorted(os.listdir(SKILL_DIR)):
        with open(os.path.join(SKILL_DIR, name), encoding="utf-8") as f:
            out[name] = flat(f.read())
    return out


class OneFlow(unittest.TestCase):
    """Criterion 1: given any ticket there is one flow; no file mentions `ticket-flow lite`."""

    def setUp(self):
        self.text = read()

    def test_no_file_mentions_lite(self):
        for name, text in skill_files().items():
            self.assertNotRegex(text, r"\blite\b", name)
        for name in ("REFERENCE.md", "cheatsheet.html"):
            with open(os.path.join(ROOT, "docs", name), encoding="utf-8") as f:
                self.assertNotIn("ticket-flow lite", flat(f.read()), name)

    def test_there_are_no_modes(self):
        self.assertNotIn("## Modes", self.text)
        for name, text in skill_files().items():
            for gone in ("| lite |", "full only", "full mode", "(lite", "lite:", "lite skips", "switches to full"):
                self.assertNotIn(gone, text, f"{name} still has a mode: {gone}")

    def test_the_callers_have_no_modes(self):
        for rel in (("core", "agents", "flow-ticket.md"), ("core", "skills", "grillme", "SKILL.md")):
            with open(os.path.join(ROOT, *rel), encoding="utf-8") as f:
                self.assertNotRegex(f.read().lower(), r"\blite\b", rel[-2])

    def test_the_quality_floor_is_never_skipped(self):
        flow = flat(section(self.text, "## One flow"))
        for needle in ("never skipped", "written criteria before code", "the allowlist", "one writer", "test first",
                       "real checks", "one independent review", "the 2-round cap", "my ok before anything external"):
            self.assertIn(needle, flow)

    def test_a_scope_change_stops_the_run(self):
        self.assertIn("**stop and ask** only on a new permission, scope change", flat(section(self.text, "## Rules")))

    def test_there_are_no_scoped_approvals(self):
        for name, text in skill_files().items():
            for gone in ("scoped approval", "scope.py", "a scope was added", "`protected_paths`", "has protected paths"):
                self.assertNotIn(gone, text, f"{name} still has the removed feature: {gone}")

    def test_the_writer_writes_one_test_per_criterion_and_sub_tester_is_high_risk_only(self):
        build = flat(section(self.text, "## 2 · Build"))
        for needle in ("the writer writes one test per criterion, in every ticket", "shows it failing first",
                       "high risk only: `sub-tester` adds", "\"not covered\""):
            self.assertIn(needle, build)


class Extras(unittest.TestCase):
    """Criterion 2: given a risk, the plan message says in one line which extras are on and why."""

    def setUp(self):
        self.gate = flat(section(read(), "## ⛔ GATE 1"))

    def test_gate_1_carries_one_extras_line(self):
        self.assertIn("`extras: security review (touches deploy) · plan critic: no · tracker: proj-123 · split: no", self.gate)
        for needle in ("one line", "which are on and why"):
            self.assertIn(needle, self.gate)

    def test_every_extra_says_when_it_is_on(self):
        for needle in ("**tracker**", "**`/security-review`**", "**plan critic**", "**split**",
                       "**re-review**: only if the code changed", "**`sub-tester`**: high risk only"):
            self.assertIn(needle, self.gate)


class Removed(unittest.TestCase):
    """Criterion 3: no run.json, model switch, round-counting script call, OpenCode/Codex checklist or PR comment."""

    def test_none_of_them_is_left_in_the_skill(self):
        for name, text in skill_files().items():
            for gone in ("run_json", "run.json", "run record", "model switch", "/model", "launch-handoff",
                         "review_report.py rounds", "stop=yes", "checklist (no /security-review)", "gh pr comment",
                         "pr comment"):
                self.assertNotIn(gone, text, f"{name} still has: {gone}")

    def test_security_md_has_no_checklist(self):
        text = skill_files()["security.md"]
        self.assertNotIn("## checklist", text)
        self.assertNotIn("add the checklist", text)

    def test_the_review_report_header_and_log_calls_stay(self):
        stage = flat(section(read(), "## 3 · Verify"))
        self.assertIn("review_report.py log --dir <worktree> --stage 3", stage)
        self.assertIn("(`header` keeps earlier rounds", stage)


def agent(name):
    with open(os.path.join(ROOT, "core", "agents", name), encoding="utf-8") as f:
        return flat(f.read())


class Agents(unittest.TestCase):
    """The two agents do not repeat what the skill says. Wording checks only."""

    def test_flow_ticket_leaves_one_writer_and_parallel_reads_to_the_skill(self):
        text = agent("flow-ticket.md")
        for gone in ("one writer per ticket", "parallel only for what reads"):
            self.assertNotIn(gone, text)
        self.assertIn("read-only agents (explore, plan, sub-review, leaf-verify) need no worktree", text)
        self.assertIn("reads (exploration, reviews, checks) run in parallel, nothing else does", flat(read()))

    def test_sub_tester_asks_for_edge_cases_and_error_paths_in_one_line(self):
        text = agent("sub-tester.md")
        self.assertIn("- feature: happy path, edge cases and error paths.", text)
        self.assertNotIn("concurrency", text)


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

    def test_stage_3b_commits_and_pushes_only_where_push_allow_covers_it(self):
        stage = flat(section(self.text, "## 3b"))
        for needle in ("commit on the ticket branch", "`push_allow`", "claude code only", "push `ai/<ticket>`", "wait for ci",
                       "otherwise (opencode, or no `push_allow`) stop after the commit",
                       "red ci = a stage 3 round, in a new commit (never amend a pushed one)",
                       "push every later fix commit the same way (no force)", "check its ci again before the pr"):
            self.assertIn(needle, stage)

    def test_open_blocking_findings_or_red_checks_are_committed_but_not_pushed(self):
        stage = flat(section(self.text, "## 3b"))
        rule = "open `blocking`/`major` findings or red local checks: commit, do not push; ask at gate 2"
        self.assertIn(rule, stage)
        self.assertLess(stage.index(rule), stage.index("push `ai/<ticket>`"), "the stop must come before the push")

    def test_the_skill_stays_short(self):
        words = len(self.text.split())
        self.assertLess(words, 1200, f"ticket-flow/SKILL.md grew to {words} words; keep the slimmed flow short")

    def test_the_support_files_exist_and_say_when_to_read_them(self):
        for name in ("post-pr.md", "extras.md"):
            with open(os.path.join(SKILL_DIR, name), encoding="utf-8") as f:
                self.assertTrue(f.readline().startswith("Read when"), f"{name} must open with a 'Read when' line")
        for old in ("full-ops.md", "plan-extras.md"):
            self.assertFalse(os.path.exists(os.path.join(SKILL_DIR, old)), f"{old} was merged into extras.md")

    def test_skill_points_to_the_support_files(self):
        for needle in ("`post-pr.md`", "`extras.md`", "`security.md`"):
            self.assertIn(needle, self.text)

    def test_stage_4_pointer_covers_the_same_tree_case(self):
        stage = flat(section(self.text, "## 4 · Post-PR"))
        self.assertIn("always at the end of every ticket, same tree included", stage)


if __name__ == "__main__":
    unittest.main()
