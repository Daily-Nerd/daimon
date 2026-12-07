"""The one door every CLI invitation passes through (#1502).

The briefing and the MCP tools tell their reader which `daimon` command to run
next. A reader with no shell (a host that only wires the MCP tools) cannot act
on that, and the invitation is noise or a dead end. The host declares what its
reader can run with DAIMON_READER_VERBS (`config.reader_verbs`); every place
that writes a command into model-facing text asks here, and the clause that
carried it is left out when the reader cannot run it. Undeclared means every
command, so output is byte-identical to before the declaration existed.
"""
from __future__ import annotations

import re

from . import config

_COMMAND = re.compile(r"daimon\s+([a-z][a-z0-9-]*)(?:\s+([a-z][a-z0-9-]*))?")


def allows(command: str) -> bool:
    """Whether the reader can run `command` (`daimon <verb> [<sub>] ...`)."""
    verbs = config.reader_verbs()
    if verbs is None:
        return True
    found = _COMMAND.search(command)
    if not found:
        return False
    verb, sub = found.group(1), found.group(2)
    return verb in verbs or (sub is not None and f"{verb} {sub}" in verbs)


def invite(command: str, template: str = "{}") -> str:
    """`template` with `command` in it, or "" when the reader cannot run it.
    The template carries the words around the command, so a clause that only
    exists to point at a command disappears with it."""
    return template.replace("{}", command) if allows(command) else ""


def pick(full: str, bare: str, command: str) -> str:
    """`full` (the registered line that carries `command`) or `bare` (the same
    line without it) by what the reader can run. For the public lines whose
    two wordings are both registered in `marks`."""
    return full if allows(command) else bare
