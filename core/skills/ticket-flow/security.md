# Stage 3 security review (read at every stage 3: whether it runs and how)

Read-only: it never edits files; `git add -N` only marks new files in the index. Only `sub-review` writes the report.

## Sensitive paths
Generic categories: storage format, parsers of external text, network code, server/worker handlers, CSP/headers, deploy/CI config, dependency manifests.
A `Security-sensitive paths` section in the repo's `AGENTS.md` overrides this list.

## Trigger
1. Tier High (repo's `AGENTS.md` "Risk tiers"): run it, trigger `tier`.
2. `git diff --name-only` matches a sensitive path: run it, trigger `path`.
3. No match: read the diff against the categories; when in doubt, run it (trigger `judgment`). Otherwise skip it.

At Gate 1 the allowlist counts too: a sensitive path in it turns the security review on.

## Run it
- Turn 1: `leaf-verify` ‖ the security review. Turn 2: `sub-review`, with the findings in its brief. With no security review, `sub-review` runs in turn 1 with `leaf-verify`.
- `/security-review` misses untracked files: first `git add -N <new files>` (index only: no content staged, no commit).
- Claude Code: the `/security-review` skill.
- No such skill (OpenCode, Codex): the receipt says `security review: not run (no /security-review)` and `sub-review` runs in turn 1, with `leaf-verify`.

## Report
- The `sub-review` brief says: write each security finding as a normal row of the same issues table of the stage 3 report (`| severity | triage | reason | file:line | problem | fix |`, no new column) whose `problem` cell starts with `security:`. The merge gate then counts them unchanged.
- A finding without `file:line` and a concrete failure scenario is at most `minor`.
- Receipt line: `security review: ran (trigger: path|judgment|tier) · findings: <counts per severity>`, or `security review: skipped (no sensitive path)`.

## Re-run
Round 2 and the stage 4 re-review run it again only if the fix diff touches a sensitive path or an earlier round had a `blocking` or `major` row whose `problem` starts with `security:`.
