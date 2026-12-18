"""`daimon hooks` verbs — packaged hook install and status (#708 move).

Host tables and drift helpers stay in the package `__init__` (brief/status
consume them too) and are reached through the module object (`_cli.<name>`).
"""

import functools
import json
import sys
from pathlib import Path

import daimon_briefing.cli as _cli

from .. import render
from ..surfaces import Writer


def _cmd_hooks_list(args) -> int:
    lines = [f"{host}  ({_cli._host_scripts(spec)}; events: {', '.join(spec['events'])})"
             for host, spec in sorted(_cli._HOOK_HOSTS.items())]
    render.render_hooks_list(lines)
    return 0

def _checks_lines() -> list:
    """What this project has armed, after materializing it (#943), plus
    every ruling layer above it (#1092), synced the same way (#1095): an
    inherited enforce or warn check must arm on every machine, not only the
    one where a human last ratified it directly.

    Installing the hook and writing what the hook reads are one step. Left
    apart, the supported install ends with a gate in place and an empty
    checks directory, and every surface then reads that as "armed, never
    fired" rather than "never wired".

    Never a failure. The scripts and the registration already landed; a
    bookkeeping refusal reported as a failed install sends the operator
    looking for a problem in the half that worked. The report's own words go
    out unrewritten, because the reason a sync refused is more specific than
    anything this line could say for it.

    One line per root that armed something, or that failed to sync at all;
    a layer that armed nothing (a candidates-only bucket) stays silent, the
    same way it renders no ruling line in the briefing. This is what keeps
    `hooks install` output on a project with no layers byte-identical to
    before #1095 — `config.layer_scopes` returns `[]` there, so the loop
    below contributes nothing.

    No `--slug`: that flag reaches ten human-only decision verbs and is
    refused outright on a tenant-scoped home, and widening it to a verb that
    materializes executables would hand bucket-choosing power past the check
    that gates it (#899, #948)."""
    from .. import checks_sync, config

    project = _cli._resolve_project(None, refusal_ok=True)
    report = checks_sync.sync(project, writer=Writer.HUMAN)
    lines = ([f"checks: {report.armed} armed for {report.slug}"] if report.ok
             else [f"checks: {report.reason}"])
    if note := checks_sync.not_as_ratified_line(report):
        lines.append(note)
    for layer, layer_report in checks_sync.sync_layers(project, writer=Writer.HUMAN):
        home = config.home_relative(layer)
        if not layer_report.ok:
            lines.append(f"checks: {layer_report.reason} (layer {home})")
        elif layer_report.armed:
            lines.append(f"checks: {layer_report.armed} armed for "
                         f"{layer_report.slug} (layer {home})")
        if note := checks_sync.not_as_ratified_line(layer_report, home):
            lines.append(note)
    return lines


def _install_one(host: str) -> int:
    """Copy the host's packaged hook script(s) to ~/.daimon/hooks/ — a STABLE
    path the host's hooks config points at once. Idempotent: re-running after
    `uv tool upgrade daimon-briefing` refreshes the scripts to match the
    installed CLI, which is the whole point (#43: a curl'd script drifts)."""
    from importlib import resources

    spec = _cli._HOOK_HOSTS.get(host)
    if spec is None:
        known = ", ".join(sorted(_cli._HOOK_HOSTS))
        print(f"error: unknown host '{host}' (known: {known})", file=sys.stderr)
        return 2
    pkg = resources.files("daimon_briefing._hooks")
    if spec.get("register") == "codex":
        # Codex owns its own install path: two scripts registered under two
        # events straight into ~/.codex/hooks.json (#262), not a printed snippet.
        from ..hosts import codex_hooks

        lines = codex_hooks.install(pkg, Path.home())
        render.render_install_summary(lines + ["", *_checks_lines()],
                                      title=f"daimon hooks install {host}")
        return 0
    if spec.get("register") == "kimi":
        # #988. Same self-registering shape as Codex, into TOML rather than
        # JSON. The ConfigError is caught here and reported: that file holds
        # the person's provider credentials, and a traceback out of an install
        # verb reads as "daimon broke my config" when nothing was written.
        from ..hosts import kimi_hooks

        try:
            lines = kimi_hooks.install(pkg, Path.home())
        except kimi_hooks.ConfigError as exc:
            print(f"error: {kimi_hooks.config_path(Path.home())} could not be "
                  f"read safely, so nothing was written: {exc}", file=sys.stderr)
            return 1
        render.render_install_summary(lines + ["", *_checks_lines()],
                                      title=f"daimon hooks install {host}")
        return 0
    if spec.get("register") == "antigravity":
        from ..hosts import antigravity_hooks

        try:
            lines = antigravity_hooks.install(pkg, Path.home())
        except antigravity_hooks.ConfigError as exc:
            print(f"error: {antigravity_hooks.config_home(Path.home())} config "
                  f"could not be read safely, so nothing was written: {exc}",
                  file=sys.stderr)
            return 1
        render.render_install_summary(lines + ["", *_checks_lines()],
                                      title=f"daimon hooks install {host}")
        return 0
    target = _cli._hooks_target_dir()
    target.mkdir(parents=True, exist_ok=True)
    for name in spec["files"]:
        data = (pkg / name).read_bytes()
        dest = target / name
        dest.write_bytes(data)
        dest.chmod(dest.stat().st_mode | 0o100)  # u+x
    entry = target / spec["entry"]
    lines = [
        f"installed {len(spec['files'])} file(s) to {target}",
        "",
        "Register this command for the events below "
        "(host hooks config — see the host's hooks documentation):",
        f"  command: python3 {entry}",
    ]
    for ev in spec["events"]:
        lines.append(f"  event:   {ev}")
    lines.append("")
    lines.append("Re-run `daimon hooks install " + host +
                 "` after every `uv tool upgrade daimon-briefing`.")
    if host == "windsurf":
        # #1036 parity: Windsurf has no recall-hint hook at all (see
        # daimon-windsurf-hooks.py's pre_user_prompt — it only accumulates
        # transcript text), so this never carries --mcp-tool. Printed, not
        # written, same posture as the hooks snippet above: daimon does not
        # own Cascade's own config files.
        mcp_script = "daimon-mcp-serve.py"
        mcp_dest = target / mcp_script
        mcp_dest.write_bytes((pkg / mcp_script).read_bytes())
        mcp_dest.chmod(mcp_dest.stat().st_mode | 0o100)  # u+x
        lines += [
            "",
            "Also register the read-only MCP server "
            "(~/.codeium/windsurf/mcp_config.json):",
            "  {",
            '    "mcpServers": {',
            '      "daimon": {',
            '        "command": "python3",',
            f'        "args": ["{mcp_dest}"]',
            "      }",
            "    }",
            "  }",
        ]
    lines += ["", *_checks_lines()]
    render.render_install_summary(lines, title=f"daimon hooks install {host}")
    return 0

def _cmd_hooks_install(args) -> int:
    """A named host installs exactly that host. With no host, look at the
    machine first and decide from what is actually there (#1001)."""
    from . import _lifecycle

    if (rc := _lifecycle.flag_guard(args)) is not None:
        return rc
    if args.host:
        return _install_one(args.host)
    return _lifecycle.run_detected(
        kind="hook", command="hooks install", args=args, cwd=Path.cwd(),
        runner=_install_one)


def _remove_one(host: str) -> int:
    """Unregister a self-registering host's hook entries (#988).

    Only hosts that daimon REGISTERED can be unregistered: for everyone else
    the registration is a snippet the person pasted into their own config, and
    daimon has no idea where it landed. Saying so is better than a verb that
    reports success having touched nothing.

    The installed hook scripts stay. They are inert once unregistered, and
    deleting them would break any other registration pointing at the same
    files. #1045: the MCP wrapper is the one exception. kimi_hooks.remove
    and codex_hooks.remove_mcp both delete it along with the table entry that
    pointed at it, because nothing else legitimately points at that file.
    """
    spec = _cli._HOOK_HOSTS.get(host)
    if spec is None:
        known = ", ".join(sorted(_cli._HOOK_HOSTS))
        print(f"error: unknown host '{host}' (known: {known})", file=sys.stderr)
        return 2
    if spec.get("register") == "kimi":
        from ..hosts import kimi_hooks

        try:
            lines = kimi_hooks.remove(Path.home())
        except kimi_hooks.ConfigError as exc:
            print(f"error: {kimi_hooks.config_path(Path.home())} could not be "
                  f"read safely, so nothing was written: {exc}", file=sys.stderr)
            return 1
        render.render_hooks_install(lines)
        return 0
    if spec.get("register") == "antigravity":
        from ..hosts import antigravity_hooks

        try:
            lines = antigravity_hooks.remove(Path.home())
        except antigravity_hooks.ConfigError as exc:
            print(f"error: {antigravity_hooks.config_home(Path.home())} config "
                  f"could not be read safely, so nothing was written: {exc}",
                  file=sys.stderr)
            return 1
        render.render_hooks_install(lines)
        return 0
    if spec.get("register") == "codex":
        # #1036 parity: codex has no hooks.json removal path (daimon has never
        # offered one for it), but the MCP registration this same install verb
        # now writes IS ours to take back — mcp_servers.daimon only, never the
        # hooks.json entries a person may still want registered.
        from ..hosts import codex_hooks

        lines = codex_hooks.remove_mcp(Path.home())
        render.render_hooks_install(lines)
        return 0
    removable = sorted(h for h, s in _cli._HOOK_HOSTS.items()
                       if s.get("register") in ("kimi", "codex", "antigravity"))
    print(f"error: daimon does not own the hook registration for "
          f"'{host}', so it cannot remove it. Edit that host's hooks "
          f"config by hand. Removable: {', '.join(removable)}",
          file=sys.stderr)
    return 2


def _cmd_hooks_remove(args) -> int:
    from . import _lifecycle

    if (rc := _lifecycle.flag_guard(args)) is not None:
        return rc
    if args.host:
        return _remove_one(args.host)
    return _lifecycle.run_detected(
        kind="hook-remove", command="hooks remove", args=args, cwd=Path.cwd(),
        removal=True, runner=_remove_one)


def _cmd_hooks_status(args) -> int:
    """#943 slice 5: the scripts audit, plus the file those scripts READ.

    A current hook copy over a stale manifest is the shape spec 10 names as a
    risk: it fails open and is byte-identical to a clean allow, so the audit
    that reports script drift has to report manifest drift too or the two
    halves of "the gate is in place" never get checked together.

    The exit code folds both kinds of drift, so CI catches a stale manifest
    with or without `--json`. A non-zero exit a script cannot account for is
    worse than no audit, so `--json` carries the reason: the manifest rides
    at the END of the same list, shaped like a host entry so an iterator
    written against the old payload still walks the real hosts unchanged,
    with the ids-only audit under its own `manifest` key.

    It is appended HERE and never inside `_hooks_status_report`, because
    `_hook_drift_present` folds that report into one `daimon status` line
    whose wording is about SCRIPT copies. A manifest entry in the report
    would make a stale manifest print "installed hooks out of date", which
    points at the wrong repair; `daimon status` has its own checks line for
    this, naming `daimon check sync`.

    The block is an extra: an unreadable checks directory drops it rather
    than the report the verb actually owes."""
    from .. import checks_sync, config

    from .check import audit_lines

    report = _cli._hooks_status_report(Path.home())
    try:
        audit = checks_sync.audit(
            _cli._resolve_project(None, refusal_ok=True))
    except Exception:  # noqa: BLE001
        audit = None
    if getattr(args, "json", False):
        rows = list(report)
        if audit is not None:
            rows.append({
                "host": "checks-manifest",
                "dir": str(config.checks_dir()),
                # A manifest that exists and cannot be parsed is still
                # present. `absent` is the only state that means nothing was
                # ever written here.
                "installed": audit.state != "absent",
                "registration": None, "files": [], "drift": audit.drift,
                "manifest": audit._asdict(),
            })
        print(json.dumps(rows, indent=2))
    else:
        render.render_hooks_status(
            report,
            trailing=audit_lines(audit, " (this project)") if audit else ())
    drift = any(h["drift"] for h in report) or bool(audit and audit.drift)
    return 1 if drift else 0


def register(sub, fmt) -> None:
    """Register the `hooks` parser family on the top-level subparsers."""
    p_hooks = sub.add_parser(
        "hooks",
        help="ship host hook scripts from the package (#43): list, install, status",
    )
    hooks_sub = p_hooks.add_subparsers(dest="hooks_cmd", required=True)
    hooks_sub.add_parser = functools.partial(hooks_sub.add_parser, formatter_class=fmt)
    ph_list = hooks_sub.add_parser("list", help="hosts with packaged hook scripts")
    ph_list.set_defaults(func=_cli._cmd_hooks_list)
    ph_status = hooks_sub.add_parser(
        "status",
        help="audit installed hook copies against the packaged versions "
             "(CURRENT/STALE/MISSING/NOT INSTALLED), and this project's check "
             "manifest against its ledger; non-zero exit on either drift. "
             "--json appends one trailing `checks-manifest` entry carrying "
             "the manifest audit, after the real hosts",
    )
    ph_status.add_argument("--json", action="store_true", help="machine-readable output")
    ph_status.set_defaults(func=_cli._cmd_hooks_status)
    ph_install = hooks_sub.add_parser(
        "install",
        help="copy a host's hook script(s) to the stable path ~/.daimon/hooks/ "
             "and print the registration snippet: re-run after every upgrade",
    )
    ph_install.add_argument("host", nargs="?",
                            help="host to install (see `daimon hooks list`); "
                                 "omit to detect the hosts on this machine")
    ph_install.add_argument("--all", action="store_true",
                            help="install for every detected host without "
                                 "asking (unattended provisioning)")
    ph_install.set_defaults(func=_cli._cmd_hooks_install)
    ph_remove = hooks_sub.add_parser(
        "remove",
        help="unregister daimon's hook entries from a host whose registration "
             "daimon wrote (antigravity, kimi, codex). The installed hook "
             "scripts are left in place, inert once unregistered; the MCP "
             "wrapper is removed along with its registration",
    )
    ph_remove.add_argument("host", nargs="?", help="host to unregister")
    ph_remove.add_argument("--all", action="store_true",
                           help="unregister every detected host daimon registered")
    ph_remove.set_defaults(func=_cmd_hooks_remove)
