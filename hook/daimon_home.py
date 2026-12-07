"""Where daimon's home is, defined once.

Every store daimon owns (checkpoints, team mirror, logs, keys, checks, recall
caches, hook state, the env file) lives under one root. The root is
`DAIMON_HOME` when set, else `~/.daimon`. A per-store variable such as
`DAIMON_CHECKPOINT_DIR` still wins for its own store; this module only owns
the default every store falls back to, so two instances for one OS user differ
by one variable instead of by a dozen.

`DAIMON_HOME` is read from the PROCESS environment only. The env file lives at
`<root>/env`, so a root named inside it would be circular (the same reason
`DAIMON_ENV_FILE` is process-env only).

Resolved per call, never at import: a value computed at import is a second
answer to "where", frozen at whatever environment the import saw.

Standard library only. The standalone hooks cannot import the package, so they
load this file from beside the hook library, like `session_transcript`. The
PACKAGE copy is canonical; `scripts/sync_hooks.py` mirrors it into the hook
directories. This file is the only place allowed to spell the default root;
a static test rejects the literal anywhere else.
"""

import os
from pathlib import Path


class DaimonHomeError(ValueError):
    """`DAIMON_HOME` is set to something that cannot name a root."""


def root() -> Path:
    """The daimon home: `DAIMON_HOME` (absolute, `~` expanded), else
    `~/.daimon`. An empty value is unset. A relative value is refused: it would
    resolve against whatever directory each process happens to run in, so the
    CLI and a hook would silently disagree about where the stores are."""
    raw = os.environ.get("DAIMON_HOME")
    if not raw:
        return Path.home() / ".daimon"
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise DaimonHomeError(
            f"DAIMON_HOME must be an absolute path, got {raw!r} "
            "(a relative root would resolve against each process's own "
            "working directory)")
    return path


def sub(name: str) -> Path:
    """A store under the root: `sub("logs")` is `<root>/logs`."""
    return root() / name
