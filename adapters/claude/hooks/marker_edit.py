#!/usr/bin/env python3
"""Claude Code PreToolUse hook for Edit | Write | MultiEdit | NotebookEdit, which the Bash guard does not see: `deny` for the
autonomous-mode marker folder, `ask` for the pending-ask folder, nothing printed for any other path. Installed as a symlink, so
it finds core/ in the repo. Any other event prints nothing (an already open session may still call it after a tool ran).
A broken hook asks instead of allowing."""
import json, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__)))))
sys.path.insert(0, os.path.join(ROOT, "core", "guard"))
FIELDS = ("file_path", "notebook_path", "path")  # Edit / Write / MultiEdit, NotebookEdit


def reply(decision, reason):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": decision, "permissionDecisionReason": reason}}))


def main(kind):
    event = json.loads(sys.stdin.read())
    kind[0] = event.get("hook_event_name")
    if kind[0] == "PostToolUse":
        return
    import guard
    given = event.get("tool_input")
    given = given if isinstance(given, dict) else {}
    target = next((v for f in FIELDS for v in [given.get(f)] if isinstance(v, str) and v), None)
    if not target:
        return
    for decision, rule, check in (("deny", "autonomous-marker", guard.marker_edit), ("ask", "pending-state", guard.pending_edit)):
        why = check(target, event.get("cwd"))
        if why:
            guard.log_decision("edit", decision, rule)
            reply(decision, why)
            return


if __name__ == "__main__":
    kind = [None]
    try:
        main(kind)
    except Exception as exc:  # a broken hook must not silently allow: ask instead
        if kind[0] != "PostToolUse":
            reply("ask", f"marker-edit hook failed ({exc}); confirm manually")
