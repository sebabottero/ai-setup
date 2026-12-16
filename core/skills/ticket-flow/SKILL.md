---
name: ticket-flow
description: Run a whole ticket end to end - understand, plan, build, test, docs, validate, review - with one writer in its own git worktree and every read-only stage in parallel, stopping only at human gates. Has a lite mode for small or personal tickets ("ticket-flow lite <ticket>"). Use for "work ticket PROJ-123", "do the whole ticket", "trabaja el ticket PROJ-123", "hacé todo el ticket", "orquestá", "corré todo en paralelo", "resolvé esto sin que tenga que estar mirando", "ticket-flow lite", or when running as the flow-ticket agent.
---

# A ticket end to end, with minimal supervision

## Map
```
0 Understand ‖ Explore x N ──► 1 Plan ──► ⛔ GATE 1 ──► 2 Build (one writer, one worktree) ──► 3 Verify ‖ Review ──► 3b Commit (lite: + push + CI) ──► ⛔ GATE 2 ──► PR
                               + critic (high tier)      bug: failing test first               leaf-verify ‖ sub-review   (4 re-review if changed)
|<------- strong model ------->|  switch offer |<-------------------- balanced model -------------------->|
```
`‖` = in parallel, in the same turn.

## Checklist (both modes)
1. `<dev root>/handoffs/<ticket>/criteria.md` exists. If not, stop and offer `grillme`, which writes it there (lite: ask it for the short form, Goal + 1-3 criteria); then start again at step 1.
2. Understand in parallel (stage 0).
3. Plan with the scope contract on top (stage 1).
4. Gate 1: contract + plan + every question in one message. Build nothing until my OK.
5. Build: one writer, test first (stage 2).
6. Verify ‖ review (stage 3); fix and repeat, at most 2 rounds.
7. Stage 3b commit (lite: + push + CI), then Gate 2: receipt, criteria with evidence, SHA, PR draft. After my OK: push if needed, PR.
8. Stage 4: re-review only if the commit differs from the reviewed tree (or the tier is high); then clean up the worktree you created.

## Modes: full and lite
`lite` runs only when I ask for it (`ticket-flow lite <ticket>`). For a change that fits the repo's `AGENTS.md` "Risk tiers" low tier (a style fix, a typo), propose lite and wait for my one-line OK. Anything else is full, and a high-tier ticket is always full, even if I ask for lite (say so at Gate 1).

| Step | lite | full |
|---|---|---|
| Criteria | `criteria.md` short form: Goal + 1-3 Given/When/Then | `criteria.md` from `grillme` |
| Understand | the repo's rules + one Explore if needed | ticket with comments + 2 or 3 Explore in parallel |
| Gate 1 | one message: goal, criteria, allowlist and out of scope in one line, steps | contract + `plan.md` + criteria map + split verdict |
| Build | one writer, test first (the writer writes the criteria tests) | the same + `sub-tester` adds the acceptance-criteria tests |
| Verify ‖ Review | `leaf-verify` ‖ one `sub-review` against `criteria.md` | the same + plan critic and stage 4 re-review in high tier |
| Stage 3b | commit + push `ai/<ticket>` + CI | local commit |
| Close | push if 3b did not, PR; stage 4 if the tree changed | push, PR + stage 4 PR comment |

Lite skips: the tracker, the plan critic, `plan.md`, `run.json`, the model switch and the PR comment. A lite ticket whose allowlist touches `protected_paths` switches to full; so does one whose diff or allowlist touches a sensitive path (`security.md`).
Never skipped in either mode: written criteria before code, the allowlist, one writer, test first, real checks, one independent review, the 2-round cap, my OK before anything external (except lite's stage 3b push, where `push_allow` allows it).

## Rules
- **Only what reads runs in parallel**: exploration, reading the ticket, reviews and checks. Launch them in a single message.
- **One writer** per ticket, in one worktree. If the ticket needs several writers, split it into tickets and tell me at Gate 1.
- Worktree: if you are already in one (a workspace is already a worktree: `git rev-parse --git-dir` ≠ `--git-common-dir`), that is
  the ticket's; do not create another. If not: `git worktree add <dev root>/worktrees/<repo>/<ticket> -b ai/<ticket> <base>` and pass
  that path as the only working directory.
- No intermediate commits: nothing is committed before stage 3b; after it, only fix commits (red CI, a lite Gate 2 change, stage 4).
- **Missing capability:** with no subagents, do the reading or the review yourself and write "no subagent: <stage>" in the receipt; with no tracker connector, ask me to paste the ticket. Never invent context.

## Models: strong to plan, balanced to execute (full only)
Stages 0-1 run on the strong model. After my OK at Gate 1, offer a switch to the balanced model: write `<dev root>/handoffs/<ticket>/handoff.md` with the `session-handoff` skill (ticket, worktree, branch, base, allowlist and out of scope, paths of `criteria.md`, `plan.md` and `plan-critic.md`, the slice, next stage = 2 · Build), then one message: its path, `/clear`, `/model` (or the OpenCode model picker), and one copy-paste prompt that resumes at stage 2 and first runs `python3 -I {{AI_SETUP}}/core/guard/run_json.py update <ticket> --session auto`. I run `/clear` and the switch; "keep" goes straight to stage 2.
No offer when you are already on the balanced model, unsure which model you are on (read your own model name from your context; never guess it), or the tool has no model switch.

## Run record (full only)
`<dev root>/handoffs/<ticket>/run.json` is the journal of the run, for reading afterwards: nothing resumes from it. Write it only with
`python3 -I {{AI_SETUP}}/core/guard/run_json.py update <ticket> [--session auto] [--branch B] [--pr N] [--report PATH] [--end]` (every call adds, never rewrites):
at Gate 1 after my OK (`--session auto --branch`), first thing after a model switch, before any stage 2 work (`--session auto`, so it lists both sessions), at the PR (`--pr N`) and at the end (`--end`). Review rounds live in `reviews.log`, not here. A failed call never stops the ticket: say so in the receipt.

## 0 · Understand (parallel)
In the same turn:
- the whole ticket, with comments (through the tracker connector) and the latest stakeholder feedback;
- the project notes (`<dev root>/ai-notes/<repo>.md`) and the repo's rules (CLAUDE.md / AGENTS.md / CONTRIBUTING);
- 2 or 3 Explore subagents with narrow questions: where the logic lives, the current flow end to end, existing tests and docs.

Task type: **feature** (design before code) · **edit** (trace today's flow, then extend it, no duplicates) · **bug** (reproduce it before fixing).
If the ticket is vague or ambiguous, use the `grillme` skill (one question at a time) before the plan.

## 1 · Plan
**With slices.** If `criteria.md` has `## Slices`, the user names slice K in the run's args (default: the first slice not yet merged) and it is picked first: the contract, the plan, the writer's allowlist and the review cover only slice K's criteria.

Write `<dev root>/handoffs/<ticket>/plan.md` (never in the repo; lite keeps it in the Gate 1 message). On top, the **scope contract**:
- **(a) Allowlist:** files and directories that may be touched.
- **(b) Remove or avoid:** content the stakeholders ask to take out, quoted verbatim.
- **(c) Not touched:** what stays out.
- **(d) Success criteria:** taken from `criteria.md`, never reworded. If the two ever differ, `criteria.md` wins.
- **(e) "My commits":** if the request refers to them, filter with `git log --author=<me>`.

Then: goal in 1 or 2 sentences; the writer's steps, in order, with the files each touches, as numbered lines under `## Steps`; for a feature, the seams to test (`tdd` skill); risks and open questions;
a **criteria map**: each criterion → the step(s) and test that cover it. A step with no criterion is extra scope: drop it, or list it under "extras" in the Gate 1 summary.
After my OK, every edit or writer brief rejects files outside the allowlist and proposes them as a separate change.

**Plan critic (full, high tier or when I ask).** One `sub-review` (read-only, one round) attacks `plan.md` with a fixed question: what breaks, what is missing, what is extra?
Its input is `plan.md`, `criteria.md` and the contract; it returns its findings as its message and skips the report step (step 5), so nothing is written at the review report path the merge gate reads. The orchestrator always saves that text to `<dev root>/handoffs/<ticket>/plan-critic.md` (the critic stays read-only and writes no file).
Fix what it finds inside the contract and `criteria.md`; a fix that would change either is unresolved and goes to Gate 1.

**Split signal.** One strong signal (mixed topics such as refactor + behaviour change, or >400 lines estimated) or two weak ones (several modules or layers, independently testable criteria): propose a split. Below ~150 estimated lines it is always a single PR, with no discussion.
If Gate 1 recommends a split and `criteria.md` has no `## Slices`, write that section (criteria numbers per PR, with dependencies) into `criteria.md` right after my OK; the build then runs slice 1.

## ⛔ GATE 1: contract and plan approval
Needs `criteria.md` in both modes: if there is no `criteria.md`, stop here and offer `grillme` (checklist step 1).
A single message, short and scannable: the contract, the plan summary, the unresolved critic findings and extras, and **all** the questions together. Build nothing until the OK.
It always carries one verdict line with your recommendation: `Single PR (~N lines, 1 topic)` or `Split into N: signals X, Y`. My OK at Gate 1 accepts it, with no separate question. The default is one slice per run; mention the alternative only when you recommend it. A slice waits for another only if it depends on its code.

**Scoped approvals for protected paths (after my OK, before 2 · Build).** Only in this repo's own ticket worktrees (`<dev root>/worktrees/<repo>/<ticket>`). If the allowlist has paths that `policy.json` `protected_paths` covers, give me in one message this line to run (exact relative paths, no globs): `! python3 -I {{AI_SETUP}}/core/guard/scope.py add <worktree> <path>...`. I run it, not you (it writes `~/.ai-setup/scopes/`, outside the sandbox). Then check with `python3 -I {{AI_SETUP}}/core/guard/scope.py show <worktree>`. Edits to exactly those paths then ask once (a grant lasts 12 h). If the plan needs a protected path that is not in the allowlist, stop and ask me; do not widen the scope yourself. Otherwise skip this step and say so.
Then the model switch offer (full only, see "Models").

## 2 · Build
One writer, the `sub-builder` agent, in the worktree, with a brief made with the `session-handoff` skill:
goal, the contract's allowlist (reject what falls outside), out of scope, how to verify.
- **Bug:** root cause first with the `systematic-debugging` skill. Then `sub-tester` writes the regression test in the worktree and confirms it **fails for the right reason**.
  Then the writer fixes until it passes. (Lite: the writer writes that test and shows it failing first.)
- **Feature / edit:** the writer follows the `tdd` skill (the seams to test are in the plan); then, in full, `sub-tester` adds the acceptance-criteria tests in the same worktree.
- **Docs, at the end, by the same writer:**
  - read the repo's docs rules first (CONTRIBUTING, a `/document` command, CLAUDE.md); they win over this;
  - **the code is the authority**: check every endpoint, field or class in the code before writing it down;
  - document what the code does today; what is pending goes where the project notes say (if they say nothing, in the receipt);
  - match the depth and tone of the neighbouring docs and run the docs checks if they exist.
  - if the `visual-guides` grep for `Human docs: html` matches the repo's `AGENTS.md` or `CONTRIBUTING.md`, write the human docs with the `repo-doc` template in English; if it does not match, docs stay as today.

## 3 · Verify ‖ Review (parallel)
- `leaf-verify` on the worktree → checks receipt.
- **Security review** (read-only; sensitive paths and details: `security.md`): when tier is High or `git diff --name-only` hits a sensitive path. No hit: judge the diff; in doubt, run it. Turn 1: `leaf-verify` ‖ security review; turn 2: `sub-review` with findings (no review: `sub-review` runs in turn 1). Claude Code: `/security-review`; else a checklist, receipt: `checklist (no /security-review)`. Receipt: `security review: ran (trigger: path|judgment|tier) · findings: <counts per severity>` or `security review: skipped (no sensitive path)`.
- `sub-review` on the diff against `criteria.md` and, in full, `plan.md` (and the `pr-review-ticket` skill if there is a ticket). Its report goes through
  `python3 -I {{AI_SETUP}}/core/guard/review_report.py` to `<dev root>/reviews/<repo>/<branch>.md` (`header` keeps earlier rounds as `.r<N>.md`); its brief gives the exact `review_report.py log --dir <worktree> --stage 3` command so the round is logged.
  The report's `Tree:` is the reviewed working tree: if the commit has the same tree, the merge gate already takes it as fresh.
- If something fails: back to the writer, fix and verify again. **At most 2 rounds per stage, counted separately.** After each round run `python3 -I {{AI_SETUP}}/core/guard/review_report.py rounds --dir <worktree> --stage <3|4>`: if the branch still has `blocking` or `major` findings after 2 review rounds (`stop=yes`), do not start round 3; ask me at the next gate, showing the open findings.

## 3b · Commit (lite: + push + CI)
- Commit on the ticket branch, staging only allowlist paths.
- **Lite, Claude Code only:** if `push_allow` in `{{AI_SETUP}}/build/policy.json` covers `origin` + `ai/*`, push `ai/<ticket>` (no force) and wait for CI (`gh run list --branch ai/<ticket>`); otherwise (OpenCode, or no `push_allow`) stop after the commit, like full.
- Red CI = a stage 3 round, in a new commit (never amend a pushed one). No CI: say so.
- A change asked at Gate 2: full amends; lite adds a fixup commit.
- Once lite has pushed: push every later fix commit the same way (no force) and check its CI again before the PR.

## ⛔ GATE 2: handover
A single message with:
1. **Receipt:** changes made · commands run · their outcome · failures · open doubts.
2. Acceptance criteria: ✅ / 🟡 / ❌ with evidence.
3. Draft PR description. Before drafting, read the repo's PR template (`.github/pull_request_template.md`) and fill every section; if none exists, use the format of earlier PRs. Use your writing skill if you have one (lite: simple PR description, no tracker).
4. Pending items and extras found, split into "in scope" and "extras".
5. Commit SHA (lite: branch + CI ✅ / ❌ / none).
6. What you need from me: push (unless 3b pushed), PR, tracker (not in lite). Wait for my OK even if the guard allows it.

After the OK: push if not pushed, PR. Then stage 4.

## 4 · Post-PR re-review (only when needed)
Compare `git rev-parse HEAD^{tree}` with the `Tree:` line of `<dev root>/reviews/<repo>/<branch>.md`.
- **Same tree** (nothing changed after the stage 3 review, with a report that has a `Tree:` line) and not high tier: no re-review; the stage 3 report stands. Say so in the receipt.
- **Different tree (either mode), or high tier:** a missing report, or one with no `Tree:` line (the degraded route), counts as a different tree.
  Security review: re-run only if the fix diff touches a sensitive path or an earlier `security:` row was blocking/major.
  Run `sub-review` on the committed change against `criteria.md` (only slice K's criteria with `## Slices`). Its brief carries only the commit, the path to `criteria.md`, the report path, "slice K" when there are slices, and the exact `review_report.py log --dir <worktree> --stage 4` command; no summary of what was built or passed. `header` keeps the stage 3 report as `<branch>.r<N>.md`.
  - blocking or major: stop and show it; nothing is fixed or pushed on its own. I decide whether a fix commit goes in the same PR (the one exception to "no intermediate commits"); then this stage runs again on the new commit, within the 2-round cap.
  - Otherwise ask my OK at a follow-up Gate 2 message to post the result as a PR comment with `gh pr comment`, only after my OK (lite: no comment). Nits go in that comment and do not block.
- The worktree stays until stage 4 is done. Then, if you created the worktree, delete it (leave alone any worktree a workspace manager created). If a scope was added, first give me `! python3 -I {{AI_SETUP}}/core/guard/scope.py clear <worktree>` to run (an unused scope also expires by itself).
- Full: `run_json.py update <ticket> --end`.

## Running unattended
- One workspace (one worktree) per ticket with the `flow-ticket` agent (Claude Code or OpenCode).
- Between gates ask for nothing: what is local, reversible and verifiable just gets done.
- **Stop and ask** if a new permission is needed, the scope changes, the expected behaviour is unclear or something would have an external effect.
