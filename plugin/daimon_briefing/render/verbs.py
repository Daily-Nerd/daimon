"""Renderers for the smaller command verbs: `skill`, `projects`, `recall`,
`hooks`, install summaries, `privacy audit`, `relations` and `skill status`.

The public `render_*` names are defined here and re-exported by `render`, so
callers keep reaching them as `render.X`. This module never imports `render`
at the top: the one `supports_rich` gate and the shared `_render_lines`
primitive stay defined in `render`, and the two thin forwarders below look them
up there at call time, so a patch on `render.supports_rich` still lands. `rich`
is imported lazily inside the rich branch, as in `render`.
"""


def supports_rich() -> bool:
    """The gate lives in `render`; ask it at call time, never a copy."""
    from . import supports_rich as gate

    return gate()


def _render_lines(lines, *, footer=None) -> None:
    """The shared line printer lives in `render`; call it there."""
    from . import _render_lines as shared

    shared(lines, footer=footer)


# ---- skill: `daimon skill list|install|uninstall` (#66) --------------------


def render_skill_list(rows) -> None:
    """`daimon skill list`: `rows` is [(host, scopes), ...], `scopes` a list of
    "global"/"project" strings — same shape a simple table needs."""
    if not supports_rich():
        for host, scopes in rows:
            print(f"{host}  ({', '.join(scopes)})")
        return
    from rich.console import Console
    from rich.table import Table

    console = Console()
    table = Table(show_header=True, header_style="bold")
    table.add_column("host")
    table.add_column("scopes")
    for host, scopes in rows:
        table.add_row(host, ", ".join(scopes))
    console.print(table)


def render_skill_lines(lines, *, footer=None) -> None:
    """Generic renderer for `skill install`/`uninstall` result lines: mostly
    plain confirmations, occasionally a "warning: ..." line (e.g. a host's
    char-cap truncation notice) that gets yellow styling on the rich path.
    `footer`, if given, is trailing line(s) printed after a blank line — the
    upgrade-reminder `skill install` prints after its result lines."""
    _render_lines(lines, footer=footer)


# ---- projects: `daimon projects` (#243) --------------------------------------


def render_projects(rows) -> None:
    """`daimon projects`: one row per checkpoint bucket. `rows` is
    [{mark, name, slug, age, branch, topic}], pre-formatted strings — sorting,
    truncation, and the current-project mark are the CLI's concern. `name` is
    the #672 write-time stamp; the slug column stays untouched because it is
    what users copy into --slug."""
    if not supports_rich():
        n = max((len(r["name"]) for r in rows), default=0)
        w = max((len(r["slug"]) for r in rows), default=0)
        a = max((len(r["age"]) for r in rows), default=0)
        b = max((len(r["branch"]) for r in rows), default=0)
        for r in rows:
            print(f"{r['mark']} {r['name']:<{n}}  {r['slug']:<{w}}  {r['age']:<{a}}  "
                  f"{r['branch']:<{b}}  {r['topic']}")
        return
    from rich.console import Console
    from rich.table import Table

    console = Console()
    table = Table(show_header=True, header_style="bold")
    table.add_column("")
    table.add_column("name")
    table.add_column("project")
    table.add_column("last")
    table.add_column("branch")
    table.add_column("topic")
    for r in rows:
        table.add_row(r["mark"], r["name"], r["slug"], r["age"], r["branch"], r["topic"])
    console.print(table)


# ---- recall: `daimon recall` (#68) ------------------------------------------


def render_recall_lines(lines) -> None:
    """`daimon recall` human-facing matches, or the single "no matches" line.
    `--json` and `recall-inject` (machine-consumed) never route through here —
    they stay plain unconditionally."""
    _render_lines(lines)


def render_history_lines(lines) -> None:
    """`daimon diff` / `daimon blame` (#975). Same primitive as recall for the
    same reason: every line carries literal `[item-id]` / `[trust]` brackets,
    which only `_render_lines`'s `markup=False` keeps from being eaten."""
    _render_lines(lines)


# ---- hooks: `daimon hooks list|install|status` (#68) ------------------------


def render_hooks_list(lines) -> None:
    _render_lines(lines)


def render_hooks_install(lines) -> None:
    """`hooks remove` result lines (install itself renders through
    render_install_summary since #1012)."""
    _render_lines(lines)


# State styles shared by the hooks and skill audits (#1012): green for
# CURRENT/REGISTERED/PLUGIN/healthy, dim for NOT INSTALLED, yellow for
# partial or attention states, red for STALE/MISSING/BROKEN/drifted.
# Anything a map does not name is drift by definition, so the fallback is
# always red - PLUGIN is a healthy plugin-channel state (skill_install) and
# must stay green, never the drift fallback.
_STATE_STYLE = {
    "CURRENT": "green",
    "REGISTERED": "green",
    "PLUGIN": "green",
    "NOT INSTALLED": "dim",
    "PARTIAL": "yellow",
}


def _rich_drift_summary(total: int, drifted: int, unit: str) -> None:
    """The compact summary line under a status table (#1012): the audited
    count plus the drift count, the drift number red when nonzero and green
    when clean. Hooks counts hosts; skills counts rows - each names its own
    table's unit."""
    from rich.console import Console
    from rich.text import Text

    line = Text(f"{total} {unit}, ")
    line.append(f"{drifted} drifted", style="red" if drifted else "green")
    Console().print(line)


def _checks_trailing_style(ln: str, first: bool) -> str | None:
    """#1012: the manifest block keeps the shared wording `check sync --check`
    prints (one source of truth, never rewritten here) and gains state colour
    on the rich path. Only the header line carries a state; detail and fix
    lines stay unstyled, same as the plain path."""
    if not first:
        return None
    if "drifted" in ln or "could not be read" in ln:
        return "red"
    if "no manifest" in ln:
        return "dim"
    return "green"


def _rich_hooks_status(report, trailing) -> None:
    """The #1012 rich presentation of the hooks audit: one row per host
    (host+dir, per-file verdicts, registration state), a drift summary, the
    fix lines below the table, then the #943 manifest block. Same facts as
    the plain lines; the layout mirrors render_skill_status so the two
    lifecycle audits read as one product."""
    from rich.console import Console
    from rich.table import Table
    from rich.text import Text

    console = Console()
    if not report:
        console.print(Text("no packaged hook hosts", style="dim"))
    else:
        table = Table(show_header=True, header_style="bold")
        for col in ("host", "files", "registration"):
            table.add_column(col)
        for h in report:
            host_cell = Text()
            host_cell.append(h["host"],
                             style="dim" if not h["installed"] else "bold")
            host_cell.append(f"\n{h['dir']}", style="dim")
            if not h["installed"]:
                files_cell = Text("NOT INSTALLED", style="dim")
                reg_cell = Text("n/a", style="dim")
            else:
                files_cell = Text()
                for i, f in enumerate(h["files"]):
                    if i:
                        files_cell.append("\n")
                    files_cell.append(
                        f"{f['status']:<8} {f['name']}",
                        style=_STATE_STYLE.get(f["status"], "red"))
                reg = h["registration"]
                reg_cell = (Text("manual", style="dim") if reg is None
                            else Text(reg,
                                      style=_STATE_STYLE.get(reg, "red")))
            if h["drift"]:
                host_cell.append("\n⚠ drifted", style="yellow")
            table.add_row(host_cell, files_cell, reg_cell)
        console.print(table)
        _rich_drift_summary(len(report),
                            sum(1 for h in report if h["drift"]), "hosts")
    repairs = sorted({h["host"] for h in report if h["drift"]})
    if repairs:
        print("")
        for host in repairs:
            print(f"fix: daimon hooks install {host}")
    for i, ln in enumerate(trailing):
        console.print(ln, style=_checks_trailing_style(ln, i == 0),
                      markup=False)


def render_hooks_status(report, trailing=()) -> None:
    """Per-host, per-file drift audit (#266; rich table #1012). NOT INSTALLED
    hosts get one line; installed hosts list each file's verdict, the
    registration state where the host uses one, and a single fix hint when
    anything drifted.

    `trailing` is the #943 manifest block: the file the installed scripts
    READ, audited against this project's ledger. It follows the per-host
    lines rather than joining them because it is not per host, and it is
    empty on a machine where the audit could not run.

    Rich renders a table plus summary and moves the fix hints below it;
    plain stays the pre-#1012 line format, byte for byte - pipes and hooks
    read that surface."""
    if supports_rich():
        _rich_hooks_status(report, trailing)
        return
    lines: list[str] = []
    for h in report:
        if not h["installed"]:
            lines.append(f"{h['host']}: NOT INSTALLED")
            continue
        lines.append(f"{h['host']}  ({h['dir']})")
        for f in h["files"]:
            lines.append(f"  {f['status']:<8} {f['name']}")
        if h["registration"] is not None:
            lines.append(f"  registration: {h['registration']}")
        if h["drift"]:
            lines.append(f"  → fix: daimon hooks install {h['host']}")
    if not lines:
        lines.append("no packaged hook hosts")
    lines.extend(trailing)
    _render_lines(lines)


# ---- install summaries: `hooks install` / `skill install` (#1012) ------------


_INSTALL_GROUP_HEADERS = (
    ("installed", "Installed"),
    ("registration", "Registration"),
    ("attention", "Attention"),
    ("next steps", "Next steps"),
)


def _install_group(ln: str) -> str:
    """#1012 bucket for one install-output line, keying off the stable
    prefixes and wordings the installers print (never rewriting them): the
    artifact confirmations, the self-registering hosts' registration
    verdicts, warnings, and everything a person must still do by hand."""
    if ln.startswith("installed "):
        return "installed"
    if ln.startswith(("warning:", "⚠")):
        return "attention"
    if ("registered" in ln or ln.startswith("updated ")
            or "already up to date" in ln):
        return "registration"
    return "next steps"


def render_install_summary(lines, *, footer=None, title=None) -> None:
    """Success summary for `hooks install` and `skill install` (#1012): the
    same pre-formatted lines the plain path always printed, grouped under
    Installed / Registration / Attention / Next steps in one panel on the
    rich path. Manual-registration snippets and the re-run-after-upgrade
    reminder stay in Next steps, unrewritten - an install report a person
    acts on must not drift from the words the installers own. Plain path is
    the bare print loop, byte-identical to the pre-#1012 output."""
    if not supports_rich():
        for ln in lines:
            print(ln)
        if footer:
            print("")
            for ln in footer:
                print(ln)
        return
    from rich.console import Console
    from rich.panel import Panel
    from rich.text import Text

    grouped: dict[str, list[str]] = {
        key: [] for key, _ in _INSTALL_GROUP_HEADERS}
    for ln in lines:
        if ln.strip():
            grouped[_install_group(ln)].append(ln)
    if footer:
        grouped["next steps"].extend(footer)
    entries: list[tuple[str, str | None]] = []
    for key, header in _INSTALL_GROUP_HEADERS:
        rows = grouped[key]
        if not rows:
            continue
        entries.append((header, "bold yellow" if key == "attention" else "bold"))
        entries.extend((f"  {ln}", "yellow" if key == "attention" else None)
                       for ln in rows)
    body = Text()
    for i, (chunk, style) in enumerate(entries):
        if i:
            body.append("\n")
        body.append(chunk, style=style)
    Console().print(Panel(body, title=title, border_style="green",
                          title_align="left"))


def render_privacy_audit(results: list[dict]) -> None:
    """Hashes only, never the text: this output gets re-serialized into
    checkpoints, so printing a forgotten value would re-capture it."""
    for r in results:
        slug = r.get("slug") or "(unknown project)"
        print(f"project {slug}: {r['surfaces_scanned']} surface(s) scanned")
        if r.get("zero_surfaces"):
            print("  WARNING: zero surfaces found — cannot distinguish an"
                  " empty project from a scoping failure (not 'clean')")
        for f in r["findings"]:
            print(f"  RESIDUE [{f['surface']}] hash {f['content_hash']}"
                  f" item {f.get('item_id') or '?'} in {f['path']}")
        for f in r["informational"]:
            print(f"  stale [{f['surface']}] hash {f['content_hash']}"
                  f" in {f['path']} (deleted at next index rebuild)")
        for p in r["unscannable"]:
            print(f"  UNSCANNABLE {p}")
        cache = r.get("cache") or {}
        if cache.get("entries") and cache.get("oldest_days") is not None:
            print(f"  chunk cache: {cache['entries']} entr(y/ies), oldest"
                  f" {cache['oldest_days']:.1f}d — value-level scan impossible"
                  " (substring vs hash); purge is wholesale on forget")
        elif cache.get("entries"):
            print(f"  chunk cache: {cache['entries']} entr(y/ies) — age unknown,"
                  " value-level scan impossible (substring vs hash); purge is"
                  " wholesale on forget")
        led = r.get("ledger") or {}
        if led.get("rows"):
            print(f"  refutation ledger: {led['records']} record(s) in"
                  f" {led['rows']} row(s), {led['bytes'] / 1024:.0f} KB —"
                  " append-only negative knowledge; forget reaches it by"
                  " value, nothing reaps it by age")
        amd = r.get("amendments") or {}
        if amd.get("rows"):
            # #691: the growth measurement the surface registry promises —
            # printed, not just computed, so growth is never silent. Same
            # containment caveat as the event-note line: forget matches a
            # WHOLE value, and a quote merely containing one is invisible
            # to the hash scan.
            print(f"  amendment ledger: {amd['records']} record(s) in"
                  f" {amd['rows']} row(s), {amd['bytes'] / 1024:.0f} KB —"
                  " forget reaches it by value (whole-value match) and by"
                  " target item; quotes merely CONTAINING a forgotten value"
                  " are beyond the hash scan")
        req = r.get("requests") or {}
        if req.get("rows"):
            # #694: same measured-not-silent promise as the two ledgers
            # above. The containment caveat is the same one, and it matters
            # more here: the prose was authored FOR another project, so a
            # value quoted inside an ask is exactly the shape a whole-value
            # hash scan cannot see.
            print(f"  request ledger: {req['records']} record(s) in"
                  f" {req['rows']} row(s), {req['bytes'] / 1024:.0f} KB —"
                  " forget reaches it by value (whole-value match); asks"
                  " merely CONTAINING a forgotten value are beyond the hash"
                  " scan")
        trs = r.get("trust") or {}
        if trs.get("rows"):
            # #1109 Slice 1: same measured-not-silent promise as the ledgers
            # above. Nothing reads this ledger yet; the audit still proves
            # forget reaches its own prose.
            print(f"  trust ledger: {trs['records']} record(s) in"
                  f" {trs['rows']} row(s), {trs['bytes'] / 1024:.0f} KB —"
                  " forget reaches it by value (whole-value match); nothing"
                  " reads this ledger yet")
        ws = r.get("windsurf") or {}
        if ws.get("entries"):
            age = (f", oldest {ws['oldest_days']:.1f}d"
                   if ws.get("oldest_days") is not None else ", age unknown")
            print(f"  windsurf transcripts: {ws['entries']} file(s){age} —"
                  " daimon-authored conversation text; value-level scan"
                  " impossible (substring vs hash); purge is wholesale on"
                  " forget")
        bl = r.get("backend_log") or {}
        if bl.get("present"):
            age = (f", last write {bl['age_days']:.1f}d ago"
                   if bl.get("age_days") is not None else ", age unknown")
            print(f"  backend stderr log: present{age} — backend echo can"
                  " carry transcript text (#616); value-level scan impossible"
                  " (substring vs hash); purge is wholesale on forget")
        if not (r["findings"] or r["informational"] or r["unscannable"]
                or r.get("zero_surfaces")):
            print("  clean — no tombstoned value found on any surface")
    print("note: a free-text event note merely CONTAINING a forgotten value"
          " is undetectable by hash; only verbatim notes are caught")


# -- relations (#678): adjudication surfaces share one presentation seam so
#    the CLI list and any later viewer lane cannot drift apart. Plain output
#    is the contract the tests pin; rich is the same content, styled.

_RELATION_STATE_STYLE = {
    "candidate": "yellow",
    "confirmed": "bold green",
    "rejected": "red",
    "retracted": "dim",
}


def _plain_relation(record, texts, *, detailed: bool = False) -> None:
    frm, to = record.get("from") or {}, record.get("to") or {}
    flag = " CONTRADICTION" if record.get("contradiction") else ""
    print(f"{record['relation_id']}  {record['state']:<9} "
          f"{record['type']}{flag}")
    for label, endpoint in (("from", frm), ("to", to)):
        item_id = str(endpoint.get("item_id") or "")
        text = texts.get(item_id, "[unresolved]")
        print(f"  {label}: {item_id} ({endpoint.get('session_id')}) {text}")
    if detailed:
        for proposal in record.get("proposals") or []:
            print(f"  proposed by {proposal.get('matcher_version')}: "
                  f"{', '.join(proposal.get('matched_by') or [])}")
        if record.get("confirmed_channel"):
            print(f"  confirmed via {record['confirmed_channel']}")


def _relation_endpoint_cell(endpoint, texts) -> str:
    item_id = str(endpoint.get("item_id") or "")
    return f"{item_id}\n{texts.get(item_id, '[unresolved]')}"


def _rich_relations_list(rows, texts) -> None:
    from rich.console import Console
    from rich.table import Table

    table = Table(header_style="bold", pad_edge=False)
    for column in ("relation", "state", "type", "from", "to"):
        table.add_column(column, overflow="fold")
    for record in rows:
        style = _RELATION_STATE_STYLE.get(record["state"], "white")
        type_cell = record["type"] + (
            " [bold red]CONTRADICTION[/]" if record.get("contradiction")
            else "")
        table.add_row(
            record["relation_id"],
            f"[{style}]{record['state']}[/]",
            type_cell,
            _relation_endpoint_cell(record.get("from") or {}, texts),
            _relation_endpoint_cell(record.get("to") or {}, texts),
        )
    Console().print(table)


def _rich_relation(record, texts) -> None:
    from rich.console import Console
    from rich.panel import Panel
    from rich.text import Text

    body = Text()
    style = _RELATION_STATE_STYLE.get(record["state"], "white")
    body.append(f"{record['state']} · {record['type']}\n", style=style)
    if record.get("contradiction"):
        body.append("CONTRADICTION: the confirmed inverse edge also exists\n",
                    style="bold red")
    for label, endpoint in (("from", record.get("from") or {}),
                            ("to", record.get("to") or {})):
        item_id = str(endpoint.get("item_id") or "")
        body.append(f"{label}: {item_id} ({endpoint.get('session_id')})\n",
                    style="bold")
        body.append(f"  {texts.get(item_id, '[unresolved]')}\n")
    for proposal in record.get("proposals") or []:
        body.append(f"proposed by {proposal.get('matcher_version')}: "
                    f"{', '.join(proposal.get('matched_by') or [])}\n",
                    style="dim")
    if record.get("confirmed_channel"):
        body.append(f"confirmed via {record['confirmed_channel']}\n",
                    style="green")
    Console().print(Panel(body, title=record["relation_id"],
                          border_style="white", title_align="left"))


def render_relations_list(rows, texts, withheld: int) -> None:
    if not rows:
        print("no relations for this project")
    elif supports_rich():
        _rich_relations_list(rows, texts)
    else:
        for record in rows:
            _plain_relation(record, texts)
    if withheld:
        print(f"{withheld} edge(s) withheld (erased endpoint)")


def render_relation(record, texts) -> None:
    if supports_rich():
        _rich_relation(record, texts)
    else:
        _plain_relation(record, texts, detailed=True)


def render_skill_status(report) -> None:
    """`daimon skill status` (#1006): one row per host, scope and skill.

    An audit names its own repair, or the reader is left with a verdict and
    nowhere to go. The fix line only appears when something actually drifted;
    a clean machine gets the table and the #1012 summary line alone.
    """
    # A leftover under a channel daimon does not write repairs by REMOVAL
    # (#1008): the installer declines to serve a plugin-served host, so
    # advising install hands the reader a command that will not run, and
    # forcing it produces two copies of one skill from two channels.
    repairs = sorted({(r["host"], "uninstall" if r["state"] == "LEFTOVER"
                       else "install")
                      for r in report if r["drift"]})
    rows = [(f"{r['host']}/{r['scope']}", r["skill"], r["state"],
             r["version"] or "", r["path"]) for r in report]
    if not supports_rich():
        for scope, skill, state, version, path in rows:
            stamp = f" v{version}" if version else ""
            print(f"{scope:20} {skill:12} {state:14}{stamp}  {path}")
    else:
        from rich.console import Console
        from rich.table import Table

        console = Console()
        table = Table(show_header=True, header_style="bold")
        for col in ("host/scope", "skill", "state", "version", "path"):
            table.add_column(col)
        for scope, skill, state, version, path in rows:
            style = _STATE_STYLE.get(state, "red")
            table.add_row(scope, skill, f"[{style}]{state}[/{style}]",
                          version, path)
        console.print(table)
        _rich_drift_summary(len(rows),
                            sum(1 for r in report if r["drift"]), "rows")
    if repairs:
        print("")
        for host, verb in repairs:
            print(f"fix: daimon skill {verb} {host}")
