"""#1618: one capability table for every host.

The table (`hosts/host_caps.py`) is a READER of the registries that already
name hosts, plus the few authored cells nothing else can hold. These tests are
the guard: a host named by any registry without a row fails by name, cells are
total and typed, and the checks column reports exactly what `mode_for` does.
"""

import ast
import re
from pathlib import Path

import pytest

from daimon_briefing import checks_host, provenance
from daimon_briefing.hosts import host_caps, host_detect, skill_targets

PKG = Path(host_caps.__file__).resolve().parents[1]
REPO = PKG.parents[1]


def test_live_registries_are_all_covered():
    assert host_caps.unlisted() == {}


def _add(monkeypatch, mod, attr, value_fn):
    monkeypatch.setattr(mod, attr, value_fn(getattr(mod, attr)))


@pytest.mark.parametrize("source,patch", [
    ("hook-install", lambda mp: _add(
        mp, host_detect, "_hook_hosts",
        lambda f: (lambda: {**f(), "fakehost": {"files": (), "events": ()}}))),
    ("skill-targets", lambda mp: mp.setitem(
        skill_targets.HOSTS, "fakehost", skill_targets.HOSTS["codex"])),
    ("host-detect", lambda mp: mp.setitem(
        host_detect.HOST_SPECS, "fakehost", (".fake", "fake"))),
    ("provenance", lambda mp: mp.setattr(
        provenance, "HOSTS", provenance.HOSTS + ("fakehost",))),
    ("check-profiles", lambda mp: mp.setitem(
        checks_host.PROFILES, "fakehost", checks_host.PROFILES["codex"])),
    ("no-profile", lambda mp: mp.setitem(
        checks_host.NO_PROFILE, "fakehost", "no adapter")),
])
def test_a_host_named_by_any_registry_without_a_row_is_reported(
        monkeypatch, source, patch):
    patch(monkeypatch)
    assert host_caps.unlisted() == {source: {"fakehost"}}


def test_the_alias_is_normalised_not_reported():
    assert "claude" in skill_targets.HOSTS
    assert "claude" in host_detect.HOST_SPECS
    assert "claude" not in {h for s in host_caps.unlisted().values() for h in s}
    assert host_caps.ALIASES == {"claude": "claude-code"}


def test_exclusions_are_enumerated_with_a_reason():
    assert set(host_caps.EXCLUDED) == {"manual"}
    assert all(host_caps.EXCLUDED.values())
    assert set(host_caps.EXCLUDED).isdisjoint(host_caps.HOST_IDS)
    assert set(host_caps.EXCLUDED) <= set(provenance.HOSTS)


def test_no_alias_is_also_a_key_and_targets_are_rows():
    for alias, target in host_caps.ALIASES.items():
        assert alias not in host_caps.HOST_IDS
        assert target in host_caps.HOST_IDS


def test_rows_are_the_nine_decided_ids():
    assert host_caps.HOST_IDS == (
        "claude-code", "codex", "kimi", "antigravity", "gemini", "cursor",
        "windsurf", "hermes", "host-relay")
    assert host_caps.KINDS["hermes"] == "embedded"
    assert host_caps.KINDS["host-relay"] == "relay"


def test_cells_are_total_over_hosts_and_columns():
    table = host_caps.table()
    assert set(table) == set(host_caps.HOST_IDS)
    for host, row in table.items():
        assert set(row) == set(host_caps.COLUMNS), host


def test_every_cell_is_typed_and_explains_itself():
    for host, row in host_caps.table().items():
        for col, cell in row.items():
            where = (host, col)
            assert cell.state in ("supported", "unverified", "unsupported"), where
            if cell.state == "supported":
                assert cell.kind == "", where
            else:
                assert cell.reason.strip(), where
            if cell.state == "unsupported":
                assert cell.kind in ("no-adapter", "host-lacks"), where
            if cell.state == "unverified":
                assert cell.kind == "adapter-unmeasured", where


def test_hooks_cell_is_supported_exactly_for_hosts_with_a_hook_path():
    hooks = host_detect._hook_hosts()
    have = set(hooks) | set(host_caps.EXTERNAL_HOOK_HOSTS)
    cells = host_caps.table()
    got = {h for h, r in cells.items() if r["hooks"].state == "supported"}
    # hermes is the in-process embedded hook, the relay has no hook script.
    assert got == have | {"hermes"}
    assert cells["cursor"]["hooks"].kind == "no-adapter"
    assert cells["host-relay"]["hooks"].kind == "host-lacks"


def test_every_hook_host_is_in_exactly_one_of_profiles_and_no_profile():
    assert not set(checks_host.PROFILES) & set(checks_host.NO_PROFILE)
    for host in host_caps.HOST_IDS:
        if host == "host-relay":
            assert host in checks_host.PROFILES and host not in checks_host.NO_PROFILE
            continue
        assert (host in checks_host.PROFILES) != (host in checks_host.NO_PROFILE), host


def test_checks_cell_reports_the_effective_mode_mode_for_gives():
    for host, profile in checks_host.PROFILES.items():
        for intent in checks_host.INTENTS:
            cell, mode = host_caps.checks_cell(host, intent)
            assert mode == checks_host.mode_for(profile, intent), (host, intent)
            assert cell == host_caps.table()[host][f"checks.{intent}"]


def test_a_checks_cell_is_supported_only_for_a_measured_intent():
    for host, profile in checks_host.PROFILES.items():
        assert profile.measured <= set(checks_host.INTENTS), host
        for intent in checks_host.INTENTS:
            cell, mode = host_caps.checks_cell(host, intent)
            if cell.state == "supported":
                assert intent in profile.measured and mode != "unsupported", (
                    host, intent)
            else:
                assert cell.state == "unverified", (host, intent)


def test_the_transcribed_measured_sets():
    m = {h: set(p.measured) for h, p in checks_host.PROFILES.items()}
    assert m == {
        "claude-code": {"enforce"},
        "codex": {"enforce"},
        "windsurf": set(),
        "host-relay": {"enforce", "warn", "record-only"},
    }


def test_windsurf_and_codex_warn_read_unverified_with_unchanged_modes():
    cell, mode = host_caps.checks_cell("windsurf", "enforce")
    assert (cell.state, cell.kind, mode) == (
        "unverified", "adapter-unmeasured", "unsupported")
    cell, mode = host_caps.checks_cell("codex", "warn")
    assert (cell.state, cell.kind, mode) == (
        "unverified", "adapter-unmeasured", "record-only")
    cell, mode = host_caps.checks_cell("codex", "enforce")
    assert (cell.state, mode) == ("supported", "enforce")
    cell, mode = host_caps.checks_cell("kimi", "enforce")
    assert (cell.state, cell.kind, mode) == ("unsupported", "no-adapter", "unsupported")
    assert "Part 4" in cell.reason


def test_skills_cells_follow_skill_targets_and_the_unsupported_registry():
    cells = host_caps.table()
    assert cells["windsurf"]["skills.project"].state == "unverified"
    assert "unverified" in cells["windsurf"]["skills.project"].reason
    assert cells["windsurf"]["skills.global"].state == "supported"
    assert cells["cursor"]["skills.global"].state == "supported"
    assert cells["hermes"]["skills.global"].kind == "no-adapter"


def test_cursor_has_an_explicit_unsupported_row_never_silence():
    row = host_caps.table()["cursor"]
    for col in ("hooks", "mcp", "recall_hint", "brief", "session_end", "checks.enforce"):
        assert row[col].state == "unsupported" and row[col].kind == "no-adapter", col


def test_render_is_state_and_parenthesised_reason():
    assert host_caps.render(host_caps.Cell("supported", "", "")) == "supported"
    c = host_caps.Cell("unsupported", "host-lacks", "no prompt-time recall hook")
    assert host_caps.render(c) == "unsupported (no prompt-time recall hook)"


def test_the_table_is_never_imported_by_a_hook_shipped_file():
    shipped = list((PKG / "_hooks").glob("*.py")) + list((REPO / "hook").glob("*.py"))
    shipped += [PKG / "checks_host.py", PKG / "checks_runtime.py"]
    assert shipped
    for path in shipped:
        for node in ast.walk(ast.parse(path.read_text())):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""] + [a.name for a in node.names]
            assert not any("host_caps" in n for n in names), path


# ---- the docs matrix is still hand-written in this step: keep it honest ----

_DOC_LABELS = {
    "claude-code": "Claude Code", "kimi": "Kimi Code", "codex": "Codex",
    "windsurf": "Windsurf", "gemini": "Gemini CLI",
    "antigravity": "Antigravity", "cursor": "Cursor",
}


_ES = {"soportado": "supported", "no": "unsupported"}


@pytest.mark.parametrize("path", [
    "website/docs/reference/mcp.md",
    "website/i18n/es/docusaurus-plugin-content-docs/current/reference/mcp.md"])
def test_the_mcp_docs_matrix_names_every_host_with_the_tables_states(path):
    text = (REPO / path).read_text()
    rows = {}
    for line in text.splitlines():
        m = re.match(r"\| ([^|]+?) \| ([^|]+?) \| ([^|]+?) \|$", line)
        if m:
            rows[m.group(1).strip()] = (m.group(2).strip(), m.group(3).strip())
    table = host_caps.table()
    for host, label in _DOC_LABELS.items():
        assert label in rows, (path, label)
        mcp, hint = rows[label]
        word = lambda t: (_ES.get(t.split(" ")[0], t.split(" ")[0]))  # noqa: E731
        assert word(mcp) == table[host]["mcp"].state, (path, host)
        assert word(hint) == table[host]["recall_hint"].state, (path, host)


def test_a_host_in_neither_check_registry_raises_instead_of_answering():
    with pytest.raises(KeyError):
        host_caps.checks_cell("fakehost", "enforce")
