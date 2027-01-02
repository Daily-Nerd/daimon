"""`jsonl.shared_read`: a request or ruling ledger is parsed once while its
file stands still. It keeps parsed rows and the health of a clean read, nothing
else, and is reached from three read sites only."""

import ast
import collections
import errno
import json
import os
from pathlib import Path

import pytest

import daimon_briefing
from daimon_briefing import (api, briefing, jsonl, pending, refutations,
                             requests, store)

PROJECTS = ("/p/shared-alpha", "/p/shared-beta", "/p/shared-gamma")
LEDGERS = ("requests.jsonl", "refutations.jsonl")


def _slug(project):
    return store.project_slug(project)


def _path(project, name):
    return store.bucket_dir(_slug(project)) / name


def _plant():
    """Every project asks the next one and holds a ruling of its own."""
    for i, project in enumerate(PROJECTS):
        other = PROJECTS[(i + 1) % len(PROJECTS)]
        requests.open_request(to=_slug(other), ask=f"ask number {i}",
                              why="because", channel="cli-agent",
                              project_dir=project)
        refutations.assert_ruling(
            subject=f"s{i}", verdict=f"ruling {i}", scope="sc",
            evidence=["issue:1"], channel="cli-agent", project_dir=project)


def _count_parses(monkeypatch):
    parses = collections.Counter()
    real = jsonl.read

    def read(path, *args, **kwargs):
        if Path(path).name in LEDGERS:
            parses[(Path(path).parent.name, Path(path).name)] += 1
        return real(path, *args, **kwargs)

    monkeypatch.setattr(jsonl, "read", read)
    return parses


# ---- cost ------------------------------------------------------------------


def test_a_pass_over_every_project_parses_each_ledger_once(
        tmp_checkpoint_dir, monkeypatch):
    _plant()
    parses = _count_parses(monkeypatch)
    rows = 0
    for project in PROJECTS:
        api.inbox_listing(project)
        rows += len(api.queue(project_dir=project)["rows"])
    assert rows >= 6
    assert set(parses) == {(_slug(p), n) for p in PROJECTS for n in LEDGERS}
    assert set(parses.values()) == {1}, dict(parses)


# ---- a changed file is read again ------------------------------------------


def _ledger(tmp_path, *rows):
    path = tmp_path / "requests.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


def _replace(path, text):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def test_a_file_that_stands_still_is_parsed_once(tmp_path, monkeypatch):
    path = _ledger(tmp_path, {"n": 1})
    parses = _count_parses(monkeypatch)
    first, second = jsonl.shared_read(path), jsonl.shared_read(path)
    assert first == second == jsonl.Read(jsonl.Health.OK, [{"n": 1}])
    assert sum(parses.values()) == 1


def test_an_append_is_seen(tmp_path):
    path = _ledger(tmp_path, {"n": 1})
    jsonl.shared_read(path)
    with path.open("a") as handle:
        handle.write('{"n": 2}\n')
    assert jsonl.shared_read(path).rows == [{"n": 1}, {"n": 2}]


def test_a_same_size_replace_is_seen(tmp_path):
    path = _ledger(tmp_path, {"n": 1})
    before = os.stat(path)
    jsonl.shared_read(path)
    _replace(path, '{"n": 7}\n')
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert os.stat(path).st_size == before.st_size
    assert jsonl.shared_read(path).rows == [{"n": 7}]


def test_a_removed_file_is_absent(tmp_path):
    path = _ledger(tmp_path, {"n": 1})
    jsonl.shared_read(path)
    path.unlink()
    assert jsonl.shared_read(path) == jsonl.Read(jsonl.Health.ABSENT, [])
    assert not jsonl._SHARED


def test_a_mode_change_is_read_again(tmp_path, monkeypatch):
    path = _ledger(tmp_path, {"n": 1})
    jsonl.shared_read(path)
    parses = _count_parses(monkeypatch)
    before = os.stat(path).st_ctime_ns
    while os.stat(path).st_ctime_ns == before:
        path.chmod(0o400)
        path.chmod(0o600)
    jsonl.shared_read(path)
    assert sum(parses.values()) == 1


def test_the_stat_is_taken_before_the_read(tmp_path, monkeypatch):
    """A write that lands during the read must not be filed under its key."""
    path = _ledger(tmp_path, {"n": 1})
    real = jsonl.read

    def read(p, *args, **kwargs):
        got = real(p, *args, **kwargs)
        _replace(path, '{"n": 2}\n{"n": 3}\n')
        return got

    monkeypatch.setattr(jsonl, "read", read)
    assert jsonl.shared_read(path).rows == [{"n": 1}]
    monkeypatch.setattr(jsonl, "read", real)
    assert jsonl.shared_read(path).rows == [{"n": 2}, {"n": 3}]


# ---- only a clean read is kept ---------------------------------------------


def _fail_with(code):
    def boom(_path):
        raise OSError(code, os.strerror(code))
    return boom


@pytest.mark.parametrize("text, health", [
    ('{"n": 1}\n<<<<<<< HEAD\n', jsonl.Health.UNREADABLE),
    ('{"n": 1}\n{"torn": \n{"n": 2}\n', jsonl.Health.DEGRADED),
])
def test_a_damaged_ledger_is_never_kept(tmp_path, monkeypatch, text, health):
    path = tmp_path / "requests.jsonl"
    path.write_text(text)
    parses = _count_parses(monkeypatch)
    assert jsonl.shared_read(path).health is health
    assert jsonl.shared_read(path) == jsonl.read(path)
    assert sum(parses.values()) == 3 and not jsonl._SHARED


def _busy(monkeypatch):
    monkeypatch.setattr(jsonl, "_read_bytes", _fail_with(errno.EBUSY))


def _denied(monkeypatch):
    monkeypatch.setattr(jsonl, "_read_bytes", _fail_with(errno.EACCES))


def _evicted(monkeypatch):
    monkeypatch.setattr(jsonl, "_is_dataless", lambda _st: True)


@pytest.mark.parametrize("fault, health", [
    (_busy, jsonl.Health.TRANSIENT),
    (_denied, jsonl.Health.UNREADABLE),
    (_evicted, jsonl.Health.TRANSIENT),
])
def test_a_failed_read_is_never_kept(tmp_path, monkeypatch, fault, health):
    """The fault clears without moving a stat: the next read must see that."""
    path = _ledger(tmp_path, {"n": 1})
    monkeypatch.setattr(jsonl.time, "sleep", lambda _s: None)
    with monkeypatch.context() as broken:
        fault(broken)
        assert jsonl.shared_read(path).health is health
        assert not jsonl._SHARED
    assert jsonl.shared_read(path).rows == [{"n": 1}]


def test_a_file_evicted_after_it_was_kept_is_not_served(tmp_path, monkeypatch):
    path = _ledger(tmp_path, {"n": 1})
    jsonl.shared_read(path)
    monkeypatch.setattr(jsonl.time, "sleep", lambda _s: None)
    monkeypatch.setattr(jsonl, "_is_dataless", lambda _st: True)
    assert jsonl.shared_read(path).health is jsonl.Health.TRANSIENT


# ---- what is kept stays what the file says ---------------------------------


def test_a_reader_that_changes_its_rows_changes_no_later_read(tmp_path):
    row = {"n": 1, "evidence": ["a"], "nested": {"deep": [{"x": 1}]}}
    path = _ledger(tmp_path, row)
    for _ in range(2):                        # the parsing call and a kept one
        got = jsonl.shared_read(path)
        got.rows[0]["n"] = 9
        got.rows[0]["evidence"].append("b")
        got.rows[0]["nested"]["deep"][0]["x"] = 2
        got.rows.append({"n": 3})
    assert jsonl.shared_read(path).rows == [row]


def test_what_is_kept_equals_a_fresh_read_after_every_reader_ran(
        tmp_checkpoint_dir):
    _plant()
    for project in PROJECTS:
        api.inbox_listing(project)
        api.queue(project_dir=project)
        pending.queue_with_notes(project_dir=project)
        pending.foreign_counts(project_dir=project)
        pending.foreign_queues(project_dir=project)
        requests.join(project)
        requests.inbox(project)
        requests.sender_join(project)
        requests.listing(project)
        refutations.records(project_dir=project)
        refutations.inherited_active(project)
        refutations.own_active_ruling_ids(project_dir=project)
        briefing.briefing_text(project_dir=project)
    assert {Path(p).name for p in jsonl._SHARED} == set(LEDGERS)
    for path, (_key, kept, _nested) in jsonl._SHARED.items():
        assert kept == jsonl.read(Path(path)), path


# ---- no other way in --------------------------------------------------------


def _calls(name):
    """(module, enclosing function) of every call of `name` in the package."""
    root = Path(daimon_briefing.__file__).parent
    found = set()
    for file in sorted(root.rglob("*.py")):
        if "_hooks" in file.parts:
            continue
        tree = ast.parse(file.read_text(encoding="utf-8"))
        module = ".".join(file.relative_to(root).with_suffix("").parts)
        for func in ast.walk(tree):
            if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(func):
                if not isinstance(node, ast.Call):
                    continue
                target = node.func
                if name == getattr(target, "attr",
                                   getattr(target, "id", None)):
                    found.add((module, func.name))
    return found


def test_the_shared_read_is_reached_from_three_sites_only():
    assert _calls("shared_read") == {
        ("requests", "events"),
        ("refutations", "read_events"),
        ("store.__init__", "_shared_foreign_ledger"),
    }
    assert _calls("_shared_foreign_ledger") == {
        ("requests", "_foreign_requests")}
    shared_foreign = set()
    root = Path(daimon_briefing.__file__).parent
    for func in ast.walk(ast.parse((root / "requests.py").read_text("utf-8"))):
        if isinstance(func, ast.FunctionDef):
            for node in ast.walk(func):
                if (isinstance(node, ast.Call)
                        and getattr(node.func, "id", "") == "_foreign_requests"
                        and any(k.arg == "shared" for k in node.keywords)):
                    shared_foreign.add(func.name)
    assert shared_foreign == {"join"}
