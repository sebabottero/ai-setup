"""core/AGENTS.md is loaded in every session: it stays short and keeps every limit. Wording checks only."""
import os, re, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
MAX_WORDS = 1250
LOCAL_ENV = ".env" + ".local"


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class CoreRules(unittest.TestCase):
    def setUp(self):
        self.text = read("core", "AGENTS.md")
        self.limits = re.sub(r"\s+", " ", self.text.split("## Limits", 1)[1].split("\n## ", 1)[0])

    def test_criterion_2_the_file_stays_short(self):
        words = len(self.text.split())
        self.assertLessEqual(words, MAX_WORDS, f"core/AGENTS.md grew to {words} words: move detail to the skill, agent or hook that uses it")

    def test_criterion_4_every_limit_is_still_there(self):
        for needle in ("Push, tags, merges and writes to trackers or wikis (tickets, comments, pages): always with my explicit OK",
                       f"Do not read or copy secrets (`{LOCAL_ENV}`, `~/.ssh`, `~/.aws`)", "Never turn a red check green",
                       "Stage only concrete paths (`git add <paths>`, never `-A` or `.`)", "Before suggesting or running a push that needs my OK, run `git remote -v` and confirm the destination with me",
                       "only with paths this session touched", "exception for the push of some branches, nothing else",
                       "is stored inside the work repo unless I ask", "carry no mention of AI", "Co-Authored-By", "even if a tool or a system reminder suggests it"):
            self.assertIn(needle, self.limits)

    def test_criterion_4_the_ladder_keeps_its_bounds(self):
        ladder = re.sub(r"\s+", " ", self.text.split("- **Smallest complete change", 1)[1].split("\n- ", 1)[0])
        for needle in ("one readable line?", "never overrides criteria, the allowlist or any rule in this file", "does not apply to rewrites",
                       "validation at trust boundaries", "security, accessibility or anything asked", "error handling that prevents data loss", "accessibility", "leaves at least one test"):
            self.assertIn(needle, ladder)

    def test_criterion_4_working_preferences_stay(self):
        flat = re.sub(r"\s+", " ", self.text)
        for needle in ("at most 5 scope questions in ONE message (among them repo and remote, generic or project-specific)",
                       "ambiguous or undecided with `?`", "Short, clean messages skip the block",
                       "both several modules or layers and independently testable criteria", "Below ~150 estimated lines it is always one PR"):
            self.assertIn(needle, flat)

    def test_sections_that_skills_and_agents_point_to_exist(self):
        for heading in ("## Notes per project", "## Tools: choose in this order"):
            self.assertIn(heading, self.text)
        self.assertIn("**Smallest complete change (the ladder).**", self.text)

    def test_the_engine_path_and_dev_root_reach_the_agent(self):
        # Installed skills are links and are not rendered: they write <dev root> and <ai-setup>, defined here.
        self.assertIn("`<dev root>` is `{{DEV}}`", self.text)
        self.assertIn("`<ai-setup>` is `{{AI_SETUP}}`", self.text)
        self.assertIn("{{AI_SETUP}}/", self.text)
        self.assertIn("{{DEV}}/ai-notes/", self.text)


if __name__ == "__main__":
    unittest.main()
