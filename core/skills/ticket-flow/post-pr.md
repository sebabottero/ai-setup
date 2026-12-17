Read when stage 4 applies after the PR is open (a different tree or high tier, see "4 · Post-PR" in SKILL.md), and again at the end of every ticket for the worktree cleanup and `--end`.

## Re-review, PR comment, cleanup
- **Different tree (either mode), or high tier:**
  Security review: re-run only if the fix diff touches a sensitive path or an earlier `security:` row was blocking/major.
  Run `sub-review` on the committed change against `criteria.md` (only slice K's criteria with `## Slices`). Its brief carries only the commit, the path to `criteria.md`, the report path, "slice K" when there are slices, and the exact `review_report.py log --dir <worktree> --stage 4` command; no summary of what was built or passed. `header` keeps the stage 3 report as `<branch>.r<N>.md`.
  - blocking or major: stop and show it; nothing is fixed or pushed on its own. I decide whether a fix commit goes in the same PR (the one exception to "no intermediate commits"); then this stage runs again on the new commit, within the 2-round cap.
  - Otherwise ask my OK at a follow-up Gate 2 message to post the result as a PR comment with `gh pr comment`, only after my OK (lite: no comment). Nits go in that comment and do not block.
- The worktree stays until stage 4 is done. Then, if you created the worktree, delete it (leave alone any worktree a workspace manager created). If a scope was added, first give me `! python3 -I {{AI_SETUP}}/core/guard/scope.py clear <worktree>` to run (an unused scope also expires by itself).
- Full: `python3 -I {{AI_SETUP}}/core/guard/run_json.py update <ticket> --end`.
