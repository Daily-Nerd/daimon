"""Whether this machine is enrolled with handsal, per organization (#1414).

The only module that runs the handsal checker for `status`. It asks
`local-keys` which organizations are pinned here, then `enrolled` for each,
and turns the answers into rows through `authority` (the one mapping of reason
codes to statuses). A row is information for a person and proves no act.

The checker is read at one administrator path on macOS, with no setting and no
PATH lookup: an override would let an agent choose who answers. One deadline
covers every run. Each run is its own process group and the group is killed
after it, finished or cut, so nothing the checker started stays behind.
Nothing is stored.

Contract (`status --json` and the MCP tool): a row is `{org, status, reason}`;
`org` is the organization id as handsal wrote it (a hash string,
`uEi...`, 47 characters) or null; `status` is one of enrolled, not_set_up, stale,
broken, withheld; `reason` is text to show, never to decide on.
"""

import json
import os
import re
import selectors
import subprocess
import sys
import threading
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Any, NamedTuple

from . import authority, checks_runtime, config, multihash
from .authority import CheckerFailure, MachineStatus

# The one administrator path (handsal SG-14). No file there: no handsal.
CHECKER_PATH = "/Library/Application Support/handsal/bin/handsal-check"
# A test replaces it: the CI that runs these tests has no macOS job.
PLATFORM = sys.platform
DEADLINE_S = 5.0
MAX_PARALLEL = 4
MAX_ANSWER_BYTES = 64 * 1024

_WITHHELD = "withheld"  # not a machine status: the home is shared
# A handsal kid is a 43 character thumbprint. The bound keeps what daimon
# writes to the checker far under the pipe buffer, so that write never blocks
# past the deadline.
_MAX_KID = 128
_CODE = re.compile(r"[a-z0-9_]{1,64}")


class MachineRow(NamedTuple):
    org: str | None
    status: str
    reason: str


def _row(org: str | None, status: MachineStatus, reason: str) -> MachineRow:
    """A row for a reason the checker may have written. Text that is not a
    code is never echoed."""
    if _CODE.fullmatch(reason) is None:
        return MachineRow(org, MachineStatus.BROKEN.value, "unreadable_reason")
    return MachineRow(org, status.value, reason)


_INTERNAL_ERROR = (_row(None, MachineStatus.BROKEN, "internal_error"),)


class Pending:
    """A read in progress, or one already answered. `join` returns its rows,
    never fewer than one, and no run outlives it."""

    def __init__(self, rows: tuple[MachineRow, ...] = _INTERNAL_ERROR):
        self.rows = rows
        self.thread: threading.Thread | None = None

    def join(self) -> tuple[MachineRow, ...]:
        if self.thread is not None:
            self.thread.join()
        return self.rows


def start() -> Pending:
    """Begin the read. The reasons to run nothing are decided here, in the
    caller's thread, because a settings override does not follow a new one;
    otherwise the checker runs in its own thread while the caller works."""
    try:
        gate = _gate()
        if gate is not None:
            return Pending((gate,))
        pending = Pending()
        deadline = time.monotonic() + DEADLINE_S

        def run() -> None:
            try:
                pending.rows = _read_pinned(deadline)
            except Exception:  # noqa: BLE001 - the internal_error row stands
                pass

        thread = threading.Thread(target=run, name="daimon-machine-status")
        thread.start()
        pending.thread = thread
        return pending
    except Exception:  # noqa: BLE001 - a status fact never takes status down
        return Pending()


def read() -> tuple[MachineRow, ...]:
    """The rows for this machine."""
    return start().join()


def _gate() -> MachineRow | None:
    """The row that answers without running anything, or None."""
    if config.tenant_scoped():
        # One home, many people: its organizations are nobody's to list.
        return MachineRow(None, _WITHHELD, "tenant_scope")
    # A sandbox reads as a machine without handsal, on every platform, so a
    # snapshot made on one equals a snapshot made on another.
    hidden = config.checker_hidden()
    if not hidden and PLATFORM != "darwin":
        return _row(None, MachineStatus.NOT_SET_UP, "unsupported_platform")
    if hidden or not os.path.isfile(CHECKER_PATH):
        missing = authority.machine_state(CheckerFailure.BINARY_MISSING)
        return _row(None, missing.status, missing.reason)
    return None


def _read_pinned(deadline: float) -> tuple[MachineRow, ...]:
    answer = _run("local-keys", {}, deadline)
    pairs = _pairs(answer)
    if isinstance(pairs, MachineRow):
        return (pairs,)

    def enrolled(pair: tuple[str, str]) -> MachineRow:
        org, kid = pair
        state = authority.machine_state(
            _run("enrolled", {"device_kid": kid, "org": org}, deadline))
        return _row(org, state.status, state.reason)

    with ThreadPoolExecutor(max_workers=MAX_PARALLEL) as pool:
        return tuple(pool.map(enrolled, pairs))


def _pairs(answer: Any) -> list[tuple[str, str]] | MachineRow:
    """The `(org, device_kid)` pairs of a `local-keys` answer, or the one row
    that says why there are none: a failed run, a refusal (its own code) or an
    `ok` answer of the wrong shape."""
    if isinstance(answer, CheckerFailure):
        state = authority.machine_state(answer)
        return _row(None, state.status, state.reason)
    if not isinstance(answer, Mapping):
        return _row(None, MachineStatus.BROKEN, "not_an_object")
    if "error" in answer or answer.get("reason") != "ok":
        state = authority.refusal_state(answer, "local-keys")
        return _row(None, state.status, state.reason)
    malformed = _row(None, MachineStatus.BROKEN, "malformed_answer")
    keys = answer.get("keys")
    if set(answer) != {"keys", "reason"} or not isinstance(keys, list) \
            or not keys:
        return malformed
    pairs: dict[str, str] = {}
    for entry in keys:
        if not isinstance(entry, Mapping):
            return malformed
        org, kid = entry.get("org"), entry.get("device_kid")
        if not multihash.is_hashstr(org) \
                or not isinstance(kid, str) or not 0 < len(kid) <= _MAX_KID \
                or org in pairs:
            return malformed
        pairs[org] = kid
    return list(pairs.items())


def _run(command: str, payload: dict, deadline: float) -> Any:
    """One checker run: the parsed JSON answer, or the `CheckerFailure` that
    gave none. No shell, no environment, stderr dropped."""
    if time.monotonic() >= deadline:
        return CheckerFailure.TIMEOUT
    try:
        proc = subprocess.Popen(
            [CHECKER_PATH, command], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env={}, cwd="/",
            **checks_runtime._spawn_kwargs())
    except (OSError, ValueError):
        return CheckerFailure.START_FAILED
    assert proc.stdin is not None and proc.stdout is not None
    try:
        try:
            with proc.stdin as stdin:
                stdin.write(json.dumps(payload).encode("utf-8") + b"\n")
        except OSError:
            pass  # it answered or died without reading; the answer says which
        out = _collect(proc, proc.stdout.fileno(), deadline)
    finally:
        checks_runtime._kill_group(proc)
        proc.stdout.close()
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass
    if isinstance(out, CheckerFailure):
        return out
    try:
        return json.loads(out.decode("utf-8"))
    except (ValueError, RecursionError):
        return CheckerFailure.UNPARSEABLE


def _collect(proc: "subprocess.Popen[bytes]", fd: int,
             deadline: float) -> "bytes | CheckerFailure":
    """The stdout of a finished run. It never blocks past the deadline, and it
    does not wait for end of file once the checker has exited, since a child
    it left behind may hold the pipe."""
    os.set_blocking(fd, False)
    out = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(fd, selectors.EVENT_READ)
        exited = False
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                return CheckerFailure.TIMEOUT
            selector.select(min(left, 0.05))
            try:
                chunk = os.read(fd, 65536)
            except BlockingIOError:
                if exited:
                    break
                # One more read after the exit: it wrote before it left.
                exited = proc.poll() is not None
                continue
            if not chunk:
                break
            out += chunk
            if len(out) > MAX_ANSWER_BYTES:
                return CheckerFailure.UNPARSEABLE
    try:
        code = proc.wait(timeout=max(0.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        return CheckerFailure.TIMEOUT
    return bytes(out) if code == 0 else CheckerFailure.NONZERO_EXIT
