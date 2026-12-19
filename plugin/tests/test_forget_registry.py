"""PR 12: every forget step is a registry row, and the registry is two-way.

A deleter that is not a row, or a row whose step does not resolve, is the
hole the registry exists to close. Nothing here runs a forget; the run is
covered where the steps are called.
"""
import ast
import importlib
from pathlib import Path

from daimon_briefing import jsonl, surfaces

PKG = Path(surfaces.__file__).parent

# Public functions whose names look like deleters and are not. Two-way: an
# entry that stops existing fails, so the list cannot rot into a blind spot.
NON_DELETERS = {
    "redact.redact_text": "secret redaction of a string",
    "policy.redact_checkpoint": "admission redaction of a payload",
    "policy.scrub_forgotten_payload": "the pure splice the write gate runs",
    "policy.scrub_forgotten_fields": "the pure per-item splice",
    "display.forget_incomplete_note": "a sentence",
    "store.forget_hit_stats": "a counter read",
    "ledger_repair.scrub_forgotten_key": "the composite entry the steps feed",
}

_PREFIXES = ("forget_", "scrub_", "purge_", "redact_")

# Entry packages hold the verbs a person types, which call the steps; they are
# never a step themselves (read_layers ENTRY_PACKAGES).
_ENTRY_PACKAGES = ("cli", "mcp")


def _steps():
    for row in surfaces.SURFACES:
        for step in row.steps:
            yield row, step


def _dotted(path, pkg=PKG):
    """`store/__init__.py` -> `store`, `store/chunk_cache.py` ->
    `store.chunk_cache`, `serializer.py` -> `serializer` (the name a registry
    step uses)."""
    parts = list(path.relative_to(pkg).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _public_deleter_names(pkg=PKG):
    found = set()
    for path in sorted(pkg.rglob("*.py")):
        rel = path.relative_to(pkg).parts
        if "_hooks" in rel or "__pycache__" in rel or rel[0] in _ENTRY_PACKAGES:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        name = _dotted(path, pkg)
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) \
                    and not node.name.startswith("_") \
                    and node.name.startswith(_PREFIXES):
                found.add(f"{name}.{node.name}")
    return found


def test_the_deleter_scan_sees_inside_a_subpackage(tmp_path):
    """Anti-vacuity: a deleter in `pkg/sub.py` is named `pkg.sub.fn`, one in
    `pkg/__init__.py` is `pkg.fn`, and a private or unprefixed function is
    not a deleter."""
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("def purge_a():\n    pass\n")
    (tmp_path / "pkg" / "sub.py").write_text(
        "def purge_b():\n    pass\n\ndef _purge_c():\n    pass\n"
        "\ndef keep():\n    pass\n")
    (tmp_path / "top.py").write_text("def forget_d():\n    pass\n")
    assert _public_deleter_names(tmp_path) == {
        "pkg.purge_a", "pkg.sub.purge_b", "top.forget_d"}


def test_every_step_names_a_known_phase_call_and_scope():
    seen = list(_steps())
    assert seen, "the registry declares steps"
    for row, step in seen:
        assert step.phase in surfaces.PHASES, (row.shape, step)
        assert step.call in surfaces.CALLS, (row.shape, step)
        assert step.scope in surfaces.SCOPES, (row.shape, step)
        assert step.label.strip(), (row.shape, step)
        if step.done:
            assert "{n}" in step.done, (row.shape, step)


def test_every_step_resolves_to_a_callable():
    for row, step in _steps():
        module, _, attr = step.fn.rpartition(".")
        fn = getattr(importlib.import_module(f"daimon_briefing.{module}"),
                     attr, None)
        assert callable(fn), f"{row.shape}: {step.fn} does not resolve"


def test_every_forget_walker_row_declares_a_step():
    for row in surfaces.SURFACES:
        if row.walker == "forget":
            assert row.steps, f"{row.shape}: walker forget, no step"


def test_a_step_on_another_walker_is_a_publish_or_a_derived_one():
    for row, step in _steps():
        if row.walker != "forget":
            assert step.phase in ("publish", "derived"), (row.shape, step)


def test_every_public_deleter_is_a_registry_step_or_named_a_non_deleter():
    declared = {step.fn for _row, step in _steps()}
    found = _public_deleter_names()
    assert found - declared - set(NON_DELETERS) == set(), \
        "a deleter that is not a registry row"
    assert declared - found - {
        "recall.refresh_store_caches",
        "refutations.sync_armed_checks", "forget.write_tombstones",
        "forget.splice_checkpoint"} == set(), \
        "a step that is not a deleter by name or a declared non-deletion step"


def test_the_non_deleter_list_names_only_functions_that_exist():
    for dotted in NON_DELETERS:
        module, _, attr = dotted.rpartition(".")
        mod = importlib.import_module(f"daimon_briefing.{module}")
        assert callable(getattr(mod, attr, None)), dotted


def test_a_step_shared_by_two_rows_agrees_with_itself():
    by_fn = {}
    for _row, step in _steps():
        by_fn.setdefault(step.fn, set()).add(step)
    for fn, variants in by_fn.items():
        assert len(variants) == 1, f"{fn} declared two different ways"


def test_the_phases_are_ordered_tombstone_value_id_wholesale_derived():
    assert surfaces.PHASES == ("tombstone", "value", "id", "wholesale",
                               "derived")


def test_the_old_team_directory_is_no_surface_forget_knows():
    for path in ("team/R/authors/Ada/s1.json",
                 "team/R/projects/a/b/authors/Ada/s1.json"):
        assert surfaces.match(path) is None


def test_serialize_log_is_its_own_row_ahead_of_the_log_glob():
    row = surfaces.match("logs/serialize.log")
    assert row.shape == "logs/serialize.log"
    assert [s.fn for s in row.steps] == ["store.scrub_serialize_log"]
    assert surfaces.match("logs/other.log").delete == "exempt-no-plaintext"


# ---- a step that raised is a Reached that names the type, never the text ---

def test_a_raised_step_is_unreached_and_names_only_the_exception_type():
    secret = "the staging password is correct horse battery staple"
    try:
        raise ValueError(f"bad value {secret}")
    except ValueError as exc:
        got = jsonl.raised(exc)
    assert isinstance(got, jsonl.Reached)
    assert got.reached is False
    assert got.detail == "ValueError"
    assert secret not in repr(vars(got)) and secret not in str(list(got))


