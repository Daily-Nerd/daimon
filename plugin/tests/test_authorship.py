"""#1458: the transcript boundary decides who wrote a message, once.

Fixtures under tests/fixtures/authorship_* are trimmed from real host rows
(shapes only: every text is synthetic, scar 0097).
"""

import json
from pathlib import Path

from daimon_briefing import transcript

FIXTURES = Path(__file__).parent / "fixtures"
CLAUDE = FIXTURES / "authorship_claude_mixed.jsonl"


def _rows(path):
    return [json.loads(line) for line in path.read_text().splitlines()
            if line.strip()]


# ---- step 1: a request blob is not a turn ------------------------------------

def test_a_request_blob_is_excluded_even_though_it_names_a_user_role():
    blob = next(r for r in _rows(CLAUDE) if r["type"] == "api-request-blob")
    assert blob["message"]["role"] == "user"
    assert transcript.excluded_reason(blob) == "api-request-blob"


def test_a_blob_never_reaches_the_messages_and_coverage_stays_available():
    detailed = transcript.from_file_detailed(CLAUDE)
    assert not any("SYNTH blob replay" in m["content"]
                   for m in detailed["messages"])
    assert detailed["account"].excluded["api-request-blob"] == 1
    assert detailed["coverage"]["available"] is True, detailed["coverage"]
