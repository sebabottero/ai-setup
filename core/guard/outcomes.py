"""How a guard ask ended, for the action log (Claude Code only).

Claude Code does not tell a hook whether the user approved an ask. What it does give (verified against the 2.1.x binary):
the PreToolUse and PostToolUse payloads carry the same `tool_use_id`, a tool that ran fires PostToolUse (or
PostToolUseFailure when it failed), and SessionEnd / SessionStart carry `session_id`. So:
  * the guard writes a pending marker per asked tool_use_id (write_marker);
  * the tool ran -> `approved` (resolve), the marker is gone;
  * the session ends with the marker still there -> `declined` (resolve_session); a marker left by a crashed session is
    swept as `declined` at the next SessionStart once it is older than STALE seconds (sweep).
`declined` is inferred (the tool never ran), not reported by Claude Code. Each outcome is one more actions.log line with the
ask's session, risk, rule and command, and `approved` / `declined` in the "what" column. AI_SETUP_PENDING_DIR overrides
~/.ai-setup/pending ("off" disables)."""
import hashlib, json, os, re, time

STALE = 24 * 3600


def pending_dir():
    path = os.environ.get("AI_SETUP_PENDING_DIR") or os.path.expanduser("~/.ai-setup/pending")
    return None if path == "off" else path


def _file(tool_use_id):
    base = pending_dir()
    return os.path.join(base, re.sub(r"[^\w-]", "_", str(tool_use_id)) + ".json") if base else None


def write_marker(tool_use_id, session, risk, rule, text):
    path = _file(tool_use_id)
    if not path:
        return
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump({"session": session or "?", "risk": risk, "rule": rule, "text": text, "time": time.time()}, f)
    except OSError:
        pass  # a marker that cannot be written only loses the outcome line


def _take(path):
    """Read and remove a marker; None if it is gone or unreadable (another hook got it first)."""
    try:
        with open(path) as f:
            data = json.load(f)
        os.remove(path)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _record(data, outcome):
    import guard
    guard.write_action_line(data.get("session"), str(data.get("risk", "low")), outcome, str(data.get("rule", "-")),
                            str(data.get("text", "")))


def resolve(tool_use_id, outcome):
    """The asked tool ran (or not): write its outcome line once. No marker (not an ask): nothing."""
    path = _file(tool_use_id)
    data = _take(path) if path and os.path.exists(path) else None
    if data:
        _record(data, outcome)


def _markers():
    base = pending_dir()
    try:
        names = sorted(os.listdir(base)) if base else []
    except OSError:
        return
    for name in names:
        if name.endswith(".json"):
            yield os.path.join(base, name)


def resolve_session(session, outcome="declined"):
    """SessionEnd: every marker of this session is still unanswered."""
    for path in _markers():
        try:
            with open(path) as f:
                mine = json.load(f).get("session") == session
        except (OSError, ValueError, AttributeError):
            continue
        data = _take(path) if mine else None
        if data:
            _record(data, outcome)


def sweep(current_session, outcome="declined", now=None):
    """SessionStart: markers of other sessions older than STALE belong to a session that died without SessionEnd."""
    now = time.time() if now is None else now
    for path in _markers():
        try:
            with open(path) as f:
                data = json.load(f)
            stale = data.get("session") != current_session and now - float(data.get("time", now)) > STALE
        except (OSError, ValueError, AttributeError, TypeError):
            continue
        data = _take(path) if stale else None
        if data:
            _record(data, outcome)


def sessions_dir():
    path = os.environ.get("AI_SETUP_SESSIONS_DIR") or os.path.expanduser("~/.ai-setup/sessions")
    return None if path == "off" else path


def _session_file(cwd):
    base = sessions_dir()
    if not base or not cwd:
        return None
    return os.path.join(base, hashlib.sha1(os.path.realpath(cwd).encode()).hexdigest()[:16])


def remember_session(cwd, session):
    """SessionStart: the session id of the newest session that started in this folder, for run_json.py --session auto."""
    path = _session_file(cwd)
    if not path or not session:
        return
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(str(session))
    except OSError:
        pass


def current_session(cwd):
    """The id remember_session stored for this folder, or None."""
    path = _session_file(cwd)
    try:
        with open(path) as f:
            return f.read().strip() or None
    except (OSError, TypeError):
        return None


# --- the "Sin vos" summary of autonomous mode ----------------------------------------------------------------------------
# While the marker exists the guard writes an `auto` line for every ask it let through, and the agent appends the decisions it
# took alone to <dev_root>/logs/decisions/<session_id>.md. The Stop hook prints both once, again only when something is new.
MAX_ROWS = 5
KINDS = [(r"\bgh pr merge\b|\bgit merge\b", "merge", "merges"), (r"\bgit rebase\b", "rebase", "rebases"),
         (r"\bgit push\b.*\bai/", "push ai/*", "push ai/*"), (r"\bgit push\b", "push", "push"),
         (r"\bgh (?:pr|issue) comment\b", "comment", "comments"), (r"\bgit reset\b", "reset", "resets"), (r"\brm\b", "rm", "rm")]
ICONS = {"HIGH": "🔴", "MEDIUM": "🟡"}


def _seen_file(session):
    import guard
    base, sid = sessions_dir(), guard._session_id(session)
    return os.path.join(base, sid, "summary-seen") if base and sid else None


def _read_seen(path):
    try:
        with open(path) as f:
            data = json.load(f)
        return {"ts": str(data.get("ts", "")), "n": int(data.get("n", 0)), "d": int(data.get("d", 0))}
    except (OSError, ValueError, TypeError, AttributeError):
        return {"ts": "", "n": 0, "d": 0}


def _auto_lines(session, actions_path):
    """[(time, RISK, rule, command)] of this session's `auto` lines in the current actions log."""
    found = []
    try:
        with open(actions_path) as f:
            for line in f:
                parts = line.rstrip("\n").split("\t")
                if len(parts) >= 6 and parts[1] == session and parts[3] == "auto":
                    found.append((parts[0], parts[2], parts[4], parts[5]))
    except OSError:
        pass
    return found


def _kind(rule, text):
    for pattern, one, many in KINDS:
        if re.search(pattern, text):
            return one, many
    return ("protected", "protected") if rule == "protected_paths" else ("other", "other")


def _rows(lines):
    groups = {}
    for _, risk, rule, text in lines:
        one, many = _kind(rule, text)
        group = groups.setdefault((risk, one, many), [0, []])
        group[0] += 1
        pr = re.search(r"\bgh pr merge\s+#?(\d+)", text)
        if pr:
            group[1].append(int(pr.group(1)))
    rows = []
    for (risk, one, many), (count, prs) in groups.items():
        numbers = sorted(set(prs))
        shown = ""
        if numbers:
            contiguous = numbers[-1] - numbers[0] + 1 == len(numbers)
            shown = f" (#{numbers[0]}–#{numbers[-1]})" if contiguous and len(numbers) > 1 else " (" + ", ".join(f"#{n}" for n in numbers) + ")"
        rows.append((risk != "HIGH", -count, f"{ICONS.get(risk, '🟢')} {count} {one if count == 1 else many}{shown}"))
    rows = [r[2] for r in sorted(rows, key=lambda r: r[:2])]  # HIGH first, the biggest group first; a stable sort keeps the rest in order
    return rows if len(rows) <= MAX_ROWS else rows[:MAX_ROWS - 1] + [f"+{len(rows) - MAX_ROWS + 1} más"]


def _table(title, header, rows):
    return "\n".join([title, f"| {header} |", "|---|"] + [f"| {r} |" for r in rows])


def summary(session, decisions_path, actions_path, force=False):
    """The Spanish "Sin vos" block (the decisions the agent took alone, the actions the guard let through unasked, and the paths of
    the full files), or None when nothing is new since the last one (force: whenever there is anything). Remembers what it showed."""
    lines = _auto_lines(session, actions_path)
    try:
        with open(decisions_path) as f:
            decisions = [l.strip().lstrip("-* ").strip() for l in f if l.strip()]
    except OSError:
        decisions = []
    seen_path = _seen_file(session)
    seen = _read_seen(seen_path) if seen_path else {"ts": "", "n": 0, "d": 0}
    last = max((l[0] for l in lines), default="")
    at_last = sum(l[0] == seen["ts"] for l in lines)
    new = any(l[0] > seen["ts"] for l in lines) or at_last > seen["n"] or len(decisions) > seen["d"]
    if not (lines or decisions) or not (new or force):
        return None
    parts = ["Sin vos: lo que decidí y ejecuté sin preguntarte"]
    if decisions:
        parts.append(_table(f"Decisiones (últimas {min(len(decisions), MAX_ROWS)} de {len(decisions)})", "qué · por qué · cómo deshacer",
                            [d[:200] for d in decisions[-MAX_ROWS:]]))
    if lines:
        parts.append(_table(f"Acciones sin preguntar ({len(lines)})", "acción", _rows(lines)))
    parts.append(f"Archivos completos: decisiones {decisions_path} · acciones {actions_path}")
    if seen_path:
        try:
            os.makedirs(os.path.dirname(seen_path), exist_ok=True)
            with open(seen_path, "w") as f:
                json.dump({"ts": last, "n": sum(l[0] == last for l in lines), "d": len(decisions)}, f)
        except OSError:
            pass  # without the state the block repeats: noisy, never wrong
    return "\n\n".join(parts)
