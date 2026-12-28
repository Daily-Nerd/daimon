"""A staged temp file belongs to ONE writer from open to os.replace.

The stage name used to be `<name>.<pid>.tmp`, shared by every thread of a
process: a second stage truncating it between the first stage's write and
os.replace published a partial file and broke the first swap. Each stager
below gets that interleaving forced, and every module that stages must name
its file through `jsonl.stage_path`."""
import ast
import os
import sys
import threading
from pathlib import Path

import pytest

from daimon_briefing import checks_sync, jsonl, receipts, store

PKG = Path(jsonl.__file__).parent

STAGERS = {
    "jsonl._stage": jsonl._stage,
    "store._atomic_write": store._atomic_write,
    "receipts._atomic_write_text": receipts._atomic_write_text,
    "checks_sync._write_body": checks_sync._write_body,
}


@pytest.mark.skipif(sys.platform == "win32", reason="posix mode bits")
@pytest.mark.parametrize("name", sorted(STAGERS))
def test_two_threads_staging_one_file_never_share_the_staged_file(
        name, tmp_path, monkeypatch):
    stage = STAGERS[name]
    path = tmp_path / "target.json"
    path.write_text("seed\n", encoding="utf-8")
    first, second = '{"a":1}\n' * 50, '{"b":2}\n' * 50
    real_replace = os.replace
    errors, started = [], []

    def stage_second():
        try:
            stage(path, second)
        except OSError as exc:
            errors.append(exc)

    def replace(src, dst):
        if not started:
            other = threading.Thread(target=stage_second)
            started.append(other)
            other.start()
            other.join(timeout=5)  # runs to its own swap: the first stage is
        return real_replace(src, dst)  # still waiting to swap

    monkeypatch.setattr(os, "replace", replace)
    stage(path, first)
    for other in started:
        other.join(timeout=5)
    monkeypatch.undo()
    assert errors == []
    assert path.read_text(encoding="utf-8") in (first, second)
    assert not list(tmp_path.glob("*.tmp"))


def test_a_stage_name_is_unique_per_call_and_keeps_its_shape(tmp_path):
    path = tmp_path / "ledger.jsonl"
    one, two = jsonl.stage_path(path), jsonl.stage_path(path)
    assert one != two
    for staged in (one, two):
        assert staged.parent == path.parent
        assert staged.name.startswith(f"{path.name}.{os.getpid()}.")
        assert staged.name.endswith(".tmp")


# The recall rebuild stages a SQLite file into `recall.db.<pid>.tmp.<token>`:
# its own random token already makes it unique per call, and SQLite's
# `-journal` sidecars hang off that exact name.
_OWN_UNIQUE_NAME = {"recall.py"}


def _stage_name_builders(tree):
    """Nodes that put os.getpid() and a ".tmp" literal into one name."""
    for node in ast.walk(tree):
        if not isinstance(node, (ast.JoinedStr, ast.BinOp)):
            continue
        parts = list(ast.walk(node))
        pid = any(isinstance(n, ast.Call)
                  and isinstance(n.func, ast.Attribute)
                  and n.func.attr == "getpid" for n in parts)
        tmp = any(isinstance(n, ast.Constant) and isinstance(n.value, str)
                  and ".tmp" in n.value for n in parts)
        if pid and tmp:
            yield node


def test_no_module_builds_a_stage_name_outside_the_helper():
    offenders = []
    for source in sorted(PKG.rglob("*.py")):
        rel = source.relative_to(PKG)
        if "_hooks" in rel.parts or source.name in _OWN_UNIQUE_NAME:
            continue
        tree = ast.parse(source.read_text(encoding="utf-8"))
        for node in _stage_name_builders(tree):
            owner = next(
                (f.name for f in ast.walk(tree)
                 if isinstance(f, ast.FunctionDef)
                 and any(n is node for n in ast.walk(f))), "")
            if (rel.as_posix(), owner) != ("jsonl.py", "stage_path"):
                offenders.append(f"{rel}:{node.lineno}")
    assert sorted(set(offenders)) == []


def test_a_stage_name_stays_inside_the_declared_shapes(tmp_path):
    from daimon_briefing import surfaces
    token = jsonl.stage_path(tmp_path / "recall-delivery.jsonl").name.split(
        "recall-delivery.jsonl.", 1)[1]
    row = surfaces.match(f"logs/recall-delivery.jsonl.{token}")
    assert row is not None and row.owner == "recall_telemetry.record"
    assert surfaces.match(f"checkpoints/S-1.json.{token}") is not None
    assert surfaces.match("logs/recall-delivery.jsonl.bak.tmp") is None
