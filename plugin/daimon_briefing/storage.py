"""Why a write did not land (#1560).

One leaf module (it imports nothing from the package) that owns the answer to
"did the write land, and if not, whose fault is that":

* `StorageUnwritable` is an `OSError` that names the path and the errno. A
  filesystem failure becomes one of these at the layer that saw it, so every
  caller above can name the cause instead of guessing three of them.
* `Outcome` is what a ledger appender returns in place of a bool. It is falsy
  unless the row landed, so a caller that only asks "did it land" keeps
  working, and a caller that reports a failure reads `status` and `error`.

The kill switch and an unknown project are not storage failures and stay
separate statuses: the first is the operator's choice, the second is a caller
that handed in nothing a bucket can be named for.
"""

import enum
import os
from dataclasses import dataclass
from pathlib import Path


class StorageUnwritable(OSError):
    """The store could not be written: `filename` is the path the filesystem
    refused and `errno` says why (13 a mode bit, 1 a sandbox, 30 a read-only
    mount). It is the host's permissions or sandbox, not a daimon identity
    problem, and the message says so by naming the path."""

    def __init__(self, path, err, strerror=None):
        super().__init__(err, strerror or "", str(path))

    def __str__(self) -> str:
        code = self.errno if self.errno is not None else "unknown"
        why = f": {self.strerror}" if self.strerror else ""
        return f"storage not writable: {self.filename} (errno {code}{why})"


def unwritable(exc: OSError, path) -> StorageUnwritable:
    """`exc` as a `StorageUnwritable`. The path the filesystem named wins over
    the one the caller was working on; an already typed one passes through."""
    if isinstance(exc, StorageUnwritable):
        return exc
    return StorageUnwritable(exc.filename or path, exc.errno,
                             exc.strerror or type(exc).__name__)


class Status(enum.Enum):
    OK = "ok"
    DISABLED = "disabled"
    UNKNOWN_PROJECT = "unknown-project"
    UNWRITABLE = "unwritable"
    SKIPPED = "skipped"   # the ledger's write posture declined this writer


_CAUSE = {
    Status.DISABLED: "daimon is disabled (DAIMON_DISABLE is set)",
    Status.UNKNOWN_PROJECT: "project unknown (no project directory resolved)",
    Status.SKIPPED: ("the ledger cannot be written by this caller right now "
                     "(run `daimon status`)"),
}


@dataclass(frozen=True)
class Outcome:
    status: Status
    error: StorageUnwritable | None = None

    @property
    def ok(self) -> bool:
        return self.status is Status.OK

    def __bool__(self) -> bool:
        return self.ok

    @property
    def cause(self) -> str:
        if self.error is not None:
            return str(self.error)
        return _CAUSE.get(self.status, "")

    def raise_for(self, exc_type, what: str, verb: str = "written") -> None:
        """Nothing when the row landed. A storage failure raises the typed
        `StorageUnwritable` itself, so the CLI answers it once for every verb;
        any other cause raises `exc_type("<what> not <verb>: <cause>")`."""
        if self.ok:
            return
        if self.error is not None:
            raise self.error
        raise exc_type(f"{what} not {verb}: {self.cause}")


OK = Outcome(Status.OK)
DISABLED = Outcome(Status.DISABLED)
UNKNOWN_PROJECT = Outcome(Status.UNKNOWN_PROJECT)
SKIPPED = Outcome(Status.SKIPPED)


def failed(exc: OSError, path) -> Outcome:
    return Outcome(Status.UNWRITABLE, unwritable(exc, path))


def landed(wrote: bool) -> Outcome:
    """The outcome of a posture-gated append that reported whether it wrote."""
    return OK if wrote else SKIPPED


def probe(directory) -> StorageUnwritable | None:
    """None when a file can be created in `directory` (or, while it does not
    exist yet, in the nearest ancestor that does), else the typed error.

    A real create-and-unlink rather than `os.access`: a sandbox denies a write
    its mode bits allow, and only a write finds that out. The probe file is
    removed before the call returns, and no store reader lists a dot file."""
    target = Path(directory)
    while not target.exists() and target.parent != target:
        target = target.parent
    name = target / f".daimon-probe-{os.getpid()}"
    try:
        fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except OSError as exc:
        return StorageUnwritable(target, exc.errno,
                                 exc.strerror or type(exc).__name__)
    try:
        os.close(fd)
    finally:
        try:
            os.unlink(name)
        except OSError:
            pass
    return None
