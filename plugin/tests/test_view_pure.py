"""`view.py` and `api.py` only read (#1132 PR 6a).

An AST pass, not a runtime check: no import of a module that exists to write,
no call that writes a file, creates a directory or appends to a ledger, and no
call of a writer verb. (`list.append` is not a ledger append, so the check is
on `jsonl.<writer>` and on the verbs by name.)
"""

import ast
from pathlib import Path

import pytest

import daimon_briefing

PKG = Path(daimon_briefing.__file__).parent
MODULES = ["view.py", "api.py"]

WRITER_MODULES = {"capture", "serializer", "harvest", "ledger_repair",
                  "buckets", "receipts", "configure", "serialize",
                  "skill_install", "codex_hooks", "kimi_hooks", "ledger"}
# The one named exception (D23, #1179): `api.heal_all` is the contract's first
# launcher, so api.py alone may import `serialize.heal` (the lock and the
# detached `daimon heal --all` child), `serialize.heal_host` (the verbs that
# call them) and `serialize.serialize_liveness` (the rows they fold). The first
# two write no cognitive content, and api.py itself still contains no writer
# call (`_violations` below). view.py gets no allowance, so the read view can
# never reach a launcher.
LAUNCHERS = {"api.py": {"serialize.heal", "serialize.heal_host",
                        "serialize.serialize_liveness"}}
JSONL_WRITERS = ("append", "append_lines", "replace", "rewrite")
WRITER_CALLS = {"write_checkpoint", "append_event", "append_verification",
                "record_forget_hits", "record_bucket_root", "mkdir",
                "write_text", "write_bytes", "unlink", "rmdir", "rename",
                "open_request", "propose", "confirm", "dismiss", "release",
                "assert_ruling", "scrub_event_fields", "publish_tombstone",
                "_atomic_write", "makedirs", "touch"}


# The parts of the pipeline package a reader may use: `carry` holds the item
# matching the view shares with the write side. Every other part, including one
# added later, counts as the writer package.
SERIALIZE_READ_PARTS = {"carry"}


def _tree(name):
    return ast.parse((PKG / name).read_text(encoding="utf-8"))


def _imported_modules(tree):
    """The imported modules by top name, and each part of the pipeline package
    as `serialize.<part>`, so an allowance names one part and not all of it."""
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level == 1 and node.module:
                head, *rest = node.module.split(".")
                if head != "serialize":
                    yield head
                    continue
                for part in rest[:1] or [a.name for a in node.names]:
                    if part not in SERIALIZE_READ_PARTS:
                        yield f"serialize.{part}"
            elif node.level == 1:
                for alias in node.names:
                    yield alias.name
        elif isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name.split(".")[0]


def _forbidden_imports(name, tree):
    return {m for m in _imported_modules(tree)
            if m.split(".")[0] in WRITER_MODULES} - LAUNCHERS.get(name, set())


@pytest.mark.parametrize("name", MODULES)
def test_no_writer_module_is_imported(name):
    assert not _forbidden_imports(name, _tree(name))


def test_only_api_may_import_the_heal_launcher():
    launchers = {"serialize.heal", "serialize.heal_host",
                 "serialize.serialize_liveness"}
    assert LAUNCHERS == {"api.py": launchers}
    src = ("from .serialize.heal import plan_all\nfrom .serialize import heal\n"
           "from .serialize.heal_host import heal_all\n"
           "from .serialize import serialize_liveness\n")
    assert _forbidden_imports("view.py", ast.parse(src)) == launchers
    assert _forbidden_imports("api.py", ast.parse(src)) == set()
    # a writer reached through the pipeline subpackage is the same writer
    for src in ("from .serialize import llm\n", "from . import serialize\n",
                "from .serialize.llm import chat\n",
                "from .serialize import capture\n",
                "from .serialize.harvest import run\n"):
        assert _forbidden_imports("view.py", ast.parse(src)), src
    for src in ("from .serialize import carry\n",
                "from .serialize.carry import twin_groups\n"):
        assert not _forbidden_imports("view.py", ast.parse(src)), src
    # a read-safe part does not carry a writer in beside it
    src = "from .serialize import carry, capture\n"
    assert _forbidden_imports("view.py", ast.parse(src)) == {"serialize.capture"}
    # the allowance is for the launchers alone: every other writer stays forbidden
    other = ast.parse("from .serialize import heal, capture\n")
    assert _forbidden_imports("api.py", other) == {"serialize.capture"}


def _violations(tree):
    bad = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name) and func.id == "open":
            mode = node.args[1] if len(node.args) > 1 else next(
                (k.value for k in node.keywords if k.arg == "mode"), None)
            if isinstance(mode, ast.Constant) and any(
                    c in str(mode.value) for c in "wax+"):
                bad.append(f"open({mode.value!r}) line {node.lineno}")
        if isinstance(func, ast.Attribute):
            if (isinstance(func.value, ast.Name) and func.value.id == "jsonl"
                    and func.attr in JSONL_WRITERS):
                bad.append(f"jsonl.{func.attr} line {node.lineno}")
            if func.attr in WRITER_CALLS:
                bad.append(f".{func.attr}() line {node.lineno}")
        if isinstance(func, ast.Name) and func.id in WRITER_CALLS:
            bad.append(f"{func.id}() line {node.lineno}")
    return bad


@pytest.mark.parametrize("name", MODULES)
def test_no_call_writes(name):
    assert _violations(_tree(name)) == []


def test_the_check_would_catch_a_writer():
    """Anti-vacuity: the same walk flags a module that writes."""
    src = ("import jsonl\nfrom . import capture\n"
           "jsonl.append(p, r)\nopen(p, 'a')\nstore.write_checkpoint(1, 2)\n"
           "d.mkdir()\nopen(p)\nitems.append(x)\n")
    tree = ast.parse(src)
    assert "capture" in set(_imported_modules(tree)) & WRITER_MODULES
    assert len(_violations(tree)) == 4        # not open(p), not items.append
