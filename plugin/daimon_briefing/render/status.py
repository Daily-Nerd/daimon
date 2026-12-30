"""Renderers for `daimon status` (and the heal outstanding lines it shares),
plain and rich.

`render.render_status` is the dispatcher: it asks the one `supports_rich`
gate in `render` and calls `_plain_status` or `_rich_status` here. This module
never imports `render`, so the gate stays patchable in one place. `rich` is
imported lazily inside the rich branch, as in `render`.
"""

import re

from .. import display, marks, redact


def _print_skips_plain(n) -> None:
    """Informational, not a warning (#28): a skip is by-design (too-short
    session), but an invisible skip reads as a captured session."""
    if n:
        print(f"recent sessions skipped (too short to serialize): {n}")


def _ledger_window_lines(data: dict) -> list:
    """The two facts about what the failure fold covered: sessions that are
    lost (transcript gone, never outstanding) and the log being longer than
    the window that is read. Empty when neither applies."""
    lines = []
    if data.get("lost"):
        lines.append(display.lost_sessions_line(data["lost"]))
    if data.get("serialize_log_cut"):
        lines.append(display.serialize_log_cut_line())
    return lines


def _print_crash_plain(crash) -> None:
    """One line for the newest child-process crash (#28). serialize-crash.log
    is where spawn_serialize points child stderr; before this, nothing ever
    read it back. No-op when the log is absent/empty."""
    if not crash:
        return
    print(f"last serialize crash: {crash['age']} ago — {crash['last_line']}")
    print(f"  full traceback: {crash['path']}")


def _print_recall_error_plain(err) -> None:
    """Newest swallowed recall-index error (#28) — without it, a broken index
    reads as \"no prior work\"."""
    if not err:
        return
    print(f"last recall error: {err['age']} ago — {err['last_line']}")


def _recall_index_line(att) -> str | None:
    """One line of index attribution (#233), or None when there is no index.
    The unattributed clause appears only when dark matter exists — silence
    stays the default for a fully-stamped store."""
    if not att:
        return None
    if att["unattributed"]:
        return (f"recall index: {att['items']} items "
                f"({att['unattributed']} unattributed — reachable only via "
                f"recall --all-projects)")
    return f"recall index: {att['items']} items"


# The bookkeeping tail of a ledger error line (ledger.py:132-134) — the
# transcript path is already reachable from the record, and `after Ns` is a
# duration, not a cause. Anchored at the end so a message that merely mentions
# a transcript mid-sentence keeps it.
_CAUSE_TAIL_RE = re.compile(r"\s*\(transcript: .+?\)(?: after \d+s)?\s*$")
# Status is a diagnostic surface, not a pager: a backend can put kilobytes into
# an exception message. 160 chars is one wrapped line on an 80-column terminal
# and comfortably fits the shapes that actually occur ("command backend exited
# 1 (stderr: <path>)", "LLM unreachable/timeout after 3 tries at <base>").
_CAUSE_MAX_CHARS = 160


def _failure_cause(line) -> str | None:
    """The human-meaningful half of a ledger error line (#474): everything
    between the `error: ` prefix and the transcript/duration bookkeeping,
    flattened to one bounded line. None for anything that is not an error line
    — hung records carry `line: None` by construction, and status must degrade
    to its pre-#474 output rather than print a dangling label.

    Redacted here because result lines are NOT scrubbed at write time
    (_append_serialize_log and hooks._ledger_capture_failure both write
    `str(exc)` raw) — same #141 rule the backend-stderr log applies."""
    if not isinstance(line, str):
        return None
    text = " ".join(line.split())
    if not text.startswith("error: "):
        return None
    text = _CAUSE_TAIL_RE.sub("", text[len("error: "):]).strip()
    if not text:
        return None
    text, _ = redact.redact_text(text)
    return display.shorten(text, _CAUSE_MAX_CHARS, hard=True)


def _outstanding_lines(outstanding) -> list:
    """Human lines for lost sessions; empty list when nothing is outstanding."""
    lines = []
    for f in outstanding:
        age = f["age_str"]
        if f["kind"] == "in-flight":
            # #936: a heal retry still running. Say so, and say what NOT to
            # do: the old wording pointed at --force while the repair ran.
            hb = f.get("heartbeat_age")
            beat = f"heartbeat {int(hb)}s ago" if hb is not None else "starting"
            lines.append(f"  - {f['sid']}  repairing ({beat}) — heal is running, "
                         "do not force a second one")
            continue
        if f["kind"] == "hung":
            # #28: a hung spawn whose transcript survived is healable now.
            if f["class"] == "healable":
                lines.append(
                    f"  - {f['sid']}  spawned {age} ago, no result "
                    f"(hung/killed) — run `daimon heal`"
                )
            elif f["class"] == "import":
                # #1236: an import attempt that never reported. Its resume
                # is `daimon import`, never heal.
                lines.append(
                    f"  - {f['sid']}  import started {age} ago, no result "
                    f"(hung/killed) — re-run `daimon import` to resume"
                )
            else:
                lines.append(
                    f"  - {f['sid']}  spawned {age} ago, no result "
                    f"(hung/killed; transcript unavailable); "
                    f"end it: `daimon heal --dismiss {f['sid']}`"
                )
        elif f["class"] == "retry-exhausted":
            # #15: name the escape hatch here — this is the one place an
            # operator sees "retry-exhausted" without already reading heal's
            # own skip reason.
            lines.append(
                f"  - {f['sid']}  error {age} ago — retry attempted, still failing "
                f"(re-run with `daimon heal --force`, or end it: "
                f"`daimon heal --dismiss {f['sid']}`)"
            )
        elif f["class"] == "unrecoverable":
            lines.append(f"  - {f['sid']}  error {age} ago — no spawn record, "
                         f"cannot auto-heal; end it: "
                         f"`daimon heal --dismiss {f['sid']}`")
        elif f["class"] == "project-unknown":
            # #1213: heal would file the checkpoint in the global dir, so it
            # waits for a person to name the project.
            lines.append(f"  - {f['sid']}  error {age} ago — project unknown, "
                         "heal will not route it to the global dir "
                         "(`daimon serialize <transcript> --project <dir>`)")
        elif f["class"] == "import":
            # #1236: a failed import attempt. heal never retries it; the
            # import's own resume skips done sessions and retries this one.
            lines.append(f"  - {f['sid']}  import failed {age} ago — "
                         "re-run `daimon import` to resume (heal never "
                         "retries an import)")
        elif f["class"] == "admission-refused":
            # D10.4: heal holds this back until the ledger reads again, so
            # "run heal" alone would send the reader in a circle.
            # #1236: once the ledger reads again a held import reclassifies
            # as `import`, which heal never takes, so its cure is named here.
            cure = ("re-run `daimon import`"
                    if f.get("reason") == "import" else "`daimon heal`")
            lines.append(f"  - {f['sid']}  admission refused: events.jsonl is "
                         f"{f['state']}; {f['hint']}, then {cure}")
            continue
        else:
            lines.append(f"  - {f['sid']}  error {age} ago — run `daimon heal`")
        # #474: the cause has always been in the record and was never read.
        # A continuation line keeps the class-specific hint (the actionable
        # part) at the end of the first line where operators already look.
        cause = _failure_cause(f.get("line"))
        if cause:
            lines.append(f"    cause: {cause}")
    return lines


def _capture_alarm_lines(alarm: dict) -> list[str]:
    """The silent-capture FAIL banner (#265), shared verbatim by the plain and
    rich renderers (#29): a headline plus the three concrete fix hints. Rendered
    at the very TOP of status because it flags a class of failure — hooks firing
    but zero checkpoints landing — that otherwise stays invisible until a
    briefing turns up empty."""
    n, days = alarm["spawns"], alarm["window_days"]
    return [
        f"FAIL — silent capture failure: {n} session{'s' if n != 1 else ''} "
        f"observed in the last {days} days, 0 checkpoints written",
        "  → run `daimon heal` to recover the most recent lost session",
        "  → inspect serialize.log for the underlying error",
        "  → run `daimon configure --test` to verify the serialize backend",
    ]


def _rescue_none_warns(data: dict) -> bool:
    """#475 part 2: the "none" posture warning ("`command` backend has no
    rescue path") fires ONLY when there is a real failure to point at.

    Gated on posture == "none" AND the 14-day capture window has errors > 0
    — same shape as the #349 false positive removed and the #477 fix that
    just landed: an operator who pinned `command` deliberately must not see
    a permanent warning about a permanent property of their own choice.
    `covered` / `disabled` / `no-backend` never warn at all (#84: no line,
    no false alarms)."""
    return (data.get("rescue_posture") == "none"
            and (data.get("rescue_window_errors") or 0) > 0)


def _forget_hits_line(data: dict) -> str | None:
    """#404: one line when the value-keyed tombstone has caught a re-assertion
    on this install; silent otherwise (same 'quiet by default' rule as the team
    and receipts lines). Shows the count + most-recent stamp, never the
    suppressed claim text."""
    fh = data.get("forget_hits")
    if not isinstance(fh, dict):
        return None
    n = fh.get("count") or 0
    if not n:
        return None
    ts = fh.get("last_hit_at") or "unknown"
    return (f"forget ledger (this project): suppressed {n} "
            f"re-assertion{'s' if n != 1 else ''}, most recent {ts}")


def _request_notes(data: dict) -> tuple:
    """#1132 PR 10a: the notes of the joins behind the requests counts (a
    sender or recipient whose ledger could not be proven), one warning line
    each, whether or not the counts are zero."""
    counts = data.get("requests")
    notes = counts.get("notes") if isinstance(counts, dict) else None
    return tuple(notes) if notes else ()


def _requests_line(data: dict) -> str | None:
    """#694 PR 3: one line summarizing the cross-project ask ledger — open
    sent / awaiting-you counts, read through the composer so the numbers
    agree with both ambient panels. Silent when both are zero (same "quiet
    by default" rule as the team/receipts/forget-hits lines)."""
    counts = data.get("requests")
    if not isinstance(counts, dict):
        return None
    sent = counts.get("open_sent") or 0
    awaiting = counts.get("awaiting_you") or 0
    if not sent and not awaiting:
        return None
    return (f"requests: {sent} open sent, {awaiting} awaiting you — "
            "daimon request list / inbox")


def _peers_lines(data: dict) -> list:
    """D1: the peers line (counts of what other people's machines sent) and
    the peers ledger note, from `peer_reports.status_fact`. Silent when
    nothing was taken or held and the ledger is clean."""
    fact = data.get("peers")
    if not isinstance(fact, dict):
        return []
    lines = []
    if fact.get("taken") or fact.get("held"):
        lines.append(marks.PEERS_LINE.format(taken=fact.get("taken") or 0,
                                             held=fact.get("held") or 0))
    if fact.get("note"):
        lines.append(fact["note"])
    return lines


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _ledger_state_text(entry: dict) -> str:
    counts = ", ".join(f"{entry[k]} {k}" for k in ("torn", "split", "garbage")
                       if entry.get(k))
    return f"{entry['state']} ({counts})" if counts else str(entry["state"])


def _store_line(data: dict) -> str:
    """#1560: whether the store can be written, from a probe that left no
    file. One line, always, so an agent that finds a project "empty" can tell
    a store it cannot write from a project nothing was written to."""
    store_fact = data.get("store")
    if not isinstance(store_fact, dict):
        return ""
    if store_fact.get("writable"):
        return "store writable: yes"
    return (f"store writable: no ({store_fact.get('path')}, "
            f"errno {store_fact.get('errno')}"
            f"{': ' + store_fact['reason'] if store_fact.get('reason') else ''}"
            ")")


def _ledger_lines(data: dict) -> list:
    """#1132 PR 2b: the ledger census on `daimon status`.

    One compact line when every bucket ledger is ok or absent. Otherwise one
    line per ledger that is not, or that still carries a forgotten value, and
    one for undeclared files. Counts and names only: the census never holds a
    value, so there is nothing here to leak. Read-only, and it never changes
    status's exit code."""
    census = data.get("ledgers")
    if not isinstance(census, dict):
        return []
    lines = []
    tally: dict = {}
    for name, entry in (census.get("ledgers") or {}).items():
        tombstoned = entry.get("tombstoned_present") or 0
        if entry["state"] in ("ok", "absent") and not tombstoned:
            tally[entry["state"]] = tally.get(entry["state"], 0) + 1
            continue
        text = _ledger_state_text(entry)
        if tombstoned:
            text += ", " + _plural(tombstoned, "row still carries",
                                   "rows still carry") + " a forgotten value"
        fix = (census.get("repair") or {}).get(name)
        if fix:
            text += f"; {fix['hint']} ({fix['path']})"
        lines.append(f"⚠ ledger {name}: {text}")
    for name, entry in (census.get("other") or {}).items():
        if entry["state"] not in ("ok", "absent"):
            lines.append(f"⚠ ledger file {name}: {_ledger_state_text(entry)}")
    for entry in census.get("admission") or []:
        lines.append(
            f"⚠ admission refused: {entry['count']} session(s) of "
            f"{entry['slug']} not serialized: events.jsonl is "
            f"{entry['state']}; {entry['hint']} ({entry['path']})")
    for entry in census.get("forget_incomplete") or []:
        shown = f" ({entry['detail']})" if entry.get("detail") else ""
        lines.append(
            f"⚠ forget set incomplete: {entry['slug']} events.jsonl is "
            f"{entry['state']}{shown}; {entry['hint']} ({entry['path']})")
    if census.get("forgotten_check") == "unavailable":
        state = (census.get("ledgers") or {}).get(
            "events.jsonl", {}).get("state")
        lines.append("⚠ forgotten-value check unavailable: "
                     f"events.jsonl is {state}")
    checkpoints = census.get("checkpoints") or {}
    residue = checkpoints.get("tombstoned_present") or 0
    if residue:
        lines.append("⚠ checkpoint surfaces: " + _plural(
            residue, "item still carries", "items still carry")
            + " a forgotten value")
    unscannable = checkpoints.get("unscannable") or 0
    if unscannable:
        lines.append("⚠ checkpoint surfaces: " + _plural(
            unscannable, "file", "files") + " could not be scanned")
    if census.get("undeclared"):
        lines.append("⚠ undeclared ledger file: "
                     + ", ".join(census["undeclared"]))
    if not lines and tally:
        lines.append("ledgers: " + ", ".join(
            f"{tally[s]} {s}" for s in ("ok", "absent") if s in tally))
    return lines


def _ruling_echo_line(data: dict) -> str | None:
    """#693: one line when the admission filter has dropped a ruling echo on
    this install; silent otherwise. Its own counter, never folded into the
    forget-suppression number — the echo rate is a different measurement."""
    fh = data.get("forget_hits")
    if not isinstance(fh, dict):
        return None
    n = fh.get("ruling_echo_count") or 0
    if not n:
        return None
    return (f"ruling echo (this project): dropped {n} "
            f"re-extraction{'s' if n != 1 else ''} of active ruling text "
            "at admission")


def _handoff_line(data: dict) -> str | None:
    """#662: one line when a handoff baton is waiting — this project wrote
    one and no session has consumed it yet. `data["handoff"]` is already
    "waiting only" (store.active_handoff returns None once two sessions
    have serialized past it, #523); silent otherwise, same "quiet by
    default" rule as the team/receipts/forget-hits/requests lines. Never
    the baton TEXT — that belongs to `daimon brief`, not status (the issue
    is explicit)."""
    handoff = data.get("handoff")
    if not isinstance(handoff, dict):
        return None
    written_at = handoff.get("written_at") or "unknown"
    return f"handoff: waiting baton, written {written_at} — daimon brief"


def _plugin_drift_line(pd: dict) -> str:
    """#554: name BOTH versions and the command that moves the stale half.
    "out of date" alone does not say which half, and the two are updated by
    different tools. The restart is part of the fix, not a footnote: hooks
    resolve at session start, so an updated plugin changes nothing until then.
    """
    if pd.get("behind"):
        fix = ("run /plugin in Claude Code and update daimon, then restart the "
               "session — hooks resolve at session start")
    else:
        fix = ("upgrade the CLI with `uv tool upgrade daimon-briefing`, then "
               "restart the session — hooks resolve at session start")
    return (f"⚠ Claude Code plugin is {pd['installed']} but the daimon CLI is "
            f"{pd['cli']} — {fix}")


def _checks_status_line(data: dict) -> str:
    """#943 slice 5: one line on `daimon status`, or none at all.

    Quiet by default (#113's rule): a machine that never armed or proposed a
    check gets no line, so the feature cannot generate a permanent warning
    about not being used. The liveness half is the point — `never fired`
    beside a non-zero armed count is the state that used to be invisible."""
    c = data.get("checks")
    if not c:
        return ""
    proposed = f" ({c['proposed']} proposed)" if c.get("proposed") else ""
    if c.get("log_state") == "unreadable":
        live = "firing log unreadable"
    elif c.get("age"):
        live = f"last fired {c['age']} ago"
    elif c.get("last_ts"):
        # A row that will not parse still proves the check RAN, and `never
        # fired` here is the false negative this line exists to remove. The
        # stamp itself stays out: the log is declared to hold no plaintext,
        # and a value outside the minted format is not trusted to.
        live = "last fired, timestamp unreadable"
    else:
        live = "never fired"
    drift = " · manifest drifted, run daimon check sync" if c.get("drift") else ""
    return f"checks: {c['armed']} armed{proposed}, {live}{drift}"


def _migrated_lines(ident: dict) -> list:
    """#963: where this bucket came from, when it came from somewhere.

    Provenance, not a warning: the migration already happened, and the line
    exists so a person reading `status` after an upgrade can tell a bucket
    that was moved from one that was always here. The unmigrated half of the
    same fact is a health WARNING instead, because it names work still to do.
    Silent when nothing migrated, the same quiet-by-default rule the team and
    receipts lines follow."""
    out = []
    for entry in ident.get("migrated") or []:
        stamp = str(entry.get("ts") or "")[:10]
        on = f" on {stamp}" if stamp else ""
        # #963: a migration somebody finished themselves is still a migration,
        # and the row that closed it says so. A stored field with no renderer
        # is a lie, so the qualifier is shown rather than folded away.
        note = (" (finished outside daimon)"
                if entry.get("observed") else "")
        out.append(f"migrated: from {entry.get('slug')}{on}{note}")
    return out


# #1414: reasons that mean there is nothing for a person to read: no handsal
# here, a platform that is never read, or a shared home. `--json` and the MCP
# tool always carry the row.
_MACHINE_QUIET = frozenset({"binary_missing", "unsupported_platform",
                            "tenant_scope"})
_MACHINE_WORDS = {"not_set_up": "not set up"}


def _short_org(org: str) -> str:
    """handsal's `hash12`, so a person can compare the line with a handsal
    prompt: the 12 characters after `uEi`, which every hash string starts
    with, in three groups of four."""
    return f"{org[3:7]} {org[7:11]} {org[11:15]}"


def _machine_lines(data: dict) -> list:
    """One line per handsal row of this machine; nothing when it has no
    handsal to speak of."""
    lines = []
    for row in data.get("machine") or ():
        org, status, reason = row["org"], row["status"], row["reason"]
        if status in ("not_set_up", "withheld") and reason in _MACHINE_QUIET:
            continue
        who = f"org {_short_org(org)} " if org else ""
        word = _MACHINE_WORDS.get(status, status)
        why = "" if status == "enrolled" else f" ({reason})"
        fix = (", update handsal"
               if org is None and reason == "unsupported_command" else "")
        lines.append(f"handsal: {who}{word}{why}{fix}")
    return lines


def _plain_status(data: dict) -> None:
    alarm = data.get("capture_alarm")
    if alarm:
        for line in _capture_alarm_lines(alarm):
            print(line)
    ident = data.get("identity")
    if ident:
        print(f"identity: {ident['cwd']}  →  git-root {ident['git_root']}  →  bucket {ident['slug']}")
        for line in _migrated_lines(ident):
            print(line)
    health = data.get("health")
    if health:
        print(health["verdict"])
        for w in health["warnings"][1:]:
            print(f"  ⚠ {w}")
    if data.get("hook_drift"):
        print("⚠ installed hooks out of date — run daimon hooks status")
    if data.get("skill_drift"):
        print("⚠ installed skill out of date — run daimon skill status")
    if data.get("plugin_drift"):
        print(_plugin_drift_line(data["plugin_drift"]))
    if data.get("rescue_gap"):
        print("⚠ primary is a remote gateway and no fallback backend resolves "
              "— gateway failures won't be rescued (install claude or set "
              "DAIMON_LLM_COMMAND)")
    if _rescue_none_warns(data):
        print("⚠ the `command` backend has no rescue path — a failing "
              "command is not retried or substituted. Set "
              "DAIMON_LLM_COMMAND_FALLBACK, or run `daimon status` "
              "for the recorded failure cause.")
    if data.get("receipts"):
        print(data["receipts"])  # #204: one line, only when receipts are on
    fh_line = _forget_hits_line(data)
    if fh_line:
        print(fh_line)  # #404: one line, only when a re-assertion was suppressed
    re_line = _ruling_echo_line(data)
    if re_line:
        print(re_line)  # #693: one line, only when an echo was dropped
    rq_line = _requests_line(data)
    if rq_line:
        print(rq_line)  # #694 PR 3: one line, only when non-zero
    for note in _request_notes(data):
        print(note)  # #1132 PR 10a: a sender left out, said
    for line in _peers_lines(data):
        print(line)  # D1: counts of what other people sent, and the note
    ho_line = _handoff_line(data)
    if ho_line:
        print(ho_line)  # #662: one line, only when a baton is waiting
    ck_line = _checks_status_line(data)
    if ck_line:
        print(ck_line)  # #943: one line, only when a check exists
    for line in _ledger_lines(data):
        print(line)  # #1132: compact when fine, one line per finding
    if _store_line(data):
        print(_store_line(data))  # #1560: can the store be written
    for line in _machine_lines(data):
        print(line)  # #1414
    proj, glob, last = data["proj"], data["glob"], data["last"]
    print(f"project: {data['project']}")
    if proj["exists"]:
        print(f"project checkpoint: session {proj['session_id']}, written {proj['age']} ago")
        print(f"  {proj['path']}")
    else:
        print("project checkpoint: none")
    if glob["exists"]:
        if glob.get("same_session_as_project"):
            print("global checkpoint: same as project "
                  "(this project produced the most recent checkpoint anywhere)")
        else:
            print(f"global checkpoint (fallback): session {glob['session_id']}, "
                  f"written {glob['age']} ago")
        print(f"  {glob['path']}")
    else:
        print("global checkpoint (fallback): none")
    if last is None:
        print("last serialize: no serialize history")
        _print_crash_plain(data.get("crash"))
        _print_recall_error_plain(data.get("recall_error"))
        idx = _recall_index_line(data.get("recall_index"))
        if idx:
            print(idx)
        _print_skips_plain(data.get("skipped_recent"))
        return
    if last["result"]:
        print(f"last serialize result: {last['result']['outcome']} — {last['result']['line']}")
    else:
        print("last serialize result: none logged yet")
    if last["spawn"]:
        s = last["spawn"]
        ago = f", {s['age']} ago" if "age" in s else ""
        print(f"last serialize spawn: session {s['session_id']}{ago}")
    else:
        print("last serialize spawn: none logged yet")
    _print_crash_plain(data.get("crash"))
    _print_recall_error_plain(data.get("recall_error"))
    idx = _recall_index_line(data.get("recall_index"))
    if idx:
        print(idx)
    _print_skips_plain(data.get("skipped_recent"))
    for line in _ledger_window_lines(data):
        print(line)

    outstanding = data.get("outstanding") or []
    if outstanding:
        n = len(outstanding)
        print("")
        print(f"⚠ {n} session{'s' if n != 1 else ''} failed to serialize (no checkpoint):")
        for line in _outstanding_lines(outstanding):
            print(line)


def _rich_status(data: dict) -> None:
    from rich.console import Console
    from rich.table import Table

    console = Console()
    alarm = data.get("capture_alarm")
    if alarm:
        lines = _capture_alarm_lines(alarm)
        console.print(f"[bold red]{lines[0]}[/bold red]")
        for line in lines[1:]:
            console.print(f"[red]{line}[/red]")
    ident = data.get("identity")
    if ident:
        console.print(f"identity: {ident['cwd']}  →  git-root {ident['git_root']}  →  bucket {ident['slug']}")
        for line in _migrated_lines(ident):
            console.print(line)
    health = data.get("health")
    if health:
        style = "green" if health["ok"] else "red"
        console.print(f"[{style}]{health['verdict']}[/{style}]")
        for w in health["warnings"][1:]:
            console.print(f"  ⚠ {w}")
    if data.get("hook_drift"):
        console.print("[red]⚠ installed hooks out of date — "
                      "run daimon hooks status[/red]")
    if data.get("skill_drift"):
        console.print("[red]⚠ installed skill out of date — "
                      "run daimon skill status[/red]")
    if data.get("plugin_drift"):
        console.print(f"[red]{_plugin_drift_line(data['plugin_drift'])}[/red]")
    if data.get("rescue_gap"):
        console.print("[yellow]⚠ primary is a remote gateway and no fallback "
                      "backend resolves — gateway failures won't be rescued "
                      "(install claude or set DAIMON_LLM_COMMAND)[/yellow]")
    if _rescue_none_warns(data):
        console.print("[yellow]⚠ the `command` backend has no rescue path — "
                      "a failing command is not retried or substituted. Set "
                      "DAIMON_LLM_COMMAND_FALLBACK, or run `daimon status` "
                      "for the recorded failure cause.[/yellow]")
    if data.get("receipts"):
        console.print(data["receipts"])  # #204: one line, only when receipts are on
    fh_line = _forget_hits_line(data)
    if fh_line:
        console.print(fh_line)  # #404: one line, only when a re-assertion was suppressed
    re_line = _ruling_echo_line(data)
    if re_line:
        console.print(re_line)  # #693: one line, only when an echo was dropped
    rq_line = _requests_line(data)
    if rq_line:
        console.print(rq_line)  # #694 PR 3: one line, only when non-zero
    for note in _request_notes(data):
        console.print(note)  # #1132 PR 10a: a sender left out, said
    for line in _peers_lines(data):
        console.print(line)  # D1: counts of what other people sent, and the note
    ho_line = _handoff_line(data)
    if ho_line:
        console.print(ho_line)  # #662: one line, only when a baton is waiting
    ck_line = _checks_status_line(data)
    if ck_line:
        console.print(ck_line)  # #943: one line, only when a check exists
    for line in _ledger_lines(data):
        console.print(line, markup=False)  # #1132: same lines as plain
    if _store_line(data):
        console.print(_store_line(data), markup=False)  # #1560
    for line in _machine_lines(data):
        console.print(line, markup=False)  # #1414
    proj, glob, last = data["proj"], data["glob"], data["last"]
    table = Table(title=f"daimon status — {data['project']}", title_justify="left",
                  show_header=True, header_style="bold")
    table.add_column("pointer")
    table.add_column("session")
    table.add_column("age")
    table.add_row("project",
                  proj["session_id"] if proj["exists"] else "[dim]none[/dim]",
                  f"{proj['age']} ago" if proj["exists"] else "—")
    if glob["exists"] and glob.get("same_session_as_project"):
        table.add_row("global", "[green]same as project[/green]", "—")
    elif glob["exists"]:
        table.add_row("global (fallback)", glob["session_id"], f"{glob['age']} ago")
    else:
        table.add_row("global (fallback)", "[dim]none[/dim]", "—")
    console.print(table)
    # Mirror _plain_status fact-for-fact (#29): same command, same statements,
    # regardless of whether `rich` is installed. In particular a spawn with no
    # result yet (in-progress or hung serialize) must be visible here too.
    if last is None:
        console.print("[dim]no serialize history[/dim]")
    else:
        if last["result"]:
            style = "green" if last["result"]["outcome"] == "success" else "red"
            console.print(f"last serialize result: [{style}]{last['result']['outcome']}[/{style}] — "
                          f"{last['result']['line']}")
        else:
            console.print("last serialize result: none logged yet")
        if last["spawn"]:
            s = last["spawn"]
            ago = f", {s['age']} ago" if "age" in s else ""
            console.print(f"last serialize spawn: session {s['session_id']}{ago}")
        else:
            console.print("last serialize spawn: none logged yet")
    crash = data.get("crash")
    if crash:
        console.print(f"[red]last serialize crash:[/red] {crash['age']} ago — "
                      f"{crash['last_line']}")
        console.print(f"  [dim]full traceback: {crash['path']}[/dim]")
    recall_err = data.get("recall_error")
    if recall_err:
        console.print(f"[red]last recall error:[/red] {recall_err['age']} ago — "
                      f"{recall_err['last_line']}")
    idx = _recall_index_line(data.get("recall_index"))
    if idx:
        console.print(f"[dim]{idx}[/dim]")
    if data.get("skipped_recent"):
        console.print(f"[dim]recent sessions skipped (too short to serialize): "
                      f"{data['skipped_recent']}[/dim]")
    for line in _ledger_window_lines(data):
        console.print(f"[dim]{line}[/dim]")

    outstanding = data.get("outstanding") or []
    if outstanding:
        from rich.panel import Panel
        from rich.text import Text
        n = len(outstanding)
        body = Text("\n".join(_outstanding_lines(outstanding)))
        console.print(Panel(
            body,
            title=f"⚠ {n} session{'s' if n != 1 else ''} failed to serialize (no checkpoint)",
            border_style="red", title_align="left",
        ))
