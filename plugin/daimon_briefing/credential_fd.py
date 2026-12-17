"""Read the model credential inherited by this invocation exactly once."""

import os
import re
from dataclasses import dataclass, field
from threading import Lock


@dataclass(frozen=True)
class InheritedCredential:
    name: str
    # None records a failed read. Callers must never retry through another source.
    value: str | None = field(repr=False)


_MAX_BYTES = 16 * 1024
_lock = Lock()
_credential: InheritedCredential | None = None


def inherited_credential() -> InheritedCredential | None:
    """Return None only for an invocation without a credential descriptor.

    The numeric fd can be reused as soon as it closes. Cache failures as well
    as successes under the same lock, even when readiness and workers race.
    Descriptor numbers are meaningful only in the process environment, never
    in a saved settings file.
    """
    global _credential
    raw_fd = os.environ.get("DAIMON_CREDENTIAL_FD")
    if raw_fd is None:
        return None
    with _lock:
        if _credential is None:
            name = os.environ.get("DAIMON_CREDENTIAL_NAME", "")
            _credential = InheritedCredential(name, _read_value(raw_fd, name))
        return _credential


def _read_value(raw_fd: str, name: str) -> str | None:
    if not re.fullmatch(r"[0-9]+", raw_fd):
        return None
    try:
        fd = int(raw_fd)
        if fd < 3:  # stdin, stdout and stderr belong to the CLI.
            return None
        # A stale number can already belong to a Python-opened file. Claim
        # only inheritable descriptors, leaving process-local files untouched.
        if not os.get_inheritable(fd):
            return None
        try:
            os.set_inheritable(fd, False)
            if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name):
                return None
            data = bytearray()
            while len(data) <= _MAX_BYTES:
                chunk = os.read(fd, _MAX_BYTES + 1 - len(data))
                if not chunk:
                    break
                data.extend(chunk)
        finally:
            os.close(fd)
        if not data or len(data) > _MAX_BYTES:
            return None
        value = data.decode("utf-8")
        if not value.strip() or re.search(r"[\x00-\x1f\x7f]", value) or value.splitlines() != [value]:
            return None
        return value
    except (OSError, ValueError, OverflowError):
        return None
