"""Where the chunk-extraction cache lives on disk (#48): storage only.

`serializer` owns every decision about a cache entry (the key, the producer
receipt, the fallback refusal, the shape check). This module only knows the
directory under the checkpoint root, how to read one entry by key, how to write
one, and how to purge them all. It imports nothing of the LLM pipeline, so
`daimon forget` can purge the cache without reaching for the module that fills
it.

Cached output is PRE-redaction (#125), so the directory holds the same
sensitivity as checkpoints: entries are written 0600, reaped by age
(`config.chunk_cache_days`) on every write, and purged wholesale by forget.
Everything here is best-effort: a broken cache must never break a serialize.
"""

import json
import time
import uuid

from .. import config, scope, storage


def _chunk_cache_dir():
    return config.checkpoint_dir() / scope.CHUNK_CACHE


def read_entry(key: str):
    """The parsed JSON of one entry, or None when it is missing or corrupt.
    The shape is the caller's to judge."""
    try:
        return json.loads(
            (_chunk_cache_dir() / f"{key}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_entry(key: str, entry: dict) -> None:
    """Write one entry atomically with mode 0600, reaping aged entries first.
    A failed write is dropped: the cost is re-paying the chunk call."""
    d = _chunk_cache_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
        max_age = config.chunk_cache_days() * 24 * 3600
        now = time.time()
        for stale in d.glob("*.json"):  # reap by age on every write
            try:
                if now - stale.stat().st_mtime > max_age:
                    stale.unlink()
            except OSError:
                continue
        tmp = d / f".{key}.{uuid.uuid4().hex[:8]}.tmp"
        tmp.write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
        tmp.chmod(0o600)
        tmp.replace(d / f"{key}.json")
    except OSError:
        pass


def purge_chunk_cache():
    """#422: wholesale removal of every cached chunk extraction. `daimon
    forget` calls this after a successful tombstone+rewrite: cached output is
    PRE-redaction and keyed by chunk TEXT plus config dimensions — a forgotten
    value cannot be located selectively, so the whole cache goes. Accepted
    cost: re-paying extraction for chunks younger than chunk_cache_days
    (default 3), the same window the age reaper already bounds. The directory
    itself is kept — the next serialize re-populates in place. Orphaned
    `.*.tmp` writer droppings carry the same pre-redaction bytes, so they go
    too.

    Returns (purged_count, error_or_None) and NEVER raises: the caller's
    deletion of belief state is the primary contract; a failed purge is
    reported, not fatal."""
    d = _chunk_cache_dir()
    got = storage.listing(d)
    purged, error = 0, f"cannot look inside {d}" if got.unjudged else None
    targets = sorted(
        p for p in (*got.files, *got.dirs, *got.others)
        if p.name.endswith(".json")
        or (p.name.startswith(".") and p.name.endswith(".tmp")))
    for entry in targets:
        try:
            entry.unlink()
            purged += 1
        except OSError as e:
            error = str(e)
    return purged, error
