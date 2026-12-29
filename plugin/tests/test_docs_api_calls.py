"""Every call the Python API reference shows exists in the package.

A reader copies `name(...)` out of these texts. A name nothing defines is a
call that cannot work, so each one is resolved against the source: a dotted
name on its module, a bare name on `api` or among the functions and classes defined."""
import ast
import importlib
import importlib.util
import re
from pathlib import Path

import pytest

import daimon_briefing
from daimon_briefing import api

_SITE = Path(__file__).parents[2] / "website"
_ES = _SITE / "i18n/es/docusaurus-plugin-content-docs/current"
_PACKAGE = Path(daimon_briefing.__file__).parent
TEXTS = {
    "en": lambda: (_SITE / "docs/reference/python-api.md").read_text(encoding="utf-8"),
    "es": lambda: (_ES / "reference/python-api.md").read_text(encoding="utf-8"),
    "docstring": lambda: api.__doc__,
}
_FENCE = re.compile(r"```.*?```", re.S)
_SPAN = re.compile(r"`([^`]+)`")
_CALL = re.compile(r"([A-Za-z_][\w.]*)\(")


def _calls(text):
    """The names written as a call inside code, fenced or inline."""
    code = _FENCE.findall(text) + _SPAN.findall(_FENCE.sub("", text))
    return {name for part in code for name in _CALL.findall(part)}


def _defined():
    kinds = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    return {node.name for path in _PACKAGE.rglob("*.py")
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, kinds)}


def _exists(name, defined):
    head, _, last = name.removeprefix("daimon_briefing.").rpartition(".")
    if head and importlib.util.find_spec(f"daimon_briefing.{head}"):
        return hasattr(importlib.import_module(f"daimon_briefing.{head}"), last)
    return last in defined or hasattr(api, last)  # api binds some under its own name


@pytest.mark.parametrize("source", TEXTS)
def test_every_documented_call_exists(source):
    defined, calls = _defined(), _calls(TEXTS[source]())
    assert "host_preset" in {name.rpartition(".")[2] for name in calls}
    assert sorted(name for name in calls if not _exists(name, defined)) == []


@pytest.mark.parametrize("text, missing", [
    ("run `no_such_call(env)` first", ["no_such_call"]),
    ("run `api.no_such_call()` first", ["api.no_such_call"]),
    ("```python\napi.no_such_call()\n```", ["api.no_such_call"]),
    ("run `api.host_preset()` first", []),
    ("prose with no_such_call() outside code", []),
])
def test_the_check_sees_a_call_nothing_defines(text, missing):
    defined = _defined()
    assert [name for name in _calls(text) if not _exists(name, defined)] == missing
