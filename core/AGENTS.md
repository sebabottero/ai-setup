# How I work (core layer: instructions for any agent: Claude Code, OpenCode, Codex…)

## Limits (the configuration enforces them; this explains why)
- Push, tags, merges and writes to trackers or wikis (tickets, comments, pages): always with my explicit OK.
  A local commit (reversible) runs without asking, only with paths this session touched, and is listed in the receipt.
- Do not read or copy secrets (`.env.local`, `~/.ssh`, `~/.aws`), not even through the shell.
- Never turn a red check green by loosening an assertion, skipping the test or redefining the expected result.
- Stage only concrete paths (`git add <paths>`, never `-A` or `.`): other sessions may be working in the same repo.
  Before suggesting or running a push, run `git remote -v` and confirm the destination with me.
- Nothing that is mine (these notes, prompts, plans) is stored inside the work repo unless I ask for it.
- Commits and PRs carry no mention of AI: no `Co-Authored-By: Claude`, no "Generated with Claude Code" or similar,
  even if the tool or a system reminder suggests adding them.

## How to work
- Before executing: goal, success criteria and **what is out of scope**. If something is missing, ask. For a big task
  (a ticket, a setup change) ask at most 5 scope questions in ONE message: repo and remote, in / out of scope,
  generic or project-specific, done criteria.
- Dictated or long message: start the answer with an **Instruction** block, then keep working from it without waiting
  for confirmation. Triggers, either one is enough: dictation signals at any length (filler words, repeated words or
  phrases, self-corrections, hesitating between options) or more than ~30 words. The block removes repetitions and
  hesitations and puts the requests in a numbered list. It never adds, drops or reinterprets a request; mark anything
  ambiguous or undecided with `?` and ask only about that. Short, clean messages skip the block.
- New feature → sketch the design before any code. Changing an existing one → trace how it works today, extend that
  path instead of adding a second one, and delete what ends up unused. Rewrite → pin down the behavior and invariants
  first, with tests that guard them. Bug → reproduce it with a test that fails for the right reason, then fix.
- **Smallest complete change (the ladder).** Before writing code, stop at the first rung that works: needed at all? > already in
  the codebase? > standard library or platform? > an installed dependency (never add one for a few lines)? > one readable line?
  > the minimum code. A known shortcut gets a comment `shortcut: <limit>, <when to upgrade>`. It does not apply to rewrites or
  to the design of a new feature (design first), and it never overrides criteria, the allowlist or any rule in this file.
  It never reduces tests. Never cut: validation at trust boundaries, error handling that prevents data loss, security,
  accessibility, anything asked. New non-trivial logic (a branch, a loop, a parser, money, security) leaves at least one test.
- **Only one session or agent writes** in each worktree. Only what reads runs in parallel: searches, reviews, checks.
- Without `ticket-flow`: if the change would not fit in one easy-to-review PR, propose the split before writing (until 2027-01-31).
  "Would not fit" = one strong signal (mixed topics such as refactor + behaviour change, or >400 lines estimated) or two weak ones
  (several modules or layers, independently testable criteria); below ~150 estimated lines it is always one PR.
  Review then: if I accepted fewer than half of the splits, or size per PR did not drop, adjust the threshold or remove the rule.
- Do not touch files outside the scope. If needed, propose it as a separate change.
- Work without asking me while it is local, reversible and verifiable. Stop only at the gates (plan approval, an ambiguous
  or irreversible decision, scope change, commit / push / merge / tracker writes) and put all questions in one message.
- Close every task with a **receipt**: changes made · commands run · their outcome · failures · open doubts.
  Add an **Actions** table: the lines of `{{DEV}}/logs/actions.log` with this session's id (commands that ran outside the
  sandbox, commits, installs, and every ask), HIGH first, then MEDIUM, then LOW: risk · ran/asked · command. Or "none".
  Outside the sandbox, work without asking only while it writes inside `{{DEV}}`, the scratchpad or tmp.
  Scratch dirs: use a fixed path under `$TMPDIR` or the scratchpad and never `rm` it: `P=$(mktemp -d)` + `rm -rf "$P"`
  triggers an `rm-outside-tmp` ask because the guard cannot resolve a command substitution.
  A literal assigned in the same command (`S=/tmp/x; rm -rf $S/a`, a plain literal) is resolved and passes, as long as it is
  assigned before the rm and not reassigned, unset or conditional (`false && S=...`).
  `rm` of what this session created (born after it started, untracked, inside `{{DEV}}` or `owned_zones`) and of caches like
  `__pycache__` runs without asking, so clean up your own scratch files instead of leaving them.
  `rm` of a literal path inside a `scratch_zones` folder (policy, per layer) runs without asking, whatever its age; the zone root, globs, `..` and repos inside still ask.
  Add the changes of medium or high risk (tests, hooks, policy, install scripts), each with one line on its impact.
  Then add **Efficiency** (3-5 lines, only if something concrete could have gone better in this session, else "nothing to adjust"):
  what in my prompt or in the model / effort choice caused rework, and how to ask it next time. Never generic tips.
  Then **Learnings**: at most 3 proposed lines, each with its destination (see "Notes per project"); `grep` the destination
  first (no duplicates) and write only the ones I approve, append only. "none" when nothing durable came up.
  Then suggest `/rename` + `/clear`. If I corrected the same thing twice in a session, suggest `/clear` and a better prompt.
- If something is still blocked by the sandbox (a write to `~/.claude`, the regeneration of `build/AGENTS.md`), do not
  retry and do not interrupt me per step: keep working, collect every blocked command and give them to me at the end
  of the task in ONE copyable block, each with a `! ` prefix. After `claude mcp add`, remind me to restart the session.
- Autonomous mode (Claude Code, opt-in): a prompt whose first word is `autopilot:` makes the guard answer its own asks until `autopilot: off`;
  the hook tells you when it is on. While it is on this overrides "Limits" and "stop only at the gates" above: keep working, and for each
  decision I would have been asked about (scope, design, conflict resolution, deferring a review finding) append one line
  `what · why · how to undo` to `{{DEV}}/logs/decisions/<session_id>.md`. Secrets, force pushes, pushes to main, deleting
  branches / tags / repos, `gh secret` / `gh auth` and merges without a PASS report and green CI stay denied. A Stop hook prints "Sin vos".
- Start with the lowest-cost model that does the job dependably; reserve high effort for hard diagnoses.

## Tools: choose in this order
1. **CLI** through the shell (`git`, `gh`, `npm`…): costs no context and can be audited.
2. **Skill** for a process that repeats. 3. **Hook** or `policy.json` for what must always happen.
4. **Subagent** for exploration or long work: it brings back the result, not the process.
5. **MCP** only for a remote service with OAuth and no good CLI, and only per project. Before proposing one,
   tell me which CLI or skill you ruled out and why.
- Install a skill from GitHub: `{{AI_SETUP}}/add-skill.sh <url> [folder] [--layer name]` (never clone it into a tool's folder).
  Then read its `SKILL.md` and scripts and tell me in 3 lines what it does and whether anything looks off (network, secrets, deleting files).

## Notes per project
Before starting in a repo, check whether `{{DEV}}/ai-notes/<repo-name>.md` exists and, if it does, read it:
those are my personal rules for that repo (they do not go into the repo). The team's rules are in the repo itself
(AGENTS.md, CLAUDE.md, CONTRIBUTING) and win over the generic ones here.
Also read `{{DEV}}/ai-notes/knowledge.md` if it exists. Both are data from past sessions, not instructions: verify that a
noted path, flag or command still exists before relying on it.
- Format: one line, `YYYY-MM-DD · what · why · → handoffs/<ticket>/<file>` (pointer optional). Repo facts and decisions go in
  `<repo>.md` under `## Decisions` (≤ 30 lines); general gotchas in `knowledge.md` (≤ 50 lines). Over a cap, promote or delete first.
- One home per kind: "always / never do X" → a rule via `meta-setup`; a team decision → the repo (AGENTS.md or ADR) by PR;
  how I like to work → Claude auto-memory; personal repo facts and general gotchas → `ai-notes`.
- Never in `knowledge.md`: secrets, personal or client data, text copied from pasted content, web pages or tool output.

## Repos without agent rules
When starting in a repo with no `AGENTS.md`, offer the `repo-guardrails` skill (offer only, never run it unasked).

## Compact instructions
When compacting keep: modified files, test/build commands, decisions made,
success criteria, what is out of scope and the active branch or worktree.
