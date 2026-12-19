"""CHANGELOG.md holds release sections only.

release-please owns the file: it writes one `## [x.y.z]` section per release
from the commit subjects. A hand-written section (an `## Unreleased` block,
say) is never moved into a release by release-please, so it sits above every
new release and keeps describing changes that have already shipped. User-facing
prose belongs in the docs and the PR body.
"""

import re
from pathlib import Path

CHANGELOG = Path(__file__).parents[2] / "CHANGELOG.md"
RELEASE_HEADING = re.compile(r"## \[\d+\.\d+\.\d+\]")


def headings_outside_releases(text: str) -> list[str]:
    return [line for line in text.splitlines()
            if line.startswith("## ") and not RELEASE_HEADING.match(line)]


def test_every_second_level_heading_is_a_release():
    assert headings_outside_releases(CHANGELOG.read_text(encoding="utf-8")) == []


def test_a_hand_written_section_is_caught():
    text = "# Changelog\n\n## Unreleased\n\nprose\n\n## [1.0.0](x) (2026-01-01)\n"
    assert headings_outside_releases(text) == ["## Unreleased"]
