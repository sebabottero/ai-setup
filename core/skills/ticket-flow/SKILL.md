---
name: ticket-flow
description: Run a ticket end to end. Use for "work ticket PROJ-123", "do the whole ticket", "trabaja el ticket PROJ-123", "hacé todo el ticket", "orquestá", "corré todo en paralelo", "resolvé esto sin que tenga que estar mirando", "ticket-flow lite", or when running as the flow-ticket agent.
---

## Checklist
1. `<dev root>/handoffs/<ticket>/criteria.md` exists. If not, stop and offer `grillme` (short form, Goal + 1-3 criteria; full for high risk or a split); then start again at step 1.
2. Understand.
3. Plan.
4. Gate 1.
5. Build.
6. Verify ‖ review.
7. Commit; Gate 2; PR.
8. Re-review; clean up.

## One flow
`ticket-flow lite <ticket>` is still accepted and changes nothing. High risk: the repo's high "Risk tiers" (none: judge).
Never skipped: written criteria before code, the allowlist, one writer, test first, real checks, one independent review, the 2-round cap, my OK before anything external (except 3b's push).

## Rules
- Only reads run in parallel. **One writer** per ticket (or split it), in one worktree: yours if linked, else `git worktree add <dev root>/worktrees/<repo>/<ticket> -b ai/<ticket> <base>`.
- No intermediate commits: none before 3b, then only fixes.
- **Missing capability:** with no subagents, do the reading or the review yourself and write "no subagent: <stage>" in the receipt; with no tracker connector, ask me to paste the ticket. Never invent context.
- **Stop and ask** only on a new permission, scope change, unclear behaviour or external effect.

## 0 · Understand
Read `<dev root>/ai-notes/<repo>.md`, repo rules and any tracked ticket with comments. Explore if needed.

## 1 · Plan
In the Gate 1 message, under the **scope contract**: **(a) Allowlist**, **(b) Remove or avoid** (quoted), **(c) Not touched**, **(d) Success criteria**, never reworded (`criteria.md` wins), **(e) "My commits"**: `git log --author=<me>`.
Then goal, steps, files, test seams, risks and a **criteria map**: each criterion → the step(s) and test that cover it. A step with no criterion is extra scope: drop it, or list it as out of scope in the Gate 1 summary.
After my OK, every edit or writer brief rejects files outside the allowlist, proposing them separately.

Read `extras.md` for `## Slices`, the plan critic or a split.

**Split:** one strong signal (mixed topics, or >400 lines estimated) or two weak ones (several modules or layers, independently testable criteria): propose a split. Below ~150 estimated lines it is always a single PR.

## ⛔ GATE 1: contract and plan approval
If there is no `criteria.md`, stop here and offer `grillme`.
A short message: the contract, the plan summary, critic findings left and **all** questions. Build nothing until my OK.
One line says which are on and why, such as `Extras: security review (touches deploy) · plan critic: no · tracker: PROJ-123 · split: no · re-review: if code changes`:
- **tracker**: ticket lives in one.
- **`/security-review`**: high risk, or the allowlist or diff touches a sensitive path (`security.md`).
- **plan critic**: high risk or I ask.
- **split**: above.
- **re-review**: only if the code changed, or high risk.
- **`sub-tester`**: high risk only.

Plus one verdict line: `Single PR (~N lines, 1 topic)` or `Split into N: signals X, Y`. My OK at Gate 1 accepts it. One slice per run; mention otherwise only when you recommend it. A slice waits for another only if it depends on its code.
After my OK, allowlisted `protected_paths` need scoped approvals (`extras.md`) first.

## 2 · Build
`sub-builder`, via `session-handoff`.
- **Tests:** the writer writes one test per criterion, in every ticket (`sub-review` flags a missing one as "not covered").
- **Bug:** root cause first (`systematic-debugging`); the writer writes the regression test and shows it failing first, then fixes.
- **Feature / edit:** `tdd`.
- High risk only: `sub-tester` adds acceptance-criteria tests in the same worktree.
- **Docs, at the end, by the same writer:**
  - read the repo's docs rules first (CONTRIBUTING, a `/document` command, CLAUDE.md); they win over this;
  - **the code is the authority**: check every endpoint, field or class in the code before writing it down;
  - document what the code does today; what is pending goes where the project notes say (if they say nothing, in the receipt);
  - match the depth and tone of the neighbouring docs and run the docs checks if they exist.
  - if the `visual-guides` grep for `Human docs: html` matches `AGENTS.md` or `CONTRIBUTING.md`, write human docs with the `repo-doc` template in English; else as today.

## 3 · Verify ‖ Review
- `leaf-verify`.
- **Security review** (read-only; sensitive paths and details: `security.md`): when tier is High or `git diff --name-only` hits a sensitive path. No hit: judge the diff; in doubt, run it. Turn 1: `leaf-verify` ‖ security review; turn 2: `sub-review` with findings (no review: `sub-review` runs in turn 1). Use `/security-review`; without it, receipt: `security review: not run (no /security-review)`. Otherwise `security review: ran (trigger: path|judgment|tier) · findings: <counts per severity>` or `security review: skipped (no sensitive path)`.
- `sub-review` on the diff against `criteria.md` and `plan.md` when written (plus `pr-review-ticket` for a ticket). Report: `python3 -I {{AI_SETUP}}/core/guard/review_report.py` to `<dev root>/reviews/<repo>/<branch>.md` (`header` keeps earlier rounds); brief it the allowlist (if no `plan.md`) and `review_report.py log --dir <worktree> --stage 3`. If the commit has the same tree, the merge gate already takes it as fresh.
- Failures go to the writer. **At most 2 rounds per stage, counted separately.** If the branch still has `blocking` or `major` findings after 2 review rounds, do not start round 3; ask me at the next gate, showing them.

## 3b · Commit, push and CI
- Commit on the ticket branch, staging only allowlisted paths.
- Open `blocking`/`major` findings or red local checks: commit, do not push; ask at Gate 2.
- **Claude Code only:** if `push_allow` in `{{AI_SETUP}}/build/policy.json` covers `origin` + `ai/*`, push `ai/<ticket>` to origin (no force) and wait for CI (`gh run list --branch ai/<ticket>`); otherwise (OpenCode, or no `push_allow`) stop after the commit. No CI: say so.
- Red CI = a stage 3 round, in a new commit (never amend a pushed one). Gate 2 changes: fixup commit.
- After a push: push every later fix commit the same way (no force) and check its CI again before the PR.

## ⛔ GATE 2: handover
The closing receipt from your instructions, with branch, SHA and CI (✅/❌/none), plus:
- **PR:** the title and path of the draft, `<dev root>/handoffs/<ticket>/pr-<repo>.md`; fill the repo's PR template (none: follow earlier PRs), with your writing skill if any.
- **Next action:** push (unless done), PR, tracker (if on): only after my OK, even if the guard allows. Then stage 4.

## 4 · Post-PR re-review (only when needed)
Compare `git rev-parse HEAD^{tree}` with the `Tree:` line of `<dev root>/reviews/<repo>/<branch>.md`.
- **Same tree** (nothing changed after the stage 3 review, with a report that has a `Tree:` line) and not high tier: no re-review; the stage 3 report stands.
- **Different tree, or high tier:** re-review. A missing report, or one with no `Tree:` line (the degraded route), counts as a different tree.

**Read `post-pr.md`** to re-review, and always at the end of every ticket, same tree included, for cleanup and `scope.py clear`.
