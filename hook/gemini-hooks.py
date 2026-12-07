#!/usr/bin/env python3
"""Daimon Gemini CLI hook lifecycle manager.

Installs two Gemini CLI command hooks:
  - SessionStart -> inject latest daimon briefing (hookSpecificOutput JSON)
  - SessionEnd   -> serialize Gemini transcript (detached; currently a graceful
                    no-op while upstream transcript_path is a stub, gemini-cli#14715)

Gemini discovers hooks from settings.json (user layer: ~/.gemini/settings.json;
docs/hooks: index.md "Configuration", verified 2026-07-01). Schema per event:
an array of hook definitions {matcher?, sequential?, hooks: [{type: "command",
command, name?, timeout?, description?}]}. Two host-specific traps:
  - `timeout` is in MILLISECONDS (default 60000), not seconds.
  - lifecycle matchers are EXACT strings ("startup"), not regexes — a
    Codex-style "startup|resume" matcher would never fire. We omit the matcher
    entirely (matches all sources), because briefing after /clear is desirable:
    the context was just wiped.
"""

import argparse
import json
import shutil
import time
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent
GEMINI_DIR = Path.home() / ".gemini"
HOOKS_DIR = GEMINI_DIR / "hooks"
SETTINGS = GEMINI_DIR / "settings.json"

# Shared helper module the hook scripts import by same-dir lookup. Copied
# alongside them on install; removed on uninstall once no daimon hook remains.
LIB = "_daimon_hook_lib.py"
# The library plus the module it loads to learn where the daimon home is
# (#1495); both are copied beside the scripts and removed together.
SHARED = (LIB, "daimon_home.py")

# #1036 parity: the read-only MCP server registration. Gemini has no
# per-prompt recall hook (SessionStart-only host, see the module docstring),
# so this never carries a --mcp-tool flag anywhere — there is no hint hook to
# flag. The wrapper is the same resolver script Claude Code's plugin manifest,
# the Codex installer, and the Kimi installer all run: one resolve_cli(), one
# script, five consumers (this one, Claude Code's plugin manifest, and the
# Codex/Kimi/Windsurf installers).
MCP_SCRIPT = "daimon-mcp-serve.py"

HOOKS = [
    {
        "script": "daimon-gemini-session-start.py",
        "event": "SessionStart",
        "entry": {
            "hooks": [{
                "type": "command",
                "command": "python3 ~/.gemini/hooks/daimon-gemini-session-start.py",
                "name": "daimon-brief",
                "timeout": 10000,  # milliseconds
                "description": "Inject the latest daimon checkpoint briefing",
            }],
        },
    },
    {
        "script": "daimon-gemini-session-end.py",
        "event": "SessionEnd",
        "entry": {
            "hooks": [{
                "type": "command",
                "command": "python3 ~/.gemini/hooks/daimon-gemini-session-end.py",
                "name": "daimon-checkpoint",
                "timeout": 10000,  # milliseconds
                "description": "Serialize the ending session into a daimon checkpoint",
            }],
        },
    },
]


def load_settings():
    if not SETTINGS.exists():
        return {}
    return json.loads(SETTINGS.read_text(encoding="utf-8"))


def save_settings(settings, dry):
    if dry:
        return
    GEMINI_DIR.mkdir(parents=True, exist_ok=True)
    if SETTINGS.exists():
        backup = SETTINGS.with_name(f"settings.json.daimon-backup-{int(time.time())}")
        shutil.copy2(SETTINGS, backup)
        print(f"  settings.json backup: {backup.name}")
    SETTINGS.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    print("  settings.json written")


def is_ours(group, script):
    return any(script in h.get("command", "")
               for h in group.get("hooks", []) if isinstance(h, dict))


def install_lib(dry):
    for name in SHARED:
        src, dst = SRC_DIR / name, HOOKS_DIR / name
        same = dst.exists() and src.read_bytes() == dst.read_bytes()
        action = "up-to-date" if same else ("update" if dst.exists() else "copy")
        print(f"[{name}] library: {action}")
        if not same and not dry:
            shutil.copy2(src, dst)


def uninstall_lib(dry):
    # Remove the shared library only once no daimon hook script remains in the
    # dir. `remaining` excludes THIS manager's scripts (removed above), so it
    # counts only foreign daimon-*.py — correct under --dry-run too.
    ours = {spec["script"] for spec in HOOKS}
    remaining = [p.name for p in HOOKS_DIR.glob("daimon-*.py") if p.name not in ours]
    for name in SHARED:
        dst = HOOKS_DIR / name
        if not dst.exists():
            continue
        if remaining:
            print(f"[{name}] library: kept ({len(remaining)} other daimon hook(s) present)")
            continue
        print(f"[{name}] library: remove {dst}")
        if not dry:
            dst.unlink()


def _install_mcp(settings, dry) -> bool:
    """Fold the MCP server registration into `settings` (mcpServers.daimon)
    and copy the resolver wrapper. Returns whether anything changed, so the
    caller's single save_settings covers both hooks and this together."""
    src, dst = SRC_DIR / MCP_SCRIPT, HOOKS_DIR / MCP_SCRIPT
    action = "update" if dst.exists() else "copy"
    same = dst.exists() and src.read_bytes() == dst.read_bytes()
    print(f"[{MCP_SCRIPT}] script: {'up-to-date' if same else action}")
    if not same and not dry:
        shutil.copy2(src, dst)
        dst.chmod(0o755)
    servers = settings.setdefault("mcpServers", {})
    entry = {"command": "python3", "args": [str(dst)]}
    if servers.get("daimon") == entry:
        print("[mcpServers.daimon] settings: already registered")
        return False
    print("[mcpServers.daimon] settings: register")
    servers["daimon"] = entry
    return True


def _uninstall_mcp(settings, dry) -> bool:
    """Reverse of `_install_mcp`. Returns whether `settings` changed."""
    changed = False
    servers = settings.get("mcpServers", {})
    if "daimon" in servers:
        print("[mcpServers.daimon] settings: removing")
        del servers["daimon"]
        if not servers:
            settings.pop("mcpServers", None)
        changed = True
    dst = HOOKS_DIR / MCP_SCRIPT
    if dst.exists():
        print(f"[{MCP_SCRIPT}] script: remove {dst}")
        if not dry:
            dst.unlink()
    return changed


def install(dry):
    settings = load_settings()
    hooks_cfg = settings.setdefault("hooks", {})
    changed = False
    if not dry:
        HOOKS_DIR.mkdir(parents=True, exist_ok=True)
    for spec in HOOKS:
        src, dst = SRC_DIR / spec["script"], HOOKS_DIR / spec["script"]
        action = "update" if dst.exists() else "copy"
        same = dst.exists() and src.read_bytes() == dst.read_bytes()
        print(f"[{spec['script']}] script: {'up-to-date' if same else action}")
        if not same and not dry:
            shutil.copy2(src, dst)
            dst.chmod(0o755)
        groups = hooks_cfg.setdefault(spec["event"], [])
        if any(is_ours(g, spec["script"]) for g in groups):
            print(f"[{spec['script']}] settings: already registered ({spec['event']})")
        else:
            print(f"[{spec['script']}] settings: register under {spec['event']}")
            groups.append(spec["entry"])
            changed = True
    install_lib(dry)
    # #1036 parity: same install verb also gets the MCP server.
    changed = _install_mcp(settings, dry) or changed
    if changed:
        save_settings(settings, dry)
    print("install: done" + (" (dry-run, nothing written)" if dry else
          ". Open /hooks panel in Gemini CLI to review the hook definitions."))


def uninstall(dry):
    settings = load_settings()
    hooks_cfg = settings.get("hooks", {})
    changed = False
    for spec in HOOKS:
        groups = hooks_cfg.get(spec["event"], [])
        keep = [g for g in groups if not is_ours(g, spec["script"])]
        if len(keep) != len(groups):
            print(f"[{spec['script']}] settings: removing from {spec['event']}")
            hooks_cfg[spec["event"]] = keep
            if not keep:
                del hooks_cfg[spec["event"]]
            changed = True
        dst = HOOKS_DIR / spec["script"]
        if dst.exists():
            print(f"[{spec['script']}] script: remove {dst}")
            if not dry:
                dst.unlink()
    # MCP script removed BEFORE uninstall_lib: that check counts remaining
    # daimon-*.py files in the hooks dir to decide whether the shared lib is
    # still needed, and daimon-mcp-serve.py matches that glob too.
    changed = _uninstall_mcp(settings, dry) or changed
    uninstall_lib(dry)
    if changed:
        save_settings(settings, dry)
    print("uninstall: done" + (" (dry-run, nothing written)" if dry else
          ". Checkpoints (~/.daimon/) are untouched."))


def status():
    settings = load_settings()
    hooks_cfg = settings.get("hooks", {})
    for spec in HOOKS:
        script_ok = (HOOKS_DIR / spec["script"]).exists()
        reg = any(is_ours(g, spec["script"])
                  for g in hooks_cfg.get(spec["event"], []))
        src_same = script_ok and \
            (SRC_DIR / spec["script"]).read_bytes() == (HOOKS_DIR / spec["script"]).read_bytes()
        state = ("installed" if script_ok and reg else
                 "partial" if script_ok or reg else "not installed")
        extra = "" if not script_ok else (" (current)" if src_same else " (outdated copy)")
        print(f"{spec['script']:34} {spec['event']:13} {state}{extra}")
    for name in SHARED:
        lib_ok = (HOOKS_DIR / name).exists()
        lib_same = lib_ok and \
            (SRC_DIR / name).read_bytes() == (HOOKS_DIR / name).read_bytes()
        lib_extra = "" if not lib_ok else (" (current)" if lib_same else " (outdated copy)")
        print(f"{name:34} {'(shared)':13} {'installed' if lib_ok else 'not installed'}{lib_extra}")

    mcp_script_ok = (HOOKS_DIR / MCP_SCRIPT).exists()
    mcp_reg = "daimon" in settings.get("mcpServers", {})
    mcp_state = ("installed" if mcp_script_ok and mcp_reg else
                "partial" if mcp_script_ok or mcp_reg else "not installed")
    print(f"mcpServers.daimon                 {'(mcp)':13} {mcp_state}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Daimon Gemini CLI hook lifecycle manager.")
    parser.add_argument("command", nargs="?", default="status",
                        choices=["install", "uninstall", "status"])
    parser.add_argument("--dry-run", action="store_true",
                        help="preview changes without writing (install/uninstall)")
    ns = parser.parse_args()
    if ns.command == "install":
        install(ns.dry_run)
    elif ns.command == "uninstall":
        uninstall(ns.dry_run)
    else:
        status()
