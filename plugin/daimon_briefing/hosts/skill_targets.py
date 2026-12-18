"""Where each host takes its skill, and how to tell it is installed.

The one table of host skill targets (`HOSTS`), its row shape (`HostSpec`), the
skills daimon ships whole (`BUNDLED_SKILLS`) and the one answer to "is daimon
installed at this scope" (`installed_marker`). Host detection and skill install
both read it, so it imports neither: detection sits below install, and this
data sits below both (#1587 stage 1).
"""

from pathlib import Path
from typing import NamedTuple


class HostSpec(NamedTuple):
    """ONE host scope's delivery, one owner for install, uninstall and audit.

    Two facts that used to share one string (#1327) are separate fields:

    - `density` ("compact" | "full") decides ONLY how verbose the always-loaded
      protocol text is. It never decides which skills exist.
    - `skills_root` is the host's native skills directory (relative to home
      for global, to the repo for project) that daimon may write the bundled
      skills into, or None when the host cannot take them. Skill folder is the
      unit of ownership: daimon writes and removes `<skills_root>/<name>/`
      only, never the shared root.

    `invoke` is how a person actually triggers a bundled skill on this host,
    because the hosts differ and a promise of `/daimon-end` on Codex or Gemini
    is false.
    """

    # `rel` is the always-loaded rules artifact, or None when the host has no
    # file for it at this scope (Cursor global: rules live in IDE settings).
    # None is a "skills" row: only the bundled skills are delivered, and
    # install, uninstall and audit all skip the rules artifact together.
    rel: str | None
    # "owned" (daimon's own file) | "block" (marker region in a user file)
    # | "skills" (no rules file, `rel` is None)
    kind: str
    density: str  # "compact" | "full" | "none" (a skills-only row has no text)
    skills_root: str | None
    invoke: str


_SLASH = "invoke it with /daimon-end"
_DOLLAR = "invoke it with $daimon-end or pick it in /skills"
_BY_DESCRIPTION = ("Gemini activates it by its description, there is no "
                   "by-name command")
_AGY_BY_DESCRIPTION = ("Antigravity activates it by its description, there is "
                       "no by-name command")

# host -> scope -> HostSpec. "owned" writes a daimon-owned file; "block" edits
# a marker region inside a shared file. Paths are relative to home (global) or
# cwd (project). Every host has both scopes; a scope that cannot take the
# bundled skills is named in UNSUPPORTED_SKILLS.
# ONE value shape per entry (#842): read caps live in CHAR_CAPS, keyed by host.
HOSTS: dict[str, dict[str, HostSpec]] = {
    "claude": {
        "global": HostSpec(".claude/skills/daimon/SKILL.md", "owned", "full",
                           ".claude/skills", _SLASH),
        "project": HostSpec(".claude/skills/daimon/SKILL.md", "owned", "full",
                            ".claude/skills", _SLASH),
    },
    # Codex scans `$HOME/.agents/skills` (user) and `<repo>/.agents/skills`
    # (repo) per its skills documentation, and invokes by `$name` or the
    # `/skills` selector. The AGENTS.md block stays compact: it is read into
    # every prompt under a byte cap.
    "codex": {
        "global": HostSpec(".codex/AGENTS.md", "block", "compact",
                           ".agents/skills", _DOLLAR),
        "project": HostSpec("AGENTS.md", "block", "compact", ".agents/skills",
                            _DOLLAR),
    },
    "windsurf": {
        # Global skills live at ~/.codeium/windsurf/skills/<name>/SKILL.md
        # (#88 field report) — memories/global_rules.md is Windsurf's MEMORIES
        # store, which pre-#88 versions polluted with a compact block; install
        # and uninstall both clean that legacy block (see _WINDSURF_LEGACY).
        # Project scope stays a rules file: the project-level skills path is
        # unverified on a live machine (see UNSUPPORTED_SKILLS).
        "global": HostSpec(".codeium/windsurf/skills/daimon/SKILL.md", "owned",
                           "full", ".codeium/windsurf/skills", _SLASH),
        "project": HostSpec(".windsurf/rules/daimon.md", "owned", "compact",
                            None, _SLASH),
    },
    "cursor": {
        "global": HostSpec(None, "skills", "none", ".cursor/skills", _SLASH),
        "project": HostSpec(".cursor/rules/daimon.mdc", "owned", "compact",
                            ".cursor/skills", _SLASH),
    },
    # Gemini activates a skill by matching its description, not by name: there
    # is no command to type, `/skills` only manages them.
    "gemini": {
        "global": HostSpec(".gemini/GEMINI.md", "block", "compact",
                           ".gemini/skills", _BY_DESCRIPTION),
        "project": HostSpec("GEMINI.md", "block", "compact", ".gemini/skills",
                            _BY_DESCRIPTION),
    },
    # Antigravity reads the same global `.gemini/GEMINI.md` and project
    # `GEMINI.md` rules files as Gemini CLI (so both Google agents share one
    # idempotent marker block when installed together), while discovering
    # global skills under `.gemini/config/skills` and workspace skills under
    # `.agent/skills` (distinct from Codex's `.agents/skills` so uninstalls
    # never collide).
    "antigravity": {
        "global": HostSpec(".gemini/GEMINI.md", "block", "compact",
                           ".gemini/config/skills", _AGY_BY_DESCRIPTION),
        "project": HostSpec("GEMINI.md", "block", "compact", ".agent/skills",
                            _AGY_BY_DESCRIPTION),
    },
    # #988. Kimi Code's skill contract is Claude's, not the rules-file shape:
    # a directory-form `<scope>/skills/<name>/SKILL.md` whose frontmatter
    # `name` MUST equal the directory name, scanned from `~/.kimi-code/skills/`
    # (user) and `<repo>/.kimi-code/skills/` (project). At session start the
    # host injects only the LISTING (name plus description) and loads the body
    # when the skill is invoked, so this is description-gated like Claude and
    # takes `full` rather than the always-injected compact block.
    "kimi": {
        "global": HostSpec(".kimi-code/skills/daimon/SKILL.md", "owned", "full",
                           ".kimi-code/skills", _SLASH),
        "project": HostSpec(".kimi-code/skills/daimon/SKILL.md", "owned",
                            "full", ".kimi-code/skills", _SLASH),
    },
}

# #1000. Skills daimon ships WHOLE, as their own directory, alongside the
# generated `daimon` skill. `daimon-end` was packaged from the day it was
# written and installed by nothing: Claude Code's plugin loader discovers it at
# the plugin root, so a maintainer running from the checkout always had it,
# while everyone who installed the wheel and ran `daimon skill install` got the
# `daimon` skill alone and no way to learn `/daimon-end` exists.
#
# The wheel carries `daimon_briefing/` and nothing else, so the plugin-root
# `skills/` tree cannot be the source here. `_skills/` is a byte-identical
# mirror kept in scripts/sync_hooks.py's manifest and guarded in
# tests/test_packaging.py.
BUNDLED_SKILLS: tuple[str, ...] = ("daimon-end",)


def installed_marker(spec: HostSpec, base: Path) -> Path:
    """The path whose existence means "daimon installed this scope": the rules
    artifact when the row has one, else the first bundled skill. One answer
    for every caller that asks, so none of them indexes `spec.rel` blindly."""
    if spec.rel is not None:
        return base / spec.rel
    assert spec.skills_root is not None
    return base / spec.skills_root / BUNDLED_SKILLS[0] / "SKILL.md"
