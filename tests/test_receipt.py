"""The closing receipt is short and never hides failures or risk. Wording checks only: prompt text cannot be
behaviour-tested."""
import os, re, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
PARTS = ["**result:**", "**criteria:**", "**checks and review:**", "**watch out:**", "**next action:**"]
SCRATCH_RULES = """- Outside the sandbox, work without asking only while it writes inside `{{DEV}}`, the scratchpad or tmp.
  `rm` runs without asking in tmp and inside a layer's `rm_zones` folders, except what would lose real work: a repo, a
  `.git`, a secret or `*.env` file, the setup's own rules, a zone itself or a top folder of `{{DEV}}`. A glob, `$(...)` or an unresolved
  variable still asks (a literal assigned in the same command, `S=/tmp/x; rm -rf $S/a`, is resolved). In a zone, write
  absolute paths and keep `mv` and `ln` on a separate line.
"""


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def flat(text):
    return re.sub(r"\s+", " ", text).lower()


def bullet(text, start):
    """The top-level bullet that opens with `start`, with its indented lines."""
    m = re.search(r"^- " + re.escape(start) + r".*(\n  .*)*", text, re.M)
    if not m:
        raise AssertionError(f"no bullet starting with: {start}")
    return m.group(0)


def section(text, heading):
    m = re.search(r"^" + re.escape(heading) + r".*$", text, re.M)
    if not m:
        raise AssertionError(f"no heading starting with: {heading}")
    nxt = re.search(r"^## ", text[m.end():], re.M)
    return text[m.start():m.end() + nxt.start()] if nxt else text[m.start():]


class CoreRule(unittest.TestCase):
    def setUp(self):
        self.text = read("core", "AGENTS.md")
        self.rule = flat(bullet(self.text, "Close every task with a short receipt"))

    def test_five_parts_in_order(self):
        self.assertEqual(re.findall(r"\d\. (\*\*[^*]+\*\*)", self.rule), PARTS)

    def test_word_limit_and_empty_parts(self):
        self.assertIn("about 100 words, never over 150", self.rule)
        self.assertIn("leave out any part with nothing to say", self.rule)

    def test_watch_out_always_shows(self):
        self.assertIn("failures, skipped checks, high-risk changes, external writes, open doubts. "
                      "always shown, even over the limit.", self.rule)

    def test_fixed_blocks_are_gone(self):
        for gone in ("**actions** table", "**efficiency**", "**learnings**"):
            self.assertNotIn(gone, flat(self.text))

    def test_scratch_rules_survive_word_for_word_in_their_own_bullet(self):
        self.assertIn(SCRATCH_RULES, self.text)

    def test_repeated_correction_line_stays(self):
        self.assertIn("if i corrected the same thing twice in a session, suggest `/clear` and a better prompt.",
                      flat(self.text))

    def test_repeated_correction_is_not_part_of_the_receipt_shape(self):
        self.assertNotIn("corrected the same thing", self.rule)

    def test_notes_are_written_only_after_ok(self):
        self.assertIn("`grep` the destination first (no duplicates) and write only the ones i approve, append only.",
                      flat(section(self.text, "## Notes per project")))


class Skills(unittest.TestCase):
    def test_gate_2_uses_the_same_receipt(self):
        gate = flat(section(read("core", "skills", "ticket-flow", "SKILL.md"), "## ⛔ GATE 2"))
        self.assertIn("the closing receipt from your instructions", gate)
        self.assertIn("title and path of the draft", gate)
        self.assertNotIn("changes made · commands run", gate)
        self.assertIsNone(re.search(r"(^| )1\. ", gate), "Gate 2 lists its own sections again")

    def test_handoff_expects_the_short_receipt(self):
        part = flat(section(read("core", "skills", "session-handoff", "SKILL.md"), "## Expected delivery"))
        self.assertIn("result · criteria with test · checks and review · watch out · next action", part)
        self.assertNotIn("changes made · commands run", part)

    def test_cleanup_line_only_when_there_is_something(self):
        text = read("core", "skills", "setup-commit", "SKILL.md")
        self.assertIn("only when there is something to report", text)
        self.assertNotIn("Cleanup: none", text)

    def test_commit_and_push_follow_the_users_push_rule(self):
        commit = flat(read("core", "skills", "setup-commit", "SKILL.md"))
        self.assertNotIn("never push", commit)  # text and description
        for needle in ('"commit this" alone does not push', "follow the push rule of the user's instructions",
                       "no force, no delete, no tags", "run `git remote -v` in its own command", "wait for the ok"):
            self.assertIn(needle, commit)
        handoff = flat(read("core", "skills", "session-handoff", "SKILL.md"))
        self.assertIn("commit and push follow the user's instructions; without an exception there, a push needs the user's ok", handoff)
        for text in (commit, handoff):
            self.assertNotIn("sebabottero", text)


class Docs(unittest.TestCase):
    def test_reference_describes_the_short_receipt(self):
        text = flat(read("docs", "REFERENCE.md"))
        self.assertIn("**short closing receipt.**", text)
        for gone in ("learnings in the receipt", "after efficiency the receipt", "action log for the receipt",
                     "shows up in the receipt", "the receipt's action log"):
            self.assertNotIn(gone, text)

    def test_docs_describe_the_push_rule_and_the_skill_paths(self):
        row = next(line for line in read("docs", "cheatsheet.html").splitlines() if "<code>setup-commit</code></td>" in line)
        es, en = row.rsplit('<span data-l="en">', 1)  # the last cell
        self.assertNotIn("nunca push", es)
        self.assertNotIn("never push", en)
        self.assertIn("regla de push de tus instrucciones", es)
        self.assertIn("push rule of your instructions", en)
        reference = flat(read("docs", "REFERENCE.md"))
        for needle in ("`<dev root>`", "`<ai-setup>`", "skills are links", "`{{dev}}`",
                       '"commit this" alone never pushes', "follows the push rule of your instructions"):
            self.assertIn(needle, reference)
        layer = next(line for line in read("docs", "cheatsheet.html").splitlines() if ">Write a layer outside the repo</span>" in line)
        es, en = layer.rsplit('<span data-l="en">', 1)
        es = es.rsplit('<span data-l="es">', 1)[1]  # the last cell only
        for cell in (es, en):
            self.assertIn("<code>&lt;dev root&gt;</code>", cell)
            self.assertIn("<code>&lt;ai-setup&gt;</code>", cell)

    def test_cheatsheet_describes_it_in_both_languages(self):
        text = read("docs", "cheatsheet.html")
        tip = next(line for line in text.splitlines() if ">Al cerrar</span>" in line)
        es, en = tip.split('<span data-l="en">Every task', 1)
        self.assertIn("nunca más de 150", es)
        self.assertIn("never over 150", en)
        for gone in ("<b>Acciones</b>", "<b>Actions</b>", "bloque Efficiency", "an Efficiency block"):
            self.assertNotIn(gone, text)


if __name__ == "__main__":
    unittest.main()
