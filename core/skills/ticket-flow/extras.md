Read when `criteria.md` has `## Slices`, the plan critic is on, Gate 1 recommends a split or the allowlist has protected paths.

**With slices.** If `criteria.md` has `## Slices`, the user names slice K in the run's args (default: the first slice not yet merged) and it is picked first: the contract, the plan, the writer's allowlist and the review cover only slice K's criteria.

**Writing `## Slices`.** If Gate 1 recommends a split and `criteria.md` has no `## Slices`, write that section (criteria numbers per PR, with dependencies) into `criteria.md` right after my OK; the build then runs slice 1.

**Plan critic (high tier or when I ask).** One `sub-review` (read-only, one round) attacks `plan.md` with a fixed question: what breaks, what is missing, what is extra? Write `<dev root>/handoffs/<ticket>/plan.md` (never in the repo) before launching it, ahead of Gate 1.
Its input is `plan.md`, `criteria.md` and the contract; it returns its findings as its message and skips the report step (step 5), so nothing is written at the review report path the merge gate reads. The orchestrator always saves that text to `<dev root>/handoffs/<ticket>/plan-critic.md` (the critic stays read-only and writes no file).
Fix what it finds inside the contract and `criteria.md`; a fix that would change either is unresolved and goes to Gate 1.

**Scoped approvals for protected paths (after my OK, before 2 · Build).** Only in this repo's own ticket worktrees (`<dev root>/worktrees/<repo>/<ticket>`). If the allowlist has paths that `policy.json` `protected_paths` covers, give me in one message this line to run (exact relative paths, no globs): `! python3 -I {{AI_SETUP}}/core/guard/scope.py add <worktree> <path>...`. I run it, not you (it writes `~/.ai-setup/scopes/`, outside the sandbox). Then check with `python3 -I {{AI_SETUP}}/core/guard/scope.py show <worktree>`. Edits to exactly those paths then ask once (a grant lasts 12 h). If the plan needs a protected path that is not in the allowlist, stop and ask me; do not widen the scope yourself. Otherwise skip this step and say so.
