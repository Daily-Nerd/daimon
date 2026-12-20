"""The standing-rulings read and its briefing section.

`rulings_read` and `active_rulings` are the documented host-facing readers;
`daimon_briefing.briefing` re-exports both (and `RulingsRead`) as the same
objects, forever. `ruling_lines` renders the always-present rulings section
the composer puts at the top of a briefing.

This module never imports its parent package: importing `briefing.rulings`
runs `briefing/__init__.py` first, so anything defined there would be a
cycle. Every name the moved code needs lives in a sibling module.
"""

import os
from pathlib import Path
from typing import NamedTuple

from .. import checks_host, checks_runtime, config, display, marks, refutations, store
from ..invite import invite
from ..marks import RULING_MARK

# ---- #693: standing rulings — the always-present positive-polarity section ----

# The section renders at the TOP of the briefing, outside the drop order: a
# ruling is a human-ratified standing constraint, and budget pressure must
# never silently drop the one section whose whole point is that it cannot
# fade. Worst case (a full cap of maximum-length rulings) costs ~17-20% of
# the default 3000-token budget — pinned by test.
_RULING_HEADER = marks.RULINGS_HEADER


class RulingsRead(NamedTuple):
    """The result of one attempt to read standing rulings (#962). `state` is
    exactly one of "unresolved", "no-bucket", "unreadable", "read" — see
    `rulings_read`. `rows` is `[]` for every state but "read". `path` is the
    resolved refutations.jsonl path, or None exactly when `state` is
    "unresolved" — no other combination occurs.

    `rulings_read` never raises; it always returns one of the four states.
    `active_rulings` never raises either, and returns a plain list — a host
    that only wants "do I have anything to enforce" wraps that one, a host
    that must react to WHY an answer came back empty reads this one."""
    rows: list[dict]
    state: str
    path: Path | None


def rulings_read(project_dir=None, *, read=None) -> RulingsRead:
    """The pinned in-process read for standing rulings, sub-0.1ms against
    100ms+ for a `daimon ruling list --json` subprocess (#962). Every row
    matches `active_rulings`'s order: newest-activated first, ties broken on
    refutation_id (the fold keeps no finer stamp).

    `active_rulings` is reimplemented on top of this — the two cannot drift.
    Where it collapsed four distinct facts into one empty list, this names
    them:

    - "unresolved": `refutations._path` returned None, or raised, before a
      ledger path was ever produced — the project could not be identified at
      all (an unrouted call, or `config` itself failing to resolve, e.g. a
      corrupt `~/.daimon/env` file). `path` is None. Checked FIRST: nothing
      downstream is attempted once this fires.
    - "no-bucket": the path resolved, but the project's bucket directory
      does not exist — a mis-resolved `--project`, never written from.
    - "unreadable": the path resolved and the bucket exists, but the read
      could not be vouched for (`jsonl.Read.cannot_scan`: an OS error such as
      permissions, a symlink loop or a directory in the ledger's place, a
      transient failure that outlasted the retries, an undecodable byte), or
      the fold/sort raised over hand-edited
      rows (a stray non-list `anchors`/`evidence` on a hand-built row is one
      way to land here — known, not fixed by this function). `rows` is [].
    - "read": a successful read, including a bucket that simply carries no
      ledger yet (a clean empty read per `bucket_exists`'s own docstring)
      and a ledger whose malformed lines stay skipped and invisible, same
      as always.

    `read` is the `jsonl.read` result of this ledger when the caller (the
    view's snapshot) already holds it, so the file is read once.
    """
    try:
        path = refutations._path(project_dir)
    except Exception:
        return RulingsRead(rows=[], state="unresolved", path=None)
    if path is None:
        return RulingsRead(rows=[], state="unresolved", path=None)
    try:
        if not refutations.bucket_exists(project_dir):
            return RulingsRead(rows=[], state="no-bucket", path=path)
        got = refutations.read_events(project_dir, read=read)
        if got.unscannable:
            return RulingsRead(rows=[], state="unreadable", path=path)
        records = refutations.fold(got.rows)
        rows = [r for r in records.values()
                if r.get("state") == "active" and r.get("polarity") == "ruling"]
        rows.sort(key=lambda r: (int(r.get("activated_order") or 0),
                                 str(r.get("refutation_id") or "")),
                  reverse=True)
    except Exception:
        return RulingsRead(rows=[], state="unreadable", path=path)
    return RulingsRead(rows=rows, state="read", path=path)


class LayerRead(NamedTuple):
    """One layer's ruling read (#1093), in the same four-state vocabulary
    `rulings_read` documents for a project's own bucket ("unresolved",
    "no-bucket", "unreadable", "read"). `layer` is the absolute owning
    directory `config.layer_scopes` named — never a slug, since
    `layer_scopes` only ever names real ancestor directories."""
    layer: str
    rows: list[dict]
    state: str


class LayerRulingsRead(NamedTuple):
    """Per-layer reads for every eligible ancestor of `project_dir` (#1093),
    GLOBAL FIRST (farthest from the project), then progressively nearer —
    the render order `active_rulings` and `ruling_lines` both use.
    `config.layer_scopes` itself returns nearest-first (the order enforcement
    reasons about); this reverses it, once, here.

    Empty for a project with no eligible layers: `config.layer_scopes`
    returned [] (a slug or non-existent path, a tenant-scoped home, a
    project outside home, or simply no ancestor layer at all). Never raises:
    `layer_scopes` already never raises, and the guard here means a future
    change to it cannot reintroduce a crash on this read path either."""
    layers: list[LayerRead]


def layer_rulings_read(project_dir=None) -> LayerRulingsRead:
    try:
        scopes = config.layer_scopes(project_dir)
    except Exception:
        return LayerRulingsRead(layers=[])
    layers = []
    for layer in reversed(scopes):  # nearest-first -> global-first
        read = rulings_read(layer)
        layers.append(LayerRead(layer=layer, rows=read.rows, state=read.state))
    return LayerRulingsRead(layers=layers)


def _own_read(snap):
    """The project's own `RulingsRead` out of a snapshot, so a briefing reads
    the refutations ledger once. None (no snapshot) means "read it"; a
    snapshot whose fold raised (rulings None) reads as unreadable."""
    if snap is None:
        return None
    if snap.rulings is None:
        return RulingsRead(rows=[], state="unreadable", path=None)
    return snap.rulings


def active_rulings(project_dir=None, own=None) -> list[dict]:
    """Every active ruling for the briefing section: every eligible layer's
    active rulings (#1093), global first then progressively nearer, followed
    by the project's OWN active rulings — within each group, newest-
    activated first (ties break on refutation_id — the fold keeps no finer
    stamp). This is the SECTION's order, chosen so the cap slice in
    ruling_lines keeps the newest ratifications within each group;
    `daimon ruling list` and the viewer lane keep refutations.listing's own
    presentation order.

    Every row carries `inherited_from` (#1093): the absolute owning layer
    directory for a layer row, `None` for the project's own row. This is an
    IN-MEMORY tag only — nothing is ever written back into any ledger. A
    layer row carrying a `request_policy` is dropped entirely: the request
    fold and write boundary read only the project's OWN bucket
    (`requests.active_request_policies`), so rendering an inherited policy
    would tell the agent it may do something the write boundary refuses. The
    merged view is deduped by refutation_id, OWN ROW WINS (a ruling promoted
    from a layer into the project itself renders once, with no inherited
    tag) — the project's own read runs LAST here specifically so it always
    overwrites a same-id layer entry already in the merge.

    Fail-open: ANY error — path resolution, read, fold, or sort over
    hand-edited rows, a missing bucket, an unreadable ledger, a layer-walk
    failure — yields [] rather than costing the briefing. `rulings_read` and
    `layer_rulings_read` already catch all of these themselves, but the
    guard here is repeated on purpose: this is the pinned fail-open API
    (#940), and a future change to either sibling must not be able to
    reintroduce a crash here by accident. A host that needs to tell the
    failures apart reads `rulings_read` (own bucket) or `layer_rulings_read`
    (per layer) instead (#962, #1093)."""
    try:
        return _merged_active_rulings(project_dir, own=own)
    except Exception:
        return []


def _merged_active_rulings(project_dir=None, own=None) -> list[dict]:
    combined: dict = {}
    order: list = []

    def _add(row, inherited_from):
        rid = row.get("refutation_id")
        if not rid:
            return
        tagged = dict(row)
        tagged["inherited_from"] = inherited_from
        if rid not in combined:
            order.append(rid)
        combined[rid] = tagged  # last write wins; own is added last below

    for layer in layer_rulings_read(project_dir).layers:
        for row in layer.rows:
            if isinstance(row.get("request_policy"), dict):
                continue  # #1093: an inherited policy grants nothing here
            _add(row, layer.layer)
    for row in (own if own is not None else rulings_read(project_dir)).rows:
        _add(row, None)
    return [combined[rid] for rid in order]


# ---- #1089: code-enforced rulings render as one compact line -------------
#
# A ruling whose authority lives in daimon's own code — a `request_policy`
# the request fold and write boundary enforce (#961 slices 4-5), or an
# `enforce` check the pre-action hook denies against (#943) — costs the same
# render bytes as a prose ruling the agent must actually read, for no
# reason: the agent is bound by it either way. Only these two classes get a
# compact line, built from their own fields, never the human verdict; every
# other ruling (and either of these two when its fields cannot be read
# cleanly) renders its prose exactly as before — the header, the `§ `
# prefix, the over-cap note and the `[<authority>-written]` suffix are
# frozen for that path.

_POLICY_LEGEND = ("  info: answerable from existing artifacts, asks for no "
                  "change or effort; anything else stays work")


def _slug_label(slug) -> str:
    """A short, human-shaped display name for a `request_policy` slug —
    never the raw slug itself (#1089). Reads the same bucket listing
    `daimon projects` does: a stamped `project_name` (#672) when this
    slug's bucket has one. Absent that (a torn bucket, a pre-#672
    checkpoint, or a policy naming a project with no bucket here yet), a
    `store.project_slug`-shaped slug is always a flattened absolute path
    (leading '-', since every real project directory starts with '/'), so
    its last '-'-joined token is at least bounded and human-shaped even
    when it doesn't recover the real directory name; anything else (a
    short mnemonic slug — `_POLICY_SLUG_RE` allows one, and a hand-ratified
    grant may name one directly) is already a label and passes through."""
    slug = str(slug or "")
    for row in store.list_buckets():
        if row.get("slug") != slug:
            continue
        name = (row.get("checkpoint") or {}).get("project_name")
        if isinstance(name, str) and name.strip():
            return name.strip()
        break
    if not slug.startswith("-"):
        return slug
    return slug.rsplit("-", 1)[-1] or slug


def _policy_line(policy) -> str | None:
    """One compact line for a `request_policy`-carrying ruling, or None when
    its fields don't parse as one of the two ratified shapes (#961) — the
    caller falls back to prose rather than rendering nothing."""
    verb = policy.get("verb")
    kind = policy.get("kind")
    by = policy.get("by")
    if by != "agent" or not kind:
        return None
    if verb == "open":
        to = policy.get("to")
        if not to:
            return None
        return f"{RULING_MARK} policy: agent may open {kind} asks → {_slug_label(to)}"
    if verb == "accept":
        sender = policy.get("sender")
        if not sender:
            return None
        return (f"{RULING_MARK} policy: {_slug_label(sender)}'s agent may accept "
                f"{kind} asks here")
    return None


def _check_line(row, check) -> str | None:
    """One compact line for an `enforce` check-carrying ruling, but only
    when THIS briefed host actually delivers `enforce` for it — otherwise
    None, so the caller falls back to the full prose (#1089).

    The host is read from `config.capture_host()`, the same trusted hint
    capture already forwards (#594) — a capture-invoking hook now tags the
    `daimon brief` subprocess with its own host name the identical way it
    already tags its own session-end capture. `checks_host.PROFILES.get`
    on an unknown or absent host, and `mode_for` on a missing profile, both
    resolve to `unsupported` by construction — Windsurf (`unsupported`),
    Kimi (no profile at all) and an undeterminable host all fall through
    to prose here with no special-casing."""
    if check.get("intent") != "enforce":
        return None
    profile = checks_host.PROFILES.get(config.capture_host() or "")
    if checks_host.mode_for(profile, "enforce") != "enforce":
        return None
    subject = str(row.get("subject") or "").strip()
    ruling_id = str(row.get("refutation_id") or "").strip()
    if not subject or not ruling_id:
        return None
    return (f"{RULING_MARK} enforced: {subject}"
            + invite(f"daimon ruling show {ruling_id}", " ({})"))


def _compact_line(row):
    """`(line, class)` for a code-enforced ruling that rendered compact, or
    `(None, None)` to fall back to its prose. Policy first, then an
    enforced check (a ruling is not expected to carry both, but nothing
    here assumes it can't); either lookup failing outright — a malformed
    hand-edited field, a filesystem read inside `_slug_label`, a broken
    host lookup — is caught here so ONE ruling's bad data degrades to its
    own prose line rather than dropping the whole section (#940's fail-open
    posture, held per-row instead of per-section for this one path)."""
    policy = row.get("request_policy")
    if isinstance(policy, dict):
        try:
            line = _policy_line(policy)
        except Exception:
            line = None
        if line is not None:
            return line, "policy"
    check = row.get("check")
    if isinstance(check, dict):
        try:
            line = _check_line(row, check)
        except Exception:
            line = None
        if line is not None:
            return line, "check"
    return None, None


def _layer_suffix(row) -> str:
    """The `[from ~/work]` render tag for an inherited row (#1093), in the
    style of the existing `[<authority>-written]` suffix — "" for a project's
    own row (`inherited_from` is `None`). When both suffixes apply they
    render in a PINNED order, authority first: `§ verdict  [agent-written]
    [from ~/work]` — a future change to this order must update both this
    function and the echo filter's key-building in store.py, which mirrors
    it exactly."""
    inherited_from = row.get("inherited_from")
    if not inherited_from:
        return ""
    return f"  [from {config.home_relative(inherited_from)}]"


def _is_slug_input(project_dir) -> bool:
    """True when `project_dir` names a bucket SLUG rather than a directory
    path (#1093) — `brief --slug` and MCP `daimon_brief(slug=...)` pass a
    bare slug straight through as `project_dir`.

    Mirrors `config.resolve_project_dir`'s own `looks_like_path` test (a
    path SEPARATOR, not disk existence): a real `store.project_slug`-shaped
    slug never contains one (it is a flattened absolute path, `os.sep`
    replaced throughout), while every directory path does, whether or not it
    exists on THIS filesystem. Existence cannot be the test — the suite (and
    production callers routing by an as-yet-uncreated project path) pass
    plenty of well-formed absolute paths that name no real directory, and
    `layer_scopes` already answers [] for those on its own terms without
    this function calling them a slug. Never raises (an `os` failure reads
    as "not a slug", the same silence every other layer-read failure gets
    here)."""
    if not project_dir:
        return False
    try:
        text = str(project_dir)
        looks_like_path = (os.sep in text
                           or (os.altsep is not None and os.altsep in text))
        return not looks_like_path
    except Exception:
        return False


def _inherited_notes(project_dir) -> list[str]:
    """The loud, but never section-costing, notes about the layer walk
    (#1093): a slug can never resolve one (`layer_scopes` always answers []
    for a slug, and a silent [] would read as "no layers exist" rather than
    "layers were never even asked"); an unreadable layer ledger costs that
    layer's rows but is never silent either. Both render ONLY when the
    caller already decided the section renders at all — an empty section
    stays empty furniture-free, per #940."""
    if _is_slug_input(project_dir):
        return ["  (inherited rulings not resolved for a slug)"]
    try:
        layers = layer_rulings_read(project_dir).layers
    except Exception:
        return []
    notes = []
    for layer in layers:
        if layer.state not in ("read", "no-bucket"):
            notes.append(f"  (inherited rulings from "
                        f"{config.home_relative(layer.layer)} unreadable)")
    return notes


def _manifest_enforce_lines(project_dir, rendered_ids: set) -> list[str]:
    """One compact line per `checks_runtime.armed_for(project_dir)` manifest
    entry whose ruling id is not already in `rendered_ids` (#1093).

    Returns EVERY matching entry, uncapped — the caller (`ruling_lines`)
    gives these lines only the room left under `DAIMON_RULING_CAP` after the
    ledger rows and folds the rest into the same over-cap count: a manifest
    line is still one ruling in force against the cap, not a bonus outside
    it.

    This is the worktree case: `config.layer_scopes` never treats anything
    inside a git working tree as a layer, so a worktree's ledger walk never
    sees the parent repo's rulings at all — but the pre-action hook still
    enforces them there, because `armed_for` matches by directory PREFIX,
    with no git awareness. Reading the manifest directly is how this section
    stays honest about what actually fires in a worktree, without re-walking
    layers (`refutations.listing` — and therefore `checks_sync._wanted` — must
    keep its own un-widened default, or a child sync would arm the same
    check a second time under its own root).

    Gated on the SAME host check `_check_line` uses (`config.capture_host()`
    delivering `enforce` per `checks_host`): a manifest entry carries no
    verdict prose to fall back to, only structural fields (`match`,
    `project_dir`, `ruling_id`) that were always meant for a hook to read,
    so a host that does not deliver `enforce` sees no line here at all,
    never a fallback. Filtered to `intent == "enforce"` — a `warn` or
    `record-only` check blocks nothing, so a worktree missing one is lower
    stakes than the enforce case this exists for. Fail-open throughout: `[]`
    on any failure, and one bad entry is skipped rather than dropping the
    rest."""
    try:
        if not isinstance(project_dir, str) or not project_dir:
            return []
        if not (os.path.isabs(project_dir) and os.path.isdir(project_dir)):
            return []
        profile = checks_host.PROFILES.get(config.capture_host() or "")
        if checks_host.mode_for(profile, "enforce") != "enforce":
            return []
        # The path resolved through config, not left to checks_runtime: the
        # runtime has its own env reader (a hook mirror) that knows nothing of
        # a settings override, so under a sandbox it would read the real dir.
        manifest = checks_runtime.load_manifest(
            config.checks_dir() / checks_runtime.MANIFEST_NAME)
        entries = checks_runtime.armed_for(project_dir, manifest)
    except Exception:
        return []
    lines = []
    for entry in entries:
        try:
            if not isinstance(entry, dict) or entry.get("intent") != "enforce":
                continue
            ruling_id = str(entry.get("ruling_id") or "")
            if not ruling_id or ruling_id in rendered_ids:
                continue
            match = display.one_line(entry.get("match"))
            root = display.one_line(entry.get("project_dir"))
            if not match or not root:
                continue
            lines.append(f"{RULING_MARK} enforced from {config.home_relative(root)}: "
                        f"{match}  [{ruling_id}]")
            rendered_ids.add(ruling_id)
        except Exception:
            continue
    return lines


def ruling_lines(project_dir=None, *, snap=None) -> list[str]:
    """The section's rendered lines ([] when there is nothing at all to show
    — the section is skeleton furniture, but empty furniture is noise).
    Verdict, never subject, for a PROSE ruling: the verdict IS the rule text
    (cli._print_ruling's contract, one vocabulary across surfaces). A
    code-enforced ruling (#1089: a `request_policy` or an `enforce` check
    this host delivers) renders a compact line from its own fields instead
    — see `_compact_line` — plus one fixed legend line, once, when at least
    one policy ruling rendered compact.

    #1093: layer rulings (`active_rulings` — global first, then
    progressively nearer, then the project's own) render before the
    project's own, each layer row suffixed `[from ~/work]` (`_layer_suffix`)
    — an inherited `request_policy` row never reaches here at all
    (`active_rulings` drops it). After the ledger rows, one compact line per
    manifest entry `checks_runtime.armed_for` finds for this directory whose
    id was not already rendered (`_manifest_enforce_lines`) — this is what
    keeps a WORKTREE (never a layer) honest about a parent repo's enforce
    checks even though its ledger walk cannot see them. A manifest line is
    still one ruling against DAIMON_RULING_CAP: it gets only the room left
    after the ledger rows, and whatever does not fit folds into the same
    over-cap count as a withheld ledger row, never rendered as a free bonus
    outside the cap. The section renders when EITHER the ledger rows or the
    manifest lines are non-empty — a worktree with an empty ledger but an
    armed parent check is not "nothing to show" — and only then do the
    loud-but-non-costing notes (`_inherited_notes`: an unreadable layer, or
    a slug that resolves no layers at all) get a line.

    Backstops, both LOUD: more actives than DAIMON_RULING_CAP — a
    hand-edited ledger, or simply LOWERING the cap after activations, a
    supported move the cap guard's own error text invites — renders the
    cap's worth PLUS a note naming how many were withheld, ledger rows and
    manifest lines combined (a silent truncation of human-ratified
    constraints, or of what actually fires in a worktree, is the one
    failure this section must never have; the note points at `daimon ruling
    list --inherited`, the flag #1095 ships, since the withheld count can
    include inherited rows too); a hand-edited verdict longer than the
    write-time bound is clipped with a visible marker; an empty verdict
    renders nothing. Non-human `text_authored_by` is labeled with its own
    AUTHORITY word (agent / mechanical — CHANNEL_AUTHORITY's vocabulary,
    cli._print_ruling's own label) even after human ratification — who
    wrote the words survives who approved them. Neither the authority
    suffix, the layer suffix, nor the cap counts the code-enforced classes
    any differently: a compact ruling is still one ruling against the cap."""
    rows = [r for r in active_rulings(
                project_dir, own=_own_read(snap))
            if str(r.get("verdict") or "").strip()]
    if rows:
        # The one mask policy: the standing rulings are human-ratified
        # furniture, so a closed trust ledger does not blank them (the
        # refutations columns are `False` in view.MASK_POLICY), but a whole
        # value that is forgotten is blank and a quarantined one the marker.
        # The empty-verdict filter above looks at the raw rule, so a forgotten
        # verdict leaves its row in place, blank.
        from .. import view
        rows = view.masked(project_dir, "refutations.jsonl", rows, snap=snap)
        # A ruling line is one physical line whatever the row holds: the
        # masked rows are copies, flattened once here for every column the
        # lines below print (verdict, subject, policy kind).
        rows = [display.line_tree(row) for row in rows]
    try:
        cap = config.ruling_cap()
    except Exception:
        return []
    shown, over = rows[:cap], rows[cap:]
    rendered_ids = {str(row.get("refutation_id")) for row in shown}
    manifest_all = _manifest_enforce_lines(project_dir, rendered_ids)
    if not shown and not manifest_all:
        return []
    # The manifest lines share the SAME cap as the ledger rows: they get
    # whatever room the ledger rows left, and anything past that room folds
    # into the over-cap count below rather than rendering uncapped.
    room = max(0, cap - len(shown))
    manifest_lines, manifest_over = manifest_all[:room], manifest_all[room:]
    total_over = len(over) + len(manifest_over)
    lines = [_RULING_HEADER]
    lines.extend(_inherited_notes(project_dir))
    policy_rendered = False
    for row in shown:
        # a withheld enforcement value must not read as a complete rule
        ratified_tag = ("  [not as ratified]"
                        if row.get("as_ratified") is False else "")
        suffix = ratified_tag + _layer_suffix(row)
        compact, cls = _compact_line(row)
        if compact is not None:
            lines.append(compact + suffix)
            if cls == "policy":
                policy_rendered = True
            continue
        verdict = str(row.get("verdict") or "")
        if len(verdict) > refutations._MAX_RULING_TEXT:
            verdict = verdict[:refutations._MAX_RULING_TEXT] + "…"
        authored = row.get("text_authored_by")
        authored_suffix = (f"  [{authored}-written]"
                          if authored and authored != "human" else "")
        lines.append(f"{RULING_MARK} {verdict}{authored_suffix}{suffix}")
    if policy_rendered:
        lines.append(_POLICY_LEGEND)
    lines.extend(manifest_lines)
    if total_over:
        plural = "s" if total_over != 1 else ""
        lines.append(f"  (+{total_over} active ruling{plural} over cap"
                     + invite("daimon ruling list --inherited",
                              " — {} shows all") + ")")
    return lines
