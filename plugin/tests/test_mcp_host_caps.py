"""#1036 parity: the per-host capability table for the read-only MCP server
and the recall hint's tool form.

The rule the maintainer stated: a host-facing change ships for every
supported host in the same PR or not at all, with an explicit unsupported
row where a host cannot support it — never silence. This table IS that
explicit row set, in code, so a new host cannot be wired without one. Since
#1618 this module is a PROJECTION of `hosts/host_caps.py` (the one capability
table); the census that ties every registry to a row lives in
tests/test_host_caps.py. What these tests pin is the projection: the keys are
the table's rows and the strings the six original hosts always rendered are
byte-identical.
"""

from daimon_briefing import cli
from daimon_briefing.hosts import host_caps, host_mcp_caps

# Every installer-registered host plus the rows #1618 added (cursor as an
# explicit unsupported row, hermes embedded, host-relay).
_INSTALLER_HOSTS = (set(cli._HOOK_HOSTS) | {"claude-code", "gemini"}
                    | {"cursor", "hermes", "host-relay"})

_SUP = "supported"
_NOHOOK = "unsupported (no prompt-time recall hook)"
_BRIEF = "supported (SessionStart hook runs daimon brief)"
_GOLDEN = {
    "claude-code": {"mcp": _SUP, "hint": _SUP, "brief": _BRIEF},
    "kimi": {"mcp": _SUP, "hint": _SUP,
             "brief": "supported (first UserPromptSubmit runs daimon brief)"},
    "codex": {"mcp": _SUP, "hint": _SUP, "brief": _BRIEF},
    "windsurf": {"mcp": _SUP, "hint": _NOHOOK,
                 "brief": "unsupported (no briefing hook; the agent calls "
                          "daimon_brief over MCP)"},
    "gemini": {"mcp": _SUP, "hint": _NOHOOK, "brief": _BRIEF},
    "antigravity": {"mcp": _SUP, "hint": _NOHOOK, "brief": _BRIEF},
}


def test_the_table_is_the_capability_tables_row_set():
    assert set(host_mcp_caps.MCP_HOST_CAPS) == _INSTALLER_HOSTS
    assert set(host_mcp_caps.MCP_HOST_CAPS) == set(host_caps.HOST_IDS)


def test_the_six_original_rows_render_byte_identically():
    for host, want in _GOLDEN.items():
        assert host_mcp_caps.MCP_HOST_CAPS[host] == want, host


def test_render_lines_for_the_original_rows_are_byte_identical():
    lines = {ln.split()[0]: ln for ln in host_mcp_caps.render_lines()}
    for host, want in _GOLDEN.items():
        assert lines[host] == (
            f"{host:12} mcp={want['mcp']:11} hint={want['hint']}"), host


def test_every_row_carries_every_capability_from_the_known_vocabulary():
    for host, caps in host_mcp_caps.MCP_HOST_CAPS.items():
        assert set(caps) == {"mcp", "hint", "brief"}, host
        assert caps["brief"].startswith(("supported", "unsupported")), host
        assert caps["hint"].startswith(("supported", "unsupported")), host
        # Every host with a registration path ships it; a row with no adapter
        # (cursor, hermes) or no host at all (the relay) says so, with a kind.
        cell = host_caps.table()[host]["mcp"]
        assert caps["mcp"] == host_caps.render(cell), host
        if host not in _GOLDEN:
            assert cell.state == "unsupported" and cell.kind, host
        else:
            assert caps["mcp"] == "supported", host
        assert caps["hint"].startswith(("supported", "unsupported")), host


def test_only_the_three_hosts_with_a_prompt_time_recall_hook_support_the_hint():
    # claude-code (daimon-prompt-recall.py), kimi
    # (daimon-kimi-user-prompt-submit.py) and, since #1042, codex
    # (daimon-codex-user-prompt-submit.py) are the hosts where a
    # recall-inject call exists at all today. Windsurf and Gemini have no
    # per-prompt recall hook (see their own module docstrings), so the hint
    # has nowhere to render regardless of MCP registration.
    supported = {h for h, c in host_mcp_caps.MCP_HOST_CAPS.items()
                if c["hint"] == "supported"}
    assert supported == {"claude-code", "kimi", "codex"}


def test_render_lines_names_every_host_and_both_columns():
    lines = host_mcp_caps.render_lines()
    text = "\n".join(lines)
    for host in _INSTALLER_HOSTS:
        assert host in text
    assert "mcp" in text.lower()
    assert "hint" in text.lower()
