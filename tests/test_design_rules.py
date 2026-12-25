"""Design rules: the 8 rules for rules, agents and skills live in CONTRIBUTING.md, and meta-setup and the
cheatsheet point there. Wording checks only: prompt and doc text cannot be behaviour-tested."""
import os, re, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))

RULES = (
    "A new piece names the failure it prevents (a real ticket, log or finding). No evidence: do not add it.",
    "Prune one piece at a time, when the model changes or the logs show it no longer finds anything. "
    "Security and permissions are not pruned this way.",
    "A self-check is fine, but it is not the grade: a person or another agent gives it. "
    "Pay for an extra reviewer only where the model alone is not reliable.",
    "Fix the deliverable and how it is checked, not the path, unless a tool reads the format.",
    'Judgement by default. "Always / never" only for security, data loss, external effects and explicit user '
    "preferences.",
    "Write only what the model cannot infer from the repo: gotchas, opinions, preferences.",
    "One home per instruction. If it belongs to a tool, put it in the tool's description or error message. "
    "A safety limit may be repeated where an agent starts without the main rules.",
    "Load late and show: a short `SKILL.md`, detail in files read when needed; a template, test or mockup beats prose.",
)


def flat(*parts):
    """File text with whitespace collapsed, so line wrapping does not matter."""
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return re.sub(r"\s+", " ", f.read())


class DesignRules(unittest.TestCase):
    def test_1_contributing_has_the_8_rules_numbered_in_order(self):
        section = flat("CONTRIBUTING.md").split("## Design rules")[1].split(" ## ")[0]
        numbered = " ".join(f"{number}. {rule}" for number, rule in enumerate(RULES, 1))
        self.assertIn(numbered, section)
        self.assertNotIn(f"{len(RULES) + 1}. ", section)

    def test_2_meta_setup_points_to_the_rules_and_to_each_home_instead_of_repeating_them(self):
        text = flat("core", "agents", "meta-setup.md")
        for needle in (
            "follow the design rules in `{{AI_SETUP}}/CONTRIBUTING.md`",
            '`{{AI_SETUP}}/core/AGENTS.md` ("Tools: choose in this order")',
            '"Rules for a change" in `{{AI_SETUP}}/CONTRIBUTING.md`',
            "step 2 of the `setup-commit` skill (`{{AI_SETUP}}/core/skills/setup-commit/SKILL.md`)",
            "under design rule 2",
            "security and permissions are not pruned",
        ):
            self.assertIn(needle, text)
        for repeated in ("CLI, then skill", "Never add an MCP globally", "`grep -n` the section"):
            self.assertNotIn(repeated, text)

    def test_3_cheatsheet_where_things_go_mentions_the_design_rules_in_es_and_en(self):
        section = flat("docs", "cheatsheet.html").split('id="donde"')[1].split("</section>")[0]
        for lang, name in (("es", "reglas de diseño"), ("en", "design rules")):
            spans = re.findall(rf'<span data-l="{lang}">(.*?)</span>', section)
            self.assertTrue(any(name in s.lower() and "CONTRIBUTING.md" in s for s in spans), lang)


if __name__ == "__main__":
    unittest.main()
