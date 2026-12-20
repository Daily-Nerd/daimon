"""Renderers for `daimon stats` (#68), plain and rich.

`render.render_stats` is the dispatcher: it asks the one `supports_rich`
gate in `render` and calls `_plain_stats` or `_rich_stats` here. This module
never imports `render`, so the gate stays patchable in one place. `rich` is
imported lazily inside the rich branch, as in `render`.
"""

# A withheld retention ratio travels with its reason (#54, #477): a caveat
# documented elsewhere does not survive a pasted stats table.
_RATIO_WITHHELD = {
    "mixed": ("n/a (mixed hosts — a plain `brief` here is either a "
              "skill-delivered briefing or a re-read, and usage.log cannot "
              "tell them apart)"),
}


def _ratio_na(mode: str) -> str:
    return _RATIO_WITHHELD.get(mode, "n/a")


def _speaker_lines_line(c: dict) -> str | None:
    """#925: one line, only when a host-declared speaker line ever attributed
    a user row on this install. Silent otherwise: installs that never set the
    delimiter should not learn the feature exists from their stats."""
    n = c.get("speaker_lines") or 0
    if not n:
        return None
    return (f"speaker lines (lifetime): {n} user rows attributed by a "
            "host-declared line")


def _pp(value: float) -> str:
    """A margin in percentage points, without a trailing `.0` on the whole
    numbers that dominate these lines."""
    return f"{value:.1f}".rstrip("0").rstrip(".")


def _pp_distance(value: float) -> str:
    """The same, for the distance a gate that FIRED is past its threshold —
    but never rendered as `0`. 2499 rescues of 5000 attempts is 49.98%, which
    trips the 50% floor and still rounds to 0.0pp at one decimal, and `short
    by 0pp` reads as a gate that did not fire at all. Take another decimal
    until the number says something, rather than printing a floor value the
    measurement does not support."""
    for places in (1, 2, 3):
        out = f"{value:.{places}f}".rstrip("0").rstrip(".")
        if out.lstrip("-") != "0":
            return out
    return out


def _capture_window_lines(c: dict) -> list[str]:
    """#364: the rolling-window capture-rate line(s), shared verbatim by the
    plain and rich stats renderers."""
    return [text for text, _ in _capture_window_entries(c)]


def _capture_window_entries(c: dict) -> list[tuple[str, bool]]:
    """The window lines paired with whether each one is a gate that FIRED, so
    the rich renderer can colour a warning without colouring a margin.

    #944: an evaluated gate always says something. Silent, it names the
    measured value against its threshold and the headroom between them; fired,
    it keeps the warning wording every existing reader knows and gains the
    distance it is over by. A gate with nothing to judge stays absent — see
    ledger.capture_gates for why zero is not an honest stand-in for unmeasured.
    """
    from ..ledger import (_CAPTURE_ERROR_GATE_PCT, _RESCUE_GATE_PCT,
                         capture_gates)
    w = c.get("window")
    if not w:
        return []
    rate = w["error_rate_pct"]
    # #742: starved appears only when nonzero — a healthy window keeps the
    # line shape every existing reader knows.
    starved = w.get("starved", 0)
    starved_part = f"starved {starved}  " if starved else ""
    out: list[tuple[str, bool]] = [
        (f"last {w['days']}d: serialized {w['success']}  "
         f"errors {w['errors']}  rescued {w['fallback_serializes']}  "
         f"{starved_part}"
         f"error rate: {'n/a' if rate is None else f'{rate}%'}", False)]
    rescued = w.get("fallback_serializes", 0)
    attempts = w.get("fallback_attempts", 0)
    for g in capture_gates(w):
        # abs, not negation: the label already carries the direction, and a
        # margin that rounds to zero on a gate that fired would print "-0pp".
        past = _pp_distance(abs(g["margin"]))
        if g["name"] == "capture_error_rate" and g["fired"]:
            # A CEILING: the rate went over it.
            out.append((f"⚠ capture error rate {rate}% (last {w['days']}d) "
                        f"exceeds the {_CAPTURE_ERROR_GATE_PCT}% gate, over "
                        f"by {past}pp — see `daimon status` for failing "
                        "serializes", True))
        elif g["name"] == "capture_error_rate":
            # NOTE: "capture errors", not "capture error rate" — the firing
            # line's marker must not appear on a line reporting silence, or
            # every "must stay silent" control in test_gate_controls.py passes
            # against a gate wired on.
            out.append((f"capture errors {rate}% against the "
                        f"{_CAPTURE_ERROR_GATE_PCT}% gate, margin "
                        f"{_pp(g['margin'])}pp", False))
        elif g["fired"]:
            # A FLOOR, so the rate fell SHORT of it. "over by" here would read
            # as an excess of the thing being measured, which is backwards.
            out.append((f"⚠ rescue succeeded {rescued} of {attempts} attempts "
                        f"(last {w['days']}d) — below the {_RESCUE_GATE_PCT}% "
                        f"gate recorded on #742, short by {past}pp", True))
        else:
            out.append((f"rescue {rescued} of {attempts} attempts against the "
                        f"{_RESCUE_GATE_PCT}% floor, margin "
                        f"{_pp(g['margin'])}pp", False))
    return out


# #475 part 2: `fallback: attempted 0, succeeded 0` reads identically whether
# a rescue existed and was never needed OR no rescue path can exist for this
# backend at all — the counter isn't wrong, it's unreadable. This suffix adds
# the missing fact (current-configuration posture) next to the historical
# counts, never merged into them.
_RESCUE_SUFFIXES = {
    "covered": "rescue available, not needed",
    "disabled": "fallback disabled by config",
    "gap": "no fallback resolves — gateway failures won't be rescued",
    # #475 split DAIMON_LLM_COMMAND's overload, so a command backend now HAS
    # a fallback direction — this posture means none is configured, which is
    # a fixable state and must name its fix rather than assert an absence.
    "none": "no rescue path — set DAIMON_LLM_COMMAND_FALLBACK",
}


def _rescue_suffix(posture, fallback_attempts: int) -> str | None:
    """The `(...)` parenthetical for the stats fallback line, or None for a
    posture with nothing to add (e.g. "no-backend", where there is no LLM
    configured at all).

    History-versus-config disagreement wins over the plain "none" text: an
    install that ran on litellm and later pinned `command` shows historical
    attempts under a current no-rescue posture. Same shape as #477 — do not
    infer which config produced the counts, state both facts and let them
    disagree visibly."""
    if posture == "none" and fallback_attempts > 0:
        return ("counts are historical; the current `command` backend has "
                "no rescue configured")
    return _RESCUE_SUFFIXES.get(posture)


def _generation_lines(s: dict) -> list[str]:
    """#514: corpus generation composition, shared by the plain and rich
    stats renderers. Shown only when MORE than one generation coexists —
    a uniform corpus is the healthy default and needs no line; "unknown"
    buckets (pre-stamp checkpoints) count as their own generation, because
    unknown-vs-current is exactly the mix worth surfacing."""
    lines = []
    for label, key in (("format versions", "format_versions"),
                       ("extraction versions", "extraction_versions")):
        counts = s.get(key) or {}
        if len(counts) > 1:
            lines.append(f"{label}: " + ", ".join(
                f"{v}: {n}" for v, n in sorted(counts.items())))
    return lines


def _tokens_line(s: dict) -> tuple[str, str] | None:
    """#1235: (label, value) for the tokens line, shared by the plain and
    rich stats renderers; None when the store block carries no cost summary
    (a caller-built dict). The dollar figure is appended only when the stats
    fold could price the window: at least one capture reported a cost and
    every reporting capture did (stats hands None otherwise), since a
    partial sum, or a zero nobody reported, would read as the total."""
    c = s.get("cost")
    if not c:
        return None
    label = f"tokens (last {c['window_days']}d)"
    if not c["captures"] and not c["no_model"]:
        return label, "no captures in window"
    value = (f"{c['total_tokens']} across {c['reported']} of {c['captures']} "
             f"captures (prompt {c['prompt_tokens']}, completion "
             f"{c['completion_tokens']}); reported nothing: {c['unreported']}, "
             f"pre-stamp: {c['unstamped']}, no model ran: {c['no_model']}")
    if c["cost_usd"] is not None:
        value += f"; cost ${c['cost_usd']:.2f}"
    return label, value


def _receipts_line(r: dict) -> str:
    """#919: the one receipt-probe status line, shared by the plain and rich
    renderers, in the three wording states the issue's diagnosis needed told
    apart — disabled, enabled-but-nothing-fired, and enabled-with-counts.
    Plain wording only, no court vocabulary."""
    if not r.get("enabled"):
        return "receipt probes: off (DAIMON_RECEIPTS unset)"
    if not r.get("attempted"):
        return "receipt probes: on, none attempted yet"
    return (f"receipt probes (lifetime): {r['attempted']} attempted "
            f"of {r['eligible']} eligible, {r['confirmed']} confirmed, "
            f"{r['contradicted']} contradicted, {r['skipped']} skipped, "
            f"{r['cured']} cured")


def _checks_line(c: dict) -> str:
    """#943 slice 5: the one armed-check status line, shared by the plain and
    rich renderers, in the three states constraint 2 needed told apart —
    nothing armed, armed but never fired, and armed with counts over the
    window the capped log still holds.

    Aggregated across hosts because the CLI has no notion of which host it is
    on; `daimon ruling checks` is where the per-host split lives. `denied` is
    its own number: a row proves a check RAN, and only a deny closes the gap
    between running and being honored. Plain wording only, no court
    vocabulary.

    The counts were called lifetime until #955 capped the log. They are the
    retained window's now, and the line names it: a number a reader takes for
    a machine's whole history is worse than one that says what it covers."""
    if not c.get("armed"):
        # What is armed is a LEDGER fact and no log state can change it.
        return "checks: none armed"
    if c.get("log_state") == "unreadable":
        # Neither silent nor clean. `never fired` here is how an author
        # widens the pattern on a gate that has been firing all along.
        return f"checks: {c['armed']} armed, firing log unreadable"
    if not c.get("fired"):
        return f"checks: {c['armed']} armed, never fired"
    # #955: the log is capped, so these are counts over a RETAINED WINDOW and
    # the line says where the window starts. The date alone, not the stamp:
    # this is a one-line summary and the day is the resolution a reader of it
    # acts on. A fold that saw no stamped row has no window to name and says
    # nothing rather than trailing an empty `since`.
    since = str(c.get("window_since") or "")[:10]
    window = f" (since {since})" if since else ""
    return (f"checks{window}: {c['fired']} fired, {c['clean']} clean, "
            f"{c['violation']} violation, {c['unresolved']} unresolved, "
            f"{c['denied']} denied")


def _stitching_line(s: dict) -> str:
    """#974 step 1: the one quote-stitching line, shared by the plain and rich
    renderers, in the three states the measurement has to tell apart.

    Nothing verified yet is not zero percent. A corpus whose receipts all
    predate D-019 is not zero percent either — absent stitching means
    unknown, and a confident `0.0%` over unknowns is the exact reading rule
    17's doctrine must never be given. Only the third state prints a rate,
    and it names the unmeasured remainder beside it rather than folding the
    two populations into one number (#477)."""
    if not s.get("verified"):
        return "quote stitching: no verified quotes yet"
    if not s.get("measured"):
        return (f"quote stitching: none of {s['verified']} verified quotes "
                "carry a stitching verdict (pre-D-019 or transcript-less)")
    line = (f"quote stitching: {s['stitched']} of {s['measured']} measured "
            f"verified quotes stitched ({s['rate_pct']}%) — cross-message "
            f"{s['cross_message']}, cross-role {s['cross_role']}")
    if s.get("unmeasured"):
        line += f"; {s['unmeasured']} unmeasured"
    return line


def _roles_line(r: dict) -> str:
    """#1237: the one quote-roles line, shared by the plain and rich stats
    renderers, in the same three states as the stitching line. Nothing
    verified yet is not a mix. A corpus whose receipts carry no role list
    (written before the field, or stamped with no per-message transcript)
    has no mix to report either, and says how many of each shape it holds
    instead of printing zeros. Only the third
    state prints counts and shares, over the receipts that carry a role
    list, with the two unanswerable populations named beside them (#477).
    "role" throughout, never "speaker": the field is the message channel."""
    if not r.get("verified"):
        return "quote roles: no verified quotes yet"
    if not r.get("measured"):
        return (f"quote roles: none of {r['verified']} fresh verified quotes "
                f"carry a role list ({r['unbound']} unbound, "
                f"{r['pre_field']} pre-field)")
    pct = r["shares_pct"]
    parts = [f"user only {r['user_only']} ({pct['user_only']}%)",
             f"assistant only {r['assistant_only']} ({pct['assistant_only']}%)",
             f"tool involved {r['tool']} ({pct['tool']}%)",
             f"mixed {r['mixed']} ({pct['mixed']}%)"]
    if r.get("other"):
        parts.append(f"other role {r['other']} ({pct['other']}%)")
    line = (f"quote roles: {r['measured']} fresh verified quotes by message "
            f"role: " + ", ".join(parts))
    rest = [f"{r[key]} {label}" for key, label in (("unbound", "unbound"),
                                                   ("pre_field", "pre-field"))
            if r.get(key)]
    if rest:
        line += "; " + ", ".join(rest)
    return line


def _worldcheck_lines(w: dict) -> list[str]:
    """#1184: the worldcheck per-note section, shared by the plain and rich
    stats renderers. Units are in the words: NOTES are this project's unique
    carried claims, CHECKS are individual probes of this project, and both
    cover the window that opens at the first recorded outcome. A class with no
    recorded outcome says so rather than printing 0 of 0."""
    if not w.get("since"):
        return ["none recorded yet: outcomes are counted from the first "
                "world check that writes one"]
    lines = [f"since {w['since']} (notes and checks: this project)"]
    unscoped = []
    for cls, c in w["classes"].items():
        if c.get("unscoped_checks"):
            unscoped.append(f"{cls} {c['unscoped_checks']}")
        if c["notes_checked"] is None:
            lines.append(f"{cls}: none recorded")
            continue
        lines.append(
            f"{cls}: {c['notes_contradicted']} of {c['notes_checked']} notes "
            f"contradicted at least once; checks: "
            f"{c['checks_confirmed']} confirmed, "
            f"{c['checks_contradicted']} contradicted")
    if unscoped:
        lines.append("unscoped checks (logged without a project, counted "
                     "for none): " + ", ".join(unscoped))
    return lines


def _recall_follow_through_line(follow_through: dict) -> str:
    """#1058: the one follow-through summary line, shared by the plain and
    rich stats renderers — derived from `recall_telemetry._follow_through`'s
    per-session pairing with a few lines of arithmetic, not a new `stats()`
    aggregate: every session bucket already carries `pulls` and `by_via`, so
    counting sessions and summing vias is all that is needed here.

    `follow_through` maps injecting session id -> pairing bucket, seeded ONLY
    from sessions that received at least one recall-inject hint (`_summary`'s
    caller-facing contract) — so its length alone is "hinted sessions", no
    filtering needed. "pulled" counts sessions with `pulls > 0`, not pull
    EVENTS — the parenthetical after it is the event breakdown by `via`,
    summed across every session's own `by_via`. A `via` key is only ever
    present in a bucket when its count is >= 1 (`_follow_through` only
    increments, never seeds a zero), so summing never introduces a
    zero-valued `unknown` entry to filter back out.

    An install with no hinted sessions yet says so directly rather than
    printing "0 hinted sessions, 0 pulled ()", which reads as a measurement
    that ran and found nothing rather than a population that does not exist
    yet."""
    hinted = len(follow_through)
    if not hinted:
        return "follow-through: no hinted sessions yet"
    pulled = sum(1 for v in follow_through.values() if v.get("pulls"))
    by_via: dict[str, int] = {}
    for v in follow_through.values():
        for via, n in v.get("by_via", {}).items():
            by_via[via] = by_via.get(via, 0) + n
    # Same descending-by-count ordering `_plain_stats`'s usage table uses.
    via_str = ", ".join(f"{k} {v}" for k, v in
                        sorted(by_via.items(), key=lambda kv: (-kv[1], kv[0])))
    suffix = f" ({via_str})" if via_str else ""
    return f"follow-through: {hinted} hinted sessions, {pulled} pulled{suffix}"


def _plain_stats(data: dict) -> None:
    u, c, s = data["usage"], data["capture"], data["store"]
    print("usage (local, never transmitted):")
    if u:
        for cmd_name, n in sorted(u.items(), key=lambda kv: -kv[1]):
            print(f"  {cmd_name}: {n}")
    else:
        print("  none recorded yet")
    r = data.get("retention")
    if r:
        print(f"retention (last {r['window_days']}d):")
        print(f"  briefings delivered: hook {r['hook_briefs']}, "
              f"skill-invoked {r['skill_briefs']}  "
              f"(total {r['briefings_total']})")
        rr = r["rereads"]
        print(f"  deliberate re-reads: brief {rr['brief']}, "
              f"recall {rr['recall']}  (total {r['rereads_total']})")
        print(f"  status checks: {r['status_checks']}  (ops, not counted)")
        ratio = r["rereads_per_briefing"]
        shown = _ratio_na(r["delivery_mode"]) if ratio is None else ratio
        print(f"  re-reads per briefing: {shown}")
        if r["ambiguous_briefs"]:
            print(f"  unclassified `brief` invocations: {r['ambiguous_briefs']}")
        if r["untagged_briefs"]:
            print(f"  untagged brief lines (pre --auto): {r['untagged_briefs']}")
        if r["stale_hook_warning"]:
            print("  ⚠ sessions captured but no hook briefings logged — the "
                  "SessionStart hook may predate --auto; re-run `daimon hooks "
                  "install` (or update the plugin)")
    print("capture:")
    fallback_attempts = c.get("fallback_attempts", 0)
    suffix = _rescue_suffix(data.get("rescue_posture"), fallback_attempts)
    print(f"  serialized: {c['success']}  skipped: {c['skipped']}  "
          f"errors: {c['errors']}  fallback: "
          f"attempted {fallback_attempts}, "
          f"succeeded {c['fallback_serializes']}"
          + (f"  ({suffix})" if suffix else ""))
    for line in _capture_window_lines(c):
        print(f"  {line}")
    if c["hosts"]:
        print("  spawns by host: " + ", ".join(
            f"{h}: {n}" for h, n in sorted(c["hosts"].items())))
    if c["success"]:
        print(f"  serialize seconds: max {c['max_serialize_seconds']}, "
              f"avg {c['total_serialize_seconds'] // c['success']}")
    recall_data = data.get("recall")
    if recall_data:
        window = recall_data["window"]
        score = window["match_score"]
        # #1073: `.get` — a log written before rank_score existed reads back
        # with no key at all, same posture the reader already gives every
        # older field.
        rank = window.get("rank_score", {"min": None, "median": None, "max": None})
        since = str(data.get("recall_log_since") or "")[:10]
        print(f"recall delivery (last {recall_data['window_days']}d"
              + (f", log since {since}" if since else "") + "):")
        print(f"  items: {window['deliveries']}  scored: {window['scored']}  "
              f"match score min {score['min']}  median {score['median']}  "
              f"max {score['max']}")
        print(f"  rank score min {rank['min']}  median {rank['median']}  "
              f"max {rank['max']}")
        print("  surfaces (rows): " + (", ".join(
            f"{k} {v}" for k, v in window["by_surface"].items())
            or "none"))
        print("  calls: " + (", ".join(
            f"{k} {v}" for k, v in window["by_surface_calls"].items())
            or "none"))
        print(f"  {_recall_follow_through_line(window['follow_through'])}")
    speaker_line = _speaker_lines_line(c)
    if speaker_line:
        print(f"  {speaker_line}")
    print("store:")
    print(f"  checkpoints: {s['checkpoints']}  project buckets: {s['project_buckets']}")
    for line in _generation_lines(s):
        print(f"  {line}")
    if s["items_by_kind"]:
        print("  items by kind: " + ", ".join(
            f"{k}: {n}" for k, n in sorted(s["items_by_kind"].items())))
    print(f"  trust: verbatim {s['items_verbatim']}, inferred {s['items_inferred']}, "
          f"untagged {s['items_untagged']}  (carried: {s['items_carried']})")
    tokens = _tokens_line(s)
    if tokens:
        print(f"  {tokens[0]}: {tokens[1]}")
    e = data.get("events")
    if e:
        print("events (this project):")
        print(f"  log lines: {e['lines']}  resolved refs: {e['resolved_refs']}  "
              f"fold: {e['fold_ms']}ms")
    v = data.get("verification")
    if v and v.get("total"):
        # #376: what the checkers REJECTED here. Shown only when non-zero —
        # zero is a real answer but an all-zero block is noise in the default
        # view, and `--json` always carries it.
        print("verification (this project):")
        print(f"  rejections: {v['total']}  " + ", ".join(
            f"{k} {n}" for k, n in sorted(v["by_check"].items())))
    rcpt = data.get("receipts")
    if rcpt:
        # #919: always shown, like resolutions below — "off" and "on, none
        # attempted yet" are themselves the answer, not noise to gate on.
        print("receipts (this project):")
        print(f"  {_receipts_line(rcpt)}")
    chk = data.get("checks")
    if chk:
        # #943 slice 5: always shown, same reasoning as receipts — "none
        # armed" and "armed, never fired" are each an answer. Silence here is
        # the exact ambiguity the line exists to remove.
        print("checks (this project):")
        print(f"  {_checks_line(chk)}")
    stitch = data.get("stitching")
    if stitch:
        # #974: always shown, same rule again — "no verified quotes yet" and
        # "no receipt carries a verdict" are each an answer, and a rule with
        # no visible measurement is how #829's record sat unread.
        print("stitching (this project):")
        print(f"  {_stitching_line(stitch)}")
    roles = data.get("roles")
    if roles:
        # #1237: always shown, same rule again: "no verified quotes yet" and
        # "no receipt carries a role list" are each an answer.
        print("quote roles (this project):")
        print(f"  {_roles_line(roles)}")
    wc = data.get("worldcheck")
    if wc:
        # #1184: always shown, same rule again: "none recorded" is an answer.
        print("worldcheck (this project):")
        for line in _worldcheck_lines(wc):
            print(f"  {line}")
    res = data.get("resolutions")
    if res:
        # #480 slice 5: the credit block — who is closing loops. Always shown
        # (like events, unlike verification's non-zero gate): zero here is
        # the design's own pre-registered failure signal, not noise.
        print("resolutions (this project, lifetime):")
        print(f"  human: {res['human']}  agent-verified: {res['agent_verified']}  "
              f"agent-pending: {res['agent_pending']}")
        # #562: the counters above are a lifetime fold. Human credit recorded
        # before agent credit could exist is not evidence that humans out-close
        # agents — the comparison had no other side. Say so, and only while it
        # is true; the line disappears on its own once both populations overlap.
        pre = res.get("human_before_agent") or 0
        if pre:
            since = res.get("agent_since")
            when = f", first seen {since[:10]}" if since else ""
            print(f"  note: {pre} of those predate any agent-recorded "
                  f"resolution{when} — not a human-vs-agent ratio")
        # #477 lesson: refused comes from usage.log, a DIFFERENT (per-machine)
        # population than the three counters above (per-project) — labeled
        # apart, on its own line, never summed with them.
        print(f"  refused (this machine): {res['refused']}")


def _rich_stats(data: dict) -> None:
    from rich.console import Console
    from rich.table import Table

    console = Console()
    u, c, s = data["usage"], data["capture"], data["store"]

    usage_table = Table(title="usage (local, never transmitted)", title_justify="left",
                        show_header=True, header_style="bold")
    usage_table.add_column("command")
    usage_table.add_column("count", justify="right")
    if u:
        for cmd_name, n in sorted(u.items(), key=lambda kv: -kv[1]):
            usage_table.add_row(cmd_name, str(n))
    else:
        usage_table.add_row("[dim]none recorded yet[/dim]", "")
    console.print(usage_table)

    r = data.get("retention")
    if r:
        ret_table = Table(title=f"retention (last {r['window_days']}d)",
                          title_justify="left", show_header=True,
                          header_style="bold")
        ret_table.add_column("metric")
        ret_table.add_column("value", justify="right")
        ret_table.add_row("briefings delivered",
                          f"hook {r['hook_briefs']}, "
                          f"skill-invoked {r['skill_briefs']} "
                          f"(total {r['briefings_total']})")
        rr = r["rereads"]
        ret_table.add_row("deliberate re-reads",
                          f"brief {rr['brief']}, "
                          f"recall {rr['recall']} (total {r['rereads_total']})")
        ret_table.add_row("status checks (ops, not counted)",
                          str(r["status_checks"]))
        ratio = r["rereads_per_briefing"]
        ret_table.add_row("re-reads per briefing",
                          _ratio_na(r["delivery_mode"]) if ratio is None
                          else str(ratio))
        if r["ambiguous_briefs"]:
            ret_table.add_row("unclassified `brief` invocations",
                              str(r["ambiguous_briefs"]))
        if r["untagged_briefs"]:
            ret_table.add_row("untagged brief lines (pre --auto)",
                              str(r["untagged_briefs"]))
        console.print(ret_table)
        if r["stale_hook_warning"]:
            console.print("[yellow]⚠ sessions captured but no hook briefings "
                          "logged — re-run `daimon hooks install` (or update "
                          "the plugin)[/yellow]")

    capture_table = Table(title="capture", title_justify="left",
                          show_header=True, header_style="bold")
    capture_table.add_column("metric")
    capture_table.add_column("value")
    capture_table.add_row("serialized", str(c["success"]))
    capture_table.add_row("skipped", str(c["skipped"]))
    capture_table.add_row("errors", str(c["errors"]))
    fallback_attempts = c.get("fallback_attempts", 0)
    suffix = _rescue_suffix(data.get("rescue_posture"), fallback_attempts)
    capture_table.add_row("fallback", f"attempted {fallback_attempts}, "
                                      f"succeeded {c['fallback_serializes']}"
                                      + (f"  ({suffix})" if suffix else ""))
    window_entries = _capture_window_entries(c)
    if window_entries:
        # first line is `last Nd: <values>` — split it into the two columns
        label, _, values = window_entries[0][0].partition(": ")
        capture_table.add_row(label, values)
    if c["hosts"]:
        capture_table.add_row("spawns by host", ", ".join(
            f"{h}: {n}" for h, n in sorted(c["hosts"].items())))
    if c["success"]:
        capture_table.add_row(
            "serialize seconds",
            f"max {c['max_serialize_seconds']}, "
            f"avg {c['total_serialize_seconds'] // c['success']}",
        )
    speaker_line = _speaker_lines_line(c)
    if speaker_line:
        label, _, values = speaker_line.partition(": ")
        capture_table.add_row(label, values)
    console.print(capture_table)
    recall_data = data.get("recall")
    if recall_data:
        window = recall_data["window"]
        score = window["match_score"]
        # #1073: `.get` — a log written before rank_score existed reads back
        # with no key at all, same posture the reader already gives every
        # older field.
        rank = window.get("rank_score", {"min": None, "median": None, "max": None})
        recall_table = Table(
            title=f"recall delivery (last {recall_data['window_days']}d)",
            title_justify="left", show_header=True, header_style="bold")
        recall_table.add_column("metric")
        recall_table.add_column("value")
        recall_table.add_row("items delivered", str(window["deliveries"]))
        recall_table.add_row("items scored", str(window["scored"]))
        recall_table.add_row(
            "match score",
            f"min {score['min']}  median {score['median']}  max {score['max']}",
        )
        recall_table.add_row(
            "rank score",
            f"min {rank['min']}  median {rank['median']}  max {rank['max']}",
        )
        recall_table.add_row(
            "surfaces (rows)",
            ", ".join(f"{k} {v}" for k, v in window["by_surface"].items())
            or "none",
        )
        recall_table.add_row(
            "calls",
            ", ".join(f"{k} {v}" for k, v in
                      window["by_surface_calls"].items())
            or "none",
        )
        ft_line = _recall_follow_through_line(window["follow_through"])
        label, _, value = ft_line.partition(": ")
        recall_table.add_row(label, value)
        console.print(recall_table)
    # The #364/#742 gate warnings when tripped, and #944's margin line when
    # not. Only a warning is coloured: a margin printed in yellow reads as a
    # problem, which is the opposite of what it says.
    for text, fired in window_entries[1:]:
        console.print(f"[yellow]{text}[/yellow]" if fired else text)

    store_table = Table(title="store", title_justify="left",
                        show_header=True, header_style="bold")
    store_table.add_column("metric")
    store_table.add_column("value")
    store_table.add_row("checkpoints", str(s["checkpoints"]))
    store_table.add_row("project buckets", str(s["project_buckets"]))
    for line in _generation_lines(s):
        label, _, rest = line.partition(": ")
        store_table.add_row(label, rest)
    if s["items_by_kind"]:
        store_table.add_row("items by kind", ", ".join(
            f"{k}: {n}" for k, n in sorted(s["items_by_kind"].items())))
    store_table.add_row(
        "trust",
        f"verbatim {s['items_verbatim']}, inferred {s['items_inferred']}, "
        f"untagged {s['items_untagged']}  (carried: {s['items_carried']})",
    )
    tokens = _tokens_line(s)
    if tokens:
        store_table.add_row(*tokens)
    console.print(store_table)

    e = data.get("events")
    if e:
        events_table = Table(title="events (this project)", title_justify="left",
                             show_header=True, header_style="bold")
        events_table.add_column("metric")
        events_table.add_column("value")
        events_table.add_row("log lines", str(e["lines"]))
        events_table.add_row("resolved refs", str(e["resolved_refs"]))
        events_table.add_row("fold", f"{e['fold_ms']}ms")
        console.print(events_table)

    v = data.get("verification")
    if v and v.get("total"):
        # #376: mirrors the plain renderer — non-zero only.
        ver_table = Table(title="verification (this project)",
                          title_justify="left", show_header=True,
                          header_style="bold")
        ver_table.add_column("check")
        ver_table.add_column("rejections")
        for check, n in sorted(v["by_check"].items()):
            ver_table.add_row(check, str(n))
        ver_table.add_row("total", str(v["total"]))
        console.print(ver_table)

    rcpt = data.get("receipts")
    if rcpt:
        # #919: mirrors the plain renderer — always shown (off / silent /
        # counts are each an answer, not noise to gate on).
        rcpt_table = Table(title="receipts (this project)", title_justify="left",
                           show_header=True, header_style="bold")
        rcpt_table.add_column("metric")
        rcpt_table.add_column("value")
        rcpt_table.add_row("status", _receipts_line(rcpt))
        console.print(rcpt_table)

    chk = data.get("checks")
    if chk:
        # #943 slice 5: mirrors the plain renderer, same always-shown rule.
        chk_table = Table(title="checks (this project)", title_justify="left",
                          show_header=True, header_style="bold")
        chk_table.add_column("metric")
        chk_table.add_column("value")
        chk_table.add_row("status", _checks_line(chk))
        console.print(chk_table)

    stitch = data.get("stitching")
    if stitch:
        # #974: mirrors the plain renderer, same always-shown rule.
        stitch_table = Table(title="stitching (this project)",
                             title_justify="left", show_header=True,
                             header_style="bold")
        stitch_table.add_column("metric")
        stitch_table.add_column("value")
        stitch_table.add_row("status", _stitching_line(stitch))
        console.print(stitch_table)

    roles = data.get("roles")
    if roles:
        # #1237: mirrors the plain renderer, same always-shown rule.
        roles_table = Table(title="quote roles (this project)",
                            title_justify="left", show_header=True,
                            header_style="bold")
        roles_table.add_column("metric")
        roles_table.add_column("value")
        roles_table.add_row("status", _roles_line(roles))
        console.print(roles_table)

    wc = data.get("worldcheck")
    if wc:
        # #1184: mirrors the plain renderer, same always-shown rule.
        wc_table = Table(title="worldcheck (this project)",
                         title_justify="left", show_header=True,
                         header_style="bold")
        wc_table.add_column("metric")
        wc_table.add_column("value")
        for line in _worldcheck_lines(wc):
            wc_table.add_row("status", line)
        console.print(wc_table)

    res = data.get("resolutions")
    if res:
        # #480 slice 5: mirrors the plain renderer — always shown, and the
        # refused row keeps its (this machine) label so the two populations
        # never read as one number (#477).
        res_table = Table(title="resolutions (this project, lifetime)",
                          title_justify="left", show_header=True,
                          header_style="bold")
        res_table.add_column("metric")
        res_table.add_column("value")
        res_table.add_row("human", str(res["human"]))
        res_table.add_row("agent-verified", str(res["agent_verified"]))
        res_table.add_row("agent-pending", str(res["agent_pending"]))
        res_table.add_row("refused (this machine)", str(res["refused"]))
        console.print(res_table)
        # #562: same caveat as the plain renderer, same disappearing condition.
        pre = res.get("human_before_agent") or 0
        if pre:
            since = res.get("agent_since")
            when = f", first seen {since[:10]}" if since else ""
            console.print(f"[yellow]note: {pre} of those predate any "
                          f"agent-recorded resolution{when} — not a "
                          f"human-vs-agent ratio[/yellow]")
