#!/usr/bin/env python3
"""Claude Code Stop hook: in autonomous mode, prints the "Sin vos" block (decisions the agent took alone, actions the guard let
through unasked) once, and again only when something new happened. No marker, nothing new: no output. Never blocks.
Installed as a symlink, so it finds core/ in the repo."""
import json, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__)))))
sys.path.insert(0, os.path.join(ROOT, "core", "guard"))


def output(message):
    """The one place that decides how the block reaches the user. If a Stop `systemMessage` turns out not to show in the chat,
    the fallback is `{"decision": "block", "reason": message}` (it costs the agent one more turn)."""
    return {"systemMessage": message}


def main():
    import guard, outcomes
    session = json.load(sys.stdin).get("session_id")
    if not guard.autonomous_on(session):
        return
    text = outcomes.summary(session, guard.decisions_path(session), guard.actions_log_path())
    if text:
        print(json.dumps(output(text)))


if __name__ == "__main__":
    try:
        main()
    except Exception:  # a summary must never get in the way of stopping
        pass
