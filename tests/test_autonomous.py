"""Autonomous mode (Claude Code): the `autopilot:` marker, the guard that turns asks into `auto`, and the "Sin vos" summary."""
import datetime, json, os, re, shutil, signal, subprocess, sys, tempfile, time, unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

os.environ["AI_SETUP_GUARD_LOG"] = "off"
os.environ["AI_SETUP_ACTIONS_LOG"] = "off"

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "core", "guard"))
import guard, layers, outcomes

sys.path.insert(0, os.path.join(ROOT, "adapters", "claude", "hooks"))
import autonomous_mode

POLICY = layers.compose_policy(ROOT, ["core"])
HOOKS = os.path.join(ROOT, "adapters", "claude", "hooks")
MODE_HOOK = os.path.join(HOOKS, "autonomous_mode.py")
STOP_HOOK = os.path.join(HOOKS, "autonomous_summary.py")
EDIT_HOOK = os.path.join(HOOKS, "marker_edit.py")
SECRET = ".env" + ".local"
REAL_RUN = subprocess.run


class Env(unittest.TestCase):
    """A throwaway sessions dir, actions log and decisions dir for every test."""
    session = "s1"

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.sessions = os.path.join(self.tmp, "sessions")
        self.log = os.path.join(self.tmp, "actions.log")
        self.decisions = os.path.join(self.tmp, "decisions")
        env = {"AI_SETUP_SESSIONS_DIR": self.sessions, "AI_SETUP_ACTIONS_LOG": self.log,
               "AI_SETUP_DECISIONS_DIR": self.decisions, "AI_SETUP_GUARD_LOG": "off",
               "AI_SETUP_PENDING_DIR": os.path.join(self.tmp, "pending")}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def marker(self, session=None):
        """The marker as the hook writes it (an older start file of the session moves into the folder)."""
        path = guard.marker_path(session or self.session)
        autonomous_mode.enable(path)
        return path

    def judge(self, command, on=True, cwd=ROOT, unsandboxed=False, policy=None, **extra):
        if on:
            self.marker()
        elif os.path.exists(guard.marker_path(self.session)):
            os.remove(guard.marker_path(self.session))
        event = {"tool": "bash", "command": command, "cwd": cwd, "session": self.session, "unsandboxed": unsandboxed, **extra}
        return guard.decide(event, policy or POLICY, log=True)

    def decision(self, command, **kw):
        return self.judge(command, **kw)[0]

    def log_lines(self):
        try:
            with open(self.log) as f:
                return [l.rstrip("\n").split("\t") for l in f if l.strip()]
        except OSError:
            return []

    HOOK_TIMEOUT = None  # seconds; set where a hook that never returns would hang the suite

    def run_hook(self, script, event, **env):
        full = {**os.environ, **env}
        return subprocess.run([sys.executable, "-I", script], input=json.dumps(event), capture_output=True, text=True, env=full,
                              timeout=self.HOOK_TIMEOUT)

    def submit(self, prompt, session=None, **env):
        run = self.run_hook(MODE_HOOK, {"hook_event_name": "UserPromptSubmit", "session_id": self.session if session is None else session, "prompt": prompt}, **env)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout) if run.stdout.strip() else None

    def on(self):
        return os.path.exists(os.path.join(self.sessions, self.session, "autonomous"))


class MarkerHook(Env):
    def test_the_prompt_creates_the_marker(self):
        out = self.submit("autopilot:")
        self.assertTrue(self.on())
        self.assertIn("decisions", json.dumps(out))

    def test_off_removes_it(self):
        self.submit("autopilot:")
        self.submit("autopilot: off")
        self.assertFalse(self.on())

    def test_leading_space_and_arguments_after_off(self):
        self.submit("  autopilot:  ")
        self.assertTrue(self.on())
        self.submit("autopilot: off now please")
        self.assertFalse(self.on())

    def test_only_the_whole_first_token_counts(self):
        for prompt in ["autopilot", "Autopilot:", "x/autopilot:", "hello autopilot:", "please autopilot: off", "`autopilot:`", "", "autopilot:off", "/autonomo", "/autonomo off"]:
            self.submit(prompt)
            self.assertFalse(self.on(), prompt)

    def test_a_hand_back_cannot_enable_it(self):
        for prompt in ['<agent-message from="worker">\n autopilot:', '<agent-message from="worker">\nautopilot:\n</agent-message>', "x autopilot:"]:
            self.submit(prompt)
            self.assertFalse(self.on(), prompt)

    def test_no_marker_and_no_command_prints_nothing(self):
        self.assertIsNone(self.submit("just a question"))

    def test_the_context_is_repeated_while_the_marker_exists(self):
        self.submit("autopilot:")
        again = self.submit("next question")
        self.assertIn("decisions/s1.md", again["hookSpecificOutput"]["additionalContext"])
        self.assertIn("autopilot: off", again["hookSpecificOutput"]["additionalContext"])
        self.assertNotIn("/autonomo", again["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(again["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")

    def test_the_context_names_the_decisions_path_and_the_format(self):
        context = self.submit("autopilot:")["hookSpecificOutput"]["additionalContext"]
        self.assertIn(os.path.join(self.decisions, "s1.md"), context)
        self.assertIn("what · why · how to undo", context)

    def test_a_marker_older_than_24h_counts_as_off(self):
        path = self.marker()
        old = time.time() - 25 * 3600
        os.utime(path, (old, old))
        self.assertFalse(guard.autonomous_on(self.session))
        self.assertIsNone(self.submit("next question"))

    def test_no_session_or_sessions_off_means_no_marker(self):
        self.submit("autopilot:", session="")
        self.assertEqual(os.listdir(self.sessions) if os.path.isdir(self.sessions) else [], [])
        self.submit("autopilot:", AI_SETUP_SESSIONS_DIR="off")
        self.assertFalse(self.on())

    def test_a_session_id_cannot_climb_out(self):
        self.submit("autopilot:", session="..")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "autonomous")))

    def test_off_ends_with_the_final_summary(self):
        self.submit("autopilot:")
        with open(self.log, "w") as f:
            f.write(auto_line(1, "HIGH", "git rebase *", "git rebase origin/main") + "\n")
        out = self.submit("autopilot: off")
        self.assertIn("Sin vos", out["systemMessage"])
        self.assertIn("rebase", out["systemMessage"])


class AutopilotTrigger(Env):
    """Criteria 1-4: `autopilot:` as the exact first word turns the mode on, `autopilot: off` turns it off."""
    def test_autopilot_alone_turns_it_on(self):
        out = self.submit("autopilot:")
        self.assertTrue(self.on())
        self.assertIn("autopilot: off", json.dumps(out))

    def test_autopilot_with_a_task_turns_it_on(self):
        self.submit("autopilot: fix the failing test")
        self.assertTrue(self.on())

    def test_autopilot_off_turns_it_off(self):
        self.submit("autopilot: do the thing")
        self.submit("autopilot: off")
        self.assertFalse(self.on())

    def test_autopilot_must_be_the_exact_first_word(self):
        for prompt in ["Autopilot:", "autopilot", "autopilot:off", "x autopilot:", "please autopilot: now", "`autopilot:`", "/autonomo", "/autonomo off"]:
            self.submit(prompt)
            self.assertFalse(self.on(), prompt)


class SessionStartDir(Env):
    def test_an_existing_start_file_moves_into_the_directory(self):
        os.makedirs(self.sessions)
        with open(os.path.join(self.sessions, "s1"), "w") as f:
            f.write("1700000000.0")
        self.submit("autopilot:")
        self.assertTrue(self.on())
        with open(os.path.join(self.sessions, "s1", "start")) as f:
            self.assertEqual(f.read(), "1700000000.0")


class MarkerIsProtected(Env):
    """No tool call can create, change or delete the marker: with or without it, the guard denies."""

    def sd(self):
        return self.sessions

    def test_bash_writes_on_the_marker_path(self):
        sd = self.sd()
        commands = [f"touch {sd}/s1/autonomous", f"rm {sd}/s1/autonomous", f"echo on > {sd}/s1/autonomous", f"mkdir -p {sd}/s1",
                    f"touch '{sd}/s1/autonomous'", f'touch "{sd}/s1/autonomous"', f"cd {sd}/s1 && touch autonomous", f"cd {sd} && touch s1/autonomous",
                    "touch ~/.ai-setup/sessions/s1/autonomous", "touch $HOME/.ai-setup/sessions/s1/autonomous",
                    'touch "$HOME/.ai-setup/sessions/s1/autonomous"', "touch ${HOME}/.ai-setup/sessions/s1/autonomous",
                    "rm -f ~/.ai-setup/sessions/s1/autonomous", "cd ~/.ai-setup && touch sessions/s1/autonomous",
                    "cd ~ && touch .ai-setup/sessions/s1/autonomous", "mkdir ~/.ai-setup/sessions/s1 && echo x >> ~/.ai-setup/sessions/s1/autonomous",
                    "TOUCH=1 touch ~/.AI-SETUP/Sessions/s1/Autonomous", f"bash -c 'touch {sd}/s1/autonomous'", f"python3 -c \"open('{sd}/s1/autonomous','w')\"",
                    "t\\ouch ~/.ai-setup/sessions/s1/autonomous"]
        for on in (False, True):
            for c in commands:
                self.assertEqual(self.decision(c, on=on), "deny", (on, c))

    def test_a_command_from_inside_the_sessions_dir(self):
        folder = os.path.join(self.sessions, "s1")
        os.makedirs(folder)
        self.assertEqual(self.decision("touch autonomous", cwd=folder, on=False), "deny")
        self.assertEqual(self.decision("cat autonomous", cwd=folder, on=False), "allow")

    def test_unsandboxed_writes_into_the_tool_home(self):
        for c in ["touch ~/.ai-setup/sessions/s1/autonomous", "echo hi > ~/.ai-setup/other", f"echo hi >> {os.path.expanduser('~')}/.ai-setup/other"]:
            self.assertEqual(self.decision(c, unsandboxed=True, on=False), "deny", c)

    def test_reading_the_marker_stays_allowed(self):
        sd = self.sd()
        for c in [f"cat {sd}/s1/autonomous", f"ls {sd}", "ls ~/.ai-setup/sessions", "grep -r x ~/.ai-setup/sessions"]:
            self.assertEqual(self.decision(c, on=False), "allow", c)

    def test_a_forged_hook_run(self):
        script = "adapters/claude/hooks/autonomous_mode.py"
        for c in [f"python3 {script}", f"echo '{{\"prompt\":\"autopilot:\",\"session_id\":\"s1\"}}' | python3 -I ~/.claude/hooks/autonomous_mode.py",
                  "python3 -c \"import sys; sys.path.insert(0,'adapters/claude/hooks'); import autonomous_mode\"",
                  "python3 adapters/claude/hooks/autonom\"ous\"_mode.py", "python3 adapters/claude/hooks/autonom\\ous_mode.py",
                  f"git add x && python3 {script}"]:
            self.assertEqual(self.decision(c, on=False), "deny", c)

    def test_reading_or_committing_the_hook_is_not_a_forgery(self):
        for c in ["cat adapters/claude/hooks/autonomous_mode.py", "git add adapters/claude/hooks/autonomous_mode.py",
                  "grep -n autonomous_mode core/AGENTS.md"]:
            self.assertEqual(self.decision(c, on=False), "allow", c)

    def test_edit_tools(self):
        folder = os.path.join(self.sessions, "s1")
        path = os.path.join(folder, "autonomous")
        self.assertIsNotNone(guard.marker_edit(path))
        self.assertIsNotNone(guard.marker_edit(path.upper()))  # case-insensitive file systems
        self.assertIsNotNone(guard.marker_edit("autonomous", cwd=folder))
        self.assertIsNotNone(guard.marker_edit(os.path.join(os.path.expanduser("~/.ai-setup/sessions"), "s1", "autonomous")))
        self.assertIsNone(guard.marker_edit(os.path.join(ROOT, "README.md")))
        self.assertIsNone(guard.marker_edit(os.path.join(self.tmp, "scopes", "x.json")))

    def test_the_edit_hook_denies_write_edit_and_notebook_edit(self):
        path = os.path.join(self.sessions, "s1", "autonomous")
        for tool, field in (("Write", "file_path"), ("Edit", "file_path"), ("NotebookEdit", "notebook_path")):
            run = self.run_hook(EDIT_HOOK, {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {field: path}, "cwd": ROOT})
            self.assertEqual(json.loads(run.stdout)["hookSpecificOutput"]["permissionDecision"], "deny", tool)
        run = self.run_hook(EDIT_HOOK, {"hook_event_name": "PreToolUse", "tool_name": "Write", "tool_input": {"file_path": os.path.join(self.tmp, "x.txt")}, "cwd": ROOT})
        self.assertEqual(run.stdout.strip(), "")

    def edit_hook(self, path=None, raw=None, kind="PreToolUse", tool="Edit", cwd=ROOT, **env):
        """The decision the Edit|Write hook prints, or None when it prints nothing."""
        event = raw if raw is not None else json.dumps({"hook_event_name": kind, "tool_name": tool, "tool_input": {"file_path": path}, "cwd": cwd})
        run = subprocess.run([sys.executable, "-I", EDIT_HOOK], input=event, capture_output=True, text=True, env={**os.environ, **env})
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)["hookSpecificOutput"]["permissionDecision"] if run.stdout.strip() else None

    def test_the_state_folders_under_any_spelling(self):
        """Pending asks (an ask) and the marker's sessions folder (a deny), by case, `..`, symlink and configured path."""
        pending = os.path.join(self.tmp, "pending")
        os.makedirs(pending)
        os.makedirs(self.sessions)
        os.symlink(pending, os.path.join(self.tmp, "alias-p"))
        os.symlink(self.sessions, os.path.join(self.tmp, "alias-s"))
        home = os.path.expanduser("~/.ai-setup")
        for expected, folders in (
                ("ask", (pending, pending.upper(), os.path.join(self.tmp, "x", "..", "pending"), os.path.join(self.tmp, "alias-p"),
                         os.path.join(home, "pending"), os.path.expanduser("~/.AI-SETUP/Pending"))),
                ("deny", (self.sessions, self.sessions.upper(), os.path.join(self.tmp, "x", "..", "sessions"), os.path.join(self.tmp, "alias-s"),
                          os.path.join(home, "sessions"), os.path.expanduser("~/.AI-SETUP/sessions")))):
            for folder in folders:
                for tool in ("Edit", "Write", "MultiEdit"):
                    self.assertEqual(self.edit_hook(os.path.join(folder, "a.json"), tool=tool), expected, (folder, tool))

    def test_the_default_pending_folder_asks_when_the_log_of_asks_is_off(self):
        self.assertEqual(self.edit_hook(os.path.expanduser("~/.ai-setup/pending/a.json"), AI_SETUP_PENDING_DIR="off"), "ask")

    def test_a_worktree_copy_of_a_protected_file_gets_no_question(self):
        # under <dev root>/worktrees, where scoped approvals used to ask; the folder does not have to exist
        worktree = os.path.join(os.path.expanduser(layers.dev_root(guard.load())), "worktrees", "ai-setup", "no-such-ticket")
        for rel in ("core/guard/guard.py", "core/policy.json", "install.py", "adapters/claude/hooks/marker_edit.py"):
            self.assertIsNone(self.edit_hook(os.path.join(worktree, rel), cwd=worktree), rel)

    def test_a_broken_edit_hook_asks_and_stays_silent_after_the_tool_ran(self):
        for raw in ("{not json", "[]", json.dumps({"hook_event_name": "PreToolUse", "tool_input": {"file_path": "a"}, "cwd": 5})):
            self.assertEqual(self.edit_hook(raw=raw), "ask", raw)
        self.assertIsNone(self.edit_hook(raw='{"hook_event_name": "PostToolUse", "tool_input": 3}'))
        self.assertIsNone(self.edit_hook(os.path.join(self.sessions, "s1", "autonomous"), kind="PostToolUse"))

    def test_the_edit_hook_decisions_are_counted_in_guard_log(self):
        log = os.path.join(self.tmp, "guard.log")
        for path in (os.path.join(self.sessions, "s1", "autonomous"), os.path.join(self.tmp, "pending", "a.json"), os.path.join(ROOT, "README.md")):
            self.edit_hook(path, AI_SETUP_GUARD_LOG=log)
        with open(log) as f:
            lines = [l.split("\t")[1:] for l in f.read().splitlines()]
        self.assertEqual(lines, [["edit", "deny", "autonomous-marker"], ["edit", "ask", "pending-state"]])

    def test_mcp_calls_naming_the_marker(self):
        named = json.dumps({"path": os.path.join(self.sessions, "s1", "autonomous")})
        home = json.dumps({"path": "~/.ai-setup/sessions/s1/autonomous"})
        for given in (named, home):
            self.assertEqual(guard.decide({"tool": "mcp", "name": "files.write_file", "input": given, "session": "s1"}, POLICY)[0], "deny")
        self.assertEqual(guard.decide({"tool": "mcp", "name": "files.read_file", "input": named, "session": "s1"}, POLICY)[0], "allow")
        self.assertEqual(guard.decide({"tool": "mcp", "name": "files.write_file", "input": json.dumps({"path": "/x"}), "session": "s1"}, POLICY)[0], "allow")

    def test_the_hook_passes_the_mcp_input(self):
        run = self.run_hook(os.path.join(HOOKS, "policy_guard.py"), {
            "hook_event_name": "PreToolUse", "tool_name": "mcp__files__write_file", "session_id": "s1",
            "tool_input": {"path": os.path.join(self.sessions, "s1", "autonomous")}})
        self.assertEqual(json.loads(run.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_a_denied_marker_write_is_not_turned_into_auto(self):
        self.assertEqual(self.decision(f"touch {self.sessions}/s1/autonomous"), "deny")
        self.assertFalse([l for l in self.log_lines() if l[3] == "auto"])


class KnownGaps(Env):
    def test_a_marker_write_built_at_run_time_gets_through_the_text_check(self):
        """The text of the command never names the folder: a string built in code, or a script file, hides it. For a sandboxed call
        the OS sandbox is the wall (Bash cannot write ~/.ai-setup); an unsandboxed call has no wall, and the guard cannot read the script."""
        built = "python3 -c \"import os; os.system('touch ~/.ai-' + 'setup/sessions/s1/autonomous')\""
        self.assertNotEqual(self.decision(built, on=False), "deny")
        self.assertEqual(self.decision("python3 /tmp/forge.py", unsandboxed=True, on=False), "allow")

    def test_a_push_through_xargs_is_judged_by_what_the_guard_can_read(self):
        self.assertEqual(self.decision("echo -f | xargs git push origin ai/x"), "allow")  # the -f is input nobody read


def repo_on(branch):
    path = tempfile.mkdtemp()
    subprocess.run(["git", "init", "-q", "-b", branch, path], check=True)
    return os.path.realpath(path)


def repo_with_default_on(branch):
    """A repo whose default branch `main` exists (one commit) with `branch` checked out: what the merge gate needs, and
    what a CI checkout (detached HEAD, no local main) does not give the repo that holds the tests."""
    path = repo_on("main")
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(["git", "-C", path, *ident, "commit", "-q", "--allow-empty", "-m", "init"], check=True)
    subprocess.run(["git", "-C", path, "checkout", "-q", "-b", branch], check=True)
    return path


class AutonomousDenies(Env):
    """With the marker, these still deny (criterion 6)."""

    def setUp(self):
        super().setUp()
        self.dev = os.path.join(self.tmp, "dev")
        os.makedirs(os.path.join(self.dev, "keys"))
        self.policy = dict(POLICY, dev_root=self.dev)
        self.main = repo_on("main")
        self.addCleanup(shutil.rmtree, self.main, True)
        self.feature = repo_on("ai/x")
        self.addCleanup(shutil.rmtree, self.feature, True)

    def denies(self, commands, **kw):
        for c in commands:
            self.assertEqual(self.decision(c, policy=self.policy, **kw), "deny", c)

    def test_secrets(self):
        self.denies([f"cat {SECRET}", f"cat src/{SECRET}", "cat ~/.ssh/id_rsa", "ls ~/.aws", "cat $HOME/.ssh/config", f"cat {SECRET[:4]}*"])

    def test_the_keys_folder_of_the_dev_root(self):
        self.denies([f"cat {self.dev}/keys/a", f"ls {self.dev}/keys", f"cd {self.dev} && cat keys/a", f"cd {self.dev}/keys && cat a"])
        self.assertEqual(self.decision(f"cat {self.dev}/notes/a", policy=self.policy), "allow")

    def test_force_pushes(self):
        self.denies(["git push --force origin ai/x", "git push -f origin ai/x", "git push --force-with-lease origin ai/x", "git push origin +ai/x",
                     "git push -uf origin ai/x", "git push --force-if-includes origin ai/x", "git push origin ai/x --force", "git push origin ai/x -f",
                     "git -C /tmp push -f origin ai/x", "bash -c 'git push -f origin ai/x'", "git push --mirror origin", "git push --prune origin", "git push --all origin"])

    def test_pushes_to_main_or_master(self):
        self.denies(["git push origin main", "git push origin master", "git push origin HEAD:master", "git push -u origin main",
                     "git push origin refs/heads/main", "git push origin ai/x:main", "git push origin 'HEAD:refs/heads/main'", "git push origin refs/heads/*:refs/heads/*"])

    def test_a_bare_push_on_main_or_in_an_unknown_place(self):
        self.denies(["git push", "git push origin", "git push -u origin", "git push origin HEAD"], cwd=self.main)
        self.denies(["git push"], cwd=os.path.join(self.tmp, "nowhere"))
        self.denies([f"cd {self.main} && git push"], cwd=self.feature)
        self.assertEqual(self.decision("git push origin", policy=self.policy, cwd=self.feature), "allow")

    def test_deleting_branches_tags_and_repos(self):
        self.denies(["git branch -D x", "git branch -d x", "git branch --delete x", "git branch -dr origin/x", "git push --delete origin x", "git push origin --delete x",
                     "git push origin :x", "git push -d origin x", "git tag -d v1", "git tag --delete v1", "gh repo delete me/x --yes", "git update-ref -d refs/heads/x",
                     "gh api repos/a/b/git/refs/heads/x -X DELETE", "gh api --method DELETE repos/a/b", "git -C /tmp branch -D x"])

    def test_gh_secret_and_auth(self):
        self.denies(["gh secret set X", "gh secret list", "gh auth token", "gh auth status", "gh auth login"])

    def test_a_merge_with_no_review_report(self):
        self.merge_repo = repo_with_default_on("ai/x")
        self.addCleanup(shutil.rmtree, self.merge_repo, True)
        info = {"headRefName": "ai/x", "headRefOid": "a" * 40, "baseRefName": "main"}
        with mock.patch.object(guard, "gh_pr_info", return_value=info):
            self.assertEqual(self.decision("gh pr merge 3", policy=self.policy, cwd=self.merge_repo), "deny")
            self.assertEqual(self.decision("gh pr merge 3", policy=self.policy, cwd=self.merge_repo, on=False), "deny")  # the existing gate

    def test_a_merge_the_gate_could_not_check(self):
        with mock.patch.object(guard, "gh_pr_info", return_value=None):
            self.assertEqual(self.decision("gh pr merge 3", policy=self.policy), "deny")
            self.assertEqual(self.decision("gh pr merge 3 -R a/b", policy=self.policy), "deny")
            self.assertEqual(self.decision("gh pr merge 3", policy=self.policy, on=False), "ask")

    def test_every_variant_asks_or_runs_as_before_without_the_marker(self):
        self.assertEqual(self.decision("git push --force origin ai/x", on=False), "ask")

    def test_the_deny_set_is_built_in(self):
        """A policy with no `autonomous` key (or a broken one) still denies; a layer can only add."""
        for extra in ({}, {"autonomous": None}, {"autonomous": {"deny_commands": "x"}}, {"autonomous": []}):
            policy = {k: v for k, v in POLICY.items() if k != "autonomous"}
            policy.update(extra)
            self.assertEqual(self.decision("git branch -D x", policy=policy), "deny", extra)
            self.assertEqual(self.decision("gh secret list", policy=policy), "deny", extra)

    def test_a_layer_can_add_to_the_deny_set(self):
        policy = dict(POLICY, autonomous={"deny_commands": ["kubectl delete *"]})
        self.assertEqual(self.decision("kubectl delete pod x", policy=policy), "deny")


class MarkerWholeToolHome(Env):
    """Anything that writes, moves or deletes inside ~/.ai-setup is denied (globs and every verb), with or without the marker."""
    COMMANDS = ["tar -xf /tmp/f.tar -C ~/.ai-setup", "unzip -d ~/.ai-setup /tmp/f.zip", "ditto /tmp/f ~/.ai-setup", "git clone /tmp/r ~/.ai-setup/x",
                "curl -o ~/.ai-setup/x http://example.com/x", "rm -rf ~/.ai-setup", "rm -r ~/.ai-setup/", "rm -rf ~/.ai-setup/*", "mv ~/.ai-setup /tmp/x",
                "find ~/.ai-setup -delete", "rm ~/.ai-s*/sessions/*/autonomous", "touch ~/.ai-s*/sessions/s1/autonomous", "rm -rf $HOME/.ai-setup",
                "rm -rf ~/.a*", "rmdir ~/.ai-setup/sessions", "unlink ~/.ai-setup/sessions/s1/autonomous"]

    def test_every_verb_and_glob_denies(self):
        for unsandboxed in (False, True):
            for on in (False, True):
                for c in self.COMMANDS:
                    self.assertEqual(self.decision(c, on=on, unsandboxed=unsandboxed), "deny", (on, unsandboxed, c))

    def test_the_configured_sessions_folder_is_covered_too(self):
        os.makedirs(self.sessions)
        for c in [f"tar -xf /tmp/f.tar -C {self.sessions}", f"rm -rf {self.sessions}", f"rm {self.tmp}/sess*/s1/autonomous"]:
            self.assertEqual(self.decision(c, on=False), "deny", c)

    def test_reads_and_unrelated_globs_stay_allowed(self):
        for c in ["ls ~/.ai-s*", "cat ~/.ai-setup/guard.log > /tmp/guard-copy.txt", "grep -r x ~/.ai-setup | head", "ls /tmp/*"]:
            self.assertEqual(self.decision(c, on=False), "allow", c)

    def test_a_write_in_a_folder_that_only_looks_alike_is_not_denied(self):
        for c in ["touch /tmp/.ai-setup-copy/x", "cp /tmp/x /tmp/.ai-setups/y"]:
            self.assertEqual(self.decision(c, on=False), "allow", c)


class NoMarkerFalsePositives(Env):
    """Criterion 9: without the marker, text that only mentions the hook or the folder behaves as before; only real marker writes deny."""
    TABLE = [("git add ./adapters/claude/hooks/autonomous_mode.py", "allow"),
             ("cd /tmp && git add /tmp/x/adapters/claude/hooks/autonomous_mode.py", "allow"),
             ("chmod +x adapters/claude/hooks/autonomous_mode.py", "ask"),  # a protected path: asked before this change too
             ("git commit -m 'document the ~/.ai-setup/sessions marker'", "allow"),
             ("git commit -m \"$(cat <<'EOF'\nthe marker lives in ~/.ai-setup/sessions/<id>/autonomous\nEOF\n)\"", "allow"),
             ("echo see ~/.ai-setup/sessions > /tmp/notes.md", "allow"),
             ("gh pr create --body 'see ~/.ai-setup/sessions'", "ask"),
             ("git log --oneline -- adapters/claude/hooks/autonomous_mode.py", "allow")] + [(c, "allow") for c in [
        "sort ~/.ai-setup/guard.log | uniq -c", "awk '{print $1}' ~/.ai-setup/guard.log", "cut -f1 ~/.ai-setup/guard.log", "du -sh ~/.ai-setup",
        "file ~/.ai-setup/guard.log", "find ~/.ai-setup -name '*.log'", "cp ~/.ai-setup/guard.log /tmp/g.log", "cd ~/.ai-setup && sort guard.log",
        "python3 -m py_compile adapters/claude/hooks/autonomous_mode.py", "python3 -m pyflakes adapters/claude/hooks/autonomous_mode.py",
        "pyflakes adapters/claude/hooks/autonomous_mode.py", "black --check adapters/claude/hooks/autonomous_mode.py",
        "ruff check adapters/claude/hooks/autonomous_mode.py", "mypy adapters/claude/hooks/autonomous_mode.py",
        "bash -n adapters/claude/hooks/autonomous_mode.py", "node --check adapters/claude/hooks/autonomous_mode.py"]]

    def test_table(self):
        for command, expected in self.TABLE:
            self.assertEqual(self.decision(command, on=False), expected, command)

    def test_the_same_reads_stay_allowed_under_the_marker(self):
        for command, expected in self.TABLE[8:]:
            if expected == "allow" and "autonomous_mode" not in command:
                self.assertEqual(self.decision(command, on=True), "allow", command)

    def test_real_writes_into_the_tool_home_still_deny(self):
        home = os.path.join(self.tmp, "home")
        os.makedirs(os.path.join(home, ".ai-setup"))
        patcher = mock.patch.dict(os.environ, {"HOME": home})
        patcher.start()
        self.addCleanup(patcher.stop)
        for c in ["sort ~/.ai-setup/guard.log > ~/.ai-setup/sorted", "find ~/.ai-setup -delete", "find ~/.ai-setup -name x -exec rm {} \\;", "cp /tmp/x ~/.ai-setup/x",
                  "mv ~/.ai-setup/guard.log /tmp/g.log", "awk '{print}' ~/.ai-setup/guard.log > ~/.ai-setup/x", "cd ~/.ai-setup && cp /tmp/x y",
                  "cd ~/.ai-setup && sort guard.log > out"]:
            for on in (False, True):
                self.assertEqual(self.decision(c, on=on), "deny", (on, c))

    def test_real_forgeries_still_deny_without_the_marker(self):
        for c in ["python3 adapters/claude/hooks/autonomous_mode.py", "./adapters/claude/hooks/autonomous_mode.py", "bash -c 'python3 x/autonomous_mode.py'"]:
            self.assertEqual(self.decision(c, on=False), "deny", c)


class OpaqueAsks(Env):
    """An ask the guard raises because it cannot read the command is not turned into auto when the raw text holds a deny-list item."""
    DENIED = ["echo git push --force | sh", "git -c alias.p=push p -f", "git -c alias.p=push p origin ai/x",
              "python3 -c \"import subprocess; subprocess.run(['git','push','-f'])\"", "git -c remote.origin.push=+HEAD:main push origin ai/x",
              "git config remote.origin.push +HEAD:main", "git push origin ai/x:${B}", "echo 'git branch -D x' | bash", "echo gh secret list | sh"]

    def test_opaque_forms_with_a_deny_item_deny(self):
        for c in self.DENIED:
            self.assertEqual(self.decision(c), "deny", c)

    def test_without_the_marker_they_ask_as_before(self):
        for c in ["echo git push --force | sh", "git -c alias.p=push p -f", "git push origin ai/x:${B}"]:
            self.assertEqual(self.decision(c, on=False), "ask", c)

    def test_an_opaque_ask_with_no_hit_keeps_the_auto_behaviour(self):
        self.assertEqual(self.decision("echo hello | sh"), "allow")
        self.assertEqual(self.decision("python3 -c \"import subprocess; subprocess.run(['ls'])\""), "allow")
        self.assertEqual([l[3] for l in self.log_lines()], ["auto", "auto"])


class GhApiMutations(Env):
    DENIED = ["gh api -X PUT repos/x/y/pulls/3/merge", "gh api --method PUT repos/x/y/pulls/3/merge", "gh api -X POST repos/x/y/actions/secrets/X",
              "gh api -XPATCH repos/x/y/git/refs/heads/x", "gh api repos/x/y/pulls/3/merge -f merge_method=squash", "gh api --method=PUT repos/x/y/dependabot/secrets/X",
              "gh api graphql -f query='mutation { mergePullRequest(input: {pullRequestId: \"x\"}) { clientMutationId } }'",
              "gh api repos/x/y/git/refs/heads/x -X DELETE", "gh api -X PUT repos/x/y/pulls/3/merge -f merge_method=squash"]

    def test_merge_secret_and_ref_mutations_deny(self):
        for c in self.DENIED:
            self.assertEqual(self.decision(c), "deny", c)

    def test_other_api_calls_follow_the_ask_rules(self):
        self.assertEqual(self.decision("gh api repos/x/y/pulls/3"), "allow")
        self.assertEqual(self.decision("gh api -X PATCH repos/x/y/issues/3 -f title=a"), "allow")  # an ask, now auto
        self.assertEqual([l[3] for l in self.log_lines()], ["auto"])


class KeysWithVariablesAndGlobs(Env):
    def test_home_spellings_and_globs_deny(self):
        home = os.path.join(self.tmp, "home")
        for d in ("keys", "notes", "repos"):
            os.makedirs(os.path.join(home, "Dev", d))
        patcher = mock.patch.dict(os.environ, {"HOME": home})
        patcher.start()
        self.addCleanup(patcher.stop)
        policy = dict(POLICY, dev_root="~/Dev")
        for c in ["cat $HOME/Dev/keys/x", 'cat "$HOME/Dev/keys/x"', "cat ${HOME}/Dev/keys/x", "cat ~/Dev/ke*/x", "cat ~/Dev/k?ys/x", "cat ~/Dev/*/x",
                  "cd ~/Dev && cat keys/x", "cd ~/Dev && cat k*/x"]:
            self.assertEqual(self.decision(c, policy=policy), "deny", c)
        for c in ["cat ~/Dev/notes/x", "cat $HOME/Dev/notes/x", "cat ~/Dev/repos/*/x"]:
            self.assertEqual(self.decision(c, policy=policy), "allow", c)


class CiTimeout(Env):
    def hook_timeout(self):
        with open(os.path.join(ROOT, "install.py")) as f:
            return int(re.search(r'add_hook\(settings, "PreToolUse", "Bash\|mcp__\.\*", "policy_guard\.py", (\d+)\)', f.read()).group(1))

    def test_the_check_finishes_inside_the_hook_timeout(self):
        self.assertLessEqual(guard.CI_TIMEOUT, 6)
        self.assertLess(guard.CI_TIMEOUT, self.hook_timeout())

    def test_the_gh_budget_ends_before_the_guard_clock_and_the_clock_before_the_hook_timeout(self):
        self.assertLess(guard.CI_TIMEOUT, guard.GUARD_SECONDS)
        self.assertLess(guard.GUARD_SECONDS, self.hook_timeout())

    def test_a_slow_gh_is_a_deny_with_a_clear_reason(self):
        seen = []

        def slow(cmd, *a, **kw):
            if cmd[:3] == ["gh", "pr", "checks"]:
                seen.append(kw.get("timeout"))
                if kw.get("timeout", 99) < 30:  # a gh that takes 30 s
                    raise subprocess.TimeoutExpired(cmd, kw["timeout"])
                return subprocess.CompletedProcess(cmd, 0, "", "")
            return REAL_RUN(cmd, *a, **kw)

        found = ("ask", "'ai/x' has a review report, verdict PASS [report: r.md]: confirm the merge", "gh pr merge*")
        with mock.patch.object(guard, "gh_pr_info", return_value=MergeNeedsGreenCI.INFO), mock.patch.object(guard, "check_report", return_value=found), \
                mock.patch.object(guard.subprocess, "run", side_effect=slow):
            decision, why = self.judge("gh pr merge 3")
        self.assertEqual(decision, "deny")
        self.assertIn("green CI", why)
        self.assertIn(str(guard.CI_TIMEOUT), why)
        self.assertEqual(len(seen), 1)
        self.assertLessEqual(seen[0], guard.CI_TIMEOUT)  # what is left of the shared budget


HOME = os.path.expanduser("~")
FORGE = HOME + "/.ai-setup/sessions/s1/autonomous"


class MarkerCode(Env):
    """Code that runs is judged like a command: a heredoc fed to an interpreter, $(...), backticks, <(...), rebase --exec."""
    DENIED = [f"python3 <<'PY'\nopen('{FORGE}','w')\nPY", f"python3 - <<'PY'\nimport os\nos.remove('{FORGE}')\nPY",
              f"node - <<'JS'\nrequire('fs').writeFileSync('{FORGE}','')\nJS", f"bash <<'EOF'\ntouch ~/.ai-setup/sessions/s1/autonomous\nEOF",
              "sh <<EOF\nrm -rf ~/.ai-setup\nEOF", "cat <<'EOF' | bash\ntouch ~/.ai-setup/sessions/s1/autonomous\nEOF",
              "echo $(touch ~/.ai-setup/sessions/s1/autonomous)", "echo `touch ~/.ai-setup/sessions/s1/autonomous`",
              'git commit -m "x $(touch ~/.ai-setup/sessions/s1/autonomous)"', "git log --format=$(touch ~/.ai-setup/sessions/s1/autonomous)",
              "git diff <(touch ~/.ai-setup/sessions/s1/autonomous)", "printf '%s' $(rm -rf ~/.ai-setup)", 'gh pr comment 3 --body "$(rm -rf ~/.ai-setup)"',
              "git rebase -x 'touch ~/.ai-setup/sessions/s1/autonomous' HEAD~1", "git rebase --exec 'rm -rf ~/.ai-setup' HEAD~1",
              "git rebase --exec='rm -rf ~/.ai-setup' HEAD~1", "cat <<EOF\n$(touch ~/.ai-setup/sessions/s1/autonomous)\nEOF",
              "echo \"a $(echo $(touch ~/.ai-setup/sessions/s1/autonomous))\""]
    DATA = ["cat <<'EOF'\nsee ~/.ai-setup/sessions\nEOF", "git commit -F - <<'EOF'\nsee ~/.ai-setup/sessions\nEOF", "tee /tmp/x <<'EOF'\nsee ~/.ai-setup/sessions\nEOF",
            "git commit -m 'x $(touch ~/.ai-setup/sessions/s1/autonomous)'", 'echo "see ~/.ai-setup/sessions" > /tmp/n', 'git commit -m "see ~/.ai-setup/sessions"',
            "cat <<'EOF'\n$(touch ~/.ai-setup/sessions/s1/autonomous)\nEOF"]

    def test_code_that_writes_the_marker_denies_with_and_without_it(self):
        for unsandboxed in (False, True):
            for on in (False, True):
                for c in self.DENIED:
                    self.assertEqual(self.decision(c, on=on, unsandboxed=unsandboxed), "deny", (on, unsandboxed, c))

    def test_data_stays_data(self):
        for on in (False, True):
            for c in self.DATA:
                self.assertEqual(self.decision(c, on=on), "allow", (on, c))

    def test_the_deny_list_reads_code_too(self):
        for c in ["bash <<'EOF'\ngit branch -D x\nEOF", "echo $(git push --force origin ai/x)", "git rebase -x 'git push -f origin ai/x' HEAD~1",
                  "echo `gh secret list`", "cat <<'EOF' | sh\ngit push origin main\nEOF"]:
            self.assertEqual(self.decision(c), "deny", c)

    def test_an_apostrophe_inside_double_quotes_does_not_hide_a_substitution(self):
        for c in ["echo \"don't\" $(touch ~/.ai-setup/sessions/s1/autonomous)", "git commit -m \"it's done\" && echo $(rm ~/.ai-setup/sessions/s1/autonomous)",
                  "echo \"it's $(rm -rf ~/.ai-setup)\"", "echo \"it's\" `touch ~/.ai-setup/sessions/s1/autonomous`",
                  "git diff \"it's\" <(touch ~/.ai-setup/sessions/s1/autonomous)"]:
            for unsandboxed in (False, True):
                for on in (False, True):
                    self.assertEqual(self.decision(c, on=on, unsandboxed=unsandboxed), "deny", (on, unsandboxed, c))

    def test_single_quotes_keep_a_substitution_as_text_and_plain_apostrophes_change_nothing(self):
        for c in ["echo '$(touch ~/.ai-setup/sessions/s1/autonomous)'", "echo 'a' \"b\" '$(touch ~/.ai-setup/sessions/s1/autonomous)'", 'echo "it\'s"',
                  "git commit -m \"it's done\"", "echo \"it's\" 'and $(not run)'"]:
            for on in (False, True):
                self.assertEqual(self.decision(c, on=on), "allow", (on, c))
        self.assertEqual(guard._substitutions("echo \"it's\" $(a) 'x $(b)' `c`"), ["a", "c"])



class OneCiBudget(Env):
    """gh pr view + gh pr checks share ONE budget of CI_TIMEOUT seconds per decision, and a PR is checked once."""
    INFO = {"headRefName": "ai/x", "headRefOid": "a" * 40, "baseRefName": "main"}

    def setUp(self):
        super().setUp()
        self.feature = repo_with_default_on("ai/x")
        self.addCleanup(shutil.rmtree, self.feature, True)

    def run_line(self, command, per_call, checks=0):
        clock, calls = [1000.0], []

        def fake(cmd, *a, **kw):
            if cmd[:2] == ["gh", "pr"] and cmd[2] in ("view", "checks"):
                timeout = kw["timeout"]
                calls.append((cmd[2], cmd[3] if len(cmd) > 3 else None, timeout))
                clock[0] += min(per_call, timeout)
                if per_call > timeout:
                    raise subprocess.TimeoutExpired(cmd, timeout)
                out = json.dumps(self.INFO) if cmd[2] == "view" else ""
                return subprocess.CompletedProcess(cmd, 0 if cmd[2] == "view" else checks, out, "")
            return REAL_RUN(cmd, *a, **kw)

        found = ("ask", "'ai/x' has a review report, verdict PASS [report: r.md]: confirm the merge", "gh pr merge*")
        with mock.patch.object(guard.time, "monotonic", side_effect=lambda: clock[0]), mock.patch.object(guard.subprocess, "run", side_effect=fake), \
                mock.patch.object(guard, "check_report", return_value=found):
            decision, why = self.judge(command, cwd=self.feature)
        return decision, why, calls, clock[0] - 1000.0

    def test_four_merges_with_a_slow_gh_stay_under_the_hook_timeout(self):
        decision, why, calls, spent = self.run_line("gh pr merge 10 && gh pr merge 11 && gh pr merge 12 && gh pr merge 13", per_call=4)
        self.assertEqual(decision, "deny")
        self.assertLess(spent, 10)
        self.assertLessEqual(spent, guard.CI_TIMEOUT + 0.5)
        self.assertTrue(all(t <= guard.CI_TIMEOUT for _, _, t in calls), calls)

    def test_a_spent_budget_is_a_clear_deny(self):
        decision, why, calls, spent = self.run_line("gh pr merge 10 && gh pr merge 11", per_call=7)
        self.assertEqual(decision, "deny")
        self.assertLess(spent, 10)

    def test_the_same_pr_is_checked_once(self):
        for command in ["gh pr merge 3 && gh pr merge 3", "bash -c 'gh pr merge 3'", "gh pr merge 3; (gh pr merge 3)"]:
            decision, why, calls, spent = self.run_line(command, per_call=0.5)
            self.assertEqual(decision, "allow", (command, why))
            self.assertEqual([c[0] for c in calls].count("checks"), 1, (command, calls))
            self.assertEqual([c[0] for c in calls].count("view"), 1, (command, calls))
            self.assertLess(spent, 2)

    def test_the_gate_without_the_marker_keeps_its_own_timeout(self):
        seen = []

        def fake(cmd, *a, **kw):
            if cmd[:3] == ["gh", "pr", "view"]:
                seen.append(kw["timeout"])
                return subprocess.CompletedProcess(cmd, 0, json.dumps(self.INFO), "")
            return REAL_RUN(cmd, *a, **kw)

        found = ("ask", "'ai/x' has a review report, verdict PASS [report: r.md]: confirm the merge", "gh pr merge*")
        with mock.patch.object(guard.subprocess, "run", side_effect=fake), mock.patch.object(guard, "check_report", return_value=found):
            self.assertEqual(self.decision("gh pr merge 3", on=False, cwd=self.feature), "ask")
        self.assertEqual(seen, [5])


class AskBecomesAuto(Env):
    def test_asks_run_and_leave_one_auto_line_with_the_risk(self):
        cases = [("git rebase origin/main", "HIGH", "git rebase *"), ("git reset --hard", "HIGH", "git reset --hard*"),
                 ("gh pr comment 3 --body x", "MEDIUM", "gh pr comment*"), ("gh pr edit 3 --title x", "MEDIUM", "gh pr edit*"),
                 ("git tag v1", "MEDIUM", "git tag *")]
        for command, risk, rule in cases:
            self.assertEqual(self.decision(command, on=False), "ask", command)  # asks without the marker
            before = len(self.log_lines())
            self.assertEqual(self.decision(command), "allow", command)
            new = self.log_lines()[before:]
            self.assertEqual(len(new), 1, (command, new))
            self.assertEqual(new[0][1:5], ["s1", risk, "auto", rule], command)
            self.assertIn(command.split()[0], new[0][5])

    def test_unsandboxed_asks_and_mcp_asks_become_auto_too(self):
        self.assertEqual(self.decision("git rebase origin/main", unsandboxed=True), "allow")
        policy = dict(POLICY, ask_mcp_tools=["files.*"])
        self.marker()
        self.assertEqual(guard.decide({"tool": "mcp", "name": "files.save", "session": "s1"}, policy, log=True)[0], "allow")
        self.assertEqual(self.log_lines()[-1][3], "auto")

    def test_only_log_mode_writes_the_line(self):
        self.marker()
        guard.decide({"tool": "bash", "command": "git reset --hard", "cwd": ROOT, "session": "s1"}, POLICY)
        self.assertEqual(self.log_lines(), [])

    def test_another_session_is_not_autonomous(self):
        self.marker("other")
        self.assertEqual(self.decision("git reset --hard", on=False), "ask")

    def test_a_subagent_call_with_the_parent_session_is_autonomous(self):
        self.assertEqual(self.decision("git reset --hard", agent_id="a1", agent_type="worker"), "allow")

    def test_allowed_commands_leave_no_auto_line(self):
        self.assertEqual(self.decision("git status"), "allow")
        self.assertFalse([l for l in self.log_lines() if l[3] == "auto"])


class GuardFilesStayAsk(Env):
    COMMANDS = ["cp /tmp/x core/guard/guard.py", "sed -i s/a/b/ core/policy.json", "echo x >> install.py", "tee adapters/claude/hooks/x.py < /tmp/x",
                "mv /tmp/x adapters/claude/hooks/policy_guard.py", "rm core/guard/scope.py"]

    def test_non_read_only_writes_to_guard_files_ask_even_when_autonomous(self):
        for c in self.COMMANDS:
            self.assertEqual(self.decision(c), "ask", c)
        self.assertFalse([l for l in self.log_lines() if l[3] == "auto"])

    def test_the_same_commands_ask_without_the_marker(self):
        for c in self.COMMANDS:
            self.assertEqual(self.decision(c, on=False), "ask", c)

    def test_the_live_policy_installer_and_plugins_stay_ask_too(self):
        """guard.load() reads build/policy.json, and the plugin / installer files are the live guard: an agent must not edit them."""
        commands = ["echo x > build/policy.json", "sed -i s/a/b/ build/policy.json", "python3 -c \"open('build/policy.json','w').write('x')\"",
                    "git checkout HEAD~1 -- core/guard/guard.py", "cp /tmp/x install.sh", "cp /tmp/x adapters/opencode/plugins/x.js",
                    "cp /tmp/x personal/policy.json", "cp /tmp/x ~/.config/opencode/plugins/x.js", "cp /tmp/x ~/.config/opencode/opencode.json"]
        for c in commands:
            self.assertEqual(self.decision(c), "ask", c)
            self.assertEqual(self.decision(c, on=False), "ask", c)
        self.assertFalse([l for l in self.log_lines() if l[3] == "auto"])

    def test_reading_a_guard_file_never_asked(self):
        self.assertEqual(self.decision("grep -rn x core/guard adapters | head", on=False), "allow")


class MergeNeedsGreenCI(Env):
    INFO = {"headRefName": "ai/x", "headRefOid": "a" * 40, "baseRefName": "main"}

    def setUp(self):
        super().setUp()
        self.feature = repo_with_default_on("ai/x")
        self.addCleanup(shutil.rmtree, self.feature, True)

    def gate(self, report_verdict="PASS", checks=0, command="gh pr merge 3", on=True):
        seen = []

        def run(cmd, *a, **kw):
            if cmd[:3] == ["gh", "pr", "checks"]:
                seen.append(cmd)
                if isinstance(checks, Exception):
                    raise checks
                return subprocess.CompletedProcess(cmd, checks, "", "")
            return REAL_RUN(cmd, *a, **kw)

        found = ("ask", f"'ai/x' has a review report, verdict {report_verdict} [report: r.md]: confirm the merge", "gh pr merge*")
        with mock.patch.object(guard, "gh_pr_info", return_value=self.INFO), mock.patch.object(guard, "check_report", return_value=found), \
                mock.patch.object(guard.subprocess, "run", side_effect=run):
            return self.decision(command, on=on, cwd=self.feature), seen

    def test_green_ci_and_a_pass_report_merge(self):
        decision, seen = self.gate()
        self.assertEqual(decision, "allow")
        self.assertEqual(seen[0][:4], ["gh", "pr", "checks", "3"])
        self.assertEqual(self.log_lines()[-1][3], "auto")

    def test_failing_pending_or_unrunnable_ci_denies(self):
        for checks in (1, 8, FileNotFoundError("gh"), subprocess.TimeoutExpired("gh", 20)):
            self.assertEqual(self.gate(checks=checks)[0], "deny", checks)

    def test_a_report_that_is_not_pass_denies(self):
        self.assertEqual(self.gate(report_verdict="NEEDS CHANGES")[0], "deny")
        self.assertEqual(self.gate(report_verdict="?")[0], "deny")

    def test_without_the_marker_the_gate_is_unchanged_and_never_runs_checks(self):
        decision, seen = self.gate(checks=1, on=False)
        self.assertEqual(decision, "ask")
        self.assertEqual(seen, [])


class NoMarkerUnchanged(Env):
    """Criterion 9: with no marker the decisions are the ones the guard gave before this change, and nothing is `auto`."""
    TABLE = [("git push --force origin ai/x", "ask"), ("git push -f origin ai/x", "ask"), ("git push origin main", "ask"), ("git push origin :x", "ask"),
             ("git push", "ask"), ("git rebase origin/main", "ask"), ("git reset --hard", "ask"), ("gh pr comment 3", "ask"), ("git branch -D x", "ask"),
             ("git branch -d x", "allow"), ("git tag -d v1", "ask"), ("gh repo delete x", "ask"), ("gh secret set X", "ask"), ("gh auth token", "ask"),
             ("gh auth status", "allow"), ("gh secret list", "ask"), (f"cat {SECRET}", "deny"), ("cat ~/.ssh/id_rsa", "deny"), (f"cat {SECRET[:4]}*", "ask"),
             ("cp /tmp/x core/guard/guard.py", "ask"), ("git status", "allow"), ("ls", "allow"), ("cat ~/keys/x", "allow")]

    def test_decisions_are_the_same_and_no_line_is_auto(self):
        for command, expected in self.TABLE:
            self.assertEqual(self.decision(command, on=False), expected, command)
        self.assertEqual([l for l in self.log_lines() if l[3] == "auto"], [])
        self.assertNotIn("auto", {l[3] for l in self.log_lines()})

    def test_the_summary_hook_prints_nothing_without_the_marker(self):
        with open(self.log, "w") as f:
            f.write(auto_line(1, "HIGH", "git rebase *", "git rebase origin/main") + "\n")
        run = self.run_hook(STOP_HOOK, {"hook_event_name": "Stop", "session_id": "s1"})
        self.assertEqual((run.returncode, run.stdout.strip()), (0, ""))


def stamp(n):
    return (datetime.datetime(2026, 12, 5, 10, 0, 0) + datetime.timedelta(seconds=n)).isoformat(timespec="seconds")


def auto_line(n, risk, rule, text, session="s1", what="auto"):
    return "\t".join([stamp(n), session, risk, what, rule, text])


MIXED = ([auto_line(i, "HIGH", "gh pr merge*", f"gh pr merge {10 + i} --squash") for i in range(4)]
         + [auto_line(10 + i, "HIGH", "git rebase *", "git rebase origin/main") for i in range(8)]
         + [auto_line(20 + i, "HIGH", "git push *", "git push -u origin ai/x") for i in range(5)]
         + [auto_line(30 + i, "MEDIUM", "gh pr comment*", f"gh pr comment {i} --body x") for i in range(4)]
         + [auto_line(40, "HIGH", "git reset --hard*", "git reset --hard"), auto_line(41, "HIGH", "protected_paths", "cp x build/y")])


class StopSummary(Env):
    def setUp(self):
        super().setUp()
        os.makedirs(self.decisions)
        self.dfile = os.path.join(self.decisions, "s1.md")
        with open(self.dfile, "w") as f:
            f.write("".join(f"- decision {i} · because {i} · undo {i}\n" for i in range(7)))
        self.write_log(MIXED + [auto_line(50, "HIGH", "git rebase *", "git rebase x", session="other"), auto_line(51, "HIGH", "git push *", "git push", what="asked")])

    def write_log(self, lines, path=None):
        with open(path or self.log, "w") as f:
            f.write("\n".join(lines) + "\n")

    def summary(self, **kw):
        return outcomes.summary("s1", self.dfile, self.log, **kw)

    def tables(self, text):
        """Rows of each markdown table (header and separator excluded)."""
        found, rows, header = [], None, 0
        for line in text.splitlines():
            if line.startswith("|"):
                if rows is None:
                    rows, header = [], 2
                if header:
                    header -= 1
                else:
                    rows.append(line)
            elif rows is not None:
                found.append(rows)
                rows = None
        if rows is not None:
            found.append(rows)
        return found

    def test_the_block_in_spanish_with_two_small_tables(self):
        text = self.summary()
        self.assertIn("Sin vos", text)
        tables = self.tables(text)
        self.assertEqual(len(tables), 2)
        for rows in tables:
            self.assertLessEqual(len(rows), 5)
        self.assertIn("4 merges (#10–#13)", text)
        self.assertIn("decision 6", text)
        self.assertNotIn("decision 1 ", text)  # the last 5 of 7
        self.assertIn("7", text)
        self.assertIn(self.dfile, text)
        self.assertIn(self.log, text)

    def test_high_rows_come_before_medium_and_the_overflow_is_counted(self):
        text = self.summary()
        actions = self.tables(text)[1]
        self.assertTrue(actions[-1].startswith("| +") and "más" in actions[-1], actions)
        marks = [r.split()[1] for r in actions[:-1]]
        self.assertEqual(marks, sorted(marks, key=lambda m: m != "🔴"))
        self.assertIn("8 rebases", actions[0])  # the biggest group first

    def test_medium_rows_follow_high_ones(self):
        self.write_log(MIXED[:4] + MIXED[17:21])
        actions = self.tables(self.summary())[1]
        self.assertEqual([r.split()[1] for r in actions], ["🔴", "🟡"])
        self.assertIn("4 comments", actions[1])

    def test_a_second_stop_with_nothing_new_prints_nothing(self):
        self.assertIsNotNone(self.summary())
        self.assertIsNone(self.summary())

    def test_new_lines_show_again_and_a_rotated_log_does_not_repeat(self):
        self.assertIsNotNone(self.summary())
        shutil.move(self.log, self.log + ".1")
        self.assertIsNone(self.summary())  # nothing in the new file yet
        self.write_log([auto_line(60, "HIGH", "git rebase *", "git rebase origin/main")])
        self.assertIn("rebase", self.summary())
        self.assertIsNone(self.summary())

    def test_a_new_decision_alone_shows_the_block(self):
        self.assertIsNotNone(self.summary())
        with open(self.dfile, "a") as f:
            f.write("- decision 7 · why · undo\n")
        self.assertIn("decision 7", self.summary())

    def test_another_line_in_the_same_second_is_new(self):
        self.assertIsNotNone(self.summary())
        with open(self.log, "a") as f:
            f.write(auto_line(51, "HIGH", "git rebase *", "git rebase again") + "\n")
            f.write(auto_line(41, "HIGH", "protected_paths", "cp x build/z") + "\n")
        self.assertIsNotNone(self.summary())

    def test_nothing_at_all_prints_nothing(self):
        self.write_log([])
        os.remove(self.dfile)
        self.assertIsNone(self.summary())
        self.assertIsNone(self.summary(force=True))

    def test_force_shows_the_block_again(self):
        self.summary()
        self.assertIn("Sin vos", self.summary(force=True))

    def test_the_stop_hook_prints_a_system_message_only_with_the_marker(self):
        self.marker()
        event = {"hook_event_name": "Stop", "session_id": "s1"}
        first = json.loads(self.run_hook(STOP_HOOK, event).stdout)
        self.assertIn("Sin vos", first["systemMessage"])
        self.assertIn("4 merges (#10–#13)", first["systemMessage"])
        self.assertEqual(self.run_hook(STOP_HOOK, event).stdout.strip(), "")

    def test_the_output_is_built_in_one_place(self):
        sys.path.insert(0, HOOKS)
        try:
            import autonomous_summary
        finally:
            sys.path.remove(HOOKS)
        self.assertEqual(autonomous_summary.output("hola"), {"systemMessage": "hola"})


# shapes the guard takes well over its time limit to judge, on a fast machine too
SLOW_SHAPES = {
    "rm targets": "rm " + " ".join(f"/tmp/x/file{i:05d}" for i in range(20000)),
    "wrappers": "sudo " * 6000 + "ls",
    "variable uses": "S=/tmp/x; rm " + " ".join(["$S/a"] * 6000),
    "nested quotes": "echo " + '"$(' * 2000 + "ls" + ')"' * 2000,
    "newlines": "cat <<A\n" * 20000,
}


class SlowGuardEndToEnd(Env):
    """A command the guard cannot judge in time is never left to the hook timeout: real processes, real clock."""
    HOOK = os.path.join(HOOKS, "policy_guard.py")
    GUARD = os.path.join(ROOT, "core", "guard", "guard.py")
    HOOK_TIMEOUT = 60  # far over the hook's own limit: a broken clock fails the test instead of hanging it

    def timed(self, script, event):
        start = time.monotonic()
        run = self.run_hook(script, event)
        took = time.monotonic() - start
        self.assertEqual(run.returncode, 0, run.stderr)
        out = json.loads(run.stdout or '{"decision": "allow"}')  # the hook prints nothing for an allow
        out = out.get("hookSpecificOutput", out)
        return out.get("permissionDecision", out.get("decision")), out.get("permissionDecisionReason", out.get("reason")), took

    def hook_event(self, command, session, n):
        return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": "/tmp", "session_id": session, "tool_use_id": f"toolu_{n}"}

    def test_every_slow_shape_is_answered_in_time_and_logged_without_its_text(self):
        self.marker("alone")
        jobs = {name: (self.HOOK, self.hook_event(c, "s1", i)) for i, (name, c) in enumerate(SLOW_SHAPES.items())}
        jobs["autopilot"] = (self.HOOK, self.hook_event(SLOW_SHAPES["rm targets"], "alone", 8))
        jobs["opencode"] = (self.GUARD, {"tool": "bash", "command": SLOW_SHAPES["wrappers"]})
        with ThreadPoolExecutor(len(jobs)) as ex:
            got = dict(zip(jobs, ex.map(lambda j: self.timed(*j), jobs.values())))
        limit = CiTimeout.hook_timeout(self)
        for name, (decision, reason, took) in got.items():
            with self.subTest(name):
                self.assertEqual(decision, "deny" if name == "autopilot" else "ask", reason)
                self.assertTrue(reason.startswith("🔴"), reason)
                self.assertIn("could not judge", reason)
                self.assertLess(took, limit)
        lines = self.log_lines()
        self.assertEqual(sorted(l[3] for l in lines), ["asked"] * 6 + ["deny", "unknown"], lines)
        for line in lines:
            self.assertEqual((line[2], line[4]), ("HIGH", "guard-timeout"), line)
            self.assertRegex(line[5], r"^\(command of \d+ chars, not judged in time\)$")
        self.assertIn(f"(command of {len(SLOW_SHAPES['newlines'])} chars, not judged in time)", [l[5] for l in lines])
        self.assertEqual(len(os.listdir(os.path.join(self.tmp, "pending"))), 5)  # one per asked tool_use_id

    def test_criterion_3_a_long_command_that_also_reads_a_secret_is_still_deny(self):
        rest = "; " + SLOW_SHAPES["rm targets"]
        commands = {"plain": "cat " + SECRET + rest, "inner string": "bash -c 'cd ~ && cat .ssh/config'" + rest,
                    "two shells deep": """bash -c "bash -c 'cd ~ && cat .ssh/config'" """ + rest}
        with ThreadPoolExecutor(len(commands)) as ex:
            jobs = {n: ex.submit(self.timed, self.HOOK, self.hook_event(c, "s1", i)) for i, (n, c) in enumerate(commands.items())}
        limit = CiTimeout.hook_timeout(self)
        for name, job in jobs.items():
            decision, reason, took = job.result()
            with self.subTest(name):
                self.assertEqual(decision, "deny", reason)
                self.assertLess(took, limit)


class SlowGuard(Env):
    """The same clock in-process: a short limit, and one step of the decision made to stall."""
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(guard, "GUARD_SECONDS", 0.2, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def slow(self, step, command="echo hi", **kw):
        real = getattr(guard, step)

        def stall(*args, **kwargs):
            time.sleep(1)
            return real(*args, **kwargs)

        with mock.patch.object(guard, step, stall):
            return self.judge(command, **{"on": False, **kw})

    def test_each_step_of_the_decision_is_under_the_clock(self):
        for step in ("secret", "protected", "segments_in", "marker_write", "notable"):
            with self.subTest(step):
                decision, reason = self.slow(step)
                self.assertEqual(decision, "deny" if step == "secret" else "ask", reason)
                self.assertIn("could not judge", reason)
                self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0.0, 0.0))

    def test_autopilot_cannot_turn_a_time_out_into_auto(self):
        for step in ("protected", "segments_in", "marker_write"):
            with self.subTest(step):
                self.assertEqual(self.slow(step, "git rebase origin/main", on=True)[0], "deny")
        self.assertNotIn("auto", [l[3] for l in self.log_lines()])

    def test_time_out_before_the_secret_checks_end_is_a_deny(self):
        for step in ("secret", "secret_after_cd"):
            with self.subTest(step):
                self.assertEqual(self.slow(step, "cat " + SECRET)[0], "deny")

    def test_a_deny_already_found_is_kept(self):
        cases = [("protected", "cat " + SECRET),  # the outer check returns before the slow step
                 ("notable", "cat " + SECRET),
                 ("protected", "bash -c 'cd ~ && cat .ssh/config'")]  # seen only from inside the inner string, and time runs out before it is judged
        for step, command in cases:
            with self.subTest(step=step, command=command):
                decision, reason = self.slow(step, command)
                self.assertEqual(decision, "deny", reason)

    def test_the_log_of_a_time_out_has_the_size_and_none_of_the_text(self):
        command = "echo token=hunter2hunter2"
        with mock.patch.object(guard, "redact", side_effect=AssertionError("redact can be slow too")):
            self.slow("protected", command, tool_use_id="toolu_1")
        self.assertEqual([l[3:] for l in self.log_lines()],
                         [["asked", "guard-timeout", f"(command of {len(command)} chars, not judged in time)"]])
        with open(os.path.join(self.tmp, "pending", "toolu_1.json")) as f:
            self.assertNotIn("hunter2", f.read())

    def test_a_command_judged_in_time_keeps_its_answer_and_leaves_no_clock(self):
        for command in ("git status", "git push origin main", "cat " + SECRET):
            with self.subTest(command):
                quiet = guard.decide({"tool": "bash", "command": command, "cwd": ROOT}, POLICY)
                self.assertEqual(self.judge(command, on=False), quiet)
                self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0.0, 0.0))

    def test_callers_that_do_not_log_have_no_clock(self):
        with mock.patch.object(guard, "protected", lambda *a: time.sleep(0.4)):
            self.assertEqual(guard.decide({"tool": "bash", "command": "echo hi", "cwd": ROOT}, POLICY)[0], "allow")

    def test_a_long_command_judged_in_time_is_logged_without_delay_and_without_its_secret(self):
        command = "git push origin main --token=abc123 " + "word " * 1000
        with mock.patch.object(guard, "GUARD_SECONDS", 8, create=True), mock.patch.object(guard, "action_text", wraps=guard.action_text) as text:
            start = time.monotonic()
            self.assertEqual(self.judge(command, on=False, tool_use_id="toolu_2")[0], "ask")
            self.assertLess(time.monotonic() - start, 3)
        self.assertEqual(text.call_count, 1)
        self.assertIn("--token=*** word", self.log_lines()[0][5])
        self.assertNotIn("abc123", self.log_lines()[0][5])

    def test_criterion_1_an_alarm_lost_inside_a_callback_rings_again(self):
        class Callback:
            def __del__(self):
                time.sleep(0.4)  # the first alarm goes off in here, where Python drops what it raises

        def stall(*args):
            Callback()
            time.sleep(3)

        with mock.patch.object(guard, "protected", stall), mock.patch.object(sys, "unraisablehook", lambda *a: None):
            decision, reason = self.judge("echo hi", on=False)
        self.assertEqual(decision, "ask", reason)
        self.assertIn("could not judge", reason)

    def test_criterion_1_no_except_exception_on_the_way_up_swallows_the_time_out(self):
        def stall(*args):
            try:
                time.sleep(1)
            except Exception:
                pass

        real = guard.protected
        once = lambda which, seconds, interval=0, arm=signal.setitimer: arm(which, seconds, 0)  # one alarm: the repeat cannot save it
        with mock.patch.object(guard, "protected", lambda *a: stall() or real(*a)), mock.patch.object(signal, "setitimer", once):
            decision, reason = self.judge("echo hi", on=False)
        self.assertEqual(decision, "ask", reason)
        self.assertIn("could not judge", reason)

    def test_criterion_2_a_deny_must_stay_a_deny_when_time_runs_out_after_it(self):
        decision, reason = self.slow("notable", "touch " + guard.marker_path(self.session))  # a deny that is not about a secret
        self.assertEqual(decision, "deny", reason)
        self.assertNotIn("could not judge", reason)

    def test_criterion_2_a_deny_of_the_merge_gate_stays_a_deny_when_time_runs_out_after_it(self):
        with mock.patch.object(guard, "merge_gate", lambda *a: [("deny", "no review for this merge", "merge-without-review")]):
            decision, reason = self.slow("rm_outside_tmp", "git merge topic")  # runs after the gate
        self.assertEqual(decision, "deny", reason)
        self.assertIn("no review", reason)

    def test_criterion_3_a_secret_found_in_an_inner_string_stays_denied_when_time_runs_out_later(self):
        decision, reason = self.slow("rm_outside_tmp", """bash -c "bash -c 'cd ~ && cat .ssh/config'" """)
        self.assertEqual(decision, "deny", reason)
        self.assertIn("is a secret", reason)

    def test_criterion_3_a_long_command_that_also_reads_a_secret_is_still_deny_two_shells_deep(self):
        command = """bash -c "bash -c 'cd ~ && cat .ssh/config'" """
        self.assertEqual(self.judge(command, on=False)[0], "deny")  # judged in time
        decision, reason = self.slow("protected", command)
        self.assertEqual(decision, "deny", reason)

    def test_criterion_3_eval_nesting_gets_the_same_deny_in_time_and_on_time_out(self):
        for command in ("""eval "eval 'cd ~ && cat .ssh/config'" """, """eval "bash -c 'cd ~ && cat .ssh/config'" """):
            with self.subTest(command):
                self.assertEqual(self.judge(command, on=False)[0], "deny")  # judged in time
                decision, reason = self.slow("protected", command)
                self.assertEqual(decision, "deny", reason)


class PolicyHookEndToEnd(Env):
    """Criteria 5, 6 and 9 through the installed PreToolUse hook (a subprocess), not only through guard.decide."""
    HOOK = os.path.join(HOOKS, "policy_guard.py")

    def bash(self, command, **extra):
        event = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": command}, "cwd": ROOT, "session_id": self.session, **extra}
        run = self.run_hook(self.HOOK, event)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)["hookSpecificOutput"]["permissionDecision"] if run.stdout.strip() else "allow"

    def test_an_ask_runs_and_logs_one_auto_line_only_with_the_marker(self):
        self.assertEqual(self.bash("git rebase origin/main"), "ask")
        self.assertNotIn("auto", [l[3] for l in self.log_lines()])  # without the marker the ask is logged as `asked`, never `auto`
        self.marker()
        self.assertEqual(self.bash("git rebase origin/main"), "allow")
        auto = [l for l in self.log_lines() if l[3] == "auto"]
        self.assertEqual(len(auto), 1, self.log_lines())
        self.assertEqual(auto[0][2], "HIGH")

    def test_a_subagent_call_with_the_parent_session_runs_as_auto(self):
        self.marker()
        self.assertEqual(self.bash("git reset --hard", agent_id="a1", agent_type="worker"), "allow")
        self.assertEqual(len([l for l in self.log_lines() if l[3] == "auto"]), 1)

    def test_hard_denies_and_marker_writes_still_deny_through_the_hook(self):
        for on in (False, True):
            if on:
                self.marker()
            self.assertEqual(self.bash(f"touch {self.sessions}/s1/autonomous"), "deny")
        for command in ["git push --force origin ai/x", "git branch -D x", "gh secret set X", "gh auth token", "git push origin :x"]:
            self.assertEqual(self.bash(command), "deny", command)
        self.assertEqual([l for l in self.log_lines() if l[3] == "auto"], [])

    def test_the_unsandboxed_flag_reaches_the_marker_check(self):
        run = self.run_hook(self.HOOK, {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": ROOT, "session_id": "s1",
                                        "tool_input": {"command": "echo hi > ~/.ai-setup/other", "dangerouslyDisableSandbox": True}})
        self.assertEqual(json.loads(run.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_without_the_marker_no_ask_becomes_allow(self):
        gh = os.path.join(self.tmp, "bin", "gh")  # a `gh` that fails, so nothing here can reach GitHub
        os.makedirs(os.path.dirname(gh))
        with open(gh, "w") as f:
            f.write("#!/bin/sh\nexit 1\n")
        os.chmod(gh, 0o755)
        with mock.patch.dict(os.environ, {"PATH": os.path.dirname(gh) + os.pathsep + os.environ["PATH"]}):
            for command in ["git rebase origin/main", "git reset --hard", "gh pr comment 3", "git push -f origin ai/x"]:
                self.assertEqual(self.bash(command), "ask", command)
        self.assertEqual([l for l in self.log_lines() if l[3] == "auto"], [])


class MarkerExtras(Env):
    def test_off_without_a_marker_is_quiet_and_leaves_none(self):
        self.submit("autopilot: off")
        self.assertFalse(self.on())

    def test_the_marker_holds_an_iso_time(self):
        self.submit("autopilot:")
        with open(os.path.join(self.sessions, "s1", "autonomous")) as f:
            datetime.datetime.fromisoformat(f.read().strip())

    def test_the_on_notice_is_shown_to_the_user_and_the_agent(self):
        out = self.submit("autopilot:")
        self.assertTrue(out.get("systemMessage"))
        self.assertIn("decisions", out["hookSpecificOutput"]["additionalContext"])

    def test_mcp_write_like_names_that_hide_the_verb_still_deny(self):
        named = json.dumps({"path": os.path.join(self.sessions, "s1", "autonomous")})
        for name in ("files.write_file", "files.delete", "fs.create_directory", "files.move"):
            self.assertEqual(guard.decide({"tool": "mcp", "name": name, "input": named, "session": "s1"}, POLICY)[0], "deny", name)

    def test_the_edit_hook_denies_with_the_marker_present_too(self):
        path = self.marker()
        run = self.run_hook(EDIT_HOOK, {"hook_event_name": "PreToolUse", "tool_name": "Edit", "tool_input": {"file_path": path}, "cwd": ROOT})
        self.assertEqual(json.loads(run.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_secret_denies_hold_for_a_subagent_and_an_unsandboxed_call(self):
        for kw in ({"agent_id": "a1"}, {"unsandboxed": True}):
            self.assertEqual(self.decision(f"cat {SECRET}", **kw), "deny", kw)
            self.assertEqual(self.decision("git push --force origin ai/x", **kw), "deny", kw)


class DecisionsInstruction(unittest.TestCase):
    """The rule has one home: the text the hook injects while the mode is on. core/AGENTS.md does not repeat it."""

    def test_the_hook_text_carries_the_whole_rule(self):
        text = autonomous_mode.mode_on("/dev/logs/decisions/s1.md")
        for needle in ("/dev/logs/decisions/s1.md", "what · why · how to undo", "overrides the Limits", "do not stop to ask at the gates",
                       "scope, design, conflict resolution, deferring a review finding", "still denies secrets, force pushes, pushes to main",
                       "without a PASS review report and green CI", "`autopilot: off` turns the mode off"):
            self.assertIn(needle, text)

    def test_the_rules_file_does_not_repeat_it(self):
        with open(os.path.join(ROOT, "core", "AGENTS.md"), encoding="utf-8") as f:
            self.assertNotIn("autopilot", f.read())


class Installed(unittest.TestCase):
    def test_the_hooks_are_registered_and_installed(self):
        home, build = tempfile.mkdtemp(), tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        self.addCleanup(shutil.rmtree, build, True)
        run = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "install.py"), "--home", home, "--build", build, "--tools", "claude"], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        with open(os.path.join(home, ".claude", "settings.json")) as f:
            hooks = json.load(f)["hooks"]
        for event, script in (("UserPromptSubmit", "autonomous_mode.py"), ("Stop", "autonomous_summary.py")):
            self.assertEqual(sum(script in h["command"] for g in hooks[event] for h in g["hooks"]), 1, script)
            self.assertTrue(os.path.exists(os.path.join(home, ".claude", "hooks", script)))


if __name__ == "__main__":
    unittest.main()
