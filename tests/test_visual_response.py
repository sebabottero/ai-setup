"""Visual response: the `lang` preference, the visual-guides skill and `render_gate.py --prefs`. One test per criterion of
the ticket, named after it. Criterion 6: reviewers, testers and audit read criteria.md / plan.md, never a gate .html."""
import json, os, re, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "core", "guard"))
import layers

RENDER = os.path.join(ROOT, "core", "guard", "render_gate.py")
SKILL_DIR = os.path.join(ROOT, "core", "skills", "visual-guides")
TEMPLATES = os.path.join(SKILL_DIR, "templates")
NAMES = ("guide", "repo-doc")
EXTERNAL = re.compile(r"https?:|<link\b|\bsrc\s*=|@import|xmlns", re.I)

def run(*args, env=None):
    return subprocess.run([sys.executable, "-I", *args], capture_output=True, text=True, env=env)


def read(*path):
    with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
        return f.read()


class Preferences(unittest.TestCase):
    def test_1_layer_sets_lang_es_and_the_build_policy_carries_it(self):
        extra, home, build = tempfile.mkdtemp(), tempfile.mkdtemp(), tempfile.mkdtemp()
        for d in (extra, home, build):
            self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        os.makedirs(os.path.join(extra, "acme"))
        with open(os.path.join(extra, "acme", "policy.json"), "w") as f:
            json.dump({"lang": "es"}, f)
        layers.set_extra_roots([extra])
        self.addCleanup(layers.set_extra_roots, [])
        composed = layers.compose_policy(ROOT, ["core", "acme"])
        self.assertEqual(composed["lang"], "es")
        out = run(os.path.join(ROOT, "install.py"), "--home", home, "--build", build, "--tools", "claude",
                  "--layers-dir", extra, "--only", "acme")
        self.assertEqual(out.returncode, 0, out.stderr)
        with open(os.path.join(build, "policy.json")) as f:
            built = json.load(f)
        self.assertEqual(built["lang"], "es")
        self.assertIn("preferences: lang=es", out.stdout)

    def test_1_with_no_layer_setting_them_the_default_is_lang_en(self):
        layers.set_extra_roots([])
        composed = layers.compose_policy(ROOT, ["core"])
        self.assertEqual(composed["lang"], "en")
        self.assertEqual(layers.preferences({}), {"lang": "en"})
        home, build = tempfile.mkdtemp(), tempfile.mkdtemp()
        for d in (home, build):
            self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        out = run(os.path.join(ROOT, "install.py"), "--home", home, "--build", build, "--tools", "claude", "--only", "core")
        self.assertEqual(out.returncode, 0, out.stderr)
        with open(os.path.join(build, "policy.json")) as f:
            built = json.load(f)
        self.assertEqual(built["lang"], "en")

    def test_1_dry_run_shows_the_new_skill_and_the_preferences(self):
        home, build = tempfile.mkdtemp(), tempfile.mkdtemp()
        for d in (home, build):
            self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        out = run(os.path.join(ROOT, "install.py"), "--dry-run", "--home", home, "--build", build, "--tools", "claude", "--only", "core")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("skills/visual-guides", out.stdout)
        self.assertIn("preferences: lang=en", out.stdout)

    def test_1_prefs_prints_the_defaults_or_what_the_policy_file_sets(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        for content, want in (({"dev_root": "~"}, "lang=en\n"), ({"lang": "es"}, "lang=es\n")):
            pol = os.path.join(d, "policy.json")
            with open(pol, "w") as f:
                json.dump(content, f)
            env = dict(os.environ, AI_SETUP_POLICY=pol)
            out = run(RENDER, "--prefs", env=env)
            self.assertEqual((out.returncode, out.stdout), (0, want), out.stderr)


class Skill(unittest.TestCase):
    def test_2_skill_is_installed_takes_lang_from_the_preference_and_offers_the_two_templates(self):
        home, build = tempfile.mkdtemp(), tempfile.mkdtemp()
        for d in (home, build):
            self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        out = run(os.path.join(ROOT, "install.py"), "--home", home, "--build", build, "--tools", "claude", "--only", "core")
        self.assertEqual(out.returncode, 0, out.stderr)
        link = os.path.join(home, ".claude", "skills", "visual-guides")
        self.assertTrue(os.path.exists(os.path.join(link, "SKILL.md")), "skill not installed")
        text = read("core", "skills", "visual-guides", "SKILL.md")
        self.assertIn("`lang`", text)
        self.assertIn("render_gate.py --prefs", text)
        self.assertNotIn("Spanish", text)
        self.assertNotIn("Gate pages", text)
        for name in NAMES:
            self.assertIn(f"`{name}`", text)
            self.assertTrue(os.path.isfile(os.path.join(TEMPLATES, name + ".html")), name)

    def test_2_each_template_fills_into_one_self_contained_page_with_no_external_url(self):
        for name in NAMES:
            raw = read("core", "skills", "visual-guides", "templates", name + ".html")
            self.assertNotRegex(raw, EXTERNAL, name)
            page = re.sub(r"\{\{(TITLE|BODY)\}\}", lambda m: {"TITLE": "T", "BODY": "<p>b</p>"}[m.group(1)], raw)
            self.assertNotIn("{{", page, name)
            self.assertIn("<style>", page)
            self.assertEqual(page.count("<html"), 1)
            self.assertIn("prefers-color-scheme", page)

    def test_2_skill_keeps_the_generic_guide_structure(self):
        text = read("core", "skills", "visual-guides", "SKILL.md")
        for part in ("Title + one line", "Step by step", "Real example", "If it fails", "Last line"):
            self.assertIn(part, text)


def html_mentions(texts):
    """The files (name -> text) that mention a .html."""
    return [name for name, text in texts.items() if re.search(r"\.html\b", text)]


class AgentsReadTheMarkdown(unittest.TestCase):
    READERS = ("core/agents/sub-tester.md", "core/agents/sub-review.md",
               "core/skills/ai-audit/SKILL.md", "core/skills/ai-audit/audit.py")

    def test_6_sub_tester_sub_review_and_ai_audit_never_read_a_gate_html(self):
        self.assertEqual(html_mentions({rel: read(*rel.split("/")) for rel in self.READERS}), [])
        for rel in self.READERS[:2]:
            self.assertIn("criteria.md", read(*rel.split("/")), rel)
        self.assertIn("criteria.md", read("core", "skills", "ai-audit", "audit.py"))

    def test_6_the_check_fails_when_a_reader_is_made_to_read_criteria_html(self):
        """Mutation on in-memory copies: the real files are never touched."""
        for rel in self.READERS:
            text = read(*rel.split("/"))
            self.assertEqual(html_mentions({rel: text}), [], rel)
            self.assertEqual(html_mentions({rel: text + "\nread criteria.html\n"}), [rel])
            self.assertEqual(html_mentions({rel: text + "\nopen plan.html"}), [rel])

    def test_6_audit_does_not_count_a_handoff_that_only_has_criteria_html(self):
        dev, repo = tempfile.mkdtemp(), tempfile.mkdtemp()
        for d in (dev, repo):
            self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        os.makedirs(os.path.join(dev, "handoffs", "x"))
        with open(os.path.join(dev, "handoffs", "x", "criteria.html"), "w") as f:
            f.write("<p>1. Given a, then b.</p>")
        audit = os.path.join(ROOT, "core", "skills", "ai-audit", "audit.py")
        out = run(audit, "--dev-root", dev, repo)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertRegex(out.stdout, r"criteria: none")


if __name__ == "__main__":
    unittest.main()
