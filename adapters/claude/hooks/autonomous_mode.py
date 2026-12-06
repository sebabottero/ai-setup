#!/usr/bin/env python3
"""Claude Code UserPromptSubmit hook: `autopilot:` as the FIRST word of the user's own prompt turns autonomous mode on for the
session (writes <sessions_dir>/<session_id>/autonomous), `autopilot: off` turns it off. Anything else, like a hand-back from a
subagent (`<agent-message ...>`), a pasted log or a quoted command, never enables it. While the mode is on, every prompt re-tells
the agent where to log its decisions. Never blocks. Installed as a symlink, so it finds core/ in the repo."""
import datetime, json, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__)))))
sys.path.insert(0, os.path.join(ROOT, "core", "guard"))


def command(prompt):
    """'on' / 'off' when the first word of the prompt is exactly `autopilot:`, case-sensitive (off = the second word is `off`; later words are ignored), else None."""
    words = (prompt or "").split()
    if words[:1] != ["autopilot:"]:
        return None
    return "off" if words[1:2] == ["off"] else "on"


def context(text, notice=None):
    """hookSpecificOutput for the agent; `notice` also goes to the user as a systemMessage (context_notice.py's pattern)."""
    out = {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}}
    if notice:
        out["systemMessage"] = notice
    return out


def mode_on(decisions):
    return (f"Autonomous mode is ON for this session (the user typed autopilot:): the guard answers its own asks, so do not stop to ask at "
            f"the gates; it still denies secrets, force pushes, pushes to main, deleting branches/tags/repos, gh secret / gh auth, merges "
            f"without a PASS review report and green CI. Mode ON overrides the Limits and 'stop only at the gates' of AGENTS.md. "
            f"For every decision the user would have been asked about (scope, design, conflict resolution, deferring a review finding) "
            f"append one line `what · why · how to undo` to {decisions}. `autopilot: off` turns the mode off.")


def enable(path):
    folder = os.path.dirname(path)
    if os.path.isfile(folder):  # an older session start file has the folder's name: it moves inside
        with open(folder) as f:
            started = f.read()
        os.remove(folder)
        os.makedirs(folder)
        with open(os.path.join(folder, "start"), "w") as f:
            f.write(started)
    os.makedirs(folder, exist_ok=True)
    with open(path, "w") as f:
        f.write(datetime.datetime.now().isoformat(timespec="seconds"))


def main():
    import guard, outcomes
    event = json.load(sys.stdin)
    session, asked = event.get("session_id"), command(event.get("prompt"))
    path = guard.marker_path(session)
    if not path:
        return
    decisions = guard.decisions_path(session)
    if asked == "on":
        enable(path)
        print(json.dumps(context(mode_on(decisions), f"Modo autónomo activado. Resumen al parar y en {decisions}. `autopilot: off` lo apaga.")))
    elif asked == "off" and guard.autonomous_on(session):
        final = outcomes.summary(session, decisions, guard.actions_log_path(), force=True)
        os.remove(path)
        print(json.dumps(context("Autonomous mode is OFF: ask at the gates again.", final or "Modo autónomo desactivado.")))
    elif asked == "off":
        if os.path.exists(path):
            os.remove(path)  # an expired marker
    elif guard.autonomous_on(session):
        print(json.dumps(context(mode_on(decisions))))


if __name__ == "__main__":
    try:
        main()
    except Exception:  # a notice must never get in the way of the prompt
        pass
