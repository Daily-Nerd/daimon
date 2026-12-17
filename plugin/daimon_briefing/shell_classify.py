"""One classifier for "did daimon run this shell command?" (#1580, #1584).

Pure text in, bool out. `runs_daimon(command)` takes the command field a host
recorded for a tool call (a string, or an argv list for Codex events) and says
whether that command RUNS daimon. It imports only the standard library, so the
parser is reviewed and tested without any host adapter, and a host changing its
transcript format never touches it.
"""

import re

# Which commands count as a daimon invocation is decided by the shell
# command classifier below (`runs_daimon`), one function for
# every host. A command is judged by what it RUNS, not by how its text reads.
# The measured trade-offs that shaped the older regex, kept here so the
# evidence survives it:
#   #512  a bare substring is wrong: `rg daimon cli.py` greps ABOUT daimon and
#         its output is a genuine witness (a blanket tool-row strip cost 9.5%
#         of the corpus's verifiable quotes; invocation-scoped detection 0.06%).
#   #781  a backtick is NOT a command substitution here: 127 of 127 corpus rows
#         flagged only by that delimiter were markdown prose, so a backtick span
#         stays literal text and only `$(...)` recurses.
#   #783  prose that starts a line with `daimon` (heredoc bodies, quoted
#         arguments) was ~2.3% of commands flagged only by prose. The scanner
#         closes it structurally: heredoc bodies and quoted strings are data.
#   #778  `timeout N daimon handoff` is the wrapper with real field usage.
#   #585  `sh -c '...'` puts a quote before the command; the script is read
#         from argv, so `rg "daimon" cli.py` stays data.
#   #591  provenance belongs on the message itself; until hosts supply it, this
#         inference is the interim.


_ENV_NAME = re.compile(r"[A-Za-z_]\w*=")
_SHELLS = ("sh", "bash", "dash", "ksh", "zsh")
_MAX_WRAPPER_DEPTH = 8
_DURATION = re.compile(r"\d+(?:\.\d+)?[smhd]?")
# Flags that take no value / take one value, per wrapper. A flag outside both
# tables makes the whole call opaque: an unknown option can consume the word
# that would otherwise be read as the command.
_TIMEOUT_FLAGS = {"f": False, "p": False, "v": False, "k": True, "s": True}
_TIMEOUT_LONG = {"--foreground": False, "--preserve-status": False, "--verbose": False,
                 "--kill-after": True, "--signal": True}
_SUDO_FLAGS = {"E": False, "H": False, "n": False, "S": False, "b": False, "k": False,
               "P": False, "A": False, "B": False, "u": True, "g": True, "C": True,
               "D": True, "h": True, "p": True, "r": True, "t": True, "T": True,
               "U": True, "R": True}
_SUDO_LONG = {"--preserve-env": False, "--set-home": False, "--non-interactive": False,
              "--stdin": False, "--background": False, "--reset-timestamp": False,
              "--askpass": False, "--bell": False, "--user": True, "--group": True,
              "--close-from": True, "--chdir": True, "--host": True, "--prompt": True,
              "--role": True, "--type": True, "--command-timeout": True,
              "--other-user": True, "--chroot": True}
# `sudo -s` and `-i` hand the command to a login shell as one string, which this
# parser does not model; they are absent from the tables on purpose.
# From `uv --help`, `uv run --help` and `uv tool run --help` (uv 0.8): value flag
# -> True, bare flag -> False. Global options are legal before the subcommand and
# after it, so every table below is built on the global one.
_UV_GLOBAL_SHORT = {"n": False, "q": False, "v": False, "V": False, "h": False}
_UV_GLOBAL_LONG = {
    "--no-cache": False, "--managed-python": False, "--no-managed-python": False,
    "--no-python-downloads": False, "--quiet": False, "--verbose": False,
    "--native-tls": False, "--offline": False, "--no-progress": False,
    "--no-config": False, "--help": False, "--version": False, "--cache-dir": True,
    "--color": True, "--allow-insecure-host": True, "--directory": True,
    "--project": True, "--config-file": True}
_UV_COMMON_SHORT = {**_UV_GLOBAL_SHORT, "w": True, "i": True, "f": True, "P": True,
                    "C": True, "p": True, "U": False}
_UV_COMMON_LONG = {
    **_UV_GLOBAL_LONG,
    "--isolated": False, "--no-env-file": False, "--no-index": False,
    "--upgrade": False, "--no-sources": False, "--reinstall": False,
    "--compile-bytecode": False, "--no-build-isolation": False, "--no-build": False,
    "--no-binary": False, "--refresh": False,
    "--env-file": True, "--with": True, "--with-editable": True,
    "--with-requirements": True, "--python-platform": True, "--index": True,
    "--default-index": True, "--index-url": True, "--extra-index-url": True,
    "--find-links": True, "--index-strategy": True, "--keyring-provider": True,
    "--upgrade-package": True, "--resolution": True, "--prerelease": True,
    "--fork-strategy": True, "--exclude-newer": True, "--exclude-newer-package": True,
    "--reinstall-package": True, "--link-mode": True, "--config-setting": True,
    "--config-settings-package": True, "--no-build-isolation-package": True,
    "--no-build-package": True, "--no-binary-package": True,
    "--refresh-package": True, "--python": True}
_UV_RUN_SHORT = {**_UV_COMMON_SHORT, "s": False, "m": False}
_UV_RUN_LONG = {
    **_UV_COMMON_LONG,
    "--all-extras": False, "--no-dev": False, "--dev": False, "--only-dev": False,
    "--no-default-groups": False, "--all-groups": False, "--no-editable": False,
    "--exact": False, "--inexact": False, "--active": False, "--no-sync": False,
    "--locked": False, "--frozen": False, "--script": False, "--gui-script": False,
    "--all-packages": False, "--no-project": False, "--module": False,
    "--extra": True, "--no-extra": True, "--group": True, "--no-group": True,
    "--only-group": True, "--package": True}
# `uvx` is `uv tool run`.
_UV_TOOL_SHORT = {**_UV_COMMON_SHORT, "c": True, "b": True}
_UV_TOOL_LONG = {**_UV_COMMON_LONG, "--from": True, "--constraints": True,
                 "--build-constraints": True, "--overrides": True}
_PYTHON_SHORT = {letter: False for letter in "BEIPSObdqsuvVhRxi"} | {"X": True, "W": True}
_PYTHON_LONG = {"--version": False, "--help": False, "--help-env": False,
                "--help-xoptions": False, "--help-all": False,
                "--check-hash-based-pycs": True}


def _skip_flag(args, pos, short, long_, seen=None):
    """Position after the option at args[pos], or None when it is not in the tables.

    Understands `--name=value`, `--name value`, `-xVALUE`, `-x VALUE` and a cluster
    of no-value letters (`-nH`), where a value-taking letter ends the cluster.
    Every letter or long name consumed is added to `seen`.
    """
    word = args[pos]
    if word.startswith("--"):
        name, eq, _ = word.partition("=")
        needs = long_.get(name)
        if needs is None:
            return None
        if seen is not None:
            seen.add(name)
        return pos + (1 if eq or not needs else 2)
    for i, letter in enumerate(word[1:], 1):
        needs = short.get(letter)
        if needs is None:
            return None
        if seen is not None:
            seen.add(letter)
        if needs:
            return pos + (1 if i < len(word) - 1 else 2)
    return pos + 1


def _options_end(args, pos, short, long_, seen=None):
    """Position of the first operand after the options, `--` consumed; None if opaque."""
    while pos < len(args) and args[pos].startswith("-") and args[pos] != "-":
        if args[pos] == "--":
            return pos + 1
        pos = _skip_flag(args, pos, short, long_, seen)
        if pos is None:
            return None
    return pos


def _binary(word):
    """Program name as the OS resolves it: no directory (either separator), any
    case, no .exe. The one normalizer for every comparison and returned word."""
    return re.split(r"[\\/]", word)[-1].lower().removesuffix(".exe")


_NO_COMMAND = "no command left"  # sentinel: the wrappers peeled to nothing


def _unwrap_prefix(argv, pos, budget):
    """(position of the first non-wrapper word, budget left), `_NO_COMMAND` when
    the wrappers leave nothing to run (`env`, `FOO=1`, `env | cut`), or None
    when opaque (an option the tables do not know, spent budget).

    Wrappers are peeled iteratively, so any nesting of VAR=val, env, timeout
    and sudo ends at the program that actually runs. Nothing is re-quoted: a
    shell script stays the single argv word it was. Each layer spends budget.
    """
    while budget > 0:
        while pos < len(argv) and _ENV_NAME.match(argv[pos]):
            pos += 1
        if pos >= len(argv):
            return _NO_COMMAND
        if not argv[pos].strip():
            return None
        binary = _binary(argv[pos])
        pos += 1
        if binary == "env":
            while pos < len(argv):
                word = argv[pos]
                if word == "--":
                    pos += 1
                    break
                if word in ("-i", "--ignore-environment") or _ENV_NAME.match(word):
                    pos += 1
                elif word in ("-u", "--unset") and pos + 1 < len(argv):
                    pos += 2
                elif word.startswith("--unset="):
                    pos += 1
                elif word.startswith("-"):
                    return None  # e.g. env -S splits a new command string
                else:
                    break
        elif binary in ("timeout", "gtimeout", "sudo"):
            short, long_ = ((_TIMEOUT_FLAGS, _TIMEOUT_LONG) if binary != "sudo"
                            else (_SUDO_FLAGS, _SUDO_LONG))
            pos = _options_end(argv, pos, short, long_)
            if pos is None:
                return None
            if binary != "sudo":  # timeout's DURATION precedes the command
                if pos >= len(argv) or not _DURATION.fullmatch(argv[pos]):
                    return None
                pos += 1
        else:
            return pos - 1, budget
        budget -= 1
    return None


def _shell_parse(args):
    """(has -c, has -s, index of the first operand) of a POSIX shell's argv, or
    None when an option is outside the tables (it may consume the apparent
    script). A cluster holding `o` or `O` (`-eo pipefail`) takes one operand per
    such letter."""
    has_c = has_s = False
    pos = 0
    while pos < len(args):
        flag = args[pos]
        if flag in ("--noprofile", "--norc", "--login", "--posix"):
            pos += 1
        elif flag in ("--rcfile", "--init-file"):
            pos += 2  # option and its argument, neither is the script
        elif flag in ("--", "-"):
            pos += 1
            break
        elif not flag.startswith(("-", "+")):
            break
        elif re.fullmatch(r"[-+][acefhiklmnoOpstuvxBCEHPT]+", flag):
            has_c = has_c or (flag.startswith("-") and "c" in flag)
            has_s = has_s or (flag.startswith("-") and "s" in flag)
            pos += 1 + flag.count("o") + flag.count("O")
        else:
            return None
    return has_c, has_s, pos


def _shell_script(args):
    """The word a POSIX shell interprets as its -c script, else None.

    Options and `--` may follow -c, and the first operand after them is the
    script. Without -c the operand is a script file, which is data.
    """
    parsed = _shell_parse(args)
    if parsed is None:
        return None
    has_c, _has_s, pos = parsed
    if not has_c:
        return ""
    return args[pos] if pos < len(args) else None


def _shell_reads_stdin(args):
    """True when a bare shell takes its script from stdin: no -c, and either no
    operand or -s. `bash script.sh <<EOF` hands the body to the script as data.
    Called after `_shell_script`, which already refused an unparseable argv."""
    has_c, has_s, pos = _shell_parse(args)
    return not has_c and (has_s or pos >= len(args))


def _is_daimon_module(name):
    return name == "daimon_briefing" or name.startswith("daimon_briefing.")


def _python_module_run(args):
    """True for `python [options] -m daimon_briefing`, False for any other run,
    None for an option outside the table.

    `c` in a cluster ends option parsing and its value is inline code, which is
    data. `m` takes the rest of its cluster or the next word as the module.
    """
    pos = 0
    while pos < len(args) and args[pos].startswith("-") and args[pos] != "-":
        word = args[pos]
        if word == "--":
            return False  # the operand is a script file
        if word.startswith("--"):
            pos = _skip_flag(args, pos, _PYTHON_SHORT, _PYTHON_LONG)
            if pos is None:
                return None
            continue
        for i, letter in enumerate(word[1:], 1):
            if letter == "c":
                return False
            if letter == "m":
                module = word[i + 1:] or (args[pos + 1] if pos + 1 < len(args) else "")
                return _is_daimon_module(module)
            needs = _PYTHON_SHORT.get(letter)
            if needs is None:
                return None
            if needs:
                pos += 1 if i < len(word) - 1 else 2
                break
        else:
            pos += 1
    return False


def _uv_target(args, uvx=False):
    """The argv `uv run`, `uv tool run` or `uvx` launches, None when opaque.

    Read from argv so a quoted option value cannot hide the program, and returned
    whole so the caller classifies it like any other command (`uv run bash -c ...`).
    Other subcommands (sync, add, pip, lock) launch nothing: [].
    """
    pos = 0
    tool = uvx
    if uvx:
        short, long_ = _UV_TOOL_SHORT, _UV_TOOL_LONG
    else:
        pos = _options_end(args, 0, _UV_GLOBAL_SHORT, _UV_GLOBAL_LONG)
        if pos is None:
            return None
        if args[pos:pos + 1] == ["tool"]:
            pos = _options_end(args, pos + 1, _UV_GLOBAL_SHORT, _UV_GLOBAL_LONG)
            short, long_ = _UV_TOOL_SHORT, _UV_TOOL_LONG
            tool = True
            if pos is None:
                return None
        else:
            short, long_ = _UV_RUN_SHORT, _UV_RUN_LONG
        if args[pos:pos + 1] != ["run"]:
            return []
        pos += 1
    seen = set()
    pos = _options_end(args, pos, short, long_, seen)
    if pos is None:
        return None
    rest = args[pos:]
    if tool and rest:
        # `uvx daimon[extra]@1.0` and `daimon>=0.5` are requirement specifiers
        # (PEP 508 / 440), not part of the command name.
        rest = [re.split(r"[@\[<>=!~;\s]", rest[0], maxsplit=1)[0] or rest[0], *rest[1:]]
    # -m / --module make the operand a module name, run by the interpreter.
    return ["python", "-m", *rest] if seen & {"m", "--module"} else rest


# ---- #1580: one classifier for "did daimon run this shell command?" ----
#
# Every host hands its command field to `is_daimon_tool_call`, which asks
# `runs_daimon`. A string is split into simple commands by `_scan_shell`
# (a bash-like scanner, not shlex: shlex cuts `#` mid-word and cannot see `$( )`
# or heredocs); an argv list (Codex events) skips the scan. Each simple command
# is unwrapped (VAR=val, env, timeout, sudo, uv, a shell's -c script) down to the
# program that actually runs, and only a program named `daimon` (or
# `python -m daimon_briefing`) counts. Ordinary arguments are data, so
# `rg daimon cli.py` is not an invocation and its output stays a witness.
#
# Scanner rules, each measured on the local corpus (173,514 command occurrences):
#   * quotes and heredoc bodies are data, so `git commit -m 'daimon brief'` and a
#     heredoc line that starts with `daimon` do not count. Exception: the body of
#     a heredoc consumed by a bare shell (`bash <<EOF`) is a script.
#   * `#` opens a comment only at the start of a word, as in bash.
#   * `; & | ( ) newline` end a command, and a leading `if then do while ! { }`
#     is skipped: the daimon-end checkpoint flow lives behind `then` and `do`.
#   * `$( )` recurses; a backtick span is literal (#781).
#   * a variable in the program word is opaque unless its tail is static
#     (`$HOME/.venv/bin/daimon`).
# `_Budget` bounds every kind of nesting (wrappers, `sh -c`, `$( )`) at once, so
# a hostile ladder ends as opaque instead of recursing.
#
# Opaque commands (an unknown option, an unterminated quote, a dynamic program
# word, spent budget) are NEVER dropped. They are flagged iff they name `daimon`
# as a standalone word, the same rule for every host. Measured: dropping would
# lose ~1,200 witnesses (0.7% of the corpus) to defend ~27 commands that name the
# word; flagging every mention would flag 177 directory names (`daimon-wt-x`).
# Residual: an obfuscated spelling inside an opaque command (`d""aimon`) is
# missed. That is adversarial, not accidental, and #591 is the real answer.
# Known gaps, measured at zero use: `nohup`, `nice`, `xargs`, `exec`, `eval`,
# `command`, and `D=.../daimon; $D x` (opaque, flagged only if the word shows).
_MAX_SHELL_NODES = 64
_RESERVED_WORDS = frozenset(("!", "{", "}", "if", "then", "else", "elif", "do", "while",
                             "until", "time", "fi", "done"))
_STANDALONE_DAIMON = re.compile(r"(?<![\w/.-])daimon(?![\w/.-])", re.IGNORECASE)
_PLAIN_RUN = re.compile(r"[^\\'\"$#\n \t<>&;|()]+")
_VAR_START = re.compile(r"[A-Za-z_{@*#?0-9]")
_DYNAMIC = ("\0", "\1")  # a `$( )` or a variable left inside a decoded word


class _Unparseable(Exception):
    """The command cannot be resolved to what it runs."""


class _Budget:
    __slots__ = ("nodes",)

    def __init__(self):
        self.nodes = _MAX_SHELL_NODES

    def spend(self):
        self.nodes -= 1
        if self.nodes < 0:
            raise _Unparseable("node budget")


def _quoted_end(text, i, close):
    """Index after the `close` quote of a literal that opened just before text[i]."""
    j = text.find(close, i)
    if j < 0:
        raise _Unparseable("unterminated quote")
    return j + 1


def _dollar_quote_end(text, i):
    """Index after a `$'...'` literal whose opener ends just before text[i]."""
    n = len(text)
    while i < n:
        if text[i] == "'":
            return i + 1
        i += 2 if text[i] == "\\" else 1
    raise _Unparseable("unterminated $'")


def _paren_end(text, i):
    """Index of the `)` closing a `$(` whose opener ends just before text[i]."""
    depth = 1
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "'":
            i = _quoted_end(text, i + 1, "'")
            continue
        if ch == '"':
            i = _double_quote_end(text, i + 1)
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise _Unparseable("unbalanced $(")


def _double_quote_end(text, i):
    """Index after the `"` closing a double-quoted string that opened before text[i]."""
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
        elif ch == '"':
            return i + 1
        elif ch == "$" and text.startswith("(", i + 1) and not text.startswith("((", i + 1):
            i = _paren_end(text, i + 2) + 1
        else:
            i += 1
    raise _Unparseable("unterminated double quote")


def _decode_double_quoted(body, subs):
    """The word a double-quoted body yields: escapes resolved, `$( )` collected
    into `subs`, variables left as a marker."""
    out = []
    k = 0
    while k < len(body):
        ch = body[k]
        if ch == "\\" and k + 1 < len(body):
            out.append(body[k + 1] if body[k + 1] in '"\\$`' else body[k:k + 2])
            k += 2
        elif ch == "$" and body.startswith("(", k + 1) and not body.startswith("((", k + 1):
            end = _paren_end(body, k + 2)
            subs.append(body[k + 2:end])
            out.append("\0")
            k = end + 1
        elif ch == "$" and _VAR_START.match(body[k + 1:k + 2] or " "):
            out.append("\1")
            k += 1
        else:
            out.append(ch)
            k += 1
    return "".join(out)


def _heredoc_body(text, i, delimiter, strip_tabs):
    """(body, index after the terminator line) for a heredoc whose body starts at
    text[i]. A missing terminator runs to the end, as in bash (which warns)."""
    n = len(text)
    start = i
    while i < n:
        j = text.find("\n", i)
        line = text[i:n if j < 0 else j]
        nxt = n if j < 0 else j + 1
        if (line.lstrip("\t") if strip_tabs else line) == delimiter:
            return text[start:i], nxt
        i = nxt
    return text[start:], n


def _scan_shell(text):
    """(simple commands, `$( )` scripts) of a shell script, or raise _Unparseable.

    A simple command is `(words, heredoc bodies)`. Words are decoded (quotes
    removed, so `"daimon"` and `d'ai'mon` are `daimon`); redirections and
    heredoc bodies leave the word list. One pass, linear in the text.
    """
    segments = []
    subs = []
    words = []
    bodies = []
    cur = []
    have = False
    skip = 0       # redirection targets still to swallow
    pending = []   # heredocs whose body starts at the next newline
    n = len(text)
    i = 0

    def end_word():
        nonlocal cur, have, skip
        if have:
            if skip:
                skip -= 1
            else:
                words.append("".join(cur))
        cur, have = [], False

    def end_command():
        nonlocal words, bodies
        end_word()
        if words:
            segments.append((words, bodies))
        words, bodies = [], []

    while i < n:
        ch = text[i]
        run = _PLAIN_RUN.match(text, i)
        if run:
            cur.append(run.group())
            have = True
            i = run.end()
        elif ch == "\\":
            if i + 1 >= n:
                cur.append("\\")
                have = True
                i += 1
            elif text[i + 1] == "\n":
                i += 2
            else:
                cur.append(text[i + 1])
                have = True
                i += 2
        elif ch == "'":
            end = _quoted_end(text, i + 1, "'")
            cur.append(text[i + 1:end - 1])
            have = True
            i = end
        elif ch == "$" and text.startswith("'", i + 1):
            end = _dollar_quote_end(text, i + 2)
            cur.append(text[i + 2:end - 1])
            have = True
            i = end
        elif ch == '"':
            end = _double_quote_end(text, i + 1)
            cur.append(_decode_double_quoted(text[i + 1:end - 1], subs))
            have = True
            i = end
        elif ch == "$" and text.startswith("((", i + 1):
            cur.append("\1")  # arithmetic: text, not a command
            have = True
            i = _paren_end(text, i + 2) + 1
        elif ch == "$" and text.startswith("(", i + 1):
            end = _paren_end(text, i + 2)
            subs.append(text[i + 2:end])
            cur.append("\0")
            have = True
            i = end + 1
        elif ch == "$" and text.startswith("{", i + 1) and "}" in text[i + 2:]:
            cur.append("\1")
            have = True
            i = text.index("}", i + 2) + 1
        elif ch == "$" and _VAR_START.match(text[i + 1:i + 2] or " "):
            cur.append("\1")
            have = True
            i += 1
        elif ch == "#" and not have:
            while i < n and text[i] != "\n":
                i += 1
        elif ch == "\n":
            end_command()
            i += 1
            while pending:
                delimiter, strip_tabs, sink = pending.pop(0)
                body, i = _heredoc_body(text, i, delimiter, strip_tabs)
                sink.append(body)
        elif ch in " \t":
            end_word()
            i += 1
        elif ch in "<>":
            # a file-descriptor number glued to the operator (`2>`) is not a word
            if have and "".join(cur).isdigit():
                cur, have = [], False
            else:
                end_word()
            if text.startswith("<<<", i):
                skip += 1
                i += 3
            elif text.startswith("<<", i):
                i += 2
                strip_tabs = text.startswith("-", i)
                i += strip_tabs
                while i < n and text[i] in " \t":
                    i += 1
                delimiter = []
                while i < n and text[i] not in " \t\n;&|()<>":
                    if text[i] in "'\"":
                        end = _quoted_end(text, i + 1, text[i])
                        delimiter.append(text[i + 1:end - 1])
                        i = end
                    elif text[i] == "\\":
                        delimiter.append(text[i + 1:i + 2])
                        i += 2
                    else:
                        delimiter.append(text[i])
                        i += 1
                if not delimiter:
                    raise _Unparseable("heredoc without delimiter")
                pending.append(("".join(delimiter), strip_tabs, bodies))
            elif text.startswith("(", i + 1):
                i += 1  # process substitution: the paren below ends a command
            else:
                i += 1
                while i < n and text[i] in "&|<>":
                    i += 1
                skip += 1
        elif ch == "&" and text.startswith(">", i + 1):
            end_word()
            i += 2 + text.startswith(">", i + 2)
            skip += 1
        elif ch in ";&|()":  # end a command
            end_command()
            i += 1
            while i < n and text[i] in ";&|" and ch in ";&|":
                i += 1
        else:  # a `#` inside a word, a lone `$`: ordinary characters
            cur.append(ch)
            have = True
            i += 1
    end_command()  # a heredoc opened on the last line has no body: nothing to read
    return segments, subs


def _run_argv(argv, bodies, budget, depth):
    """True when argv runs daimon, False when it does not, _Unparseable when it
    cannot be told."""
    if depth <= 0:
        raise _Unparseable("depth")
    unwrapped = _unwrap_prefix(argv, 0, depth)
    if unwrapped is None:
        raise _Unparseable("opaque wrapper")
    if unwrapped == _NO_COMMAND:
        return False
    start, depth = unwrapped
    program, *args = argv[start:]
    binary = _binary(program)
    if any(mark in binary for mark in _DYNAMIC):
        raise _Unparseable("dynamic program word")
    if binary == "daimon":
        return True
    if binary in _SHELLS:
        script = _shell_script(args)
        if script is None:
            raise _Unparseable("opaque shell option")
        if script:
            return _run_script(script, budget, depth - 1)
        if _shell_reads_stdin(args):
            return any([_run_script(body, budget, depth - 1) for body in bodies])
        return False
    if binary in ("uv", "uvx"):
        target = _uv_target(args, uvx=binary == "uvx")
        if target is None:
            raise _Unparseable("opaque uv option")
        return _run_argv(target, bodies, budget, depth - 1) if target else False
    if re.fullmatch(r"python[\d.]*t?", binary):
        module = _python_module_run(args)
        if module is None:
            raise _Unparseable("opaque python option")
        return module
    return False


def _run_script(text, budget, depth):
    """True when any command in the script runs daimon. A command that cannot be
    resolved matters only when no other proves a hit: then the script is opaque."""
    budget.spend()
    if depth <= 0:
        raise _Unparseable("depth")
    segments, subs = _scan_shell(text)
    hit = opaque = False
    for words, bodies in segments:
        while words and words[0] in _RESERVED_WORDS:
            words = words[1:]
        if not words:
            continue
        try:
            hit = _run_argv(words, bodies, budget, depth) or hit
        except _Unparseable:
            opaque = True
    for sub in subs:
        try:
            hit = _run_script(sub, budget, depth - 1) or hit
        except _Unparseable:
            opaque = True
    if opaque and not hit:
        raise _Unparseable("opaque command")
    return hit


def runs_daimon(command) -> bool:
    """Did this host command run daimon? `command` is a string or an argv list.

    Anything else, an empty command included, runs nothing the host reported.
    """
    if isinstance(command, str):
        text = command
    elif isinstance(command, list) and command and all(isinstance(w, str) for w in command):
        text = " ".join(command)
    else:
        return False
    if not text.strip():
        return False
    try:
        if isinstance(command, str):
            return _run_script(command, _Budget(), _MAX_WRAPPER_DEPTH)
        return _run_argv(command, (), _Budget(), _MAX_WRAPPER_DEPTH)
    except (_Unparseable, RecursionError):
        # RecursionError: a hostile nest of quotes and `$( )` deeper than the
        # interpreter allows. It is opaque like any other unresolvable text.
        return bool(_STANDALONE_DAIMON.search(text))
