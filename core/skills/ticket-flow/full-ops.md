Read when a full ticket has my OK at Gate 1: scoped approvals for protected paths first, then the model switch, and the run record calls.

**Scoped approvals for protected paths (after my OK, before 2 · Build).** Only in this repo's own ticket worktrees (`<dev root>/worktrees/<repo>/<ticket>`). If the allowlist has paths that `policy.json` `protected_paths` covers, give me in one message this line to run (exact relative paths, no globs): `! python3 -I {{AI_SETUP}}/core/guard/scope.py add <worktree> <path>...`. I run it, not you (it writes `~/.ai-setup/scopes/`, outside the sandbox). Then check with `python3 -I {{AI_SETUP}}/core/guard/scope.py show <worktree>`. Edits to exactly those paths then ask once (a grant lasts 12 h). If the plan needs a protected path that is not in the allowlist, stop and ask me; do not widen the scope yourself. Otherwise skip this step and say so.
Then the model switch offer (full only, see "Models").

## Models: strong to plan, balanced to execute (full only)
Stages 0-1 run on the strong model. After my OK at Gate 1, offer a switch to the balanced model: write `<dev root>/handoffs/<ticket>/handoff.md` with the `session-handoff` skill (ticket, worktree, branch, base, allowlist and out of scope, paths of `criteria.md`, `plan.md` and `plan-critic.md`, the slice, next stage = 2 · Build), then one message: its path, `/clear`, `/model` (or the OpenCode model picker), and one copy-paste prompt that resumes at stage 2 and first runs `python3 -I {{AI_SETUP}}/core/guard/run_json.py update <ticket> --session auto`. I run `/clear` and the switch; "keep" goes straight to stage 2.
No offer when you are already on the balanced model, unsure which model you are on (read your own model name from your context; never guess it), or the tool has no model switch.

## Run record (full only)
`<dev root>/handoffs/<ticket>/run.json` is the journal of the run, for reading afterwards: nothing resumes from it. Write it only with
`python3 -I {{AI_SETUP}}/core/guard/run_json.py update <ticket> [--session auto] [--branch B] [--pr N] [--report PATH] [--end]` (every call adds, never rewrites):
at Gate 1 after my OK (`--session auto --branch`), first thing after a model switch, before any stage 2 work (`--session auto`, so it lists both sessions), at the PR (`--pr N`) and at the end (`--end`). Review rounds live in `reviews.log`, not here. A failed call never stops the ticket: say so in the receipt.
