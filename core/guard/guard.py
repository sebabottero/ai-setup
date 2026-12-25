#!/usr/bin/env python3
"""Policy guard shared by every tool: decides allow / ask / deny for a shell command or an MCP tool
from build/policy.json (composed from the installed layers). Each adapter only translates its tool's hook format to this one.

  stdin:  {"tool": "bash", "command": "...", "unsandboxed": true?}   or   {"tool": "mcp", "name": "server.tool"}
  stdout: {"decision": "allow" | "ask" | "deny", "reason": "..."}   (reason of an ask / deny starts with a risk label)

A regex over shell text is a seatbelt, not a wall: obfuscated commands (base64, string concatenation in a
script) get through. The OS sandbox (Claude: core/policy.json "sandbox") is the wall; this adds the asks the
sandbox cannot express, like "commit needs my OK".
"""
import ast, builtins, datetime, fnmatch, json, os, re, shlex, signal, subprocess, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
POLICY = os.path.join(ROOT, "build", "policy.json")  # composed by install.py from the installed layers
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import layers, review_report
GLOB = re.compile(r"[*?\[]")
# git options that come before the subcommand; the first group takes a separate value
GIT_OPTS_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--super-prefix"}
# --output (git takes any prefix), rg --pre, or an option name spelled with an escape or a variable (--o\utput, --$O) that hides which one it is
READ_OPTS = re.compile(r"""(?<![\w-])--(?:(?:o(?:u(?:t(?:p(?:u(?:t)?)?)?)?)?|pre)(?=[=\s'"]|$)|[\w-]*[\\$])""")
# a write to a protected path: redirection, in-place edits, file moves, those options, a sed w command, or code run inline
WRITES = re.compile(r"(?<![-=])>(?!=)|\bsed\b[^|;&]*\s-i|\bsed\b[^|&]*[\d$/}'\";{ \\]w[ \t]*[^\s'\"]|\btee\b|\bmv\b|\bcp\b|\brm\b|\btruncate\b|\btouch\b|\bchmod\b|\bln\b|\bperl\b|"
                    r"\bgit\s+(checkout|restore|apply|stash)\b|" + READ_OPTS.pattern)
# inline code (python -c, node -e, a heredoc) only counts as a write when the code looks like it writes: reading the
# setup's own rules with json.load(open('core/policy.json')) is not a change
CODE_WRITES = re.compile(r"""open\([^,)]*,\s*['"][rbt]*[wax+][rwabxt+]*['"]|\bmode\s*=\s*['"][rbt]*[wax+]|\.write(?:_text|_bytes|lines)?\(|"""
                         r"""\bjson\.dump\(|\bos\.(?:remove|unlink|rename|replace|rmdir|removedirs|truncate|chmod|symlink|link)\b|"""
                         r"""\bshutil\.|\.unlink\(|\.(?:rename|touch|mkdir|rmdir|symlink_to|chmod)\(|"""
                         r"""\bfs\w*\.(?:write|append|unlink|rm|rename|copy|truncate|chmod|symlink)\w*|\bFile(?:Utils)?\.\w*(?:write|delete|rm|mv|cp)|"""
                         r"""\b(?:write|append|copy)File(?:Sync)?\(|\b(?:unlink|rm|rmdir|rename|truncate|chmod|symlink|mkdir)Sync\(""")
NO_OUTPUT = re.compile(r"\d*>&\d+|\d*>>?\s*/dev/(null|stderr|stdout)")  # 2>&1, >/dev/null: not a file write
# words that may come before the real command: wrappers (sudo git push), shell keywords, and their flags
WRAPPERS = {"eval", "sudo", "xargs", "env", "time", "nohup", "command", "exec", "nice", "timeout", "builtin", "bash", "sh", "zsh",
            "do", "then", "else", "elif", "if", "while", "until", "!", "{"}
EXEC_FLAGS = {"-exec", "-execdir", "-ok", "-okdir"}  # find . -exec git push {} \;
TMP_PREFIXES = ("/tmp/", "/private/tmp/", "/var/folders/", "$TMPDIR/", "${TMPDIR}/")
TEA_READ_ONLY = {"list", "ls", "view"}
# a command string inside another: bash -c '...', sh -c "...", eval "..." (judged again, up to MAX_DEPTH levels)
INNER = re.compile(r"""\b(?:ba|z)?sh\s+(?:-[A-Za-z]+\s+)*?-[A-Za-z]*c[A-Za-z]*\s+(["'])(.*?)(?<!\\)\1|\beval\s+(["'])(.*?)(?<!\\)\3""", re.S)
MAX_DEPTH = 3
PIPE_TO_SHELL = re.compile(r"\|\s*(?:sudo\s+)?(?:ba|z)?sh(?:\s+-s)?\s*(?:$|[;&|)])")  # curl ... | sh: runs text nobody read
INLINE_CODE = re.compile(r"\b(?:python3?|node|ruby|perl)\s+(?:(?:-\S+\s+)*-[ce]\b|-?\s*<<)")  # -c / -e, or a heredoc
RUNS_COMMANDS = re.compile(r"subprocess|\bos\.(?:system|popen|exec\w*|spawn\w*)|child_process|execSync|spawnSync|\bsystem\(|\bpopen\(|\bexec\(")
# risk shown at the start of every ask / deny reason, by the rule that decided; a rule not listed is medium.
# The guard only labels what it asks about, so there is no low: an allowed command carries no label.
HIGH_RISK = {"guard-timeout", "outside-sandbox", "outside-sandbox-write", "secret", "secret-glob", "protected_paths", "pipe-to-shell", "rm-outside-tmp", "git push *", "git push --force*",
             "git push -f*", "git reset --hard*", "git clean *", "git rebase *", "git restore *", "git checkout -- *",
             "git branch -D *", "git stash drop*", "git stash clear*", "git worktree remove*", "git update-ref*",
             "git commit-tree*", "rm -rf *", "rm -fr *", "gh pr merge*", "gh release create*", "merge-without-review", "merge-unchecked", "review-report-write"}
# merge gate: merging into the default branch needs a review report; these are the policy asks it replaces when it applies
GATE_RULES = ("git merge *", "gh pr merge*")
PULL_VALUE_OPTS = {"-s", "-X", "--strategy", "--strategy-option", "--depth", "--deepen", "--shallow-since", "--shallow-exclude",
                   "--upload-pack", "--negotiation-tip", "--negotiation-restrict", "--negotiation-include", "--refmap", "--server-option", "-o", "-j", "--jobs",
                   "--cleanup"}  # only options whose value is a SEPARATE word: -S / --gpg-sign / --recurse-submodules take it attached
MERGE_VALUE_OPTS = {"-m", "-F", "-s", "-X", "--file", "--message", "--strategy", "--strategy-option", "--into-name", "--cleanup"}
WRAPPER_VALUE_OPTS = {"-C", "-D", "--chdir", "-u", "--user", "-g", "--group", "-U", "--unset"}  # env / sudo options that take a value
GH_MERGE_VALUE_OPTS = {"-b", "--body", "-F", "--body-file", "-t", "--subject", "-A", "--author-email", "--match-head-commit", "-R", "--repo"}
REPORT_TAG = re.compile(r"\[report: [^\]]+\]")


def risk_of(decision, rule):
    return "high" if decision == "deny" or rule in HIGH_RISK else "medium"


def labelled(decision, reason, rule):
    """'🔴 high risk: ...' / '🟡 medium risk: ...' in front of the reason of an ask or deny."""
    if decision == "allow":
        return reason
    risk = risk_of(decision, rule)
    return f"{'🔴' if risk == 'high' else '🟡'} {risk} risk: {reason}"


def load():
    """build/policy.json; before the first install, every layer present (the strictest choice)."""
    if os.path.isfile(POLICY):
        with open(POLICY) as f:
            return json.load(f)
    return layers.compose_policy(ROOT, layers.present(ROOT))


def words_of(part):
    part = re.sub(r"[`()]", " ", part)
    try:
        return shlex.split(part)
    except ValueError:  # unbalanced quotes: fall back to a plain split
        return re.sub(r"[\"']", " ", part).split()


def words_without_redirects(part):
    """words_of minus shell redirections (2>&1, >/dev/null, &>f, >>f, 2> f): they are not arguments of the command. Only an
    unquoted word that starts with the operator is one: '>y', ">y" and \\>y stay arguments (git allows > in a branch name)."""
    words, word = [], []
    for m in re.finditer(r"""'[^']*'|"(?:\\.|[^"\\])*"|\\.|\s+|[^\s'"\\]+|.""", part):
        if m.group().isspace():
            word = []
        else:
            if not word:
                words.append(word)
            word.append(m.group())
    kept, k = [], 0
    while k < len(words):
        m = re.fullmatch(r"(?:\d*|&)(?:>>?|<)(.*)", words[k][0], re.S)
        if not m:
            kept.append("".join(words[k]))
        elif not m.group(1) and len(words[k]) == 1:  # the target is the next word
            k += 1
        k += 1
    return words_of(" ".join(kept))


def shell_words(part):
    """The words of a simple command as the shell sees them: a quoted word stays one word, even with `(` or a backtick
    in it. Parens and backticks outside quotes are dropped (`(cd x`, `$(rm y`)."""
    part = re.sub(r"""('[^']*'|"(?:\\.|[^"\\])*")|[`()]""", lambda m: m.group(1) or " ", part)
    try:
        return shlex.split(part)
    except ValueError:  # unbalanced quotes: fall back to a plain split
        return re.sub(r"[\"']", " ", part).split()


class Seg(str):
    """One simple command as text (what the ask patterns match), with `words`: the real shell words from the command
    word on, assignments and quotes intact (what `rm` is judged on), and `real`: False for a guess from a split that
    ignored quotes (it can only add an ask)."""
    words = None
    real = True


def wrapper_prefix(words):
    """Each word is part of a wrapper prefix: a wrapper, its flag, a duration, or the value of a flag like -u / -C."""
    return all(os.path.basename(w) in WRAPPERS or w.startswith("-") or re.fullmatch(r"\d+[smhd]?", w)
               or (n > 0 and words[n - 1] in WRAPPER_VALUE_OPTS) for n, w in enumerate(words))


def starts_command(words, i):
    return i == 0 or words[i - 1] in EXEC_FLAGS or wrapper_prefix(words[:i])


def rm_targets(args):
    """The paths an rm / rmdir names: no options, and after `--` every word (`rm -- -foo` removes a file called -foo)."""
    if "--" in args:
        i = args.index("--")
        return [w for w in args[:i] if not w.startswith("-")] + args[i + 1:]
    return [w for w in args if not w.startswith("-")]


def rm_words(seg):
    """The words of a segment without the redirections that write nowhere (rm -rf x 2>/dev/null: not a target)."""
    if getattr(seg, "words", None) is None:
        return NO_OUTPUT.sub(" ", seg).split()
    words, i = [], 0
    while i < len(seg.words):
        w = seg.words[i]
        if re.fullmatch(r"\d*>&\d+|(?:\d*|&)>>?/dev/(?:null|stderr|stdout)", w):
            i += 1
        elif re.fullmatch(r"(?:\d*|&)>>?", w) and i + 1 < len(seg.words) and re.fullmatch(r"/dev/(?:null|stderr|stdout)", seg.words[i + 1]):
            i += 2
        else:
            words.append(w)
            i += 1
    return words


def xargs_rm(seg):
    """xargs ... rm: the targets come from input nobody read."""
    words = rm_words(seg)
    return bool(words) and os.path.basename(words[0]) == "xargs" and any(os.path.basename(w) in ("rm", "rmdir") for w in words[1:])


def rm_outside_tmp(seg):
    """(True, first target outside tmp or None) for an rm / rmdir / find -delete segment; (False, None) otherwise."""
    words = rm_words(seg)
    cmd = os.path.basename(words[0]) if words else ""
    if cmd in ("rm", "rmdir"):
        targets = rm_targets(words[1:])
    elif cmd == "find" and "-delete" in words:
        paths = []  # find [-H|-L|-P] path... expression: the paths end at the first expression word
        for w in words[1:]:
            if w in ("-H", "-L", "-P"):
                continue
            if w.startswith(("-", "(", "!")):
                break
            paths.append(w)
        targets = paths or ["."]
    else:
        return False, None
    for target in targets:
        if not _inside_tmp(target):
            return True, target
    return True, None


def _inside_tmp(target):
    prefixes = TMP_PREFIXES + ((os.environ["TMPDIR"].rstrip("/") + "/",) if os.environ.get("TMPDIR") else ())
    return any(target.startswith(p) and len(target) > len(p) for p in prefixes) and ".." not in target.split("/")


ASSIGN = re.compile(r"""(?:^|[;&|\n]\s*)(?:export\s+)?([A-Za-z_]\w*)=(?:"(%s)"|'(%s)'|(%s))(?=\s*(?:&&|;|\n|$))""" % (r"[\w./~:@%+=, -]+", r"[\w./~:@%+=, -]+", r"[\w./~:@%+=,-]+"))  # plain words only: ; & | newline or redirects in the value would split the pasted text into extra commands
COMPOUND = re.compile(r"\b(?:if|then|else|elif|fi|while|until|for|do|done|case|esac|select|function|readonly|trap|IFS)\b")
UNSAFE_AROUND = re.compile(r"\|\||\||&|[(){}`]|\b(?:eval|source|read|declare|typeset|local|integer|float|private|unset|export|exec|printf|mapfile|readarray|getopts|let)\b")


SPECIAL_VARS = {"PWD", "OLDPWD", "_", "IFS", "RANDOM", "SRANDOM", "SECONDS", "LINENO", "DIRSTACK", "FUNCNAME", "GROUPS", "HISTCMD",
                "KEYBOARD_HACK", "HISTCHARS", "HISTSIZE", "SAVEHIST", "MAILCHECK", "SHLVL", "LISTMAX", "ZSH_SUBSHELL",
                "PS1", "PROMPT", "PS2", "PROMPT2", "RPS1", "RPROMPT",
                "UID", "EUID", "PPID", "EPOCHSECONDS", "EPOCHREALTIME", "PIPESTATUS", "OPTIND", "OPTARG", "OPTERR", "SHELLOPTS", "STATUS",
                "USERNAME", "ERRNO", "ARGV", "ARGC", "GID", "EGID", "TTYIDLE", "COLUMNS", "LINES"}  # compared in upper case (zsh: status, pipestatus)  # the shell rewrites or locks these; BASH* is handled in _stable
SAFE_BETWEEN = re.compile(r"(?:[\w./~:@%+=,\- \t;\n]|&&)*")  # plain words and connectors only: no quotes, escapes, $, redirects


def _stable(command, m, use_at):
    """True when the assignment m is certain to have run, unchanged, when the text at use_at runs."""
    before = re.sub(r"\bexport\s+$", "", NO_OUTPUT.sub("", command[:m.start(1)]))  # the `export ` of this very assignment is not an unsafe word
    between = NO_OUTPUT.sub("", command[m.end():use_at])
    name = m.group(1)
    if name.upper() in SPECIAL_VARS or name.upper().startswith("BASH") or command[use_at - 1:use_at] == "'":
        return False  # rewritten by the shell itself / inside single quotes the $ is literal text
    own = re.sub(r"\$\{%s\}|\$%s\b" % (re.escape(name), re.escape(name)), "x", between)  # other uses of the same variable are plain words
    if not SAFE_BETWEEN.fullmatch(own):
        return False  # anything else between the assignment and the use (quotes, $X, p""rintf, eval) may rebind the name
    text = before + " " + between
    if COMPOUND.search(text) or "<<" in text or "#" in text or re.search(r"(?:^|[;&\n]\s*)\.\s", text):
        return False  # if / loops / heredocs / comments / dot-source: the assignment may not run, or may run again changed
    if re.search(r"""['"\\]""", before) or "\\" in between:  # quotes or escapes before the assignment: it may be text inside a string (\; or mixed quotes)
        return False
    if UNSAFE_AROUND.search(before.replace("&&", " ")) or UNSAFE_AROUND.search(between.replace("&&", " ")):
        return False
    if re.search(r"(?<![\w$])%s\b" % re.escape(m.group(1)), between, re.I):  # the name is rebound: S=..., unset S, read S, for S (any case: cdpath/CDPATH, manpath/MANPATH are tied in zsh)
        return False
    if "&&" in before:  # the assignment may be skipped (false && S=/tmp/a): only a chain of && up to the use is safe
        return not re.search(r"[;\n]", between)
    return True


def expand_assigned(command):
    """Replace $VAR / ${VAR} with the literal assigned earlier in the same command (S=/tmp/x; rm -rf $S/a), so the rm
    check judges the real path. Only when the assignment surely ran, unchanged, before the use; otherwise $VAR stays
    as written and the rm asks."""
    assigns = list(ASSIGN.finditer(command))
    if not assigns or not command.isascii():  # non-ASCII names: shells disagree on where a name ends, so never resolve
        return command
    names = "|".join(sorted({re.escape(m.group(1)) for m in assigns}, key=len, reverse=True))
    out, last = [], 0
    for use in re.finditer(r"\$\{(%s)\}|\$(%s)\b" % (names, names), command):
        name = use.group(1) or use.group(2)
        if use.group(2) and not re.match(r"""(?:$|[\s/;&".'])""", command[use.end():use.end() + 1]):
            continue  # zsh: $S[6,20], $S:h, $S:s/a/b/ change the value after the text was pasted
        prior = [m for m in assigns if m.group(1) == name and m.end() <= use.start()]
        if prior and _stable(command, prior[-1], use.start()):
            out += [command[last:use.start()], next(g for g in prior[-1].groups()[1:] if g is not None)]
            last = use.end()
    return "".join(out) + command[last:]


_STR = r"""(?:'{c}'|"{c}")"""  # one whole string: its content holds no quote, so quotes can never be mispaired
_C = r"""[^'"$`\\\n]*"""
_ARG = _STR.format(c=r"""(?!--o|--ext|--te)""" + _C)  # git accepts abbreviations: --out, --ext-d, --textc
_MOD = r"(?<![\w.])(?:subprocess|__import__\(" + _STR.format(c="subprocess") + r"\))"
READ_ONLY_GIT_CALL = re.compile(
    _MOD + r"\s*\.\s*(?:check_output|run|check_call|call)\(\s*\[\s*" + _STR.format(c="git")
    + r"(?:\s*,\s*" + _STR.format(c="-C") + r"\s*,\s*" + _STR.format(c=_C) + r")?"
    + r"\s*,\s*" + _STR.format(c="(?:show|ls-files|diff|log|status)") + r"(?:\s*,\s*" + _ARG + r")*\s*,?\s*\]"
    + r"(?:\s*,\s*(?:text|check|capture_output|encoding|stderr)\s*=\s*[\w.'\"/-]+)*\s*\)")
PLAIN_IMPORT = re.compile(r"(?m)^[ \t]*import[ \t]+(?![^\n]*\bas\b)[\w., \t]+$")
DYNAMIC_PYTHON = re.compile(r"__import__|importlib|getattr|\beval\b|\bexec\b|compile\(|globals|builtins")


def strip_read_only_git(command):
    """The command without inline-python calls that only run read-only git (list form, literal args, no shell) and without
    plain `import ...` lines, so RUNS_COMMANDS judges what is left. `from subprocess import x`, `as` aliases, shell=True,
    other programs, other git subcommands and dynamic imports stay in the text and still ask."""
    if "<<<" in command or re.search(r"""<<(?!-?[ \t]*(?:['"]|\\[^\n]))""", command):
        return command  # here-string or a heredoc delimiter that is not quoted ('E', "E", \E; a backslash before a newline is a line continuation, so unquoted): the shell still expands $(...) and backticks in the body
    stripped, n = READ_ONLY_GIT_CALL.subn("", command)
    if not n or DYNAMIC_PYTHON.search(stripped):  # a bare `import subprocess` alone still asks
        return command
    return PLAIN_IMPORT.sub("", stripped)


def tea_read_only(seg):
    words = seg.split()
    return words[:1] == ["tea"] and (words[1:2] in (["--version"], ["--help"], ["whoami"]) or words[2:3] in
                                     [[v] for v in TEA_READ_ONLY])


CONNECTOR = re.compile(r"&&|\|\||\|&|(?<![<>&|])&(?![>&])|[;|\n]")  # a lone & too, but not >&, &>, 2>&1


def _without_git_options(words):
    """`git` plus the words after its global options (git -C dir -c k=v push → git push), if it had any."""
    j = 1
    while j < len(words) and words[j].startswith("-"):
        j += 2 if words[j] in GIT_OPTS_WITH_VALUE else 1
    if j > 1:
        yield Seg(" ".join(["git"] + words[j:]))


def _part_segments(part):
    orig = shell_words(part)
    kept = []
    for k, w in enumerate(orig):
        # env assignments are not the command, but only in the prefix (wrappers, their flags, assignments): after the
        # command word `x=y` is an argument or an option value (git -c x=y push)
        in_prefix = wrapper_prefix([p for _, p in kept])
        split_text = bool(kept) and any(os.path.basename(p) == "env" for _, p in kept) and re.fullmatch(r"--split-string|-[iv0]*S", kept[-1][1]) and not (len(kept) > 1 and kept[-2][1] in WRAPPER_VALUE_OPTS) and re.search(r"\s", w)  # env -S 'FOO=1 git push': a command line, not an assignment
        if not (in_prefix and re.match(r"^\w+=", w) and not split_text):
            kept.append((k, w))
    words = [w for _, w in kept]
    # /usr/bin/git, /usr/bin/env: a wrapper or git named by path is judged by its name
    named = [os.path.basename(w) if "/" in w and os.path.basename(w) in WRAPPERS | {"git", "gh"} else w for w in words]
    # the real command is the first word, or follows wrappers: sudo git push, xargs git push, bash -c "git push"
    # (a "git push" that is only an argument, like echo "git push", is text and does not count)
    for i in range(len(words)):
        if not starts_command(named, i):
            continue
        seg = Seg(" ".join(named[i:i + 1] + words[i + 1:]))
        seg.words = orig[kept[i][0]:]  # an assignment after the command (`rm x=y`) is an argument
        yield seg
        if re.search(r"\s", words[i]):  # env -S 'rm x', sudo -s 'rm x': the word is a whole command line the wrapper splits
            try:
                inner = shlex.split(words[i]) + orig[kept[i][0] + 1:]
            except ValueError:
                inner = words[i].split() + orig[kept[i][0] + 1:]
            again = Seg(" ".join(inner))
            again.words = inner
            yield again
            if inner[:1] != [words[i]]:  # (a word shlex does not split, like one with a form feed, would loop)
                yield from _part_segments(shlex.join(inner))  # env -S 'FOO=1 git push', 'sudo git push': the text is a whole command line
            if inner and os.path.basename(inner[0]) == "git":  # env -S 'git -c k=v push': judge the option-less form too
                yield from _without_git_options(inner)
        if named[i] == "git":  # git --no-pager -C dir -c k=v push → git push
            yield from _without_git_options(words[i:])


def segments(command):
    # one entry per simple command: split on ; && || | & newlines, drop subshell parens and env assignments
    for part in re.split(CONNECTOR, command):
        yield from _part_segments(part)


def split_commands(command):
    """[(simple command text, connector after it)]: like segments() it splits on ; && || | & newline, but never inside
    quotes, so `rm "a;b"` stays one command."""
    parts, start, i, quote = [], 0, 0, None
    while i < len(command):
        c = command[i]
        if quote:
            if c == "\\" and quote == '"':
                i += 2
                continue
            quote = None if c == quote else quote
            i += 1
            continue
        if c == "\\":
            i += 2
        elif c in "'\"":
            quote, i = c, i + 1
        else:
            m = CONNECTOR.match(command, i)
            if m:
                parts.append((command[start:i], "|" if m.group() == "|&" else m.group()))
                i = start = m.end()
            else:
                i += 1
    parts.append((command[start:], ";"))
    return parts


def normalize(command):
    home = os.path.expanduser("~")
    command = re.sub(r"[\"']?\$\{?HOME\}?[\"']?", "~", command)
    return command.replace(home, "~")


def tokens(command):
    for word in re.split(r"[\s\"'`=<>|;&()]+", normalize(command)):
        word = word.lstrip("@")  # curl -d @file
        if word:
            yield word


def glob_hits_secret_file(name, policy):
    """A glob that matches a secret file name and also spells part of it (.env*, *.local.json); a bare * or .* does not."""
    concrete = [f.replace("*", "x") for f in policy["deny_files"]]
    chunks = [c for c in re.split(r"[*?\[\]]+", name) if c]
    return sum(map(len, chunks)) >= 3 and any(
        fnmatch.fnmatchcase(f, name) and all(c in f for c in chunks) for f in concrete)


def secret(command, policy):
    """('deny', word) for a secret named outright, ('ask', word) for a glob that could expand to one; a deny wins."""
    ask = None
    for word in tokens(command):
        name = os.path.basename(word)
        if any(fnmatch.fnmatchcase(name, f) for f in policy["deny_files"]):
            return "deny", word
        if any(word == d or word.startswith(d + "/") for d in policy["deny_home_dirs"]):
            return "deny", word
        if not ask and GLOB.search(word) and not re.fullmatch(r"\*\.\w+", name):  # *.json alone is too common to ask
            if (glob_hits_secret_file(name, policy) or word.startswith("~") and
                    any(fnmatch.fnmatchcase(d, "/".join(word.split("/")[:d.count("/") + 1]))
                        for d in policy["deny_home_dirs"])):
                ask = "ask", word
    return ask


def secret_after_cd(command, policy, cwd=None):
    """cd somewhere, then a relative name: judge the name from the folder the shell would be in (cd ~ && cat .ssh/x)."""
    cur = ask = None
    for part in re.split(r"&&|\|\||[;\n]", command):
        words = words_of(part)
        if words[:1] == ["cd"]:
            target = os.path.expanduser(normalize(words[1]) if len(words) > 1 else "~")
            cur = os.path.normpath(target if target.startswith("/") else os.path.join(cur or cwd or os.getcwd(), target))
            continue
        for word in tokens(part) if cur else ():
            if not word.startswith(("/", "~", "-", "$")):
                hit = secret(os.path.join(cur, word), policy)
                if hit and hit[0] == "deny":
                    return hit
                ask = ask or hit
    return ask


# every quote and backslash: deleting them flattens any depth of nested shells
QUOTING = re.compile(r"""\$?["']|\\\n?""")
# a `cd` in command position once the quotes are gone: the start of a part, or after -c, a keyword, a wrapper, VAR=x
CD_COMMAND = re.compile(r"(?:^|[({]|\s-[^\Wc]*c\w*\s|\b(?:eval|if|while|until|then|do|else|time|builtin|command)\s|^\s*\w+=\S*\s)\s*cd(?=\s+([^\s;&|)]+)|\s*$)")  # a lookahead: the target must not swallow the next cd's prefix
# a quoted value with spaces is one word (LANG="a b" cd ~): blanked for the cd search. Without . / ~ it names no secret; no
# `-` and a word end after the closing quote, so two unrelated quotes cannot swallow a `-c`
QUOTED_VALUE = re.compile(r"""(?<=\w=)(\\*["'])[\w :,@%+=]*\1(?![^\s;&|)"'\\])""")
ASSIGNMENT = re.compile(r"(?<![^\s({])\w+=[^\s({`]*\s+")  # A=1 B=2 cd ~: the cd is still in command position


def unquoted_deny(command, policy, cwd=None):
    """The word that names a secret once quotes and backslashes are deleted, else None. It only denies: text that merely
    looks like a glob or a cd never earns an ask here."""
    plain = normalize(QUOTING.sub("", command))
    hit = secret(plain, policy)
    if hit and hit[0] == "deny":
        return hit[1]
    cur, near = None, set()  # near: folders a cd reached that hold a secret folder (~, /Users, /) or are inside one
    secret_dirs = [os.path.join(os.path.expanduser(d), "") for d in policy["deny_home_dirs"]]
    for part in re.split(r"&&|\|\||[;\n]", normalize(QUOTING.sub("", QUOTED_VALUE.sub("x", command)))):
        for m in CD_COMMAND.finditer(ASSIGNMENT.sub("", part)):  # a part may hold several: (cd a) | bash -c 'cd b'
            cur = os.path.normpath(os.path.join(cur or cwd or os.getcwd(), os.path.expanduser(m.group(1) or "~")))
            here = os.path.join(cur, "")
            if any(d.startswith(here) or here.startswith(d) for d in secret_dirs):  # elsewhere no relative word is a secret
                near.add(cur)  # never forgotten: a later `cd` may be only text
        for word in tokens(part) if near else ():  # the words around the cd too
            if not word.startswith(("/", "~", "-", "$")):
                for folder in near:
                    hit = secret(os.path.join(folder, word), policy)
                    if hit and hit[0] == "deny":
                        return hit[1]
    return None


# read_only_commands: anything that could write or run what it was not asked to is refused before the list is consulted
READ_REFUSED = re.compile(r"""[>&`(){}]|\$['"]|<<""")
SED_PRINT = re.compile(r"""sed\s+-n\s+(['"]?)\d+(?:,\d+)?p\1(?:\s+[^\s'"$`\\-][^\s'"$`\\]*)+""")  # sed -n 5,9p file: no -i, no w command


def read_only(command, policy):
    """True when every simple command is on policy read_only_commands (or is `sed -n Np file`) and nothing in the text can
    write: redirections, background jobs, substitutions, heredocs, a leading VAR=x, --output / --pre. Fail closed: an empty
    or missing list, or anything unrecognised, is not a read."""
    patterns = policy.get("read_only_commands", [])
    plain = NO_OUTPUT.sub(" ", command)
    pieces = [p for p in (p.strip() for p in re.split(r"&&|\|\||[;|\n]", plain)) if p]
    if not pieces or not patterns:
        return False
    for piece in pieces:
        if READ_REFUSED.search(piece) or READ_OPTS.search(piece) or "$(" in piece:
            return False
        if not (SED_PRINT.fullmatch(piece) or any(fnmatch.fnmatchcase(piece, pat) for pat in patterns)):
            return False
    return True


# `python3 [-I -u -E -B -s -S] x.py`: the interpreter, its no-value flags and the one script that runs. -m, -c, -W x, -X x and
# any other option do not match, so they keep the old check (every path in the line counts).
RUN_SCRIPT = re.compile(r"""((?:^|[;&|\n(]\s*)python3?(?:\s+-[IuEBsS]+)*)\s+(\S+\.py)(?=\s|$|[;&|)])""")
SETUP_SCRIPTS = {"install.py", "install.sh"}  # the installer: running it is the change


def run_script_ok(path):
    """The script a plain `python3 x.py` runs is not itself a write: true unless it is the installer or under build/."""
    return os.path.basename(path) not in SETUP_SCRIPTS and "/build/" not in "/" + path.lstrip("./")


def protected_patterns(policy):
    home = os.path.expanduser("~")
    return [p.replace("{{AI_SETUP}}", ROOT).replace("~", home, 1) for p in policy.get("protected_paths", [])]


def protected(command, policy, cwd=None):
    """A protected path (the setup's own rules) that the command writes to: the live installer, or what the word scan finds
    unless the whole line is understood and none of its targets is one."""
    cwd = cwd or os.getcwd()
    script = live_installer(command, policy, cwd)
    if script:
        return script
    word = scan_protected(command, policy, cwd)
    return None if word is None or writes_elsewhere(command, policy, cwd) else word


def scan_protected(command, policy, cwd):
    """A protected path anywhere in a command that looks like it writes: the two are not linked, so it can be a false alarm."""
    if read_only(command, policy):  # cat / grep / git diff / sed -n Np: the words rm, cp, tee in their text are not writes
        return None
    plain = NO_OUTPUT.sub("", command)
    inline = INLINE_CODE.search(command) or re.search(r"\b(?:python3?|node|ruby)\s+(?:-\S+\s+)*-[ce]\b", command)
    if inline:  # judge the code by what it calls, and the shell around it by WRITES (its text holds > and the like)
        shell = re.sub(r"""(?s)-[ce]\s+(["']).*?(?<!\\)\1|<<-?\s*['"]?(\w+)['"]?\n.*?\n\2\b""", " ", plain)
        if not (CODE_WRITES.search(command) or WRITES.search(shell)):
            return None
    elif not WRITES.search(plain):
        return None
    patterns = protected_patterns(policy)
    in_setup = cwd == ROOT or cwd.startswith(ROOT + "/")
    # a relative path only counts inside ai-setup (cwd there, or the command names the folder): not any ./tests
    relative = ["*" + os.path.relpath(p, ROOT) for p in patterns if p.startswith(ROOT + "/")] \
        if not in_setup and os.path.basename(ROOT) in command else []
    for word in tokens(RUN_SCRIPT.sub(lambda m: m.group(1) + " " if run_script_ok(m.group(2)) else m.group(0), command)):
        full = os.path.expanduser(word)
        if in_setup and not os.path.isabs(full):
            full = os.path.normpath(os.path.join(cwd, full))
        # normalize() turned the home inside the word into ~, also in the middle of an aliased spelling
        spellings = [full] + (_same_file_names(full.replace("~", os.path.expanduser("~")), patterns) if _aliased(full) else [])
        for candidate in (c for name in spellings for c in (name, name.rstrip("/") + "/x")):
            if any(fnmatch.fnmatchcase(candidate, p) for p in patterns + relative):
                return word
    return None


ALIASED = ("/system/volumes/", "/.vol/", "/.nofollow/", "/.resolve/")  # macOS reaches the same files through these too


def _aliased(path):
    return path.startswith("/") and ("/" + path.lstrip("/")).lower().startswith(ALIASED)


def _same_file_names(path, patterns):
    """`path` spelled under ROOT or a protected file or folder, for each of itself and its ancestors that is that very one."""
    anchors = {}
    for pattern in [ROOT] + patterns:
        parts = pattern.split("/")
        literal = "/".join(parts[:next((n for n, part in enumerate(parts) if GLOB.search(part)), len(parts))])
        try:
            found = os.stat(literal)
            anchors[found.st_dev, found.st_ino] = literal
        except (OSError, ValueError):
            pass
    names, head, rest = [], os.path.realpath(path), ""
    while head != os.path.dirname(head):
        try:
            found = os.stat(head)
            anchor = anchors.get((found.st_dev, found.st_ino))
            if anchor:
                names.append(os.path.join(anchor, rest).rstrip("/"))
        except (OSError, ValueError):
            pass
        head, rest = os.path.dirname(head), os.path.join(os.path.basename(head), rest).rstrip("/")
    return names


def reaches(path, patterns):
    """True when the absolute path is a protected file or a folder that holds one, as written, with links resolved or by
    file identity, ignoring letter case (macOS does). An aliased spelling is not understood, so it counts too."""
    if _aliased(path):
        return True
    patterns = patterns + [os.path.join(os.path.realpath(os.path.dirname(p)), os.path.basename(p)) for p in patterns]
    for form in (f.lower() for f in [os.path.normpath(path), os.path.realpath(path)] + _same_file_names(path, patterns)):
        parts = form.rstrip("/").split("/")  # "/" holds everything
        for pattern in (p.lower() for p in patterns):
            if (fnmatch.fnmatchcase(form, pattern) or fnmatch.fnmatchcase(form + "/x", pattern)
                    or len(parts) < len(pattern.split("/")) and all(map(fnmatch.fnmatchcase, parts, pattern.split("/")))):
                return True
    return False


INSTALLERS = ("install.py", "install.sh")


def _scripts_of(words):
    """The script a simple command runs: the command itself, or what source, a shell or python is given. When an option
    of a shell hides which argument that is, every argument left."""
    name = os.path.basename(words[0]) if words else ""
    rest = words[1:]
    if name in ("source", "."):
        return rest[:1]
    if name in ("bash", "sh", "zsh"):
        while rest and len(rest[0]) > 1 and rest[0][0] in "-+":
            option = rest.pop(0)
            if option == "--":
                break
            if re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", option):
                return []  # the code is a string: its words are judged as commands of their own
            if re.fullmatch(r"[-+][A-Za-z]*[oO]", option) and rest and "$" not in rest[0]:
                rest = rest[1:]  # the value of the option
            elif not re.fullmatch(r"[-+][A-Za-np-zNP-Z]+", option):
                return rest  # a long option, or a value that may not be where it seems
        return rest if rest and "$" in rest[0] and "/" not in rest[0] else rest[:1]  # a bare $VAR may be empty
    if not re.fullmatch(r"python[\d.]*", name):
        return words[:1]
    while rest and len(rest[0]) > 1 and rest[0].startswith("-"):
        bundled = re.fullmatch(r"-[^-cmWX]*([cmWX])(.*)", rest.pop(0))  # -Bm x, -BXdev: c, m, W and X take the rest or the next word
        if bundled:
            flag, value = bundled.groups()
            value = value or (rest.pop(0) if rest else "")
            if flag == "c":
                return []
            if flag == "m":
                return [value + ".py"] if value else []
    return rest[:1]


def _dry_run(args):
    """--dry-run is an argument of this command for sure: not a redirect target, a comment or behind a variable."""
    for word in args:
        if word == "--dry-run":
            return True
        if not NO_OUTPUT.fullmatch(word) and (word.startswith("#") or re.search(r"[$<>]", word)):
            break
    return False


TEXT_COMMANDS = {"cat", "cd", "echo", "egrep", "fgrep", "grep", "head", "ls", "rg", "tail", "wc"}  # they run none of their arguments
TEXT_GIT = {"commit", "diff", "log", "show", "status"}


def _only_takes_text(command):
    """True when the shell reads the line as _parse does and no command on it can run one of its arguments, so a split that
    ignores quotes finds nothing that runs."""
    commands = _parse(command)
    if commands is None:  # a comment, a heredoc, a substitution, a backslash outside quotes...
        return False
    for _, words, redirects in commands:
        raw = ["".join(t for _, t in w) for w in words]
        if not raw or not (raw[0] in TEXT_COMMANDS or raw[0] == "git" and raw[1:2] and raw[1] in TEXT_GIT):
            return False
        if any(kind == "double" and "$(" in t for w in words + [w for _, w in redirects] for kind, t in w):
            return False
    return True


def _substitution_end(text, start):
    """Where the backtick or `$( )` that opens at `start` ends, or None when it does not."""
    if text[start] == "`":
        i = start + 1
        while i < len(text) and text[i] != "`":
            i += 2 if text[i] == "\\" else 1
        return i + 1 if i < len(text) else None
    i, depth, quote = start + 2, 1, None
    while i < len(text) and depth:
        c = text[i]
        if c == "\\" and quote != "'":
            i += 1
        elif quote:
            quote = None if c == quote else quote
        elif c in "'\"":
            quote = c
        else:
            depth += (c == "(") - (c == ")")
        i += 1
    if depth:
        return None
    # the `)` of a case pattern or of a comment closes nothing: unsure, so the substitution runs to the last one
    return text.rfind(")") + 1 if re.search(r"\bcase\b|#", text[start:i]) else i


def _hide_substitutions(text, quotes, bodies):
    """`text` with each substitution replaced by a variable, so a path built on one stays one word: `$(pwd)/x` -> `$__sub/x`.
    What each one holds is added to `bodies`. `quotes`: leave what single quotes hold. A comment can mislead that reading,
    so live_installer takes both."""
    out, last, i, quote = [], 0, 0, None
    while i < len(text):
        c = text[i]
        opens = quote != "'" and (c == "`" or text.startswith("$(", i))
        end = _substitution_end(text, i) if opens else None
        if end:
            bodies.append(text[i + (1 if c == "`" else 2):end - 1])
            out += [text[last:i], "$__sub"]
            i = last = end
            continue
        if c == "\\" and quote != "'":
            i += 1
        elif c == quote:
            quote = None
        elif quotes and not quote and c in "'\"":
            quote = c
        i += 1
    return "".join(out) + text[last:]


def live_installer(command, policy, cwd):
    """The live install.py / install.sh that the command runs without --dry-run (in that same simple command), or None.
    Running it changes the live setup, so it asks inside the sandbox too. A relative script in a folder that cannot be
    followed counts when the session or the command is about the setup."""
    text, inner = split_code(command)  # without the heredoc bodies that are only text
    patterns = protected_patterns(policy)
    about_setup = cwd == ROOT or cwd.startswith(ROOT + "/") or os.path.basename(ROOT) in command

    def clean(part):
        # a syntax check runs nothing. Only a whole plain word goes with it: taking a quote would move where a string ends
        part = re.sub(r"""(?<![\w./-])(?:bash|sh|zsh)[ \t]+-n[ \t]+(?![-+])[^\s;&|<>()`'"\\]+(?=[\s;&|<>)]|$)""", " ", part)
        return expand_assigned(part)

    parts, todo = [], [text, *inner]
    for whole in todo:  # grows: what a substitution holds is judged on its own, however deep
        bodies = []
        aware, blind = _hide_substitutions(whole, True, bodies), _hide_substitutions(whole, False, [])  # blind: a copy only, what it finds does not run
        todo += [body for body in dict.fromkeys(bodies) if body not in todo]
        # the hidden copies are extra passes, never instead of the text: they can only add an ask
        first = clean(whole)
        # with its substitutions judged apart, a line that only takes text needs no guesses (no comment or case to misread)
        parts.append((first, _only_takes_text(first) or not re.search(r"#|\bcase\b|\$['{]", whole) and _only_takes_text(clean(aware))))
        parts += [(copy, _only_takes_text(copy)) for copy in map(clean, (aware, blind)) if copy != first]
    for part, text_only in parts:
        for seg, here in segments_in(part, cwd):
            if text_only and not seg.real:
                continue  # guessed from a quoted argument
            words = seg.words or shell_words(str(seg))
            for script in _scripts_of(words):
                if os.path.basename(script).lower() not in INSTALLERS or _dry_run(words[1:]):
                    continue
                path = os.path.expanduser(normalize(script))
                if "$" in path or here is None and not os.path.isabs(path):
                    if about_setup:
                        return script
                elif reaches(os.path.join(here or "/", path), patterns):
                    return script
    return None


# What writes_elsewhere understands of a shell line. Anything the tokens do not cover (a backslash, a backtick, `$(`,
# parentheses, braces, a lone `&`, `>&file`) makes the whole line not understood.
SHELL_TOKEN = re.compile(r"""(?P<space>[ \t]+)|(?P<op>&&|\|\||[;|\n])|(?P<redirect>[012]?>&[012](?![^\s;|&<>])|[012]?>>?|<)|"""
                         r"""(?P<single>'[^']*')|(?P<double>"[^"`\\]*")|(?P<var>\$(?:\w+|\{\w+\}))|(?P<plain>[^\s'"`\\$&|;<>(){}]+)""")
SHELL_VAR = re.compile(r"\$(?:(\w+)|\{(\w+)\})?")
SED_SCRIPT = re.compile(r"""(?:\d+(?:,\d+)?)?(?:s([/|#,:])(?:\\.|(?!\1)[^\\\n])*\1(?:\\.|(?!\1)[^\\\n])*\1[gIip0-9]*|[dp])""")  # no w, no e
CHMOD_MODE = re.compile(r"[0-7]{3,4}|[ugoa]*[-+=][rwxXst]*(?:,[ugoa]*[-+=][rwxXst]*)*")
# a printf format that only copies text: zsh reads the argument of a numeric conversion as math, and that can run $( )
PRINTF_TEXT = re.compile(r"(?:[^%\\*]|%%|%s|\\[nt])*")
WRITER_FLAGS = {"cp": "-[afinprRv]+", "mv": "-[finv]+", "rm": "-[dfrRv]+", "tee": "-[ai]+", "touch": "-[acm]+", "mkdir": "-[pv]+"}


def _parse(command):
    """[[connector before, words, redirects]] of a plain command line, or None. A word is the list of its (kind, text) tokens."""
    commands, pos, word, pending = [[None, [], []]], 0, None, None
    while pos < len(command):
        m = SHELL_TOKEN.match(command, pos)
        if not m:
            return None
        pos, kind, text = m.end(), m.lastgroup, m.group()
        current = commands[-1]
        if kind in ("space", "op", "redirect"):
            if kind == "redirect" and word and (text[0].isdigit() or all(t.isdigit() for _, t in word)):
                return None  # which digits are the file descriptor is not certain
            word = None
            if kind == "space":
                continue
            if pending:
                return None  # a redirect with no target
            if kind == "redirect":
                if "&" not in text:
                    pending = text
            elif current[1] or current[2]:
                commands.append([text, [], []])
            elif text != "\n":
                return None
            continue
        if kind == "var" and not text.endswith("}") and command[pos:pos + 1] not in ("", " ", "\t", "\n", "/", ".", '"', "'", ";", "&", "|", "<", ">"):
            return None  # zsh: $S[1] and $S:h change the value
        if word is None:
            if kind == "plain" and text[0] in "#!=^":
                return None
            word = []
            if pending:
                current[2].append((pending, word))
                pending = None
            else:
                current[1].append(word)
        word.append((kind, text))
    return None if pending else [c for c in commands if c[1] or c[2]]


def _expand(word, known):
    """(value, unquoted glob, built on $TMPDIR) of a parsed word, or None when a variable in it is not known (only HOME,
    TMPDIR and literals set earlier on the line are) or, unquoted, the shell may drop the word, split it or expand it."""
    value, glob, tmp = "", False, False
    for n, (kind, text) in enumerate(word):
        if kind in ("var", "double"):
            text = text[1:-1] if kind == "double" else text
            out, last = "", 0
            for use in SHELL_VAR.finditer(text):
                name = use.group(1) or use.group(2)
                follows = text[use.end():use.end() + 1]
                if not name or use.group(1) and follows not in ("", " ", "/", "."):
                    return None
                if name == "HOME":
                    found = os.path.expanduser("~")
                elif name == "TMPDIR":
                    found, tmp = (os.environ.get("TMPDIR") or "/tmp").rstrip("/"), True
                elif name in known:
                    found, was_tmp = known[name]
                    tmp = tmp or was_tmp
                else:
                    return None
                out, last = out + text[last:use.start()] + found, use.end()
            if kind == "var" and re.search(r"[\s*?\[]", out + text[last:]):
                return None
            value += out + text[last:]
        elif kind == "single":
            value += text[1:-1]
        else:
            glob = glob or bool(GLOB.search(text))
            if n == 0 and text.startswith("~"):
                if not (text.startswith("~/") or text == "~" and len(word) == 1):
                    return None
                text = os.path.expanduser("~") + text[1:]
            value += text
    if not value and all(kind == "var" for kind, _ in word):
        return None  # an unquoted empty variable is no argument at all
    return value, glob, tmp


def _writer_targets(name, args, here):
    """The paths a plain cp, mv, tee, touch, mkdir, chmod, rm or sed -i changes, or None when its shape is not understood.
    args are (value, glob, tmp)."""
    if any(glob for _, glob, _ in args):
        return None
    if name == "sed":
        rest, scripts, suffix, inplace = list(args), [], "", False
        while rest and rest[0][0].startswith("-"):
            flag = rest.pop(0)[0]
            if flag == "-i":  # BSD (macOS) takes the next argument as the backup suffix, whatever it is
                inplace = True
                if rest and re.fullmatch(r"(?:\.\w+)?", rest[0][0]):
                    suffix = rest.pop(0)[0]
                elif not rest or rest[0][0] != "-e":
                    return None
            elif re.fullmatch(r"-i\.\w+", flag):
                inplace, suffix = True, flag[2:]
            elif flag == "-e" and rest:
                scripts.append(rest.pop(0))
            else:
                return None
        if not scripts:
            scripts, rest = rest[:1], rest[1:]
        if not (inplace and scripts and rest) or not all(SED_SCRIPT.fullmatch(s) for s, _, _ in scripts):
            return None
        return None if any(v.startswith("-") for v, _, _ in rest) else rest + [(v + suffix, g, t) for v, g, t in rest if suffix]
    if name == "chmod":
        rest = list(args)
        while rest and re.fullmatch(r"-[Rfv]+", rest[0][0]):
            rest.pop(0)
        if len(rest) < 2 or not CHMOD_MODE.fullmatch(rest[0][0]) or any(v.startswith("-") for v, _, _ in rest[1:]):
            return None
        return rest[1:]
    operands, recursive, options = [], False, True
    for arg in args:
        if options and arg[0] == "--":
            options = False
        elif options and arg[0].startswith("-"):
            if not re.fullmatch(WRITER_FLAGS[name], arg[0]):
                return None
            recursive = recursive or name == "cp" and bool(set("arR") & set(arg[0]))
        else:
            operands.append(arg)
    if name not in ("cp", "mv"):
        return operands
    if len(operands) < 2:
        return None
    sources, dest = operands[:-1], operands[-1]
    if recursive and any(os.path.islink(os.path.join(here, v)) for v, _, _ in sources):
        return None  # the copy would be a second link to the same place
    targets = [dest] + (sources if name == "mv" else [])
    if os.path.isdir(os.path.join(here, dest[0])):  # a file lands inside (and may follow a link that is already there)
        inside = [(os.path.join(dest[0], os.path.basename(v.rstrip("/"))), False, dest[2]) for v, _, _ in sources]
        targets = inside + (targets if name == "mv" or recursive else [])  # a recursive copy of `dir/` fills the folder itself
    return targets


def _dry_run_checkout(values, here):
    """The folder of a copy of ai-setup other than the live one, when the command is its installer with --dry-run."""
    if len(values) > 1 and re.fullmatch(r"python3?|bash|sh|zsh", values[0]):
        flags = r"-[IuEBsS]+" if values[0].startswith("python") else r"-[IuEBS]+"  # a shell with -s runs stdin, not the file
        values = values[1:]
        while values and re.fullmatch(flags, values[0]):
            values = values[1:]
    if not values or os.path.basename(values[0]) not in INSTALLERS:
        return None
    if "--dry-run" not in values[1:] or any("/" in v or v.startswith("~") for v in values[1:]):
        return None
    folder = os.path.dirname(os.path.realpath(os.path.join(here, values[0])))
    if folder.lower() == os.path.realpath(ROOT).lower() or not os.path.isfile(os.path.join(folder, "core", "guard", "guard.py")):
        return None
    return folder


PY_HEREDOC = re.compile(r"python3 -I - <<'([A-Za-z_][A-Za-z0-9_]*)'", re.ASCII)
PY_BLOCK = "\x01"  # stands for a heredoc's code on its command line: the command itself may hold no control character


def _split_heredocs(command):
    """(command lines without heredoc bodies, the python code blocks in order), read once from the top, so a heredoc line
    inside a body is text and a body cannot swallow a command. Only `cat >[>] file <<'E'`, `tee [-a] file <<'E'` and
    `python3 -I - <<'E'`, alone on their line. None when a body does not end or the line may be inside a quoted string."""
    lines, kept, codes, i = command.split("\n"), [], [], 0
    while i < len(lines):
        data, code = FILE_HEREDOC.fullmatch(lines[i]), PY_HEREDOC.fullmatch(lines[i])
        if not (data or code):
            kept.append(lines[i])
            i += 1
            continue
        word = data.group(2) if data else code.group(1)
        if word not in lines[i + 1:] or _plain_shell("\n".join(kept)) is None:
            return None
        end = lines.index(word, i + 1)
        if code:
            codes.append("\n".join(lines[i + 1:end]))
        kept.append(lines[i][:lines[i].index("<<")] + (PY_BLOCK if code else ""))
        i = end + 1
    return "\n".join(kept), codes


# What inline code may import, and what it may name in each module: enough to read files and print about them
INLINE_IMPORTS = {
    "ast": {"parse", "walk", "FunctionDef", "ClassDef"},
    "collections": {"Counter", "defaultdict"},
    "datetime": {"date", "datetime", "timedelta"},
    "json": {"load", "loads", "dumps"},
    "os": {"environ", "listdir", "path.basename", "path.dirname", "path.exists", "path.expanduser", "path.isdir", "path.isfile", "path.join"},
    "re": {"search", "match", "findall", "finditer", "split", "sub"},
}
INLINE_BUILTINS = {"abs", "all", "any", "dict", "enumerate", "float", "int", "isinstance", "len", "list", "max", "min", "open", "print",
                   "range", "repr", "reversed", "round", "set", "sorted", "str", "sum", "tuple", "zip"}


# the syntax a script that reads and prints needs. Anything else (match, class, def, decorators, lambda, walrus, yield, try,
# global...) is refused: some of it reads attributes or binds names with no node that the checks below look at
READING_NODES = (ast.Module, ast.Import, ast.alias, ast.Expr, ast.Assign, ast.AugAssign, ast.For, ast.If, ast.With, ast.withitem,
                 ast.Continue, ast.Break, ast.Pass, ast.Name, ast.Constant, ast.Attribute, ast.Subscript, ast.Slice, ast.Starred,
                 ast.Call, ast.keyword, ast.BoolOp, ast.BinOp, ast.UnaryOp, ast.Compare, ast.IfExp, ast.Tuple, ast.List, ast.Set,
                 ast.Dict, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.comprehension, ast.JoinedStr,
                 ast.FormattedValue, ast.expr_context, ast.boolop, ast.operator, ast.unaryop, ast.cmpop)


FRAME_PREFIXES = ("_", "f_", "gi_", "cr_", "ag_", "tb_", "co_")


def reading_code(code):
    """True when python code can only read: only READING_NODES, every name is its own, a listed builtin or a listed part of a
    listed module, every `with` is an open() and every open() is a plain read. Anything else, a syntax error included, is False."""
    if CODE_WRITES.search(code) or RUNS_COMMANDS.search(code) or DYNAMIC_PYTHON.search(code):
        return False
    try:
        nodes = list(ast.walk(ast.parse(code)))
    except (SyntaxError, ValueError, RecursionError):
        return False
    parent = {child: node for node in nodes for child in ast.iter_child_nodes(node)}
    modules, own = set(), set()
    for node in nodes:
        if not isinstance(node, READING_NODES) or isinstance(node, ast.withitem) and not (
                isinstance(node.context_expr, ast.Call) and getattr(node.context_expr.func, "id", None) == "open"):
            return False
        if isinstance(node, ast.Import):
            if any(a.asname or a.name not in INLINE_IMPORTS for a in node.names):
                return False
            modules.update(a.name for a in node.names)
        elif isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            own.add(node.id)
    for node in nodes:
        if isinstance(node, ast.Attribute) and (node.attr.startswith(FRAME_PREFIXES) or node.attr == "open"
                                                or not isinstance(node.ctx, ast.Load)):
            return False  # dunders, and frames: they lead to every name of the module. Attributes are only read
        if not (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)):
            continue
        name, up = node.id, parent[node]
        if name == "open":  # only called, with one positional argument and a literal read mode
            if not (isinstance(up, ast.Call) and up.func is node and len(up.args) <= 1
                    and not any(isinstance(a, ast.Starred) for a in up.args)
                    and all(k.arg in ("encoding", "errors", "newline") or k.arg == "mode" and isinstance(k.value, ast.Constant)
                            and k.value.value in ("r", "rt", "rb") for k in up.keywords)):
                return False
        elif name in modules:  # never bare (m = os): the dotted name must reach a listed part
            dotted = ""
            while dotted not in INLINE_IMPORTS[name]:
                if not (isinstance(up, ast.Attribute) and up.value is node):
                    return False
                dotted, node, up = f"{dotted}.{up.attr}".lstrip("."), up, parent[up]
        elif name.startswith("__") or name not in INLINE_BUILTINS and (hasattr(builtins, name) or name not in own):
            return False
    return True


def writes_elsewhere(command, policy, cwd):
    """True only when the whole line is understood and nothing it writes to is protected. Every command must be read-only,
    or a plain cd, assignment, writer, reading inline python or dry run of a copy's installer, run in a folder that is known.
    When in doubt: False, and the word scan decides."""
    if plain_comment_heredoc(command) != command:
        return True  # `gh pr|issue comment N <<'E'`: the body is text for gh
    if any((c < " " and c not in "\n\t") or c == "\x7f" for c in command):
        return False
    split = _split_heredocs(command)
    if split is None:
        return False
    text, blocks = split
    commands = _parse(text)
    if not commands:
        return False
    patterns = protected_patterns(policy)
    reads = policy.get("read_only_commands", [])
    here, maybe, known = os.path.normpath(cwd), False, {}
    dry_runs, written, writers = [], [], False
    codes, copies = [], []  # inline python on the line; folders that a cp -r or mv fills, maybe with links

    def elsewhere(target):
        value, glob, tmp = target
        parts = value.split("/")
        full = os.path.join(here, value)
        real = os.path.realpath(full)
        if (not value or glob or "~" in value or tmp and ".." in parts or ".git" in (p.lower() for p in parts)
                or reaches(full, patterns) or any(real.lower().startswith(c.lower() + "/") for c in copies)):
            return False  # inside a copy made on this line, a link that is not there yet may lead anywhere
        written.append(real)
        return True

    for n, (before, words, redirects) in enumerate(commands):
        after = commands[n + 1][0] if n + 1 < len(commands) else None
        args = [_expand(w, known) for w in words]
        targets = [(op, _expand(w, known)) for op, w in redirects]
        if not args or None in args or any(t is None for _, t in targets) or maybe and before != "&&":
            return False
        values = [a[0] for a in args]
        raw = ["".join(t for _, t in w) for w in words]
        assigned = re.match(r"([A-Za-z_]\w{0,2})=", raw[0])
        if assigned:  # S=/literal, alone and certain to run in this shell; a short name, so never PATH, HOME or TMPDIR
            name, value = assigned.group(1), values[0][assigned.end():]
            if (len(words) > 1 or redirects or before not in (None, ";", "\n") or after in ("|", "||")
                    or name.upper() in SPECIAL_VARS | {"ENV"} or not re.fullmatch(r"[\w./:@%+=,-]*", value)):
                return False
            known[name] = value, args[0][2]
            continue
        if raw[0] != values[0] and "/" not in values[0]:
            return False  # a quoted or built command name (a ~ or $VAR path to a copy's installer is judged below)
        if not all(elsewhere(t) for op, t in targets if op != "<"):
            return False
        name = values[0]
        if name == "cd":
            # a `~` left after expansion was quoted: the shell takes it as a name, _cd_target would take it as home
            nxt = _cd_target(values, here, "") if len(args) == 2 and not args[1][1] and "~" not in values[1] else None
            if nxt is None or redirects or before in ("|", "||") or after in ("|", "||"):
                return False
            here, maybe = nxt, maybe or writers or before == "&&"  # a writer before it may have taken the folder away
            continue
        text = " ".join(raw)
        if values[:2] == ["python3", "-I"] and values[2:3] in (["-"], ["-c"]):  # with its heredoc, or one quoted string and no $
            if before != "|" and values[2:] == ["-", PY_BLOCK]:
                code = blocks.pop(0)
                alone = f"python3 -I - <<'E'\n{code}\nE"
            elif (before != "|" and len(words) == 4 and values[2] == "-c" and len(words[3]) == 1
                    and words[3][0][0] in ("single", "double") and (words[3][0][0] == "single" or "$" not in raw[3])
                    and not any(op == "<" for op, _ in targets)):
                code, alone = values[3], text
            else:
                return False
            if not reading_code(code) or scan_protected(alone, policy, here):
                return False
            codes.append(code)
        elif (SED_PRINT.fullmatch(text) or name != "sed" and (any(fnmatch.fnmatchcase(text, p) for p in reads)
                                                              or name in ("printf", "cut") and reads)):
            if name == "cut" and not all(re.match(r"-[cdf]", v) for v in values[1:] if v.startswith("-")):
                return False
            if any(re.match(r"--(?:o|pre|ext|te|hostname)", v) and v != "--oneline" for v in values):  # options that write or run
                return False
            if name == "printf" and not (len(args) > 1 and not args[1][1] and not values[1].startswith("-")
                                         and PRINTF_TEXT.fullmatch(values[1])):
                return False
        elif name in WRITER_FLAGS or name in ("chmod", "sed"):
            found = None if before == "|" else _writer_targets(name, args[1:], here)
            if found is None or not all(elsewhere(t) for t in found):
                return False
            writers = True
            if name == "mv" or name == "cp" and any(re.fullmatch(r"-\w*[arR]\w*", v) for v in values[1:]):
                copies.append(os.path.realpath(os.path.join(here, values[-1])))
        else:
            folder = _dry_run_checkout(values, here)
            if folder is None or before == "|":
                return False
            dry_runs.append(folder)
    for code in codes:  # it must not name, import or run what the line writes
        for path in (w for w in written if not w.startswith("/dev/")):
            if path.endswith((".py", ".pyc", ".pth", ".so")) or re.search(rf"(?<![\w.-]){re.escape(os.path.basename(path))}(?![\w-])", code):
                return False
    # a copy's installer runs code from its folder: nothing else on the line may have changed it
    return not dry_runs or not (writers or any(w.startswith(f + "/") for f in dry_runs for w in written))


def review_write(command, policy):
    """The first path under <dev_root>/reviews/ that the command writes to (a redirection, cp / mv / tee target...): reports
    are written by sub-review only. Inline code is judged by the paths it names. A relative path after a cd is not followed."""
    reviews = os.path.join(os.path.expanduser(layers.dev_root(policy)), "reviews") + "/"
    inside = lambda word: os.path.normpath(os.path.expanduser(normalize(word))).startswith(reviews.rstrip("/") + "/")
    for seg in segments(command):
        for word in write_targets(seg):
            if inside(word):
                return word
    if CODE_WRITES.search(command):
        return next((w for w in tokens(command) if inside(w)), None)
    return None


def exists(directory, ref):
    return review_report.git(directory, "show-ref", "--verify", "-q", ref) is not None


def default_branch(directory):
    """origin/HEAD, else init.defaultBranch, else main / master: whichever exists first; None = no default, the gate is off."""
    ref = review_report.git(directory, "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD")
    if ref:
        return ref.partition("/")[2] or ref
    configured = review_report.git(directory, "config", "init.defaultBranch")
    return next((b for b in ([configured] if configured else []) + ["main", "master"] if exists(directory, "refs/heads/" + b)), None)


def check_report(directory, policy, branch, head, no_review, rule="merge-reviewed"):
    """deny / ask for merging `branch` (at commit `head`) by what its review report says."""
    repo = review_report.repo_name(directory)
    if not repo:
        return "ask", "could not check the review report (git too old or not a repo?): confirm the merge", "merge-unchecked"
    shown = normalize(review_report.report_path(layers.dev_root(policy), repo, branch))
    path = os.path.expanduser(shown)
    try:
        with open(path) as f:
            report = review_report.parse(f.read())
    except OSError:
        problem, report = f"no review report for '{branch}' at {shown}: run sub-review (or /code-review) on the branch first", None
    if report:
        fresh = bool(head and report["commit"] and len(report["commit"]) >= 7 and head.startswith(report["commit"]))
        if not fresh and report["tree"] and head:
            fresh = review_report.git(directory, "rev-parse", "--verify", "-q", head + "^{tree}") == report["tree"]
        problem = None if fresh else (f"review report is stale: it reviewed {report['commit'][:7] or 'no commit'}, "
                                      f"'{branch}' is at {(head or '?')[:7]}; run sub-review again ({shown})")
    if problem and no_review:
        return "ask", f"merging WITHOUT a review report (AI_SETUP_NO_REVIEW=1): {problem}", "merge-without-review"
    if problem:
        return "deny", problem, "merge-gate"
    return "ask", f"'{branch}' has a review report, verdict {report['verdict'] or '?'} [report: {shown}]: confirm the merge", rule


def gh_pr_info(arg, directory, with_repo=False):
    """headRefName / headRefOid / baseRefName of the PR `gh pr merge` would merge, or None when gh cannot say.
    with_repo adds headRepository / headRepositoryOwner (which repo the head branch lives in)."""
    cmd = ["gh", "pr", "view"] + ([arg] if arg else []) + ["--json", "headRefName,headRefOid,baseRefName" + (",headRepository,headRepositoryOwner" if with_repo else "")]
    key, timeout = ("view", arg, directory, with_repo), 5
    if BUDGET:  # autonomous mode: one deadline for every gh call, and a PR is looked up once
        if key in BUDGET.cache:
            return BUDGET.cache[key]
        timeout = min(5, BUDGET.left())
        if timeout < MIN_LEFT:
            return None
    try:
        run = subprocess.run(cmd, cwd=directory, capture_output=True, text=True, timeout=timeout)
        info = json.loads(run.stdout) if run.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, ValueError):
        info = None
    info = info if isinstance(info, dict) and {"headRefName", "headRefOid", "baseRefName"} <= set(info) else None
    if BUDGET:
        BUDGET.cache[key] = info
    return info


def positional(args, with_value):
    """Arguments that are not options (or the values of options that take one)."""
    found, k = [], 0
    while k < len(args):
        if args[k] in with_value:
            k += 2
        elif args[k].startswith("-") and args[k] != "-":
            k += 1
        else:
            found.append(args[k])
            k += 1
    return found


def gate_git_merge(directory, args, current, no_review, policy):
    """Items for one `git merge` run in `directory`; none when the gate does not apply."""
    default = default_branch(directory)
    current = current or review_report.git(directory, "symbolic-ref", "-q", "--short", "HEAD")
    if not default or current != default or {"--abort", "--continue", "--quit", "--skip"} & set(args):
        return []
    specs = positional(args, MERGE_VALUE_OPTS) or [review_report.git(directory, "rev-parse", "--abbrev-ref", "@{upstream}")]
    remotes = (review_report.git(directory, "remote") or "").split()
    found = []
    for spec in filter(None, specs):
        if spec == "-":
            spec = review_report.git(directory, "rev-parse", "--abbrev-ref", "@{-1}") or spec
        remote, _, rest = spec.partition("/")
        name = rest if rest and remote in remotes else spec
        if name == default:  # git merge origin/main on main: a sync, not a merge of new work
            continue
        if not (exists(directory, "refs/heads/" + spec) or exists(directory, "refs/remotes/" + spec)):
            found.append(("deny", f"'{spec}' is not a branch: merge a branch by name so its review report can be found", "merge-gate"))
            continue
        head = review_report.git(directory, "rev-parse", "--verify", "-q", spec + "^{commit}")
        found.append(check_report(directory, policy, name, head, no_review))
    return found


def gate_git_pull(directory, args, current, no_review, policy):
    """Items for one `git pull <remote|.> <branch>` run in `directory`: a merge (or rebase) of that branch into the current one."""
    default = default_branch(directory)
    current = current or review_report.git(directory, "symbolic-ref", "-q", "--short", "HEAD")
    if not default or current != default:
        return []
    remote, *refspecs = positional(args, PULL_VALUE_OPTS) or [None]
    found = []
    for refspec in refspecs:  # no refspec (git pull, git pull origin): the upstream, a sync of the default branch
        name = refspec.lstrip("+").partition(":")[0]
        if name == default:  # git pull origin main on main: a sync, not a merge of new work
            continue
        ref = f"refs/heads/{name}" if remote == "." else f"refs/remotes/{remote}/{name}"
        if not exists(directory, ref):  # the remote-tracking ref may be older than what pull fetches: a known gap
            found.append(("deny", f"'{name}' is not a branch known locally: fetch it by name so its review report can be found", "merge-gate"))
            continue
        head = review_report.git(directory, "rev-parse", "--verify", "-q", ref + "^{commit}")
        found.append(check_report(directory, policy, name, head, no_review))
    return found


def cannot_judge(why, no_review):
    """A merge whose repo cannot be worked out is denied (nothing was checked); the marker makes it an ask."""
    if no_review:
        return ("ask", f"merging WITHOUT a review report (AI_SETUP_NO_REVIEW=1): {why}", "merge-without-review")
    return ("deny", why, "merge-gate")


def merge_gate(command, policy, cwd=None):
    """Deny / ask items for the `git merge` and `gh pr merge` in a command that land on the default branch, judged with the
    folder and branch the shell would be in at that point (cd, git -C, an earlier checkout / switch). Other commands: nothing."""
    found = []
    cur, branch = os.path.normpath(cwd or os.getcwd()), None  # cur None: a folder held in a variable, or `cd -`
    where_to = lambda base, word: None if base is None or word == "-" or re.search(r"[$`]", normalize(word)) else \
        os.path.normpath(os.path.join(base, os.path.expanduser(normalize(word))))
    unknown = "cannot tell which repo this merge runs in: use cd <literal path> or git -C <path>"
    stack, closing = [], 0  # ( ... ): a cd or checkout inside a subshell is undone at its closing parenthesis
    for part in re.split(r"&&|\|\||[;|\n]|(?<![<>&])&(?![>&])", command):  # a lone & (background) also ends a command
        for _ in range(closing):
            cur, branch = stack.pop() if stack else (cur, branch)
        net = part.count("(") - part.count(")")
        stack += [(cur, branch)] * max(net, 0)
        closing = max(-net, 0)
        words = words_without_redirects(part)
        k = 0
        while k < len(words) and re.match(r"^\w+=", words[k]):
            k += 1
        if words[k:k + 1] in (["cd"], ["pushd"]):
            target = [w for w in words[k + 1:] if w == "-" or not w.startswith("-")][:1]
            cur, branch = where_to(cur, target[0] if target else "~") if target != ["-"] else None, None
            continue
        for i in range(len(words)):
            # the command word follows wrappers, their flags and env assignments (env FOO=1 git ..., sudo FOO=1 git ...)
            if not (i == 0 or words[i - 1] in EXEC_FLAGS or all(
                    w in WRAPPERS or w.startswith("-") or re.fullmatch(r"\d+[smhd]?|\w+=.*", w) or words[n - 1] in WRAPPER_VALUE_OPTS
                    for n, w in enumerate(words[:i]))):
                continue
            base = cur  # env -C <dir> / env --chdir=<dir> move the folder the command runs in
            for n, w in enumerate(words[:i]):
                chdir = w[len("--chdir="):] if w.startswith("--chdir=") else words[n] if n and words[n - 1] in ("-C", "--chdir") else None
                if chdir is not None and "env" in words[:n]:
                    base = where_to(base, chdir)
            env = [w for w in words[:i] if re.match(r"^\w+=", w)]  # the marker and GIT_DIR count anywhere in the prefix
            no_review = "AI_SETUP_NO_REVIEW=1" in env
            tool = os.path.basename(words[i])
            if tool == "gh" and words[i + 1:i + 3] == ["pr", "merge"]:
                found += [cannot_judge(unknown, no_review)] if base is None else gate_gh_merge(base, words[i + 3:], policy, no_review)
            elif tool == "git":
                where, j, redirected = base, i + 1, False
                while j < len(words) and words[j].startswith("-"):
                    if words[j] == "-C" and j + 1 < len(words):
                        where = where_to(where, words[j + 1])
                    redirected = redirected or words[j].split("=")[0] in ("--git-dir", "--work-tree")
                    j += 2 if words[j] in GIT_OPTS_WITH_VALUE else 1
                sub, args = words[j:j + 1], words[j + 1:]
                if sub in (["checkout"], ["switch"]) and "--" not in args and where:
                    named = [args[n + 1] for n, a in enumerate(args[:-1]) if a in ("-b", "-B", "-c", "-C", "--create", "--orphan")] or \
                        [a for a in positional(args, set())[:1] if exists(where, "refs/heads/" + a)]
                    first = positional(args, set())[:1]
                    unresolved = not named and first and (first[0] == "-" or first[0].startswith("@{") or re.search(r"[$`]", first[0]))
                    branch = named[0] if named else "?" if unresolved else branch  # "?": switched to a branch we cannot name
                elif (sub == ["merge"] and not {"--abort", "--continue", "--quit", "--skip"} & set(args)) or sub == ["pull"]:
                    lost = redirected or where is None or bool({"GIT_DIR", "GIT_WORK_TREE"} & {e.split("=")[0] for e in env})
                    # a pull that names only the default branch (or no refspec) is a sync, not a merge of new work. When the folder is
                    # lost the real default is unknown, so main / master by name stands in for it; when only the branch is unknown
                    # ("?") the name is not enough (git pull . master in a repo whose default is main): compare with the real default
                    if sub == ["pull"] and (lost or (branch == "?" and where)):
                        names = ("main", "master") if lost else (default_branch(where),)
                        if all(r.lstrip("+").partition(":")[0] in names for r in positional(args, PULL_VALUE_OPTS)[1:]):
                            continue
                    if redirected or {"GIT_DIR", "GIT_WORK_TREE"} & {e.split("=")[0] for e in env}:
                        found.append(cannot_judge("a merge with --git-dir / --work-tree / GIT_DIR cannot be checked: use git -C <path>", no_review))
                    elif where is None:
                        found.append(cannot_judge(unknown, no_review))
                    elif branch == "?" and sub == ["pull"]:  # the branch may be the default: judge the refspecs as if it were
                        found += [r for r in gate_git_pull(where, args, default_branch(where), no_review, policy) if r]
                    elif branch == "?":
                        found.append(cannot_judge("cannot tell which branch this merge runs on after a checkout / switch of '-', '@{-1}' or a variable: use the branch name", no_review))
                    else:
                        gate = gate_git_merge if sub == ["merge"] else gate_git_pull
                        found += [r for r in gate(where, args, branch, no_review, policy) if r]
    return found


def gate_gh_merge(directory, args, policy, no_review):
    """Items for `gh pr merge [pr]`: gated when the PR's base is the default branch."""
    if any(a in ("-R", "--repo") or a.startswith(("--repo=", "-R")) for a in args):
        return [("ask", "could not check the review report (-R points at another repo): confirm the merge", "gh pr merge*")]
    default = default_branch(directory)
    if not default:
        return []
    info = gh_pr_info((positional(args, GH_MERGE_VALUE_OPTS) or [None])[0], directory)
    if info is None:
        return [("ask", "could not check the review report (gh pr view failed): confirm the merge", "gh pr merge*")]
    if info["baseRefName"] != default:
        return []
    result = check_report(directory, policy, info["headRefName"], info["headRefOid"], no_review, rule="gh pr merge*")
    return [result] if result else []


# --- rm inside the zones -------------------------------------------------------------------------------------------
# `rm_zones` of a layer: folders where deleting does not ask, unless it would lose real work (a repo, a secret, the setup).
ZONE_SECONDS = 3  # to look through the targets of the whole command line: well inside GUARD_SECONDS
LOCAL_FILES = ["*.env", ".env.*", "*.pem", "*.key", "*.p12", "*.p8", "*.pfx", "*.jks", "*.keystore", "id_rsa", "id_ed25519",
               "credentials.json", "*.tfvars", "*.tfstate", "*.local.json"]  # git usually ignores them: no way back
MOVES = re.compile(r"(?<![\w-])(?:g?mv|g?ln|zmv|rsync|move|rename\w*|replace)(?![\w./-])")  # a repo may be moved or linked into the target before the rm runs
# what can make a relative path name another folder than the one the guard follows
ELSEWHERE = re.compile(r"(?<![\w.-])(?:env|sudo|eval|CDPATH|source|-execdir|-okdir)(?![\w-])|(?:^|[\s;&|({])\.[ \t]+(?:--[ \t]|[^\s;&|)-])")


def sessions_dir():
    return os.environ.get("AI_SETUP_SESSIONS_DIR") or os.path.expanduser("~/.ai-setup/sessions")


def rm_zones(policy):
    """A zone counts only when it is an absolute path (after ~), a real folder path (no symlink in it), and is neither `/`,
    home nor a folder that holds home."""
    zones = policy.get("rm_zones", [])
    home = os.path.realpath(os.path.expanduser("~")).lower() + "/"
    found = []
    for z in zones if isinstance(zones, list) else []:
        path = os.path.expanduser(z.strip()) if isinstance(z, str) else ""
        if os.path.isabs(path):
            path = os.path.normpath(path)
            if os.path.realpath(path) == path and not home.startswith(path.lower().rstrip("/") + "/"):
                found.append(path)
    return found


def _holds_work(path, policy, until):
    """True when removing `path` would take a repo, a secret or a local settings file with it, or it cannot all be
    looked through before the clock says `until`."""
    secret_name = re.compile("|".join(fnmatch.translate(f.lower()) for f in policy["deny_files"] + LOCAL_FILES))

    def lost(name):
        return name.lower().endswith(".git") or secret_name.match(name.lower())

    if lost(os.path.basename(path)):
        return True
    if os.path.islink(path) or not os.path.isdir(path):
        return False
    unread = []
    for _, dirs, files in os.walk(path, onerror=unread.append):
        names = dirs + files
        if time.monotonic() > until or any(map(lost, names)) or {"head", "objects", "refs"} <= {n.lower() for n in names}:  # a bare repo
            return True
    return bool(unread)


def _zone_target(target, here, line, policy, until):
    """True when `rm target` removes something inside a zone and nothing that would lose real work: a literal path that
    exists, not a zone or a top folder of dev_root. `here` is None when the folder of a relative path is not known."""
    if (re.search(r"[*?\[\]{}$`\\]", target) or ".." in target.split("/") or target.rstrip("/").split("/")[-1] == "."
            or MOVES.search(line) or time.monotonic() > until):
        return False
    path = os.path.expanduser(target)
    if not os.path.isabs(path):
        if here is None or ELSEWHERE.search(line) or CD_WORD.search(line) and re.search(r"[()`]|(?:&&|\|\|?&?)[ \t]*\n", line):  # a cd in a subshell, or one the shell may skip
            return False
        path = os.path.join(here, path)
    path = os.path.normpath(path)
    final = os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))
    if not any(final.startswith(zone + "/") for zone in rm_zones(policy)):
        return False
    low, dev = final.lower(), os.path.realpath(os.path.expanduser(layers.dev_root(policy))).lower()
    if (dev in (low, os.path.dirname(low)) or any(low.startswith(f"{dev}/{d}/") for d in DENY_DEV_DIRS)
            or any(part.endswith(".git") for part in low.split("/"))):
        return False
    if (target.endswith("/") and os.path.islink(final)) or not os.path.lexists(final):  # `rm -rf link/` removes what the link points at
        return False
    return not reaches(final, protected_patterns(policy)) and not _holds_work(final, policy, until)


def zone_rm(seg, here, line, policy, until):
    """An `rm` / `rmdir` whose every target is in tmp or passes _zone_target."""
    words = rm_words(seg)
    if not words or os.path.basename(words[0]) not in ("rm", "rmdir"):
        return False
    if os.path.basename(words[0]) == "rmdir" and any(_parents_option(w) for w in (words[1:words.index("--")] if "--" in words else words[1:])):
        return False  # rmdir -p also removes the parents
    targets = rm_targets(words[1:])
    return bool(targets) and all(_inside_tmp(t) or _zone_target(t, here, line, policy, until) for t in targets)


def _parents_option(word):
    """-p, a bundle with p (-pv), or --parents (GNU takes any prefix: --parent, --par)."""
    if word.startswith("--"):
        return len(word) > 2 and "--parents".startswith(word)
    return word.startswith("-") and "p" in word


CD_WORD = re.compile(r"(?<![\w./-])(?:cd|chdir|pushd|popd)(?![\w./-])")


def _cd_target(words, cur, part):
    """The folder `cd [-L|-P] [--] <one path>` goes to, or None when that is not certain: any other shape (extra words,
    other options, bare `cd`), a variable, `cd -`, a `..` component (the shell resolves it through links), or a folder
    that does not exist."""
    args = words[1:]
    if args[:1] in (["-L"], ["-P"]):
        args = args[1:]
    if args[:1] == ["--"]:
        args = args[1:]
    if cur is None or len(args) != 1 or re.search(r"[(){}`]", part):
        return None
    target = os.path.expanduser(args[0])
    if "$" in target or target.startswith("-") or ".." in target.split("/"):
        return None
    nxt = os.path.normpath(os.path.join(cur, target))
    return nxt if os.path.isdir(nxt) and os.access(nxt, os.X_OK) else None


def _plain_shell(text):
    """`text` without its quoted strings when the quotes pair up and nothing in it can make a reader that tracks quotes
    disagree with the shell: no backslash, backtick, `$(`, `${`, `$'`, `$"`, `<(`, `>(`, here-string, and no `#`, `(`, `)`, `{`, `}` or
    compound-command word outside the quotes. None otherwise (judge such text the careful way)."""
    if re.search(r"""[\\`]|\$[({'"]|[<>]\(|<<<""", text):
        return None
    outside, quote = [], None
    for c in text:
        if quote:
            quote = None if c == quote else quote
        elif c in "'\"":
            quote = c
        else:
            outside.append(c)
    outside = "".join(outside)
    return None if quote or "#" in outside or re.search(r"[(){}]", outside) or COMPOUND.search(outside) else outside


def segments_in(command, cwd):
    """(simple command, folder it runs in): follows `cd` so a relative path is judged from the right place. A cd that
    cannot be followed (see _cd_target, subshell, pushd, chdir) leaves the folder unknown, and so does a lone `&` (what follows
    may run beside a cd that went to the background). A cd that may not run (after `&&`, `||` or `|`) is only believed
    by the commands chained to it with `&&`; in a pipeline it runs in a subshell and changes nothing, except the last
    element, which zsh runs in this shell (unknown).
    Commands are split with quotes in mind: that is what `rm` is judged on. The plain split that ignores quotes is also
    run and its extra guesses come last, marked `real = False`: they can only add an ask."""
    cur = os.path.normpath(cwd or os.getcwd())
    # The split below does not understand comments, heredocs, braces or keywords: with any of them (or a quote or a
    # backslash) and a `cd` in the text, a cd it reads may not run (or one that runs may be unseen), so no folder is believed.
    unclean = re.search(r"""['"#{}\\]|<<""", command) or COMPOUND.search(command)
    blind = bool(unclean and CD_WORD.search(command))
    prev, maybe = ";", False  # connector before this part; the folder came from a cd that may not have run
    seen = set()
    for part, after in split_commands(command):
        if maybe and prev != "&&":
            cur, maybe = None, False
        words = words_of(part)
        if blind or (CD_WORD.search(part) and words[:1] != ["cd"]):  # `builtin cd`, `FOO=1 cd`, `time cd`...: not followed
            cur = None
        elif words[:1] in (["pushd"], ["popd"], ["chdir"]):  # bash has no chdir: it may not move at all
            cur = None
        elif words[:1] == ["cd"]:
            nxt = _cd_target(words, cur, part)
            if prev == "||":
                cur = None  # it ran only if the command before failed: unknown
            elif after == "|":
                pass  # a pipeline cd runs in a subshell: this shell stays where it was
            elif prev == "|":
                cur = None  # the last element of a pipeline runs in this shell in zsh
            else:
                cur, maybe = nxt, maybe or prev == "&&"
        for seg in _part_segments(part):
            seen.add((str(seg), tuple(seg.words or ())))
            yield seg, cur
        if after == "&":
            cur = None
        prev = after
    if "<<" not in command and _plain_shell(command) is not None and re.search("['\"]", command):
        return  # quotes that pair up in plain text: the quote-aware split above is the shell's own, a split that ignores quotes only guesses wrong
    flat = re.sub(r"\$\(|[<>]\(|`|\)", ";", command)  # $( ), ` `, <( ), >( ): the commands inside are commands of their own
    for seg in (*segments(command), *(segments(flat) if flat != command else ())):
        if (str(seg), tuple(seg.words or ())) not in seen:  # same text, other words: still a different command
            seg.real = False
            yield seg, None


CONFIG_SCOPE = {"--global", "--local", "--system", "--worktree", "--show-origin", "--show-scope", "-z", "--null"}


def config_read(seg):
    """`git config --get* / --list / -l ...`: the read flag is the first option after config (scope flags aside) and no other
    option follows, so a value cannot turn it into a write (`git config remote.origin.url x --get` writes)."""
    words = shell_words(seg)
    if words[:2] != ["git", "config"]:
        return False
    rest = words[2:]
    while rest[:1] and rest[0] in CONFIG_SCOPE:
        rest = rest[1:]
    return bool(rest) and (rest[0] in ("--list", "-l") or rest[0].startswith("--get")) and all(
        w in CONFIG_SCOPE or not w.startswith("-") for w in rest[1:]) and "#" not in rest


COMMENT_HEREDOC = re.compile(r"gh (?:pr|issue) comment [0-9]+(?: (?:--body-file|-F) -)? <<'([A-Za-z_][A-Za-z0-9_]*)'", re.ASCII)


def plain_comment_heredoc(command):
    """The first line alone when the whole command is exactly `gh pr|issue comment <N> [--body-file -|-F -] <<'E'`, a body
    that the quoted delimiter keeps as plain text, the terminator line `E`, and only spaces, tabs and newlines after it.
    Then the body is text for gh, not commands, and the rest of the guard judges the comment line itself. Anything else
    (an unquoted or other delimiter, text before or after, a terminator that is not exact, a carriage return or other
    control character) comes back unchanged and is judged as before. Line based: no pattern runs over the body."""
    first, sep, rest = command.partition("\n")
    match = COMMENT_HEREDOC.fullmatch(first)
    if not sep or not match or any((c < " " and c not in "\n\t") or c == "\x7f" for c in command):
        return command
    lines = rest.split("\n")
    if match.group(1) not in lines:
        return command
    after = lines[lines.index(match.group(1)) + 1:]
    return first if "".join(after).strip(" \t") == "" else command


# the file name is balanced (no quote, or quoted on both sides; braces only as ${VAR}): an open one would swallow the next lines
_HEREDOC_FILE = r"""(?:[\w./~$-]|\$\{\w+\})+"""
FILE_HEREDOC = re.compile(rf"""(?:cat\s+>>?\s*|tee\s+(?:-a\s+)?)("{_HEREDOC_FILE}"|{_HEREDOC_FILE})\s*<<'([A-Za-z_][A-Za-z0-9_]*)'""", re.ASCII)
AFTER_HEREDOC = {"gh", "git", "cat", "tee", "echo", "cd", "ls", "pwd", "head", "tail", "grep", "rg", "jq", "wc", "true", "rm", "mkdir", "test"}
AFTER_HEREDOC_NOT = {"git": {"rebase", "bisect", "filter-branch", "submodule", "difftool", "mergetool", "config", "remote", "apply", "am", "daemon", "hook", "credential"},
                     "gh": {"alias", "extension", "ext", "codespace", "cs"}}  # subcommands that can run a file or change what a later command means


def strip_file_heredocs(command):
    """The command without the body (and terminator) of `cat >[>] file <<'E'` / `tee [-a] file <<'E'` heredocs: a quoted delimiter
    keeps the body plain text, and cat / tee only write it to the file. Only when nothing can run that file or the text around
    it: the heredoc line holds nothing else (no pipe, `;`, `&`), the file is not under .git, the terminator is exactly `E` (the
    first one), quotes pair up before every heredoc and in the rest, and every command of the rest is on AFTER_HEREDOC (no shell,
    interpreter, `source`, `./file`, xargs, env...; no git / gh subcommand that runs a file). Anything else comes back unchanged
    and is judged as before, body included."""
    if "<<" not in command or any((c < " " and c not in "\n\t") or c == "\x7f" for c in command):
        return command
    lines, kept, i, found = command.split("\n"), [], 0, 0
    while i < len(lines):
        match = FILE_HEREDOC.fullmatch(lines[i])
        if not match:
            kept.append(lines[i])
            i += 1
            continue
        if re.search(r"(?<![\w-])\.git(?![\w-])", match.group(1)) or match.group(2) not in lines[i + 1:] or _plain_shell("\n".join(kept)) is None:
            return command
        kept.append(lines[i])
        i = lines.index(match.group(2), i + 1) + 1
        found += 1
    rest = "\n".join(kept)
    if not found or rest.count("<<") != found or _plain_shell(rest) is None:
        return command
    for part, _ in split_commands(rest):
        words = [w for w in words_of(part) if not re.fullmatch(r"\w+=.*", w)] if part.strip() else []
        if words and (words[0] not in AFTER_HEREDOC or (words[0] in AFTER_HEREDOC_NOT and (
                words[1:2] and (words[1].startswith("-") or words[1] in AFTER_HEREDOC_NOT[words[0]])))):
            return command
    return rest


BODY_SUBSTITUTION = re.compile(r"""(gh pr (?:create|comment)\b.*?(?:(?<=\s)(?:--body|-b|--title|-t)\s+|(?<=\s)(?:--body|--title)=))"\$\(cat <<'EOF'""", re.ASCII)
BODY_UNSAFE = re.compile(r"""[()"'\\`$]""")


def strip_body_substitution(command):
    """The command with `"$(cat <<'EOF'` ... `EOF` + newline + `)"` (the body of `gh pr create|comment`, written as a heredoc inside a
    command substitution) replaced by `x`: a quoted delimiter keeps the body plain text, and cat only prints it. Cut only when the
    whole command is that one `gh pr create|comment` line (one simple command: no `; & | < >` outside quotes before the substitution), the
    substitution is the value of --body / -b / --title / -t, there is no other heredoc, the body has none of `( ) " ' \\` backtick `$`
    (macOS bash 3.2 ends `$(` at the first `)` of the body and then runs the lines that follow) and no control character but a tab, the
    FIRST line equal to `EOF` ends the body, the next line starts with `)"`, the text before is plain shell (`_plain_shell`: no comment,
    `$'..'`, odd quote), and NOTHING but spaces, tabs and newlines follows `)"` (no pipe, `;`, `&`, redirection or second command). The
    result is the prefix + `x`, judged as before (flags, -R, taint, rm, secrets). Anything else, a `git commit -m "$(cat <<'EOF'` included,
    comes back unchanged."""
    if command.count("<<") != 1 or any((c < " " and c not in "\n\t") or c == "\x7f" for c in command):
        return command
    lines = command.split("\n")
    match = BODY_SUBSTITUTION.fullmatch(lines[0])
    if not match or "EOF" not in lines[1:]:
        return command
    end = lines.index("EOF", 1)
    body = lines[1:end]
    if end + 1 >= len(lines) or not lines[end + 1].startswith(')"') or any(BODY_UNSAFE.search(line) for line in body):
        return command
    prefix, rest = match.group(1), "\n".join([lines[end + 1][2:], *lines[end + 2:]])
    outside = _plain_shell(prefix)
    if outside is None or re.search(r"[;&|<>\n]", outside) or rest.strip(" \t\n"):
        return command  # the prefix must be ONE simple command (after `&&`, `;`, `|`, `&` another command could take -t / -b and run the body) and nothing may follow `)"`
    return prefix + "x"


def inner_strings(command, depth=0):
    """Every command string `bash()` judges on its own: INNER, followed as many levels down as it recurses."""
    for m in INNER.finditer(command) if depth < MAX_DEPTH else ():
        text = m.group(2) if m.group(1) else m.group(4)
        yield text
        yield from inner_strings(text, depth + 1)


def bash(command, policy, cwd=None, depth=0, line=None, until=None):
    """(decision, reason, rule): rule names what decided (a policy pattern or a check), never the command. `line` (the
    outermost command, with and without its quotes) and `until` (when rm stops looking) are passed on to the inner strings."""
    global SECRETS_CHECKED, DENIED
    hit = secret(command, policy)
    if not (hit and hit[0] == "deny"):
        after = secret_after_cd(command, policy, cwd)
        if after and (after[0] == "deny" or not hit):  # a deny after a cd wins over an ask
            hit = after
    if not depth and not (hit and hit[0] == "deny"):  # the whole text holds every inner string, so once is enough
        word = unquoted_deny(command, policy, cwd)
        hit = ("deny", word) if word else hit
    denied = lambda word: ("deny", f"'{word}' is a secret (policy: deny_files / deny_home_dirs)", "secret")
    if hit and hit[0] == "deny":
        DENIED = denied(hit[1])
        return DENIED
    if not depth:
        for text in inner_strings(command):  # bash -c 'cd ~ && cat .ssh/x' shows its secret only from inside: look before anything slow
            inner = secret_after_cd(text, policy, cwd)
            if inner and inner[0] == "deny":
                DENIED = denied(inner[1])  # kept for a time-out; in time, the checks below decide as always
        SECRETS_CHECKED = True  # the whole text has been read for secrets
    if hit:
        return "ask", f"'{hit[1]}' could expand to a secret file: confirm", "secret-glob"
    target = protected(command, policy, cwd)
    if target:
        return "ask", f"'{target}' is one of the setup's own rules (policy: protected_paths): confirm the change", "protected_paths"
    command = strip_body_substitution(strip_file_heredocs(plain_comment_heredoc(command)))  # after the secret and protected checks, which read the whole text
    if line is None:
        line, until = command + "\n" + re.sub(r"""['"\\]""", "", command), time.monotonic() + ZONE_SECONDS
    found = []  # every ask the command earns; the riskiest one is shown, so 'git commit && git reset --hard' reads as high
    if depth < MAX_DEPTH:  # bash -c 'cd repo && git push': judge the inner command as if it was typed alone
        for m in INNER.finditer(command):
            result = bash(m.group(2) if m.group(1) else m.group(4), policy, cwd, depth + 1, line, until)
            if result[0] != "allow":
                found.append(result)
    if PIPE_TO_SHELL.search(command):
        found.append(("ask", "a pipe into a shell runs text nobody read: confirm", "pipe-to-shell"))
    if INLINE_CODE.search(command) and RUNS_COMMANDS.search(strip_read_only_git(command)):
        found.append(("ask", "inline code that starts other commands hides what runs: confirm", "inline-code"))
    if re.search(r"\bgit\b.*\s-c\s+alias\.", command):
        found.append(("ask", "an inline git alias hides the real command: confirm", "git-alias"))
    written = review_write(command, policy)
    if written:
        found.append(("ask", f"'{written}' is a review report: only sub-review writes those, confirm", "review-report-write"))
    gated = merge_gate(command, policy, cwd) if re.search(r"\b(?:merge|pull)\b", command) else []  # only merges and pulls: a bug here touches no other command
    found += gated
    DENIED = DENIED or next((f for f in gated if f[0] == "deny"), None)
    for seg, here in segments_in(expand_assigned(command), cwd):
        is_rm, outside = rm_outside_tmp(seg)
        if xargs_rm(seg):
            found.append(("ask", "'xargs rm' deletes what its input names: confirm", "rm-outside-tmp"))
            continue
        # relative targets: only in a folder the tool named, and never in an inner string (the outer line may have changed it)
        if outside and seg.real and zone_rm(seg, here if cwd and not depth else None, line, policy, until):
            continue  # inside a zone, nothing of value: nothing to confirm
        if outside:
            found.append(("ask", f"'rm {outside}' deletes outside tmp: confirm", "rm-outside-tmp"))
            continue
        if is_rm or tea_read_only(seg):  # rm inside tmp, tea list/view: nothing to confirm
            continue
        for pattern in policy["ask_commands"]:
            if pattern.startswith("git config ") and config_read(seg):
                continue  # git config --get / --list read; the url patterns are for writes
            text = seg.lower() if pattern.startswith(("git config ", "git remote ")) else seg  # git section and key names ignore case
            if fnmatch.fnmatchcase(text, pattern) or fnmatch.fnmatchcase(text, pattern.rstrip(" *")):
                # the gate already judged a merge; a push, rebase or PR of a branch that push_allow names needs no OK
                safe = ((pattern == "git push *" and safe_push(seg, command, policy))
                        or (pattern == "git rebase *" and safe_rebase(seg, here, command, policy))
                        or (pattern in GH_PR_RULES and safe_gh_pr(seg, here, command, policy)))
                if not (gated and pattern in GATE_RULES) and not safe:
                    found.append(("ask", f"'{seg}' needs your explicit OK (policy: {pattern})", pattern))
                break
    for item in found:
        if item[0] == "deny":  # a deny wins over any ask in the same command
            return item
    if found:
        return max(found, key=lambda r: risk_of(r[0], r[2]) == "high")  # max keeps the first of equals
    return "allow", "", "-"


PUSH_TAINT = re.compile(r"""\bgit\s+-|\.git/|(?<![\w.-])\.git(?![\w.-])|\bxargs\b|(?<![\w-])(?:-c|--config-env|--git-dir|--work-tree|--exec-path|--namespace)(?=[=\s]|$)|\bGIT_\w+=|"""
                        r"""\bgit\b[^;&|\n]*?\s(?:config|remote)\b""")  # a command line that can change where `origin` points
BRANCH = re.compile(r"[A-Za-z0-9][\w.-]*(?:/[A-Za-z0-9_-][\w.-]*)*")


def _push_branch(ref, branches):
    name = ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref
    return name if (BRANCH.fullmatch(name) and ".." not in name and not name.endswith((".", ".lock"))
                    and any(fnmatch.fnmatchcase(name, b) for b in branches)) else None


def safe_push(seg, command, policy):
    """True for `git push [-u] [-q] <remote> <branch>` where remote and branch are both named by policy push_allow (a layer key)
    and the branch is spelled out (ai/x, ai/x:ai/x, HEAD:ai/x, refs/heads/ai/x). No other flag, no deletion, no tag, no
    + (force), no bare HEAD, no refspec list, and no git option or config command in the line that could move the destination."""
    allow = policy.get("push_allow") or {}
    remotes, branches = allow.get("remotes"), allow.get("branches")
    words = NO_OUTPUT.sub(" ", seg).split()
    # quotes and backslashes are dropped first: git '-C' x, git \-C x and g'i't -C are the same line to the shell
    if (not remotes or not branches or words[:2] != ["git", "push"] or PUSH_TAINT.search(re.sub(r"""["'\\]""", "", command))
            or not _plain_prefix(command)):  # _plain_prefix also refuses a function defined in the line (_defines_function)
        return False
    flags = [w for w in words[2:] if w.startswith("-")]
    args = [w for w in words[2:] if not w.startswith("-")]
    if any(f not in ("-u", "--set-upstream", "-q", "--quiet") for f in flags) or len(args) != 2 or args[0] not in remotes:
        return False
    if ":" not in args[1]:  # `ai/x` pushes the branch of that name
        return _push_branch(args[1], branches) is not None
    src, _, dst = args[1].partition(":")
    target = _push_branch(dst, branches)
    return target is not None and (src == "HEAD" or _push_branch(src, branches) == target)


BRANCH_CHANGE = re.compile(r"\bgit\b[^;&|\n]*?\s(?:switch|checkout|branch|reset|worktree|update-ref|symbolic-ref|clone)\b|\bgh\s+(?:pr\s+checkout|repo\s+clone)\b")
GH_PR_RULES = ("gh pr create*", "gh pr comment*")
GH_PR_REPO_OPTS = re.compile(r"-[A-Za-z]*[RHw]|--repo|--head|--web")  # also inside a cluster (-fR evil/x, -fRevil/x)  # which repo / branch the PR is about: only the folder's own is judged


def _tainted(command, editor_ok=False):
    """PUSH_TAINT over the line as the shell reads its words. editor_ok tolerates exactly `GIT_EDITOR=true` (what an agent sets so
    `git rebase --continue` does not open an editor); any other GIT_* variable, -C, -c, .git paths, remote / config commands taint."""
    if editor_ok:
        command = re.sub(r"(?<!\S)GIT_EDITOR=true(?=\s)", "", command)  # on the raw text: a quoted or escaped value is not the plain word `true`
    plain = re.sub(r"""["'\\]""", "", command)
    return bool(PUSH_TAINT.search(plain))


NO_PREFIX = WRAPPERS | {"export", "declare", "typeset", "local", "readonly", "set", "unset", "alias", "source", ".", "env"}


FUNCTION_DEF = re.compile(r"(?<![\w.-])function(?![\w.-])|\(\s*\)")


def _defines_function(command):
    """True when the line may define a shell function: the word `function`, or an empty `()`. Looked for on the raw text and on the
    text with quotes and backslashes dropped (`'gh'() {...}`, `g\\h() {...}`, `function "gh" {...}`), so a name that is quoted, escaped or
    built from an expansion (`${n}() ( :; )`) is still seen. No `name(` form: it would ask for every `(bar)` in a PR text. A rare over-ask
    (the word `function` in a commit or PR text on the same line) is accepted."""
    command = command.replace("\\\n", "")  # a backslash-newline is nothing to the shell: fun\<newline>ction is `function`
    return bool(FUNCTION_DEF.search(command) or FUNCTION_DEF.search(re.sub(r"""["'\\]""", "", command)))


def _plain_prefix(command, editor_ok=False):
    """True when every simple command of the line starts with its command word: no `VAR=` word before it, no wrapper
    (env, command, exec, time, nohup, sudo, builtin...), no export / assignment earlier in the line. The one exception is a
    single unquoted `GIT_EDITOR=true` (editor_ok). An allowlist: EDITOR, VISUAL, HOME, PATH, XDG_CONFIG_HOME, GITHUB_TOKEN, GH_*,
    GIT_* and a name built from other variables all change what git / gh run, and none of them is listed."""
    starts = []
    for part, _ in split_commands(command):  # quote-aware: a `;` inside a quoted body is not a new command
        pieces = re.split(r"\$\(|[<>]\(|[`({]", part)  # a command can also start after $( ( { or a backtick, inside quotes too
        starts.extend(pieces)
    if _defines_function(command):
        return False  # a function defined in the line (git, gh, or a name built at run time): the call below may run the function, not the program
    for part in starts:
        raw = part.strip()
        if editor_ok:
            raw = re.sub(r"^GIT_EDITOR=true\s+", "", raw)
        words = words_of(raw)
        if not words:
            continue
        if re.match(r"[A-Za-z_]\w*(?:\[[^\]]*\])?\+?=", raw) or re.match(r"[^=\s]*=", words[0]) or os.path.basename(words[0]) in NO_PREFIX:
            return False
    return True


def _words(seg):
    """The shell words of a simple command from the command word on, without `2>&1`-like redirections and a heredoc marker;
    None when another redirection is left (it could be anything)."""
    words = [w for w in (seg.words if getattr(seg, "words", None) else seg.split()) if not NO_OUTPUT.fullmatch(w) and not re.fullmatch(r"<<-?\S*", w)]
    return None if any(re.match(r"\d*[<>]", w) for w in words) else words


def current_branch(here, running=False):
    """Short name of the branch checked out in `here`; None when unknown (detached, no repo). running=True (rebase --continue /
    --abort): HEAD is detached in the middle of a rebase, so the branch being rebased is read from the rebase folder."""
    if running:
        for folder in ("rebase-merge", "rebase-apply"):
            path = review_report.git(here, "rev-parse", "--path-format=absolute", "--git-path", folder + "/head-name")
            if path and os.path.isfile(path):
                try:
                    with open(path) as f:
                        name = f.read().strip()
                except OSError:
                    return None
                return name[len("refs/heads/"):] if name.startswith("refs/heads/") else None
    return review_report.git(here, "symbolic-ref", "-q", "--short", "HEAD") or None


def _own_branch(here, branches, running=False):
    """The folder's checked-out branch is one push_allow names, and not main / master / the default branch."""
    name = current_branch(here, running)
    return bool(name) and name not in ("main", "master", default_branch(here)) and _push_branch(name, branches) is not None


def safe_rebase(seg, here, command, policy):
    """True for `git rebase <ref>`, `--continue`, `--abort` and `--onto <ref> <ref>` while a push_allow branch is checked out in
    the folder the command runs in (`here`). Exact argument shapes only (git abbreviates options, so a flag list would leak),
    refs spelled like branches, no git option / GIT_* variable / config command in the line (except GIT_EDITOR=true), and no
    command in the line that could change the branch before the rebase."""
    branches = (policy.get("push_allow") or {}).get("branches")
    words = _words(seg)
    if (not branches or not here or not seg.real or not words or words[:2] != ["git", "rebase"]
            or not _plain_prefix(command, editor_ok=True) or _tainted(command, editor_ok=True) or BRANCH_CHANGE.search(re.sub(r"""["'\\]""", "", command))):
        return False
    ref = lambda w: BRANCH.fullmatch(w) is not None and ".." not in w
    args = words[2:]
    running = args in (["--continue"], ["--abort"])
    if not (running or (len(args) == 1 and ref(args[0])) or (len(args) == 3 and args[0] == "--onto" and ref(args[1]) and ref(args[2]))):
        return False
    return _own_branch(here, branches, running)


def origin_repo(here):
    """(owner, name) of the `origin` url, lower case; None when there is no origin or it is not owner/name."""
    match = re.search(r"[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", review_report.git(here, "remote", "get-url", "origin") or "")
    return (match.group(1).lower(), match.group(2).lower()) if match else None


def safe_gh_pr(seg, here, command, policy):
    """True for `gh pr create` from a checked-out push_allow branch and `gh pr comment <N>` on a PR whose head is a push_allow
    branch of `origin`, when origin is a push_allow remote. No -R / -H / --web (another repo or branch), no --edit-last /
    --delete-last, no change of branch or remote in the same line. gh_pr_info (a network call) is asked only for a comment."""
    allow = policy.get("push_allow") or {}
    branches = allow.get("branches")
    words = _words(seg)
    if (not branches or "origin" not in (allow.get("remotes") or []) or not here or not seg.real or not words or words[:2] != ["gh", "pr"]
            or not _plain_prefix(command) or _tainted(command) or any(GH_PR_REPO_OPTS.match(w) for w in words[3:])):
        return False
    if words[2:3] == ["create"]:
        return (not BRANCH_CHANGE.search(re.sub(r"""["'\\]""", "", command)) and origin_repo(here) is not None
                and _own_branch(here, branches))
    if words[2:3] != ["comment"] or len(words) < 4 or not re.fullmatch(r"[0-9]+", words[3], re.ASCII) or {"--edit-last", "--delete-last"} & set(words):
        return False
    info = gh_pr_info(words[3], here, with_repo=True)
    if not info or not _push_branch(str(info.get("headRefName")), branches) or info["headRefName"] in ("main", "master"):
        return False
    owner, repo = (info.get("headRepositoryOwner") or {}).get("login"), (info.get("headRepository") or {}).get("name")
    return bool(owner and repo) and (owner.lower(), repo.lower()) == origin_repo(here)


def write_targets(seg):
    """Paths a simple command writes to: redirections, the destination of cp / mv / ln / install / rsync,
    the arguments of mkdir / touch / chmod / chown / truncate / tee, and the file of sed -i."""
    words = re.sub(r"(\d*>>?)", r" \1 ", seg).split()  # echo x>/opt/a → echo x > /opt/a
    found = []
    for i, w in enumerate(words):
        m = re.fullmatch(r"\d*(>>?)(\S*)", w)
        if m:
            target = m.group(2) or (words[i + 1] if i + 1 < len(words) else "")
            if target and not target.startswith("&"):
                found.append(target)
    cmd = os.path.basename(words[0]) if words else ""
    args = [w for w in words[1:] if not w.startswith("-") and not re.match(r"\d*>", w)]
    if cmd in ("cp", "mv", "ln", "install", "rsync") and len(args) >= 2:
        found.append(args[-1])
    elif cmd in ("mkdir", "touch", "chmod", "chown", "truncate", "tee"):
        found += args[1:] if cmd in ("chmod", "chown") else args
    elif cmd == "sed" and any(w.startswith("-i") for w in words[1:]) and args:
        found.append(args[-1])
    return found


def write_outside_safe_zone(command, policy, cwd=None):
    """Outside the sandbox nothing walls the disk: the first written path that is not where the sandbox lets Bash write
    (the current folder, the work folder dev_root, tmp, sandbox.allow_write caches). A relative path is judged from the
    folder the last `cd` left; a path built from a variable other than HOME / TMPDIR cannot be judged: skipped."""
    home = os.path.expanduser("~")
    cwd = os.path.normpath(cwd or os.getcwd())
    safe = [os.path.expanduser(p).rstrip("/") for p in policy.get("sandbox", {}).get("allow_write", [])]
    safe += [p.rstrip("/") for p in TMP_PREFIXES if not p.startswith("$")] + ["/dev"]
    safe += [p for p in (os.path.expanduser(layers.dev_root(policy)), cwd) if p != home]
    cur = cwd
    for part in re.split(r"&&|\|\||[;\n]", NO_OUTPUT.sub("", normalize(command))):
        words = words_of(part)
        if words[:1] == ["cd"]:
            target = os.path.expanduser(words[1]) if len(words) > 1 else home
            cur = target if target.startswith("$") else os.path.normpath(os.path.join(cur, target))
            continue
        for seg in segments(part):
            for word in write_targets(seg):
                if word.startswith("$") or cur.startswith("$") and not word.startswith(("/", "~")):
                    continue  # $TMPDIR/x, $S/x, or relative to a folder held in a variable
                full = os.path.normpath(os.path.join(cur, os.path.expanduser(word)))
                if not any(full == s or full.startswith(s + "/") for s in safe):
                    return word.replace(home, "~")
    return None


def unsandboxed(command, policy, cwd, decision, reason, rule):
    """A call that leaves the OS sandbox: it runs on its own (and is listed in the receipt) unless it also earns an ask,
    writes outside the safe zone, or is one of the policy's unsandboxed_ask_commands (the setup's own installer)."""
    note = "runs outside the sandbox, which removes the OS wall"
    command = strip_body_substitution(strip_file_heredocs(plain_comment_heredoc(command)))
    if decision == "ask":
        return "ask", f"{note}. Also: {reason}", rule
    target = write_outside_safe_zone(command, policy, cwd)
    if target:
        return "ask", f"{note} and writes to '{target}', outside the work folder and tmp: confirm", "outside-sandbox-write"
    for seg in segments(command):
        for pattern in policy.get("unsandboxed_ask_commands", []):
            if fnmatch.fnmatchcase(seg, pattern) or fnmatch.fnmatchcase(seg, pattern.rstrip(" *")):
                return "ask", f"'{seg}' {note} (policy: unsandboxed_ask_commands {pattern}): confirm", "outside-sandbox"
    return "allow", "", "outside-sandbox"


def judge(event, policy):
    if event.get("tool") == "bash":
        command, cwd = event.get("command", ""), event.get("cwd")
        decision, reason, rule = bash(command, policy, cwd)
        if event.get("unsandboxed") and decision != "deny":
            return unsandboxed(command, policy, cwd, decision, reason, rule)
        return decision, reason, rule
    for pattern in policy["ask_mcp_tools"] if event.get("tool") == "mcp" else ():
        if fnmatch.fnmatchcase(event.get("name", ""), pattern):
            return "ask", f"{event['name']} changes shared data: needs your explicit OK", pattern
    return "allow", "", "-"


# --- autonomous mode (Claude Code) ---------------------------------------------------------------------------------------
# `autopilot:` as the first word of the user's own prompt makes the UserPromptSubmit hook write a marker file; while it exists
# every ask becomes an allow, logged as `auto`, except the deny list below. No tool call can touch the marker: the OS sandbox
# is the wall for Bash, this text check is the seatbelt (obfuscated commands get through: see KnownGaps in the tests).
MARKER_TTL = 24 * 3600  # an older marker counts as off (a forgotten one must not outlive --resume)
# the deny set is built in: a layer's policy `autonomous` only adds to it, and a missing or broken key changes nothing
DENY_COMMANDS = ["git push --force*", "git push -f*", "git push * --force*", "git push * -f*", "git branch -D *", "git branch -d *",
                 "git branch --delete *", "git push --delete *", "git push * --delete *", "git push * -d *", "git tag -d *",
                 "git tag --delete *", "gh repo delete*", "gh secret *", "gh auth *"]
DENY_DEV_DIRS = ["keys"]  # folders of dev_root that are never read
PUSH_LONG = ("--force", "--force-with-lease", "--force-if-includes", "--delete", "--mirror", "--prune", "--all")
MAIN_BRANCHES = ("main", "master")
OPAQUE_ASKS = ("pipe-to-shell", "inline-code", "git-alias")  # asks the guard raises because it cannot read what would run
# the interpreters that can run the hook script (or code that imports it)
INTERPRETER = re.compile(r"(?<![\w./-])(?:python3?|node|ruby|perl|bash|sh|zsh|source|exec|eval)(?![\w-])|(?:^|[;&|]\s*)\.\s")
HEREDOC = re.compile(r"(?m)^(?P<pre>[^\n]*?)(?P<hd><<-?[ \t]*(?P<q>['\"]?)(?P<w>\w+)(?P=q))(?P<rest>[^\n]*)\n(?P<body>(?s:.*?))\n[ \t]*(?P=w)[ \t]*(?=\n|$)")
RUNS_STDIN = r"(?:\S*/)?(?:python[\d.]*|node|ruby|perl|bash|sh|zsh)"
# a tool that only checks the hook file (py_compile, bash -n, node --check) is not the interpreter that runs it
LINT = re.compile(r"python3?\s+(?:-\S+\s+)*-m\s+(?:py_compile|pyflakes|flake8|pylint|black|ruff|mypy|pytest|compileall)\b|\b(?:bash|sh|zsh)\s+-n\b|\bnode\s+--check\b")
READ_VERBS = {"sort", "uniq", "awk", "gawk", "cut", "du", "file", "stat", "find", "tr", "od", "xxd"}  # reads, unless UNSAFE_READ says they write
UNSAFE_READ = re.compile(r"\s-(?:delete|exec|execdir|ok|okdir|fprint\w*|fls|o)\b|--output|system\(|>\s*[\"'$/~]|\|\s*[\"']")
CI_TIMEOUT = 6  # seconds for ALL the gh calls of one decision: under GUARD_SECONDS, so a slow gh is a deny that says why
MIN_LEFT = 0.3  # less than this is left of the budget: not worth starting a call


class Budget:
    """One deadline for the `gh pr view` and `gh pr checks` calls of one decide() in autonomous mode, plus what they answered."""
    def __init__(self, seconds):
        self.end, self.cache = time.monotonic() + seconds, {}

    def left(self):
        return self.end - time.monotonic()


BUDGET = None  # set by decide() while the marker exists
MARKER_WHY = "autonomous mode state (~/.ai-setup) is written only by the `autopilot:` prompt hook, never by a tool call"


def _session_id(session):
    sid = re.sub(r"[^\w.-]", "_", str(session or ""))[:80]
    return None if sid in ("", ".", "..") else sid


def marker_path(session):
    """<sessions_dir>/<session_id>/autonomous, or None (no session id, or AI_SETUP_SESSIONS_DIR=off)."""
    base, sid = sessions_dir(), _session_id(session)
    return os.path.join(base, sid, "autonomous") if base and base != "off" and sid else None


def autonomous_on(session):
    path = marker_path(session)
    try:
        return bool(path) and os.path.isfile(path) and time.time() - os.path.getmtime(path) < MARKER_TTL
    except OSError:
        return False


# The hook is killed at 10 s; a guard that takes longer has not judged the command, so it stops itself before that and says so.
GUARD_SECONDS = 8
SECRETS_CHECKED, DENIED = False, None  # how far judge() got, for a decision cut short
CLOCK = False


class TooSlow(BaseException):
    """Not an Exception: no `except Exception` on the way up may swallow it."""


def _ring(signum, frame):
    if CLOCK:
        raise TooSlow()


def clock(seconds):
    """Raise TooSlow in `seconds`, and every second after in case one is lost inside a callback; 0 turns it off."""
    global CLOCK
    CLOCK = bool(seconds)
    signal.setitimer(signal.ITIMER_REAL, seconds, 1 if seconds else 0)


def too_slow(alone):
    """(decision, reason, rule) when time ran out; `alone`: autonomous mode, where nobody reads an ask."""
    if DENIED:
        return DENIED
    why = f"the guard could not judge this command in {GUARD_SECONDS} s"
    if not SECRETS_CHECKED:
        return "deny", f"{why}, not even whether it reads a secret", "guard-timeout"
    if alone:
        return "deny", f"{why}, and nobody is watching in autonomous mode", "guard-timeout"
    return "ask", f"{why}: read it before you confirm", "guard-timeout"


def decisions_path(session, policy=None):
    """Where the agent logs the decisions it took alone: <dev_root>/logs/decisions/<session_id>.md (AI_SETUP_DECISIONS_DIR overrides the folder)."""
    base = os.environ.get("AI_SETUP_DECISIONS_DIR")
    if not base:
        try:
            dev = layers.dev_root(load() if policy is None else policy)
        except (OSError, ValueError):
            dev = "~"
        base = os.path.join(os.path.expanduser(dev), "logs", "decisions")
    return os.path.join(base, (_session_id(session) or "unknown") + ".md")


def _plain(text):
    """The text as the shell would read it: quotes and backslashes gone, $HOME and the home folder as ~, lower case."""
    return normalize(re.sub(r"""['"\\]""", "", str(text))).lower()


def _fold(text):
    return text.casefold()  # macOS compares paths without case


def _parts(path):
    return [p for p in path.split(os.sep) if p]


def _inside(path, folder):
    p, f = _parts(path), _parts(folder)
    return len(p) >= len(f) and [_fold(x) for x in p[:len(f)]] == [_fold(x) for x in f]


def _inside_any(path, folders):
    return any(_inside(p, f) for p in (os.path.normpath(path), os.path.realpath(path)) for f in folders)


def _state_folders(sub=""):
    """~/.ai-setup[/sub] and, for sessions and pending, the configured folder: as written and with links resolved."""
    import outcomes
    found = [os.path.expanduser(os.path.join("~/.ai-setup", sub))]
    configured = {"sessions": sessions_dir(), "pending": outcomes.pending_dir()}.get(sub)
    if configured and configured != "off":
        found.append(os.path.expanduser(configured))
    return [f(p) for p in found for f in (os.path.normpath, os.path.realpath)]


def _sessions_mentions():
    """Spellings of the sessions folder in a plain (lower case, ~) command text."""
    home = os.path.expanduser("~")
    found = {".ai-setup/sessions"}
    if sessions_dir() and sessions_dir() != "off":
        for p in (sessions_dir(), os.path.realpath(sessions_dir())):
            found |= {os.path.expanduser(p).lower(), os.path.expanduser(p).replace(home, "~").lower()}
    return {m for m in found if m}


def _edit_in(path, cwd, sub):
    """True when an Edit / Write / NotebookEdit target is inside the `sub` state folder."""
    raw = os.path.expanduser(path or "")
    full = raw if os.path.isabs(raw) else os.path.join(cwd or os.getcwd(), raw)
    return bool(raw) and _inside_any(full, _state_folders(sub))


def marker_edit(path, cwd=None):
    """A reason (deny) when the edit target is inside the sessions folder, else None."""
    return MARKER_WHY if _edit_in(path, cwd, "sessions") else None


def pending_edit(path, cwd=None):
    """A reason (ask) when the edit target is inside the folder of the asks still waiting for an answer, else None."""
    return "pending ask files are written by the hooks, never by an edit: confirm" if _edit_in(path, cwd, "pending") else None


def marker_hook_problem(settings):
    """Why marker_edit.py is not wired in this settings.json (a dict), or None."""
    for g in (settings.get("hooks") or {}).get("PreToolUse") or []:
        matcher = g.get("matcher", "")
        if "Edit" in matcher and "Write" in matcher and any("marker_edit.py" in h.get("command", "") for h in g.get("hooks", [])):
            return None
    return "marker_edit.py is not registered for PreToolUse on Edit|Write: an edit of the autonomous-mode marker is not denied (run ./install.sh)"


def _glob_hits(path, folders):
    """True when a path with glob characters could name one of the folders or something inside it (a leading dot needs a literal dot)."""
    wp = [c for c in os.path.normpath(path).split("/") if c]
    for folder in folders:
        fp = [c for c in folder.split("/") if c]
        n = min(len(wp), len(fp))
        if n and all(fnmatch.fnmatchcase(fc.lower(), wc.lower()) and (not fc.startswith(".") or wc.startswith(".")) for fc, wc in zip(fp[:n], wp[:n])):
            return True
    return False


def _word_in_folders(word, here, cwd, folders):
    """A command word (or the value after an `=`) that names a path inside one of the folders, glob and $HOME / ~ spellings included."""
    for part in [word] + word.split("=")[1:]:
        path = os.path.expanduser(normalize(re.sub(r"^\d*>>?", "", part)))
        if "$" in path or not path:
            continue
        full = path if os.path.isabs(path) else os.path.join(here or cwd or "/", path)
        if GLOB.search(full):
            if _glob_hits(full, folders):
                return True
        elif _inside_any(full, folders):
            return True
    return False


def _writes_only_by_redirect(text, policy):
    """echo / printf, or a read-only command with a redirection: its arguments are data, only the redirection target is written."""
    words = shell_words(text)
    return os.path.basename(words[0] if words else "") in ("echo", "printf") or read_only(re.sub(r"\d*>>?\s*\S+", " ", text), policy)


def marker_write(event, policy):
    """A reason (deny) when the call could write, move or delete the marker (or anything in ~/.ai-setup) or run the hook that writes it.
    Reads stay allowed. Without the marker only the sessions folder is guarded by text; a word that is a path in ~/.ai-setup always counts.
    Text that is only data (a commit message, a heredoc, echo's arguments, git / gh arguments) is not a write."""
    if event.get("tool") == "mcp":
        if re.match(r"(?:read|get|list|search|view)", str(event.get("name", "")).rsplit(".", 1)[-1], re.I):
            return None
        text = _plain(event.get("input") or "")
        return MARKER_WHY if any(m in text for m in _sessions_mentions()) else None
    command, cwd = event.get("command", ""), event.get("cwd")
    body, inner = split_code(command)  # data heredoc bodies are cut out; $(...), backticks, <(...) and rebase --exec run as commands
    plain = _plain(" ".join([body] + inner))
    folders = _state_folders() + _state_folders("sessions")
    mentions = _sessions_mentions()
    cwd_inside = bool(cwd) and _inside_any(cwd, folders)
    if not (cwd_inside or GLOB.search(plain) or ".ai-s" in plain or "autonomous_mode" in plain or any(m in plain for m in mentions)):
        return None  # fast path: nothing in the text or the folder points at the state
    for text in inner:
        why = marker_write({**event, "command": text}, policy)
        if why:
            return why
    if read_only(body, policy):
        return None
    broad = [".ai-setup"] if autonomous_on(event.get("session")) else []  # under the marker any mention of the tool home in code counts
    joined = []
    checked = {m.group(1) for m in re.finditer("(?:" + LINT.pattern + r")\s+(?:-\S+\s+)*(\S+)", _plain(body))}  # files a lint tool only reads
    for seg, here in segments_in(expand_assigned(body), cwd):
        if not seg.real:
            continue
        text = str(seg)
        words = seg.words or shell_words(text)
        first = os.path.basename(words[0]) if words else ""
        listed = read_only(text, policy)
        if listed and first != "cd":
            continue
        plain_seg = _plain(text)
        reads = first in READ_VERBS and not UNSAFE_READ.search(text)
        data_only = reads or first in ("echo", "printf", "cp") or (first in ("git", "gh") and not re.search(r"\balias|\s-c\s", text))
        if "autonomous_mode" in plain_seg and not data_only and not LINT.search(plain_seg) and plain_seg.strip() not in checked and (INTERPRETER.search(plain_seg) or "autonomous_mode" in _plain(words[0] if words else "")):
            return "the hook that creates the autonomous-mode marker is run only by Claude Code on the user's own prompt"
        if listed:
            joined.append(plain_seg)  # a cd: the folder it goes to may hold the target of a later relative path
            continue
        targets = write_targets(text) if reads or first == "cp" or _writes_only_by_redirect(text, policy) else words
        if any(_word_in_folders(w, here, cwd, folders) for w in targets):
            return MARKER_WHY
        if here and not reads and _inside_any(here, folders):
            return MARKER_WHY  # a write from inside ~/.ai-setup (cd ~/.ai-setup/sessions/x && touch autonomous)
        if not data_only:
            joined.append(plain_seg)
            if any(m in plain_seg for m in broad):
                return MARKER_WHY
    text = " ; ".join(joined)
    if any(m in text for m in mentions) or (".ai-setup" in text and re.search(r"\bautonomous\b|sessions", text)):
        return MARKER_WHY
    return None


def _current_branch(directory):
    return review_report.git(directory, "symbolic-ref", "-q", "--short", "HEAD") if directory else None


def _git_parts(words):
    """(subcommand, its words, True when git options came first) for a `git ...` word list."""
    j = 1
    while j < len(words) and words[j].startswith("-"):
        j += 2 if words[j] in GIT_OPTS_WITH_VALUE else 1
    return (words[j] if j < len(words) else None), words[j + 1:], j > 1


def _clustered(args, letters):
    return any(w.startswith("-") and not w.startswith("--") and re.search(letters, w[1:]) for w in args)


def _push_problem(args, here, had_options):
    """Why a `git push` is never run unasked in autonomous mode: force, deletion, mirror, a +ref / :ref, main / master, or a bare push from main."""
    for w in args:
        name = w.split("=")[0]
        if w.startswith("--") and len(name) >= 4 and any(full.startswith(name) for full in PUSH_LONG):
            return "a force, delete, mirror, prune or all-refs push"
        if not w.startswith("--") and w.startswith("-") and re.search(r"[fd]", w[1:]):
            return "a force or delete push (-f / -d)"
    refs = [w for w in args if not w.startswith("-")]
    specs = refs[1:]
    branch = None if had_options else _current_branch(here)
    for spec in specs:
        if spec[:1] in ("+", ":") or re.search(r"[*?\[$`]", spec):
            return "a forced, deleting, wildcard or unreadable refspec"
        src, _, dst = spec.partition(":")
        dst = (dst or src).removeprefix("refs/heads/")
        if dst in MAIN_BRANCHES or (dst == "HEAD" and branch in (None, *MAIN_BRANCHES)):
            return "a push to main / master"
    if not specs and branch in (None, *MAIN_BRANCHES):
        return "a push of main / master or of a branch it cannot tell"
    return None


def ci_green(directory, pr, repo=None):
    """True when `gh pr checks` says every check passed (exit 0); anything else, a spent budget, or gh not running, is not green.
    The answer is kept for the rest of the decision, so a PR named twice is checked once."""
    if not directory:
        return False
    key = ("checks", pr, repo, directory)
    if BUDGET and key in BUDGET.cache:
        return BUDGET.cache[key]
    timeout = BUDGET.left() if BUDGET else CI_TIMEOUT
    if timeout < MIN_LEFT:
        return False
    cmd = ["gh", "pr", "checks"] + ([pr] if pr else []) + (["-R", repo] if repo else [])
    try:
        green = subprocess.run(cmd, cwd=directory, capture_output=True, text=True, timeout=timeout).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        green = False
    if BUDGET:
        BUDGET.cache[key] = green
    return green


def _substitutions(text):
    """The command texts inside $(...), backticks, <(...) and >(...): they run, also inside double quotes. Single quotes keep them as text."""
    found, i, n, single, double = [], 0, len(text), False, False
    while i < n:
        c = text[i]
        if c == "\\" and not single:
            i += 2
        elif single:
            single, i = c != "'", i + 1
        elif c == "'" and not double:  # inside double quotes a single quote is just a character
            single, i = True, i + 1
        elif c == '"':
            double, i = not double, i + 1
        elif c == "`":
            j = i + 1
            while j < n and text[j] != "`":
                j += 2 if text[j] == "\\" else 1
            found.append(text[i + 1:j])
            i = j + 1
        elif text[i:i + 2] in ("$(", "<(", ">("):
            depth, j = 1, i + 2
            while j < n and depth:
                depth += (text[j] == "(") - (text[j] == ")")
                j += 1
            found.append(text[i + 2:j - 1 if depth == 0 else j])
            i = j
        else:
            i += 1
    return found


def _runs_body(pre, rest):
    """True when the heredoc that starts after `pre` is fed to a shell or an interpreter (its body is code), or piped into one."""
    words = shell_words(re.split(CONNECTOR, pre)[-1])
    k = 0
    while k < len(words) and (re.match(r"^\w+=", words[k]) or os.path.basename(words[k]) in WRAPPERS - {"bash", "sh", "zsh"}):
        k += 1
    first = os.path.basename(words[k]) if k < len(words) else ""
    return bool(re.fullmatch(RUNS_STDIN, first) or re.search(r"\|\s*" + RUNS_STDIN + r"\b", rest))


def split_code(command):
    """(command with the data heredoc bodies cut out, inner command texts that run): the body of a heredoc fed to cat, git, tee... is
    text (and only an unquoted delimiter lets $(...) in it run); a body fed to a shell or an interpreter stays in the text as code.
    The inner texts are the $(...), backtick and <(...) contents and the commands of `git rebase -x / --exec`."""
    inner = []

    def cut(m):
        if _runs_body(m.group("pre"), m.group("rest")):
            return m.group(0)
        if not m.group("q"):
            inner.extend(_substitutions(m.group("body")))
        return m.group("pre") + m.group("hd") + m.group("rest")

    text = HEREDOC.sub(cut, command)
    inner += _substitutions(text)
    for seg in segments(text):
        words = seg.words or shell_words(str(seg))
        if words[:1] == ["git"]:
            sub, args, _ = _git_parts(words)
            if sub == "rebase":
                inner += [args[k + 1] for k, w in enumerate(args[:-1]) if w in ("-x", "--exec")] + [w[7:] for w in args if w.startswith("--exec=")]
    return text, inner


def _command_texts(command, depth=0):
    yield command
    if depth < MAX_DEPTH:
        for m in INNER.finditer(command):
            yield from _command_texts(m.group(2) if m.group(1) else m.group(4), depth + 1)
        for inner in split_code(command)[1]:
            yield from _command_texts(inner, depth + 1)


def _deny_segment(seg, here, cwd, policy):
    text, words = str(seg), shell_words(str(seg))
    extra = policy.get("autonomous") if isinstance(policy.get("autonomous"), dict) else {}
    added = extra.get("deny_commands") if isinstance(extra.get("deny_commands"), list) else []
    globs = DENY_COMMANDS + [g for g in added if isinstance(g, str)]
    if any(fnmatch.fnmatchcase(text, g) or fnmatch.fnmatchcase(text, g.rstrip(" *")) for g in globs):
        return f"'{text}' is on the autonomous mode deny list"
    why = None
    if words[:1] == ["git"]:
        sub, args, had_options = _git_parts(words)
        if sub == "push":
            why = _push_problem(args, here, had_options)
        elif sub in ("branch", "tag") and (_clustered(args, "d|D") or any(w.startswith("--del") and len(w) >= 5 for w in args)):
            why = f"deleting a {sub}"
        elif sub == "update-ref" and _clustered(args, "d"):
            why = "deleting a ref"
    elif words[:2] == ["gh", "api"]:
        explicit = re.search(r"(?:-X\s*|--method[\s=]\s*)([A-Za-z]+)", text)
        method = explicit.group(1).upper() if explicit else "POST" if re.search(r"\s(?:-f|-F|--field|--raw-field|--input)\b", text) else "GET"
        if method == "DELETE":
            why = "a DELETE through gh api"
        elif method != "GET" and re.search(r"/(?:merge|secrets|refs)\b", text):
            why = "a change to a merge, a secret or a ref through gh api"
        elif re.search(r"\bgraphql\b", text) and re.search(r"mergePullRequest|enablePullRequestAutoMerge|deleteRef|createRef|updateRef", text):
            why = "a merge or ref mutation through gh api graphql"
    if why:
        return f"'{text}' is {why}: never run unasked in autonomous mode"
    dev = os.path.expanduser(layers.dev_root(policy))
    dirs = extra.get("deny_dev_dirs") if isinstance(extra.get("deny_dev_dirs"), list) else []
    folders = [os.path.join(dev, d) for d in DENY_DEV_DIRS + [d for d in dirs if isinstance(d, str)]]
    folders = [f(p) for p in folders for f in (os.path.normpath, os.path.realpath)]
    if any(_word_in_folders(w, here, cwd, folders) for w in words):
        return "a path in the keys folder of the work root: never read in autonomous mode"
    return None


GIT_HIDES_PUSH = re.compile(r"\bgit\b[^;&|\n]*?(?:\s-c\s*alias\.|\s-c\s*remote\.[^\s=]*\.push|\sconfig\b[^;&|\n]*\bremote\.[^\s=]*\.push)", re.I)


def raw_deny(command, policy, cwd):
    """The deny list over the raw text, wherever a git / gh word sits in it (echo git push --force | sh, a list-form subprocess call):
    for the asks the guard raises because it cannot read what runs. Also an inline git alias or a remote.*.push setting, which hide a push."""
    plain = re.sub(r"""['"\\]""", "", command)
    if GIT_HIDES_PUSH.search(plain):
        return "an inline git alias or a remote.*.push setting hides which refs a push moves: never run unasked in autonomous mode"
    words = [w for w in re.split(r"[\s,\[\](){}]+", plain) if w]
    for i, w in enumerate(words):
        if os.path.basename(w) in ("git", "gh"):
            fragment = []
            for x in words[i:]:
                if re.search(r"[;&|]", x):
                    break
                fragment.append(x)
            why = _deny_segment(" ".join(fragment), cwd, cwd, policy)
            if why:
                return why
    return None


def autonomous_deny(command, policy, cwd):
    """A reason when the command line holds something autonomous mode never runs unasked, else None."""
    if GIT_HIDES_PUSH.search(re.sub(r"""['"\\]""", "", command)):
        return raw_deny(command, policy, cwd)
    texts = list(_command_texts(command))
    for text in texts:
        for seg, here in segments_in(expand_assigned(text), cwd):
            why = _deny_segment(seg, here, cwd, policy)
            if why:
                return why
    for text in texts:  # only when nothing else denied: this one runs `gh`
        for seg, here in segments_in(expand_assigned(text), cwd):
            words = shell_words(str(seg))
            if words[:3] == ["gh", "pr", "merge"]:
                rest = words[3:]
                repo = next((rest[i + 1] for i, w in enumerate(rest[:-1]) if w in ("-R", "--repo")), None)
                if not ci_green(here, (positional(rest, GH_MERGE_VALUE_OPTS) or [None])[0], repo):
                    return f"'{seg}': a merge needs green CI (gh pr checks passed) in autonomous mode; it is not green, the gh calls did not finish inside their {CI_TIMEOUT} s budget, or it could not be checked"
    return None


def merge_problem(reason, rule):
    """A reason when the merge gate's ask means the merge was not properly checked (no report, no way to tell, or a verdict that is not PASS)."""
    if rule in ("merge-without-review", "merge-unchecked") or (rule in GATE_RULES + ("merge-reviewed",) and "could not check" in reason):
        return "the merge gate could not check the review report"
    verdict = re.search(r"verdict (.+?) \[report:", reason)
    if verdict and verdict.group(1).strip().upper() != "PASS":
        return f"the review report verdict is {verdict.group(1).strip()}, not PASS"
    return None


def autonomous_verdict(event, policy, decision, reason, rule):
    """(decision, reason, rule, risk): judge()'s answer after autonomous mode. `risk` is set only for an ask turned into an allow
    (the `auto` line carries it). Marker writes deny with or without the marker; the rest needs the marker."""
    if decision == "deny":
        return decision, reason, rule, None
    why = marker_write(event, policy)
    if why:
        return "deny", why, "autonomous-marker", None
    if not autonomous_on(event.get("session")):
        return decision, reason, rule, None
    bash_event = event.get("tool") == "bash"
    why = None
    if decision == "ask":
        if rule == "secret-glob":
            why = "a glob that could expand to a secret file"
        else:
            why = merge_problem(reason, rule)
    if not why and bash_event:
        why = autonomous_deny(event.get("command", ""), policy, event.get("cwd"))
        if not why and decision == "ask" and rule in OPAQUE_ASKS:
            why = raw_deny(event.get("command", ""), policy, event.get("cwd"))
    if why:
        return "deny", why, "autonomous-deny", None
    if decision == "ask" and rule != "protected_paths":  # the setup's own rules (guard, hooks, policy, build/, installer, plugins) always ask
        return "allow", reason, rule, risk_of("ask", rule)
    return decision, reason, rule, None


def log_decision(tool, decision, rule):
    """One line per decision in AI_SETUP_GUARD_LOG (default ~/.ai-setup/guard.log; "off" disables): time, tool, decision, rule.
    The command is never written, it may hold a secret. A log that cannot be written must not change the decision."""
    path = os.environ.get("AI_SETUP_GUARD_LOG") or os.path.expanduser("~/.ai-setup/guard.log")
    if path == "off":
        return
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(path) and os.path.getsize(path) > 1_000_000:  # keep one previous file, not an endless log
            os.replace(path, path + ".1")
        with open(path, "a") as f:
            f.write("\t".join([datetime.datetime.now().isoformat(timespec="seconds"), tool, decision, rule]) + "\n")
    except OSError:
        pass


SECRET_VALUE = re.compile(r"(?i)\b(authorization:\s*(?:bearer|basic|token)?\s*|bearer\s+|"
                          r"[\w-]*(?:token|secret|passw(?:or)?d|api[_-]?key)[\w-]*\s*[=:]\s*)([^\s'\"]+)|"
                          r"\b(gh[pousr]_\w+|github_pat_\w+|sk-[\w-]{10,}|xox[abp]-[\w-]+|AKIA\w{12,})\b")


def looks_like_path(word):
    """A long string with slashes is kept when no part of it looks like a key: no + or =, every part under 40 chars,
    and none of 12+ chars mixing upper case, lower case and digits (base64 does; folder names rarely do)."""
    parts = [p for p in word.split("/") if p]
    return "/" in word and not re.search(r"[+=]", word) and all(
        len(p) < 40 and not (len(p) >= 12 and re.search(r"[A-Z]", p) and re.search(r"[a-z]", p) and re.search(r"\d", p))
        for p in parts)


def redact(command):
    """The command as it goes into the action log: secret-looking values replaced by ***, one line, at most 240 chars."""
    cut = len(command) > 2000  # the patterns are quadratic: a long command must not outlive the hook here
    if cut:
        command = command[:2000]
        command = command[:max(map(command.rfind, " \t\n")) + 1]  # drop the word the cut split: part of a key matches no pattern
    text = SECRET_VALUE.sub(lambda m: (m.group(1) + "***") if m.group(1) else "***", command)
    text = re.sub(r"\b[A-Za-z0-9+/_.-]{40,}={0,2}", lambda m: m.group(0) if looks_like_path(m.group(0)) else "***", text)
    text = " ; ".join(l.strip() for l in text.splitlines() if l.strip())
    return text if len(text) <= 240 and not cut else text[:237] + "..."


def notable(event, policy, decision, rule):
    """(risk, rule) of a command the user should see in the receipt, or None. Asked and denied ones are listed with
    their risk; an allowed one only when it ran outside the sandbox or matches the policy's log_commands."""
    if event.get("tool") != "bash":
        return (risk_of(decision, rule), rule) if decision != "allow" else None
    if decision != "allow":
        return risk_of(decision, rule), rule
    if rule == "outside-sandbox":
        return "medium", rule
    for seg in segments(event.get("command", "")):
        for pattern in policy.get("log_commands", []):
            if fnmatch.fnmatchcase(seg, pattern) or fnmatch.fnmatchcase(seg, pattern.rstrip(" *")):
                return "low", pattern
    return None


def actions_log_path(policy=None):
    """AI_SETUP_ACTIONS_LOG, else <dev_root>/logs/actions.log (dev_root of the layers, home when none sets one)."""
    given = os.environ.get("AI_SETUP_ACTIONS_LOG")
    if given:
        return os.path.expanduser(given)
    try:
        dev = layers.dev_root(load() if policy is None else policy)
    except (OSError, ValueError):
        dev = "~"
    return os.path.expanduser(os.path.join(dev, "logs", "actions.log"))


def action_text(event, reason=""):
    """What the action log shows of the command: redacted, one line; a merge the gate let through names the report it found."""
    text = redact(event.get("command", "")) if event.get("tool") == "bash" else event.get("name", "?")
    tag = REPORT_TAG.search(reason)
    return text + " " + tag.group(0) if tag else text


def write_action_line(session, risk, what, rule, text):
    """Append one line to the action log: time, session, RISK, what, rule, text. Never raises."""
    path = actions_log_path()
    if path == "off":
        return
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(path) and os.path.getsize(path) > 1_000_000:
            os.replace(path, path + ".1")
        with open(path, "a") as f:
            f.write("\t".join([datetime.datetime.now().isoformat(timespec="seconds"), session or "?",
                               risk.upper(), what, rule, text]) + "\n")
    except OSError:
        pass


def decide(event, policy=None, log=False, outcome=None):
    """(decision, reason). log=True is for the adapters that answer a real agent; tests and callers stay quiet.
    An ask that carries a tool_use_id leaves a pending marker (outcomes.py) so a later hook can record how it ended;
    outcome="unknown" is for an adapter that never hears the answer: the ask is followed by that line at once."""
    policy = policy or load()
    global BUDGET, SECRETS_CHECKED, DENIED
    alone = autonomous_on(event.get("session"))
    BUDGET = Budget(CI_TIMEOUT) if alone else None  # without the marker the merge gate keeps its own limits
    SECRETS_CHECKED, DENIED = event.get("tool") != "bash", None
    decision = reason = rule = auto = hit = None
    try:
        try:
            if log:  # only the adapters that answer an agent: they run in the main thread, where a signal can be handled
                signal.signal(signal.SIGALRM, _ring)
                clock(GUARD_SECONDS)
            decision, reason, rule = judge(event, policy)
            decision, reason, rule, auto = autonomous_verdict(event, policy, decision, reason, rule)
            if log and not auto:  # an auto line replaces the "ran" line
                hit = notable(event, policy, decision, rule)
        finally:
            if log:
                clock(0)
            BUDGET = None
    except TooSlow:
        clock(0)  # again: the alarm may have gone off before the line above ran
        if decision != "deny":
            decision, reason, rule = too_slow(alone)
        auto, hit = None, (risk_of(decision, rule), rule)
    reason = labelled(decision, reason, rule)
    if log:
        log_decision(event.get("tool", "?"), decision, rule)
        if auto or hit:  # a time-out logs the size only: redacting a huge command takes time too
            text = (f"(command of {len(event.get('command', ''))} chars, not judged in time)"
                    if rule == "guard-timeout" and event.get("tool") == "bash" else action_text(event, reason))
        if auto:
            write_action_line(event.get("session"), auto, "auto", rule, text)
        if hit:  # the receipt reads it; a later line may say how an ask ended: approved / declined / unknown (outcomes.py)
            what = {"allow": "ran", "ask": "asked"}.get(decision, decision)
            write_action_line(event.get("session"), hit[0], what, hit[1], text)
            if decision == "ask":
                import outcomes
                if event.get("tool_use_id"):
                    outcomes.write_marker(event["tool_use_id"], event.get("session"), hit[0], hit[1], text)
                if outcome:
                    write_action_line(event.get("session"), hit[0], outcome, hit[1], text)
    return decision, reason


def main():
    try:
        decision, reason = decide(json.load(sys.stdin), log=True, outcome="unknown")  # the OpenCode plugin never learns the answer
    except Exception as exc:  # a broken guard must not silently allow: ask instead
        decision, reason = "ask", f"policy guard failed ({exc}); confirm manually"
    print(json.dumps({"decision": decision, "reason": reason}))


if __name__ == "__main__":
    main()
