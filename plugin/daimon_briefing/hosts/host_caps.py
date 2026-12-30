"""One capability table for every host (#1618).

Standing ruling: a host-facing change ships for every supported host in the
same PR, or for none, and a host that cannot support it gets an explicit
unsupported row, never silence. Before this module each feature kept its own
list of "the hosts this feature knows", so a host missing from a list read the
same as a host that cannot do the thing. This module owns the question "which
hosts exist" and answers, per host and capability, one of three states:

  supported    daimon's adapter exists and the claim is what the code does
               (for checks: the delivery was measured on a live host).
  unverified   an adapter exists and delivery is documented, but nobody has
               watched it land (kind `adapter-unmeasured`; scar 0072).
  unsupported  `no-adapter`: daimon never wrote one; or `host-lacks`: the host
               has no such surface.

Where a fact already has an owner, this table READS it and never copies it:
hooks from the hook install table, skills from `skill_targets` and
`skill_install.UNSUPPORTED_SKILLS`, checks from `checks_host.PROFILES` and
`checks_host.NO_PROFILE` (through `mode_for`), import from `provenance`. Only
what nothing else can hold is authored here, and is marked AUTHORED.

PACKAGE ONLY. No hook-shipped file imports this module (a test pins it): the
hook side reads `checks_host`, so a stale install behaves as it did before.
"""

from typing import NamedTuple

from .. import checks_host, provenance
from . import host_detect, skill_install, skill_targets

STATES = ("supported", "unverified", "unsupported")
KIND_NONE = ""
KIND_UNMEASURED = "adapter-unmeasured"
KIND_NO_ADAPTER = "no-adapter"
KIND_LACKS = "host-lacks"


class Cell(NamedTuple):
    state: str   # supported | unverified | unsupported
    kind: str    # "" | adapter-unmeasured | no-adapter | host-lacks
    reason: str  # required unless supported; free text


def render(cell: Cell) -> str:
    """`state`, or `state (reason)`. The strings the MCP caps table has always
    carried are exactly this shape."""
    return cell.state if not cell.reason else f"{cell.state} ({cell.reason})"


def _ok(reason: str = "") -> Cell:
    return Cell("supported", KIND_NONE, reason)


def _none(reason: str) -> Cell:
    return Cell("unsupported", KIND_NO_ADAPTER, reason)


def _lacks(reason: str) -> Cell:
    return Cell("unsupported", KIND_LACKS, reason)


def _unmeasured(reason: str) -> Cell:
    return Cell("unverified", KIND_UNMEASURED, reason)


# ---- the rows ---------------------------------------------------------------

HOST_IDS = ("claude-code", "codex", "kimi", "antigravity", "gemini", "cursor",
            "windsurf", "hermes", "host-relay")

# host: a person's agent host. embedded: daimon runs inside the host process.
# relay: a proxy that calls the check runtime itself, not a host at all.
KINDS = {h: "host" for h in HOST_IDS} | {"hermes": "embedded",
                                          "host-relay": "relay"}

# How a docs page names each row. Totality is pinned by a test.
LABELS = {
    "claude-code": "Claude Code", "codex": "Codex", "kimi": "Kimi Code",
    "antigravity": "Antigravity", "gemini": "Gemini CLI", "cursor": "Cursor",
    "windsurf": "Windsurf (Cascade)", "hermes": "Hermes",
    "host-relay": "Check relay",
}

# Names a registry uses for a row under another spelling. The canonical id is
# the one the firing log and `RulingCheckRow.host` already carry.
ALIASES = {"claude": "claude-code"}

# Named by a registry and deliberately without a row, each with the reason.
EXCLUDED = {
    "manual": ("provenance label for a transcript file outside every "
               "registered root; it names no host"),
}

# AUTHORED. Hosts that install their hooks without `daimon hooks install`:
# where they come from, and which events they register (only the session-end
# ones matter here). From host_detect's per-host install hints.
EXTERNAL_HOOK_HOSTS = {
    "claude-code": ("plugin manifest", ("SessionStart", "SessionEnd")),
    "gemini": ("hook/gemini-hooks.py", ("SessionStart", "SessionEnd")),
}

# Events that end or checkpoint a session across the hosts' own vocabularies.
# Windsurf has no session-end event: its throttled post-response events are the
# stop equivalent.
_SESSION_END_EVENTS = ("SessionEnd", "Stop", "post_cascade_response")

_RELAY = "relay, not a host"

# AUTHORED, moved verbatim from the former `host_mcp_caps.MCP_HOST_CAPS`:
# (mcp, recall_hint, brief). A host with no hook adapter has no prompt to put
# a hint on and no session to brief.
_NO_PROMPT_HOOK = "no prompt-time recall hook"
_AUTHORED: dict[str, tuple[Cell, Cell, Cell]] = {
    "claude-code": (_ok(), _ok(),
                    _ok("SessionStart hook runs daimon brief")),
    "kimi": (_ok(), _ok(),
             _ok("first UserPromptSubmit runs daimon brief")),
    "codex": (_ok(), _ok(),
              _ok("SessionStart hook runs daimon brief")),
    "windsurf": (_ok(), _lacks(_NO_PROMPT_HOOK),
                 _lacks("no briefing hook; the agent calls daimon_brief "
                        "over MCP")),
    "gemini": (_ok(), _lacks(_NO_PROMPT_HOOK),
               _ok("SessionStart hook runs daimon brief")),
    "antigravity": (_ok(), _lacks(_NO_PROMPT_HOOK),
                    _ok("SessionStart hook runs daimon brief")),
    "cursor": (_none("daimon registers nothing with cursor"),
               _none("daimon ships no hooks for cursor"),
               _none("daimon ships no hooks for cursor")),
    "hermes": (_none("daimon registers no MCP server with hermes"),
               _none("hermes embeds daimon in-process, with no tool-form hint"),
               _ok("the in-process Hermes hook renders the briefing")),
    "host-relay": (_lacks(_RELAY), _lacks(_RELAY), _lacks(_RELAY)),
}

# Why a profiled intent is not `supported`, transcribed from the comments on
# the `checks_host.PROFILES` rows (the only text that says what was and was not
# watched). Keyed by host; the same sentence serves every unmeasured intent.
_CHECK_UNMEASURED = {
    "claude-code": ("the deny channel is measured; this channel is documented "
                    "but its delivery was never measured"),
    "codex": ("documented but never measured reaching an operator (scar "
              "0072); the mode stays capped until a probe flips it"),
    "windsurf": ("documented, unmeasured: the whole column reads unsupported "
                 "until a live probe"),
}

COLUMNS = ("hooks", "mcp", "recall_hint", "brief", "machine_status",
           "skills.global",
           "skills.project", "session_end", "import",
           *(f"checks.{i}" for i in checks_host.INTENTS))


# ---- derivation ---------------------------------------------------------------


def _native(host: str) -> str:
    """The id other registries use for a row (`claude` for `claude-code`)."""
    for alias, target in ALIASES.items():
        if target == host:
            return alias
    return host


def _norm(name: str) -> str:
    return ALIASES.get(name, name)


def _hooks(host: str) -> Cell:
    spec = host_detect._hook_hosts().get(host)
    if spec is not None:
        return _ok()
    if host in EXTERNAL_HOOK_HOSTS:
        return _ok(f"installs via {EXTERNAL_HOOK_HOSTS[host][0]}")
    if host == "hermes":
        return _ok("in-process hook, not installed by daimon")
    if host == "host-relay":
        return _lacks("the relay calls the check runtime itself; no hook script")
    return _none(f"daimon ships no hooks for {host}")


def _machine_status(mcp: Cell) -> Cell:
    """#1414: the status payload's `machine` field. `daimon status` and the
    `daimon_status` MCP tool answer the same, so a host has it when it has
    either; daimon gives a host the tool through its MCP registration."""
    if mcp.state == "supported":
        return _ok("daimon status and the daimon_status tool; read on macOS only")
    return mcp


def _session_end(host: str) -> Cell:
    spec = host_detect._hook_hosts().get(host)
    events: tuple = tuple(spec["events"]) if spec else ()
    if host in EXTERNAL_HOOK_HOSTS:
        events = EXTERNAL_HOOK_HOSTS[host][1]
    if any(e in _SESSION_END_EVENTS for e in events):
        return _ok()
    if host == "host-relay":
        return _lacks(_RELAY)
    if host == "hermes":
        return _none("daimon ships no session-end hook for hermes; its "
                     "sessions are imported from SessionDB")
    return _none(f"daimon ships no hooks for {host}")


def _skills(host: str, scope: str) -> Cell:
    if host == "host-relay":
        return _lacks(_RELAY)
    native = _native(host)
    spec = skill_targets.HOSTS.get(native, {}).get(scope)
    if spec is None:
        return _none(f"daimon ships no skill for {host}")
    reason = skill_install.UNSUPPORTED_SKILLS.get((native, scope))
    if reason is not None or spec.skills_root is None:
        return _unmeasured(reason or "no skills path")
    return _ok()


def _import(host: str) -> Cell:
    """Read from `importer.CAPABILITIES`, which already owns the per-host
    answer (rootless hosts and their reasons come from
    `provenance.NO_ROOT_REASONS`); a row there is never special-cased here."""
    if host == "host-relay":
        return _lacks(_RELAY)
    from ..serialize import importer
    for row in importer.CAPABILITIES:
        if row.host == host:
            if row.mode == "unsupported":
                return _none(row.reason)
            return _ok(row.mode if not row.reason
                       else f"{row.mode}: {row.reason}")
    return _none(f"daimon registers no transcript root for {host}")


def checks_cell(host: str, intent: str) -> tuple[Cell, str]:
    """The checks cell for one intent and the mode `mode_for` reports, so a
    host reads (`unverified`, effective `unsupported`) and never just one. A
    host in neither registry raises: absence is never an answer."""
    profile = checks_host.PROFILES.get(host)
    if profile is None:
        reason = checks_host.NO_PROFILE.get(host)
        if reason is None:
            raise KeyError(f"{host}: in neither PROFILES nor NO_PROFILE")
        return _none(reason), "unsupported"
    mode = checks_host.mode_for(profile, intent)
    if intent in profile.measured and mode != "unsupported":
        return _ok(), mode
    return _unmeasured(_CHECK_UNMEASURED[host]), mode


def _row(host: str) -> dict[str, Cell]:
    mcp, hint, brief = _AUTHORED[host]
    row = {
        "hooks": _hooks(host), "mcp": mcp, "recall_hint": hint, "brief": brief,
        "machine_status": _machine_status(mcp),
        "skills.global": _skills(host, "global"),
        "skills.project": _skills(host, "project"),
        "session_end": _session_end(host), "import": _import(host),
    }
    for intent in checks_host.INTENTS:
        row[f"checks.{intent}"] = checks_cell(host, intent)[0]
    return row


def table() -> dict[str, dict[str, Cell]]:
    """Every row, built from the live registries on each call (cheap, and a
    registry patched in a test is seen)."""
    return {host: _row(host) for host in HOST_IDS}


# ---- the census ---------------------------------------------------------------


def _sources() -> dict[str, set[str]]:
    return {
        "hook-install": set(host_detect._hook_hosts()),
        "skill-targets": set(skill_targets.HOSTS),
        "host-detect": set(host_detect.HOST_SPECS),
        "provenance": set(provenance.HOSTS),
        "check-profiles": set(checks_host.PROFILES),
        "no-profile": set(checks_host.NO_PROFILE),
    }


def unlisted() -> dict[str, set[str]]:
    """Per registry, the hosts it names that have no row. Aliases are
    normalised and `EXCLUDED` names are skipped; empty means covered."""
    out: dict[str, set[str]] = {}
    for source, names in _sources().items():
        missing = {_norm(n) for n in names} - set(HOST_IDS) - set(EXCLUDED)
        if missing:
            out[source] = missing
    return out
