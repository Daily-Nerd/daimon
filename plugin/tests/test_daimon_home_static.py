"""#1495: nothing but `daimon_home.py` spells the daimon home.

The runtime bug was never one wrong path. It was that each site computed
`Path.home() / ".daimon" / <store>` on its own, so each new store or hook
copied the literal and the copies drifted. This walks the syntax tree of the
package and of every hook script and fails on a new literal, so the class
cannot return unnoticed. Host directories (`.claude`, `.codex`, `.kimi-code`,
`.gemini`) are not daimon state and are not touched by this rule.
"""
import ast
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCANNED = (REPO / "plugin" / "daimon_briefing", REPO / "hook")
# The one file allowed to spell the default root, in all three copies.
RESOLVER = "daimon_home.py"
# Calls that build a filesystem path from their string arguments.
PATH_CALLS = {"Path", "PurePath", "PosixPath", "expanduser", "join", "joinpath"}


def _call_name(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Attribute):
        return func.attr
    return func.id if isinstance(func, ast.Name) else ""


def violations(source: str) -> list[tuple[int, str]]:
    """(line, why) for every place `source` builds the daimon home itself."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if (isinstance(node, ast.Constant) and node.value == ".daimon"):
            found.append((node.lineno, 'the ".daimon" directory name'))
        if isinstance(node, ast.Call) and _call_name(node) in PATH_CALLS:
            for arg in node.args:
                if (isinstance(arg, ast.Constant) and isinstance(arg.value, str)
                        and arg.value.startswith(("~/.daimon", "~\\.daimon"))):
                    found.append((arg.lineno, f"a path literal {arg.value!r}"))
    return sorted(found)


def _files():
    for base in SCANNED:
        yield from sorted(base.rglob("*.py"))


def test_the_scanner_sees_the_literals_it_exists_to_reject():
    bad = {
        'from pathlib import Path\nx = Path.home() / ".daimon" / "logs"\n': 1,
        'import os\nx = os.path.join(os.path.expanduser("~"), ".daimon")\n': 1,
        'from pathlib import Path\nx = Path("~/.daimon/checkpoints").expanduser()\n': 1,
        'import os\nx = os.path.expanduser("~/.daimon/env")\n': 1,
    }
    for source, count in bad.items():
        assert len(violations(source)) == count, source


def test_the_scanner_leaves_host_dirs_prose_and_help_text_alone():
    ok = [
        'from pathlib import Path\nx = Path.home() / ".codex" / "hooks"\n',
        'x = Path.home() / ".kimi-code"\n',
        '"""Checkpoints live under ~/.daimon/checkpoints."""\n',
        'parser.add_argument("--x", help="default ~/.daimon/env")\n',
        '# Path.home() / ".daimon"\nx = 1\n',
    ]
    for source in ok:
        assert violations(source) == [], source


def test_no_daimon_home_literal_outside_the_resolver():
    scanned = 0
    offenders = []
    for path in _files():
        scanned += 1
        if path.name == RESOLVER:
            continue
        for line, why in violations(path.read_text(encoding="utf-8")):
            offenders.append(f"{path.relative_to(REPO)}:{line}: {why}")
    assert scanned > 100, "the scan found almost nothing: wrong roots?"
    assert not offenders, (
        "build the path from daimon_home.sub(...) (or config.<store>_dir()), "
        "never from the home directory:\n" + "\n".join(offenders))


def test_the_resolver_is_the_only_file_that_has_the_literal():
    holders = [p.relative_to(REPO).as_posix() for p in _files()
               if p.name == RESOLVER]
    assert sorted(holders) == [
        "hook/daimon_home.py",
        "plugin/daimon_briefing/_hooks/daimon_home.py",
        "plugin/daimon_briefing/daimon_home.py"]
