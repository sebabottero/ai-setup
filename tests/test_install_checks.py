"""install.py runs the `check` of the bootstrap.json steps marked "on_install": it warns and prints the fix, never fixes."""
import json, os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


def step(name, check="false", run='touch "$HOME/fixed"', **extra):
    return {"name": name, "check": check, "run": run, "on_install": True, **extra}


class OnInstall(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home, self.build, self.layers = (os.path.join(tmp.name, n) for n in ("home", "build", "layers"))
        os.makedirs(self.home)
        os.makedirs(os.path.join(self.layers, "demo"))
        with open(os.path.join(self.layers, "demo", "AGENTS.md"), "w") as f:
            f.write("demo\n")

    def manifest(self, *steps, text=None):
        with open(os.path.join(self.layers, "demo", "bootstrap.json"), "w") as f:
            f.write(json.dumps({"steps": list(steps)}) if text is None else text)

    def install(self, *extra, setup=""):
        code = f"import sys; sys.path.insert(0, {ROOT!r}); import install\n{setup}\ninstall.main()"
        r = subprocess.run([sys.executable, "-I", "-c", code, "--home", self.home, "--build", self.build,
                            "--tools", "codex", "--layers-dir", self.layers, *extra], capture_output=True, text=True, timeout=60, input="data\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def in_home(self, name):
        return os.path.exists(os.path.join(self.home, name))

    def layer(self, name, *steps):
        folder = os.path.join(self.layers, name)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "AGENTS.md"), "w") as f:
            f.write(name + "\n")
        with open(os.path.join(folder, "bootstrap.json"), "w") as f:
            json.dump({"steps": list(steps)}, f)

    def tree(self):
        found = {}
        for base, dirs, files in os.walk(self.home):
            for name in dirs + files:
                path = os.path.join(base, name)
                st = os.lstat(path)
                found[os.path.relpath(path, self.home)] = (st.st_mode, st.st_size, st.st_mtime_ns)
        return found

    def test_criterion_1_given_a_marked_step_whose_check_fails_the_output_names_the_step_and_its_fix(self):
        # every way a check can fail: false, another exit code, a missing command
        self.manifest(*(step(f"Step {i}", check=c, run=f'touch "$HOME/fixed-{i}"')
                        for i, c in enumerate(["false", "exit 2", "no-such-command-xyz"])))
        out = self.install()
        for i in range(3):
            self.assertIn(f'Step {i}: check failed\n  fix: touch "$HOME/fixed-{i}"', out)
            self.assertFalse(self.in_home(f"fixed-{i}"))  # `run` is never executed
        self.assertLess(out.index("Step 2"), out.index("\ndone."))

    def test_criterion_2_given_every_check_passes_the_install_output_gains_no_warning(self):
        self.install()
        self.install()  # the second run still renders policy.json; from the third on the output is stable
        without = self.install()
        self.manifest(step("A", check="true"), step("B", check='test "$HOME" != ""'))
        self.assertEqual(self.install(), without)

    def test_criterion_3_given_dry_run_nothing_under_the_home_folder_is_written_with_the_current_checks(self):
        self.manifest(step("Writer", check='touch "$HOME/ran"; false'))
        self.layer("other", step("Other writer", check='touch "$HOME/ran-too"'))
        with open(os.path.join(self.home, "keep"), "w") as f:
            f.write("mine\n")
        before = self.tree()
        out = self.install("--dry-run")
        self.assertEqual(self.tree(), before)
        self.assertIn("would check: Writer", out)
        self.assertIn("would check: Other writer", out)
        self.assertNotIn("fix:", out)

    def test_criterion_4_the_engine_stays_generic_no_dev_map_or_personal_path_in_engine_code(self):
        paths = [os.path.join(ROOT, "install.py")]
        for top in ("core", "adapters"):
            for base, dirs, files in os.walk(os.path.join(ROOT, top)):
                dirs[:] = [d for d in dirs if d != "__pycache__"]
                paths += [os.path.join(base, n) for n in files]
        for path in paths:
            with open(path, errors="replace") as f:
                code = f.read()
            for text in ("dev-map", "dev_map", "Dev/AGENTS.md", "ai-setup-personal"):
                self.assertNotIn(text, code, path)

    def test_every_selected_layer_is_checked_even_after_a_broken_one(self):
        self.manifest(text="{not json")
        self.layer("second", step("From second"))
        self.layer("third", step("From third"))
        out = self.install()
        self.assertIn("From second", out)
        self.assertIn("From third", out)

    def test_check_sees_the_target_home(self):
        self.manifest(step("Home", check=f'test "$HOME" = "{self.home}"'))
        self.assertNotIn("check failed", self.install())

    def test_check_output_is_not_shown_and_stdin_is_empty(self):
        noisy = "echo NOISE-OUT; echo NOISE-ERR >&2; printf '\\377\\376'; head -c 2000000 /dev/zero"
        self.manifest(step("Noisy pass", check=noisy), step("Noisy fail", check=noisy + "; false"),
                      step("Reader", check="! read line"))
        out = self.install()
        self.assertNotIn("NOISE", out)
        self.assertNotIn("Noisy pass", out)
        self.assertNotIn("Reader", out)
        self.assertIn("Noisy fail: check failed", out)

    def test_background_child_of_a_check_does_not_hang_the_install(self):
        # the helper gives up after 60 s; a child holding a captured pipe would outlive that
        pid = os.path.join(self.home, "pid")
        self.manifest(step("Daemon", check=f'sleep 90 & echo $! > "{pid}"'))
        try:
            out = self.install()
        finally:
            if os.path.exists(pid):
                with open(pid) as f:
                    os.kill(int(f.read()), 9)
        self.assertNotIn("Daemon", out)
        self.assertIn("\ndone.", out)

    def test_odd_shaped_manifests_and_values_never_break_the_install(self):
        warned = ["", "null", "7", '"text"', '{"steps": null}', '{"steps": "ab"}', '{"steps": {"a": 1}}',
                  '{"steps": [null]}', '{"steps": [[]]}', "[" * 100000]
        warned += [json.dumps({"steps": [step("Odd", check=c)]}) for c in (None, 5, "true\0")]
        for text in warned:
            self.manifest(text=text)
            out = self.install()
            self.assertIn(os.path.join("demo", "bootstrap.json"), out, text[:60])
            self.assertEqual(out.count("⚠"), 1, text[:60])
            self.assertIn("\ndone.", out, text[:60])
        for text in ("{}", '{"steps": []}'):
            self.manifest(text=text)
            self.assertNotIn("⚠", self.install(), text)

    def test_only_a_true_mark_counts(self):
        self.manifest(*(step(f"Mark {m!r}", on_install=m) for m in (1, "yes", False, None, [True])))
        out = self.install()
        self.assertNotIn("Mark", out)

    def test_passing_check_and_unmarked_steps_add_no_warning(self):
        self.manifest(step("Fine", check='test -d "$HOME"'),
                      {"name": "Unmarked", "check": "false", "run": "true"},
                      step("Text mark", on_install="true"))
        out = self.install()
        for text in ("⚠", "fix:", "Unmarked", "Text mark"):
            self.assertNotIn(text, out)

    def test_unselected_layer_is_not_checked(self):
        self.manifest(step("Demo map", check='touch "$HOME/ran"; false'))
        self.assertNotIn("Demo map", self.install("--only", "core"))
        self.assertFalse(self.in_home("ran"))

    def test_uninstall_checks_nothing(self):
        self.manifest(step("Demo map", check='touch "$HOME/ran"; false'))
        self.assertNotIn("Demo map", self.install("--uninstall", "demo"))
        self.assertFalse(self.in_home("ran"))

    def test_slow_check_counts_as_failed(self):
        self.manifest(step("Slow", check="exec sleep 30"))
        out = self.install(setup="install.CHECK_TIMEOUT = 0.2")
        self.assertIn("Slow", out)
        self.assertIn("fix:", out)

    def test_bad_step_is_reported_and_the_others_still_run(self):
        self.manifest("not a step", {"name": "No run", "check": "false", "on_install": True}, step("Good one"))
        out = self.install()
        self.assertEqual(out.count(os.path.join("demo", "bootstrap.json")), 2)
        self.assertIn("Good one", out)

    def test_bad_manifest_is_reported_and_the_install_finishes(self):
        for text in ("{not json", "[]", '{"steps": 5}'):
            self.manifest(text=text)
            out = self.install()
            self.assertIn(os.path.join("demo", "bootstrap.json"), out, text)
            self.assertIn("\ndone.", out, text)


if __name__ == "__main__":
    unittest.main()
