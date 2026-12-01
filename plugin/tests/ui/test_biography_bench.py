import json
from collections import Counter
from pathlib import Path

from tests.ui.scope import scoped
from tests.ui.conftest import make_checkpoint

BENCH_ID = "o-beeecc0beeecc0"


def test_flat_scan_cost_60_sessions_with_cross_project_noise(tmp_path,
                                                             monkeypatch):
    """Spec o-7b14d1fb03e7: measure the flat-scan cost of item_biography.
    Real deployment shape: the shared flat dir holds many projects' files
    (162 today, only 3 ours) and project_history parses every one to filter
    by slug — so noise files dominate the cost and MUST be in the fixture.

    The cost is pinned by what the scan READS, not by the clock: a wall-clock
    budget tuned to one machine failed on loaded CI runners (203 to 385ms
    against a 200ms bar) while the bytes did not change. Every flat file is
    parsed once to filter by project (listing), and a target session once more
    to open it, so a noise file is read at most once and a target at most
    twice. A scan that re-listed per session would read each file once per
    target session instead. Timing is printed, never asserted."""
    d = tmp_path / "checkpoints"
    d.mkdir()
    slug = "-tmp-proj"
    (d / slug).mkdir()

    for i in range(60):
        cp = make_checkpoint(
            created=f"2026-06-{(i % 28) + 1:02d}T10:00:00Z",
            topic=f"session {i}", session_id=f"sess-{i:04d}",
            open_questions=[
                {"text": "benched item", "id": BENCH_ID, "trust": "verbatim",
                 "quote": "measured, not guessed"}] + [
                {"text": f"filler {j}", "id": f"o-{j:06d}{i:06d}"} for j in range(20)],
        )
        cp["project_slug"] = slug
        (d / f"sess-{i:04d}.json").write_text(json.dumps(cp))

    for i in range(100):
        cp = make_checkpoint(created="2026-07-01T10:00:00Z",
                             topic=f"noise {i}", session_id=f"noise-{i:04d}",
                             open_questions=[
                                 {"text": f"noise q {j}", "id": f"o-n{j:05d}{i:05d}"}
                                 for j in range(20)])
        cp["project_slug"] = f"-other-{i % 10}"
        (d / f"noise-{i:04d}.json").write_text(json.dumps(cp))

    reads = Counter()
    real_read_text = Path.read_text

    def counting(self, *a, **k):
        if self.suffix == ".json" and self.parent == d:
            reads[self.name] += 1
        return real_read_text(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", counting)
    got = scoped(d).item_biography(slug, BENCH_ID)

    assert got["ok"] is True
    assert len(got["trust_anatomy"]["chain"]) == 60
    noise = {n: c for n, c in reads.items() if n.startswith("noise-")}
    target = {n: c for n, c in reads.items() if n.startswith("sess-")}
    assert len(noise) == 100 and len(target) == 60, (
        "measurement is void unless the scan saw every fixture file")
    print(f"\nflat-scan cost: {sum(reads.values())} file reads over 160 files "
          f"(60 target sessions, 100 cross-project noise)")
    assert max(noise.values()) == 1, (
        f"{sum(c > 1 for c in noise.values())} cross-project files were "
        f"parsed more than once")
    assert max(target.values()) <= 2, (
        f"{sum(c > 2 for c in target.values())} session files were read "
        f"more than twice (list, then open)")
