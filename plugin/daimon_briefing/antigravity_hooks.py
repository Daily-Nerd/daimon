"""Packaged Antigravity hook installer — `daimon hooks install antigravity`.

Antigravity shares `~/.gemini/` with Gemini CLI without colliding with it:
Gemini CLI reads hooks and MCP servers from `~/.gemini/settings.json` (and
scripts from `~/.gemini/hooks/`), whereas Antigravity's global customization
root is `~/.gemini/config/` (overridable via `ANTIGRAVITY_CONFIG_HOME` for
isolated environments and tests):

- Lifecycle hooks live in `~/.gemini/config/hooks.json`, keyed by a top-level
  hook group name (`"daimon"`), mapping event names (`"SessionStart"`, `"Stop"`)
  to flat lists of handler objects (`{"type": "command", "command": ...,
  "timeout": 10}`, timeout in seconds).
- MCP servers live in `~/.gemini/config/mcp_config.json`, using the standard
  `{"mcpServers": {"daimon": {"command": "python3", "args": [...]}}}` shape.
- Installed hook scripts and the shared stdlib helpers (`_daimon_hook_lib.py`,
  `daimon_home.py`, `daimon-mcp-serve.py`) live in `~/.gemini/config/hooks/`.

Both JSON files can hold unrelated user hooks and MCP servers, so malformed or
non-object JSON raises `ConfigError` before writing anything, and every edit
backs up an existing file to `<name>.daimon-backup-<epoch>` first.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import NamedTuple

LIB = "_daimon_hook_lib.py"
MODULES = (LIB, "daimon_home.py", "serialize_log_window.py")
MCP_SCRIPT = "daimon-mcp-serve.py"
GROUP_NAME = "daimon"


class HookSpec(NamedTuple):
    script: str
    event: str
    timeout: int


HOOKS: tuple[HookSpec, ...] = (
    HookSpec("daimon-antigravity-session-start.py", "SessionStart", 10),
    HookSpec("daimon-antigravity-stop.py", "Stop", 10),
)

FILES = tuple(spec.script for spec in HOOKS) + MODULES + (MCP_SCRIPT,)


class ConfigError(Exception):
    """Raised when hooks.json or mcp_config.json cannot be parsed safely."""


def _env(env):
    return os.environ if env is None else env


def config_home(home, env=None) -> Path:
    """Antigravity's global customization root (`~/.gemini/config` by default,
    or `ANTIGRAVITY_CONFIG_HOME` when set)."""
    override = str(_env(env).get("ANTIGRAVITY_CONFIG_HOME") or "").strip()
    if override:
        return Path(override).expanduser()
    return Path(home) / ".gemini" / "config"


def hooks_dir(home, env=None) -> Path:
    return config_home(home, env) / "hooks"


def config_path(home, env=None) -> Path:
    return config_home(home, env) / "hooks.json"


def mcp_config_path(home, env=None) -> Path:
    return config_home(home, env) / "mcp_config.json"


def _load_json_object(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(str(exc)) from exc
    if not text.strip():
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError("top level is not a JSON object")
    return data


def _write_json_with_backup(path: Path, data: dict) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        backup = path.with_name(f"{path.name}.daimon-backup-{int(time.time())}")
        shutil.copy2(path, backup)
        note = f" (backup: {backup.name})"
    else:
        note = " (new file)"
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return note


def _is_script_handler(handler: object, script: str) -> bool:
    if not isinstance(handler, dict):
        return False
    return script in str(handler.get("command") or "")


def _script_registered_anywhere(data: dict, script: str) -> bool:
    for group in data.values():
        if not isinstance(group, dict):
            continue
        if group.get("enabled") is False:
            continue
        for spec in HOOKS:
            if spec.script != script:
                continue
            handlers = group.get(spec.event)
            if isinstance(handlers, list) and any(
                _is_script_handler(h, script) for h in handlers
            ):
                return True
    return False


def install_mcp(pkg, home, env=None) -> list[str]:
    """Install/refresh `mcpServers.daimon` in `~/.gemini/config/mcp_config.json`."""
    target = hooks_dir(home, env)
    target.mkdir(parents=True, exist_ok=True)
    dest = target / MCP_SCRIPT
    dest.write_bytes((pkg / MCP_SCRIPT).read_bytes())
    dest.chmod(dest.stat().st_mode | 0o100)

    path = mcp_config_path(home, env)
    data = _load_json_object(path)
    servers = data.get("mcpServers")
    if servers is None:
        servers = {}
        data["mcpServers"] = servers
    elif not isinstance(servers, dict):
        raise ConfigError("mcpServers is not a JSON object")

    entry = {"command": "python3", "args": [str(dest)]}
    lines = [f"installed {MCP_SCRIPT} to {target}"]
    if servers.get("daimon") == entry:
        lines.append("  mcpServers.daimon: already registered")
        lines.append(f"{path} already up to date")
        return lines
    servers["daimon"] = entry
    note = _write_json_with_backup(path, data)
    lines.append("  mcpServers.daimon: registered")
    lines.append(f"updated {path}{note}")
    return lines


def mcp_registered(home, env=None) -> bool:
    path = mcp_config_path(home, env)
    try:
        data = _load_json_object(path)
    except ConfigError:
        return False
    servers = data.get("mcpServers")
    return isinstance(servers, dict) and "daimon" in servers


def remove_mcp(home, env=None) -> list[str]:
    path = mcp_config_path(home, env)
    if not path.exists():
        return [f"{path} does not exist - nothing to remove"]
    data = _load_json_object(path)
    servers = data.get("mcpServers")
    if not isinstance(servers, dict) or "daimon" not in servers:
        return [f"{path}: no daimon entry found"]
    del servers["daimon"]
    note = _write_json_with_backup(path, data)
    out = [f"removed mcpServers.daimon from {path}{note}"]
    wrapper = hooks_dir(home, env) / MCP_SCRIPT
    if wrapper.exists():
        wrapper.unlink()
        out.append(f"removed {wrapper}")
    return out


def install(pkg, home, env=None) -> list[str]:
    """Copy Antigravity hook files and register hooks.json + mcp_config.json."""
    target = hooks_dir(home, env)
    target.mkdir(parents=True, exist_ok=True)

    path = config_path(home, env)
    data = _load_json_object(path)
    # Validate mcp_config.json before writing hook files or hooks.json so a
    # corrupt MCP config fails cleanly without a half-written install.
    _load_json_object(mcp_config_path(home, env))

    for name in FILES:
        dest = target / name
        dest.write_bytes((pkg / name).read_bytes())
        if name not in MODULES:
            dest.chmod(dest.stat().st_mode | 0o100)

    before = json.dumps(data, sort_keys=True)
    existing_group = data.get(GROUP_NAME)
    if existing_group is None:
        group: dict = {}
        data[GROUP_NAME] = group
    elif isinstance(existing_group, dict):
        group = existing_group
        if group.get("enabled") is False:
            group.pop("enabled", None)
    else:
        raise ConfigError(f"hook group {GROUP_NAME!r} is not a JSON object")

    # Strip any older daimon-antigravity script handlers from all groups first
    # so re-installs update in place without leaving duplicate commands.
    had_ours = False
    for g in data.values():
        if not isinstance(g, dict):
            continue
        for spec in HOOKS:
            handlers = g.get(spec.event)
            if not isinstance(handlers, list):
                continue
            kept = [h for h in handlers if not _is_script_handler(h, spec.script)]
            if len(kept) != len(handlers):
                had_ours = True
                if kept:
                    g[spec.event] = kept
                else:
                    del g[spec.event]

    for spec in HOOKS:
        event_list = group.get(spec.event)
        if event_list is None:
            event_list = []
            group[spec.event] = event_list
        elif not isinstance(event_list, list):
            raise ConfigError(
                f"{GROUP_NAME}.{spec.event} in {path} is not a JSON list"
            )
        event_list.append({
            "type": "command",
            "command": f"python3 {target / spec.script}",
            "timeout": spec.timeout,
        })

    # Clean up any empty non-daimon groups only if we emptied them? No, leave
    # unrelated groups untouched.
    lines = [f"installed {len(FILES)} file(s) to {target}"]
    after = json.dumps(data, sort_keys=True)
    if after == before:
        for spec in HOOKS:
            lines.append(f"  {spec.event}: already registered ({spec.script})")
        lines.append(f"{path} already up to date")
    else:
        verb = "re-registered" if had_ours else "registered"
        for spec in HOOKS:
            lines.append(f"  {spec.event}: {verb} {spec.script}")
        note = _write_json_with_backup(path, data)
        lines.append(f"updated {path}{note}")

    lines.append("")
    lines += install_mcp(pkg, home, env)
    lines += [
        "",
        "Antigravity loads hooks at session start. Start a NEW session for "
        "these to take effect.",
        "",
        "Re-run `daimon hooks install antigravity` after every "
        "`uv tool upgrade daimon-briefing`.",
    ]
    return lines


def remove(home, env=None) -> list[str]:
    """Remove daimon's entries from hooks.json and mcp_config.json.

    Hook scripts remain in `~/.gemini/config/hooks/` (inert once unregistered),
    while the MCP wrapper is deleted alongside its table entry (#1045 parity).
    """
    path = config_path(home, env)
    if not path.exists():
        lines = [f"{path} does not exist - nothing to remove"]
    else:
        data = _load_json_object(path)
        removed = 0
        empty_groups = []
        for gname, group in data.items():
            if not isinstance(group, dict):
                continue
            for spec in HOOKS:
                handlers = group.get(spec.event)
                if not isinstance(handlers, list):
                    continue
                kept = [h for h in handlers if not _is_script_handler(h, spec.script)]
                if len(kept) != len(handlers):
                    removed += len(handlers) - len(kept)
                    if kept:
                        group[spec.event] = kept
                    else:
                        del group[spec.event]
            if gname == GROUP_NAME and not group:
                empty_groups.append(gname)
        for gname in empty_groups:
            del data[gname]
        if removed == 0:
            lines = [f"{path}: no daimon entries found"]
        else:
            note = _write_json_with_backup(path, data)
            lines = [f"removed {removed} daimon entr(y/ies) from {path}{note}"]
    lines += remove_mcp(home, env)
    return lines


def registration_status(home, env=None) -> str:
    """REGISTERED / PARTIAL / UNREGISTERED for `~/.gemini/config/hooks.json`."""
    path = config_path(home, env)
    if not path.exists():
        return "UNREGISTERED"
    try:
        data = _load_json_object(path)
    except ConfigError:
        return "UNREGISTERED"
    found = sum(
        1 for spec in HOOKS if _script_registered_anywhere(data, spec.script)
    )
    if found == 0:
        return "UNREGISTERED"
    return "REGISTERED" if found == len(HOOKS) else "PARTIAL"
