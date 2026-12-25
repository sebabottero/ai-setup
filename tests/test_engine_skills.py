"""Generic skills: they do not compete with other skills or repeat other files. One test per criterion (1 to 7).
Wording checks only: prompt and doc text cannot be behaviour-tested."""
import os, re, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def flat(*parts):
    """File text with whitespace collapsed, so line wrapping does not matter."""
    return re.sub(r"\s+", " ", read(*parts))


def skill(name):
    return flat("core", "skills", name, "SKILL.md")


class EngineSkills(unittest.TestCase):
    def test_1_visual_guides_does_not_claim_designs(self):
        text = read("core", "skills", "visual-guides", "SKILL.md")
        description = re.search(r"^description: (.*)$", text, re.M).group(1).lower()
        for word in ("design", "mockup", "table layout", "diseño", "tabla"):
            self.assertNotIn(word, description)
        self.assertNotIn("## Design rule", text)
        rules = text.split("## Rules", 1)[1].split("\n## ", 1)[0]
        self.assertIn("Show, do not describe", rules)

    def test_2_coach_labels_follow_the_users_language(self):
        text = skill("coach")
        self.assertIn("The labels below are placeholders: write labels and content in the language of the user's request", text)
        for fixed in ("Spanish", "**Tarea**", "**Modelo**", "esfuerzo", "**Falta**", "**Proceso**",
                      "(copiar)", "Objetivo", "Hecho cuando", "Fuera de alcance", "Partir de", '"nada"'):
            self.assertNotIn(fixed, text)

    def test_3_the_validate_receipt_is_defined_only_in_leaf_verify(self):
        text = skill("validate")
        self.assertIn("`<ai-setup>/core/agents/leaf-verify.md`", text)
        for repeated in ("| Check | Command |", "**Failures:**", "**Not run:**", "Ready for PR?"):
            self.assertNotIn(repeated, text)
        receipt = flat("core", "agents", "leaf-verify.md")
        for part in ("| Check | Command | Result | Notes |", "**Failures**", "**Not run**", "ready for PR yes/no",
                     "NOT RUN with the reason"):
            self.assertIn(part, receipt)

    def test_3_the_validate_receipt_pointer_resolves_and_nothing_else_defines_the_table(self):
        """Criterion 3: "the whole receipt [...] is defined only in `leaf-verify`", readable without subagents."""
        self.assertIn('("Output: the receipt").', skill("validate"))
        self.assertIn("If not, read `<ai-setup>/core/agents/leaf-verify.md` first, then run them yourself following its rules",
                      skill("validate"))
        self.assertIn("\n## Output: the receipt\n", read("core", "agents", "leaf-verify.md"))
        defining = []
        for folder, _, names in os.walk(os.path.join(ROOT, "core")):
            for name in names:
                if name.endswith(".md") and "| Check | Command |" in read(folder, name):
                    defining.append(os.path.relpath(os.path.join(folder, name), ROOT))
        self.assertEqual(defining, [os.path.join("core", "agents", "leaf-verify.md")])

    def test_4_ai_audit_points_to_the_setup_commit_cleanup(self):
        text = skill("ai-audit")
        self.assertIn("step 8 of `<ai-setup>/core/skills/setup-commit/SKILL.md`", text)
        for repeated in ("status --short", "log @{u}.."):
            self.assertNotIn(repeated, text)
        step = flat("core", "skills", "setup-commit", "SKILL.md").split(" 8. **Cleanup**", 1)[1]
        for command in ("git -C <path> status --short", "git -C <path> log @{u}.."):
            self.assertIn(command, step)
        self.assertIn('no upstream = "unpushed branch"', step)
        self.assertIn("leave dirty or unpushed clones out of the block", text)

    def test_5_repo_guardrails_asks_in_one_message(self):
        text = skill("repo-guardrails")
        self.assertIn("in one message (max 5 questions)", text)
        self.assertNotIn("one question at a time", text)

    def test_6_the_ladder_is_a_preference_order(self):
        ladder = flat("core", "AGENTS.md").split("- **Smallest complete change (the ladder).**", 1)[1].split(" - ")[0]
        self.assertIn("prefer the first rung that works", ladder)
        self.assertNotIn("stop at the first rung", ladder)
        self.assertIn("needed at all? > already in the codebase? > standard library or platform? > an installed dependency "
                      "(never add one for a few lines)? > one readable line? > the minimum code.", ladder)

    def test_7_the_cheatsheet_rows_match_in_both_languages(self):
        sheet = read("docs", "cheatsheet.html")
        expected = {
            "validate": ("sin subagentes", "without subagents"),
            "repo-guardrails": ("máx. 5", "max 5"),
            "visual-guides": ("no incluyen diseño ni mockups", "Design and mockup words are not among its triggers"),
            "ai-audit": ("como en <code>setup-commit</code>", "as in <code>setup-commit</code>"),
            "coach": ("en tu idioma", "in your language"),
        }
        for name, needles in expected.items():
            row = re.search(rf"<tr><td><code>{name}</code></td>(.*?)</tr>", sheet, re.S).group(1)
            last = row.rsplit("<td>", 1)[1]
            for lang, needle in zip(("es", "en"), needles):
                span = re.search(rf'<span data-l="{lang}">(.*?)</span>(?=<span data-l=|</td>)', last).group(1)
                self.assertIn(needle, span, f"{name} {lang}")


if __name__ == "__main__":
    unittest.main()
