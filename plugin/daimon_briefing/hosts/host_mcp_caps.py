"""#1036 parity: per-host capability table for the read-only MCP server and
the recall hint's tool form.

Host parity rule: a host-facing change ships for every supported host in the
same PR or not at all, with an explicit unsupported row where a host cannot
support it. That explicit row set is `host_caps.table()`, and
tests/test_host_caps.py ties it to every registry that names a host.

Three independent columns, because they answer different questions:
  - "mcp": does `daimon hooks install <host>` (or the plugin manifest, or the
    standalone gemini-hooks.py) register the read-only MCP server for this
    host? Every shipped host does, as of #1036.
  - "hint": does the per-prompt recall hint have anywhere to render on this
    host, i.e. does a prompt-time recall-inject call exist at all?
    claude-code (daimon-prompt-recall.py), kimi
    (daimon-kimi-user-prompt-submit.py) and, since #1042, codex
    (daimon-codex-user-prompt-submit.py) have one. Windsurf and Gemini are
    briefing-only or action-only hosts; registering the MCP server there is
    still worthwhile (a host's own agent can call the tool directly), but
    there is no hint text to swap forms on.
  - "brief" (#1402): how does this host get its briefing? Four hosts run
    `daimon brief` from a session-start (or first-prompt) hook, so they print
    the same request panels, decision count, version note and withheld
    trailer the CLI prints. Windsurf has no briefing hook: its agent calls the
    `daimon_brief` MCP tool, which prints the same furniture through the same
    composer (`briefing.SECTION_CAPS` is the per-section table). The peers
    line (D1: counts of what other people's machines sent) is one of those
    sections and rides this same column: every host that briefs prints it, and
    Windsurf prints it through `daimon_brief` like the rest; there is no host
    that briefs and cannot show it, so there is no separate cell to mark
    unsupported.
"""

def _project() -> dict[str, dict[str, str]]:
    from . import host_caps

    return {
        host: {"mcp": host_caps.render(row["mcp"]),
               "hint": host_caps.render(row["recall_hint"]),
               "brief": host_caps.render(row["brief"])}
        for host, row in host_caps.table().items()
    }


def __getattr__(name: str):
    # #1618: `MCP_HOST_CAPS` is a PROJECTION of the one host capability table
    # (hosts/host_caps.py), kept for one release for anything that reads it.
    # It is derived on access, never stored, so it cannot drift from the table
    # and importing this module does not import the CLI.
    if name == "MCP_HOST_CAPS":
        return _project()
    raise AttributeError(name)


def render_lines() -> list[str]:
    """Plain-text rows, host-sorted: `host  mcp=...  hint=...`. Used for
    `daimon status`-style output and to keep the docs table honest by hand
    (see website/docs/reference/mcp.md)."""
    lines = []
    caps_by_host = _project()
    for host in sorted(caps_by_host):
        caps = caps_by_host[host]
        lines.append(f"{host:12} mcp={caps['mcp']:11} hint={caps['hint']}")
    return lines
