# ai-setup reference

Details moved out of the [README](../README.md). Design notes: [DESIGN.md](DESIGN.md).

## Spend fewer tokens (Claude Code)
| Piece | What it does | When |
|---|---|---|
| **`coach` skill** | Before a task: which model and effort to use, and your request rewritten as goal · done when · out of scope · where to start | `/coach` or "which model should I use?" |
| **Context notice** (hook) | One info line when the session passes 100k tokens, then every 50k. Never blocks; thresholds via `CLAUDE_CONTEXT_NOTICE_START` / `_STEP` | Every prompt |
| **Usage audit** (`adapters/claude/usage_report.py`) | Reads your own transcripts: sessions over 150k, models, top tools, guard decisions, and an ask-fatigue baseline (asks per day, ask rate per ISO week, approval rate from the outcome lines, top 5 ask rules). `--ticket <slug>` adds tokens, turns and wall time per ticket from its `run.json`. Local only, sends nothing | On demand |

The notice you see in the chat: `Context is 180k tokens. Long sessions cost more and answer worse: say handoff and I write it, then /clear.`

What `coach` answers (example):
```text
Task: bug
Model: sonnet · effort medium
- reproduce first, strong model only if it stays unclear
Prompt (copy):
> Goal: login returns 500 when the email has a "+"
> Done when: a failing test reproduces it, then passes
> Out of scope: the signup form
> Start from: src/auth/login.ts
Missing: which environment fails? (default: local)
```
`tune-setup` closes the loop: every ~30 days it reads your `/insights` data and proposes a diff to re-tune `coach`, the notice thresholds and `grillme`. It edits only after you approve.

## Limits
- **Protected paths: they ask in the live checkout only.** Each `protected_paths` entry is a native `Edit(<path>)` ask rule with an absolute path of the checkout the installer ran from, plus a sandbox `denyWrite`. A worktree copy of the same file is edited without a question, on purpose: nothing changes until the live checkout is updated. Hooks and the guard run from it, so a merge plus `git pull` is enough for them; policy, rules and wiring also need `./install.sh`. The wall is the review before the merge. Not verified: whether an Edit through a symlink that sits in a worktree and points into the live checkout asks. The installer warns loudly when it runs from a ticket worktree.
- **Edits the Bash guard does not see.** The `adapters/claude/hooks/marker_edit.py` hook (PreToolUse on `Edit|Write|MultiEdit|NotebookEdit`) denies an edit inside the sessions folder (the autopilot marker; `AI_SETUP_SESSIONS_DIR`) and asks for one inside `~/.ai-setup/pending` (`AI_SETUP_PENDING_DIR`), under any spelling (case, `..`, symlink). A hook error answers `ask`; a hook that does not run at all leaves the normal pipeline in charge, so an install-time check and a SessionStart warning report a missing one. To see how often asks happen, run `python3 adapters/claude/usage_report.py N` (asks per day, approval rate).
- **A slow guard asks.** When it answers a real agent (the Claude hook, the OpenCode entry point), `guard.py` gives itself 8 s (`GUARD_SECONDS`). A command it cannot judge in that time is an `ask`, high risk, rule `guard-timeout`. It is a `deny` with autopilot on, or if the secret checks on the whole command had not finished, and a deny already found stays. `actions.log` gets `(command of N chars, not judged in time)`, none of its text. For any other command the log redacts only the first 2,000 characters and drops the rest.
- **A guard hook that fails blocks.** The `policy_guard.py` entry in `settings.json` has `"onFailure": "block"`, also on an existing install after `./install.sh`: when the hook dies or times out, Claude Code blocks the call. This needs Claude Code 2.1.295 or later; an older one runs the command. So a broken guard (a bad merge, no `python3`) blocks every Bash and MCP call until you repair it from your own terminal. No other hook has it: `action_trace.py` can still miss its log line for a huge command.
- **macOS first.** Linux works for the guard, the installer and the tests (CI runs Ubuntu); `bootstrap.py` lists the brew packages
  for your own package manager instead of installing them. No Windows.
- **A seatbelt, not a wall.** The guard now judges what is inside `bash -c`, `eval`, `curl ... | sh` and inline `python -c`
  that starts commands, and follows `cd` before a relative secret name. It also reads the whole command once more with every quote and backslash deleted, so a secret path spelled with quotes or escapes is a `deny`, also inside `bash -c` / `eval` strings; that second reading never adds an ask, and text that names a secret behind quotes is denied too. It is a text check, not a shell parser. Some spellings it does not see: `~//.ssh`, `~/./.ssh`, `./.ssh` after a `cd`, braces, a quoted glob, ANSI-C escapes, variables and encoded names, and a `cd` it cannot place (`cd -- ~`, `cd ~>file`, `pushd`, `builtin -- cd`, `bash -c -- "cd ..."`, right after `&`, `|`, `!`, `elif` or a `case` arm, under a comment that ends in `\`, after a quoted value that holds spaces and `.`, `/`, `~` or `-`, or a relative `cd` that follows a `cd` that is only text). The OS sandbox is the wall. Inline code that only reads the setup's rules (`json.load(open('core/policy.json'))`) does not ask; code that writes them (`open(..., 'w')`, `write_text`, `os.remove`, `writeFileSync`) does. Inline Python that only calls `subprocess` for read-only git (`show`, `ls-files`, `diff`, `log`, `status`, list form, literal args) does not ask either. `touch` of a protected path asks like `rm` and `cp` (it is a write word, also inside a backtick or `$( )`). A command line made only of `read_only_commands` (`cat`, `grep`, `git diff`, `sed -n 5,9p`...) never asks about a protected path, even when its text holds `rm` or `cp`. `rm` / `rmdir` runs without asking when every target is in tmp or inside an `rm_zones` folder (a layer's policy key, a list of paths, `~` allowed, default none, so by default it asks outside tmp). Age, session and git tracking do not matter: uncommitted files inside a repo of a zone go too. A target in a zone must be a literal path (no glob, unresolved variable, `$(...)`, backslash, `..` or trailing `.`), exist, and be strictly inside the zone (`zone/lnk` the link itself goes, `zone/lnk/x` and `zone/lnk/` ask). It still asks for: a direct child of `dev_root` and `<dev_root>/keys`, whatever the zones say; a `.git`, anything inside one or inside a `*.git` folder; a folder holding a `.git` at any depth (the `.git` file of a linked worktree included) or a bare repo (`HEAD`, `objects`, `refs`); a file, or a folder holding one, that matches `deny_files` or is a local settings or key file (`*.env`, `.env.*`, `*.pem`, `*.key`, `*.p12`, `*.p8`, `*.pfx`, `*.jks`, `*.keystore`, `id_rsa`, `id_ed25519`, `credentials.json`, `*.tfvars`, `*.tfstate`, `*.local.json`: git usually ignores them); a protected path or a folder that may hold one (so every direct child of the live setup checkout); `rmdir -p`; and a folder that cannot be read or takes too long to look through: 3 seconds for the whole command line, well inside the guard's 8 s (`GUARD_SECONDS`). A zone counts only if it is absolute, a real path (no symlink in it), and not `/`, home or a folder that holds home; it may be outside `dev_root`, and it must also sit inside the sandbox's `allow_write`. A relative target runs only when the tool sent the folder, the `rm` is not inside a `bash -c` / `eval` string, and the line has no `env`, `sudo`, `eval`, `CDPATH`, `source`, `.` or `-execdir`, and no `cd` next to a parenthesis, a backtick or a line that ends in `&&`, `||` or `|` (that `cd` may move nothing); the OpenCode plugin sends no folder, so there the target must be absolute. A line with `mv`, `ln`, `rsync`, `move`, `rename` or `replace` asks for every zone target, since a repo can be moved in first. A `cd` the guard cannot read with certainty (quotes, comments, heredocs, braces, `builtin cd`) makes relative paths ask. It follows only `cd [-L|-P] [--] <one path>` with no `..` in the path; anything else (`chdir`, `pushd`, extra words, the last element of a pipeline, anything after a lone `&`) leaves the folder unknown. `rm` is judged on the real shell words (a quoted word is one target), `env -S 'rm x'` counts as `rm x`, and `xargs rm` always asks. Not seen (`KnownGaps`): `rm -rf /tmp/$X`, and a shell function or zsh `autocd` that changes folder before the `rm`. The same guard also asks for `git remote set-url` / `remote add` and `git config` of a `remote.*` or `*url*` key (reads with `--get` / `--list` do not), judges commands inside `$( )`, backticks, `<( )` and `>( )` and a `/usr/bin/git` or `/usr/bin/env` named by path like the bare name, and asks when `--output` (any prefix, also spelled with an escape or a variable) or a `sed` `w` command writes a protected path. It misses a config edit in a folder named by a glob or a substitution (`KnownGaps`). It still cannot read a script file (`sh deploy.sh`),
  a command built from a variable that is not a plain literal, or base64: those stay as `expectedFailure` in `tests/test_guard.py`. The OS sandbox is the wall (Claude only).
- **Comment bodies.** `gh pr comment` / `gh issue comment <N> [--body-file -|-F -] <<'E'` with a quoted delimiter, the terminator `E` and nothing but whitespace after it is judged by its first line only: the body is text, so a line like `gh pr merge 3` in it does not trip the merge gate (the command still asks as a comment). The secret check still reads the whole text; a protected path named in the body is not a write (see below). Any other shape (unquoted delimiter, `#N`, a carriage return or control character, extra text before or after, another command) is judged as before.
- **Text that only mentions a command.** A quoted string is not split at the `;` or newline inside it when the quotes pair up and the line has no backslash, backtick, `$( )`, `${ }`, `$'`, `<( )`, here-string, `#` or `if`/`case`/loop word outside the quotes (`gh pr comment 3 --body "done; then git push origin main"` is a comment, not a push). A `cat >[>] file <<'E'` or `tee [-a] file <<'E'` heredoc (quoted delimiter, the file not under `.git`) has its body judged as text, not as commands, when the heredoc line holds nothing else, quotes pair up before it, and every command of the rest of the line is on a short list (`gh`, `git`, `cat`, `tee`, `echo`, `cd`, `ls`, `rm`, `grep`, `head`, `tail`...; not a shell, interpreter, `source`, `./file`, `xargs`, `env`, or a `git` / `gh` subcommand that runs a file). `cat > s.sh <<'E' ... E` then `bash s.sh`, `<<'E' | python3 -` and a body that is not closed keep being judged body and all.
- **Scripts under protected paths.** `python3|python [-I -u -E -B -s -S] x.py` does not count its own script path as a write to `protected_paths` (`python3 -I core/guard/render_gate.py x.md && cp x.md y.md` runs); the rest of the line still does (`cp y core/guard/x.py`, `sed -i ... core/policy.json`, `-m`, `-W x`, a second path). `install.py`, `install.sh` and anything under `build/` keep asking.
- **A line that only names a protected path.** The protected-path check looks for a write and for a protected path anywhere in the line. Before it asks, the guard reads the whole line strictly and stays quiet only when it understands all of it and no target is a protected path of the live checkout (the one the hooks run from), with `..` and `~` resolved, as written and with links resolved, ignoring letter case. Understood: the commands of `read_only_commands` and `printf` whose format only copies text (`%s`, `%%`, `\n`, `\t`) (with `>`, `>>` to a plain target), `cd` to a folder that exists, a short literal variable (`S=/tmp/x`), `$HOME` and `$TMPDIR`, plain `cp`, `mv`, `rm`, `tee`, `touch`, `mkdir`, `chmod` and `sed -i` with a simple `s`, `d` or `p` script (after a bare `-i` comes `''`, a suffix like `.bak` or `-e`: macOS takes that word as the backup suffix), `cut -c|-d|-f`, a `cat >[>] file <<'E'` or `tee [-a] file <<'E'` heredoc alone on its line (its body is text; the file name quoted whole or not at all), the `gh pr|issue comment` body, the installer of another copy of ai-setup with `--dry-run`, and inline Python that only reads (below). Anything else (the macOS spellings `/System/Volumes/`, `/.vol/`, `/.nofollow/`, `/.resolve/`, a pipe into a writer, loops, `$( )`, backslashes, globs in a target, other variables, an unquoted variable that is empty or holds spaces or globs, `xargs`, `cp -t`, `ln`, `>&`, `>|`, other interpreters and code, a write inside the destination of a `cp -r` or `mv` made on the same line) asks as before. Inline Python counts as a read only as `python3 -I - <<'E'` alone on its line, or `python3 -I -c` with one quoted string and no `$`, when all of this holds: it uses only the syntax a reading script needs (no `match`, class, `def`, `lambda`, `try`, `while`, walrus; `with` only on `open()`), imports only `ast`, `collections`, `datetime`, `json`, `os` or `re` (no `from`, no `as`) and names only a short list of their read functions; every other name is its own or a harmless builtin; no dunder or frame attribute; `open()` is called with one positional argument and no write mode; and the code does not mention a file the same line writes, which also writes no `.py`, `.pyc`, `.pth` or `.so`. So a `git worktree` copy of a protected file is written without a question: it changes nothing until the live checkout is updated (hooks and the guard run from it; policy, rules and wiring also need `./install.sh`).
- **The live installer.** Running the live checkout's `install.py` or `install.sh` asks as `protected_paths`, inside the sandbox too and in autonomous mode, unless that same command has `--dry-run`. A copy in a worktree is not covered by this rule (outside the sandbox `unsandboxed_ask_commands` still asks).
- **Not seen (known gaps, the OS sandbox stops the direct writes when the command is sandboxed).** `dd of=`, `git apply`, `git -C <live> checkout <ref> -- <file>`, `rsync`, `install`, `sed -Ei`, `sed -I`, `sed --in-place`, `gsed`, inline Python that copies over a file or opens an expanded `~` path, a link or another letter case that leads to the live setup, moving or deleting the folder that holds it, `sort -o`, a relative target after `cd` inside the live checkout, a glob target, `cp` of a folder or file into the live root, the installer after a `<<` that opens no heredoc (in a comment or quotes), and the installer run as `bash < install.sh`, `dash install.sh` or behind an empty variable (`$E ./install.sh`, `python3 $E install.py`).
- **Known false alarms.** These ask although they change nothing live: a pipe into `tee` after `cd` into the live checkout; inline Python writing a worktree copy (by its path, or after `cd` into the worktree); `./install.sh --dry-run > $TMPDIR/log` run in the live checkout (the redirect is understood only for a copy's dry run).
- **OpenCode** uses a beta plugin API; our side is tested with a fake context, not the real OpenCode. **Codex** gets instructions and skills only.
- **Short closing receipt.** Every task ends with at most 5 parts, about 100 words and never over 150: result (branch and SHA), criteria with their test, checks and review, watch out (failures, skipped checks, high-risk changes, external writes, open doubts: always shown, even over the limit) and next action. A part with nothing to say is left out. `ticket-flow` Gate 2 uses the same receipt plus the PR title and the path of its draft.
- **Notes.** Lines older than 90 days and files over their cap (`knowledge.md` 50 lines, `## Decisions` 30) show up in `ai-audit`; nothing is created or deleted for you.
- **Review history.** `review_report.py header` copies an earlier non-empty report to `<branch>.r<N>.md` before the new one is written (the newest stays at `<branch>.md`, which the merge gate reads); running it twice without a new report adds no round. `review_report.py log --stage 3|4` appends one tab-separated line to `$DEV/logs/reviews.log` (time, repo, branch, round, stage, verdict, findings per severity, then triage counts `fix_now/defer/reject`; read from the severity and triage columns of the issues table, which `sub-review` writes as a fixed table: severity `blocking | major | minor | nit` · triage `fix_now | defer | reject` · one-line reason · file:line · problem · fix; old reports with `critical/warning/nit` are still read, and a table header row is never counted). `review_report.py rounds --stage 3|4` prints `stage=N rounds=R open=O stop=yes|no` from `reviews.log` (`stop=yes`: 2 rounds in the stage and `blocking`/`major` still open). `ticket-flow` keeps the same 2-round cap by itself, without calling it. `ai-audit` practice 1 counts reports in nested folders, one per branch, and reports earlier rounds apart.
- **Security review.** `ticket-flow` stage 3 runs a read-only security review in parallel with `leaf-verify` when the tier is High or `git diff --name-only` matches a sensitive path (storage format, parsers of external text, network code, server/worker handlers, CSP/headers, deploy/CI config, dependency manifests); with no match the orchestrator reads the diff against those categories and, when in doubt, runs it. A `Security-sensitive paths` section in the repo's `AGENTS.md` replaces that list. Claude Code uses `/security-review` (after `git add -N <new files>`, since it misses untracked files); where there is no such skill (OpenCode, Codex) it does not run and the receipt says `security review: not run (no /security-review)`. `sub-review` gets the findings in its brief (turn 2, after `leaf-verify` ‖ the review) and writes them as normal rows of the same issues table, each `problem` starting with `security:`, so the merge gate and `rounds` count them unchanged; a finding without `file:line` and a failure scenario is at most `minor`. Round 2 and stage 4 re-run it only if the fix diff touches a sensitive path or an earlier round had a `blocking`/`major` `security:` row. At Gate 1 a sensitive path in the allowlist already turns it on. The receipt always has `security review: ran (trigger: path|judgment|tier) · findings: <counts>`, `security review: skipped (no sensitive path)` or the `not run` line. Details: `core/skills/ticket-flow/security.md`.
- **No telemetry.** The guard keeps a local log (`~/.ai-setup/guard.log`: time, decision, rule; never the command). `AI_SETUP_GUARD_LOG=off` disables it.
- **Action log.** `$DEV/logs/actions.log` (`AI_SETUP_ACTIONS_LOG`, `off` disables) lists, per session, what ran
  outside the sandbox, what matched `log_commands` (local commits, installs) and every ask, with its risk. The command is kept
  redacted (tokens, `Bearer`, `*_KEY=`, long opaque strings → `***`; paths stay readable) and cut to 240 chars. Reads and sandboxed work are not listed.
  **How an ask ended** (Claude Code): the line format is unchanged (time, session, RISK, what, rule, command); a later line with the same session and command has `approved`, `declined` or `unknown` in the "what" column, so a reader that only knows `ran` / `asked` / `denied` still works. The guard leaves a pending marker per asked `tool_use_id` in `~/.ai-setup/pending/` (`AI_SETUP_PENDING_DIR`, `off` disables); the `ask_outcome.py` hook (PostToolUse, PostToolUseFailure, SessionEnd, SessionStart) writes `approved` when the tool ran (a failed run counts, unless the error starts with Claude Code's own refusal text ("The user doesn't want to proceed with this tool use", "Permission to use ... has been denied", "Permission for this tool use was denied") or the user interrupted; shell output such as `Permission denied` does not count). `declined` is **inferred**, not reported by Claude Code: the marker was still there when the session ended, or (swept at the next SessionStart) it is older than 24 h and its session is not the current one. A `declined` line is stamped when it is inferred (session end, or the next-session sweep), not when the user decided, so its time is not the decision time: S3 / S5 and any reader must use the `asked` line's time for that. A real user decline might surface as PostToolUseFailure and be recorded as `approved` if the error wording differs from the one the hook recognises (unverified). A tool the user approved but that never ran also reads as `declined`; an approval given more than 24 h after a crash is lost. OpenCode never hears the answer: the plugin's ask is followed by `unknown`. Verified against the Claude Code 2.1.317 binary: `tool_use_id` and `session_id` in the PreToolUse / PostToolUse payloads, `PostToolUseFailure` (`error`, `is_interrupt`), `SessionEnd`; not verified: what a user decline fires (the `PermissionDenied` event is for the auto-mode classifier, so it is not used).
- **One ticket flow.** Every ticket takes the same path. The Gate 1 message has one `Extras:` line saying what is on and why: tracker, `/security-review` (high risk or sensitive path), plan critic (high risk or on request), split, re-review (only if the code changed after review, or high risk). `sub-tester` runs on high risk only; the writer writes one test per criterion on every ticket. Before Gate 2 the ticket is committed and, on Claude Code with `push_allow` covering `ai/*`, pushed and checked against CI; with open `blocking`/`major` findings or red local checks it is committed but not pushed. There is no run record, model switch or PR comment.
- **Commit and push.** `setup-commit` commits when you ask; "commit this" alone never pushes. A push you ask for follows the push
  rule of your instructions: without an exception there, it waits for your OK.
- **ticket-flow support files.** `core/skills/ticket-flow/SKILL.md` holds the flow every ticket uses; `extras.md` (plan critic, slices), `post-pr.md` (stage 4 re-review, worktree cleanup) and `security.md` (stage 3 security review) sit next to it and say when to read them.
- **Run record.** `core/guard/run_json.py update <ticket> ...` keeps `$DEV/handoffs/<ticket>/run.json` (run by hand: `ticket-flow` does not call it, so only tickets where someone ran it have one; review rounds go to `reviews.log`, and `rounds` is kept for older runs; the ticket must be a plain folder name, and with no policy to read the dev root it fails instead of writing under `~`; `--dev-root DIR` overrides): `sessions`, `branch`, `pr`, `reports`, `rounds` (`stage`, `n`, `verdict`, `report`), `start`, `end`. `--session auto` reads the id that the `ask_outcome` hook stored at SessionStart in `~/.ai-setup/sessions/<hash of the real cwd>` (`AI_SETUP_SESSIONS_DIR`, `off` disables); with none stored it adds nothing and prints a note. The newest session started in a folder wins. A journal for reading; nothing resumes from it. `usage_report.py --ticket <slug> [--dev-root DIR]` reads it and prints tokens, turns and wall time of its sessions from `~/.claude/projects/*/<session_id>.jsonl` (`AI_SETUP_PROJECTS_DIR` overrides); a session id without a transcript, or a run.json with no ids, is named as missing and never estimated. `core/scripts/metrics.py --week [2026-W47] [--dev-root DIR]` writes `$DEV/logs/metrics-<YYYY-Www>.md` (this ISO week by default): rounds to PASS per branch (`reviews.log`), ask answers (`actions.log` outcomes, each ask dated by its `asked` line), runs per ticket and tokens and time per ticket (`run.json`), findings by severity and triage (old 7-field and new 8-field review lines), plus the branch's own commits (`origin/main..branch`, else `main..branch`; `n/a` without a base ref) from `git log` of `$DEV/repos/<repo>`. A run.json that is not an object or has no readable `start` is skipped and counted in the file. It reads `AI_SETUP_ACTIONS_LOG`, `AI_SETUP_GUARD_LOG`, `AI_SETUP_REVIEWS_LOG` like the guard, rewrites no log, and ends with an `Outside-sandbox commands` section: the `actions.log` lines that are MEDIUM, `ran`, rule `outside-sandbox` in the week, grouped by command head (env assignments, `cd`/`export` setup segments and path prefixes skipped; the first real command of a compound line), top 15 by count plus `other` and a total, `none` when empty; the text is the already redacted log text. Known limits: each assistant message id is counted once per transcript (Claude Code repeats it on every content-block line); wall time is the sum of per-session spans, not elapsed time; `--ticket` and the per-ticket cost ignore `<session>/subagents/agent-*.jsonl` transcripts (they exist and carry usage), so cost per ticket is understated; `metrics.py` imports `adapters/claude/usage_report.py`, so the token measure is Claude-only; outside-sandbox heads can be a shell keyword or wrapper (`for`, `eval`, `timeout`, `env`, `sudo`) or a path fragment, so a label can be weak while the totals stay exact. Log fields are validated before git runs (plain repo folder under `$DEV/repos`, branch not starting with `-`), and a symlinked output file is refused.

## Why
- **Seatbelt plus wall.** A regex over shell text can be fooled (base64, commands built inside a script). Those gaps are listed
  openly in the tests (`KnownGaps`); the real wall is the OS sandbox Claude gets from the same policy.
- **One writer per ticket.** `flow-ticket` plans and delegates, a single `sub-builder` writes in its own git worktree, and
  review, tests and checks run read-only in parallel. Nobody grades their own work.
- **Layers, not forks.** Generic rules live in `core/`; your language, tone and company tools go in private layers loaded with `--layers-dir`.

## What changes compared with a stock Claude Code / OpenCode

Stock tools already have permission prompts, subagents and skills. This repo adds the parts you would otherwise build and maintain by hand:

| Area | Stock setup | With ai-setup |
|---|---|---|
| Shell safety | Per-tool permission patterns, configured separately in each tool | One `policy.json`; a guard that also judges what is inside `bash -c`, `eval` and `curl \| sh`; secrets are a hard `deny` |
| Hard limit | Optional sandbox you configure yourself | The OS sandbox is generated from the same policy (Claude Code) |
| Several tools | Each one has its own config format | The same rules and skills installed into Claude Code, OpenCode and Codex |
| Ticket work | You drive each step yourself | `flow-ticket` plans, one `sub-builder` writes in its own git worktree, review, tests and checks run read-only in parallel |
| Token cost | You find out on the bill | `coach` picks model and effort before you start; a hook warns when the context passes 100k; `usage_report.py` audits your own sessions locally |
| Repeated processes | Ad-hoc prompts | Skills: `ticket-flow`, `validate`, `setup-commit`, `session-handoff`, `repo-guardrails`, `grillme`, `coach`, `pr-review-ticket`, `ai-audit`, `visual-guides`, `convert-to-markdown` |
| New machine | Manual setup | `bootstrap.py` + `install.sh`: backup first, policy checked before writing, tests in CI |

## Install details
Requirements: macOS with Homebrew and python3 (`xcode-select --install`), or Linux with python3 and your own package manager.

```bash
git clone https://github.com/sebabottero/ai-setup.git ~/Dev/ai-setup   # clone into the final path: the links point to it
cd ~/Dev/ai-setup
./bootstrap.py --dry-run     # shows what it would install, changes nothing
./bootstrap.py               # tools from core/bootstrap.json, then ./install.sh
```
- `./install.sh` runs the tests, then links skills and writes instructions, agents and permissions into every tool it finds.
  Anything it replaces is copied first to `~/.ai-setup-backups/<date>/`. Run it as often as you like: with no changes it touches nothing.
- `./bootstrap.py --check` compares this Mac with the manifests. It never stores secrets: it prints the logins you must do by hand.
- Tested with Claude Code 2.1.312 and OpenCode 2.1.2. Codex gets instructions and skills only: the installer's output is tested in CI, but it was never run inside Codex itself.

## Layers
A layer is any top-level folder with `policy.json`, `AGENTS.md`, `skills/`, `agents/` or `notes/`; no list in the code.
Reserved names: `adapters`, `docs`, `tests`, `build`. Layers only **add**: a layer never removes a rule another one gave.
`install.sh` composes the chosen layers into `build/AGENTS.md` and `build/policy.json`.

| Layer | What it is |
|---|---|
| `core/` | Generic: limits, way of working, agents, skills, permission policy. Always installed. |
| `<yours>/` | Optional: language, tone, work tools, notes for one repo (`notes/*.md` are linked to `$DEV/ai-notes/`; `$DEV` is the `dev_root` a layer sets in its `policy.json`, `~` by default). |

### Preferences
One preference, set by a layer in its `policy.json` (first layer wins; the default applies when none sets it): `lang` (language of guides, default `en`). `build/policy.json` always carries it, and the installer prints `preferences: lang=<v>`. `python3 -I core/guard/render_gate.py --prefs` prints it (`visual-guides` reads it). A layer that still sets `gate_view` is ignored: gates are one chat message and there are no HTML gate pages.

### Human docs in HTML
A repo opts in with one line in its `AGENTS.md` or `CONTRIBUTING.md`: `Human docs: html` (any case, may be a list item). When the ticket-flow docs stage finds it (the grep is in the `visual-guides` skill), the human docs the ticket adds or changes are written as one self-contained `.html` from the `repo-doc` template, always in English. Only the language and the format change; every other rule of the repo's docs still applies. Without the line, the docs stage is unchanged.

### Keep your layers in another repo
```bash
./install.sh --layers-dir ~/Dev/ai-setup-private --with personal,work
```
- `--layers-dir DIR` (repeatable) adds a folder that holds layers. It is remembered in `~/.ai-setup-profile`.
- `core` always comes from this repo: a layer folder cannot shadow it. If two folders have the same layer name, this repo wins.
- `--only core` · `--with <layer>` · `--uninstall <layer>` (with backup). With no flag the last profile is repeated.
  A new layer is never installed unasked. Choosing fewer layers **removes nothing**.
- `./bootstrap.py --layers-dir DIR` does the same on a clean Mac, using each layer's `bootstrap.json`.
- A step marked `"on_install": true` is also checked by every `./install.sh` (selected layers only, not on `--uninstall`): if its `check` fails or takes too long, the installer prints the step name and its `run` as the fix, and never executes it. The exit code does not change. A marked `check` must write nothing. `--dry-run` executes no check: it prints `would check: <name>`.
- `./add-skill.sh --layer <name>` writes into that layer's real folder, wherever it lives.
- In a layer's `AGENTS.md` and agents, write `{{LAYER}}` for the layer's own folder (`{{AI_SETUP}}` is this repo).
- `{{LAYER}}`, `{{AI_SETUP}}` and `{{DEV}}` are rendered in `AGENTS.md` and agents (`{{LAYERS}}` only in an agent's `edit:` line),
  not in skills: skills are links to their source. In a skill, write `<dev root>` and `<ai-setup>`; `core/AGENTS.md` defines
  both with the real paths.
- A layer's `policy.json` can loosen permissions (`allow_*`), so editing it asks for OK, wherever the layer lives.
  `meta-setup` may edit the layer folders.
- Before writing anything, `install.sh` checks the composed policy (nothing both allowed and asked, every allowed command
  really runs without asking) and stops with the offending rule. Your layers are not covered by this repo's tests, so this is their check.

## How it works
- **`core/`** works for any model and tool. **`adapters/<tool>/`** is what makes each tool work at its best (hooks, plugins,
  sandbox, models). An adapter adds to core and never shadows it: a skill or agent with a core name stops the install.
- **Permissions** (`policy.json`): `ask_commands` / `ask_mcp_tools` prompt for writes (push, merge, deleting).
  `git commit` is a `log_commands` entry: it runs without asking and is listed in the action log. `allow_commands` let read-only
  commands run. `deny_files` / `deny_home_dirs` forbid secrets. Ask and deny always win over allow.
- **`core/guard/guard.py`** decides allow / ask / deny for each command, for every tool. The gaps it cannot see (base64, commands
  built inside a script) are listed in `tests/test_guard.py` (`KnownGaps`). Claude also gets an OS-level sandbox from `policy.json`.
  A command that asks to leave the sandbox is off by default (`sandbox.allow_unsandboxed_commands`). When on, an exit runs
  without asking and goes to the action log, unless it earns an ask anyway, writes outside the current folder / `dev_root` /
  tmp / `allow_write` (`🔴 outside-sandbox-write`), or matches `unsandboxed_ask_commands` (the setup's own installer).

## What it installs in each tool
| | Claude Code | OpenCode | Codex |
|---|---|---|---|
| Instructions (`AGENTS.md`) | `~/.claude/CLAUDE.md` → link | `instructions` in `opencode.json` | `~/.codex/AGENTS.md` → link |
| Skills | `~/.claude/skills/*` → links | `skills` in `opencode.json` | `~/.codex/skills/*` → links |
| Agents (6) | `~/.claude/agents/*.md` (generated) | `~/.config/opencode/agents/*.md` (generated) | — |
| Permissions | `permissions` + hook in `settings.json` | `permissions` in `opencode.json` + plugin | — |

It **merges, not replaces**: in `settings.json` and `opencode.json` it only adds its own entries, and removes rules it generated
earlier that no layer produces any more. Rules you added by hand stay.

| Capability | Claude Code | OpenCode v2 | Codex |
|---|---|---|---|
| Ask for OK / forbid (guard) | PreToolUse hook → `core/guard` | `permission.evaluate` plugin → `core/guard` (beta API: after updating, check that `git push` asks) | ❌ |
| OS-level wall | native `sandbox`: secrets, network, writes | ❌ by default (rules + guard); opt-in `install.py --opencode-sandbox` writes srt settings + launcher | ❌ |
| Protect its own rules | `Edit` asks for OK + sandbox `denyWrite` | `edit` asks for OK + guard | ❌ |
| Models | `tier` → opus / sonnet / haiku + `effort`; subagents without a tier (`general-purpose`) run on Sonnet | `tiers.json` → any provider | — |

## Structure
| Path | What it is |
|---|---|
| `core/AGENTS.md` | Generic instructions: limits, way of working, tools |
| `core/agents/` | `flow-ticket`, `sub-review`, `sub-builder`, `sub-tester`, `leaf-verify`, `meta-setup` |
| `core/skills/` | `ticket-flow`, `pr-review-ticket`, `session-handoff`, `repo-guardrails`, `validate`, `setup-commit`, `grillme`, `coach`, `visual-guides`, `ai-audit`, `convert-to-markdown`. `ticket-flow` and `sub-builder` also name `tdd` and `systematic-debugging`, which are not bundled (see [Recommended skills](RECOMMENDED-SKILLS.md)) |
| `core/policy.json` | Permissions, single source |
| `core/guard/` | Shared allow / ask / deny logic and the layer loader |
| `adapters/` | Per-tool hooks, plugins and settings. Claude: guard hook, a context-size notice hook (info only, above 100k tokens), a `ask_outcome` hook (how a guard ask ended, in `actions.log`), a `marker_edit` hook (Edit / Write of the autopilot marker or the pending-ask folder), a generic `action_trace` hook (logs the commands that a layer's `policy.json` `trace` rule matches, `[{match: [globs], log: "{{DEV}}/logs/x.log", high_risk: {label: [globs]}}]`, globs run over the program and its non-flag words, so list the subcommands that change something, with the same line format, HIGH-RISK mark and dry-run mark; no rules, no-op; never blocks); the `autonomous_mode` and `autonomous_summary` hooks (see [Autonomous mode](#autonomous-mode)); `tune-setup` and a re-tune reminder and `usage_report.py` (local usage summary, guard log counts and the ask baseline: asks per day and per week from `guard.log`, approval rate from `actions.log` outcomes linked to the `asked` line by session + command and dated by the ask, `unknown` and unresolved asks reported apart; the `Guard:` line now follows the `days` window ("Guard (last N days)" / "Guard (all time)") and no longer says the answer is not recorded; the report notes when `actions.log` rotated to `.1` (not read); sends nothing) |
| `tests/` | Guard, layers, bootstrap and a full install into a temporary home. Layers used in tests are in `tests/fixtures/layers` |
| `docs/` | `cheatsheet.html` (one-page summary, English and Spanish), `REFERENCE.md` (this file), `DESIGN.md`, `RECOMMENDED-SKILLS.md` and `ANALISIS.md` (what is met and what is missing) |
| `build/` | Generated by the installer. Do not edit |

## Agents
| Agent | Role | Writes |
|---|---|---|
| `flow-ticket` | Orchestrates a whole ticket with the `ticket-flow` skill. Main session | only plans in `$DEV/handoffs` |
| `sub-review` | Skeptical review against requirements | only its review report |
| `sub-builder` | The one writer: implements the approved plan and the docs in the worktree | the allowlist only |
| `sub-tester` | Tests: a failing regression test (bug) or feature cases | tests only |
| `leaf-verify` | Runs format, build and tests, and gives a receipt | ❌ |
| `meta-setup` | Maintains this folder: new skills, rules, reinstall | this repo and your layer folders |

The code is written by **one** `sub-builder` per ticket, in its own worktree, while `flow-ticket` plans and decides. The others read, review or validate.
In OpenCode the config enforces the "Writes" limit; in Claude Code the prompt does (Claude cannot limit paths per subagent).
Launch it with `claude --agent flow-ticket` or pick `flow-ticket` in OpenCode. It only stops at two gates: approve the plan, and hand over.

## Installing a skill from GitHub
```bash
./add-skill.sh https://github.com/owner/repo            # repo with one skill
./add-skill.sh https://github.com/owner/repo skills/foo # repo with several: name the folder
./add-skill.sh --update foo                             # update from its origin (overwrites local patches)
./add-skill.sh --list                                   # where each skill comes from
```
It copies the skill into `<layer>/skills/` (default `core`), records the URL and commit in that layer's `sources.json` and installs
it in every tool. It does not run anything it downloads: read the `SKILL.md` and any script before relying on it.
If a skill lands straight in `~/.claude/skills`, `./install.sh` warns you and `./install.sh --adopt` brings it into a layer.

Third-party skills are not bundled, to keep their licenses and updates with their authors. Two that pair well with `ticket-flow` (see [RECOMMENDED-SKILLS.md](RECOMMENDED-SKILLS.md)):
```bash
./add-skill.sh https://github.com/obra/superpowers skills/systematic-debugging
./add-skill.sh https://github.com/mattpocock/skills skills/engineering/tdd
```

## Backup
Your layers are in your own repo: commit and push there. `./backup.sh [--without <folder>] [target]` makes a verified zip of this
folder in `~/Downloads`; layers kept in another folder are not in it.

For the personal files that are in no repo: `./backup.sh --full DEST [--dry-run]` writes `DEST/ai-personal-YYYYMMDD.tar.age`
(needs `age`, asks for a passphrase) plus a plain `RESTORE.md`. Only an allowlist is read (`$DEV/handoffs`, `$DEV/ai-notes`, Claude `memory/` and `history.jsonl`, dotfiles, a generated Brewfile;
a layer adds its own folders with `backup: {include, exclude, by_hand}` in its `policy.json`, paths relative to `$HOME`, `{{DEV}}` allowed). Secrets, `~/.claude.json`,
`gh` login and transcripts are only listed as "copy by hand". `--dry-run` shows both lists and warns about dirty repos or unpushed branches.
`./backup.sh --restore FILE.age [--home DIR] [--force]` never overwrites unless `--force` (keeps a `.bak`).

## Extending it
Put your own rules in a layer (a folder with the files below); `core/` stays untouched and a layer only **adds**. Then run `./install.sh --with <layer>` and open a new session (the guard reads `build/policy.json` at start).

### Add a permission rule
`<layer>/policy.json`; every key is optional:
```json
{ "ask_commands": ["gh api *", "terraform apply*"], "allow_commands": ["terraform plan*"] }
```
| Key | What it does |
|---|---|
| `ask_commands` | Shell commands that need your OK. Globs: `*` matches anything. |
| `allow_commands` | Shell commands that run without asking (keep them read-only). |
| `log_commands` | Shell commands that run without asking but are listed in the action log (local commits, installs, and a `gh pr create` / `gh pr comment` that `push_allow` let through: listed as LOW). |
| `unsandboxed_ask_commands` | Shell commands that ask only when the call leaves the sandbox (the setup's installer). |
| `deny_files` / `deny_home_dirs` | Secrets that are never read (file name globs, home folders). |
| `protected_paths` | Files the agent cannot edit without asking (use `{{AI_SETUP}}` for this repo). |
| `read_only_commands` | Commands that only read (`cat`, `grep`, `echo`, `git diff`, `sed -n 5,9p`...). A line made only of these never asks about `protected_paths`, even if its text holds `rm` or `cp`. Anything with `>`, `&`, `$(`, a backtick, `<<`, a leading `VAR=x`, `--output` or `--pre`, or any unlisted command, goes to the word scan, which stays quiet only for a line it fully understands (see "A line that only names a protected path"). |
| `push_allow` | `{"remotes": [...], "branches": [...]}` (a layer key, off by default): `git push [-u] [-q|--quiet] <remote> <branch>` with both named runs without asking. The branch must be spelled out (`ai/x`, `ai/x:ai/x`, `HEAD:ai/x`); bare `git push`, `HEAD`, `--force`, `+ref`, tags, `--delete`, `--all`, `--mirror`, a refspec list and `git -c` / `git config` / `git remote` / `xargs` / a `.git` path in the same line, a `VAR=` word (`functions[git]=...`), `export`, `alias` or a wrapper before a command, and a function defined in the line still ask. For Claude the installer also adds `Bash(git push <remote> <branch>)` and the `-u` / `--set-upstream` forms to `permissions.allow`, only for a literal branch or a `prefix/*` glob of safe characters (and checks the guard allows each one); the rule alone is wider than the guard (it also matches extra arguments such as `--force`): the hook is what asks, so if the hook is broken or absent the rule widens what runs. The hook still asks on a tainted line, and uninstall takes the rules out. OpenCode has no such rule and keeps asking on `git push`. `branches` (and `remotes` for `gh pr`) also decide two more commands, only in the folder the command runs in (a `cd` is followed; an unknown folder asks): `git rebase <ref>`, `--continue`, `--abort` and `--onto <ref> <ref>` run while a `branches` branch is checked out (in the middle of a rebase the branch being rebased is read from `.git/rebase-merge/head-name`; `main`, `master` and the default branch never count), and `gh pr create` (from such a branch) and `gh pr comment <N>` (on a PR whose head branch is one of `branches` in the repo `origin` points at, asked with `gh pr view`) run when `origin` is in `remotes`. Both still ask with `-C` / `-c` / `--git-dir`, any `VAR=` word before a command (EDITOR, HOME, PATH, `GIT_*`, `GH_*`, tokens...) or `export` in the line other than one unquoted `GIT_EDITOR=true` before `git rebase`, any wrapper (`env`, `command`, `exec`, `time`, `sudo`...), `gh pr create` with `-R` / `-H` / `-w` alone or in a cluster (`-fR x`), a `git remote` / `git config` / `.git` path in the line, another command in the line that can change the branch (`switch`, `checkout`, `branch`, `reset`, `worktree`...), any option or argument shape not listed (`-i`, `--exec`, `--skip`, two refs, `-R` / `-H` / `--web`, `--edit-last`, `--delete-last`, a PR url instead of `N`). A function defined in the line (the word `function`, or an empty `()`, also with a quoted, escaped, backslash-newline split or `${n}` name) makes `git push`, `git rebase` and `gh pr create|comment` ask: the call may run the function, not the program. The one body shape that is cut: `gh pr create|comment ... --body|-b|--title|-t "$(cat <<'EOF'` + lines + a line `EOF` + a line `)"` (one simple command before the substitution, with no `;` `&` `|` `<` `>` outside quotes; quoted delimiter, `cat` alone, no other heredoc, no `( ) " ' \` backtick or `$` in the body, no control character but a tab, nothing odd before it); nothing but spaces, tabs and newlines may follow the `)"` (a pipe, `;`, `&`, a redirection or a second command there leaves the line uncut, so it asks as before). The body is then text and the rest of the line (the prefix with the body replaced by `x`) is judged as before. A body with a parenthesis is never cut (macOS bash 3.2 ends `$(` at the first `)`), and `git commit -m "$(cat <<'EOF' ...)"` is not cut. `gh pr merge` keeps the merge gate. |
| `ask_mcp_tools` | MCP tools (`server.tool`, globs) that ask first. |
| `work_dirs` | Extra folders the agent may work in. |
| `sandbox` | `allowed_domains`, `allow_write`, `unsandboxed_commands`, `allow_unsandboxed_commands` (Claude). With `install.py --opencode-sandbox`, OpenCode's srt settings reuse `allowed_domains`, `allow_write`, `work_dirs`, `deny_home_dirs`, `deny_files` and `protected_paths`, plus `adapters/opencode/sandbox/extra.json` (OpenCode state dirs, provider hosts); the launcher adds `$PWD` as writable. TO VERIFY: the srt schema was written offline. |

`ask` and `deny` always win over `allow`. `install.sh` checks the composed policy and stops with the offending rule. Editing a `policy.json` asks for your OK because it can loosen permissions.
A rule for **everyone** (not just you) goes in `core/policy.json` with a test in `tests/test_guard.py`; see [CONTRIBUTING.md](../CONTRIBUTING.md).

### Add an agent
`<layer>/agents/<name>.md`: a frontmatter, then the prompt.
```markdown
---
name: security-auditor
description: Read-only security review of a diff. Use before a merge.
edit: none
bash: read-only
claude_tools: Read, Grep, Glob, Bash
tier: balanced
effort: medium
color: red
---
You review code for security problems and never edit files. ...
```
| Field | Values |
|---|---|
| `name`, `description` | Required. The description is what decides when the agent is picked. |
| `mode` | `subagent` (default), `primary` or `all`. |
| `tier` | `strong`, `balanced` or `fast`: which model it runs on (see below). |
| `effort` | `low`, `medium`, `high`, `xhigh`. Claude applies it; OpenCode ignores it for now. |
| `edit` | `none` (default), `all`, or a comma list of path globs it may write. |
| `bash` | `read-only`, `checks` (builds and tests, no git changes) or `all`. |
| `claude_tools` | Comma list of Claude tools, or `*`. |
| `color` | `yellow green blue purple red orange cyan gray`. |

In OpenCode the config enforces `edit` and `bash`; in Claude Code the prompt does. A layer agent cannot reuse a `core` name: the install stops.

### Change the models
`tier` is mapped per tool. Claude: `strong` = opus, `balanced` = sonnet, `fast` = haiku (`CLAUDE_MODELS` in `install.py`). OpenCode: fill `adapters/opencode/tiers.json` with `provider/model` per tier (empty = the session's model), or use `overrides` to move one agent to another tier.

## Changing something
1. Edit `core/…` or `adapters/<tool>/…`  2. `./install.sh`  3. Commit.
Options: `./install.sh --tools claude,opencode` · `--dry-run` · `--home <dir>` (install into another folder, to test).

## How the guard decides
```
 agent runs a command
        │
        ▼
   guard.py (reads policy.json, composed into build/policy.json)
        ├─► allow ─► runs, no prompt          git status, ls, grep
        ├─► ask   ─► you approve, then runs   git push, git reset --hard, git clean
        └─► deny  ─► blocked                  .env.local, SSH and cloud credentials
        │
        ▼
   OS sandbox (Claude; OpenCode opt-in via srt): the wall if the guard misses something
```
The rules are plain JSON in [`core/policy.json`](../core/policy.json) (shortened here):
```json
{
  "ask_commands":   ["git push *", "git reset --hard*", "git clean *"],
  "allow_commands": ["git status", "git diff *", "ls *"],
  "deny_files":     [".env.local", "*.env.local"],
  "deny_home_dirs": ["~/.ssh", "~/.aws"]
}
```
A layer never removes a `core/` rule; a few keys (`push_allow`, `rm_zones`, `allow_*`) add exceptions, and editing a `policy.json` asks for your OK.


## Merge gate
Nothing reaches the default branch without a review by someone who did not write the code. The guard checks it when merging.

| Command | What the guard does |
|---|---|
| `git merge <branch>`, `git pull <remote\|.> <branch>` while on the default branch, `gh pr merge` of a PR into it | **Denies** if `$DEV/reviews/<repo>/<branch>.md` does not exist, or reviewed another commit (`report is stale`). With a fresh report it asks as before, shows the verdict (a `FAIL` does not deny) and the action log names the report. |
| `git merge main` on a feature branch, `--abort · --continue`, `git merge origin/main` | No gate: asks as before. |
| `git pull`, `git pull origin main` on main, and pulls on a feature branch | No gate: allowed as before. |

**How to fix it:** ask `sub-review` (or `/code-review`) to review the branch; it writes the report with the commit and tree it saw. Every round is kept: the newest stays at `<branch>.md` and earlier ones as `<branch>.r<N>.md`; `review_report.py log` appends a line to `$DEV/logs/reviews.log` (severities and triage). Findings are a fixed table: severity (`blocking | major | minor | nit`) · triage (`fix_now | defer | reject`) · reason; `review_report.py rounds --stage 3|4` counts the rounds and the open blocking/major findings. A report counts when its commit is the branch head or its tree is that head's tree (reviewed before committing). **Escape hatch:** `AI_SETUP_NO_REVIEW=1 git merge x` turns the deny into an ask (🔴 high risk, "WITHOUT a review report") and is logged. Writing into `$DEV/reviews/` from Bash also asks (🔴). **Known gaps:** `!` commands you type yourself, forging the report with the Write tool, and other options with values after a wrapper (`sudo -h host git merge`; `-u -g -U -C` are understood), `GIT_DIR` set via `export`/`env`, writes into `reviews/` it misses (`mv` of a report out, `cp -r` without a trailing slash, `dd of=`, relative paths), and other ways to land on main (`/usr/bin/git merge`, `git fetch . x:main`, `git branch -f main x`, `cherry-pick`, `git push origin x:main`), and the local remote-tracking ref may be older than what `git pull origin x` fetches (the guard judges the one it sees). A bare `git pull` on the default branch when `branch.<default>.merge` points to another branch merges it without the gate (needs a prior config change). The Write of `sub-review` is limited to `$DEV/reviews/` by instruction only (Claude agents cannot be path-restricted), and a relative write into `reviews/` after a `cd` is not seen.

## Autonomous mode
Claude Code only, opt-in per session. Type `autopilot:` as the **first word** of your own message (`autopilot: off` turns it off; exact and case-sensitive). The slash form `/autonomo` is not a command in Claude Code, so it does not work. A `UserPromptSubmit` hook (`autonomous_mode.py`) writes `~/.ai-setup/sessions/<session_id>/autonomous` (`AI_SETUP_SESSIONS_DIR` overrides the folder; a marker older than 24 h counts as off). A hand-back from a subagent (`<agent-message ...>`), a pasted log or a quoted command does not start with `autopilot:`, so it never enables the mode. Subagent calls carry the parent `session_id`, so they run under the same marker.

While the marker exists `guard.decide` turns every `ask` into `allow` and writes the `actions.log` line with outcome `auto` and its risk (only with `log=True`). Still `deny`:
- secrets (`deny_files`, `deny_home_dirs`) and `<dev_root>/keys`; a glob that could expand to a secret;
- `git push --force` / `-f` / `--force-with-lease` / `+ref` / `:ref` / `--mirror` / `--prune` / `--all`, a push to `main` / `master` (also `HEAD:main`, or a bare push while on one), `git branch -d/-D/--delete`, `git push --delete`, `git tag -d`, `git update-ref -d`, `gh repo delete`, `gh api ... DELETE`, `gh secret *`, `gh auth *`;
- `gh pr merge` unless the merge gate found a fresh review report with verdict PASS **and** `gh pr checks <pr>` passes (not green, or `gh` cannot run: deny). Without the marker the gate is unchanged.

The deny set is built into `core/guard/guard.py`; a layer's `autonomous.deny_commands` / `autonomous.deny_dev_dirs` only add to it. Also denied: `gh api` with a method other than GET on `.../merge`, `.../secrets` or `.../refs` (and `-f` / `-F` fields count as POST), `gh api graphql` merge / ref mutations, `git -c alias.*`, `git -c remote.*.push` and `git config remote.*.push` (they hide which refs a push moves), a refspec the guard cannot read (`${B}`, `?`, `[`), and a path in `<dev_root>/keys` however it is spelled (`$HOME`, `~`, globs such as `~/Dev/ke*/x`). For an ask the guard raises because it cannot read what runs (`pipe-to-shell`, `inline-code`, `git-alias`), the deny list also runs over the raw text (`echo git push --force | sh` denies); with no hit the ask still becomes `auto`. Every `protected_paths` ask (guard, hooks, policy, `build/`, installer, plugins, OpenCode config) stays an `ask` in this mode: an agent must not edit its own wall. The merge CI check (`gh pr checks`) has a 6 s limit so it ends inside the hook's 10 s timeout; a timeout, a failure or a repo with no checks is a deny. The 6 s is ONE budget for every `gh pr view` and `gh pr checks` call of one decision (each call gets what is left; a PR is looked up and checked once, even when the line names it twice or inside `bash -c`); when it is spent the merge is denied. Without the marker the gate keeps its own limits.

**The marker is protected.** With or without it, the guard denies a non-read-only Bash command with a word that is a path inside `~/.ai-setup` or the sessions folder (any verb: `tar -C`, `rm -rf`, `mv`, `find -delete`, `git clone`, `curl -o`; `$HOME`, `~` and globs such as `~/.ai-s*` are expanded), a write from inside those folders, a command that mentions the sessions folder in code, a command that runs an interpreter on `autonomous_mode` (the hook script), Edit / Write / NotebookEdit on the sessions folder (`marker_edit.py`), and an MCP call whose input names it (unless the tool name starts with `read`, `get`, `list`, `search` or `view`). Under the marker any non-data mention of `.ai-setup` in code also denies. Plain text is not a write: a commit message, a heredoc fed to `cat` / `git` / `tee`, `echo` arguments or `git` / `gh` arguments in quotes that only mention the folder behave as without this feature. Code is judged like a command, with and without the marker: a heredoc fed to a shell or an interpreter (`python3 <<`, `node -`, `bash <<`, `cat <<EOF | sh`), `$(...)`, backticks and `<(...)` (also inside double-quoted arguments of `echo`, `git`, `gh`, and in unquoted heredocs; single quotes keep them as text), and `git rebase -x` / `--exec`; under the marker the deny list reads them too. Reading stays allowed: `sort`, `uniq`, `awk`, `cut`, `du`, `file`, `stat`, `find` (without `-delete` / `-exec`), `cp` from `~/.ai-setup`, and lint tools on the hook file (`py_compile`, `pyflakes`, `black --check`, `ruff`, `mypy`, `bash -n`, `node --check`) behave as without this feature when they only read. A redirection or a destination inside `~/.ai-setup` makes them a write, and that denies.

Known gaps of this text check: a wrapper with an argument before an interpreter heredoc (`timeout 5 python3 <<`) is not seen as code; a glued or clustered `git rebase -x` is not read; a read with a redirect into `~/.ai-setup` now denies without the marker, and so does an interpreter heredoc that only reads `~/.ai-setup` (both allowed before this feature); glob or pipe spellings of the hook name, unsandboxed script files, paths built at run time, `submodule foreach` and `filter-branch` arguments are not seen. This is a text check, not a wall: a path built at run time or a script file (`python3 /tmp/forge.py` run unsandboxed) gets through it (`KnownGaps` in `tests/test_autonomous.py`); for a sandboxed call the OS sandbox, which does not let Bash write to `~/.ai-setup`, is the wall, and an unsandboxed call has no wall. The marker silently counts as off after 24 h, and `autopilot:` followed by any word other than `off` turns the mode on.

**Decisions and the summary.** While the mode is on, each prompt re-tells the agent to append every decision the user would have been asked about as `what · why · how to undo` to `<dev_root>/logs/decisions/<session_id>.md` (`AI_SETUP_DECISIONS_DIR` overrides the folder). A `Stop` hook (`autonomous_summary.py`) prints the Spanish "Sin vos" block as a `systemMessage`: at most two tables of 5 rows (the last 5 decisions; the `auto` actions grouped by risk and kind, HIGH first, e.g. `🔴 4 merges (#10–#13)`, a last `+N más` row) and the paths of the full files. It prints again only when something new happened; `autopilot: off` prints the final block. Whether a Stop `systemMessage` shows in the chat is not confirmed: `output()` in `autonomous_summary.py` is the one place to switch to `{"decision": "block", "reason": ...}` (it costs the agent one more turn).

## OpenCode OS sandbox (opt-in)
OpenCode has no OS wall of its own, so by default it gets rules plus the guard only. To add one, install [`srt`](https://github.com/anthropic-experimental/sandbox-runtime) yourself (`npm install -g @anthropic-ai/sandbox-runtime`; ai-setup never installs it) and run:
```bash
./install.sh --opencode-sandbox   # writes ~/.ai-setup/opencode-sandbox.json and ~/.ai-setup/bin/opencode-sandboxed
~/.ai-setup/bin/opencode-sandboxed   # opencode inside srt, built from the same policy.json (srt settings unverified)
```
The settings reuse `policy.json` (allowed domains, `allow_write`, `work_dirs`, secrets, protected paths) and add what OpenCode needs because srt wraps the whole process: its state dirs (writable) and model-provider hosts, listed in `adapters/opencode/sandbox/extra.json` (edit it for the providers you use, then re-run the installer). The launcher adds the folder you start it from to the writable paths at launch. It is not identical to Claude's sandbox. Without the flag nothing is written and the install is unchanged. The srt settings format was written offline and is marked `TO VERIFY` in the launcher: check it against `srt --help` before trusting it.


## The eight layers
Eight layers of a harness, with an honest status. `done` means the evidence path exists on `main`; `partial` says what is missing.

| Layer | Status | Evidence | What is missing |
|---|---|---|---|
| Instructions | done | [`core/AGENTS.md`](../core/AGENTS.md) | One set of rules and skills, installed into Claude Code, OpenCode and Codex (Codex: instructions and skills only). A test caps its length: 1,250 words. |
| Permissions / guard | done | [`core/guard/guard.py`](../core/guard/guard.py) | `allow` / `ask` / `deny` from one `policy.json`; OS sandbox on Claude. OpenCode sandbox is opt-in and its srt settings are unverified. Protected paths: they ask in the live checkout only; a worktree copy is edited without a question ([DESIGN](DESIGN.md), entry 6). |
| Workflow / agents | done | [`core/skills/ticket-flow/SKILL.md`](../core/skills/ticket-flow/SKILL.md) | Ticket to merge, one writer per ticket, two human gates. |
| Review | done | [`core/agents/sub-review.md`](../core/agents/sub-review.md) | Independent reviewer, findings table, round cap, history in `reviews.log`. |
| Verification | partial | [`core/agents/sub-review.md`](../core/agents/sub-review.md) | One test per criterion and CI; the reviewer lists every criterion without a test as "not covered". Partial: an agent does it, not an automatic check. |
| Observability | partial | [`core/scripts/metrics.py`](../core/scripts/metrics.py) | Sessions, guard ask rates, outcome of asks, tokens/turns/time per ticket (`usage_report.py --ticket`, from a `run.json`) and a weekly view (`metrics.py --week`) that also lists, by command head, the commands that ran outside the sandbox without asking. Partial: `ticket-flow` no longer writes `run.json`, so per-ticket numbers exist only if you run `run_json.py`; cost per ticket ignores subagent transcripts, so it is understated, and there is no real approval-rate data yet. |
| Knowledge | done | [`core/skills/session-handoff/SKILL.md`](../core/skills/session-handoff/SKILL.md) | Handoffs, per-repo `AGENTS.md` via `repo-guardrails`, a repeated mistake becomes a rule (`meta-setup`, manual). |
| Recovery | partial | [`backup.sh`](../backup.sh) | Backup of the setup and personal files, install backs up what it replaces. No rollback of an agent's edits to your repos. |

Also: `coach` picks model and effort before you start and a hook warns when the context passes 100k. See [The cycle](#the-cycle).

## The cycle
The guard is one piece. Around it, the whole loop of working with an AI agent, from ticket to merge:
```
 1 Decide ─► 2 Guardrails ─► 3 Build ─► 4 Independent ─► 5 Human ─► 6 Learn
                                          review          gate        │
   ▲                                                                  │
   └──────────────── a repeated mistake becomes a rule ◄──────────────┘
```
| # | Step | Covered by |
|---|---|---|
| 1 | **Decide** | `grillme` interviews you and writes `criteria.md`: goal, out of scope, done criteria, and `## Slices` when it should be several small PRs; `ticket-flow` Gate 1 shows a single-PR or split verdict |
| 2 | **Guardrails** | `repo-guardrails`: `AGENTS.md` templates (rules marked `E:` or with an expiry date), risk tiers, CI |
| 3 | **Build** | `ticket-flow` orchestrates, `sub-builder` writes one test per criterion, `sub-tester` adds more on high risk only |
| 4 | **Independent review** | `sub-review` checks the diff against `criteria.md`; the merge gate requires its report; `ticket-flow` re-reviews the committed PR against `criteria.md` only when the commit changed since that review or the tier is high |
| 5 | **Human gate** | `ticket-flow` Gate 2 plus the guard's `ask` on push, PR and merge: you decide |
| 6 | **Learn** | `meta-setup` turns a repeated mistake into a rule; `ai-audit` is the periodic check |


## Measure it
A dated snapshot (2026-11-23) of real numbers from the author's machine. Each figure has the command that produced it; run it on your own logs.

**Rounds to PASS** (stage 3, diff review: rounds until `sub-review` first says PASS), from `~/Dev/logs/reviews.log`:
```console
$ awk -F'\t' '$5==3 && $6=="PASS" && !s[$3]++ {print $3, $4}' ~/Dev/logs/reviews.log
ai/harness-s1-review-history 2
ai/harness-s3-ask-baseline 2
ai/harness-s4-review-quality 1
ai/harness-s5-cost-weekly 2
ai/harness-s6-cross-reviewer 2
```
Clean: s3 2, s4 1, s5 2, s6 2 (4 branches, average 1.75). s1 is only a lower bound (logging started mid-review, its round 1 is missing). s2 and s7 have stage-4 rows only, so they are not comparable.

**Ask approval rate**: no real data yet. The outcome hook (approved / declined per ask) only just merged. Today `AI_SETUP_ACTIONS_LOG=~/Dev/logs/actions.log python3 -I adapters/claude/usage_report.py 30` prints:
```console
Approval rate: n/a (no decided asks); unknown 0, unresolved 1565 (rest of the line abbreviated)
```

**Asks and tokens** (`python3 -I adapters/claude/usage_report.py 30`, 2026-11-23; reads only your local files, sends nothing):
```console
Sessions: 338  |  over 150k: 44 (13%)  |  over 300k: 0  |  peak: 287k
Guard (last 30 days): 10101 allowed, 1528 asked, 46 denied. Rules that fire most: protected_paths 393, git push * 333, rm-outside-tmp 308
Ask rate per week (asks / guard decisions): 2026-W45 9% (208/2273), 2026-W46 11% (493/4423), 2026-W47 17% (660/3922), 2026-W48 16% (167/1057)
  guard.log only covers from 2026-11-03 on: earlier days and the first week are partial
```
Per ticket (needs a `run.json`, see Run record): `python3 -I adapters/claude/usage_report.py --ticket <slug>`; weekly file: `python3 core/scripts/metrics.py --week`.

`/coach` before a task (example): model and effort, plus your request rewritten as *goal · done when · out of scope · start from*.
Every ~30 days `tune-setup` (Claude only) re-tunes it from your own `/insights` data, and edits only after you approve.

`ai-audit` scores any repo, read-only, on how well it follows the cycle: `python3 -I core/skills/ai-audit/audit.py <repo>`.
Scores are 1-5 and heuristic; "Small changes" measures size per merged PR (per commit when there are no merge commits). In one pilot repo the same cycle took four practices from weak to strong:
```console
Practice                  before → after
3 Enforced rules             1   →  4
4 Real static checks         1   →  5
5 Shared knowledge           2   →  5
7 CI covers what matters     2   →  5
```
Review, criteria-linked tests and the human gate stay at 1 there: `ai-audit` measures them over history, not one change.
