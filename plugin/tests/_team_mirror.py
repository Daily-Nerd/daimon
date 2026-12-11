"""Lay down a team mirror by hand, for the tests of the read side.

Team memory's write half is gone: nothing in daimon puts a checkpoint, a
tombstone or a quarantine into a team directory. The read side still reads an
older mirror, so its tests plant the files the removed writers used to make.
Every helper writes bytes only; none of them goes through daimon's writers.
"""
import json
from pathlib import Path

from daimon_briefing import config, scope, store, teamproject, trust
from daimon_briefing.surfaces import Writer

LOCAL = "local"


def author_dir(author: str, *, remote: str = LOCAL, logical=None) -> Path:
    """`<team>/<remote>[/projects/<logical>]/authors/<author-slug>`."""
    base = config.team_dir() / remote
    if logical:
        base = base.joinpath("projects", *str(logical).split("/"))
    return base / "authors" / (scope.segment(author) or "unknown")


def clone(name: str = "team-a") -> Path:
    """A directory the readers treat as a synced remote (it has a `.git`)."""
    d = config.team_dir() / name
    (d / ".git").mkdir(parents=True, exist_ok=True)
    return d


def checkpoint(session_id: str, cp: dict, project_dir, *, author: str,
               remote: str = LOCAL, logical="auto") -> Path:
    """A teammate's checkpoint copy, as the removed dual write made it: the
    checkpoint plus `project_slug`, and `team_project` on a nested path.
    `logical="auto"` resolves the way the old writer did (env grant, sidecar
    mapping, origin); `None` forces the flat era."""
    if logical == "auto":
        segs = teamproject.resolve(project_dir)
        logical = "/".join(segs) if segs else None
    blob = dict(cp)
    blob.setdefault("author", author)
    blob.setdefault("project_slug", store.bucket_of(project_dir))
    if logical:
        blob.setdefault("team_project", logical)
    d = author_dir(author, remote=remote, logical=logical)
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{store._safe_name(session_id)}.json"
    path.write_text(json.dumps(blob, indent=2, ensure_ascii=False),
                    encoding="utf-8")
    return path


def tombstone(key: str, *, author: str, remote: str = LOCAL, logical=None,
              ts: str = "2026-08-01T00:00:00Z") -> Path:
    """One `{ts, key, author}` row in an author's published tombstone ledger."""
    d = author_dir(author, remote=remote, logical=logical)
    d.mkdir(parents=True, exist_ok=True)
    path = d / store._TOMBSTONE_NAME
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": ts, "key": key, "author": author},
                            ensure_ascii=False) + "\n")
    return path


def quarantine(row: dict, *, author: str, remote: str = LOCAL, logical=None) -> Path:
    """One published quarantine row (hashes and enums) in an author's ledger."""
    d = author_dir(author, remote=remote, logical=logical)
    d.mkdir(parents=True, exist_ok=True)
    path = d / store._QUARANTINE_NAME
    full = {"version": 1, "author": scope.segment(author) or "unknown", **row}
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(full, ensure_ascii=False) + "\n")
    return path


def write_checkpoint(session_id, cp, project_dir=None, *, remote: str = LOCAL,
                     logical="auto", **kwargs) -> Path:
    """`store.write_checkpoint`, then (when DAIMON_TEAM is on) the teammate
    copy the removed dual write used to lay down next to it, from the bytes
    the store just wrote. Returns the local path, like the store call."""
    kwargs.setdefault("writer", Writer.HUMAN)
    path = store.write_checkpoint(session_id, cp, project_dir=project_dir,
                                  **kwargs)
    if config.team_enabled():
        stored = json.loads(Path(path).read_text(encoding="utf-8"))
        checkpoint(session_id, stored, project_dir,
                   author=str(stored.get("author") or config.author()),
                   remote=remote, logical=logical)
    return path


_CLAIM_FIELDS = ("version", "ts", "order", "event_id", "quarantine_id", "kind",
                 "value_key", "state", "author")


def publish_quarantine(quarantine_id: str, state: str, project_dir, *,
                       author: str, remote: str = LOCAL, logical=None) -> Path:
    """Copy the hash-only claim of the newest local row of a quarantine into
    the author's sidecar directory, the way the removed publisher sent it:
    the row's ids and order, plus `state`, `kind` and `value_key`."""
    rows = [r for r in trust.events(project_dir=project_dir)
            if r.get("quarantine_id") == quarantine_id]
    record = trust.get(quarantine_id, project_dir=project_dir)
    claim = {k: rows[-1][k] for k in _CLAIM_FIELDS if k in rows[-1]}
    claim.update(state=state, kind=record["kind"],
                 value_key=record["value_key"])
    return quarantine(claim, author=author, remote=remote, logical=logical)
