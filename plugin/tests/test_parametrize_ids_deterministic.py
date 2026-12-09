"""Parametrize values must be the same in every process that collects them.

pytest-xdist collects the suite once per worker and refuses to run when the
workers disagree on the node ids. An id built from a value minted at import
(a fresh uuid, a random number, the clock) differs between workers, so the
whole run aborts. Fixed literals keep the ids stable.

This census reads the test sources, not a second collection run: a
`parametrize` decorator may not contain a nondeterministic call, nor name a
module-level variable whose value comes from one.
"""

import ast
from pathlib import Path

TESTS = Path(__file__).parent

NONDETERMINISTIC = {
    ("uuid", "uuid1"), ("uuid", "uuid4"),
    ("time", "time"), ("time", "time_ns"), ("time", "monotonic"),
    ("datetime", "now"), ("datetime", "utcnow"), ("datetime", "today"),
    ("os", "urandom"), ("tempfile", "mkdtemp"), ("tempfile", "mkstemp"),
}
NONDETERMINISTIC_MODULES = {"random", "secrets"}


def _is_nondeterministic_call(node: ast.AST) -> bool:
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
        return False
    base = node.func.value
    # uuid.uuid4(), datetime.datetime.now(), random.choice(...)
    while isinstance(base, ast.Attribute):
        base = base.value
    if not isinstance(base, ast.Name):
        return False
    return (base.id in NONDETERMINISTIC_MODULES
            or (base.id, node.func.attr) in NONDETERMINISTIC
            or (isinstance(node.func.value, ast.Attribute)
                and (node.func.value.attr, node.func.attr) in NONDETERMINISTIC))


def _tainted(node: ast.AST) -> bool:
    return any(_is_nondeterministic_call(n) for n in ast.walk(node))


def _is_parametrize(dec: ast.AST) -> bool:
    target = dec.func if isinstance(dec, ast.Call) else dec
    return isinstance(target, ast.Attribute) and target.attr == "parametrize"


def offenders(source: str) -> list[int]:
    tree = ast.parse(source)
    module_taint = set()
    for stmt in tree.body:
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)) and stmt.value \
                and _tainted(stmt.value):
            targets = stmt.targets if isinstance(stmt, ast.Assign) \
                else [stmt.target]
            module_taint |= {t.id for t in targets if isinstance(t, ast.Name)}
    lines = []
    for node in ast.walk(tree):
        decs = getattr(node, "decorator_list", [])
        for dec in decs:
            if not _is_parametrize(dec):
                continue
            names = {n.id for n in ast.walk(dec) if isinstance(n, ast.Name)}
            if _tainted(dec) or names & module_taint:
                lines.append(dec.lineno)
    return lines


def test_the_census_sees_a_value_minted_at_import():
    src = ("import uuid, pytest\nNAME = f'{uuid.uuid4()}.x'\n"
           "@pytest.mark.parametrize('n', [NAME])\ndef test_a(n): ...\n")
    assert offenders(src) == [3]
    inline = ("import random, pytest\n"
              "@pytest.mark.parametrize('n', [random.random()])\n"
              "def test_a(n): ...\n")
    assert offenders(inline) == [2]
    fixed = ("import pytest\nNAME = 'a.x'\n"
             "@pytest.mark.parametrize('n', [NAME])\ndef test_a(n): ...\n")
    assert offenders(fixed) == []


def test_no_parametrize_value_is_minted_at_import():
    found = {}
    for path in sorted(TESTS.rglob("*.py")):
        lines = offenders(path.read_text(encoding="utf-8"))
        if lines:
            found[str(path.relative_to(TESTS))] = lines
    assert not found, (
        "parametrize values must be fixed literals, or pytest-xdist workers "
        f"collect different node ids and the run aborts: {found}")
