"""Packaging metadata guards (#176). The package builds from plugin/, so the
license text must exist INSIDE the package dir for wheels/sdists to carry it —
and that copy must never drift from the repo-root original (same byte-identity
contract as the hook-shipped redact.py mirror in test_hooks_install.py)."""
from pathlib import Path

try:
    import tomllib  # stdlib from 3.11
except ModuleNotFoundError:  # py3.10: tomli backport (dev extra, marker-gated)
    import tomli as tomllib

_PLUGIN = Path(__file__).resolve().parents[1]
_REPO_ROOT = _PLUGIN.parent


def test_plugin_license_is_byte_identical_to_root():
    root = (_REPO_ROOT / "LICENSE").read_bytes()
    shipped = (_PLUGIN / "LICENSE").read_bytes()
    assert shipped == root, "plugin/LICENSE drifted from the repo-root LICENSE"


def test_license_names_a_copyright_holder_not_the_template_placeholder():
    """#1572: the Apache appendix boilerplate shipped unfilled, so the
    licence named no holder. The holder is Daily-Nerd, year 2026."""
    text = (_REPO_ROOT / "LICENSE").read_text(encoding="utf-8")
    assert "[name of copyright owner]" not in text
    assert "[yyyy]" not in text
    assert "   Copyright 2026 Daily-Nerd\n" in text


def test_plugin_notice_is_byte_identical_to_root():
    root = (_REPO_ROOT / "NOTICE").read_bytes()
    shipped = (_PLUGIN / "NOTICE").read_bytes()
    assert shipped == root, "plugin/NOTICE drifted from the repo-root NOTICE"


def test_pyproject_ships_license_and_notice_in_the_wheel():
    with open(_PLUGIN / "pyproject.toml", "rb") as f:
        meta = tomllib.load(f)["project"]
    assert sorted(meta["license-files"]) == ["LICENSE", "NOTICE"]


def test_pyproject_declares_spdx_license_and_urls():
    with open(_PLUGIN / "pyproject.toml", "rb") as f:
        meta = tomllib.load(f)["project"]
    assert meta["license"] == "Apache-2.0"  # PEP 639 SPDX expression
    urls = meta["urls"]
    assert urls["Repository"] == "https://github.com/Daily-Nerd/daimon"
    assert "Issues" in urls and "Changelog" in urls
    assert meta["keywords"]  # non-empty
    assert any(c.startswith("Programming Language :: Python :: 3")
               for c in meta["classifiers"])


def test_plugin_skills_sit_where_claude_code_discovers_them():
    """#643: `.claude-plugin/marketplace.json` sets `"source": "./"`, so the
    plugin root IS the repository root, and Claude Code reads plugin skills
    from `<plugin-root>/skills/`. They lived at `plugin/skills/`, one directory
    too deep, so neither skill was discoverable — confirmed against a real
    install at 0.28.0, whose cached tree had no `skills/` at its root.

    The reference plugin (obra/superpowers) has no `skills` key in its manifest
    and ships `<plugin-root>/skills/`; that layout, not a manifest field, is
    what the loader honours."""
    skills = _REPO_ROOT / "skills"
    assert skills.is_dir(), (
        "no skills/ at the plugin root — Claude Code cannot discover any skill")
    shipped = sorted(p.name for p in skills.iterdir()
                     if (p / "SKILL.md").exists())
    assert shipped == ["daimon-briefing", "daimon-end"], shipped
    assert not (_PLUGIN / "skills").exists(), (
        "plugin/skills/ came back; one home only, or the two drift")


def test_every_shipped_skill_declares_a_name_and_description():
    """A SKILL.md without front matter never loads, and the failure is silent
    — the skill is simply absent from the session's list."""
    for skill in sorted((_REPO_ROOT / "skills").iterdir()):
        text = (skill / "SKILL.md").read_text(encoding="utf-8")
        assert text.startswith("---\n"), f"{skill.name}: no front matter"
        front = text.split("---\n")[1]
        assert "name:" in front, f"{skill.name}: no name"
        assert "description:" in front, f"{skill.name}: no description"


def test_the_end_skill_names_every_store_and_says_which_surface():
    """#902: an agent uses what its loaded skill names and reads the skill
    as complete. The session-end skill taught three of seven stores, so
    durable facts went to the harness's own memory file instead. It must
    now name all seven, and be honest that a `daimon log` note is an audit
    trail nothing reads back, so the agent never routes a durable fact
    there on the strength of the name."""
    text = (_REPO_ROOT / "skills" / "daimon-end" / "SKILL.md").read_text(
        encoding="utf-8")
    for store in ("write-checkpoint", "daimon handoff", "daimon resolve",
                  "daimon log", "daimon ruling propose", "daimon amend",
                  "daimon refute"):
        assert store in text, f"daimon-end skill never names {store}"
    section = text.split("## Where things go")[1].split("\n## ")[0]
    assert "daimon log" in section
    assert "nothing reads" in section.lower()
    assert "never decay" in section.lower() or "never decays" in section.lower()


def test_the_end_skill_teaches_a_close_for_every_store_it_opens():
    """#904: step 1 taught `daimon resolve` alone, so a session that shipped
    a fix satisfying an accepted inbound request wrote its checkpoint,
    handed off, resolved its loops and left the request owed. Three such
    requests sat accepted for days after #836/#838 landed. The close step
    must be a checklist naming every close verb, and the routing table must
    carry the request row it lacked."""
    text = (_REPO_ROOT / "skills" / "daimon-end" / "SKILL.md").read_text(
        encoding="utf-8")
    step_one = text.split("## What to do when invoked")[1].split("\n2. ")[0]
    for verb in ("daimon resolve", "daimon amend", "daimon request done",
                 "daimon reverify"):
        assert verb in step_one, f"daimon-end step 1 never names {verb}"
    assert "daimon request inbox" in step_one
    table = text.split("## Where things go")[1].split("\n## ")[0]
    assert "daimon request done" in table


def test_the_briefing_skill_closing_loops_names_the_request_close():
    """#904: the plugin briefing skill's "Closing loops" section covered
    `resolve` and `reverify` and never said `request`, so the two shipped
    skills disagreed on what closing means."""
    text = (_REPO_ROOT / "skills" / "daimon-briefing" / "SKILL.md").read_text(
        encoding="utf-8")
    closing = text.split("## Closing loops")[1].split("\n## ")[0]
    assert "daimon request done" in closing
    assert "daimon request inbox" in closing


def test_the_briefing_skill_teaches_opening_an_info_ask_under_a_policy_line():
    """#1089 (widening comment on the issue): the plugin-discovered skill
    taught `request done`/`request inbox` but never `daimon request open
    --kind info`, leaving an agent that saw a briefed `policy:` line with no
    taught command to act on it."""
    text = (_REPO_ROOT / "skills" / "daimon-briefing" / "SKILL.md").read_text(
        encoding="utf-8")
    closing = text.split("## Closing loops")[1].split("\n## ")[0]
    assert "policy:" in closing
    assert "daimon request open --kind info" in closing
    assert "stays work" in closing or "stays `work`" in closing


def test_every_sync_pair_is_byte_identical():
    """`scripts/sync_hooks.py` is the one manifest of deliberately duplicated
    files, but only the `_hooks/` slice of it had a guard — a mirror added
    anywhere else drifted with nothing watching. Run
    `uv run python scripts/sync_hooks.py` to repair."""
    import sys

    scripts = str(_REPO_ROOT / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    from sync_hooks import SYNC_PAIRS

    for src, dst in SYNC_PAIRS:
        source = _REPO_ROOT / src
        copy = _REPO_ROOT / dst
        assert copy.exists(), f"{dst} is missing; sync_hooks.py never ran"
        assert copy.read_bytes() == source.read_bytes(), (
            f"{dst} drifted from {src}")


def test_the_end_skill_ships_inside_the_wheel():
    """#1000: the wheel carries `daimon_briefing/` alone, so the plugin-root
    `skills/` tree reaches nobody who installed from PyPI. `daimon skill
    install` can only write a skill the package itself holds."""
    packaged = _PLUGIN / "daimon_briefing" / "_skills" / "daimon-end" / "SKILL.md"
    assert packaged.is_file()
