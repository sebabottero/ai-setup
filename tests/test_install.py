"""Smoke test: a full install into a throwaway home, for every tool, then a second run that changes nothing."""
import json, os, re, subprocess, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
FIXTURES = os.path.join(ROOT, "tests", "fixtures", "layers")  # a `work` layer with sandbox settings


BUILD = tempfile.mkdtemp()  # keep the real build/ (read by the running guard) out of the tests


def install(home, *extra):
    return subprocess.run([sys.executable, "-I", os.path.join(ROOT, "install.py"), "--home", home, "--build", BUILD,
                           "--tools", "claude,opencode,codex", "--layers-dir", FIXTURES, *extra], capture_output=True, text=True)


PLACEHOLDER = re.compile(r"\{\{(AI_SETUP|DEV|LAYER|LAYERS)\}\}")  # {{TITLE}} and {{BODY}} are template fields


def placeholders(path):
    """`file:line` of every install placeholder left in a text file."""
    try:
        with open(path, encoding="utf-8") as f:
            return [f"{path}:{n}" for n, line in enumerate(f, 1) if PLACEHOLDER.search(line)]
    except UnicodeDecodeError:  # not a text file
        return []


class Install(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.mkdtemp()
        cls.run1 = install(cls.home)

    def text(self, *path):
        with open(os.path.join(self.home, *path)) as f:
            return f.read()

    def load(self, *path):
        return json.loads(self.text(*path))

    def test_runs(self):
        self.assertEqual(self.run1.returncode, 0, self.run1.stderr)

    def test_action_trace_is_a_pretooluse_bash_hook(self):
        groups = self.load(".claude", "settings.json")["hooks"]["PreToolUse"]
        hit = [g for g in groups for h in g["hooks"] if "action_trace.py" in h["command"]]
        self.assertEqual(len(hit), 1)
        self.assertEqual(hit[0]["matcher"], "Bash")
        self.assertTrue(os.path.exists(os.path.join(self.home, ".claude", "hooks", "action_trace.py")))

    def test_ask_outcome_hook_is_registered_for_its_four_events(self):
        hooks = self.load(".claude", "settings.json")["hooks"]
        for event in ("PostToolUse", "PostToolUseFailure", "SessionEnd", "SessionStart"):
            self.assertEqual(sum("ask_outcome.py" in h["command"] for g in hooks[event] for h in g["hooks"]), 1, event)
        self.assertTrue(os.path.exists(os.path.join(self.home, ".claude", "hooks", "ask_outcome.py")))

    def test_marker_edit_hook_is_registered_for_edit_tools_before_only(self):
        hooks = self.load(".claude", "settings.json")["hooks"]
        hit = [(e, g) for e, gs in hooks.items() for g in gs for h in g["hooks"] if "marker_edit.py" in h["command"]]
        self.assertEqual([e for e, _ in hit], ["PreToolUse"])
        for tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
            self.assertIn(tool, hit[0][1]["matcher"].split("|"))
        self.assertTrue(os.path.exists(os.path.join(self.home, ".claude", "hooks", "marker_edit.py")))

    def test_a_new_install_has_nothing_of_the_scoped_edit_hook(self):
        self.assertNotIn("scoped_edit", self.text(".claude", "settings.json"))
        self.assertFalse(os.path.lexists(os.path.join(self.home, ".claude", "hooks", "scoped_edit.py")))

    def test_every_protected_path_keeps_its_native_ask_rule(self):
        sys.path.insert(0, ROOT)
        import install
        s = self.load(".claude", "settings.json")
        pol = install.layerlib.compose_policy(ROOT, install.layerlib.present(ROOT))
        with mock.patch.object(install, "HOME", self.home):
            paths = install.protected_paths(pol)
        self.assertTrue(paths)
        for p in paths:
            self.assertIn(f"Edit(/{p})", s["permissions"]["ask"], p)
        self.assertIn(f"{ROOT}/core/guard/**", s["sandbox"]["filesystem"]["denyWrite"])  # the sandbox wall is untouched

    def test_installing_from_a_ticket_worktree_keeps_every_native_ask_rule_too(self):
        sys.path.insert(0, ROOT)
        import install
        pol = install.layerlib.compose_policy(ROOT, install.layerlib.present(ROOT))
        for root in (ROOT, os.path.join(self.home, "Dev", "worktrees", "ai-setup", "t9")):  # the main checkout, then a worktree
            with mock.patch.object(install, "HOME", self.home), mock.patch.object(install, "ROOT", root):
                paths = install.protected_paths(pol)
                asks = install.claude_lists(pol)[("permissions", "ask")]
            self.assertGreaterEqual(len(paths), 10)
            self.assertEqual([p for p in paths if f"Edit(/{p})" not in asks], [], root)

    def test_installing_from_a_ticket_worktree_is_reported_loudly(self):
        sys.path.insert(0, ROOT)
        import install
        pol = {"dev_root": "~/Dev"}
        with mock.patch.object(install, "HOME", self.home):
            for root, bad in ((os.path.join(self.home, "Dev", "worktrees", "ai-setup", "t9"), True),
                              (os.path.join(self.home, "Dev", "repos", "ai-setup"), False)):
                with mock.patch.object(install, "ROOT", root):
                    self.assertEqual(bool(install.worktree_install_problem(pol)), bool(bad), root)

    def test_claude(self):
        s = self.load(".claude", "settings.json")
        commands = [h["command"] for groups in s["hooks"].values() for g in groups for h in g["hooks"]]
        self.assertTrue(any("policy_guard.py" in c for c in commands))
        self.assertTrue(any("context_notice.py" in c for c in commands))
        self.assertTrue(any("tune_notice.py" in c for c in commands))
        self.assertTrue(os.path.exists(os.path.join(self.home, ".claude", "hooks", "policy_guard.py")))
        self.assertEqual(s["permissions"]["defaultMode"], "auto")
        self.assertEqual(s["model"], "opusplan")  # Opus to plan, Sonnet to execute
        self.assertEqual(s["env"]["CLAUDE_CODE_SUBAGENT_MODEL"], "sonnet")  # general-purpose does not inherit Opus
        self.assertIn("\neffort: high\n", self.text(".claude", "agents", "sub-review.md"))
        self.assertIn("\neffort: low\n", self.text(".claude", "agents", "leaf-verify.md"))
        self.assertNotIn("effort:", self.text(".claude", "agents", "sub-tester.md"))
        self.assertIn("sonnet", self.text(".claude", "agents", "sub-builder.md"))  # the writer runs on the balanced model
        self.assertIn(f"Edit(/{ROOT}/core/policy.json)", s["permissions"]["ask"])
        self.assertFalse([r for r in s["permissions"]["ask"] if r.startswith("Bash(")])  # a native rule would hide the guard's label
        box = s["sandbox"]
        self.assertTrue(box["enabled"])
        self.assertFalse(box["allowUnsandboxedCommands"])  # core never opts in: only a layer's policy can
        self.assertNotIn("docker *", box["excludedCommands"])
        self.assertIn("~/**/.env.local", box["filesystem"]["denyRead"])
        self.assertIn(f"{ROOT}/core/guard/**", box["filesystem"]["denyWrite"])
        self.assertIn("github.com", box["network"]["allowedDomains"])
        self.assertIn("~/.local/share/NuGet", box["filesystem"]["allowWrite"])  # the work fixture layer adds it
        self.assertTrue(box["enableWeakerNetworkIsolation"])  # set by the work fixture layer
        self.assertTrue(os.path.isfile(os.path.join(self.home, ".claude", "skills", "ticket-flow", "SKILL.md")))

    def test_opencode(self):
        c = self.load(".config", "opencode", "opencode.json")
        self.assertEqual(c["share"], "disabled")
        self.assertIn(os.path.join(ROOT, "core", "skills"), c["skills"])
        self.assertIn({"action": "edit", "resource": f"{ROOT}/core/policy.json", "effect": "ask"}, c["permissions"])
        plugin = self.text(".config", "opencode", "plugins", "ai-setup-guard.js")
        self.assertIn(os.path.join(ROOT, "core", "guard", "guard.py"), plugin)
        meta = self.text(".config", "opencode", "agents", "meta-setup.md")
        self.assertLess(meta.index('"allow"'), meta.index(f'"{ROOT}/core/policy.json", effect: "ask"'))

    def test_codex(self):
        self.assertTrue(os.path.islink(os.path.join(self.home, ".codex", "AGENTS.md")))
        skills = os.path.join(self.home, ".codex", "skills")
        self.assertTrue(os.path.islink(os.path.join(skills, "ticket-flow")))  # a core skill
        self.assertTrue(os.path.islink(os.path.join(skills, "me-skill")))  # a fixture layer's skill
        self.assertFalse(os.path.exists(os.path.join(self.home, ".codex", "agents")))  # Codex gets no agents or guard

    def test_no_installed_skill_keeps_a_placeholder(self):
        opencode = self.load(".config", "opencode", "opencode.json")["skills"]
        left = []
        for tool, folders in (("claude", [os.path.join(self.home, ".claude", "skills")]),
                              ("codex", [os.path.join(self.home, ".codex", "skills")]), ("opencode", opencode)):
            files = [os.path.join(d, n) for folder in folders for d, _, names in os.walk(folder, followlinks=True) for n in names]
            self.assertTrue([f for f in files if f.endswith("SKILL.md")], f"no skills found for {tool}")
            left += [hit for f in files for hit in placeholders(f)]
        self.assertEqual(sorted(set(left)), [])

    def test_the_instructions_of_each_tool_define_the_two_skill_paths(self):
        with open(os.path.join(BUILD, "policy.json")) as f:
            dev = json.load(f).get("dev_root", "~")
        opencode = self.load(".config", "opencode", "opencode.json")["instructions"]
        for path in (os.path.join(self.home, ".claude", "CLAUDE.md"), os.path.join(self.home, ".codex", "AGENTS.md"), *opencode):
            with open(path, encoding="utf-8") as f:
                text = f.read()
            self.assertIn(f"`<dev root>` is `{dev}`", text, path)
            self.assertIn(f"`<ai-setup>` is `{ROOT}`", text, path)
            self.assertEqual(placeholders(path), [])

    def test_second_run_changes_nothing(self):
        out = install(self.home).stdout
        self.assertNotRegex(out, r"(?m)^(write|link|backup|remove) ")


class RetiredHooks(unittest.TestCase):
    OLD = {"type": "command", "command": 'python3 -I "$HOME/.claude/hooks/drive_trace.py"', "timeout": 5}
    USER = {"type": "command", "command": "my-own-hook.sh"}

    def test_old_entry_is_dropped_and_user_hooks_stay(self):
        home = tempfile.mkdtemp()
        os.makedirs(os.path.join(home, ".claude"))
        path = os.path.join(home, ".claude", "settings.json")
        with open(path, "w") as f:
            json.dump({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [self.OLD]},
                                                {"matcher": "Bash", "hooks": [self.USER, dict(self.OLD)]}]}}, f)
        self.assertEqual(install(home).returncode, 0)
        with open(path) as f:
            first = f.read()
        hooks = json.loads(first)["hooks"]["PreToolUse"]
        commands = [h["command"] for g in hooks for h in g["hooks"]]
        self.assertFalse([c for c in commands if "drive_trace.py" in c])
        self.assertIn("my-own-hook.sh", commands)
        self.assertTrue([c for c in commands if "policy_guard.py" in c])
        self.assertTrue(all(g["hooks"] for g in hooks))
        self.assertEqual(install(home).returncode, 0)
        with open(path) as f:
            self.assertEqual(f.read(), first)


class GuardHookBlocksOnFailure(unittest.TestCase):
    """Claude Code runs the command when a hook dies or times out, unless its entry says onFailure: block."""
    def hooks(self, home):
        with open(os.path.join(home, ".claude", "settings.json")) as f:
            return [h for gs in json.load(f)["hooks"].values() for g in gs for h in g["hooks"]]

    def check(self, home):
        hooks = self.hooks(home)
        ours = [h for h in hooks if h["command"] == 'python3 -I "$HOME/.claude/hooks/policy_guard.py"']
        self.assertEqual([h.get("onFailure") for h in ours], ["block"])
        self.assertEqual([h["command"] for h in hooks if "onFailure" in h], [ours[0]["command"]])

    def test_a_new_install(self):
        home = tempfile.mkdtemp()
        self.assertEqual(install(home).returncode, 0)
        self.check(home)

    def test_criterion_4_on_a_new_install_a_second_install_changes_nothing(self):
        home = tempfile.mkdtemp()
        path = os.path.join(home, ".claude", "settings.json")
        self.assertEqual(install(home).returncode, 0)
        with open(path) as f:
            first = f.read()
        self.assertEqual(install(home).returncode, 0)
        with open(path) as f:
            self.assertEqual(f.read(), first)

    def test_an_existing_install_is_upgraded_and_the_users_hooks_stay(self):
        home = tempfile.mkdtemp()
        os.makedirs(os.path.join(home, ".claude"))
        path = os.path.join(home, ".claude", "settings.json")
        old = {"type": "command", "command": 'python3 -I "$HOME/.claude/hooks/policy_guard.py"', "timeout": 10}
        user = [{"type": "command", "command": "my-own-hook.sh"}, {"type": "command", "command": "python3 ~/mine/policy_guard.py"}]
        with open(path, "w") as f:
            json.dump({"hooks": {"PreToolUse": [{"matcher": "Bash|mcp__.*", "hooks": [old, *user]}]}}, f)
        self.assertEqual(install(home).returncode, 0)
        self.check(home)
        for hook in user:
            self.assertIn(hook, self.hooks(home))
        with open(path) as f:
            first = f.read()
        self.assertEqual(install(home).returncode, 0)
        with open(path) as f:
            self.assertEqual(f.read(), first)


class OldScopedEditInstall(unittest.TestCase):
    """An install from before scoped approvals were removed: settings.json entries on two events and a link whose target
    `git pull` deleted."""
    OLD = {"type": "command", "command": 'python3 -I "$HOME/.claude/hooks/scoped_edit.py"', "timeout": 10}
    EDITS = "Edit|Write|MultiEdit|NotebookEdit"

    def test_it_is_cleaned_up_and_an_open_session_still_denies_a_marker_edit(self):
        home = tempfile.mkdtemp()
        hooks = os.path.join(home, ".claude", "hooks")
        os.makedirs(hooks)
        path = os.path.join(home, ".claude", "settings.json")
        with open(path, "w") as f:
            json.dump({"hooks": {e: [{"matcher": self.EDITS, "hooks": [self.OLD]}] for e in ("PreToolUse", "PostToolUse")}}, f)
        link = os.path.join(hooks, "scoped_edit.py")
        os.symlink(os.path.join(ROOT, "adapters", "claude", "hooks", "scoped_edit.py"), link)
        run = install(home)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertNotIn("scoped_edit", run.stderr)
        with open(path) as f:
            first = f.read()
        self.assertNotIn("scoped_edit", first)
        self.assertEqual(os.path.realpath(link), os.path.join(ROOT, "adapters", "claude", "hooks", "marker_edit.py"))
        sessions = os.path.join(home, "sessions")
        event = {"hook_event_name": "PreToolUse", "tool_name": "Write", "tool_input": {"file_path": os.path.join(sessions, "s1", "autonomous")}, "cwd": home}
        out = subprocess.run([sys.executable, "-I", link], input=json.dumps(event), capture_output=True, text=True,
                             env={**os.environ, "AI_SETUP_SESSIONS_DIR": sessions, "AI_SETUP_GUARD_LOG": "off"})
        self.assertEqual(json.loads(out.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")
        again = install(home)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertNotRegex(again.stdout, r"(?m)^(write|link|backup|remove) ")


class MarkerEditSelfCheck(unittest.TestCase):
    GOOD = {"hooks": {"PreToolUse": [{"matcher": "Edit|Write|MultiEdit|NotebookEdit", "hooks": [
        {"type": "command", "command": 'python3 -I "$HOME/.claude/hooks/marker_edit.py"'}]}]}}

    def test_the_marker_edit_hook_passes_the_install_self_check(self):
        sys.path.insert(0, ROOT)
        import install
        self.assertIsNone(install.marker_edit_problem())

    def test_a_missing_marker_edit_hook_is_a_problem(self):
        sys.path.insert(0, ROOT)
        import install
        real = install.ADAPTERS
        install.ADAPTERS = os.path.join(tempfile.mkdtemp(), "nowhere")
        try:
            self.assertIsNotNone(install.marker_edit_problem())
        finally:
            install.ADAPTERS = real

    def test_an_unregistered_hook_is_reported(self):
        sys.path.insert(0, ROOT)
        import install
        check = install.guard.marker_hook_problem
        self.assertIsNone(check(self.GOOD))
        self.assertIn("marker_edit.py", check({}))
        self.assertIn("marker_edit.py", check({"hooks": {"PreToolUse": [dict(self.GOOD["hooks"]["PreToolUse"][0], matcher="Bash")]}}))

    def session_start(self, settings):
        home = tempfile.mkdtemp()
        os.makedirs(os.path.join(home, ".claude"))
        with open(os.path.join(home, ".claude", "settings.json"), "w") as f:
            json.dump(settings, f)
        env = dict(os.environ, HOME=home, AI_SETUP_SESSIONS_DIR="off", AI_SETUP_PENDING_DIR="off")
        out = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "adapters", "claude", "hooks", "ask_outcome.py")],
                             input=json.dumps({"hook_event_name": "SessionStart", "session_id": "s1", "cwd": home}),
                             capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout

    def test_session_start_warns_when_the_hook_is_not_registered(self):
        self.assertIn("marker_edit.py", self.session_start({}))
        self.assertEqual(self.session_start(self.GOOD).strip(), "")


class GuardCheck(unittest.TestCase):
    def test_the_hook_asks_for_a_push(self):
        sys.path.insert(0, ROOT)
        import install
        self.assertIsNone(install.guard_problem())

    def test_a_missing_hook_is_a_problem(self):
        sys.path.insert(0, ROOT)
        import install
        real = install.ADAPTERS
        install.ADAPTERS = os.path.join(tempfile.mkdtemp(), "nowhere")
        try:
            self.assertIsNotNone(install.guard_problem())
        finally:
            install.ADAPTERS = real


class PushAllowRules(unittest.TestCase):
    """D13: push_allow becomes Claude permissions.allow rules for the same pushes the guard lets run; the hook still asks on a tainted line."""
    ALLOW = {"remotes": ["origin", "fork"], "branches": ["ai/*", "release"]}

    def setUp(self):
        sys.path.insert(0, ROOT)
        sys.path.insert(0, os.path.join(ROOT, "core", "guard"))
        import install, layers
        self.install, self.layers = install, layers
        patch = mock.patch.object(install, "HOME", "/Users/x")  # set by main() in a real run
        patch.start()
        self.addCleanup(patch.stop)
        self.core = layers.compose_policy(ROOT, ["core"])

    def rules(self, allow):
        return [r for r in self.install.claude_lists(dict(self.core, push_allow=allow))[("permissions", "allow")] if r.startswith("Bash(git push ")]

    def test_each_remote_and_branch_gets_a_rule_and_the_upstream_variants(self):
        rules = self.rules(self.ALLOW)
        self.assertEqual(len(rules), 2 * 2 * 3)
        for r in ["Bash(git push origin ai/*)", "Bash(git push -u origin ai/*)", "Bash(git push --set-upstream origin ai/*)",
                  "Bash(git push fork release)", "Bash(git push -u fork release)", "Bash(git push --set-upstream origin release)"]:
            self.assertIn(r, rules)

    def test_none_without_push_allow(self):
        self.assertEqual(self.rules({}), [])
        self.assertEqual(self.rules({"remotes": ["origin"]}), [])
        self.assertEqual(self.rules({"branches": ["ai/*"]}), [])
        self.assertEqual([r for r in self.install.claude_lists(self.core)[("permissions", "allow")] if "git push" in r], [])

    def test_only_a_literal_branch_or_a_prefix_glob_with_safe_characters(self):
        branches = ["*", "ai*", "*/x", "a?b", "a[bc]", "ai/**", "ai/*/x", "ai/x y", "a;b", "a$B", "ai/`x`", "(x)", "a'b", "-f", "", "ai/..", "ai/x\\n", "/*"]
        self.assertEqual(self.rules({"remotes": ["origin"], "branches": branches}), [])
        self.assertEqual(self.rules({"remotes": ["or igin", "o;x", "*", "o*", "-u", ""], "branches": ["ai/*"]}), [])
        self.assertEqual(len(self.rules({"remotes": ["origin"], "branches": ["ai/*", "my-topic", "a.b/c_d/*"]})), 9)

    def test_every_generated_rule_is_allowed_by_the_guard(self):
        self.assertEqual(self.install.lint_policy(dict(self.core, push_allow=self.ALLOW)), [])

    def test_a_branch_the_guard_rejects_gets_no_rule_and_does_not_fail_the_lint(self):
        allow = {"remotes": ["origin"], "branches": ["x.lock", "ai/x.", "refs/heads/ai/*"]}
        self.assertEqual(self.rules(allow), [])
        self.assertEqual(len(self.rules(dict(allow, branches=["x.lock", "ai/*"]))), 3)  # ai/* is kept
        self.assertEqual(self.install.lint_policy(dict(self.core, push_allow=allow)), [])

    def test_a_policy_with_such_branches_still_installs(self):
        home, layers_dir = tempfile.mkdtemp(), tempfile.mkdtemp()
        os.makedirs(os.path.join(layers_dir, "odd"))
        with open(os.path.join(layers_dir, "odd", "policy.json"), "w") as f:
            json.dump({"push_allow": {"remotes": ["origin"], "branches": ["x.lock", "ai/x.", "refs/heads/ai/*"]}}, f)
        done = install(home, "--layers-dir", layers_dir, "--with", "odd")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        with open(os.path.join(home, ".claude", "settings.json")) as f:
            self.assertEqual([r for r in json.load(f)["permissions"]["allow"] if "git push" in r], [])

    def test_install_adds_the_rules_and_uninstall_subtracts_them(self):
        home, layers_dir = tempfile.mkdtemp(), tempfile.mkdtemp()
        os.makedirs(os.path.join(layers_dir, "pusher"))
        with open(os.path.join(layers_dir, "pusher", "policy.json"), "w") as f:
            json.dump({"push_allow": {"remotes": ["origin"], "branches": ["ai/*"]}}, f)
        path = os.path.join(home, ".claude", "settings.json")

        def allow():
            with open(path) as f:
                return json.load(f)["permissions"]["allow"]
        done = install(home, "--layers-dir", layers_dir, "--with", "pusher")
        self.assertEqual(done.returncode, 0, done.stderr)
        for r in ["Bash(git push origin ai/*)", "Bash(git push -u origin ai/*)", "Bash(git push --set-upstream origin ai/*)"]:
            self.assertIn(r, allow())
        gone = install(home, "--layers-dir", layers_dir, "--uninstall", "pusher")
        self.assertEqual(gone.returncode, 0, gone.stderr)
        self.assertEqual([r for r in allow() if "git push" in r], [])


class UnsandboxedOptIn(unittest.TestCase):
    def test_off_unless_a_layer_opts_in(self):
        sys.path.insert(0, ROOT)
        import install
        self.assertFalse(install.allow_unsandboxed({}))
        self.assertFalse(install.allow_unsandboxed({"sandbox": {"allow_unsandboxed_commands": False}}))
        self.assertFalse(install.allow_unsandboxed({"sandbox": {"allow_unsandboxed_commands": "yes"}}))
        self.assertTrue(install.allow_unsandboxed({"sandbox": {"allow_unsandboxed_commands": True}}))

    def test_layers_merge_with_or(self):
        sys.path.insert(0, os.path.join(ROOT, "core", "guard"))
        import layers
        merged = layers.merge_policies([{"sandbox": {"allow_unsandboxed_commands": False}},
                                        {"sandbox": {"allow_unsandboxed_commands": True}}])
        self.assertTrue(merged["sandbox"]["allow_unsandboxed_commands"])


class OpencodeSandbox(unittest.TestCase):
    """Criterion 13: an opt-in srt wall for OpenCode, built from policy.json; off = nothing changes."""
    @classmethod
    def setUpClass(cls):
        cls.off, cls.on = tempfile.mkdtemp(), tempfile.mkdtemp()
        cls.run_off, cls.run_on = install(cls.off), install(cls.on, "--opencode-sandbox")

    def files(self, home):
        out = {}
        for d, _, names in os.walk(home):
            if ".ai-setup-backups" in d:
                continue
            for n in names:
                p = os.path.join(d, n)
                if os.path.islink(p):
                    text = os.readlink(p)
                else:
                    with open(p) as f:
                        text = f.read()
                out[os.path.relpath(p, home)] = text.replace(home, "<home>")
        return out

    def test_both_runs_succeed(self):
        self.assertEqual(self.run_off.returncode, 0, self.run_off.stderr)
        self.assertEqual(self.run_on.returncode, 0, self.run_on.stderr)

    def test_off_writes_no_sandbox_files(self):
        self.assertFalse(os.path.exists(os.path.join(self.off, ".ai-setup")))

    def test_on_only_adds_the_two_files(self):
        off, on = self.files(self.off), self.files(self.on)
        added = sorted(set(on) - set(off))
        self.assertEqual(added, [os.path.join(".ai-setup", "bin", "opencode-sandboxed"),
                                 os.path.join(".ai-setup", "opencode-sandbox.json")])
        self.assertEqual({k: v for k, v in on.items() if k in off}, off)  # everything else is identical: default unchanged

    def test_settings_come_from_the_policy(self):
        with open(os.path.join(self.on, ".ai-setup", "opencode-sandbox.json")) as f:
            cfg = json.load(f)
        with open(os.path.join(self.on, ".claude", "settings.json")) as f:
            claude = json.load(f)["sandbox"]
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "adapters", "opencode", "sandbox", "extra.json")) as f:
            extra = json.load(f)
        self.assertEqual(cfg["network"]["allowedDomains"], claude["network"]["allowedDomains"] + extra["extra_domains"])  # Claude's list exactly, then OpenCode's own hosts, nothing else
        self.assertEqual(cfg["filesystem"]["denyWrite"], claude["filesystem"]["denyWrite"])
        self.assertIn(os.path.join(self.on, ".ssh"), cfg["filesystem"]["denyRead"])
        self.assertIn(os.path.join(self.on, ".local/share/NuGet"), cfg["filesystem"]["allowWrite"])  # the work fixture layer adds it
        self.assertTrue(any(p.startswith(self.on + "/**/") for p in cfg["filesystem"]["denyRead"]))  # secret files, anywhere under home

    def test_launcher_runs_srt_with_the_settings_and_is_marked(self):
        launcher = os.path.join(self.on, ".ai-setup", "bin", "opencode-sandboxed")
        with open(launcher) as f:
            text = f.read()
        self.assertTrue(os.access(launcher, os.X_OK))
        self.assertIn(os.path.join(self.on, ".ai-setup", "opencode-sandbox.json"), text)
        self.assertIn("srt --settings", text)
        self.assertIn("TO VERIFY", text)
        self.assertNotIn("{{", text)

    def test_opencode_needs_are_added(self):
        with open(os.path.join(self.on, ".ai-setup", "opencode-sandbox.json")) as f:
            cfg = json.load(f)
        for d in (".local/share/opencode", ".config/opencode", ".cache/opencode", ".local/state/opencode"):
            self.assertIn(os.path.join(self.on, d), cfg["filesystem"]["allowWrite"])
        self.assertNotIn(".", cfg["filesystem"]["allowWrite"])
        self.assertIn("api.anthropic.com", cfg["network"]["allowedDomains"])

    def test_launcher_adds_the_project_dir_and_quotes_the_settings_path(self):
        home = os.path.join(tempfile.mkdtemp(), "a b")  # a space in the path
        os.makedirs(home)
        self.assertEqual(install(home, "--opencode-sandbox").returncode, 0)
        bin_dir, proj = tempfile.mkdtemp(), tempfile.mkdtemp()
        fake = os.path.join(bin_dir, "srt")  # stands in for srt: prints the settings it was given
        with open(fake, "w") as f:
            f.write('#!/bin/sh\ncat "$2"\n')
        os.chmod(fake, 0o755)
        env = {**os.environ, "PATH": bin_dir + os.pathsep + os.environ["PATH"]}
        r = subprocess.run([os.path.join(home, ".ai-setup", "bin", "opencode-sandboxed")], cwd=proj, env=env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(os.path.realpath(proj), json.loads(r.stdout)["filesystem"]["allowWrite"])

    def test_warns_when_opencode_is_not_installed(self):
        home = tempfile.mkdtemp()
        r = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "install.py"), "--home", home, "--build", BUILD,
                            "--tools", "claude", "--layers-dir", FIXTURES, "--opencode-sandbox"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--opencode-sandbox", r.stderr)
        self.assertFalse(os.path.exists(os.path.join(home, ".ai-setup")))

    def test_dry_run_writes_nothing(self):
        home = tempfile.mkdtemp()
        self.assertEqual(install(home, "--opencode-sandbox", "--dry-run").returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(home, ".ai-setup")))


class Collisions(unittest.TestCase):
    def test_adapter_cannot_shadow_core(self):
        sys.path.insert(0, ROOT)
        import install as inst
        self.assertEqual(inst.collisions({"validate": 1, "grillme": 1}, {"validate": 1, "extra": 1}), ["validate"])


if __name__ == "__main__":
    unittest.main()
