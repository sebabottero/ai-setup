# Design decisions

Six choices that shape ai-setup, and what each one costs.

## 1. One guard for every tool
**Decision:** a single `core/guard/guard.py` decides allow / ask / deny. Each adapter only translates its tool's hook format into that one JSON shape.

- **Why:** the rules cannot drift between Claude Code and OpenCode. A test written once covers both.
- **Cost:** the guard is the lowest common denominator. Tool-specific features (Claude's OS sandbox) live in the adapter, not in the shared logic.

## 2. A seatbelt, not a wall
**Decision:** the guard reads shell text with regexes and says so. The gaps it cannot see (base64, commands built inside a script) are listed in `tests/test_guard.py` (`KnownGaps`) as expected failures.

- **Why:** an honest limit beats a claim of safety. The real wall is the OS sandbox Claude gets from the same `policy.json`.
- **Cost:** in OpenCode there is no OS wall by default, only rules and the guard; `install.py --opencode-sandbox` opts in to an `srt` wall built from the same policy (settings still to verify against srt). The README's Limits section says so.

## 3. One writer per ticket
**Decision:** `flow-ticket` plans and delegates. A single `sub-builder` writes, inside its own git worktree and an allowlist. Review, tests and checks are read-only and run in parallel.

- **Why:** no two agents edit the same files, and the agent that wrote the code never grades it.
- **Cost:** writing is sequential. Claude Code cannot limit paths per subagent, so the allowlist is enforced by the prompt there and by config in OpenCode.

## 4. Layers only add
**Decision:** `core/` is generic and always installed. Your language, tone and company tools go in extra layers, which can live in a private repo (`--layers-dir`). A layer can add rules and never remove one.

- **Why:** the public repo stays free of anything personal, and nobody can weaken `core/` by installing a layer.
- **Cost:** a layer cannot remove a core rule. A few keys (`push_allow`, `rm_zones`, `allow_*`) do add exceptions, and editing a `policy.json` asks for OK.

## 5. Merge, back up, check before writing
**Decision:** the installer merges into `settings.json` and `opencode.json` instead of replacing them. It copies whatever it replaces to `~/.ai-setup-backups/<date>/`. It checks the composed policy (nothing both allowed and asked) before touching anything.

- **Why:** your hand-written rules survive, and a bad layer stops the install with the offending rule.
- **Cost:** choosing fewer layers removes nothing by itself. You uninstall a layer explicitly with `--uninstall`.

## 6. Protected paths ask in the live checkout only
**Decision:** every protected path keeps its native `Edit(<path>)` ask rule and its sandbox `denyWrite`, both absolute paths of the live checkout. A worktree copy of the same file is edited without a question.

- **Reversed:** an earlier version asked inside ticket worktrees too, with per-ticket scoped approvals (an owner-written scope file, ask once per listed path). It is removed: a worktree copy changes nothing until the live checkout is updated (hooks and the guard run from it; policy, rules and wiring also need `./install.sh`), so those prompts and the command the owner ran per ticket protected nothing that the review before the merge does not already cover.
- **What is left:** the `marker_edit.py` hook on `Edit|Write|MultiEdit|NotebookEdit`, because the Bash guard does not see those tools: it denies edits of the sessions folder (the autopilot marker) and asks for edits of the pending-ask folder. It answers `ask` if it errors; if it does not run at all the normal pipeline decides, so an install-time check and a SessionStart warning report a missing one.
- **Known gaps:** a worktree copy of a protected file is edited without a question (on purpose); a symlink inside a worktree that points into the live checkout, edited with Edit or Write, is not verified to hit the native rule.
- **Upgrading:** `./install.sh` drops the old `scoped_edit.py` hook entries and, if the old link exists, points it at `marker_edit.py`, so a session opened before the install keeps working. Between `git pull` and `./install.sh` that link dangles and Edit and Write are blocked: run `./install.sh` after the pull.
