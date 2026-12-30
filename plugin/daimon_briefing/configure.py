"""Onboarding helper: detect the resolved LLM backend and fill config gaps by
writing ~/.daimon/env. Detection is NOT reimplemented — it reuses the real
resolver in llm.py so the doctor view can never disagree with what llm.chat()
would actually run (the single-source-of-truth requirement from #48).

Stdlib only, offline: no live LLM call is made here.
"""

import os
import shutil
import tempfile
from pathlib import Path

from . import config
from .serialize import llm


def resolved_backend() -> str:
    """The backend llm.chat() would actually use.

    Delegates to llm.resolve_backend() rather than mirroring its cascade.
    This function used to re-implement that logic inline, which is exactly
    what this module's docstring forbids and what llm.resolve_backend()'s own
    docstring warns against ("two copies of one decision drift the moment
    either changes"). The copies had already survived one cascade change."""
    return llm.resolve_backend()["backend"]


def _program_facts(preset) -> dict | None:
    """What the doctor needs to word a no-save notice for `preset`'s program."""
    if preset is None:
        return None
    return {"program": preset.program, "flag": preset.no_save_flag,
            "host": preset.host,
            "probe": " ".join((preset.program, *preset.help_args))}


def _session_facts(command_str) -> tuple:
    """((state, detail) | None, program facts | None) of the no-save flag for
    a command, from llm's table; (None, None) when its program is no preset's."""
    info = llm.command_session_info(command_str) if command_str else None
    return (info[1], _program_facts(info[0])) if info else (None, None)


def status() -> dict:
    """Detection snapshot for the doctor view. No LLM call."""
    rb = resolved_backend()
    cmd = llm._resolve_command()  # (command_str, output_spec, input_spec) | None
    fb = llm._resolve_fallback_command()  # #475 rescue, same triple shape
    named = llm.preset_named(llm._label_of(cmd)) if cmd else None
    persistence, persistence_by = _session_facts(cmd[0] if cmd else None)
    fb_persistence, fb_persistence_by = _session_facts(fb[0] if fb else None)
    unapplied = llm.unapplied_preset(cmd[0]) if cmd else None
    fb_unapplied = llm.unapplied_preset(fb[0]) if fb else None
    readiness = llm.readiness()  # #1502: the one answer, shared with pre-flight
    ready = readiness.ready
    return {
        "resolved_backend": rb,
        "ready": ready,
        "ready_reason": readiness.reason,
        "served_by": readiness.served_by,
        # Host mode: PATH plays no part, so the pinned claude is the answer.
        "claude_on_path": (llm.host_program(llm.CLAUDE_CLI) is not None
                           if config.llm_host_declared()
                           else shutil.which("claude") is not None),
        "has_api_key": config.llm_api_key() is not None,
        "has_model": config.llm_model() is not None,
        # #1360: the command as it will really run (the no-save flag included).
        "command": llm.effective_command(cmd[0]) if cmd else None,
        "input": cmd[2] if cmd else None,  # #58: DAIMON_LLM_COMMAND_INPUT
        "command_source": (
            "explicit" if config.llm_command()
            else (named.name if named else None)
        ),
        # #546: when the preset resolved, the operator named the BACKEND but
        # not the binary — PATH chose that. Naming the resolved path is what
        # turns "zero-config" from opaque into auditable.
        "command_path": (
            (llm.host_program(named) or shutil.which(named.program))
            if (named and not config.llm_command()) else None
        ),
        # #475: the rescue is a second binary now. The doctor showed only the
        # primary, so a misconfigured fallback was invisible on the one
        # surface built to catch misconfiguration before a detached hook
        # child fails minutes later.
        "fallback_command": llm.effective_command(fb[0]) if fb else None,
        # #1261/#1360: whether a claude command's calls stay out of the host's
        # session store: "supported" | "unsupported" | "unverified" | None
        # (the command's program is not claude). Primary and rescue, preset or
        # explicit: llm owns the rule, this only reports it.
        "session_persistence": persistence,
        "fallback_session_persistence": fb_persistence,
        # #1440: which program those states are about, so the doctor words the
        # notice for it (claude, codex) from the table and not from a literal.
        "session_persistence_by": persistence_by,
        "fallback_session_persistence_by": fb_persistence_by,
        # #1360: claude run through a wrapper (env, npx, sh -c ...) is not
        # recognised, so the flag was not applied; the doctor says so.
        "flag_unapplied": unapplied is not None,
        "fallback_flag_unapplied": fb_unapplied is not None,
        "flag_unapplied_by": _program_facts(unapplied),
        "fallback_flag_unapplied_by": _program_facts(fb_unapplied),
        "fallback_input": fb[2] if fb else None,
        # #747: a binary that RESOLVES but does not exist read as working
        # everywhere (field case: DAIMON_LLM_COMMAND_FALLBACK=1). Name it here
        # so the doctor can say so before a detached hook child discovers it.
        # Advisory only — ready semantics unchanged; both fields come from
        # llm's own seams so this view can never disagree with the runtime.
        "command_missing_binary": llm.command_missing_binary(),
        "fallback_missing_binary": llm.fallback_missing_binary(),
        "fallback_source": (
            "explicit" if config.llm_command_fallback()
            else ("legacy-command" if fb else None)
        ),
        # #1220: the arg-mode input cap, read from llm's own seams (the same
        # numbers the serializer sizes prompts by). Advisory only: ready
        # semantics are unchanged, exactly like the #747 fields above.
        "prompt_limits": llm.input_limits(),
        "prompt_hard_limit": (llm.primary_prompt_limit() or {}).get("limit"),
        "prompt_rescue_limit": (llm.rescue_prompt_limit() or {}).get("limit"),
        "env_file": str(config._env_file_path()),
        "env_file_exists": config._env_file_path().exists(),
    }


def write_env(updates: dict) -> Path:
    """Merge `updates` into ~/.daimon/env (DAIMON_ENV_FILE) and rewrite it as
    sorted KEY=VALUE lines, preserving unrelated pre-existing keys.

    The file is machine-managed: comments/order are NOT preserved (normalized).
    Written atomically (temp + fsync + os.replace) and chmod 600 — it holds API keys.
    Empty merge result -> no file is created (the claude zero-config case writes
    nothing). Returns the target path either way.
    """
    path = config._env_file_path()
    merged = {**config._file_values(), **updates}
    if not merged:
        return path  # nothing to persist -> never create an empty file
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(f"{k}={merged[k]}\n" for k in sorted(merged))
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".env-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(body)
            f.flush()
            os.fsync(f.fileno())  # durable before replace: a power cut must
            # never leave a truncated env file (it holds the backend config)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    os.chmod(path, 0o600)
    return path
