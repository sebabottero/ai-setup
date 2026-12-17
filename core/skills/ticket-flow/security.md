# Stage 3 security review (read only when stage 3 triggers it)

Read-only: it never edits files; `git add -N` only marks new files in the index. Only `sub-review` writes the report.

## Sensitive paths
Generic categories: storage format, parsers of external text, network code, server/worker handlers, CSP/headers, deploy/CI config, dependency manifests.
A `Security-sensitive paths` section in the repo's `AGENTS.md` overrides this list.

## Trigger
1. Tier High (repo's `AGENTS.md` "Risk tiers"): run it, trigger `tier`.
2. `git diff --name-only` matches a sensitive path: run it, trigger `path`.
3. No match: read the diff against the categories; when in doubt, run it (trigger `judgment`). Otherwise skip it.
4. Lite: a diff or allowlist that touches a sensitive path switches the ticket to full; otherwise lite skips it.

## Run it
- Turn 1: `leaf-verify` ‖ the security review. Turn 2: `sub-review`, with the findings in its brief. With no security review, `sub-review` runs in turn 1 with `leaf-verify`.
- `/security-review` misses untracked files: first `git add -N <new files>` (index only: no content staged, no commit).
- Claude Code: the `/security-review` skill.
- OpenCode / Codex: no such skill. Add the checklist below to the one `sub-review` brief; the receipt says `checklist (no /security-review)`, e.g. `security review: ran (trigger: path) · checklist (no /security-review) · findings: minor=1`. With the checklist there is no separate review, so `sub-review` runs in turn 1, with `leaf-verify`.

## Checklist
1. Untrusted input reaching a parser, query, shell, path or template without validation.
2. Secrets, tokens or personal data written to code, logs or storage.
3. Auth, permission or origin checks missing, weakened or bypassable.
4. New network, deploy, CI or header settings that widen exposure (CSP, CORS, open ports).
5. New or bumped dependencies and unpinned or untrusted sources.

## Report
- The `sub-review` brief says: write each security finding as a normal row of the same issues table of the stage 3 report (`| severity | triage | reason | file:line | problem | fix |`, no new column) whose `problem` cell starts with `security:`. The merge gate and `review_report.py rounds --stage 3` then count them unchanged.
- A finding without `file:line` and a concrete failure scenario is at most `minor`.
- Receipt line: `security review: ran (trigger: path|judgment|tier) · findings: <counts per severity>`, or `security review: skipped (no sensitive path)`.

## Re-run
Round 2 and the stage 4 re-review run it again only if the fix diff touches a sensitive path or the earlier round had a `blocking` or `major` row whose `problem` starts with `security:`.
