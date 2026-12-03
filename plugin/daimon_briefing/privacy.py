"""Read-only tombstone residue audit (`daimon audit privacy`).

#583 shipped because forget's deletion contract was written against the
wrong surface set, and a passing test asserted the residue. This module
verifies the contract instead of trusting it: hash every plaintext field
on every surface and intersect with the forget ledger's tombstone set.

Read-only is load-bearing: sqlite opens go through URIs (a plain connect
CREATES a missing db) — mode=ro for the live index, immutable=1 for the dead
orphan snapshots, because mode=ro alone still lets sqlite write -shm/-wal
sidecars for a WAL-mode file. The recall public API is never touched
(_ensure_fresh rebuilds). Findings carry hashes, never the text — audit
output gets re-serialized into checkpoints, so printing the value would
re-capture the thing the user deleted.

#620 item 2: `suppressed_present` answers a SEPARATE question from
`findings` — whether a value only a TEAMMATE forgot (store.
foreign_forgotten_content_keys) still sits in plaintext here. That is not a
broken promise of this project's own forget contract: a foreign tombstone
suppresses reads by default and never rewrites local plaintext unless
DAIMON_TEAM_APPLY_FORGET is on. It never changes exit_code.
"""
import importlib
import json
import sqlite3
import time
from pathlib import Path

from . import (amendments, config, jsonl, normalize, refutations, relations,
               requests, ledger_repair, schema, scope, store, surfaces, teamproject,
               trust)

# Plaintext-bearing item fields — the same CLASS policy.redact_checkpoint
# enumerates (its links[].target and active_topic coverage lives in _hashes
# and _payload_findings below). #599 taught forget to reach all of them; the
# audit keeps hashing them independently so a future field addition that
# misses one side surfaces as a finding, not silence.
_FIELDS = ("text", "quote", "scene")

# Free-text fields store.append_event writes to events.jsonl are that row's
# `prose` column in the registry. `note` alone was a third of the surface:
# `resolve`/`reopen` pass the item's WHOLE text as `item_text` with no forget
# gate, and `status` is free-form by design (readers prefix-match), so a
# user's own resolution wording can BE the value. The file is append-only, so
# forget reaches all three only through store.scrub_event_fields.

_SIDECAR_PROSE = surfaces.quarantine_prose()
_EVENTS_NAME = "events.jsonl"

# The refutation ledger (#645): a SECOND plaintext ledger in the same bucket.
# Its plaintext field set is declared once, in refutations, and read from there
# rather than restated — the deleter (refutations.forget_content_key) and this
# auditor asking the question separately is how a surface goes unreported.
_REFUTATIONS_NAME = "refutations.jsonl"
_RELATIONS_NAME = "relations.jsonl"
_AMENDMENTS_NAME = "amendments.jsonl"
_REQUESTS_NAME = "requests.jsonl"
_TRUST_NAME = "trust.jsonl"

# Files that live in the checkpoint store and hold NO item plaintext BY
# CONSTRUCTION. Since #601 both sets are VIEWS of the declared surface
# registry (surfaces.py) — the per-entry justifications live there, next to
# each shape's owner and delete strategy, so the auditor cannot drift from
# the declaration. An exemption granted on a hunch is exactly how a
# plaintext surface goes unreported; the registry's audit_exempt flag is
# the single place such a claim is made and reviewed.
_EXEMPT_NAMES = surfaces.exempt_names()
_EXEMPT_SUFFIX = surfaces.exempt_suffix()


def _is_plaintext_free(path: Path) -> bool:
    return path.name in _EXEMPT_NAMES or path.suffix == _EXEMPT_SUFFIX


def _hashes(item: dict) -> set[str]:
    out: set[str] = set()
    for field in _FIELDS:
        value = item.get(field)
        if isinstance(value, str) and value.strip():
            out |= normalize.content_keys(value)
    # links[].target copies another item's whole text until bind_links
    # resolves it to an id (#599 class finding) — a plaintext carrier.
    links = item.get("links")
    if isinstance(links, list):
        for link in links:
            if isinstance(link, dict):
                target = link.get("target")
                if isinstance(target, str) and target.strip():
                    out |= normalize.content_keys(target)
    return out


def _checkpoint_candidates() -> tuple[list[Path], list[tuple[Path, str | None]]]:
    """(json surfaces, [(unknown path, owning bucket or None)]).

    Unlike store._plaintext_surfaces, files the walk does NOT recognise are
    returned, never dropped: a `latest.json.bak-*` full-checkpoint copy is
    exactly how plaintext escapes a suffix-filtered walk. Sub-directories
    inside a bucket are reported for the same reason — an undescended dir is
    unread contents, not an absence of them.

    Unknowns are TAGGED with their bucket: a stray file in project B's bucket
    is B's blind spot, and an untagged list made every project on the machine
    unprovable at once. Flat-dir unknowns tag None (= every audit's problem):
    `latest.json` there is the GLOBAL pointer and its neighbours may hold any
    project's session. `.chunk-cache/` is reported separately at store level;
    `events.jsonl` is scanned as the note ledger and `refutations.jsonl` as the
    negative-knowledge ledger, not as item surfaces."""
    known: list[Path] = []
    unknown: list[tuple[Path, str | None]] = []
    d = config.checkpoint_dir()
    try:
        entries = list(d.iterdir())
    except OSError:
        return [], []
    # Every plaintext ledger the registry declares is scanned by its own
    # block in audit_project, so it is a known name here, not an unknown file.
    plaintext_ledgers = surfaces.bucket_ledger_names(plaintext=True)
    for entry in entries:
        try:
            if entry.is_file():
                if entry.suffix == ".json":
                    known.append(entry)
                elif not _is_plaintext_free(entry):
                    unknown.append((entry, None))
            elif entry.is_dir() and entry.name not in scope.CURRENT_INTERNAL_DIRS:
                for p in entry.iterdir():
                    if not p.is_file():
                        unknown.append((p, entry.name))
                    elif p.suffix == ".json":
                        known.append(p)
                    elif p.name not in plaintext_ledgers \
                            and not surfaces.is_quarantine_sidecar(p.name) \
                            and not _is_plaintext_free(p):
                        unknown.append((p, entry.name))
        except OSError:
            # Could not even list it — tag None, the conservative side: an
            # entry whose bucket is unknown belongs to nobody in particular.
            unknown.append((entry, None))
    return known, unknown


def _load_payload(path: Path) -> dict | None:
    """The file's JSON object, or None = could not read it as one.

    UnicodeDecodeError is a ValueError, and that is deliberate in the catch:
    a non-UTF-8 file must land in `unscannable`, never abort the audit."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _payload_findings(payload: dict, path: Path, keys: set[str],
                      surface: str,
                      suppressed_keys: frozenset = frozenset()
                      ) -> tuple[list[dict], list[dict]]:
    """(residue findings, suppressed-but-present findings).

    `suppressed_keys` is a SEPARATE set from `keys`: a teammate's forget
    (#620 item 2) suppresses this machine's reads by default but never
    rewrites local plaintext unless DAIMON_TEAM_APPLY_FORGET is on
    (store.apply_foreign_tombstones), so a value only a teammate forgot
    answers a different question than "did THIS project's own forget
    promise hold" (`keys`). Callers pass the foreign set with `keys`
    already excluded, so a value both sides forgot is reported once, as
    the real residue it is — reporting it twice would understate it."""
    findings: list[dict] = []
    suppressed: list[dict] = []
    for section, key in schema.ITEM_LISTS:
        for item in ((payload.get(section) or {}).get(key) or []):
            if not isinstance(item, dict):
                continue
            hashes = _hashes(item)
            for h in hashes & keys:
                findings.append({"path": str(path),
                                 "item_id": item.get("id"),
                                 "content_hash": h,
                                 "surface": surface})
            for h in hashes & suppressed_keys:
                suppressed.append({"path": str(path),
                                   "item_id": item.get("id"),
                                   "content_hash": h,
                                   "surface": surface})
    # The active_topic singleton sits outside schema.ITEM_LISTS (#599 class
    # finding): indexed for retrieval by schema.KIND_SOURCES, so an audit
    # walking only the list sections certifies exit 0 over live plaintext.
    topic = (payload.get("working_context") or {}).get("active_topic")
    if isinstance(topic, dict):
        topic_hashes = _hashes(topic)
        for h in topic_hashes & keys:
            findings.append({"path": str(path),
                             "item_id": topic.get("id"),
                             "content_hash": h,
                             "surface": surface})
        for h in topic_hashes & suppressed_keys:
            suppressed.append({"path": str(path),
                               "item_id": topic.get("id"),
                               "content_hash": h,
                               "surface": surface})
    return findings, suppressed


def _scan_json_surface(path: Path, slug: str, keys: set[str], surface: str,
                       suppressed_keys: frozenset = frozenset(),
                       stamps: frozenset | None = None
                       ) -> tuple[list[dict], list[dict], bool | None]:
    """Findings + suppressed-but-present + membership. None membership =
    unreadable (unscannable).

    Membership mirrors store.project_surfaces: bucket location OR payload
    project_slug — but unreadable files are SURFACED here, not silently
    excluded, because "could not check" must never fold into "clean".

    `stamps` is `store.stamp_slugs(slug)`; a caller walking many files passes
    it once so the alias rows are read once per walk, not once per file."""
    payload = _load_payload(path)
    if payload is None:
        return [], [], None
    if stamps is None:
        stamps = store.stamp_slugs(slug)
    if path.parent.name != slug and payload.get("project_slug") not in stamps:
        return [], [], False
    findings, suppressed = _payload_findings(
        payload, path, keys, surface, suppressed_keys)
    return findings, suppressed, True


def _team_segments(root: Path, path: Path) -> tuple[str, ...] | None:
    """Logical project segments of a NESTED-era team file, else None.

    store._dual_write_team's nested layout is
        <team_dir>/<remote>/projects/<seg…>/authors/<author>/<sid>.json
    and the legacy flat era is <team_dir>/<remote>/authors/<author>/<sid>.json
    (no segments — that era is stamp-filtered, exactly as read_team does)."""
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        return None
    if len(parts) < 6 or parts[1] != "projects" or parts[-3] != "authors":
        return None
    return parts[2:-3] or None


def _scan_recall_db(db_path: Path, slug: str, keys: set[str],
                    immutable: bool = False, claim: str | None = None) -> tuple[list[dict], list[dict], bool | None]:
    """Scan the derived index WITHOUT the recall API (which rebuilds).

    A row match is only real residue if the stored fingerprint equals a
    freshly computed one — forget deletes recall rows LAZILY at the next
    rebuild, so a stale index legitimately still holds the value. Classing
    that as residue would cry wolf after every single forget.

    `immutable=1` for the orphan snapshots: `mode=ro` still lets sqlite create
    `-shm`/`-wal` sidecars for a WAL-mode file, which would make a READ-ONLY
    auditor write to the store. Orphans are dead files by definition (a
    crashed rebuild's leftovers), so promising sqlite they cannot change is
    both true and the only way to guarantee no sidecar appears. The LIVE index
    keeps `mode=ro` — it is not dead, and a stale snapshot of it would lie."""
    from . import recall  # local import: only _fingerprint (pure read) is used
    try:
        if not db_path.exists():
            return [], [], True  # absent index holds nothing — vacuously clean
    except OSError:
        # exists() RAISES on an unreadable parent (EACCES is not in pathlib's
        # ignored set): cannot even stat it, so it cannot be proven clean.
        return [], [], None
    query = "?immutable=1" if immutable else "?mode=ro"
    try:
        conn = sqlite3.connect(f"file:{db_path}{query}", uri=True)
        try:
            try:
                meta = dict(conn.execute("SELECT key, value FROM meta"))
            except sqlite3.Error:
                if claim is None:
                    raise
                meta = {}     # a cache nobody claims may have lost its meta
            rows = conn.execute(
                "SELECT item_id, text, quote, scene, project_slug, author"
                " FROM items").fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return [], [], None
    # A cache no store claims has no fingerprint worth comparing: plaintext of
    # a forgotten key in it is residue, whatever its freshness.
    current = (claim is not None
               or meta.get("fingerprint") == recall._fingerprint())
    union = store.all_forgotten_content_keys()
    self_author = scope.segment(config.author())
    residue: list[dict] = []
    informational: list[dict] = []
    for item_id, text, quote, scene, row_slug, author in rows:
        hashes = _hashes({"text": text, "quote": quote, "scene": scene})
        if row_slug == slug:
            hit, surface = hashes & keys, "recall-index-residue"
        elif row_slug is None:
            hit, surface = hashes & union, "unattributed"
        elif author and scope.segment(str(author)) != self_author:
            # Foreign-author rows answer to the machine-global union — the
            # shipped inbound gate's semantics (recall.py:244), mirrored.
            hit, surface = hashes & union, "recall-index-residue"
        else:
            continue    # another local project's row — its own audit's job
        for h in hit:
            finding = {"path": str(db_path), "item_id": item_id,
                       "content_hash": h, "surface": claim or surface}
            if current:
                residue.append(finding)
            else:
                finding["surface"] = "stale-index-pending-rebuild"
                informational.append(finding)
    return residue, informational, True


def _scan_team_dir(slug: str, keys: set[str], project_dir,
                   unscannable: list[str]) -> list[dict]:
    """Findings in the shared team mirror; appends unreadable files in place.

    Membership by PATH for the nested era, mirroring store.read_team: a
    teammate's copy of THIS project is stamped with the WRITER's own
    path-derived `project_slug` (their checkout lives elsewhere), so a
    payload-only test skips precisely the file this audit exists to catch —
    the motivating case in the spec. The `projects/<seg…>/` subtree IS the
    project identity there, so it is the filter.

    A subtree counts as this project's when the logical path resolves to it
    (teamproject.read_candidates — the same resolver read_team fans across) OR
    when this machine's own mirror in that subtree is stamped with our slug.
    The second signal is what keeps `--all` honest: it audits from a bucket
    slug, not a working dir, so there is no git origin left to probe.

    The payload stamp stays an OR-fallback — it is the whole membership test
    for the legacy flat era (`<remote>/authors/<author>/<sid>.json`), and it
    is how our own nested copies identify themselves."""
    root = config.team_dir()
    try:
        files = sorted(root.rglob("*.json"))
    except OSError:
        return []
    loaded: list[tuple[Path, dict, tuple[str, ...] | None]] = []
    for path in files:
        payload = _load_payload(path)
        if payload is None:
            unscannable.append(str(path))
            continue
        loaded.append((path, payload, _team_segments(root, path)))
    stamps = store.stamp_slugs(slug)
    owned = set(teamproject.read_candidates(project_dir))
    owned |= {segs for _p, payload, segs in loaded
              if segs and payload.get("project_slug") in stamps}
    findings: list[dict] = []
    for path, payload, segs in loaded:
        if (segs in owned if segs else False) \
                or payload.get("project_slug") in stamps:
            f, _s = _payload_findings(payload, path, keys, "team-copy")
            findings.extend(f)
    return findings


def _scan_rows(path, result) -> list:
    """The rows of one ledger file for the audit's scan. A file `jsonl.read`
    cannot vouch for (a failed read, a transient error, an undecodable byte)
    is recorded in `result["unscannable"]`, so a scan of it can never read as
    clean, and the rows that could be read are still returned. A line that is
    merely not JSON (a conflict marker, a torn tail) is skipped and does not
    make the file unscannable."""
    read = jsonl.read(path)
    if read.cannot_scan:
        result["unscannable"].append(str(path))
    return read.rows


def audit_project(project_dir=None) -> dict:
    # #948: the report names a project, and the tombstone read below is scoped
    # to the same one, so both take the resolution the CLI applies.
    project_dir = config.resolve_project_dir(project_dir)
    slug = store.bucket_of(project_dir)
    keys = store.forgotten_content_keys(project_dir=project_dir)
    # #620 item 2: a teammate's forget is a SEPARATE contract from this
    # project's own (keys, above) — it suppresses reads by default but never
    # rewrites local plaintext unless the opt-in scrub has run
    # (store.apply_foreign_tombstones). `- keys` so a value both sides
    # forgot is reported once, as the real residue it already is via
    # `findings`, not understated a second time as merely suppressed.
    foreign_keys = frozenset(store.foreign_forgotten_content_keys() - keys)
    # Heterogeneous by design: the slug, two finding lists, a scan counter,
    # a flag, and a per-surface stats dict added for every surface below.
    # Unannotated it infers `int | list | str | None`, which every
    # `.append` and every stats assignment then contradicts.
    result: dict = {"slug": slug, "findings": [], "informational": [],
                    "suppressed_present": [],
                    "unscannable": [], "surfaces_scanned": 0,
                    "zero_surfaces": False}
    if not slug:
        result["zero_surfaces"] = True
        result["cache"] = {"entries": 0, "oldest_days": None}
        result["ledger"] = {"records": 0, "rows": 0, "bytes": 0}
        result["relations"] = {"records": 0, "rows": 0, "bytes": 0,
                               "by_state": {}}
        result["amendments"] = {"records": 0, "rows": 0, "bytes": 0}
        result["requests"] = {"records": 0, "rows": 0, "bytes": 0}
        result["trust"] = {"records": 0, "rows": 0, "bytes": 0}
        return result
    bucket = store.bucket_dir(project_dir)
    assert bucket is not None  # a known slug always names a bucket directory
    known, unknown = _checkpoint_candidates()
    # Only this project's blind spots: an unknown file in ANOTHER bucket is
    # that project's audit's problem (None = flat dir = everyone's).
    result["unscannable"].extend(
        str(p) for p, bucket in unknown if bucket in (None, slug))
    members = 0
    stamps = store.stamp_slugs(slug)
    for path in known:
        findings, suppressed, member = _scan_json_surface(
            path, slug, keys, "checkpoint", foreign_keys, stamps)
        if member is None:
            result["unscannable"].append(str(path))
        elif member:
            members += 1
            result["findings"].extend(findings)
            result["suppressed_present"].extend(suppressed)
    result["surfaces_scanned"] = members
    result["zero_surfaces"] = members == 0
    result["findings"].extend(_scan_team_dir(slug, keys, project_dir,
                                             result["unscannable"]))
    from . import recall  # local: recall imports this package's readers
    for cache in recall.store_caches():
        res, info, readable = _scan_recall_db(cache, slug, keys)
        if readable is None:
            result["unscannable"].append(str(cache))
        else:
            result["findings"].extend(res)
            result["informational"].extend(info)
    for cache, claim in recall.unclaimed_caches():
        res, info, readable = _scan_recall_db(cache, slug, keys,
                                              immutable=True, claim=claim)
        if readable is None:
            result["unscannable"].append(str(cache))
            continue
        result["findings"].extend(res + info)
    for stray in recall.index_strays():
        res, info, readable = _scan_recall_db(stray, slug, keys,
                                              immutable=True)
        if readable is None:
            result["unscannable"].append(str(stray))
            continue
        for f in res + info:
            f["surface"] = "orphan-tmp"
            result["findings"].append(f)
    # #1132 PR 10a: the recall-index residue check proves a forgotten value is
    # gone by hashing against the machine-wide forget set. When a bucket's
    # events ledger cannot be read that set may be missing a tombstone, so
    # "nothing found" proves nothing: cannot-prove (exit 3), naming only the
    # in-scope buckets (tenant scope: none).
    incomplete = store.forgotten_incomplete()
    if incomplete:
        from . import view
        in_scope = sorted(incomplete & set(view.buckets(slug)))
        result["unscannable"].append(
            "cannot prove: the forget set is incomplete ("
            + (", ".join(in_scope) or "no bucket in scope") + ")")
    # Event ledger: every free-text field hashed WHOLE — catches a field that
    # IS the value verbatim; one merely containing it is undetectable by hash
    # (stated report limitation). `status` on the tombstone row is
    # "forgotten:<hash>": hashing that STRING can never equal the key it
    # names, so it needs no special case. `item_id` is always the row's
    # item_ref, whichever field matched.
    events = bucket / _EVENTS_NAME
    # `jsonl.read` asks nothing first (`events.exists()` RAISES on an
    # unreadable parent dir, which would crash the auditor on exactly the
    # tree it must report on) and never raises: a file it cannot vouch for
    # (a failed read, an undecodable byte) is cannot-check, never a
    # traceback out of a read-only auditor and never silent-clean, and the
    # rows it could read are still scanned.
    for evt in _scan_rows(events, result):
        for field in surfaces.scalar_prose_fields(_EVENTS_NAME):
            value = evt.get(field)
            if not (isinstance(value, str) and value.strip()):
                continue
            for h in sorted(normalize.content_keys(value) & keys):
                result["findings"].append({
                    "path": str(events),
                    "item_id": evt.get("item_ref"),
                    "content_hash": h, "surface": "events-note"})
    # Refutation ledger (#645): the second plaintext ledger in this bucket, and
    # the one the branch that introduced it left undeclared — so it landed in
    # `unknown`, then `unscannable`, and pinned every audit of the project at
    # exit 3 from the first `refute add` onward. Same read-first-ask-later
    # posture as the event ledger above, and the same whole-value hashing.
    # The FIELD SET is refutations' own declaration, not a copy: the deleter
    # reads it too, so a value the audit reports is a value forget can reach.
    ledger = bucket / _REFUTATIONS_NAME
    scanned = _scan_rows(ledger, result)
    ledger_records: set[str] = set()
    ledger_rows = 0
    for row in scanned:
        ledger_rows += 1
        ref_id = str(row.get("refutation_id") or "")
        if ref_id:
            ledger_records.add(ref_id)
        for h in refutations.row_content_keys(row) & keys:
            result["findings"].append({
                "path": str(ledger),
                "item_id": row.get("refutation_id"),
                "content_hash": h, "surface": "refutation-ledger"})
    # #648: the ledger is append-only and NOTHING reaps it by age. That is the
    # posture, not an oversight — `daimon refute` records rejected approaches
    # "outside checkpoint decay" (README), and a refutation is worth more with
    # age: it exists so a lesson outlives the temptation to retry the approach.
    # Every other reaped store here (chunk cache, windsurf state, crash log,
    # stale tmps) holds derived or diagnostic data that is worthless when old.
    #
    # So the audit owes a MEASUREMENT, not a cleanup claim — the chunk cache's
    # posture below, for the same reason: report the store, touch neither the
    # findings nor the exit code, and never assert bounded. Rows and records
    # are separate because the difference is the growth story: a record gains a
    # row per lifecycle event while the record count stays put.
    try:
        ledger_bytes = ledger.stat().st_size
    except OSError:
        ledger_bytes = 0
    result["ledger"] = {"records": len(ledger_records),
                        "rows": ledger_rows,
                        "bytes": ledger_bytes}
    # Relations ledger (#678 fork A): the third bucket ledger, declared at
    # birth so it can never repeat #645's unknown->unscannable->exit-3 arc.
    # Rows hold ids and closed-vocabulary codes, never text — so the residue
    # check is not a hash intersection but an ID one: an edge touching an
    # item whose latest event is a forget tombstone is an equivalence claim
    # about erased content, which relations.forget_item_id exists to remove.
    # A hit here means the scrub was missed or raced; after it runs, this
    # scan is what proves the deletion reached the edges.
    rel_path = bucket / _RELATIONS_NAME
    scanned = _scan_rows(rel_path, result)
    tombstoned = store.tombstoned_item_ids(project_dir=project_dir)
    rel_records: set[str] = set()
    rel_rows = 0
    for row in scanned:
        rel_rows += 1
        rel_id = str(row.get("relation_id") or "")
        if rel_id:
            rel_records.add(rel_id)
        for endpoint_key in ("from", "to"):
            endpoint = row.get(endpoint_key)
            if not isinstance(endpoint, dict):
                continue
            item = str(endpoint.get("item_id") or "")
            if item and item in tombstoned:
                result["findings"].append({
                    "path": str(rel_path),
                    "item_id": item,
                    "content_hash": None,
                    "surface": "relations-ledger"})
    try:
        rel_bytes = rel_path.stat().st_size
    except OSError:
        rel_bytes = 0
    rel_states: dict[str, int] = {}
    for record in relations.records(project_dir=project_dir).values():
        state = str(record.get("state") or "")
        rel_states[state] = rel_states.get(state, 0) + 1
    result["relations"] = {"records": len(rel_records),
                           "rows": rel_rows,
                           "bytes": rel_bytes,
                           "by_state": rel_states}
    # Amendment ledger (#691): the fourth bucket ledger, declared at birth
    # like relations so it can never repeat #645's unknown->unscannable->
    # exit-3 arc. Two residue checks, because its rows carry BOTH prose and
    # a target id: the hash intersection over amendments' own plaintext
    # declaration (the deleter reads the same set, so a value the audit
    # reports is a value forget can reach), and a target-id check against
    # tombstones — amendments.forget_item_id removes rows about a forgotten
    # item, so a surviving one means the scrub was missed or raced.
    # `tombstoned` is the set the RELATIONS block above computed
    # (store.tombstoned_item_ids): a deliberate shared read, named here
    # so reordering these blocks does not silently sever it.
    amend_path = bucket / _AMENDMENTS_NAME
    scanned = _scan_rows(amend_path, result)
    amend_records: set[str] = set()
    amend_rows = 0
    for row in scanned:
        amend_rows += 1
        a_id = str(row.get("amendment_id") or "")
        if a_id:
            amend_records.add(a_id)
        for h in amendments.row_content_keys(row) & keys:
            result["findings"].append({
                "path": str(amend_path),
                "item_id": row.get("amendment_id"),
                "content_hash": h, "surface": "amendment-ledger"})
        target = str(row.get("item_id") or "")
        if target and target in tombstoned:
            result["findings"].append({
                "path": str(amend_path),
                "item_id": target,
                "content_hash": None,
                "surface": "amendment-target"})
    try:
        amend_bytes = amend_path.stat().st_size
    except OSError:
        amend_bytes = 0
    result["amendments"] = {"records": len(amend_records),
                            "rows": amend_rows,
                            "bytes": amend_bytes}
    # Request ledger (#694): the fifth bucket ledger, declared at birth like
    # relations and amendments so it can never repeat #645's
    # unknown->unscannable->exit-3 arc. One residue check, not two: unlike
    # amendments, no field here names a checkpoint item — a request is
    # addressed to a PROJECT and carries only its own prose — so the
    # tombstone comparison the amendment block makes against `item_id` has
    # no counterpart, and inventing one would report a class of residue that
    # cannot exist. The hash intersection runs over requests' own plaintext
    # declaration, so a value the audit reports is a value forget can reach.
    req_path = bucket / _REQUESTS_NAME
    scanned = _scan_rows(req_path, result)
    req_records: set[str] = set()
    req_rows = 0
    for row in scanned:
        req_rows += 1
        q_id = str(row.get("request_id") or "")
        if q_id:
            req_records.add(q_id)
        for h in requests.row_content_keys(row) & keys:
            result["findings"].append({
                "path": str(req_path),
                "item_id": row.get("request_id"),
                "content_hash": h, "surface": "request-ledger"})
    try:
        req_bytes = req_path.stat().st_size
    except OSError:
        req_bytes = 0
    result["requests"] = {"records": len(req_records),
                          "rows": req_rows,
                          "bytes": req_bytes}
    # Machine ledgers (D1): a ledger the registry declares with a `ledger_id`
    # lives in no bucket, but a forget reaches it machine-wide, so the audit
    # that proves a forgotten value is gone must look there too. The path
    # comes from the registry row and the prose from the owner module's own
    # `row_content_keys`, the way each bucket ledger above is scanned.
    for ident in surfaces.ledger_identities():
        machine = surfaces.ledger(ident)
        if not machine.ledger_id:
            continue
        owner = importlib.import_module(
            "daimon_briefing." + machine.owner.rpartition(".")[0])
        m_path = surfaces.machine_ledger_path(ident, config.checkpoint_dir())
        for row in _scan_rows(m_path, result):
            for h in owner.row_content_keys(row) & keys:
                result["findings"].append({
                    "path": str(m_path),
                    "item_id": row.get("envelope_id"),
                    "content_hash": h, "surface": ident})
    # Trust ledger (#1109 Slice 1): the sixth bucket ledger, declared at
    # birth like relations/amendments/requests so it can never repeat #645's
    # unknown->unscannable->exit-3 arc. One residue check: the hash
    # intersection over trust's own plaintext declaration (`reason`,
    # `evidence`): the deleter (trust.redact_content_key) reads the same
    # set, so a value the audit reports is a value forget can reach.
    # `value_key` is a hash, never scanned as plaintext, and never
    # compared against `tombstoned` — that item-id comparison is a
    # read-path concern (PR 2), not a residue-of-this-ledger's-own-prose
    # concern, which is all this block answers.
    trust_path = bucket / _TRUST_NAME
    scanned = _scan_rows(trust_path, result)
    trust_records: set[str] = set()
    trust_rows = 0
    for row in scanned:
        trust_rows += 1
        tid = str(row.get("quarantine_id") or "")
        if tid:
            trust_records.add(tid)
        for h in trust.row_content_keys(row) & keys:
            result["findings"].append({
                "path": str(trust_path),
                "item_id": row.get("quarantine_id"),
                "content_hash": h, "surface": "trust-ledger"})
    try:
        trust_bytes = trust_path.stat().st_size
    except OSError:
        trust_bytes = 0
    result["trust"] = {"records": len(trust_records),
                       "rows": trust_rows,
                       "bytes": trust_bytes}
    # Quarantine sidecars (#1132 2c-2): the lines a repair moved out of a
    # ledger, one envelope row each, whole line in `text`. Scanned by the
    # same keys as every ledger above, over the line and the JSON strings
    # inside it (ledger_repair.matched_keys), the reach the deleter
    # (ledger_repair.forget_quarantined_lines) has when it holds only a key.
    for side_path in ledger_repair.sidecars(bucket):
        for row in _scan_rows(side_path, result):
            for value in surfaces.prose_values(_SIDECAR_PROSE, row):
                for h in ledger_repair.matched_keys(value, keys):
                    result["findings"].append({
                        "path": str(side_path),
                        "item_id": row.get("ledger"),
                        "content_hash": h, "surface": "quarantine-sidecar"})
    # Chunk cache: value-level detection impossible (cache keyed by chunk
    # text, values are substrings). Store-level honesty: entry count + real
    # oldest age — the reaper runs only on WRITES, so never assert bounded.
    cache_dir = config.checkpoint_dir() / scope.CHUNK_CACHE
    entries, oldest = 0, None
    try:
        for p in cache_dir.iterdir():
            if p.is_file():
                entries += 1
                age = (time.time() - p.stat().st_mtime) / 86400
                oldest = age if oldest is None else max(oldest, age)
    except OSError:
        pass
    result["cache"] = {"entries": entries, "oldest_days": oldest}
    # Windsurf adapter state (#607): daimon-authored conversation text. Same
    # honesty as the chunk cache and for the same reason — the value lives
    # as a SUBSTRING of prose and the tombstone is a hash, so neither a
    # finding nor an `unscannable` entry would be true. Reporting the store
    # exists (with its real oldest age) is what the auditor can prove; the
    # exit code stays untouched, and forget purges it wholesale.
    ws_entries, ws_oldest = 0, None
    try:
        ws_files = store._windsurf_text_files()
    except OSError:
        ws_files = []          # a walk that raises degrades, never aborts
    for path in ws_files:
        try:
            age = (time.time() - path.stat().st_mtime) / 86400
        except OSError:
            continue
        ws_entries += 1
        ws_oldest = age if ws_oldest is None else max(ws_oldest, age)
    result["windsurf"] = {"entries": ws_entries, "oldest_days": ws_oldest}
    # backend-stderr.log (#616): CLI-backend echo can carry transcript text.
    # Same store-level honesty as the chunk cache and for the same reason —
    # the value would live as a SUBSTRING of prose diagnostics and the
    # tombstone is a hash. Reporting the file exists (with its real age) is
    # what the auditor can prove; forget purges it wholesale.
    present, age_days = False, None
    try:
        st = (config.log_dir() / "backend-stderr.log").stat()
        present = True
        age_days = (time.time() - st.st_mtime) / 86400
    except (OSError, ValueError):
        pass                       # absent, unreadable, or corrupt env
    result["backend_log"] = {"present": present, "age_days": age_days}
    return result


def audit_all() -> list[dict]:
    """One audit per local bucket — each against ITS OWN tombstone set.

    Never the global union for local rows: project B legitimately holding a
    sentence project A forgot is not residue (shipped deletion is per-bucket,
    recall.py:479; the union governs only the inbound foreign gate)."""
    results: list[dict] = []
    # Invariant (#1294): the residue audit must see EVERY directory, a stray
    # included, so it does not go through `store.bucket_dirs`.
    try:
        buckets = sorted(e.name for e in config.checkpoint_dir().iterdir()
                         if e.is_dir()
                         and e.name not in scope.CURRENT_INTERNAL_DIRS)
    except OSError:
        buckets = []
    for slug in buckets:
        results.append(audit_project(project_dir=slug))
    return results


def exit_code(results: list[dict]) -> int:
    """0 proven clean / 1 residue / 3 cannot-prove. 2 belongs to argparse and
    the house hard-error convention. Cannot-prove NEVER folds to clean —
    that is scripted false confidence, the exact thing #583 shipped.

    `suppressed_present` (#620 item 2) never participates: it answers "did a
    teammate's forget reach this machine's plaintext", not "did THIS
    project's own forget promise hold" — the question these three codes
    answer. Scrubbing that surface is opt-in (DAIMON_TEAM_APPLY_FORGET) and
    the audit cannot tell "not yet synced with the flag on" from "the scrub
    missed it", so folding it into residue would fail a default-configured
    machine for exercising informed consent it never gave."""
    # Empty result set means nothing was audited (no buckets, or checkpoint_dir
    # inaccessible) — cannot distinguish from "clean", so must report cannot-prove.
    if not results:
        return 3
    if any(r["findings"] for r in results):
        return 1
    if any(r["unscannable"] or r["zero_surfaces"] for r in results):
        return 3
    return 0
