"""The shape of an event id, in one place that imports nothing.

`clock.new_id` mints an event id (`uuid.uuid4().hex`; `StepClock` hashes to
the same width), a peer message carries one as its `event_id`, and the
published ledger check reads one back. They are one fact: this pattern is the
shape `clock.new_id` mints. It lives in a leaf module, not in `clock`, because
`peer_messages` is held to never touching a clock (its purity test refuses the
word) and not in `marks`, which is the briefing format and nothing else.
"""

EVENT_ID_PATTERN = r"[0-9a-f]{32}"
