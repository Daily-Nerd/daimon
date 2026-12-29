"""Local telemetry for recall items that were actually delivered.

The recall index is disposable and its scores change when the corpus changes.
This append-only ledger records the score at the moment a row crossed a
delivery surface, so later measurement does not re-run history against today's
index. It contains no item text or query text, only the number of retrieval
terms used for that delivery.
"""

import json
import re
import statistics
from datetime import datetime, timedelta, timezone
from typing import NamedTuple

from . import config, jsonl
from .surfaces import Writer, WritePosture

WINDOW_DAYS = 7

# The log is age-bounded by its only writer (`record`). `RETENTION_DAYS` is
# the number a reader imports to say how far back the log reaches
# (`api.recall_by_session` reports it next to `earliest_ts`); it must never be
# shorter than the window `stats` reads. A trim runs only once the oldest
# judgeable row is older than RETENTION_DAYS + RETENTION_SLACK_DAYS, so the
# whole file is rewritten about once per slack period, and a file under
# TRIM_FLOOR_BYTES is never touched. There is deliberately no env knob.
RETENTION_DAYS = 90
RETENTION_SLACK_DAYS = 14
TRIM_FLOOR_BYTES = 1 << 20
_HEAD_BYTES = 4096
# A trim that would drop more than this share of the stamped rows is skipped
# unless the file is stale by its own account (see `_trim`).
_MAX_DROP_SHARE = 0.5

# #1073: the surfaces that get an honest-empty placeholder row when a call
# delivers nothing. Started as `recall-search` alone (#1057, a PULL); widened
# here to the two injection surfaces too, since a silent empty pull on either
# of them hid every refusal from the same 7-day distribution #989 read.
_PLACEHOLDER_SURFACES = ("recall-search", "recall-inject", "action-recall")

# #1053: the ONE session-id validator both the MCP tool argument
# (mcp.tools._recall) and the recall hint's session clause (cli._suggest_line)
# go through — a session the hint ever renders must be exactly one the tool
# will accept back, and a hostile id (a newline or a quote, either of which
# would break the hint's one-line echo-strip contract, #512) must be rejected
# before it ever reaches either place. Charset covers every real session id
# shape measured in this repo: Kimi's `session_<uuid>` (underscore AND
# hyphens, tests/test_kimi_hook_scripts.py SESSION) and Codex's bare
# `<uuid>` (tests/test_cli.py _CODEX_SID) both fit inside it already.
_SESSION_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


def clean_session(value) -> str | None:
    """Normalize an externally-sourced session id, or drop it silently.

    `value` is UNTRUSTED text — an agent-supplied MCP tool argument, or a
    host payload field threaded through a hook and a CLI flag. Anything
    that is not a non-empty string of at most 128 characters from
    `_SESSION_RE`'s charset (letters, digits, `.`, `_`, `:`, `-`) comes back
    `None`: too long, wrong type, empty/whitespace-only, or carrying a
    character (a newline, a double quote, a space, `;`) that could either
    break a one-line rendering or fail to round-trip through a shell/JSON
    boundary. The caller drops the field, never raises or fails the call
    that carries it."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or not _SESSION_RE.fullmatch(value):
        return None
    return value


def _stamp(now=None) -> str:
    value = now or datetime.now(timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def record(rows, *, query_terms, surface, hint_form=None, injected_into=None,
          via=None, now=None, best_refused=None,
          session_project=None) -> None:
    """Append one bounded record for every row actually delivered.

    Telemetry is best-effort. A read or prompt path must never fail because a
    local measurement file is unavailable or malformed.

    `hint_form` (#1036) is which "More: ..." rendering the delivery actually
    carried: "tool" when the host lists the read-only MCP server and the hint
    named `daimon_recall`, "shell" for the `daimon recall "..."` command
    string. One value per call, same as `surface` — a delivery renders one
    hint form, never a mix. Omitted (every caller that predates #1036)
    records `None` rather than guessing; rows written before this field
    existed carry no key at all, and a reader uses `.get` rather than assume
    one.

    `session_project` is the bucket slug of the project daimon resolved for
    the live session that received the delivery (None when the caller has
    none, as the MCP pull path); `injected_into` is stored as
    `clean_session` returns it.
    `injected_into` (#1043) is the id of the LIVE session that received this
    delivery, read from the host payload by the caller. It is deliberately
    NOT `row["session_id"]`: that field is the CAPTURING session of the
    matched item (provenance) and stays unchanged. Omitted (every caller
    that predates #1043, and the plain `daimon recall` search, which is a
    pull rather than an injection) records `None`; a reader treats a missing
    value as unknown, never as the provenance id.

    `via` (#1053) is which SURFACE wrote this row: "cli" for the shell
    `daimon recall` command, "mcp" for the `daimon_recall` tool. Distinct
    from `hint_form` (which hint a delivery RENDERED) — `via` is where a
    PULL actually came from, and only a pull (`recall-search`) ever sets it.
    An out-of-vocabulary or omitted value (every caller that predates
    #1053) records `None` rather than guessing.

    #1057: a `recall-search` call (a PULL, from `_cmd_recall` or the
    `daimon_recall` MCP tool) that matched ZERO rows still writes exactly
    ONE row — `_follow_through` keys one event per `record()` call, so a
    pull that found nothing must still register as one, or an agent that
    followed the hint and got nothing back reads as an agent that never
    asked. That row carries the SAME `at`, `surface`, `via` and
    `injected_into` a matching call would have used; `item_id`,
    `session_id`, `project_slug`, `term_hits` and `hint_form` are all
    `None` (there is no item to read any of them from), `match_score` is
    `None` too (the same "unscoreable" posture every reader already gives a
    non-numeric score). `rendered_chars` is `0` and `truncated` is `False`
    — both are KNOWN facts here rather than absent measurements: zero
    characters were rendered, and zero characters can never have been cut.

    #1073: the placeholder widened from `recall-search` alone to every
    surface in `_PLACEHOLDER_SURFACES` (recall-search, recall-inject,
    action-recall) — an empty INJECTION was silent before this, and a 7-day
    distribution built only from admissions cannot show what a floor would
    have refused. The placeholder row also gains two fields no delivered row
    carries: `rank_score` is always `None` on it (there is no ranked row to
    read one from), and `best_refused` is the raw `match_score` of the
    strongest candidate an active gate turned away — the caller computes it
    from whatever `suggest()` returned before gating, `None` when nothing
    matched at all. An out-of-vocabulary surface (outside the three named
    above) still writes nothing on an empty call, same as before #1057.

    `rank_score` (#1073) is the rank the delivering surface's OWN sort
    actually used for a genuine delivered row — `suggest`'s weighted
    `relevance * weight` product, or `search`'s unweighted `match_score`
    again. Normalized the same way `match_score` is: a missing or
    wrong-typed value records as `None`, never invented. `match_score` stays
    the raw bm25 value on every row (the #989 axis); `rank_score` is the
    number the admission decision itself actually read, so a row's position
    in a slot can be told apart from an equally-scored row that ranked
    differently because it was demoted.
    """
    entries = []
    stamp = _stamp(now)
    term_count = sum(1 for term in query_terms if str(term).strip())
    # The ONE place a stored session id is normalized: every reader matches
    # a cleaned id by equality, so what is written is `clean_session` output
    # (None when invalid), whichever surface called.
    injected_into = clean_session(injected_into)
    # The project daimon resolved for the LIVE session (a bucket slug), on
    # every row this call writes, placeholder included. Not the item's
    # origin: `project_slug` says where an item came from.
    session_project = (session_project
                       if isinstance(session_project, str) and session_project
                       else None)
    for row in rows:
        score = row.get("match_score")
        try:
            score = float(score)
        except (TypeError, ValueError):
            score = None
        # #1073: the rank the delivering surface's own sort actually used —
        # `suggest` writes `relevance * weight` here, `search` writes its
        # (unweighted) match_score again. Normalized the same way an
        # unscoreable match_score is: a missing or wrong-typed value records
        # as absent, never invented.
        rank = row.get("rank_score")
        try:
            rank = float(rank)
        except (TypeError, ValueError):
            rank = None
        hits = row.get("term_hits")
        if not isinstance(hits, int) or isinstance(hits, bool):
            hits = None
        # #1030: how much text the delivery actually rendered, and whether the
        # slot's width cut it. Only surfaces that render a width supply these,
        # so a missing or wrong-typed value records as absent rather than
        # invented — the same posture as an unscoreable match_score.
        rendered = row.get("rendered_chars")
        if not isinstance(rendered, int) or isinstance(rendered, bool):
            rendered = None
        truncated = row.get("truncated")
        if not isinstance(truncated, bool):
            truncated = None
        entries.append(json.dumps({
            "at": stamp,
            "surface": str(surface),
            "item_id": row.get("item_id"),
            "session_id": row.get("session_id"),
            "injected_into": injected_into,
            "session_project": session_project,
            "project_slug": row.get("project_slug"),
            "match_score": score,
            "rank_score": rank,
            "term_hits": hits,
            "query_term_count": term_count,
            "rendered_chars": rendered,
            "truncated": truncated,
            "hint_form": hint_form if hint_form in ("tool", "shell") else None,
            "via": via if via in ("cli", "mcp") else None,
        }, ensure_ascii=False, separators=(",", ":")))
    if not entries and surface in _PLACEHOLDER_SURFACES:
        # #1057/#1073: the honest-empty placeholder row for a call that
        # delivered nothing — see the docstring above for the exact shape
        # and why each field lands the way it does. `hint_form` is carried
        # (not forced None) because the two injection surfaces resolve it
        # before gating and it describes the delivery THAT WOULD HAVE
        # rendered, not one that did.
        try:
            refused = float(best_refused)
        except (TypeError, ValueError):
            refused = None
        entries.append(json.dumps({
            "at": stamp,
            "surface": str(surface),
            "item_id": None,
            "session_id": None,
            "injected_into": injected_into,
            "session_project": session_project,
            "project_slug": None,
            "match_score": None,
            "rank_score": None,
            "term_hits": None,
            "query_term_count": term_count,
            "rendered_chars": 0,
            "truncated": False,
            "hint_form": hint_form if hint_form in ("tool", "shell") else None,
            "via": via if via in ("cli", "mcp") else None,
            "best_refused": refused,
        }, ensure_ascii=False, separators=(",", ":")))
    if not entries:
        return
    try:
        path = config.recall_delivery_log()
        path.parent.mkdir(parents=True, exist_ok=True)
        # lock=False: logs/ holds no bucket and declares no lock sidecar.
        jsonl.append_lines(
            path, entries, lock=False,
            posture=jsonl.lazy_posture(path, Writer.EMITTER))
        # The stamp just written is the clock this call trusts, so the trim
        # reads the same moment rather than asking the clock a second time.
        moment = _parse_stamp(stamp)
        if moment is not None:
            _trim(path, moment)
    except OSError:
        pass


def _parse_stamp(value):
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _head_stamp(path):
    """The first row in the first 4 KiB that parses with a valid `at`, or
    None. Only complete lines count: the last chunk line may be cut."""
    with path.open("rb") as handle:
        chunk = handle.read(_HEAD_BYTES)
    for line in chunk.decode("utf-8", "surrogateescape").split("\n")[:-1]:
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(row, dict):
            stamp = _parse_stamp(row.get("at"))
            if stamp is not None:
                return stamp
    return None


def _trim(path, moment) -> None:
    """Drop rows older than RETENTION_DAYS before `moment`, once the file is
    over TRIM_FLOOR_BYTES and its oldest judgeable row is older than
    RETENTION_DAYS + RETENTION_SLACK_DAYS. A small or fresh log costs one
    stat (and, over the floor, one 4 KiB head read).

    Rows are kept byte-identical and in order; a row with no parseable `at`
    is never dropped, and `jsonl.rewrite` writes unparseable lines back
    verbatim. The swap is `jsonl.rewrite`'s stage-and-replace, so the log is
    the old file or the new one. It runs without the ledger lock, because
    `logs/` declares no lock sidecar: a row another process appends during
    one rewrite (about 0.1 s) is lost. Trimming never happens on a posture
    other than PROCEED, so an unhealthy log is not rewritten automatically.

    Bounded-loss guard: a trim that would drop more than half of the stamped
    rows is skipped, unless the file is stale by its own account, meaning the
    newest stamp among rows written BEFORE this call is itself older than the
    cutoff (the machine was idle past retention). A clock moved forward by
    less than RETENTION_DAYS therefore costs at most half the log per
    trim. A jump of RETENTION_DAYS or more looks exactly like an idle
    machine and can empty the file; the log is reported, not proven."""
    if path.stat().st_size < TRIM_FLOOR_BYTES:
        return
    cutoff = moment - timedelta(days=RETENTION_DAYS)
    head = _head_stamp(path)
    if head is None or head >= moment - timedelta(
            days=RETENTION_DAYS + RETENTION_SLACK_DAYS):
        return
    if jsonl.lazy_posture(path, Writer.EMITTER)().write \
            is not WritePosture.PROCEED:
        return
    stamped = dropped = 0
    newest_before = None
    for row in jsonl.read(path).rows:
        stamp = _parse_stamp(row.get("at"))
        if stamp is None:
            continue
        stamped += 1
        dropped += stamp < cutoff
        if stamp < moment and (newest_before is None or stamp > newest_before):
            newest_before = stamp
    stale = newest_before is None or newest_before < cutoff
    if dropped > stamped * _MAX_DROP_SHARE and not stale:
        return

    def transform(line, row):
        stamp = _parse_stamp(row.get("at")) if isinstance(row, dict) else None
        return None if stamp is not None and stamp < cutoff else line

    jsonl.rewrite(path, transform, lock=False)


def log_since() -> str:
    """The oldest valid stamp still in the delivery log, `""` when none. The
    log is age-bounded (`RETENTION_DAYS`), so this MOVES FORWARD between
    calls: it says where recorded history starts, never cache it."""
    rows = jsonl.read(config.recall_delivery_log()).rows
    return _bounds(row.get("at") for row in rows)[0]


def _bounds(stamps) -> tuple[str, str]:
    """The oldest and newest valid stamp among `stamps`, as written, judged as
    times; `("", "")` when none is valid."""
    parsed = [(when, stamp) for stamp in stamps
              if (when := _parse_stamp(stamp)) is not None]
    if not parsed:
        return "", ""
    return min(parsed)[1], max(parsed)[1]


def _is_empty_pull(row: dict) -> bool:
    """True for the #1057/#1073 placeholder row a call on any of
    `_PLACEHOLDER_SURFACES` writes when it delivered nothing. `item_id`
    alone cannot tell this apart from a genuine delivered row — a
    pre-D-011 item can carry a real (scored) row with no minted id — so this
    checks the full combination the writer above actually produces for the
    empty case: no item id, no score, and `rendered_chars` pinned at exactly
    0. A genuine `recall-search` row never sets `rendered_chars` at all (so
    it is otherwise always `None`, never `0`); a genuine `recall-inject` or
    `action-recall` row always has a real item id and a real match_score
    (both come straight from the `suggest()` row that was actually chosen),
    so this combination never arises for a real delivery on those surfaces
    either — #1073 widened the surface check, not the signal itself."""
    return (row.get("surface") in _PLACEHOLDER_SURFACES
            and row.get("item_id") is None
            and row.get("match_score") is None
            and row.get("rendered_chars") == 0)


def _event_stamp(row: dict):
    """The row's `at` value when present and parseable, else `None` — a
    shared sentinel every stamp-less or malformed-stamp row for one session
    folds into, rather than a value that could collide with a real stamp."""
    at = row.get("at")
    if isinstance(at, str) and at.strip() and _parse_stamp(at) is not None:
        return at
    return None


def _paired_session(row: dict) -> str | None:
    """The live session a row is attributed to (`injected_into`), or None
    when it is missing, blank or not text."""
    session = row.get("injected_into")
    if not isinstance(session, str) or not session.strip():
        return None
    return session


def _via_key(row: dict) -> str:
    via = row.get("via")
    return via if via in ("cli", "mcp") else "unknown"


def _event_key(row: dict):
    """What makes two rows ONE `record()` call: the stamp (`_event_stamp`),
    plus `via` for a `recall-search` pull, because two pulls that share a
    second but arrived through different surfaces are two calls."""
    stamp = _event_stamp(row)
    if row.get("surface") == "recall-search":
        return (stamp, _via_key(row))
    return stamp


def _follow_through(rows: list[dict]) -> dict:
    """Per-injecting-session pairing (#1053): for every session that received
    at least one recall-inject hint, how many recall-search PULLS (CLI or
    MCP) landed attributed to that SAME live session, and through which
    surface (`via`) they arrived.

    Counts EVENTS, not rows. One `record()` call is one event — every row it
    writes shares the same `at` stamp — and a single call routinely writes
    more than one row (measured against the real delivery log: recall-search
    calls wrote 20, 20, 20, and 3 rows respectively). Counting rows as pulls
    would report that one 20-row tool call as 20 pulls against maybe 2
    injections, a >100% follow-through rate. So `injections`/`pulls` here
    are event counts — for pulls, distinct (`at` stamp, `via`) pairs, since
    `via` is part of a pull's identity the way it is not for an injection —
    and `injection_rows`/`pull_rows` report the underlying row volume
    alongside them, so neither number hides the other.

    A row with a missing or unparseable `at` (every row from before this
    file recorded stamps reliably, or any future write bug) still counts
    toward its `*_rows` total, but folds into ONE shared 'unknown stamp'
    event per session (per `via`, for pulls) rather than being dropped or
    minting one phantom event per row.

    A pull's `injected_into` is agent-supplied text on the MCP path — a
    made-up session id, or one that simply never received a hint, must pair
    with nothing rather than mint a phantom bucket. So the bucket set is
    seeded from recall-inject rows ONLY, and a pull naming a session absent
    from that set is dropped, never counted and never added.

    #1057: the placeholder row a `recall-search` call writes when it
    matched nothing (`_is_empty_pull`) still counts as ONE pull EVENT — the
    event key is the same (`at`, `via`) pair a matching call would have
    used — but never adds to `pull_rows`, since it carries no delivered
    item. An agent that asked and got nothing back must still show up as a
    pull, just with zero rows behind it.

    #1073: the SAME placeholder shape a `recall-inject` call now writes on
    an empty pull is the opposite case — nothing was injected, so it must
    NOT seed or grow a session's bucket the way a real hint does. That row
    is skipped entirely on the injection side (never counted, never used to
    seed the bucket set a pull's `injected_into` is checked against)."""
    sessions: dict[str, dict] = {}
    inject_events: dict[str, set] = {}
    for row in rows:
        if row.get("surface") != "recall-inject":
            continue
        # #1073: recall-inject now writes an honest-empty placeholder too,
        # but nothing was actually injected — counting it here would seed (or
        # inflate) a session's bucket with a hint that never fired.
        if _is_empty_pull(row):
            continue
        session = _paired_session(row)
        if session is None:
            continue
        bucket = sessions.setdefault(session, {
            "injections": 0, "injection_rows": 0,
            "pulls": 0, "pull_rows": 0, "by_via": {}})
        bucket["injection_rows"] += 1
        seen = inject_events.setdefault(session, set())
        key = _event_key(row)
        if key not in seen:
            seen.add(key)
            bucket["injections"] += 1
    pull_events: dict[str, set] = {}
    for row in rows:
        if row.get("surface") != "recall-search":
            continue
        session = _paired_session(row)
        if session is None:
            continue
        existing = sessions.get(session)
        if existing is None:
            continue
        if not _is_empty_pull(row):
            existing["pull_rows"] += 1
        seen = pull_events.setdefault(session, set())
        key = _event_key(row)
        via_key = _via_key(row)
        if key not in seen:
            seen.add(key)
            existing["pulls"] += 1
            existing["by_via"][via_key] = existing["by_via"].get(via_key, 0) + 1
    return sessions


def _surface_calls(rows: list[dict]) -> dict[str, int]:
    """Distinct CALL events per surface (#1058), the same event-counting rule
    `_follow_through` uses for pulls, applied across every surface rather
    than only sessions paired to an injection.

    Built over the FULL, unfiltered `rows` — including the #1057 placeholder
    row a `recall-search` call writes when it matched nothing. That row is
    invisible to `by_surface` (it carries no item, so it contributes 0 to the
    row count) but it is still ONE call, and this is the only summary field
    that says so.

    One `record()` call shares one `at` stamp across every row it writes, so
    the event key for a non-pull surface is just that stamp — `_event_stamp`'s
    "unknown stamp folds into one event" rule applies here too: rows with a
    missing or unparseable `at` for one surface fold into a single shared
    event rather than minting one phantom call per row.

    A `recall-search` pull's event key is (`at`, `via`) instead, matching
    `_follow_through` exactly — `via` is part of a pull's identity, so two
    pulls sharing a stamp but landing through different surfaces (cli vs
    mcp) are two distinct calls."""
    events: dict[str, set] = {}
    for row in rows:
        surface = row.get("surface")
        if not isinstance(surface, str) or not surface:
            continue
        events.setdefault(surface, set()).add(_event_key(row))
    return {surface: len(keys) for surface, keys in events.items()}


def _summary(rows: list[dict]) -> dict:
    scores = [r["match_score"] for r in rows
              if isinstance(r.get("match_score"), (int, float))]
    # #1073: the rank a delivery's own sort actually used, beside the raw
    # bm25 score above — same "tolerate a missing/wrong-typed field" posture,
    # so a log written before this field existed contributes nothing here
    # rather than raising.
    ranks = [r["rank_score"] for r in rows
             if isinstance(r.get("rank_score"), (int, float))]
    hits = [r["term_hits"] for r in rows
            if isinstance(r.get("term_hits"), int)
            and not isinstance(r.get("term_hits"), bool)]
    surface_names: set[str] = set()
    for row in rows:
        surface = row.get("surface")
        if isinstance(surface, str) and surface:
            surface_names.add(surface)
    surfaces = sorted(surface_names)
    # #1057: the placeholder row for a zero-match pull delivered no item, so
    # every ITEM/ROW count below is built from this filtered list instead of
    # `rows` directly — it still counts as one pull EVENT, but `_follow_through`
    # (below, over the unfiltered `rows`) is the only reader that sees that.
    item_rows = [r for r in rows if not _is_empty_pull(r)]
    # #1043: per-injecting-session breakdown, with a hint_form split inside
    # each bucket, so the tool-vs-shell follow-through comparison has a
    # denominator without reading the raw file. A row with no `injected_into`
    # (every row written before this field existed, plus the plain
    # `daimon recall` search, which injects into nothing) buckets as
    # "unknown" rather than being dropped or mistaken for a real session.
    by_injected_into: dict[str, dict] = {}
    for row in item_rows:
        session = row.get("injected_into")
        key = session if isinstance(session, str) and session.strip() else "unknown"
        bucket = by_injected_into.setdefault(
            key, {"deliveries": 0, "by_hint_form": {}})
        bucket["deliveries"] += 1
        hint = row.get("hint_form")
        hint_key = hint if hint in ("tool", "shell") else "unknown"
        bucket["by_hint_form"][hint_key] = bucket["by_hint_form"].get(hint_key, 0) + 1
    # #1058: call EVENTS per surface, over the unfiltered `rows` (an empty
    # pull still counts as one call) — see `_surface_calls`'s docstring for
    # the exact event-key rule. Reindexed against `surfaces` so the two
    # dicts (rows vs calls) always carry the same key set, in the same order.
    surface_calls = _surface_calls(rows)
    return {
        "deliveries": len(item_rows),
        "scored": len(scores),
        "match_score": {
            "min": min(scores) if scores else None,
            "median": statistics.median(scores) if scores else None,
            "max": max(scores) if scores else None,
        },
        "rank_score": {
            "min": min(ranks) if ranks else None,
            "median": statistics.median(ranks) if ranks else None,
            "max": max(ranks) if ranks else None,
        },
        "term_hits": {
            "min": min(hits) if hits else None,
            "median": statistics.median(hits) if hits else None,
            "max": max(hits) if hits else None,
        },
        "by_surface": {
            surface: sum(1 for r in item_rows if r.get("surface") == surface)
            for surface in surfaces
        },
        "by_surface_calls": {
            surface: surface_calls.get(surface, 0) for surface in surfaces
        },
        "by_injected_into": by_injected_into,
        "follow_through": _follow_through(rows),
    }


def stats(*, now=None) -> dict:
    """Read lifetime and recent delivery distributions without rebuilding recall."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=WINDOW_DAYS)
    lifetime, recent = [], []
    for row in jsonl.read(config.recall_delivery_log()).rows:
        lifetime.append(row)
        stamp = _parse_stamp(row.get("at"))
        if stamp is not None and stamp >= cutoff:
            recent.append(row)
    return {
        "window_days": WINDOW_DAYS,
        "lifetime": _summary(lifetime),
        "window": _summary(recent),
    }


# ---- the per-session read (`api.recall_by_session`) ----

_INVALID_ECHO = 100

_BY_SESSION_MESSAGES = {
    "tenant_scoped": "the recall delivery log has no tenant isolation: "
                     "refused on a tenant-scoped host (DAIMON_TENANT_SCOPED)",
    "unreadable": "the recall delivery log cannot be read",
}


class RecallBySessionError(RuntimeError):
    """`by_session` could not answer. `code` is `tenant_scoped` or
    `unreadable`. Raised, never an empty result: empty would read as "no
    recall". The message never carries what was read."""

    def __init__(self, code: str):
        super().__init__(_BY_SESSION_MESSAGES[code])
        self.code = code


class SessionRecall(NamedTuple):
    """How recall served one session. Counts are events at one-second
    resolution and lower bounds; `project` is the bucket slug daimon resolved
    for the live session, None when no push row recorded it."""

    injections: int
    items_pushed: int
    pulls: int
    pulls_empty: int
    items_pulled: int
    first_ts: str
    last_ts: str
    project: str | None


class RecallBySession(NamedTuple):
    """`by_session`'s answer. `log_state` is `read`, `degraded` or `absent`,
    `earliest_ts` the oldest valid stamp in the whole log (it moves forward as
    the log is trimmed), `sessions` maps a cleaned id to its `SessionRecall`,
    `invalid` the first ids that were not session ids."""

    log_state: str
    earliest_ts: str
    sessions: dict
    invalid: tuple
    invalid_count: int
    retention_days: int


def _session_figures(rows: list[dict], wanted) -> dict:
    """`{session: SessionRecall}` for the sessions in `wanted` that have at
    least one `recall-inject` row. The event, "empty" and pairing rules are
    the ones `_follow_through` uses (`_event_key`, `_is_empty_pull`,
    `_paired_session`), with one difference: an empty placeholder row seeds
    a session here, so "recall ran and delivered nothing" is a zero row and
    not an absent one."""
    seen: dict[str, dict] = {}
    for row in rows:
        session = _paired_session(row)
        if (session is None or session not in wanted
                or row.get("surface") != "recall-inject"):
            continue
        found = seen.setdefault(session, {
            "pushes": set(), "items_pushed": 0, "pulls": {},
            "items_pulled": 0, "stamps": [], "project": None})
        found["stamps"].append(_event_stamp(row))
        project = row.get("session_project")
        if found["project"] is None and isinstance(project, str) and project:
            found["project"] = project
        if not _is_empty_pull(row):
            found["items_pushed"] += 1
            found["pushes"].add(_event_key(row))
    # A second pass, so a pull written before the session's first push still
    # pairs. A pull naming a session with no push row mints nothing.
    for row in rows:
        session = _paired_session(row)
        if row.get("surface") != "recall-search" or session not in seen:
            continue
        found = seen[session]
        found["stamps"].append(_event_stamp(row))
        delivered = not _is_empty_pull(row)
        found["items_pulled"] += delivered
        key = _event_key(row)
        found["pulls"][key] = found["pulls"].get(key, False) or delivered
    figures = {}
    for session, found in seen.items():
        first_ts, last_ts = _bounds(found["stamps"])
        figures[session] = SessionRecall(
            injections=len(found["pushes"]),
            items_pushed=found["items_pushed"],
            pulls=len(found["pulls"]),
            pulls_empty=sum(not full for full in found["pulls"].values()),
            items_pulled=found["items_pulled"],
            first_ts=first_ts, last_ts=last_ts, project=found["project"])
    return figures


def by_session(session_ids) -> RecallBySession:
    """What recall did for each of `session_ids`, from the delivery log.

    An id with no recorded push is not a key, so absent never reads as zero.
    Duplicates collapse after `clean_session`; ids that fail it are reported
    in `invalid` and never looked up. Raises `RecallBySessionError` on a
    tenant-scoped host, before anything is read, or when the log cannot be
    read, and `TypeError` for a bare string."""
    if config.tenant_scoped():
        raise RecallBySessionError("tenant_scoped")
    if isinstance(session_ids, (str, bytes)):
        raise TypeError("session_ids is an iterable of ids, not one string")
    wanted: dict[str, None] = {}
    invalid: list = []
    invalid_count = 0
    for value in session_ids:
        session = clean_session(value)
        if session is not None:
            wanted[session] = None
            continue
        invalid_count += 1
        if len(invalid) < _INVALID_ECHO:
            invalid.append(value)
    read = jsonl.read(config.recall_delivery_log())
    if read.cannot_scan:
        raise RecallBySessionError("unreadable")
    if read.health is jsonl.Health.ABSENT:
        log_state = "absent"
    elif read.torn or read.split or read.garbage:
        log_state = "degraded"
    else:
        log_state = "read"
    figures = _session_figures(read.rows, wanted)
    return RecallBySession(
        log_state=log_state,
        earliest_ts=_bounds(row.get("at") for row in read.rows)[0],
        sessions={s: figures[s] for s in wanted if s in figures},
        invalid=tuple(invalid), invalid_count=invalid_count,
        retention_days=RETENTION_DAYS)
