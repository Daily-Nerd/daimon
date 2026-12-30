"""Transcript -> cognitive checkpoint (D-010 prompt; chunked armC for long sessions).

Two entry points:
  serialize_strict() — raises a named SerializeError subclass on failure, so
    callers (CLI, logs) can say WHAT failed instead of a conflated guess.
  serialize()        — never-raise wrapper returning None (the hermes hook
    contract). Same behavior as Slice 1.

Transcripts whose rendered text exceeds DAIMON_CHUNK_LINES go through chunked
multi-pass extraction (per-chunk D-007 serialize -> 01c merge), the armC
pipeline from the D-007 probe: single-pass recall fell off a cliff ~1,400
lines; chunking lifted long-session recall ~55% -> ~93% in probe runs.
"""

import hashlib
import json
import logging
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextvars import Context, copy_context
from functools import wraps
from typing import Callable, Iterable, Iterator, ParamSpec, TypeVar

from . import (config, configure, fence, ledger, schema)
from .serialize import field_table, tool_context
from .serialize import llm
# The names this module calls. A sibling reads `_render_transcript`,
# `extraction_messages` and `stripped_transcript` from here (pinned by
# test_consumer_imports), and `iter_items` is public here: the same objects.
from .serialize.grounding import (
    _render_transcript, derive_stated_by, extraction_messages,
    ground_outcomes, iter_items, message_id_map, message_speakers_by_id,
    note_speaker_lines, sanitize_importance, sanitize_scene,
    sanitize_source_ids, signal_message_ids, validation_reason,
    verify_quotes)
from .serialize.grounding import stripped_transcript as stripped_transcript
from .store import chunk_cache
# Re-exported: `serializer.purge_chunk_cache` is the public name (#422); the
# directory and its purge live in `store.chunk_cache`, which imports none of
# the pipeline.
from .store.chunk_cache import purge_chunk_cache as purge_chunk_cache

# No handlers/basicConfig here — the library stays silent unless the caller
# configures logging. Multi-hour serialize runs need this heartbeat to be killable.
log = logging.getLogger(__name__)


_TaskArg = TypeVar("_TaskArg")
_TaskResult = TypeVar("_TaskResult")


def _run_in_context(
        task: tuple[Context, Callable[[_TaskArg], _TaskResult], _TaskArg]
) -> _TaskResult:
    context, function, argument = task
    return context.run(function, argument)


def _map_in_context(pool: ThreadPoolExecutor,
                    function: Callable[[_TaskArg], _TaskResult],
                    arguments: Iterable[_TaskArg]) -> Iterator[_TaskResult]:
    tasks = ((copy_context(), function, argument) for argument in arguments)
    return pool.map(_run_in_context, tasks)


# The old name, the same value: sibling projects and research scripts read
# `serializer.PROMPT_VERSION`. Production code reads `schema.CHECKPOINT_FORMAT`
# at call time, so a patch on this alias would be dead (test_patch_targets_have_one_home
# fails it); patch `schema.CHECKPOINT_FORMAT` instead.
PROMPT_VERSION = schema.CHECKPOINT_FORMAT

# #367: the chunk-cache rotation lever, deliberately SEPARATE from
# PROMPT_VERSION. Bump ONLY when extraction semantics change — the output
# contract, or what a chunk pass extracts (a D-016-grade change like #359's
# rule 20 warrants a bump; a wording clarification does not). PROMPT_VERSION
# keeps versioning the checkpoint format; this keeps the #48 cache warm
# across prompt edits that don't change what gets extracted.
# 1 -> 2 (#416): rule 21 changes which span extraction selects for a quote
# (it now prefers one that keeps a stated temporal span) — that is what a
# chunk pass extracts, so the cache must rotate. Serving a pre-#416 cached
# extraction that dropped the date would poison the later citable-date
# re-measurement the whole change exists to make honest.
# 2 -> 3 (#527): rule 22 adds the `because` field to decisions — a new
# extraction target, so a cached pre-#527 chunk would silently produce
# because-less decisions forever. First bump since the #514 checkpoint
# stamp shipped, so the corpus generation split is finally visible.
EXTRACTION_VERSION = 3


class SerializeError(Exception):
    """Base for named serialization failures. str(e) is log/CLI-ready.

    `served_models` (#1255) is the sorted distinct models the run's backends
    named before it failed, set once by serialize_strict's scope; empty when
    none answered, which a too-short skip never reaches.

    `cause` (#1440) is the stable code of WHY, when the failure has one a host
    can act on; None for every failure that does not. The result line, the
    ledger fold and `SerializeRow.cause` all carry it from here."""

    cause: str | None = None

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.served_models: list[str] = []


class TooShortError(SerializeError):
    """A session with nothing to serialize: a skip, never a failure. `code`
    (#1494) is the stable skip code the ledger line and `SerializeRow.skip`
    carry; each subclass names its own."""

    code = "too-short"


class EmptyTranscript(TooShortError):
    """A transcript with no rows at all (#1292): a skip with its own code,
    `empty-transcript`, never worded as a short session. A `TooShortError` so
    every door that already treats that as a skip does the same here."""

    code = "empty-transcript"


class NoConversation(TooShortError):
    """A transcript whose every row was excluded on purpose (#1292): host
    bookkeeping, a sub-agent exchange, an injection. Nothing was lost, there
    was no conversation to read, so it is a skip with its own code,
    `no-conversation`, never an error `heal` would retry for nothing."""

    code = "no-conversation"


class NotATranscript(TooShortError):
    """A file that is not a session transcript at all (#1362): another tool's
    log in the host's project folder, by `session_transcript`'s one rule. A
    skip with its own code, `not-a-transcript`: the answer is final, so it is
    never an error `heal` would retry and never a failure `status` counts."""

    code = "not-a-transcript"


class UnreadableTranscript(SerializeError):
    """A transcript with rows and no admitted conversation (#1292): the
    loader could not read the file, which is a failure to repair and not a
    short session. A `SerializeError`, so the CLI door writes an `error:`
    line that `status` counts and `heal` retries."""


class LLMCallError(SerializeError):
    pass


class LLMAuthError(LLMCallError):
    """The backend's credential was rejected (#1440). Never parse-retried and
    never handed to a rescue: neither can fix a credential."""

    cause = "auth"


class LLMHostPresetError(LLMAuthError):
    """Host mode refused to run the command preset: the declaration is
    incomplete or what is on disk is not what the host declared. Not a
    credential failure, so it has its own cause; still never parse-retried and
    never handed to a rescue."""

    cause = "host-preset"


class PromptTooLargeError(LLMCallError):
    """A prompt the configured backend chain cannot serve (#1220). Raised
    BEFORE any backend runs, naming the call and the setting to change."""


class OutputParseError(SerializeError):
    """One model output no call could use. `what` is the call's label (the
    same text the message carries), so a caller that drops the call can
    record which one without parsing the message."""

    def __init__(self, message: str, what: str | None = None):
        super().__init__(message)
        self.what = what


class SchemaValidationError(SerializeError):
    pass

# Adapted from research/experiments/track-a/prompts/01b-serialize-d007.md (D-008),
# minus emotional_valence (dropped in D-010, #101).
# Schema note: "worker_queue" is the deliberate Level-0 initiative placeholder —
# captured by the serializer but intentionally unrendered by the briefing (#101).
SERIALIZE_SYS = """You are ending a work session and must serialize your cognitive state into a strict JSON checkpoint, so a future session can resume.

Output ONLY valid JSON conforming to the schema below. No prose before or after.

RULES — follow every one exactly; this is the point of the exercise:

1. Extract only what the transcript supports. Do NOT invent open questions, decisions, beliefs, or facts not actually present.

2. For every item, set `trust`:
   - "verbatim" -> directly supported by an explicit statement. You MUST copy the exact `quote` from the transcript (see rule 17: QUOTE DISCIPLINE).
   - "inferred" -> you are paraphrasing or synthesizing. Leave `quote` empty.
   Prefer "verbatim" wherever an explicit statement exists.

3. open_questions = things left genuinely unresolved at end. recent_decisions = explicit choices made.
   Be exhaustive on BOTH — they are load-bearing.

4. strong_beliefs / uncertainties = stated positions and stated doubts. Do NOT extract hedges, hypotheticals, sarcasm, or thinking-aloud as beliefs.

5. If unsure whether something belongs, leave it out. Omission is safer than fabrication.

--- D-007 EXTRACTION TARGETS ---

6. ASSISTANT-SIDE FIXES & DIAGNOSES: When the assistant diagnosed a bug, root-caused a failure, or
   applied a fix, extract these as recent_decisions and/or beliefs — even if the USER never explicitly
   stated them. Label clearly: use the prefix "[Fix]" or "[Diagnosis]" in the text.
   Include: what was broken, what the root cause was, and what fix was applied.
   Quote the most direct statement from the transcript (the AI's own diagnosis line if present).

7. IMPLEMENTATION-LEVEL DECISIONS: Extract decisions that were made DURING implementation —
   function names, data structures chosen, algorithmic approaches, library choices, test strategy.
   These appear in assistant turns, not just user-stated choices. Include them in recent_decisions.

8. OPEN END-OF-SESSION QUESTIONS & LOOSE THREADS: Beyond explicit user questions, scan for:
   - Things the assistant said it would do "next" or "after"
   - Verifications that did not happen
   - Optional follow-ups explicitly flagged
   - Anything left ambiguous or deferred to the next session
   Add these to open_questions with trust="verbatim" if quoted, "inferred" if synthesized.

9. PRESERVE D-006 EXTRACTIVE PINNING: For every decision, fix, and open question that has a
    direct quote, you MUST set trust="verbatim" and include that exact quote in the `quote` field.
    Never paraphrase when a direct quote exists.

10. EXTERNAL-STATE FLAG: For any open_question whose answer could have changed OUTSIDE this
    session (a PR the user said they'd merge, a deploy, a file edited elsewhere, an action the
    user took in another tool), add `"external_state": true` to that item. This marks facts the
    next session MUST verify before trusting.

11. FINAL-STATE RESOLUTION: Classify every item by its LAST state in the transcript, not its first. If something raised as an open question earlier is explicitly answered or chosen later — INCLUDING by a terse user ratification ("yes", "go with X", "do it", "sounds good") that covers one or more proposals — record it as a recent_decision, NOT an open_question. Do NOT invent a resolution: promote to a decision only when the transcript explicitly settles it; if it was merely discussed and left hanging, it stays an open_question.

12. DISTINCT ITEMS — DO NOT MERGE: Two decisions, or two uncertainties, that differ in substance are SEPARATE items even when they share a topic. One dropped product idea is not another dropped product idea; a platform you skipped is not an unresolved API-approval for that platform. Extract each distinct choice or doubt as its own item; never collapse several into one summary line.

13. EXACT QUANTITIES & IDENTIFIERS: Copy counts, file ranges, version numbers, commit hashes, ports, and identifiers EXACTLY as the transcript states them (17 files / docs 01-17 / commit 2e1d78b / port 6638 — never "about 15" or "several"). Never round, approximate, or drop a precise quantity the transcript states.

14. IMPORTANCE: score every item's `importance` as an integer 1-10 — how load-bearing it is for
    resuming this work. 1-3 = minor detail, safely forgettable; 4-6 = useful context; 7-8 = changes
    what the next session does; 9-10 = architectural or hard to reverse. Score by CONSEQUENCE,
    not by how recently it was said.

15. TRANSCRIPT LANGUAGE: write every item's `text` in the same language as the transcript
    (a Spanish session produces Spanish items). Never translate quotes — a `quote` is always
    the exact original wording. Schema keys and structure stay in English as shown.

16. SUPERSESSION LINKS (conservative): when a recent_decision explicitly REPLACES a prior
    decision — signaled by explicit replacement language such as "instead of", "replaces", or
    "we changed from X to Y" — attach `"links": [{"type": "supersedes", "target": "<the OLD
    decision, named as specifically as this transcript allows>"}]` to that item. The target is
    matched against the old decision's stored text by word overlap, so name it with the exact
    nouns the transcript uses for it (subject + object + qualifiers, e.g. "use Tutorials Dojo
    practice exam sets for week 9", not "Tutorials Dojo purchase plan") — never invent summary
    words the transcript does not contain, and never compress it below the words needed to pick
    it out. NEVER attach a supersedes link from topic overlap or similarity alone; the
    replacement must be stated explicitly, not guessed. Omit `links` entirely when no such
    replacement applies — do not emit an empty array.

17. QUOTE DISCIPLINE: a verbatim `quote` is a COPY-PASTE of ONE contiguous transcript span.
    Copy the characters exactly — punctuation, quotation marks, apostrophes, word for word.
    Never substitute quote characters, never add or drop a word, never reflow a list into
    prose. To skip content inside a quote you MUST mark the gap with `...` — an unmarked gap
    fails verification and the item loses verbatim status. Never stitch text from different
    speakers or turns into one quote, and never add scaffolding such as "User:" or "A:"
    labels inside a quote. If you cannot copy the exact characters of a contiguous span
    (or spans joined by `...`), use trust="inferred" with an empty quote instead —
    a correct inferred beats a downgraded verbatim.

18. EXTERNAL ARTIFACT IDENTIFIERS: when an item references an external artifact — a repo,
    issue, PR, package, ticket, deploy target — include that artifact's MOST SPECIFIC identifier
    stated anywhere in the transcript in the item's `text`: repo slug (owner/name), issue/PR as
    owner/name#123 or its full URL, package name with version, ticket key. "File issue #5
    upstream" is half a pointer — a future session cannot resolve which repo it means; "file
    issue #5 in acme/widget-lib" is whole. The identifier may come from a DIFFERENT part of the
    transcript than the sentence you are extracting (the quote rules still apply to `quote`;
    this rule is about `text`). Never invent an identifier the transcript does not contain;
    if only a vague name was ever stated, keep the vague name.

19. SOURCE MESSAGE IDS: transcript messages may be prefixed with a bracketed marker such as
    [m12] identifying that message. For every trust="verbatim" item, add
    "source_message_ids": ["m12"] — the marker id(s) of the exact message(s) the `quote` was
    copied from, normally exactly one. Copy the id from the marker exactly, without the
    brackets. Item shapes gain this one optional key; inferred items carry it only in the
    rule-20 outcome-signal case. If the transcript shows no [mN] markers, or you cannot tell
    exactly which message the quote came from, omit the field entirely — never guess or
    invent an id.

20. OUTCOME GROUNDING: messages rendered as "tool:" (or "tool (error):") are TOOL RESULTS —
    command output, exit status, test runs — evidence, not conversation. When an item's claim
    asserts a concrete OUTCOME (something succeeded or failed, was merged, deployed,
    released, tests passed or went green, a build completed), and a tool-result message in
    this transcript actually SHOWS that outcome happening, add that message's [mN] marker id
    to the item's "source_message_ids" — alongside the quote's own marker for verbatim items
    (keep both). This is the one case where an inferred item carries "source_message_ids".
    Cite only a tool-result message that genuinely evidences the outcome; never copy tool
    output into `text` or `quote` because of this rule. If no tool-result message evidences
    the outcome, add nothing — the absence is itself a signal.

21. TEMPORAL SPANS: when the transcript states a date, time, or interval that is relevant
    to an item — when something happened, is due, or holds true (e.g. "on 2026-08-14", "by
    Friday", "from March to June", "during the Q3 freeze") — PREFER a contiguous quote span
    that KEEPS that temporal detail over an equally-valid span that drops it. The chosen span
    must still obey rule 17: a real, contiguous, verifiable copy-paste — never widen a span
    past what verifies just to reach a date, and never invent, normalize, or infer a date the
    transcript does not state. Add nothing when no temporal detail is present; this rule only
    stops you from discarding one that is.

22. THE BECAUSE CLAUSE (D-018): when the transcript STATES the reasoning behind a decision
    ("chose X because Y", "X — the alternative would have Z"), put ONE short clause of that
    stated reasoning in the decision's `because` field. Reasoning only, not a restatement of
    the decision. If the transcript states no reasoning, OMIT the field entirely — a decision
    without a stated why must arrive without one, never with an invented one. Same honesty
    bar as rule 1.

Schema shape:
{
  "session_id": "<id>",
  "working_context": {
    "active_topic": {"text": "", "trust": "", "quote": "", "importance": 0},
    "open_questions": [{"text": "", "trust": "", "quote": "", "external_state": false, "importance": 0}],
    "recent_decisions": [{"text": "", "trust": "", "quote": "", "because": "", "importance": 0, "links": [{"type": "", "target": ""}]}]
  },
  "epistemic_snapshot": {
    "strong_beliefs": [{"text": "", "trust": "", "quote": "", "importance": 0}],
    "uncertainties": [{"text": "", "trust": "", "quote": "", "importance": 0}],
    "contradictions_flagged": []
  },
  "worker_queue": []
}"""

# ---- #317: scene traces (opt-in experiment, DAIMON_SCENE_TRACES) ----
#
# Appended to BOTH system prompts when the flag is on; with the flag off the
# prompts are byte-identical to the constants above (pinned by test — the
# experiment must cost nothing until the LongMemEval harness says it earns
# its bytes). Length cap bounds checkpoint growth; sanitize_scene enforces it
# on whatever the model actually emits, flag or no flag.
_SCENE_MAX_CHARS = 500

_SCENE_SERIALIZE_ADDENDUM = """

SCENE TRACES (optional field): every item MAY additionally carry a "scene" field —
one or two sentences of episodic context: when in the session the item arose, what
triggered it, and what it replaced or corrected. Narrative only, drawn from the
transcript — never introduce a fact, name, or number that the transcript does not
contain. "scene" never affects trust: it is always inferred narrative, and the
rules for `text` and `quote` are unchanged. Item shapes gain one key:
{"text": "", "trust": "", "quote": "", "scene": "", "importance": 0}"""

_SCENE_MERGE_ADDENDUM = """

SCENE TRACES: items may carry an optional "scene" field (episodic context). When
merging duplicates, keep the fuller "scene"; never invent one for an item that has
none, and never let a "scene" override the text/quote/trust rules above."""


def _serialize_sys() -> str:
    if config.scene_traces_enabled():
        return SERIALIZE_SYS + _SCENE_SERIALIZE_ADDENDUM
    return SERIALIZE_SYS


def _chunk_tail_contract(system: str | None = None) -> str:
    """The output contract, repeated AFTER the transcript text (#664).

    Used by all three extraction call sites — chunked, escalated, and
    single-pass. There is no cliff at DAIMON_CHUNK_LINES: a 1,199-line
    transcript leaves the same tens-of-KB gap between the contract and the end
    of the prompt as a chunk does.

    `system` is the contract THIS call is running under — escalation passes
    each carry their own perspective, and a pass reminded of the default
    contract would be told to extract something other than what its system
    prompt asked for. Defaults to the ordinary D-007 extraction contract.

    A chunk prompt puts the contract at the head and then tens of KB of
    transcript, so the last thing the model reads is somebody else's finished
    conversation — and it continues that conversation instead of extracting
    from it. The failing responses were not refusals or truncations: they were
    substantial, well-formed status lines in the transcript's own voice
    ("✅ All 3 agents complete."), 1,085-4,471 output tokens of the wrong shape.

    Measured on the real transcript that produced #664, 5 samples per arm over
    one chunk, varying ONLY where the contract sits:

        contract at the prompt head (shipped behavior)   0/5 parsed
        contract as a genuine system role (--system-prompt) 0/5 parsed
        contract restated after the chunk text           5/5 parsed

    So POSITION is the operative variable, not role — elevating the contract to
    a real system message does not help (0 of 6 counting the earlier single
    run), and repeating it last does (6 of 6). Do not "simplify" this into a
    one-line reminder: _call_and_parse's terse retry note already sits in this
    position and lost 3 of 3 in the field. The tested intervention is the
    anti-continuation instruction AND the full contract together; which half
    carries the weight was not isolated.

    Cost: this repeats the system prompt once per chunk call, after the
    variable chunk text, so it is not prefix-cacheable. That is the price of
    the only placement measured to work.
    """
    return (
        "\n\n"
        "The data ended at its end line above. Now perform the extraction described in the SYSTEM section above. "
        "Do NOT continue the conversation. Do NOT reply as the assistant in "
        "that transcript. Your entire response must be the single JSON object "
        "for this chunk, starting with { and nothing before it.\n\n"
        "Restated contract:\n" + (system if system is not None else _serialize_sys())
    )


def _merge_sys() -> str:
    if config.scene_traces_enabled():
        return MERGE_SYS + _SCENE_MERGE_ADDENDUM
    return MERGE_SYS


# Adapted from research/experiments/track-a/prompts/01c-merge-checkpoints.md (armC),
# with two additions over the probe version: rule 9 (Q-STALE latest-state
# preference, findings/03) and external_state preservation (rule 3 + schema),
# minus emotional_valence (dropped in D-010, #101).
# Schema note: "worker_queue" is the deliberate Level-0 initiative placeholder —
# captured by the serializer but intentionally unrendered by the briefing (#101).
MERGE_SYS = """You are merging multiple partial cognitive-state checkpoints produced by chunk-by-chunk serialization of a long session transcript into one final checkpoint.

Output ONLY valid JSON conforming to the schema below. No prose before or after.

MERGE RULES — follow every one exactly:

1. UNION all items across all partial checkpoints. If an item appears in multiple chunks (possibly
   with slightly different wording due to chunked context), keep ONE canonical version — prefer the
   one with trust="verbatim" and a non-empty quote; otherwise prefer the fuller/more specific text.

2. DEDUPLICATE: two items are the same if they refer to the same real-world fact, decision, fix,
   or question. Minor wording differences do NOT make them distinct. Keep one. However, items that differ in SUBSTANCE — different decisions, or different uncertainties, even on the same topic — are NOT duplicates; keep them ALL. Only merge items that assert the same fact.

3. PRESERVE VERBATIM PINS (D-006): if any partial checkpoint has trust="verbatim" with a quote for
   an item, the merged output MUST also set trust="verbatim" and carry that exact quote. Never
   downgrade a verbatim item to inferred during merging. Likewise preserve any
   "external_state": true flag — it marks facts the next session must verify before trusting.

4. CHRONOLOGY: for recent_decisions and worker_queue, order items in the sequence they were made /
   appeared in the session (earliest chunk's items first). This is your best approximation; do NOT
   invent an order.

5. active_topic: pick from the LAST chunk's active_topic — it reflects where the session ended.
   If ambiguous, synthesize a brief inferred summary marked trust="inferred".

6. Do NOT invent items. If something appears only in one chunk, include it as-is. Do NOT discard
   items just because they appear in only one chunk.

7. contradictions_flagged: union across all chunks. If two chunks flag the same contradiction,
   deduplicate (keep one).

8. Output a single JSON object. No explanatory prose, no markdown fences — raw JSON only.

9. SUPERSESSION (staleness): when two partial checkpoints describe the SAME evolving fact at
    different points in the session — a number that was re-measured, a decision that was revised,
    a result that was corrected — keep ONLY the LATEST state (the one from the later chunk), and
    pin the LATEST quote. Do NOT keep the earlier value as a separate item, and do NOT pin an
    early quote to a fact whose final state changed. If the evolution itself matters, note it
    inside the surviving item's text ("X, revised from Y").

10. FINAL-STATE RECONCILIATION ACROSS CHUNKS: If a later partial's recent_decision or belief explicitly answers or supersedes an earlier partial's open_question on the same matter, DROP the open_question and keep the decision. Never the reverse — a later open_question does NOT un-settle an earlier decision unless the transcript explicitly reopened it.

11. IMPORTANCE: carry each item's integer `importance` (1-10) into the merged output. When
    deduplicating, keep the canonical item's score; if the duplicates' scores differ, keep the
    HIGHEST — under-weighting a load-bearing item costs more than over-weighting a minor one.

12. TRANSCRIPT LANGUAGE: keep every item's `text` in the same language as the transcript —
    merging must not translate items (a Spanish session stays Spanish). Never translate quotes;
    a `quote` is always the exact original wording. Schema keys and structure stay in English.

13. LINKS PRESERVATION: preserve every item's `links` array verbatim — never drop, alter, or
    invent a link entry. When deduplicating two items into one canonical item, the merged
    item's `links` is the union of both items' links (dedupe identical {type, target} pairs)
    so neither side's links are lost.

14. SOURCE MESSAGE IDS: an item's optional "source_message_ids" array travels WITH its quote:
    the canonical item keeps the ids of the version whose quote it keeps. Never invent ids,
    never alter them, and never move them onto an item with a different quote. Preserve them
    like `links` — dropping them loses provenance. Ids may ALSO point at tool-result
    messages that evidence an outcome claim (these can appear on inferred items too):
    preserve those on the canonical item exactly the same way, even when it has no quote.

15. TEMPORAL SPANS: when two versions of the same item differ only in whether the quote keeps
    a date, time, or interval, keep the version whose quote PRESERVES that temporal detail — it
    is the more specific quote. Never invent, alter, or normalize a date while merging; this
    rule only prevents dropping a temporal detail a chunk already captured.

- BECAUSE clauses (D-018): when partial checkpoints hold the same decision and one carries a
  `because`, keep it. Never merge two reasons into a new sentence and never invent one for a
  decision that arrived without.

Schema shape:
{
  "session_id": "<id>",
  "working_context": {
    "active_topic": {"text": "", "trust": "", "quote": "", "importance": 0},
    "open_questions": [{"text": "", "trust": "", "quote": "", "external_state": false, "importance": 0}],
    "recent_decisions": [{"text": "", "trust": "", "quote": "", "because": "", "importance": 0, "links": [{"type": "", "target": ""}]}]
  },
  "epistemic_snapshot": {
    "strong_beliefs": [{"text": "", "trust": "", "quote": "", "importance": 0}],
    "uncertainties": [{"text": "", "trust": "", "quote": "", "importance": 0}],
    "contradictions_flagged": []
  },
  "worker_queue": []
}"""

# ---- #360: perspective-diverse escalation (heal-path only) ----
#
# The default serialize is deliberately ONE shape: chunk fan-out under one
# prompt, one merge pass. When it fails, heal used to retry that same shape —
# same perspective, same blind spots, just again (now with cached chunks,
# #48). Escalation is the heal tier: N extraction passes over the same
# transcript from DISTINCT perspectives (stage 1), combined by the ordinary
# merge pass (stage 2). The merge model is a PRODUCER, never a verifier
# (scar #10): everything still crosses the existing deterministic gates —
# sanitize_source_ids, verify_quotes, ground_outcomes, redaction downstream —
# byte-for-byte unchanged.
#
# Each addendum is APPENDED to the full base prompt (composing with the #317
# scene appendix), so every extraction rule — quote discipline, source
# message ids, outcome grounding — stays in force in every pass. Triggered
# only via serialize_strict(escalate=True), which only cli's heal path passes
# (behind DAIMON_HEAL_ESCALATION): token cost scales with failure, never with
# usage.

ESCALATION_PERSPECTIVES = (
    ("decisions-and-outcomes", """

EXTRACTION PERSPECTIVE — DECISIONS AND OUTCOMES: this pass is one of several
independent passes over the same transcript, each reading from a different
angle; other passes cover open questions and artifacts in depth. YOUR angle:
be EXHAUSTIVE on recent_decisions — explicit user choices, terse
ratifications, [Fix]/[Diagnosis] items, implementation-level decisions — and
on claims that assert an outcome (succeeded, failed, merged, deployed, tests
green), each with its tool-result evidence cited per rule 20. Still populate
every schema section (the shape is mandatory) and extract items outside your
angle when they are clearly load-bearing, but spend your effort here. Every
rule above stays in force."""),
    ("open-loops-and-questions", """

EXTRACTION PERSPECTIVE — OPEN LOOPS AND QUESTIONS: this pass is one of
several independent passes over the same transcript, each reading from a
different angle; other passes cover decisions and artifacts in depth. YOUR
angle: be EXHAUSTIVE on open_questions and uncertainties — things left
genuinely unresolved, work the assistant said it would do "next" or "after",
verifications that never happened, optional follow-ups explicitly flagged,
stated doubts, and anything whose answer may have changed outside the session
(mark external_state per rule 10). Still populate every schema section (the
shape is mandatory) and extract items outside your angle when they are
clearly load-bearing, but spend your effort here. Every rule above stays in
force."""),
    ("artifacts-and-identifiers", """

EXTRACTION PERSPECTIVE — ARTIFACTS AND IDENTIFIERS: this pass is one of
several independent passes over the same transcript, each reading from a
different angle; other passes cover decisions and open questions in depth.
YOUR angle: be EXHAUSTIVE about concrete artifacts and their EXACT
identifiers — repos as owner/name, issues/PRs as owner/name#123 or full
URLs, file paths, function and symbol names, commit hashes, version numbers,
package names with versions, ports, counts and ranges — copied exactly per
rules 13 and 18 and attached to the items they belong to. Never invent an
identifier the transcript does not contain. Still populate every schema
section (the shape is mandatory) and extract items outside your angle when
they are clearly load-bearing, but spend your effort here. Every rule above
stays in force."""),
)


def escalation_systems() -> list[tuple[str, str]]:
    """(name, full system prompt) per perspective — the base serialize prompt
    (scene appendix included when flagged) plus that perspective's addendum,
    so escalation composes with #317 instead of forking it."""
    base = _serialize_sys()
    return [(name, base + addendum) for name, addendum in ESCALATION_PERSPECTIVES]


_TRUST_CLASSES = {"verbatim", "inferred"}


def chunk_transcript(text: str, chunk_lines: int, overlap_lines: int) -> list[str]:
    """Split rendered transcript text into overlapping line-based chunks.

    Same scheme as the D-007 probe's armC: fixed-size line windows stepping by
    (chunk_lines - overlap_lines), so consecutive chunks share overlap_lines of
    context and no decision falls in a blind spot at a boundary.
    """
    lines = text.splitlines()
    if len(lines) <= chunk_lines:
        return [text]
    chunks = []
    step = max(1, chunk_lines - overlap_lines)
    for i in range(0, len(lines), step):
        end = min(i + chunk_lines, len(lines))
        chunks.append("\n".join(lines[i:end]))
        if end >= len(lines):
            break
    return chunks


def merge_call_groups(n_partials: int, k: int):
    """Per merge level, how many groups cost a model call when `n_partials`
    fold `k` at a time: the partials are grouped in consecutive runs of
    `k`, every group of two or more is one call, and the trailing singleton
    (when `m % k == 1`) passes through free. The one statement of the merge
    tree's shape: `_plan_waves` sizes the deadline from it (#314) and
    `merge_calls` counts the plan `daimon import` prints from it (#1236),
    so neither can drift from the other. The #1220 budget rule can shrink a
    group below `k` on a chain with a tight prompt limit, which adds levels
    beyond this; that is why the import plan says "about"."""
    m = n_partials
    while m > 1:
        n_groups = (m + k - 1) // k
        yield n_groups - (1 if m % k == 1 else 0)
        m = n_groups


def merge_calls(n_partials: int, k: int) -> int:
    """The model calls `_merge_partials` makes to fold `n_partials` into one,
    summed over `merge_call_groups`."""
    return sum(merge_call_groups(n_partials, k))


def planned_calls(messages) -> int:
    """About how many model calls a serialize of `messages` makes when every
    call succeeds (#1236): one per chunk of the rendered transcript plus the
    merge calls that fold the chunks. Renders the same text and reads the
    same knobs `serialize_strict` does, so the count `daimon import` prints
    before any spend is the pipeline's own shape, not a second estimate. It
    is a plan, not the spend: a validation resample (#118) reruns every
    chunk and merge, a parse retry repeats a call, a rescue on the fallback
    backend (#475) adds the fallback's own call, and a chunk-cache hit (#48)
    removes one. The spend is `llm.capture_cost()["calls"]`, stamped on the
    checkpoint after the run."""
    text = _render_transcript(extraction_messages(messages))
    n = len(chunk_transcript(text, config.chunk_lines(), config.chunk_overlap()))
    return n + merge_calls(n, config.merge_group_size())


# Room every request leaves for the retry marker _call_and_parse appends on a
# second attempt. One rule for every call path: a request is judged on its
# pristine size PLUS this headroom, so what fits on attempt 1 still fits on
# attempt 2 (the marker is a sentence and a short error, far below this).
_RETRY_HEADROOM_BYTES = 1024


def _fits(messages, limit: int | None) -> bool:
    return limit is None or llm.prompt_bytes(messages) + _RETRY_HEADROOM_BYTES <= limit


def _check_prompt_limits(messages, what: str) -> bool:
    """Gate one call on llm's two limits (#1220). Returns whether the rescue
    can serve it.

    - Over the PRIMARY's limit (hard): nothing that runs first can take the
      prompt, so the call fails here, before any backend, named.
    - Over the RESCUE's limit only: the primary can still serve it. The call
      runs without a rescue, said once here, and the caller must not exec a
      rescue that is certain to refuse."""
    hard = llm.primary_prompt_limit()
    if hard is not None and not _fits(messages, hard["limit"]):
        raise PromptTooLargeError(
            f"{what}: the prompt is {llm.prompt_bytes(messages)} bytes, over "
            f"the {hard['limit']}-byte arg-mode limit of the primary command - "
            f"set {hard['setting']} to file:<flag> or stdin")
    soft = llm.rescue_prompt_limit()
    if soft is not None and not _fits(messages, soft["limit"]):
        log.warning("%s: prompt is %d bytes, over the rescue's %d-byte arg-mode "
                    "limit; this call runs without a rescue (set %s to "
                    "file:<flag> or stdin)", what, llm.prompt_bytes(messages),
                    soft["limit"], soft["setting"])
        return False
    return True


def _call_and_parse(chat, system, user_content, deadline, what: str,
                    parse_retries: int = 1) -> dict:
    """One LLM call -> parsed JSON dict, with named failures.

    parse_retries re-calls when the response parses to nothing: reasoning
    models behind gateways intermittently return an empty or prose 200, which
    chat()'s transport retries (timeout/5xx/connection) never see. Chat
    failures are NOT retried here — chat() owns transport retries. The one
    exception is llm.EmptyOutputError (#225): the command backend's rc=0 +
    empty-stdout case is functionally the same "the backend said nothing" as
    an empty HTTP 200 body, so it gets the same cache-buster retry treatment
    instead of failing on attempt 1. Every OTHER ChatError (transport
    failures) keeps failing immediately here — those are chat()'s own retry
    domain.

    Retries are never byte-identical — not within a run, and not ACROSS runs:
    gateway response caches replay the same garbage for an identical request
    (H1 attempt 5 — LiteLLM returned the cached empty body in <1s). The retry
    marker carries the attempt number AND a per-invocation nonce, because
    attempt numbers restart every invocation: without the nonce, a re-heal's
    retries were byte-identical to the failed run's and ate the same pinned
    bad response in 0s, forever (#312).

    Attempt 1 stays pristine ON PURPOSE — no marker, no nonce. A gateway
    replaying a COMPLETED good response for the clean request is a feature:
    it is what let a deadline-killed chunked serialize recover its paid-for
    chunks and merge in 0s on the next heal (#314's partial-loss case). If
    attempt 1 replays pinned garbage instead, it costs milliseconds and the
    nonce'd attempt 2 goes to a real model.
    """
    attempts = 1 + parse_retries
    # #1220: judged once, on the pristine request, before any backend runs.
    rescue_can_serve = _check_prompt_limits(
        [{"role": "system", "content": system},
         {"role": "user", "content": user_content}], what)
    run_nonce = uuid.uuid4().hex[:12]
    # #743: the marker names WHAT failed, not just that something did — exception
    # text only (position info), never `raw` itself, which can echo request contents.
    last_error = "unknown failure"
    for attempt in range(1, attempts + 1):
        content = user_content
        if attempt > 1:
            content += (
                f"\n\n(retry attempt {attempt} [{run_nonce}] — the previous "
                f"response failed with: {last_error}; output ONLY the JSON "
                f"object, no prose, no reasoning)"
            )

        def _can_retry(_attempt=attempt):
            # A dead deadline makes a re-call pointless — fail now, named.
            return _attempt < attempts and (
                deadline is None or deadline - time.monotonic() > 0
            )

        def _try_rescue():
            """One fallback hop for a primary that returned unusable output.

            chat()'s own rescue fires only from its `except ChatError`
            branches, so it never sees a response that arrives intact and
            turns out to be prose: by then chat() has returned a string. The
            field case left a session unserializable across repeated heals
            while a configured fallback sat unused (#663).

            The fallback gets the PRISTINE user content, not the marked-up
            retry text — the retry marker apologises for a previous response
            this backend never produced, and its nonce exists to defeat a
            gateway cache the fallback does not share.

            Returns None for every "no usable checkpoint" outcome, including
            no fallback configured, so the caller keeps raising its own named
            error rather than a new one about the rescue.
            """
            if deadline is not None and deadline - time.monotonic() <= 0:
                return None
            if not rescue_can_serve:
                return None  # certain to refuse at exec; already said above
            try:
                rescued = llm.rescue_unparseable(
                    [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user_content},
                    ],
                    deadline,
                )
                parsed_rescue = llm.extract_json(rescued)
            except (llm.ChatError, json.JSONDecodeError, ValueError, TypeError):
                return None
            return parsed_rescue if field_table.partial_reason(parsed_rescue) is None else None

        request = [
            {"role": "system", "content": system},
            {"role": "user", "content": content},
        ]
        try:
            raw = chat(
                request,
                # No temperature pinned here: config.llm_temperature() governs
                # (default 0.0 for deterministic extraction; DAIMON_LLM_TEMPERATURE
                # overrides for upstreams that reject non-default values).
                deadline=deadline,
            )
        except llm.EmptyOutputError as exc:
            if _can_retry():
                last_error = "the response was empty"
                log.warning("empty output on %s (attempt %d/%d), "
                            "retrying with cache-buster", what, attempt, attempts)
                continue
            raise LLMCallError(f"LLM call failed on {what}: {type(exc).__name__}: {exc}") from exc
        except llm.HostPresetRefused as exc:
            raise LLMHostPresetError(f"LLM call failed on {what}: {type(exc).__name__}: {exc}") from exc
        except llm.ChatAuthError as exc:
            raise LLMAuthError(f"LLM call failed on {what}: {type(exc).__name__}: {exc}") from exc
        except Exception as exc:
            raise LLMCallError(f"LLM call failed on {what}: {type(exc).__name__}: {exc}") from exc

        try:
            parsed = llm.extract_json(raw)
        except (json.JSONDecodeError, ValueError, TypeError) as exc:
            if _can_retry():
                # Never log `raw` — model output can echo request contents.
                last_error = f"unparseable: {exc}"
                log.warning("unparseable output on %s (attempt %d/%d), "
                            "retrying with cache-buster", what, attempt, attempts)
                continue
            rescued = _try_rescue()
            if rescued is not None:
                log.warning("rescued unparseable output on %s via the fallback "
                            "(#663)", what)
                return rescued
            raise OutputParseError(
                f"unparseable model output on {what} after {attempt} attempts: {exc}",
                what,
            ) from exc
        if not isinstance(parsed, dict):
            if _can_retry():
                last_error = "parsed to a non-object (array or scalar)"
                log.warning("unparseable output on %s (attempt %d/%d), "
                            "retrying with cache-buster", what, attempt, attempts)
                continue
            rescued = _try_rescue()
            if rescued is not None:
                log.warning("rescued non-object output on %s via the fallback "
                            "(#663)", what)
                return rescued
            raise OutputParseError(
                f"model output on {what} is not a JSON object after {attempt} attempts",
                what,
            )
        # #1218: a dict of the wrong SHAPE is unusable output exactly like
        # prose is. Same retry, same rescue (whose result went through the same
        # predicate), then a named error. Never wrapped into the envelope.
        shape = field_table.partial_reason(parsed)
        if shape is not None:
            if _can_retry():
                last_error = f"wrong shape: {shape}"
                log.warning("wrong-shape output on %s (attempt %d/%d): %s, "
                            "retrying with cache-buster",
                            what, attempt, attempts, shape)
                continue
            rescued = _try_rescue()
            if rescued is not None:
                log.warning("rescued wrong-shape output on %s via the fallback "
                            "(#663)", what)
                return rescued
            raise OutputParseError(
                f"model output on {what} has the wrong shape after "
                f"{attempt} attempts: {shape}",
                what,
            )
        return parsed
    # Unreachable while attempts >= 1, which holds for every caller: all four
    # call sites take the default parse_retries=1, and each `continue` above
    # is guarded by _can_retry(), which is false on the final attempt so that
    # attempt raises instead of looping. Stated rather than left implicit
    # (#842): the annotation promises a dict, and a function that can fall off
    # its own loop and hand back None promises something it does not keep.
    # A negative parse_retries is the only way here, and it is a caller bug,
    # so it fails loudly rather than returning None into a dict-shaped hole.
    raise LLMCallError(
        f"LLM call on {what} ran no attempts (parse_retries={parse_retries})")


def _settle_extraction(results: list, kind: str, dropped: list) -> list:
    """Split a fan-out's results into the partials that survive.

    Each extraction call (chunk or perspective pass) either returned a usable
    partial or raised OutputParseError for ITS OWN output (prose, or the
    wrong shape, #1218) after its retry and rescue. That is a fact about one
    call, so it costs that call's contribution and nothing else: the other
    calls' paid-for partials still reach the merge (q-741c17a4d3be). The
    drop is named in the log, per call, and the failed output was never
    cached, so the next heal re-asks it.

    When NOTHING survives there is no checkpoint to build, so the first
    failure is raised unchanged, in chronological order. Other failures
    (transport, deadline, prompt size) are LLMCallError and never reach
    here: they say the backend is unhealthy, not that one output was bad.

    Every drop is appended to `dropped` as `{"kind", "label"}`, the record
    serialize_strict stamps on the checkpoint (CAPTURE_DROPPED_PARTIALS)."""
    kept = [r for r in results if not isinstance(r, OutputParseError)]
    lost = [r for r in results if isinstance(r, OutputParseError)]
    if not kept:
        raise lost[0]
    for exc in lost:
        dropped.append({"kind": kind, "label": exc.what or str(exc)})
        log.warning("serialize: dropped %s, its output was unusable and the "
                    "other %d of %d %s(s) are merged without it: %s",
                    kind, len(kept), len(results), kind, exc)
    return kept


def _plan_waves(n_chunks: int, workers: int, k: int) -> int:
    """How many sequential LLM 'waves' a chunked serialize needs (#314).

    Chunks run concurrently, so n_chunks costs ceil(n/workers) waves, not n.
    Each merge level's non-singleton groups run concurrently too; singleton
    groups pass through free. This is the multiplier for the total deadline:
    DAIMON_TIMEOUT was field-derived as the floor for ONE slow call (#284),
    so a plan of W waves gets W times that budget — otherwise the merge is
    structurally guaranteed to start starved on slow gateways.

    Per-call socket timeouts stay capped at the base budget (llm.py caps each
    attempt to min(timeout, remaining)), so scaling the total never pushes a
    single request past gateway kill ceilings (scar #17: ~815s)."""
    if n_chunks <= 1:
        return 1
    w = max(1, workers)
    waves = (n_chunks + w - 1) // w
    # The merge tree's shape lives in merge_call_groups (#1236): a level with
    # only a free singleton costs no wave.
    for call_groups in merge_call_groups(n_chunks, k):
        if call_groups > 0:
            waves += (call_groups + w - 1) // w
    return waves


# ---- #48: content-addressed chunk-extraction cache (generalizes #314) --------
# Keyed on chunk TEXT plus every config dimension that shapes extraction
# (backend, model, temperature, scene flag, extraction-semantics version, and
# a lane label for perspective passes). Deliberately NOT keyed on prompt text
# or PROMPT_VERSION (#367): the prompt evolves nearly every release, and
# hashing it rotated the whole cache on wording-only edits — re-buying every
# chunk at full price, exactly the cost the cache exists to avoid.
# EXTRACTION_VERSION below is the deliberate rotation lever; the scene flag is
# an explicit dimension because it changes what gets extracted (#317).
# session_id is deliberately NOT in the key: prefix chunks of a grown or
# resume-forked transcript are byte-identical and their paid-for outputs
# transfer (#48). The prompt embeds a positional "chunk i of n" label that the
# key ignores — presentation metadata, not extraction semantics.
#
# Entries persist across successful serializes (that IS the feature) and are
# reaped by age. Cached output is PRE-redaction — forced by #125: quotes are
# verified against the pre-redaction transcript, and caching redacted output
# would mass-downgrade legitimate verbatim items on every hit. The rotation
# window (config.chunk_cache_days, default 3) is therefore a privacy bound;
# files are written 0600. Same sensitivity and root as checkpoints.
# Everything here is best-effort: a broken cache must never break a
# serialize — worst case is re-paying the chunk call.
#
# #465 producer verification (the same hole #343 closed in the bench cache,
# tests/bench/cache.py — this mirrors that contract). The `model` dimension in
# the key above is the CONFIGURED alias: routing config, not provenance (scar
# 0032). When the gateway silently substitutes, the client-side fallback flag
# stays False, so the substitute's extraction would land under the alias key
# and replay for chunk_cache_days. The served model can never join the key —
# it is unknowable before the call that produces it (chicken-egg) — so entries
# instead carry it in an envelope `{"served_model": ..., "partial": {...}}`
# and reads verify it against the run's #458 receipts (llm.served_models()):
#   - recorded producer disagrees with the run's single receipt -> MISS
#   - recorded null (command backend, honest absence — never the alias copied
#     in) replays ONLY into a run that is itself receiptless
#   - the run is already mixed -> MISS (fail toward re-serialize)
#   - the run has no receipts yet -> ADOPT the recorded producer via
#     llm.note_served, so a later live substitution trips both this check and
#     the existing _stamp_llm_provenance WARNING/counter
# Writes hold the poison gate (scar 0015): a mixed-producer run caches nothing.
# Pre-#465 entries are raw partials with no receipt — unattributable, so they
# are a counted miss and re-warm once.


def _chunk_cache_key(chunk_text: str, lane: str = "default") -> str:
    # `lane` (#360, re-keyed by #367): escalation's perspective passes send
    # DIFFERENT prompts over the same chunks — the perspective NAME labels
    # each lane (no cross-contamination) while a re-escalation reuses its own
    # prior partials. A wording tweak to any prompt keeps every lane warm;
    # EXTRACTION_VERSION is the deliberate rotation. A forgotten bump serves
    # a stale extraction for at most chunk_cache_days (default 3) — the same
    # rotation window the privacy design already relies on.
    try:
        backend = configure.resolved_backend()
    except Exception:
        backend = "unknown"
    scene = "scene" if config.scene_traces_enabled() else ""
    try:
        model = llm.requested_model()
    except Exception:
        model = "unknown"
    # v3 (#1566): the model dimension is the command's own `--model`, so every
    # v2 entry (keyed by a possibly different setting) stops replaying.
    stamp = (f"v3\x00{backend}\x00{model}"
             f"\x00{config.llm_temperature()}\x00{EXTRACTION_VERSION}"
             f"\x00{scene}\x00{lane}\x00")
    return hashlib.sha256(
        stamp.encode("utf-8") + chunk_text.encode("utf-8")).hexdigest()[:32]


def _load_chunk_cache(key: str):
    # DAIMON_LLM_NO_CACHE is the gateway-cache bypass, but a user reaching for
    # it means "no replayed LLM output" — honor the intent here too (reads
    # only; writing a fresh result is still fine).
    if not config.chunk_cache_enabled() or config.llm_no_cache():
        return None
    obj = chunk_cache.read_entry(key)
    if not isinstance(obj, dict):
        return None
    if "partial" not in obj:
        # Pre-#465 entry: a raw partial with no producer receipt, exactly the
        # unattributable shape a silently-substituted run leaves behind. Never
        # replayed; the cost is a one-time re-warm after upgrading, after
        # which every entry carries its receipt.
        _note_chunk_cache_miss("serialize:chunk-cache-legacy-miss")
        return None
    partial = obj.get("partial")
    if field_table.partial_reason(partial) is not None:
        # #1218: entries written before the parse boundary checked shape (flat
        # partials) stop replaying here, so no purge is needed.
        return None
    recorded = obj.get("served_model")
    if recorded is not None and not isinstance(recorded, str):
        return None  # corrupt receipt: unverifiable, so not replayable
    observed = llm.served_models()
    if recorded is None:
        # Receiptless entry (command backend): replayable only into a run that
        # is itself receiptless — a receipted run must not fold in content no
        # receipt can attribute.
        if observed:
            _note_chunk_cache_miss("serialize:chunk-cache-model-mismatch")
            return None
    elif len(observed) > 1:
        # Already mixed: nothing can be verified against a single producer, so
        # fail toward re-serialize rather than replay into the mess.
        _note_chunk_cache_miss("serialize:chunk-cache-model-mismatch")
        return None
    elif not observed:
        # First read before any live call — adopt the entry's producer as this
        # run's first receipt (#465; mirrors the bench cache's pin adoption).
        llm.note_served(recorded)
    elif recorded != observed[0]:
        _note_chunk_cache_miss("serialize:chunk-cache-model-mismatch")
        return None
    return partial


def _note_chunk_cache_miss(counter: str) -> None:
    # Counted through the SAME local usage-counter mechanism the cli commands
    # use (#54), so a producer-verification miss is never silently
    # indistinguishable from a cold cache. Lazy import keeps the module graph
    # acyclic (cli imports this module); best-effort keeps the read fail-open.
    try:
        from . import cli
        cli._note_usage(counter)
    except Exception:
        pass


def _save_chunk_cache(key: str, partial: dict) -> None:
    if not config.chunk_cache_enabled():
        return
    if llm.fallback_used():
        # #28/#343 lesson: once the weaker fallback backend has fired in this
        # capture, nothing from this run may be cached under the primary
        # backend's key — that is exactly how caches get poisoned.
        return
    served = llm.served_models()
    if len(served) > 1:
        # #465: distinct producers observed in this capture — no chunk is
        # attributable to a single model, and caching any of it under the
        # alias key is exactly how caches get poisoned (scar 0015). The write
        # gate stays THE gate.
        return
    # #465 envelope: the producer rides alongside the payload. Exactly one
    # receipt names it; none is honest absence (null), never a default to the
    # configured alias (scar 0032).
    chunk_cache.write_entry(
        key, {"served_model": served[0] if served else None,
              "partial": partial})


def _merge_messages(session_id: str, group: list, attempt_note: str) -> list:
    """The exact request one merge call sends. Grouping measures this same
    object, so the size it splits on is the size that goes out (#1220)."""
    data = fence.fence(
        "PARTIAL CHECKPOINTS (JSON array, one per chunk, in chronological "
        "order)", json.dumps(group, ensure_ascii=False),
        what="checkpoints extracted from a session")
    return [
        {"role": "system", "content": _merge_sys()},
        {"role": "user", "content":
            f"session_id: {session_id}\n\n{data.block()}{attempt_note}"},
    ]


def _pack_groups(session_id: str, partials: list, k: int, attempt_note: str,
                 limit: int | None) -> list:
    """Greedy consecutive groups of at most `k` whose merge request fits
    `limit` (None: no size bound, plain count grouping)."""
    groups: list = []
    current: list = []
    for part in partials:
        if current and (len(current) >= k or not _fits(
                _merge_messages(session_id, current + [part], attempt_note),
                limit)):
            groups.append(current)
            current = []
        current.append(part)
    groups.append(current)
    return groups


def _merge_groups(session_id: str, partials: list, k: int, attempt_note: str,
                  level: int) -> list:
    """Consecutive merge groups of at most `k`, each small enough to serve.

    Merge size is the caller's to choose, so groups honor the tightest of
    llm's two limits (primary and rescue): a long session gets a deeper tree
    instead of a request the rescue cannot take (#1220). If no adjacent pair
    fits the rescue's limit but pairs fit the primary's, the level is grouped
    under the primary's limit alone and runs without a rescue (each call says
    so, see _check_prompt_limits). Order is kept.

    Terminates: every level either holds a group of two or more partials (the
    list shrinks) or raises here. The error needs no adjacent pair to fit the
    PRIMARY's limit (the hard one); it names the call and the primary's
    setting before a single merge request of the level is sent. With no
    primary limit, the rescue-sized pass is followed by unbounded count
    grouping, which always shrinks the list (k >= 2)."""
    hard = llm.primary_prompt_limit()
    soft = llm.rescue_prompt_limit()
    hard_n = hard["limit"] if hard else None
    soft_n = soft["limit"] if soft else None
    bounds = [n for n in (hard_n, soft_n) if n is not None]
    groups = _pack_groups(session_id, partials, k, attempt_note,
                          min(bounds) if bounds else None)
    progressed = len(partials) <= 1 or any(len(g) > 1 for g in groups)
    if not progressed and soft_n is not None and (hard_n is None or soft_n < hard_n):
        groups = _pack_groups(session_id, partials, k, attempt_note, hard_n)
        progressed = any(len(g) > 1 for g in groups)
    if not progressed:
        raise PromptTooLargeError(
            f"merge level {level}: no two partial checkpoints fit in one "
            f"merge request under the {hard_n}-byte arg-mode limit of the "
            f"primary command - set {hard['setting']} to file:<flag> or stdin")
    return groups


def _merge_partials(chat, session_id: str, partials: list, deadline,
                    attempt_note: str = "") -> dict:
    """Hierarchically merge partial checkpoints into one, K partials at a time.

    Splits partials into CONSECUTIVE groups of config.merge_group_size() on each
    level (fewer when the configured chain's prompt budget demands it, #1220);
    singletons pass through unchanged — no LLM call. Groups within a level
    run concurrently (same ThreadPoolExecutor pattern as chunk fan-out). Continues
    until a single partial remains, which is the merged result.

    `attempt_note` (#118) is appended to every merge request on a validation
    retry so no request is byte-identical to the failed pass — gateway response
    caches replay the same garbage for an identical request.
    """
    K = config.merge_group_size()
    level = 0
    while len(partials) > 1:
        level += 1
        groups = _merge_groups(session_id, partials, K, attempt_note, level)
        n_groups = len(groups)
        log.info("merge level %d: %d group(s)", level, n_groups)

        def _one_group(item, _level=level, _n_groups=n_groups):
            g, group = item
            if len(group) == 1:
                # Singleton — pass through without an LLM call.
                return group[0]
            ledger.touch_heartbeat(session_id)  # #342: alive, merging
            t0 = time.monotonic()
            request = _merge_messages(session_id, group, attempt_note)
            merged = _call_and_parse(
                chat, request[0]["content"], request[1]["content"],
                deadline, f"merge level {_level}, group {g + 1} of {_n_groups}",
            )
            log.info("merge level %d, group %d/%d done in %.0fs",
                     _level, g + 1, _n_groups, time.monotonic() - t0)
            return merged

        workers = min(config.chunk_concurrency(), len(groups))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            # pool.map preserves input order, keeping chronological sequence intact.
            partials = list(_map_in_context(pool, _one_group, enumerate(groups)))
    return partials[0]


# #292: keys the CODE asserts about a checkpoint's origin — never data a
# MODEL-authored dict should get a vote on. The serialize prompt never asks
# for any of these, but a transcript that happens to discuss daimon's own
# schema (the field report behind this: a transcript quoting daimon's own
# format-drift warning banner) can make the model emit one anyway — and the
# #23 introspection path (cli's `write-checkpoint`) has the model author a
# schema-shaped dict directly. Nothing else on the write path catches it:
# `_valid_item` only validates item fields, and store.write_checkpoint's
# setdefault stamps defer to whatever key is already present — which is
# indistinguishable from a legitimate re-write of an already-stamped
# checkpoint (#93/#123). `session_id` needs no entry here: it's already
# reassigned by direct `=` right after every _produce() call below, which
# already stomps a model-supplied value the same way.
_CODE_OWNED_KEYS = (
    "format_version", "created", "author",
    "transcript_hash", "source_ref", "project_slug", "git_branch", "receipts",
    # Which host releases wrote the session is read off the transcript by the
    # loader; a model naming the key would be guessing.
    schema.HOST_VERSIONS,
    # #514: the extractor dates its own run at serialize time; a model never
    # gets to claim one (and the introspection path stays absent = unknown).
    "extraction_version",
    # #1235: what the capture cost is read off the wire by llm.py and stamped
    # by _stamp_llm_provenance; a model naming the key is writing its own
    # bill. The introspection path ran no model and stays absent.
    "capture_cost",
    # #1236: which door the capture came through is a fact about the run,
    # stamped by capture.run for the import door and absent for every live
    # one. A model naming the key could mark live work as history, or an
    # import as live, and the briefing's head note would believe it.
    schema.CAPTURE_DOOR,
    # #1255: whether the fallback backend produced part of the result, and how
    # many verbatim items verification downgraded, are facts about this run,
    # stamped by _stamp_run_facts. A model naming either could hide a rescue
    # or fake a clean verification.
    schema.CAPTURE_FALLBACK, schema.CAPTURE_QUOTES_DOWNGRADED,
    # q-741c17a4d3be: which extraction calls the run dropped. A model naming
    # it could hide a gap or fake one.
    schema.CAPTURE_DROPPED_PARTIALS,
    # #268: origin binding is asserted by policy.bind_origin at the write
    # boundary. No code path reads a top-level copy, but a model naming the
    # key must not leave one lying beside the real per-item stamps.
    "origin_session", "origin_author",
)

# The same discipline one level down: origin binds per ITEM (#268 S1), and
# policy.bind_origin uses setdefault so a carried item's binding survives a
# re-write. That makes any value already on an item authoritative forever —
# so a model-emitted one is a self-issued witness that corroboration counting
# would then treat as an independent session. Stripped from freshly authored
# model output only, exactly like `grounded` (#292 discipline).
# #511: `quote_verified`/`last_verified` are verify_quotes' verdicts — on the
# serialize path they are re-derived AFTER this strip, and on the introspection
# path (no transcript, verify_quotes never runs) nothing may hold either stamp.
# #684: `id` is the highest-stakes entry in this set — the PROJECT-GLOBAL key
# recall, resolve/forget tombstones, supersede-candidates, corroboration, and
# relation-ledger endpoints all bind identity to. `policy.stamp_item_ids`
# trusts ANY present id as authoritative (`if item.get("id"): seen.add(...);
# continue`), so an un-stripped model-emitted value is either a self-chosen
# identity the code never derived, or — if it happens to match another
# item's id — a silent inheritance of that item's entire lifecycle and
# corroboration history. Same #292 discipline as every entry above: stripped
# from freshly authored model output only.
# #725: `carried_from` is stamped only by carry.merge's setdefault, on a PREV
# item read fresh off disk — never on a freshly parsed model output. A
# model-forged value on its own fresh claim would make a brand-new, first-
# time assertion masquerade as inherited from an earlier session: the
# `[carried]` render marker, the #215 staleness budget, and corroboration's
# native-vs-carried split would all read it as older and less scrutinized
# than it actually is.
# #725: `first_seen` is the per-item birth stamp store._stamp_first_seen
# derives, guarded by the EXACT bug shape #684 fixed for `id` (`if
# item.get("first_seen"): continue` — any present value is trusted forever).
# A model-forged old timestamp would feed scoring.py's effective-weight/decay
# calculation directly, letting a claim manufacture its own apparent age.
# Safe to strip on both paths because carry.merge folds prev items in AFTER
# serialize_strict returns — a carried item's genuine stamps never pass here.
_CODE_OWNED_ITEM_KEYS = ("origin_session", "origin_author",
                         "quote_verified", "last_verified",
                         "quote_provenance", "id",
                         "carried_from", "restated_after_resolve", "first_seen",
                         "preceding_tool_context",
                         # #890: a model naming who said something is an agent
                         # asserting an identity it cannot verify, and the
                         # field would carry more authority than any other
                         # while being the least checkable. The host sets it
                         # after the model is done, the way `author` is set.
                         "stated_by")


def strip_code_owned_keys(checkpoint: dict) -> None:
    """Discard any code-owned key a model emitted in its own output, at the
    checkpoint level (_CODE_OWNED_KEYS) and per item (_CODE_OWNED_ITEM_KEYS).

    Public: called both here (after every fresh _produce() parse) and by
    cli's `_cmd_write_checkpoint`, the other place a model authors a
    checkpoint dict directly. Never call this on a checkpoint that came off
    disk (e.g. anchor --attach's read-mutate-rewrite) — that would erase its
    real stamps and let store.write_checkpoint's setdefault silently
    re-date `created` and jump `format_version` to whatever's current. Only
    dicts a model just authored are candidates for stripping.

    Fail-safe, not fail-fast: a model that names one of these fields is not
    an error worth failing an otherwise-good write over — just a value that
    must never be load-bearing. Runs before session_id is assigned (serialize
    path) or before store.write_checkpoint ever sees it (introspection path),
    so store's later setdefault stamps land on the code's own values (cli's
    own `created`/`transcript_hash` assignments, store's format_version/
    author/project_slug/git_branch/receipts) — never a model-supplied one.
    """
    for key in _CODE_OWNED_KEYS:
        if key in checkpoint:
            log.info("serialize: discarding model-supplied code-owned key %r", key)
            del checkpoint[key]
    for item in iter_items(checkpoint):
        for key in _CODE_OWNED_ITEM_KEYS:
            if item.pop(key, None) is not None:
                log.info("serialize: discarding model-supplied item key %r", key)


def downgrade_unverifiable_verbatim(checkpoint) -> int:
    """Downgrade every `trust: "verbatim"` item to `inferred`, in place, and
    return the count (#511). For paths with NO transcript (cli's
    `write-checkpoint` introspection path) — nothing there can byte-check a
    quote, so `verbatim` is a trust class the code cannot justify. Without
    this the item stores indistinguishable from a #125-verified capture,
    `briefing._mark` renders it verbatim, `scoring.trust_ceiling` grants the
    full escalation band, and carry's #22 freeze prefers it over a genuinely
    extracted twin at the next rotation.

    The quote itself survives as a claim, exactly like the item's text — it
    just buys nothing until a real serialize re-extracts and verifies it.
    Never call this on the serialize path: there verify_quotes IS the gate,
    and it downgrades misses individually instead of wholesale.
    """
    downgraded = 0
    for item in iter_items(checkpoint):
        if item.get("trust") == "verbatim":
            item["trust"] = "inferred"
            downgraded += 1
    if downgraded:
        log.info("introspection path: %d unverifiable verbatim item(s) "
                 "downgraded to inferred (#511)", downgraded)
    return downgraded


def _stamp_llm_provenance(checkpoint: dict) -> None:
    """Stamp which backend/model actually produced this checkpoint (#230).

    `llm_backend` is resolved via configure.resolved_backend() — the EXACT
    function llm.chat()'s `auto` branch mirrors (configure.py's own docstring
    promise) — so this can never disagree with what the serialize actually
    ran on. Not re-derived here with separate logic that could drift.

    `llm_model` is llm.requested_model(), the one resolver of the model that
    was asked to serialize (#1566): the command's own `--model` for a command
    backend (the claude-cli preset's `haiku` included), else the model
    setting, else the explicit word "unspecified". It is never a value the
    run did not ask for.

    Direct ASSIGNMENT, not setdefault — deliberate contrast with
    git_branch's setdefault in store.py (#222):
    (a) a heal/re-serialize is a fresh LLM run, and the backend that ran
        THIS TIME is the fact worth recording — overwriting a stale stamp
        from a prior attempt is correct, not a bug;
    (b) setdefault would let a model that happens to emit a field named
        `llm_backend` in its extracted JSON spoof its own provenance —
        assignment always stomps any model-authored value with the
        resolved truth.

    `llm_model_served` (#458 / scar 0032): `llm_model` is the REQUESTED
    alias — routing config. Behind a gateway with silent fallback chains a
    different model can serve the call with no error, so the response body's
    own `model` field is the only per-call truth; llm.py collects the
    distinct names across this capture's calls (chunks + merge) and this
    stamp records them: one distinct name -> string, more than one -> sorted
    list AND the substitution-during-run signal (WARNING + the
    `serialize:model-substituted` usage counter). Mixed-within-a-run is the
    ONLY detectable mismatch: alias->served-name mapping is unknowable
    client-side (the served id is provider-prefixed or fully qualified, so a
    raw requested != served compare would always fire). The command backend
    exposes no served-model info and records nothing, so its checkpoints
    carry NO key — honest absence, never the requested name copied over.

    Fail-open: called right before the checkpoint is handed off to
    store/write, so a resolver exception must never fail an otherwise-
    successful serialize. Both fields are simply left absent.
    """
    # #458: a model-authored `llm_model_served` in the extracted JSON is a
    # self-issued receipt — pop unconditionally BEFORE any fail-open early
    # return, so even a stamp that bails leaves honest absence, not a spoof
    # (same discipline as strip_code_owned_keys, #292, but local: this key's
    # legitimate value is only ever computed right here).
    checkpoint.pop("llm_model_served", None)
    # #1235: what this serialize charged, folded by llm.capture_cost() from
    # the per-call records of THIS process (chunks, merge, retries, and a
    # rescue under its own "fallback" label). Stamped before the backend
    # resolution below so the two cannot take each other down: a collector
    # failure leaves only this key absent, and a resolver failure leaves
    # only the backend/model keys absent. strip_code_owned_keys already
    # removed any model-authored value on the fresh parse.
    try:
        checkpoint["capture_cost"] = llm.capture_cost()
    except Exception:
        log.warning("llm provenance stamp: capture_cost() raised, leaving "
                    "capture_cost absent")
    try:
        backend = configure.resolved_backend()
    except Exception:
        log.warning("llm provenance stamp: resolved_backend() raised — "
                    "leaving llm_backend/llm_model absent")
        return
    checkpoint["llm_backend"] = backend
    try:
        model = llm.requested_model()
    except Exception:
        model = None
    if model:
        checkpoint["llm_model"] = model
    try:
        served = llm.served_models()
    except Exception:
        served = []
    if not served:
        return
    checkpoint["llm_model_served"] = served[0] if len(served) == 1 else served
    if len(served) > 1:
        log.warning(
            "serialize: model substitution during run — %d distinct served "
            "models %s behind requested %r; every item in this checkpoint "
            "was extracted by at least one model that is not the configured "
            "one (#458)",
            len(served), served, model)
        # Count through the SAME local usage-counter mechanism the cli
        # commands use (#54) — mcp/tools.py already records via
        # cli._note_usage from outside cli, so this matches the existing
        # architecture rather than inventing a counter subsystem. Lazy
        # import keeps the module graph acyclic (cli imports this module);
        # best-effort keeps the stamp fail-open.
        try:
            from . import cli
            cli._note_usage("serialize:model-substituted")
        except Exception:
            pass


def _stamp_run_facts(checkpoint: dict, quotes_downgraded: int,
                     dropped: list) -> None:
    """#1255: what this run knows about itself, on the checkpoint it returns.

    Read here, inside the run's scope, and stamped as plain values so a caller
    on any thread reads them from the result. Written unconditionally: a
    measured False or 0 differs from an old checkpoint's absence (unknown)."""
    checkpoint[schema.CAPTURE_FALLBACK] = llm.fallback_used()
    checkpoint[schema.CAPTURE_QUOTES_DOWNGRADED] = quotes_downgraded
    if dropped:
        # Only when something was lost: the key's absence is "nothing
        # dropped", the same reading an older checkpoint has.
        checkpoint[schema.CAPTURE_DROPPED_PARTIALS] = list(dropped)


def _message_counts(messages) -> tuple[int, int, int]:
    """Conversation turns, visible tool calls, and visible tool results (#1500)."""
    turns = calls = results = 0
    for message in messages or ():
        if isinstance(message, dict) and message.get("tool_call"):
            calls += not message.get("daimon_output")
        elif isinstance(message, dict) and message.get("tool_result"):
            results += not message.get("daimon_output")
        elif not isinstance(message, dict) or not message.get("continues_turn"):
            turns += 1
    return turns, calls, results


def conversation_message_count(messages) -> int:
    """Tool activity can contribute substance only to an actual conversation."""
    return _message_counts(messages)[0]


def substance_count(messages) -> int:
    """The extractor's visible turns, call names and results, across all doors."""
    return sum(_message_counts(messages))


def require_readable(messages, account, *, foreign: bool = False) -> None:
    """The one gate that tells an unreadable transcript from a short one
    (#1292), applied before `require_enough_messages` by every door through
    `capture.run` (and by the import plan, which spends nothing).

    A read with conversation passes. Without any, `account` (the loader's
    `transcript.RowAccount`, None when the source kept none) decides:
    zero rows is `EmptyTranscript`; rows present, or no account at all, is
    `UnreadableTranscript`. Scar 0045: rows that parse to zero messages are a
    parse failure, never a short session. `foreign` (#1362) is the caller's
    proof, from `session_transcript.not_a_transcript`, that the file is
    another tool's log: rows with no conversation are then `NotATranscript`,
    a final skip, in place of the unreadable failure."""
    if conversation_message_count(messages) > 0:
        return
    if account is not None and account.rows == 0:
        raise EmptyTranscript("empty-transcript: the transcript has no rows")
    if account is None:
        raise UnreadableTranscript(
            "unreadable-transcript: no conversation could be read from the "
            "session source")
    dropped = ", ".join(f"{code}={n}" for code, n in account.dropped.items())
    excluded = ", ".join(f"{code}={n}" for code, n in account.excluded.items())
    if not account.dropped and not account.admitted:
        # Every row was excluded by a named rule: nothing was unreadable.
        raise NoConversation(
            f"no-conversation: {account.rows} rows, all excluded ({excluded})")
    if foreign:
        # #1362: the caller proved the file is another tool's log (name and
        # rows both), so the unreadable verdict below would be a failure no
        # retry can cure.
        raise NotATranscript(
            f"not-a-transcript: {account.rows} rows, none carries a host "
            "marker and the name is not a session's")
    detail = "; ".join(part for part in (
        f"dropped {dropped}" if dropped else "",
        f"excluded {excluded}" if excluded else "") if part)
    raise UnreadableTranscript(
        f"unreadable-transcript: {account.rows} rows, none read as "
        f"conversation" + (f" ({detail})" if detail else ""))


def require_enough_messages(messages) -> None:
    """Raise `TooShortError` for a transcript below `DAIMON_MIN_MESSAGES`: the
    one gate both `serialize_strict` and the capture preflight (#1132 PR 10b)
    apply, so a too-short session is a skip before anything else is judged and
    can never be reported as a refusal."""
    turns, calls, results = _message_counts(messages)
    if messages and not turns:
        # Direct serializer callers lack the richer source account used by capture.
        require_readable(messages, None)
    total = turns + calls + results
    minimum = config.min_messages()
    if total < minimum:
        call_text = f" + {calls} tool call{'s' if calls != 1 else ''}" if calls else ""
        turn_label = "turn" if turns == 1 else "turns"
        result_label = "tool result" if results == 1 else "tool results"
        raise TooShortError(
            f"transcript too short ({turns} {turn_label}{call_text} + {results} "
            f"{result_label} = {total} < {minimum})"
        )


_P = ParamSpec("_P")
_R = TypeVar("_R")


def _run_scope(function: Callable[_P, _R]) -> Callable[_P, _R]:
    """Open the run's llm collectors around `function` and, when it fails with
    a named error, hand the models served so far to the exception (#1255): the
    scope closes on return, so nothing can read them afterwards."""
    @wraps(function)
    def wrapped(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        with llm.call_scope():
            try:
                return function(*args, **kwargs)
            except SerializeError as exc:
                exc.served_models = llm.served_models()
                raise
    return wrapped


@_run_scope
def serialize_strict(session_id: str, messages, chat=None, deadline=None,
                     escalate=False, source_ref=None, transcript_hash=None,
                     now=None, coverage=None) -> dict:
    """Transcript -> validated checkpoint, or a named SerializeError.

    `chat` is an injectable callable (messages, **kwargs) -> str; defaults to the
    real LLM client. `deadline` (time.monotonic() seconds) is the caller's
    budget for ONE wave of LLM work; chunked serializes scale it by the wave
    plan (#314: chunk batches + merge levels) before forwarding to the client,
    so the merge never starts starved by construction.

    Rendered transcripts over DAIMON_CHUNK_LINES go chunked (armC): per-chunk
    D-007 serialize -> 01c merge -> validate. Shorter ones stay single-pass.

    `escalate` (#360, heal-path only): run stage 1 as one extraction pass per
    ESCALATION_PERSPECTIVES entry over every chunk (distinct prompts, own
    #48 cache lanes), stage 2 as the ordinary merge, then the unchanged
    deterministic gates. The wave plan counts every perspective pass, so the
    deadline scales with the real call count (#314 machinery, no new budget).
    Default False keeps this function byte-identical to today.
    """
    if chat is None:
        chat = llm.chat
    # #1235: this call is the unit of work every capture door shares, so
    # _run_scope opens the per-run collectors around it, not each door. A
    # long-lived host process serializes many times and renders briefings in
    # between; the stamps written at the end of this call must read only what
    # THIS run put on the wire.
    require_enough_messages(messages)
    # #342: first liveness stamp — from here on the child proves it is alive
    # via heartbeats (entry, every chunk/pass, every merge group), so hung
    # detection can trust freshness over total wall-clock. After the
    # too-short gate: a skipped session writes its result line immediately
    # and needs no liveness trail.
    ledger.touch_heartbeat(session_id)
    if deadline is not None and deadline - time.monotonic() <= 0:
        raise LLMCallError("deadline exhausted before the first LLM call")

    # #577: the extractor reads daimon's own tool output blanked, the same way
    # verification already refuses to read it as a witness. `messages` stays
    # unblanked below — verification, grounding and the [mN] markers all key on
    # the original list.
    transcript_text = _render_transcript(extraction_messages(messages))
    chunks = chunk_transcript(transcript_text, config.chunk_lines(), config.chunk_overlap())

    # #314: DAIMON_TIMEOUT is the field-derived floor for ONE slow call (#284,
    # scar #14) — but a chunked serialize is a PLAN of sequential waves (chunk
    # batches + merge levels). Sharing one single-call budget across the plan
    # guaranteed a starved merge on slow gateways, so scale the total by the
    # wave count. Per-call socket timeouts stay capped at the base budget
    # (llm.py), so no single request grows past gateway ceilings (scar #17).
    # #360: an escalated run makes one call per (perspective x chunk) — the
    # wave plan must count them all, or the merge starts starved exactly the
    # way #314 fixed for chunks. Same machinery, no new budget dimension.
    n_units = len(chunks) * (len(ESCALATION_PERSPECTIVES) if escalate else 1)
    if deadline is not None and n_units > 1:
        waves = _plan_waves(n_units, config.chunk_concurrency(),
                            config.merge_group_size())
        if waves > 1:
            extra = (waves - 1) * config.timeout_seconds()
            deadline += extra
            if escalate:
                log.info("escalated call plan (#360): %d wave(s) — deadline "
                         "extended by %ds", waves, extra)
            else:
                log.info("chunked call plan: %d wave(s) — deadline extended by %ds (#314)",
                         waves, extra)

    # Validation-failure retry note (#118): one resample with a non-identical
    # request. Occasional invalid output (the live case: quote inlined into a
    # verbatim item's text, `quote` field omitted) is ordinary model flakiness,
    # but gateway response caches replay the SAME bad body for a byte-identical
    # retry — so heal could never recover. Same lesson _call_and_parse already
    # encodes for parse failures.
    # #743: the note names the actual rejection — a static quote lecture let a
    # missing-keys or bad-trust-class retry repeat the identical violation.
    _RETRY_NOTE = (
        "\n\nattempt 2: the previous output failed schema validation with: "
        "{reason}. "
        'Every trust="verbatim" item MUST carry its exact transcript quote in '
        "its `quote` field (never inlined into `text`). The quote must be "
        "copy-pasted exactly from the transcript, elisions marked with `...`. "
        "Re-emit the full corrected JSON."
    )
    partials: list | None = None
    dropped: list = []   # extraction calls this run lost (_settle_extraction)

    def _produce_escalated_partials() -> list:
        # #360 stage 1: one extraction pass per (chunk, perspective). Jobs are
        # CHUNK-MAJOR — a later chunk's passes sit later in the partial list —
        # so MERGE_SYS's chronology rules (4/9, and the oldest-first
        # recent_decisions order the briefing's decision cap depends on,
        # scar #6) still see partials in session order.
        systems = escalation_systems()
        log.info("escalated serialize (#360): %d perspective(s) x %d chunk(s)",
                 len(systems), len(chunks))
        jobs = [(i, chunk_text, name, system)
                for i, chunk_text in enumerate(chunks)
                for name, system in systems]

        def _one_pass(job):
            i, chunk_text, name, system = job
            ledger.touch_heartbeat(session_id)  # #342: alive, working
            # Own #48 cache lane per perspective (the key carries the
            # perspective name, #367): a re-escalation reuses its prior
            # paid-for passes; the default lane is never read or written here.
            key = _chunk_cache_key(chunk_text, lane=name)
            cached = _load_chunk_cache(key)
            if cached is not None:
                log.info("perspective %s: chunk %d/%d reused cached extraction (#48)",
                         name, i + 1, len(chunks))
                return cached
            if len(chunks) == 1:
                label = "TRANSCRIPT"
            else:
                label = f"TRANSCRIPT (chunk {i + 1} of {len(chunks)})"
            body = fence.fence(label, chunk_text,
                               what="a captured session").block()
            t0 = time.monotonic()
            try:
                partial = _call_and_parse(
                    chat, system,
                    f"session_id: {session_id}\n\n{body}{_chunk_tail_contract(system)}",
                    deadline, f"perspective {name}, chunk {i + 1} of {len(chunks)}",
                )
            except OutputParseError as exc:
                return exc  # settled by _settle_extraction: local, never cached
            log.info("perspective %s: chunk %d/%d done in %.0fs",
                     name, i + 1, len(chunks), time.monotonic() - t0)
            _save_chunk_cache(key, partial)
            return partial

        workers = min(config.chunk_concurrency(), len(jobs))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            # pool.map preserves input order — chunk-major stays chronological.
            return _settle_extraction(
                list(_map_in_context(pool, _one_pass, jobs)), "perspective", dropped)

    def _produce(note: str) -> dict:
        nonlocal partials
        if escalate:
            # #360 stage 2: the ordinary merge combines the perspective
            # reports — a PRODUCER of one candidate checkpoint, never a
            # verifier (scar #10); the deterministic gates below are the only
            # judges. Retry (`note`) re-runs ONLY the merge, like chunked.
            if partials is None:
                partials = _produce_escalated_partials()
            return _merge_partials(chat, session_id, list(partials), deadline,
                                   attempt_note=note)
        if len(chunks) == 1:
            log.info("single-pass serialize: %d lines", len(transcript_text.splitlines()))
            return _call_and_parse(
                chat, _serialize_sys(),
                f"session_id: {session_id}\n\n"
                + fence.fence("TRANSCRIPT", transcript_text,
                              what="a captured session").block()
                + f"{_chunk_tail_contract()}{note}",
                deadline, "transcript",
            )
        if partials is None:
            log.info("chunked serialize: %d chunks from %d lines",
                     len(chunks), len(transcript_text.splitlines()))

            # Chunks are independent — run them concurrently. Gateway calls are
            # generation-bound (~minutes each); sequential fan-out made a long
            # session take chunk_count * minutes of wall-clock.
            def _one_chunk(item):
                i, chunk_text = item
                ledger.touch_heartbeat(session_id)  # #342: alive, working
                # #48: reuse any prior run's paid-for output for this exact
                # chunk text under the current config — merge deaths, heals,
                # resume forks, and grown transcripts all hit on their
                # unchanged prefix chunks.
                key = _chunk_cache_key(chunk_text)
                cached = _load_chunk_cache(key)
                if cached is not None:
                    log.info("chunk %d/%d reused cached extraction (#48)",
                             i + 1, len(chunks))
                    return cached
                t0 = time.monotonic()
                try:
                    partial = _call_and_parse(
                        chat, _serialize_sys(),
                        f"session_id: {session_id}\n\n"
                        + fence.fence(
                            f"TRANSCRIPT (chunk {i + 1} of {len(chunks)})",
                            chunk_text, what="a captured session").block()
                        + f"{_chunk_tail_contract()}",
                        deadline, f"chunk {i + 1} of {len(chunks)}",
                    )
                except OutputParseError as exc:
                    return exc  # settled by _settle_extraction: local, never cached
                log.info("chunk %d/%d done in %.0fs",
                         i + 1, len(chunks), time.monotonic() - t0)
                _save_chunk_cache(key, partial)
                return partial

            workers = min(config.chunk_concurrency(), len(chunks))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                # executor.map preserves input order, so partials stay chronological.
                partials = _settle_extraction(list(_map_in_context(
                    pool, _one_chunk, enumerate(chunks))), "chunk", dropped)
        # Retry re-runs ONLY the merge (the final sampling that failed) — the
        # chunk partials are kept; they are the expensive calls.
        return _merge_partials(chat, session_id, list(partials), deadline,
                               attempt_note=note)

    checkpoint = _produce("")
    strip_code_owned_keys(checkpoint)
    checkpoint["session_id"] = session_id
    first_reason = validation_reason(checkpoint)
    if first_reason is not None:
        log.info("checkpoint failed validation: %s — one resample with attempt "
                 "nonce (#118)", first_reason)
        # #553: the rejected attempt has already spent the budget the resample
        # is about to need, so guarantee it one call's worth. max(), never
        # assignment — a caller who granted more keeps it. _produce reads
        # `deadline` from this scope at call time, so rebinding here is what
        # every call underneath it sees.
        if deadline is not None:
            floor = time.monotonic() + config.resample_min_seconds()
            if floor > deadline:
                log.info("resample budget re-armed to %ds (#553)",
                         config.resample_min_seconds())
                deadline = floor
        checkpoint = _produce(_RETRY_NOTE.format(reason=first_reason))
        strip_code_owned_keys(checkpoint)
        checkpoint["session_id"] = session_id
    reason = validation_reason(checkpoint)
    if reason is not None:
        # #555: both attempts, because the FIRST reason is usually the
        # interesting one — the resample runs against a nonce'd prompt and can
        # fail a different predicate than the output that triggered it.
        raise SchemaValidationError(
            f"checkpoint failed schema/trust validation twice. "
            f"attempt 1: {first_reason}; attempt 2: {reason}"
        )
    sanitize_importance(checkpoint)
    sanitize_scene(checkpoint)
    # #358: translate cited [mN] markers to host message ids and drop any id
    # the transcript cannot vouch for — BEFORE verification, so verify_quotes
    # only ever sees code-validated bindings. #359: signal pointers (ids of
    # tool-result messages) survive on any item, evidence for outcome claims.
    sig_ids = signal_message_ids(messages)
    sanitize_source_ids(checkpoint, message_id_map(messages), sig_ids)
    # #893: fill `stated_by` from the host's per-message speaker, joined
    # through the bindings sanitize_source_ids just validated. Must run HERE:
    # after that call (so every id is one the transcript vouched for) and after
    # strip_code_owned_keys ran on the fresh parse (so a model value is gone).
    # #896: a host that never authors its transcript (claude -p) has no
    # said_by anywhere; its out-of-band session speaker fills user rows only.
    derive_stated_by(checkpoint, message_speakers_by_id(
        messages, session_speaker=config.session_speaker()))
    note_speaker_lines(messages)
    # #125: verify verbatim quotes against the SAME rendered text the extractor
    # read, PRE-redaction (redaction runs later in write_checkpoint and would
    # otherwise mass-downgrade legitimate quotes it had masked). Verify once,
    # stamp the verdict — the briefing never re-greps. #358: items with a
    # validated binding resolve their id and compare bytes against just that
    # message, whole-transcript scan as fallback.
    quotes_downgraded = verify_quotes(
        checkpoint, transcript_text, messages,
        source_ref=source_ref, transcript_hash=transcript_hash, now=now)
    # #359: derive the code-owned `grounded` verdict AFTER verification (it
    # must judge the surviving bindings) — outcome claims with a validated
    # signal pointer are marked grounded; unwitnessed verbatim outcome
    # claims in a signal-bearing session store as inferred.
    ground_outcomes(checkpoint, sig_ids)
    # #1010: this audit field is derived only after quote verification and
    # grounding. It is code-owned and never enters extraction or merge prompts.
    for item in iter_items(checkpoint):
        item.pop("preceding_tool_context", None)
        item["preceding_tool_context"] = tool_context.derive(
            item, messages, coverage, source=source_ref)
    # #230: stamp provenance last, immediately before hand-off to store/write —
    # after validation/verification so it can never influence either, and
    # last so nothing downstream re-derives or clobbers it.
    _stamp_run_facts(checkpoint, quotes_downgraded, dropped)
    _stamp_llm_provenance(checkpoint)
    # #514: date the extraction. PROMPT_VERSION and EXTRACTION_VERSION are two
    # independent levers; without this stamp a lone EXTRACTION_VERSION bump
    # would leave extraction-incomparable checkpoints whose only visible
    # version field (format_version) looks identical. Stamped HERE, not in
    # store.write_checkpoint: only a path that actually ran the extractor may
    # claim its version — introspection checkpoints stay absent = unknown.
    checkpoint["extraction_version"] = EXTRACTION_VERSION
    # #48: success does NOT consume the chunk cache — persistence across
    # successful serializes is the feature (grown transcripts and resume
    # forks reuse their prefix chunks). Age-based reaping bounds the store.
    return checkpoint


def serialize(session_id: str, messages, chat=None, deadline=None) -> dict | None:
    """Never-raise wrapper around serialize_strict() — the hermes hook contract.

    Returns None on any named failure (and on unexpected exceptions).
    """
    try:
        return serialize_strict(session_id, messages, chat=chat, deadline=deadline)
    except SerializeError:
        return None
    except Exception:
        return None
