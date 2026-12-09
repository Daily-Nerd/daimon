"""Budget and structure guards for the canonical skill content (#66).

The compact variant is injected into EVERY prompt on rules hosts and shares
Windsurf's 6,000-char global-rules file with the user's own rules — the
2,000-char cap is a hard product constraint, not a style preference.
"""

import re

from daimon_briefing import cli, skill_content
import pytest

pytestmark = pytest.mark.usefixtures("attended")


def test_compact_fits_budget():
    body = skill_content.render_compact()
    assert len(body) <= 2000, f"compact body is {len(body)} chars (cap 2000)"


def test_full_fits_size_budget():
    # #579: this was a 150-LINE cap, and a line count is not what the budget
    # is protecting.  It was satisfied by folding a section into one 454-char
    # line, which left the body BIGGER and less readable while the gauge read
    # green.  Measure the size, and cap line length separately so re-wrapping
    # is free and only real growth has to argue for itself.
    #
    # Where 8,000 comes from, since the number is fair to ask about: unlike
    # the 2,000-char compact cap above, this is NOT a host or product limit.
    # Nothing truncates a SKILL.md.  It is a RATCHET, and the thing it
    # ratchets against is the only failure mode this file has ever had —
    # growing because every single addition was individually small and
    # individually reasonable.  The number is the size at the last deliberate
    # review (7,569 chars, 2026-08-05) plus about six percent: loose enough
    # that rewrapping and wording fixes never trip it, tight enough that a
    # new SECTION has to be argued for in review instead of absorbed.  Raising
    # it is allowed; doing so silently, as part of a change about something
    # else, is what this is here to prevent.
    #
    # RAISED 8,000 -> 8,900 on 2026-08-08 (#643), and here is the argument the
    # rule above asks for.  This is not a change about something else: the
    # skill content IS the subject.  `daimon why` shipped in 0.28.0 and
    # appeared ZERO times here — the read side of every trust tag this file
    # spends 1,500 chars teaching agents to respect was documented for humans
    # and invisible to agents, and #596 cannot measure a command no skill
    # surfaces.  `audit` and `verify-receipt` were absent by accident rather
    # than decision.  The addition is ~820 chars: four symptom rows plus one
    # paragraph naming the evidence axes, which is the part that makes the
    # command usable rather than merely known.  New deliberate-review size is
    # 8,417 (2026-08-08); 8,900 is that plus the same ~6% slack the 8,000
    # carried, so rewrapping stays free and the next new section still has to
    # argue.  What was NOT done: nothing was added to the compact body, which
    # sits at 1,999 of its hard 2,000-char host cap — see #579 for what gets
    # evicted when that budget is squeezed.
    #
    # RAISED 8,900 -> 9,900 on 2026-08-15 (#693), same discipline. The skill
    # content is again the subject: `ruling` ships an agent-facing verb
    # family whose entire premise is that agents HONOR standing constraints,
    # and a command this file does not surface is invisible to agents (the
    # `daimon why` lesson above, verbatim). The addition is ~430 chars: one
    # section teaching polarity (a ruling is a veto, not a dead approach),
    # the read verbs, and the propose-only boundary — the never-ratify /
    # never-retire lines are the wedge rule this repo enforces everywhere
    # else, stated where agents will read it. New deliberate-review size is
    # 9,502 (2026-08-15, after review folded the proposal-verb teaching in);
    # 9,900 keeps ~4% slack. Nothing was added to the compact body.
    #
    # RAISED 9,900 -> 10,700 on 2026-08-16 (#694 PR 2), same discipline and
    # the same subject. `request` ships an agent-facing verb family — an
    # agent opens, revises, and completes asks — and the alternative was
    # declaring it NOT_AGENT_FACING, which would have been false rather than
    # economical. The addition is ~500 chars in the cross-project section,
    # where an agent already goes to read another project: the doctrine line
    # (never write into another project's memory), the one command that
    # matters, and the human-only verb list, which is the wedge rule again.
    # What was NOT taught: the verdict flow and the inbox, because neither
    # exists until PR 2/3 — teaching a surface before it renders is how a
    # skill starts lying. New deliberate-review size is 10,301 (2026-08-16);
    # 10,700 keeps the same ~4% slack. Nothing was added to the compact body.
    #
    # RAISED 10,700 -> 11,400 on 2026-08-16 (#694 PR 3), closing the arc: the
    # gap PR 2's note named is now real. The addition is ~350 chars in the
    # SAME cross-project section: decisions on requests this project sent
    # now surface in its own brief too (not just incoming asks), the `done`
    # claim's byte-check qualifier, and what a `stale` label means — an
    # agent seeing "stale" must not read it as invalid and stop. New
    # deliberate-review size is 10,951 (2026-08-16); 11,400 keeps the same
    # ~4% slack. Nothing was added to the compact body (already at its
    # 2,000-char hard cap since #579).
    #
    # RAISED 11,400 -> 11,900 on 2026-09-02 (#904). The addition is ~330
    # chars in "Closing loops": `resolve` closes one store, and a session
    # that shipped a fix satisfying an accepted inbound request left the
    # request owed for days because the section never named `request done`.
    # Trimmed once before raising (the first draft was ~470 chars). New
    # deliberate-review size is 11,463 (2026-09-02); 11,900 keeps the same
    # ~4% slack. Nothing was added to the compact body.
    #
    # RAISED 11,900 -> 12,400 on 2026-09-06 (#943 slice 5). The addition is
    # ~135 chars in "Standing rulings": a ruling may now carry a check that
    # runs before a matching shell action, and an agent that cannot see what
    # is armed cannot tell a command it is about to be denied from one nobody
    # governs. Trimmed twice before raising (the first draft was ~240 chars
    # and named the per-host modes, which `ruling checks` prints anyway).
    # New deliberate-review size is 11,991 (2026-09-06). Nothing was added to
    # the compact body.
    #
    # RAISED 12,400 -> 12,900 on 2026-09-12 (#975). The addition is ~390
    # chars in "When memory looks wrong": one table row and one paragraph for
    # `daimon diff`, which reads the checkpoint chain that was already on
    # disk and had no reader. The paragraph exists mostly to say what the
    # verb is NOT: there is no restore, and an agent that reads "diff" and
    # assumes a "revert" is exactly the misuse #975 settled against. Trimmed
    # once before raising (the first draft was ~980 chars and listed the
    # change classes, which the verb prints anyway). New deliberate-review
    # size is 12,789 (2026-09-12). Nothing was added to the compact body.
    #
    # RAISED 12,900 -> 13,400 on 2026-09-12 (#975, second verb). The addition
    # is ~160 chars: one table row and one sentence for `daimon blame`. It
    # earns its own line rather than folding into the `diff` paragraph because
    # the two answer different questions — `diff` is a span, `blame` is one
    # item's sequence — and an agent that reaches for the wrong one gets a
    # correct answer to a question it did not ask. New deliberate-review size
    # is 12,950 (2026-09-12). Nothing was added to the compact body.
    #
    # RAISED 13,400 -> 13,900 on 2026-09-24 (#1109 Slice 1). The addition is
    # ~560 chars, a new "Quarantining a fabricated or unsafe value" section:
    # an agent that spots a planted or fabricated checkpoint value now has a
    # command to propose withholding it, and the section says plainly that
    # `confirm`/`dismiss`/`release` are human-only, the same posture every
    # other human-only verb in this file already gets. New deliberate-review
    # size is 13,873 (2026-09-24). Nothing was added to the compact body.
    # RAISED 13,900 -> 14,200 (#1117): a new agent-facing verb, and the skill
    # content IS the subject. One 257-char paragraph, new size 14,130.
    #
    # RAISED 14,200 -> 14,900 on 2026-10-16 (#1182). The skill content is the
    # subject: the brief gained a `(noted <UTC time>, re-check before acting)`
    # suffix, and an agent that reads a capture time as a state check trusts a
    # claim nobody looked at. The addition is one 140-char bullet in "Reading a
    # briefing", new size 14,327. It was trimmed before raising: the first
    # draft was 204 chars (14,391), and the left-off rule moved to the plugin
    # SKILL.md. 14,900 is the new size plus about 4% slack. Nothing was added
    # to the compact body.
    #
    # RAISED 14,900 -> 15,300 on 2026-11-15 (#1344). The skill content is the
    # subject: agents stopped to ask a human before closing an accepted
    # request because no text said it needs none. The addition is the one
    # shared rule paragraph (`requests.CLOSE_RULE`, pinned verbatim by
    # test_close_rule.py), net of the sentence it replaces, new size ~15,180.
    #
    # RAISED 15,300 -> 15,700 on 2026-12-01 (open a loop mid-session). The
    # skill content is the subject: a new agent-facing verb, `daimon loops
    # add`, is taught once here and nowhere else. One 280-char paragraph in
    # "Closing loops", new size 15,551, plus a one-line addition to the
    # compact body that was paid for by trimming it (it stays under 2,000).
    #
    # RAISED 15,700 -> 16,300 on 2026-12-02 (D1, peers line). The skill content
    # is the subject: the briefing now carries a line counting messages other
    # people's machines sent, and an agent that does not know what it is may
    # go looking for the text or act on it. One 5-line paragraph in "Closing
    # loops", new size 16,023 (the table in the plugin SKILL.md carries the
    # same paragraph), plus slack.
    full = skill_content.render_full()
    assert len(full) <= 16300, f"full body is {len(full)} chars (cap 16300)"


def test_full_has_trigger_only_frontmatter():
    # Description = triggering conditions only, third person; a workflow
    # summary in the description makes agents skip the body (research 2026-07-03).
    full = skill_content.render_full()
    assert full.startswith("---\n")
    header = full.split("---\n")[1]
    assert "name: daimon" in header
    assert "description: Use when" in header
    for leak in ("run daimon brief", "then", "first,"):
        assert leak not in header.split("description:")[1].split("\n")[0].lower()


def test_compact_repeats_must_win_rule_at_end():
    # Later-instruction-wins on every vendor: the protocol line appears at
    # top AND as the final line.
    body = skill_content.render_compact()
    last_line = body.strip().splitlines()[-1]
    assert "daimon brief" in last_line
    assert "MUST" in last_line or "silent" in last_line
    # Pin the repetition itself, not just the last line's content: the
    # session-start rule must occur at least twice (top protocol + MUST line).
    # Count the backtick-delimited command, not the bare substring "daimon
    # brief" — that also matches "daimon briefing" and would pass on a
    # confounded count. The command carries --team since #214.
    assert body.count("run `daimon brief --team`") >= 2


def test_session_start_pull_covers_team_variant():
    # #214: on hosts without briefing injection (Windsurf Cascade has no
    # session-start event — a permanent host constraint) the skill IS the
    # briefing delivery path. `daimon brief --team` supersets `daimon brief`:
    # pure file-ops, and byte-identical output when no team is configured —
    # so every session-start rule teaches the team-inclusive command
    # unconditionally instead of a condition an agent cannot evaluate (the
    # team config lives in the machine-level sidecar, not the project).
    full = skill_content.render_full()
    session_start = full.split("## Session start")[1].split("\n## ")[0]
    assert "`daimon brief --team`" in session_start
    compact = skill_content.render_compact()
    # Top protocol block AND the later-wins MUST line both carry the flag.
    assert compact.count("run `daimon brief --team`") >= 2
    assert "--team" in compact.strip().splitlines()[-1]


def test_compact_has_concrete_example():
    # Gemini under-follows prose; a few-shot example is load-bearing there.
    assert "[✓ verbatim]" in skill_content.render_compact()


def test_variants_use_real_trust_tag_literals():
    # briefing.py renders "[✓ verbatim]", "[~ inferred]", "[? untagged]" —
    # not the placeholders "[verbatim]"/"[inferred]" this content used to
    # teach. Both variants must match what daimon brief actually prints.
    for text in (skill_content.render_full(), skill_content.render_compact()):
        assert "[✓ verbatim]" in text
        assert "[~ inferred]" in text
        assert "[? untagged]" in text


def test_both_variants_state_silence_guard():
    for text in (skill_content.render_full(), skill_content.render_compact()):
        assert "silent" in text.lower()


def test_full_body_teaches_staleness_world_check():
    # #215: the staleness mark (`[? unverified]`, which replaced the
    # "N carried item(s) unverified for >N days" footer in #1128) is new
    # surface in the brief — the skill must teach agents to
    # world-check a carried claim before repeating it as true, not just note
    # it "may be stale" as the pre-#215 [carried] guidance already does.
    full = skill_content.render_full()
    reading = full.split("## Reading a briefing")[1].split("\n## ")[0]
    assert "world-check" in reading.lower()


def test_full_teaches_context_switching():
    # #243: the cross-project verbs must be taught, or the feature is invisible.
    full = skill_content.render_full()
    assert "daimon projects" in full
    assert "--slug" in full


def test_compact_sends_other_project_needs_to_the_user_or_the_owner():
    body = skill_content.render_compact()
    assert "daimon request" in body
    assert "ask the user" in body.lower()
    assert "--slug" not in body and "--all-projects" not in body


# ---- #257: the skill teaches USING memory, not just reading it ----


def test_full_teaches_recall_for_current_project():
    full = skill_content.render_full()
    # recall must be taught OUTSIDE the cross-project section: the trigger
    # description promises search-on-reference, the body must deliver it
    assert "Searching memory" in full
    assert "daimon recall <salient terms>" in full


def test_full_teaches_closing_loops_with_resolve():
    full = skill_content.render_full()
    assert "Closing loops" in full
    assert "daimon resolve" in full
    assert "--note" in full


def test_compact_teaches_recall_and_resolve():
    body = skill_content.render_compact()
    assert "daimon recall" in body
    assert "daimon resolve" in body


def test_full_teaches_deliberation_guard_without_hard_veto():
    full = skill_content.render_full()
    section = full.split("## Checking rejected approaches")[1].split("## Closing loops")[0]
    assert "daimon refute guard" in section
    assert "--anchor" in section
    assert "not a command veto" in section
    assert "--by agent" in section
    # This used to pin `--by human`, which the parser rejects — the skill was
    # teaching agents about a flag value that had already been deleted, and
    # the test held it there. Pin the BEHAVIOUR instead: the agent declares
    # itself, and ratification is the user's to run.
    assert "--by human" not in section
    assert "refute ratify" in section
    assert "Ask the" in section


def test_compact_keeps_the_rules_a_character_budget_would_evict():
    # #579: these four were deleted to fund the refutation guard paragraph.
    # Each one is load-bearing behaviour, and none had a test, so the trade
    # was invisible in review.  Pin them: the next budget squeeze must show
    # up as a failure here, not as a silent behaviour change on every install.
    body = skill_content.render_compact()
    assert "do not mention daimon" in body      # silent degradation
    assert "never transmitted" in body          # privacy assurance
    assert "all rules above apply" in body      # trust rules bind MCP use
    assert "CLI-only" in body                   # read-only tools cannot write


def test_full_body_budget_cannot_be_bought_with_long_lines():
    # The 150-line cap was satisfied by folding a section into one 454-char
    # line, so the budget measured newlines rather than size.  Cap the line
    # length too, or the next author faces the same pressure with no room.
    # Body only: the frontmatter `description` is a single unwrappable field
    # and is not what this guards.
    #
    # 100 is this file's own prose convention plus slack, not a guess.  The
    # body wraps by hand: median line 70, p90 77, and after the intro
    # paragraph was wrapped the longest real line is 91.  The first version of
    # this guard shipped at 200 — which was not derived from anything, it was
    # just above the one 192-char line the body still had, an UNWRAPPED line,
    # which is precisely the shape the cap exists to catch.  A cap set above
    # the defect it is watching for is decoration.  At 100 a folded section
    # fails on sight, an over-long sentence gets rewrapped for free, and a
    # genuinely unwrappable line (a long command example) still fits.
    longest = max(skill_content._FULL_BODY.splitlines(), key=len)
    assert len(longest) <= 100, (
        f"{len(longest)}-char line defeats the size budget: {longest[:70]}...")


def test_compact_teaches_deliberation_guard_and_authority_boundary():
    body = skill_content.render_compact()
    assert "daimon refute guard" in body
    assert "advisory" in body
    assert "refute add --by" in body
    # #576/#579: the prohibition now names the verb, not just the flag —
    # `ratify` had no --by at all, so "never claim human" left the one
    # transition that creates load-bearing state unaddressed.
    assert "never ratify" in body


def test_compact_must_rule_stays_last():
    # rules hosts resolve conflicts later-wins — the MUST line must stay the
    # final line no matter what sections are added above it
    body = skill_content.render_compact().strip()
    assert body.splitlines()[-1].startswith("MUST:")


# ---- #304: closing loops teaches preview-before-write ----


def test_full_teaches_dry_run_before_commit():
    full = skill_content.render_full()
    closing = full.split("## Closing loops")[1].split("\n## ")[0]
    assert "--dry-run" in closing
    assert "daimon resolve" in closing
    assert "--note" in closing


def test_compact_teaches_dry_run_before_commit():
    body = skill_content.render_compact()
    assert "--dry-run" in body
    assert "daimon resolve" in body
    assert "--note" in body


# ---- #480 slice 5: the portable skill teaches the agent resolve path too ----
#
# #257's own field numbers (3 agent-initiated recalls, 2 resolved refs, ever)
# showed teaching the HUMAN path alone did not move resolution. This closes
# the gap the design doc names explicitly: the portable skill already taught
# `daimon resolve "<item text>" --dry-run` / `--note`; it must ALSO teach the
# evidence-gated agent path, with the same quote-discipline rule the
# daimon-briefing plugin skill and daimon-end skill state.


def test_full_teaches_agent_resolve_with_evidence():
    full = skill_content.render_full()
    closing = full.split("## Closing loops")[1].split("\n## ")[0]
    assert "--by agent" in closing
    assert "--evidence" in closing
    # Quote discipline (rule 17) — the byte-check-at-session-end rule must be
    # stated, not just the flag name, or the evidence gate reads as decoration.
    assert "byte-checked" in closing.lower() or "verified" in closing.lower()
    assert "daimon loops" in closing
    assert "human-only" in closing.lower() or "human only" in closing.lower()


def test_compact_teaches_agent_resolve_with_evidence():
    body = skill_content.render_compact()
    assert "--by agent" in body
    assert "--evidence" in body
    assert "daimon loops" in body


# ---- #351: the MCP tool surface is a first-class alternative to the CLI ----


def test_full_maps_mcp_tools_to_cli_commands():
    # An MCP-registered host without shell access exposes exactly four
    # read-only tools (mcp_server.py); the skill must map them to the CLI
    # commands or its contract never reaches the tool surface.
    full = skill_content.render_full()
    mcp = full.split("## MCP")[1].split("\n## ")[0]
    for tool in ("daimon_recall", "daimon_brief", "daimon_projects",
                 "daimon_status"):
        assert tool in mcp
    # The load-bearing claim: same operations, same rules — not a parallel
    # protocol the agent has to re-learn.
    assert "same operations" in mcp
    # Cross-project discipline carries over: the tools take a `slug`
    # argument where the CLI takes --slug.
    assert "slug" in mcp


def test_full_states_mcp_write_asymmetry():
    # resolve/forget/heal have NO tool equivalent (the MCP tier is read-only
    # by design). On an MCP-only host a closed loop must be reported to the
    # user — never faked as recorded.
    full = skill_content.render_full()
    mcp = full.split("## MCP")[1].split("\n## ")[0]
    assert "read-only" in mcp
    assert "resolve" in mcp
    assert "tell the user" in mcp


def test_compact_teaches_mcp_tools():
    # Both variants stay in sync (#351): the compact body must carry the
    # tool mapping, the read-only asymmetry, and the don't-fake-a-resolve
    # rule inside the same brutal char budget.
    body = skill_content.render_compact()
    for tool in ("daimon_recall", "daimon_brief", "daimon_projects",
                 "daimon_status"):
        assert tool in body
    assert "read-only" in body
    assert "tell the user" in body


def test_full_teaches_the_trust_inspector():
    """#643: `daimon why` shipped in 0.28.0 as the read-side receipt for a
    recalled item and appeared ZERO times in the installed skill — documented
    for people, invisible to agents. #596 asks users whether they can act on
    its output; if no skill surfaces it, an agent never runs it unprompted and
    the test measures the facilitator instead of the command."""
    full = skill_content.render_full()
    assert "daimon why" in full
    assert "--source" in full, "the bounded source window is the disclosure step"


def test_full_teaches_the_read_only_auditors():
    """#643 decision: `audit` and `verify-receipt` are read-only verification
    surfaces an agent can reasonably run itself, so their absence was
    accidental, not decided."""
    full = skill_content.render_full()
    assert "daimon audit" in full
    assert "daimon verify-receipt" in full


def test_the_trust_verbs_reach_the_symptom_table():
    """Triggers live in the rule text (this file's own header says so), so a
    verb the agent cannot map to a symptom is a verb it will not reach for."""
    full = skill_content.render_full()
    section = full.split("## When memory looks wrong")[1].split("\n## ")[0]
    for verb in ("daimon why", "daimon audit", "daimon verify-receipt"):
        assert verb in section, f"{verb} has no symptom that reaches it"


def _top_level_commands():
    parser = cli.build_parser()
    for action in parser._actions:
        if getattr(action, "choices", None) and hasattr(action.choices, "items"):
            return set(action.choices)
    raise AssertionError("no subparsers found on the top-level parser")


def _taught(full, name):
    """Is `name` taught as a COMMAND, not merely as a word?

    Substring matching is wrong in both directions here: `anchor` appears only
    as `--anchor`, a flag of `refute guard`; `serialize` appears inside the
    word "serialized". Both would read as covered while the agent learns
    nothing about the command."""
    return re.search(rf"`daimon {re.escape(name)}\b", full) is not None


def test_every_shipped_command_is_taught_or_declared_not_agent_facing():
    """#650. `daimon why` shipped in 0.28.0 and reached no skill for a whole
    release while its human documentation was complete. Nothing failed, because
    nothing was asking.

    This partitions the command surface: a subcommand is either taught in the
    installed skill or named in `_NOT_AGENT_FACING` with a reason. A new
    command that is in neither fails here, and the fix is one line in whichever
    set is correct — the point is that the decision gets made, not that it goes
    a particular way.

    Governs `skill_content.render_full()`, the body `daimon skill install`
    writes. The plugin-discovered `skills/*/SKILL.md` is a SEPARATE surface
    with its own shape (prose overview, not a command reference), and #643
    showed the two can fail independently: the CLI-installed skill was healthy
    on the maintainer's machine for five releases while every plugin install
    shipped no discoverable skill at all."""
    full = skill_content.render_full()
    commands = _top_level_commands()
    declared = set(skill_content.NOT_AGENT_FACING)

    unknown = declared - commands
    assert not unknown, (
        f"NOT_AGENT_FACING names commands that do not exist: {sorted(unknown)}")

    untaught = {c for c in commands if not _taught(full, c)}
    unclassified = sorted(untaught - declared)
    assert not unclassified, (
        "these commands reach no skill and are not declared "
        f"not-agent-facing: {unclassified}. Teach them in _FULL_BODY, or add "
        "them to skill_content.NOT_AGENT_FACING with the reason.")

    contradicted = sorted(declared - untaught)
    assert not contradicted, (
        f"declared not-agent-facing but taught anyway: {contradicted}")


def test_every_not_agent_facing_entry_gives_a_reason():
    for name, reason in skill_content.NOT_AGENT_FACING.items():
        assert reason and reason.strip(), f"{name}: no reason recorded"


def test_full_teaches_the_briefing_rulings_section():
    # #693 PR 2: the briefing now renders active rulings under this exact
    # header. The skill must teach the section by its rendered literal —
    # a paraphrased header would leave agents unable to recognize the one
    # section whose whole point is to be honored on sight.
    from daimon_briefing import briefing
    full = skill_content.render_full()
    assert briefing._RULING_HEADER in full


def test_full_names_the_verb_that_shows_what_a_ruling_has_armed():
    """#943 slice 5: a ruling may carry a check that runs before a matching
    shell action, and an agent that cannot see what is armed cannot tell a
    command it is about to be denied from one nobody governs. `ruling checks`
    is a read, it inherits `ruling`'s taught classification, and the installed
    skill is its own surface."""
    full = skill_content.render_full()
    section = full.split("`daimon ruling list` shows them")[1].split("## ")[0]
    assert "daimon ruling checks" in section


def test_full_teaches_opening_an_info_ask_under_an_active_policy_line():
    """#1089 (widening comment on the issue): the skill taught `request
    done`/`request inbox` but never `daimon request open --kind info`, so an
    agent that saw a briefed `policy:` line had no command it was taught to
    reach for. One sentence, in the section that already explains what a
    ruling's compact render means."""
    full = skill_content.render_full()
    section = full.split("`daimon ruling list` shows them")[1].split("## ")[0]
    assert "policy:" in section
    assert "daimon request open --kind info" in section
    assert "stays work" in section or "stays `work`" in section


def test_full_warns_that_ruling_list_exits_one_on_a_fresh_project():
    """#948: `ruling list` now exits 1 when the project has no bucket yet, so
    an agent following this skill on a project that has never serialized sees
    a non-zero exit. Unwarned it reads as a failed command, and the likely
    reaction is to retry it or to report daimon as broken. The installed skill
    is its own surface: saying this on the website does not reach an agent
    reading the skill."""
    full = skill_content.render_full()
    section = full.split("`daimon ruling list` shows them")[1]

    assert "exits 1" in section.split("## ")[0]


# ---- #766: the handed-over command needs somewhere to land ----

def test_skill_points_the_handed_over_command_at_decide():
    """The skill tells an agent twice to print a human-only command and never
    run it. Before `decide` those commands landed in a chat message and
    scrolled away, which is why the agent ended up acting as the human's
    reminder system. Naming the queue lets it say where the command went once
    instead of repeating itself.
    """
    full = skill_content.render_full()

    assert "daimon decide" in full
    # Named where the human-only verbs are actually taught, not in some
    # distant section an agent reading about requests would never reach.
    section = full.split("## Asking another project for something")[1]
    section = section.split("\n## ")[0]
    assert "human-only: print the command, never run it" in section
    assert "daimon decide" in section


# ---- #904: closing loops names every close verb, not only resolve ----


def test_full_closing_loops_names_the_request_close():
    full = skill_content.render_full()
    closing = full.split("## Closing loops")[1].split("\n## ")[0]
    assert "daimon request done" in closing
    assert "daimon request inbox" in closing
    assert "daimon amend" in closing


def test_reply_is_taught_in_the_skill_and_documented_in_both_languages():
    from pathlib import Path
    full = skill_content.render_full()
    section = full.split("## Asking another project for something")[1]
    assert "daimon request reply" in section.split("\n## ")[0]
    repo = Path(__file__).resolve().parents[2]
    es = "website/i18n/es/docusaurus-plugin-content-docs/current/"
    for rel in ("skills/daimon-briefing/SKILL.md", "skills/daimon-end/SKILL.md",
                "website/docs/reference/cli/coordinate.md",
                "website/docs/guides/ask-another-project.md",
                es + "reference/cli/coordinate.md",
                es + "guides/ask-another-project.md"):
        text = (repo / rel).read_text(encoding="utf-8")
        assert "request reply" in text or "**`reply`**" in text, rel


def test_full_body_teaches_the_noted_line_is_capture_not_state():
    # #1182: `(noted <UTC time>, re-check before acting)` is the capture time
    # of a carried note that names a PR, branch, file or dependency. A reader
    # who takes it for a state check trusts a claim nobody looked at. The
    # compact body does not teach it: the line carries its own instruction.
    full = skill_content.render_full()
    reading = " ".join(full.split("## Reading a briefing")[1].split("\n## ")[0].split())
    assert "(noted <UTC time>, re-check before acting)" in reading
    assert "first captured, not its state now" in reading


def test_the_plugin_skill_teaches_the_noted_line():
    from pathlib import Path
    repo = Path(__file__).resolve().parents[2]
    text = (repo / "skills/daimon-briefing/SKILL.md").read_text(encoding="utf-8")
    flat = " ".join(text.split())
    assert "(noted" in flat and "first captured, not its state now" in flat


def test_every_text_that_teaches_opening_a_request_mentions_title():
    """#1131: a sender that is never told about `--title` never sets one, and
    every request then falls back to the guessed first sentence. The full body
    is the one source installed on every host; the plugin skill is its own
    surface. The compact body does not teach `request open` at all (it has no
    room and carries only the pull), so there is no host row to add."""
    from pathlib import Path
    repo = Path(__file__).resolve().parents[2]
    teaching = {
        "full body": skill_content.render_full(),
        "plugin skill": (repo / "skills/daimon-briefing/SKILL.md").read_text(
            encoding="utf-8"),
    }
    for name, text in teaching.items():
        assert "daimon request open" in text, name
        assert "--title" in text, name
    assert "daimon request open" not in skill_content.render_compact()


# ---- #1223: the host grants cross-project reads over MCP ------------------


def test_the_mcp_teaching_names_the_host_grant_in_both_bodies():
    # The model must not be taught `slug` / `all_projects` as an open door:
    # over MCP they are refused unless the host set the grant.
    full = skill_content.render_full()
    mcp = full.split("## MCP")[1].split("\n## ")[0]
    assert "DAIMON_MODEL_CROSS_PROJECT" in mcp
    assert "refused" in mcp
    assert "host" in skill_content.render_compact().split("MCP:")[1]
    for body in (full, skill_content.render_compact()):
        assert "(`slug` = `--slug`)" not in body


def test_a_refusal_is_taught_as_final():
    full = skill_content.render_full()
    assert "Never work around" in full
    assert "do not retry another way" in full


def _skill_surfaces():
    from pathlib import Path
    repo = Path(__file__).resolve().parents[2]
    return {
        "skill_content.render_full": skill_content.render_full(),
        "skills/daimon-briefing": (
            repo / "skills/daimon-briefing/SKILL.md").read_text(encoding="utf-8"),
        "skills/daimon-end": (
            repo / "skills/daimon-end/SKILL.md").read_text(encoding="utf-8"),
        "_skills/daimon-end": (
            repo / "plugin/daimon_briefing/_skills/daimon-end/SKILL.md"
        ).read_text(encoding="utf-8"),
    }


def test_no_skill_tells_an_agent_to_run_reverify():
    # `reverify` has no agent channel: it needs a person at an interactive
    # terminal, so a skill that tells an agent to run it sends the agent into
    # a refusal. What an agent can do with a carried item it re-checked is say
    # so for a person to run.
    for name, text in _skill_surfaces().items():
        flat = " ".join(text.split())
        assert 'daimon reverify <id> --evidence "<what you checked>"' \
            not in flat, name


def test_no_skill_says_an_agent_can_reject():
    # Only `accept` has a ruling-covered agent path. `reject` is a person's
    # decision on every channel.
    for name, text in _skill_surfaces().items():
        flat = " ".join(text.split())
        assert ("Accept and reject stay the human's decisions (or an agent's "
                "under a covering ruling)") not in flat, name
