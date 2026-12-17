"""The shell command classifier has one home (#1584).

`runs_daimon` answers "did this host command run daimon" from the command text
alone. It lives in `shell_classify`, which imports nothing of the package, so
the parser can be reviewed and tested without any host adapter, and a change to
a host transcript format cannot touch it.
"""

import ast
import inspect

from daimon_briefing import shell_classify, transcript


def test_runs_daimon_is_defined_in_shell_classify():
    assert shell_classify.runs_daimon.__module__ == "daimon_briefing.shell_classify"
    assert shell_classify.runs_daimon("daimon brief") is True
    assert shell_classify.runs_daimon("rg daimon cli.py") is False


def test_shell_classify_imports_only_the_standard_library():
    tree = ast.parse(inspect.getsource(shell_classify))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0, "relative import of a package module"
            assert not (node.module or "").startswith("daimon_briefing")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("daimon_briefing")


def test_transcript_keeps_no_copy_of_the_classifier():
    assert not hasattr(transcript, "_command_runs_daimon")
    assert not hasattr(transcript, "_scan_shell")


def test_is_daimon_tool_call_asks_shell_classify_at_call_time(monkeypatch):
    seen = []
    monkeypatch.setattr(shell_classify, "runs_daimon",
                        lambda command: seen.append(command) or True)
    assert transcript.is_daimon_tool_call("Bash", "ls") is True
    assert seen == ["ls"]
