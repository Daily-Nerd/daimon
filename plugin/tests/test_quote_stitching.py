"""#829: record cross-message / cross-role quote stitching on the receipt.

SERIALIZE_SYS rule 17 forbids stitching a quote from different speakers or
turns, but quote_matches scans one flattened haystack, so a stitched quote
verifies and earns trust=verbatim. The #829 slice was recording only: the
receipt says whether the matched fragments could have come from one message /
one role, and the violation rate became measurable before any semantics
change.

#974 acts on that record. A stitched quote is demoted from verbatim to
inferred; the text, the quote, the binding and the receipt are all left
exactly as recorded, and only the trust tag moves. The demotion tests live in
the last section of this file.

Necessity semantics (pinned here): a flag is True only when NO single message
(or no single role's messages, joined in transcript order) can account for
every matched fragment — never merely because the flat scan happened to cross
a boundary it did not need to cross.
"""
from daimon_briefing import provenance, serializer
from daimon_briefing.serialize import grounding
from daimon_briefing.serialize import field_table

_HASH = "a" * 64


def _source(session="S-new"):
    return {
        "version": provenance.SOURCE_REF_VERSION,
        "host": "claude-code",
        "session_id": session,
        "locator": "managed",
        "author": "alice",
    }


def _checkpoint(item):
    return {
        "session_id": "S-new",
        "working_context": {
            "active_topic": {"text": "topic", "trust": "inferred"},
            "open_questions": [item],
            "recent_decisions": [],
        },
        "epistemic_snapshot": {"strong_beliefs": [], "uncertainties": []},
    }


def _verify(item, messages):
    cp = _checkpoint(item)
    grounding.verify_quotes(
        cp, serializer._render_transcript(messages), messages,
        source_ref=_source(), transcript_hash=_HASH)
    return item


# ---- single-source quotes carry an explicit all-clear ----

def test_single_message_quote_records_no_stitching():
    messages = [
        {"role": "user", "authored_by": "person", "content": "please keep the invariant intact", "id": "u-1"},
        {"role": "assistant", "content": "the invariant holds after the change",
         "id": "a-2"},
    ]
    item = {"text": "claim", "trust": "verbatim",
            "quote": "the invariant holds after the change"}
    _verify(item, messages)

    assert item["quote_verified"] is True
    assert item["quote_provenance"]["stitching"] == {
        "cross_message": False, "cross_role": False}


def test_scoped_single_message_binding_records_no_stitching():
    messages = [
        {"role": "user", "authored_by": "person", "content": "the durable sentence we agreed on", "id": "u-1"},
        {"role": "assistant", "content": "unrelated follow-up prose", "id": "a-2"},
    ]
    item = {"text": "claim", "trust": "verbatim",
            "quote": "the durable sentence we agreed on",
            "source_message_ids": ["u-1"]}
    _verify(item, messages)

    receipt = item["quote_provenance"]
    assert receipt["binding"]["mode"] == "message-ids"
    assert receipt["stitching"] == {"cross_message": False, "cross_role": False}


# ---- stitched quotes are recorded, and still verify (recording only) ----

def test_cross_message_same_role_stitch_is_recorded():
    messages = [
        {"role": "user", "authored_by": "person", "content": "the first constraint half lives here",
         "id": "u-1"},
        {"role": "assistant", "content": "acknowledged, moving on", "id": "a-2"},
        {"role": "user", "authored_by": "person", "content": "the second constraint half arrives now",
         "id": "u-3"},
    ]
    item = {"text": "claim", "trust": "verbatim",
            "quote": "first constraint half ... second constraint half"}
    _verify(item, messages)

    # The quote's BYTES are still witnessed (#974 demotes the tag, never the
    # verdict) — the recorded verdict is what the demotion section asserts on.
    assert item["quote_verified"] is True
    assert item["quote_provenance"]["stitching"] == {
        "cross_message": True, "cross_role": False}


def test_cross_role_stitch_is_recorded():
    messages = [
        {"role": "user", "authored_by": "person", "content": "the alpha premise stands firm", "id": "u-1"},
        {"role": "assistant", "content": "the omega conclusion follows cleanly",
         "id": "a-2"},
    ]
    item = {"text": "claim", "trust": "verbatim",
            "quote": "alpha premise stands ... omega conclusion follows"}
    _verify(item, messages)

    assert item["quote_verified"] is True
    assert item["quote_provenance"]["stitching"] == {
        "cross_message": True, "cross_role": True}


def test_scoped_two_message_binding_attributes_within_the_cited_set():
    messages = [
        {"role": "user", "authored_by": "person", "content": "the alpha premise stands firm", "id": "u-1"},
        {"role": "assistant", "content": "the omega conclusion follows cleanly",
         "id": "a-2"},
    ]
    item = {"text": "claim", "trust": "verbatim",
            "quote": "alpha premise stands ... omega conclusion follows",
            "source_message_ids": ["u-1", "a-2"]}
    _verify(item, messages)

    receipt = item["quote_provenance"]
    assert receipt["binding"]["mode"] == "message-ids"
    assert receipt["stitching"] == {"cross_message": True, "cross_role": True}


# ---- honest absence everywhere attribution is impossible or meaningless ----

def test_not_verified_receipt_carries_no_stitching():
    messages = [
        {"role": "user", "authored_by": "person", "content": "nothing that matches lives here", "id": "u-1"},
    ]
    item = {"text": "claim", "trust": "verbatim",
            "quote": "a sentence the transcript never said"}
    _verify(item, messages)

    assert item["quote_verified"] is False
    assert "stitching" not in item["quote_provenance"]


def test_legacy_two_arg_call_records_no_stitching():
    """Without `messages` there is no per-message view to attribute against —
    absent = unknown, the project convention, never a guessed False."""
    item = {"text": "claim", "trust": "verbatim",
            "quote": "the durable sentence we agreed on"}
    cp = _checkpoint(item)
    grounding.verify_quotes(
        cp, "user: the durable sentence we agreed on",
        source_ref=_source(), transcript_hash=_HASH)

    assert item["quote_verified"] is True
    assert "stitching" not in item["quote_provenance"]


def test_stitched_receipt_round_trips_the_validator():
    messages = [
        {"role": "user", "authored_by": "person", "content": "the alpha premise stands firm", "id": "u-1"},
        {"role": "assistant", "content": "the omega conclusion follows cleanly",
         "id": "a-2"},
    ]
    item = {"text": "claim", "trust": "verbatim",
            "quote": "alpha premise stands ... omega conclusion follows"}
    _verify(item, messages)

    assert provenance.valid_quote_receipt(item["quote_provenance"])


# ---- attribution must mirror what verification witnessed (#831 review) ----

def test_quote_containing_rendered_scaffolding_is_not_flagged_as_stitched():
    """The transcript-scan haystack is the RENDERED transcript — [mN]
    markers, role prefixes, joins — so a quote that verified because it
    matched rendered scaffolding must be attributed against the same
    rendered per-message lines, or one-message quotes record false
    cross_message/cross_role verdicts and poison the enforcement
    measurement."""
    messages = [
        {"role": "user", "authored_by": "person", "content": "did the deployment finish", "id": "u-1"},
        {"role": "assistant", "content": "the fix landed cleanly", "id": "a-2"},
    ]
    item = {"text": "claim", "trust": "verbatim",
            "quote": "assistant: the fix landed"}
    _verify(item, messages)

    assert item["quote_verified"] is True
    assert item["quote_provenance"]["stitching"] == {
        "cross_message": False, "cross_role": False}


def test_scoped_attribution_is_citation_order_invariant():
    """Pinned semantics say roles join in TRANSCRIPT order — byte-identical
    quotes must get byte-identical verdicts regardless of citation order."""
    def _receipt_for(ids):
        messages = [
            {"role": "user", "authored_by": "person", "content": "the alpha premise stands firm",
             "id": "u-1"},
            {"role": "user", "authored_by": "person", "content": "the omega conclusion follows cleanly",
             "id": "u-2"},
        ]
        item = {"text": "claim", "trust": "verbatim",
                "quote": "alpha premise stands ... omega conclusion follows",
                "source_message_ids": list(ids)}
        _verify(item, messages)
        return item["quote_provenance"]

    forward = _receipt_for(["u-1", "u-2"])
    reverse = _receipt_for(["u-2", "u-1"])
    assert forward["stitching"] == reverse["stitching"]
    assert forward["stitching"] == {"cross_message": True, "cross_role": False}


def test_duplicate_cited_ids_are_deduped_before_the_verification_view():
    """A duplicated citation must not duplicate its message's text in the
    scoped haystack: a quote repeating a sentence could otherwise verify
    against the duplication artifact, and the verdict, the attribution view
    and the receipt's message_ids would disagree."""
    messages = [
        {"role": "user", "authored_by": "person", "content": "the durable sentence we agreed on",
         "id": "u-1"},
    ]
    item = {"text": "claim", "trust": "verbatim",
            "quote": "the durable sentence we agreed on",
            "source_message_ids": ["u-1", "u-1"]}
    _verify(item, messages)
    receipt = item["quote_provenance"]
    assert receipt["binding"]["message_ids"] == ["u-1"]
    assert receipt["stitching"] == {"cross_message": False, "cross_role": False}

    # The duplication artifact itself must not verify: a quote needing the
    # sentence TWICE has no witness in a store that said it once.
    messages = [
        {"role": "user", "authored_by": "person", "content": "the durable sentence we agreed on",
         "id": "u-1"},
    ]
    twice = {"text": "claim", "trust": "verbatim",
             "quote": ("the durable sentence we agreed on ... "
                       "the durable sentence we agreed on"),
             "source_message_ids": ["u-1", "u-1"]}
    _verify(twice, messages)
    assert twice["quote_verified"] is False


def test_unhashable_role_never_crashes_the_capture_path():
    """Pre-#829 rendering tolerated any role shape via f-string; attribution
    grouping must tolerate it the same way, never raise at stamping time."""
    messages = [
        {"role": ["user"], "content": "the durable sentence we agreed on",
         "id": "u-1"},
    ]
    item = {"text": "claim", "trust": "verbatim",
            "quote": "the durable sentence we agreed on"}
    _verify(item, messages)
    assert item["quote_verified"] is True
    assert item["quote_provenance"]["stitching"] == {
        "cross_message": False, "cross_role": False}


def test_verbatim_item_with_unusable_quote_is_left_untouched():
    """The loop's guard, unchanged from pre-#829: a verbatim item whose quote
    is not a usable string gets no verdict, no stamp, and no receipt."""
    messages = [
        {"role": "user", "authored_by": "person", "content": "anything at all here", "id": "u-1"},
    ]
    item = {"text": "claim", "trust": "verbatim", "quote": "   "}
    _verify(item, messages)
    assert "quote_verified" not in item
    assert "quote_provenance" not in item


# ---- attribution is impossible: the helper answers None, never a guess ----

def test_stitching_flags_are_none_when_attribution_is_impossible():
    per_message = [("user", "the alpha premise stands firm")]
    role_joins = {"user": "the alpha premise stands firm"}
    # No usable fragment survives (below _MIN_FRAGMENT after normalization).
    assert grounding._stitching_flags(
        grounding._quote_fragments("short"), per_message, role_joins) is None
    # No candidate carries any text (all blanked/stripped).
    assert grounding._stitching_flags(
        grounding._quote_fragments("a proper long fragment"),
        [("user", ""), ("assistant", "")], {"user": "", "assistant": ""}) is None


# ---- validator shape rules for the new optional member ----

def _receipt(**kw):
    return provenance.quote_receipt(
        _source(), {"algorithm": "sha256", "scope": "raw-file", "value": _HASH},
        outcome="verified", checked_at="2026-08-29T10:00:00Z",
        binding_mode="transcript-scan", **kw)


def test_quote_receipt_emits_normalized_stitching():
    receipt = _receipt(stitching={"cross_message": True, "cross_role": False})
    assert receipt is not None
    assert receipt["stitching"] == {"cross_message": True, "cross_role": False}


def test_quote_receipt_without_stitching_stays_bare():
    receipt = _receipt()
    assert receipt is not None
    assert "stitching" not in receipt


def test_valid_quote_receipt_rejects_malformed_stitching():
    good = _receipt(stitching={"cross_message": False, "cross_role": False})
    assert provenance.valid_quote_receipt(good)

    for bad in ("yes", 1, [], {"cross_message": True},
                {"cross_message": "yes", "cross_role": False},
                {"cross_message": True, "cross_role": None}):
        receipt = _receipt()
        receipt["stitching"] = bad
        assert not provenance.valid_quote_receipt(receipt), bad


def test_valid_quote_receipt_holds_the_published_invariants():
    """#831 review: the D-019 contract says verified receipts only, and
    `stitching?: object` — an explicit null is not "absent", and a
    not-verified receipt carrying the member is out of contract."""
    explicit_null = _receipt()
    explicit_null["stitching"] = None
    assert not provenance.valid_quote_receipt(explicit_null)

    not_verified = provenance.quote_receipt(
        _source(), {"algorithm": "sha256", "scope": "raw-file", "value": _HASH},
        outcome="not-verified", checked_at="2026-08-29T10:00:00Z",
        binding_mode="transcript-scan")
    not_verified["stitching"] = {"cross_message": False, "cross_role": False}
    assert not provenance.valid_quote_receipt(not_verified)


def test_quote_receipt_rejects_malformed_stitching_instead_of_coercing():
    """#831 review: reject-not-coerce. A junk stitching input must refuse the
    whole receipt, never launder truthy junk into a verdict the code did not
    derive."""
    for junk in ("junk", 7, ["x"],
                 {"cross_message": "yes", "cross_role": False},
                 {"cross_message": True},
                 {"cross_message": None, "cross_role": None}):
        assert _receipt(stitching=junk) is None, junk


def test_quote_receipt_rejects_stitching_on_a_not_verified_outcome():
    receipt = provenance.quote_receipt(
        _source(), {"algorithm": "sha256", "scope": "raw-file", "value": _HASH},
        outcome="not-verified", checked_at="2026-08-29T10:00:00Z",
        binding_mode="transcript-scan",
        stitching={"cross_message": False, "cross_role": False})
    assert receipt is None


def test_receipt_without_stitching_is_still_valid_for_legacy_checkpoints():
    receipt = _receipt()
    receipt.pop("stitching", None)
    assert provenance.valid_quote_receipt(receipt)


# ---- the published contract learns the new shape (#827 table) ----

def test_field_table_documents_the_stitching_shape():
    row = field_table.rule("item", "quote_provenance")
    shape = " ".join(dict(row.constraints)["shape"])
    assert "stitching" in shape
    assert "cross_message" in shape
    assert "cross_role" in shape


# ---- #974: a stitched quote is demoted from verbatim ----------------------
#
# Rule 17 says a verbatim quote is one contiguous span of one message. #829
# made the violation measurable; this is where the product finally holds the
# tag to the rule. Demote, never drop: the text and the receipt stay exactly
# as recorded, and only `trust` moves.


def test_cross_message_stitch_alone_demotes_to_inferred():
    """Same role, two turns. `cross_message` on its own is a rule-17
    violation, so it demotes without waiting for a speaker change."""
    messages = [
        {"role": "user", "authored_by": "person", "content": "the first constraint half lives here",
         "id": "u-1"},
        {"role": "assistant", "content": "acknowledged, moving on", "id": "a-2"},
        {"role": "user", "authored_by": "person", "content": "the second constraint half arrives now",
         "id": "u-3"},
    ]
    item = {"text": "claim", "trust": "verbatim",
            "quote": "first constraint half ... second constraint half"}
    _verify(item, messages)

    assert item["quote_provenance"]["stitching"] == {
        "cross_message": True, "cross_role": False}
    assert item["trust"] == "inferred"


def test_cross_role_stitch_demotes_to_inferred():
    messages = [
        {"role": "user", "authored_by": "person", "content": "the alpha premise stands firm", "id": "u-1"},
        {"role": "assistant", "content": "the omega conclusion follows cleanly",
         "id": "a-2"},
    ]
    item = {"text": "claim", "trust": "verbatim",
            "quote": "alpha premise stands ... omega conclusion follows"}
    _verify(item, messages)

    assert item["quote_provenance"]["stitching"]["cross_role"] is True
    assert item["trust"] == "inferred"


def test_an_unstitched_verified_quote_keeps_verbatim():
    """The negative control. A demotion that fired on every verified quote
    would satisfy both assertions above and destroy the trust class."""
    messages = [
        {"role": "user", "authored_by": "person", "content": "the durable sentence we agreed on", "id": "u-1"},
        {"role": "assistant", "content": "unrelated follow-up prose", "id": "a-2"},
    ]
    item = {"text": "claim", "trust": "verbatim",
            "quote": "the durable sentence we agreed on"}
    _verify(item, messages)

    assert item["quote_provenance"]["stitching"] == {
        "cross_message": False, "cross_role": False}
    assert item["trust"] == "verbatim"


def test_a_receipt_with_no_stitching_member_never_demotes():
    """Absent means UNKNOWN, and unknown never demotes. The legacy two-arg
    call is the shipping path that produces this receipt: no `messages`, no
    per-message view, no verdict."""
    item = {"text": "claim", "trust": "verbatim",
            "quote": "the durable sentence we agreed on"}
    cp = _checkpoint(item)
    grounding.verify_quotes(
        cp, "user: the durable sentence we agreed on",
        source_ref=_source(), transcript_hash=_HASH)

    assert "stitching" not in item["quote_provenance"]
    assert item["trust"] == "verbatim"


def test_the_demotion_leaves_the_text_the_quote_and_the_receipt_intact():
    """Demote rather than drop. Everything the receipt recorded is still
    there afterwards, including the binding, and it still validates."""
    messages = [
        {"role": "user", "authored_by": "person", "content": "the alpha premise stands firm", "id": "u-1"},
        {"role": "assistant", "content": "the omega conclusion follows cleanly",
         "id": "a-2"},
    ]
    quote = "alpha premise stands ... omega conclusion follows"
    item = {"text": "claim", "trust": "verbatim", "quote": quote,
            "source_message_ids": ["u-1", "a-2"]}
    _verify(item, messages)

    assert item["trust"] == "inferred"
    assert item["text"] == "claim"
    assert item["quote"] == quote
    assert item["source_message_ids"] == ["u-1", "a-2"]
    receipt = item["quote_provenance"]
    assert receipt["outcome"] == "verified"
    assert receipt["binding"] == {"mode": "message-ids",
                                  "message_ids": ["u-1", "a-2"],
                                  "roles": ["assistant", "user"]}
    assert provenance.valid_quote_receipt(receipt)


def test_a_stitched_demotion_is_not_a_quote_rejection():
    """`quote_verified: False` means the BYTES were not witnessed, and it is
    what verification_rejections ledgers as `quote-not-in-transcript`. A
    stitched quote's bytes WERE witnessed, so flipping that flag would file
    the item under a reason code it does not belong to (#376/#440)."""
    messages = [
        {"role": "user", "authored_by": "person", "content": "the alpha premise stands firm", "id": "u-1"},
        {"role": "assistant", "content": "the omega conclusion follows cleanly",
         "id": "a-2"},
    ]
    item = {"text": "claim", "trust": "verbatim", "id": "q-abc123",
            "quote": "alpha premise stands ... omega conclusion follows"}
    cp = _checkpoint(item)
    grounding.verify_quotes(
        cp, serializer._render_transcript(messages), messages,
        source_ref=_source(), transcript_hash=_HASH)

    assert item["trust"] == "inferred"
    assert item["quote_verified"] is True
    assert item["last_verified"]
    assert grounding.verification_rejections(cp) == []


def test_the_demotion_does_not_move_the_quote_miss_downgrade_count():
    """`verify_quotes` returns the number of quotes that FAILED the byte
    check. A stitched quote passed it, so folding it into that return would
    make the echo-only breakdown logged beside it stop adding up."""
    messages = [
        {"role": "user", "authored_by": "person", "content": "the alpha premise stands firm", "id": "u-1"},
        {"role": "assistant", "content": "the omega conclusion follows cleanly",
         "id": "a-2"},
    ]
    item = {"text": "claim", "trust": "verbatim",
            "quote": "alpha premise stands ... omega conclusion follows"}
    cp = _checkpoint(item)
    assert grounding.verify_quotes(
        cp, serializer._render_transcript(messages), messages,
        source_ref=_source(), transcript_hash=_HASH) == 0
    assert item["trust"] == "inferred"


def test_the_demotion_survives_a_receipt_that_could_not_be_built():
    """The verdict, not the stored receipt, is what the demotion rests on. A
    source_ref daimon cannot build a receipt from leaves the stitching fact
    just as true, and keeping `verbatim` there would mint exactly the false
    tag this change exists to stop."""
    messages = [
        {"role": "user", "authored_by": "person", "content": "the alpha premise stands firm", "id": "u-1"},
        {"role": "assistant", "content": "the omega conclusion follows cleanly",
         "id": "a-2"},
    ]
    item = {"text": "claim", "trust": "verbatim",
            "quote": "alpha premise stands ... omega conclusion follows"}
    cp = _checkpoint(item)
    grounding.verify_quotes(
        cp, serializer._render_transcript(messages), messages,
        source_ref={"version": 1, "host": "nope"}, transcript_hash=_HASH)

    assert "quote_provenance" not in item
    assert item["trust"] == "inferred"


def test_the_demotion_logs_the_content_hash_and_never_the_text(caplog):
    """serialize.log is declared exempt-no-plaintext, so the diagnostic handle
    is the content hash (#616), exactly as the quote-miss downgrade does it."""
    import logging

    from daimon_briefing import normalize

    messages = [
        {"role": "user", "authored_by": "person", "content": "the alpha premise stands firm", "id": "u-1"},
        {"role": "assistant", "content": "the omega conclusion follows cleanly",
         "id": "a-2"},
    ]
    item = {"text": "a secret-bearing claim", "trust": "verbatim",
            "quote": "alpha premise stands ... omega conclusion follows"}
    with caplog.at_level(logging.INFO, logger="daimon_briefing.serialize.grounding"):
        _verify(item, messages)

    text = caplog.text
    assert normalize.content_key("a secret-bearing claim") in text
    assert "a secret-bearing claim" not in text
    assert "alpha premise stands" not in text
    assert "stitched" in text


def test_the_briefing_renders_a_demoted_quote_as_inferred():
    """The consumer that matters: a stitched quote must stop wearing the
    checkmark. `_mark` reads the STORED tag, so the demotion is what moves
    it and no render-time rule is needed."""
    from daimon_briefing import briefing

    messages = [
        {"role": "user", "authored_by": "person", "content": "the alpha premise stands firm", "id": "u-1"},
        {"role": "assistant", "content": "the omega conclusion follows cleanly",
         "id": "a-2"},
    ]
    item = {"text": "claim", "trust": "verbatim",
            "quote": "alpha premise stands ... omega conclusion follows"}
    _verify(item, messages)

    assert briefing._mark(item) == "~ inferred"


def test_the_field_table_documents_the_demotion():
    """#827: the published contract is what an external consumer normalizes
    against. A flag that now moves the trust class while the contract still
    calls it a recording would leave every such consumer wrong."""
    shape = " ".join(dict(
        field_table.rule("item", "quote_provenance").constraints)["shape"])
    assert "demote" in shape.lower()
    assert "trust=inferred" in shape
