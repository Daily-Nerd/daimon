"""#1580: one string classifier decides "did daimon run this command?" for every host.

A command is judged by what it RUNS, not by how its text reads. Every host adapter
feeds the host's command field to `transcript.is_daimon_tool_call`, so the same
spelling gives the same answer on Claude Code, Codex, Hermes, Kimi, Windsurf and
Antigravity. Cases below cite the corpus finding or the issue that earned them.
"""
import json
from pathlib import Path

import pytest

from daimon_briefing import transcript

SRC = Path(transcript.__file__).read_text(encoding="utf-8")


def own(command) -> bool:
    return transcript.is_daimon_tool_call("Bash", command)


# (command, runs daimon). Every row holds for a plain string AND inside
# ['/bin/zsh', '-lc', script].
SCRIPTS = [
    # #1580 and its comment: wrapper spellings the regex never knew
    ("sudo -E daimon brief", True),
    ("env FOO=1 daimon brief", True),
    ("uv --directory plugin run daimon brief", True),
    ("cd x && timeout -s TERM 60 daimon handoff", True),
    ("uv \\\nrun --project plugin daimon brief", True),
    ("uvx daimon[extra] brief", True),
    ("bash -eo pipefail -c 'daimon brief'", True),
    # separators: a word is a command when a shell would run it
    ("daimon; echo ok", True),
    ("daimon|cat", True),
    ("(daimon)", True),
    ("echo $(daimon brief)", True),
    ('echo "$(daimon brief)"', True),
    ("daimon >/dev/null 2>&1", True),
    ("daimon 2>&1 | head", True),
    ("daimon &> out.log", True),
    ("echo a#b && daimon brief", True),
    ("daimon brief # don't run slow", True),
    # control flow and function bodies: 269 corpus rows, the daimon-end flow
    ("if true; then daimon brief; fi", True),
    ('if [ -n "$X" ]; then daimon write-checkpoint --stdin < f.json; fi', True),
    ("for i in 1; do daimon brief; done", True),
    ("for i in 1 2; do daimon resolve x; done", True),
    ("while true; do daimon brief; done", True),
    ('r(){ daimon resolve "$1"; }; r x', True),
    ("! daimon brief", True),
    ("case $x in a) daimon brief ;; esac", True),
    # the program word keeps a static tail behind a variable prefix
    ("$HOME/x/.venv/bin/daimon ruling list", True),
    ("/usr/local/bin/daimon recall --json foo | head", True),
    # a nested shell is classified by the same function
    ("bash -c 'cd x && daimon brief'", True),
    ('sh -c "timeout 5 daimon brief"', True),
    ("bash <<'EOF'\ndaimon brief\nEOF", True),
    ("sh -s <<EOF\ndaimon brief\nEOF", True),
    # prose, data and look-alikes stay data
    ("rg daimon cli.py", False),
    ("git commit -m 'daimon brief'", False),
    ('echo "daimon brief"', False),
    ("rg -n 'a|daimon x' f", False),
    ("cat > f <<'EOF'\ndaimon brief\nEOF", False),
    ("cat <<'EOF'\ndaimon brief is documented\nEOF", False),
    ("cat <<EOF\ndaimon\nEOF", False),
    ("cat <<-EOF\n\tdaimon brief\n\tEOF", False),
    ("git commit -m 'subject\n\ndaimon brief fixes it'", False),
    ('git commit -m "subject\n\ndaimon brief fixes it"', False),
    ("echo a#b", False),
    ("curl http://x/#frag", False),
    ("echo hi # daimon brief", False),
    ("echo `daimon brief`", False),  # #781: a backtick span is prose
    ("uv sync", False),
    ("python -c 'daimon'", False),
    ("python script.py daimon", False),
    ("sudo -u daimon ls", False),
    ("cd ~/daimon-wt/plugin && ls", False),
    ("bash script.sh <<EOF\ndaimon brief\nEOF", False),  # stdin of a script file is data
    ("DAIMON_HOME=/tmp/x", False),  # an assignment launches nothing
    ("echo $'a\\' # b' && daimon brief", True),
    # `env` with nothing to run is not opaque (111 corpus rows)
    ("env | rg daimon", False),
    ("env", False),
    # unparseable text: flagged iff it names daimon as a word, never dropped
    ("env -S 'daimon brief' # x", True),
    ("env -S 'echo x'", False),
    ("sh -lc 'broken quote", False),
    ("uvx daimon brief 'unterminated", True),
    ("$X daimon", True),
    ("$X y", False),
    ("cd ~/daimon-wt/plugin && $X y", False),
    ("bash --unknown-option -c 'daimon brief'", True),
    ("D=daimon; $D resolve x", True),
]


@pytest.mark.parametrize("command,runs", SCRIPTS, ids=[c[0][:48] for c in SCRIPTS])
def test_a_command_string_is_judged_by_what_it_runs(command, runs):
    assert own(command) is runs


@pytest.mark.parametrize("command,runs", [c for c in SCRIPTS if "\n" not in c[0] or c[1]],
                         ids=[c[0][:48] for c in SCRIPTS if "\n" not in c[0] or c[1]])
def test_a_shell_wrapper_argv_reaches_the_same_classifier(command, runs):
    assert transcript.is_daimon_tool_call("CommandExecution", ["/bin/zsh", "-lc", command]) is runs


def test_uvx_with_extras_inside_zsh_lc_is_daimon():
    assert own(["/bin/zsh", "-lc", "uvx daimon[extra] brief"])


ARGV = [
    (["timeout", "60", "daimon", "brief"], True),
    (["sudo", "-E", "daimon", "brief"], True),
    (["/bin/zsh", "-lc", "cd x && sudo -E daimon brief"], True),
    (["bash", "-lc", "env FOO=1 uv --directory plugin run daimon brief"], True),
    (["/bin/zsh", "-lc", "rg daimon cli.py"], False),
    (["printf", "%s", "text; daimon brief"], False),
    (["env", "ONLY_FLAG=1"], False),
    (["env", "-S", "daimon brief"], True),
    (["env", "-S", "echo x"], False),
    (["bash", "-c"], False),
    (["uv", "run"] * 20 + ["daimon", "brief"], True),
    (["uv", "run"] * 20 + ["rg", "x"], False),
]


@pytest.mark.parametrize("argv,runs", ARGV, ids=[" ".join(a)[:48] for a, _ in ARGV])
def test_an_argv_command_is_judged_by_what_it_runs(argv, runs):
    assert own(argv) is runs


def _nest(inner, layers):
    script = inner
    for _ in range(layers):
        script = "sh -c '" + script.replace("'", "'\\''") + "'"
    return script


def test_nested_shells_share_one_depth_budget_and_end_opaque():
    assert own(_nest("daimon brief", 3))
    assert own(_nest("rg x", 3)) is False
    # beyond the budget the command is opaque: no recursion error, no drop.
    assert own(_nest("rg x", 12)) is False
    assert own(_nest("daimon brief", 12)) is True  # opaque, names daimon


def test_command_substitution_ladders_end_opaque_not_recursive():
    ladder = "echo " + "$(echo " * 100 + "rg x" + ")" * 100
    assert own(ladder) is False
    assert own("echo " + "$(echo " * 100 + "daimon brief" + ")" * 100) is True


def test_a_megabyte_command_is_classified_in_one_pass():
    assert own("echo " + "x" * 1_000_000) is False
    assert own("echo " + "x" * 1_000_000 + " && daimon brief") is True


def test_an_empty_or_non_string_command_is_not_daimon():
    for value in (None, "", "   ", 12, [], [1], {"a": 1}):
        assert own(value) is False


# A bypass kept as a known gap: eval is a wrapper with zero measured use.
def test_eval_is_a_known_unrecognised_wrapper_that_still_names_the_word():
    assert own('eval "daimon brief"') is False


# --- host parity: every adapter reaches the same classifier -------------------


def _jsonl(path, rows):
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return path


def _claude(tmp, command):
    return _jsonl(tmp / "c.jsonl", [
        {"type": "assistant", "uuid": "a-1", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "T", "name": "Bash", "input": {"command": command}}]}}])


def _kimi(tmp, command):
    return _jsonl(tmp / "k.jsonl", [
        {"type": "metadata", "protocol_version": "1.0"},
        {"type": "context.append_loop_event", "uuid": "u", "event": {
            "type": "tool.call", "uuid": "u-call", "turnId": "1", "step": 1, "stepUuid": "s",
            "toolCallId": "c", "name": "Bash", "args": {"command": command}}}])


def _windsurf(tmp, command):
    return _jsonl(tmp / "w.jsonl", [
        {"type": "run_command", "status": "done", "run_command": {"command": command}}])


def _antigravity(tmp, command):
    return _jsonl(tmp / "a.jsonl", [
        {"type": "PLANNER_RESPONSE", "step_index": 1, "tool_calls": [
            {"name": "run_command", "args": {"CommandLine": command}}]}])


def _codex_string(tmp, command):
    return _jsonl(tmp / "x.jsonl", [{"type": "response_item", "payload": {
        "type": "function_call", "name": "exec_command", "call_id": "r",
        "arguments": json.dumps({"cmd": command})}}])


def _codex_argv(tmp, command):
    return _jsonl(tmp / "y.jsonl", [{"type": "event_msg", "payload": {
        "type": "item_completed", "item": {
            "type": "CommandExecution", "id": "e", "command": ["/bin/zsh", "-lc", command],
            "aggregated_output": "out"}}}])


def _hermes(tmp, command, monkeypatch):
    class Db:
        def get_messages_as_conversation(self, sid):
            return [{"role": "assistant", "content": "x", "tool_calls": [
                {"id": "t", "function": {"name": "terminal",
                                         "arguments": json.dumps({"command": command})}}]}]

    monkeypatch.setattr(transcript, "_load_session_db", Db)
    return transcript.from_session("s")


FILE_HOSTS = {"claude": _claude, "kimi": _kimi, "windsurf": _windsurf,
              "antigravity": _antigravity, "codex-string": _codex_string,
              "codex-argv": _codex_argv}
PARITY = [
    ("sudo -E daimon brief", True),
    ("cd x && timeout -s TERM 60 daimon handoff", True),
    ("daimon|cat", True),
    ("if true; then daimon brief; fi", True),
    ("rg daimon cli.py", False),
    ("cat > f <<'EOF'\ndaimon brief\nEOF", False),
]


@pytest.mark.parametrize("command,runs", PARITY, ids=[c[:40] for c, _ in PARITY])
@pytest.mark.parametrize("host", [*FILE_HOSTS, "hermes"])
def test_every_host_adapter_gives_the_same_answer(host, command, runs, tmp_path, monkeypatch):
    if host == "hermes":
        msgs = _hermes(tmp_path, command, monkeypatch)
    else:
        msgs = transcript.from_file(FILE_HOSTS[host](tmp_path, command))
    calls = [m for m in msgs if m.get("tool_call")]
    assert calls, host
    assert all(bool(m.get("daimon_output")) is runs for m in calls), host


def test_an_unparseable_codex_command_is_retained_and_flagged_by_the_word_rule(tmp_path):
    for command, runs in (("uvx daimon brief 'unterminated", True), ("sh -lc 'broken quote", False)):
        msgs = transcript.from_file(_codex_string(tmp_path, command))
        assert [bool(m.get("daimon_output")) for m in msgs] == [runs], command


# --- structure: one classifier, nothing left behind ---------------------------


def test_no_second_classifier_is_left_in_the_transcript_module():
    for dead in ("_DAIMON_CMD_RE", "_argv_words", "_codex_shell_commands",
                 "_strip_shell_comment", "import shlex"):
        assert dead not in SRC, dead


# --- scanner edges: each is a shape bash accepts that a naive split gets wrong ---

SCANNER_EDGES = [
    ("'' daimon brief", True),                          # blank program word is opaque
    ("bash --unknown-option <<EOF\ndaimon brief\nEOF", True),  # opaque, names daimon
    ("echo $'abc", False),                             # unterminated $'
    ("echo $'abc' && daimon brief", True),
    ("echo $(echo \\) ) && daimon brief", True),
    ("echo $(echo 'a)b') && daimon brief", True),
    ('echo $(echo "a)b") && daimon brief', True),
    ("echo $(daimon brief", True),                     # unbalanced $( is opaque, names it
    ("echo $(rg x", False),
    ('echo "a\\"b" && daimon brief', True),
    ('echo "a\\nb \\$X" && daimon brief', True),
    ('echo "unterminated daimon', True),
    ("cat <<EOF\ndaimon brief", False),                # unterminated heredoc is data to EOF
    ("cat << EOF\ndaimon brief\nEOF\ndaimon brief", True),
    ("cat <<\\EOF\ndaimon brief\nEOF", False),
    ("cat <<", False),
    ("cat <<\"EOF\"\ndaimon x\nEOF", False),
    ("echo a\\", False),
    ("echo $((1 + 2)) && daimon brief", True),
    ("echo $((1<<2))\ncat <<EOF\ndaimon x\nEOF", False),
    ("${HOME}/.venv/bin/daimon brief", True),
    ("${HOME/daimon brief", True),  # no closing brace: the static tail is daimon
    ("daimon <<< 'x'", True),
    ("diff <(daimon a) <(daimon b)", True),
    ("echo $ && daimon brief", True),
    ("echo a# b && daimon brief", True),
    ("cat <<A <<B\ndaimon one\nA\ndaimon two\nB\ndaimon brief", True),
    ("env FOO=1", False),
    ("timeout 5", False),
    ("daimon 2>&1 | head && rg daimon x", True),
    ("rg x 2> /dev/null; daimon brief", True),
    ("bash -c 'rg x' <<EOF\ndaimon brief\nEOF", False),
    ("bash -ceo pipefail 'daimon brief'", True),
    ("bash +eo pipefail -c 'daimon brief'", True),
    ("bash --rcfile x -c 'daimon brief'", True),
    ("bash -c", False),
    ("uv --bogus run daimon brief", True),
    ("uv --quiet tool --bogus run daimon", True),
    ("uv tool run --bogus daimon", True),
    ("uv run -m --bogus daimon_briefing", False),
    ("sudo --bogus daimon brief", True),
    ("python3 --bogus -m daimon_briefing", False),
    ("uv run bash <<EOF\ndaimon brief\nEOF", True),
    ("sudo bash <<EOF\ndaimon brief\nEOF", True),
]


@pytest.mark.parametrize("command,runs", SCANNER_EDGES, ids=[c[:40] for c, _ in SCANNER_EDGES])
def test_scanner_edges(command, runs):
    assert own(command) is runs


def test_more_command_substitutions_than_the_node_budget_end_opaque():
    many = "echo " + " ".join("$(echo %d)" % n for n in range(100))
    assert own(many) is False
    assert own(many + " && daimon brief") is True  # opaque, but names daimon
    # a hit found before the budget is spent is a hit
    assert own("daimon brief; " + many) is True


def test_deeply_nested_quotes_and_substitutions_are_opaque_not_a_crash():
    nest = "echo " + '"$(' * 600 + "rg x" + ')"' * 600
    assert own(nest) is False
    assert own(nest + " daimon") is True
