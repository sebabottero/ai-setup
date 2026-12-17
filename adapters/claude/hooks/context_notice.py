#!/usr/bin/env python3
"""Claude Code UserPromptSubmit hook: tells the user, in one line, when the session context is getting big.
Informational only: it never blocks. Warns above START tokens and again every STEP tokens after that,
and once at CLAUDE_TURN_CAP user turns (default 100) and once at cap + 20."""
import json, os, sys, tempfile

TAIL_BYTES = 256 * 1024


def _env_int(name, default):
    try:
        value = int(os.environ.get(name, ""))
        return value if value > 0 else default
    except ValueError:
        return default


def thresholds():
    """START and STEP, overridable with CLAUDE_CONTEXT_NOTICE_START / _STEP (invalid values fall back)."""
    return _env_int("CLAUDE_CONTEXT_NOTICE_START", 100_000), _env_int("CLAUDE_CONTEXT_NOTICE_STEP", 50_000)


def turn_cap():
    """User turns before the hand-off notice, overridable with CLAUDE_TURN_CAP (invalid values fall back)."""
    return _env_int("CLAUDE_TURN_CAP", 100)


def user_turns(path):
    """Typed prompts in the transcript: user lines that are not tool results, injected (isMeta) or from subagents.
    shortcut: full scan on every prompt; cache the offset in the state file if transcripts pass ~50 MB."""
    count = 0
    with open(path, "rb") as f:
        for line in f:
            if b'"user"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("type") != "user" or d.get("isMeta") or d.get("isSidechain") or d.get("isCompactSummary"):
                continue
            origin = d.get("origin")  # task notifications and peers are not typed; old transcripts have no origin
            if isinstance(origin, dict) and origin.get("kind") not in (None, "human"):
                continue
            content = (d.get("message") or {}).get("content")
            if isinstance(content, str) or (isinstance(content, list) and any(
                    isinstance(b, dict) and b.get("type") in ("text", "image") for b in content)):
                count += 1
    return count


def _scan(lines):
    last = 0
    for line in lines:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        usage = (d.get("message") or {}).get("usage") if d.get("type") == "assistant" else None
        if usage:
            last = sum(usage.get(k, 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
    return last


def last_context(path):
    """Tokens in the context of the last assistant turn (input + cache read + cache creation).
    Reads only the tail of the transcript; falls back to the whole file if the tail has no usage."""
    with open(path, "rb") as f:
        size = f.seek(0, os.SEEK_END)
        if size > TAIL_BYTES:
            f.seek(size - TAIL_BYTES)
            lines = f.read().decode(errors="ignore").splitlines()[1:]  # first line is partial
            last = _scan(lines)
            if last:
                return last
        f.seek(0)
        return _scan(f.read().decode(errors="ignore").splitlines())


def _read_int(path, default):
    try:
        with open(path) as f:
            return int(f.read())
    except (OSError, ValueError):
        return default


def turn_notice(path, state):
    """One line at the cap and one at cap + 20, each once per session (a new session is a new transcript)."""
    cap = turn_cap()
    turns = user_turns(path)
    level = 2 if turns >= cap + 20 else 1 if turns >= cap else 0
    if level <= _read_int(state, 0):
        return None
    with open(state, "w") as f:
        f.write(str(level))
    how = "Follow `launch-handoff` if installed, else write the handoff by hand and /clear."
    if level == 2:
        return f"Turn {turns}: hand off now and list the dirty state in the handoff. {how} Same model before Gate 1, balanced after."
    return (f"Turn {turns} (cap {cap}): hand off at the next pause (tests green, a local commit or a final answer, "
            f"never mid-edit). {how} Same model before Gate 1 or in design, balanced model after.")


def notice(path, session, state_dir=None):
    base = os.path.join(state_dir or tempfile.gettempdir(), f"claude-context-notice-{session}")
    try:
        turns = turn_notice(path, base + "-turns")
    except Exception:
        turns = None
    tokens = token_notice(path, base)
    return " ".join(m for m in (turns, tokens) if m) or None


def token_notice(path, state):
    try:
        start, step = thresholds()
        tokens = last_context(path)
        if tokens < start:
            try:
                os.remove(state)  # e.g. after /compact: let the notice fire again on the next climb
            except OSError:
                pass
            return None
        band = (tokens - start) // step
        if band <= _read_int(state, -1):
            return None
        with open(state, "w") as f:
            f.write(str(band))
        return (f"Context is {tokens // 1000}k tokens. Long sessions cost more and answer worse: "
                "say `handoff` and I write it, then /clear.")
    except Exception:  # a notice must never get in the way of the prompt
        return None


def output(message):
    """systemMessage alone is not shown in the chat; additionalContext reaches the model, which relays it."""
    return {
        "systemMessage": message,
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": f"{message} Start your next reply with one short line telling the user this, then continue normally.",
        },
    }


def main():
    event = json.load(sys.stdin)
    message = notice(event.get("transcript_path"), event.get("session_id", "unknown"))
    if message:
        print(json.dumps(output(message)))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
