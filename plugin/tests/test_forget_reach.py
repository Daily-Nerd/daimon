"""PR 12: a deleter reports its own reach, judged by a read afterwards.

`scrub_content_key` and `recall.refresh_store_caches`
used to swallow every failure and return only what they rewrote, so a file
that could not be written looked like a clean sweep. Each now returns a
`jsonl.Reached`, and the failure is made with a real unwritable directory,
never a patched raise.
"""

from daimon_briefing import config, jsonl, normalize, store
from daimon_briefing.surfaces import Writer

PROJECT = "/p/forget-reach"
VALUE = "zqxreachcanary7741 the payroll export token lives in vault七"
KEEPER = "an unrelated decision that must survive"
KEY = normalize.content_key(VALUE)


def _cp(sid, items):
    return {"session_id": sid, "created": "2026-08-01T00:00:00Z",
            "working_context": {"recent_decisions": [
                {"text": t, "trust": "inferred"} for t in items]}}


def _seed(sessions=("S1", "S2")):
    for sid in sessions:
        store.write_checkpoint(sid, _cp(sid, [VALUE, KEEPER]),
                               project_dir=PROJECT, writer=Writer.HUMAN)
    return config.checkpoint_dir() / store.project_slug(PROJECT)


def test_scrub_content_key_reports_what_it_rewrote_and_that_it_reached(
        tmp_checkpoint_dir):
    bucket = _seed()
    got = store.scrub_content_key(KEY, project_dir=PROJECT)
    assert isinstance(got, jsonl.Reached)
    assert got.reached is True
    assert len(got) >= 2 and all(p.endswith(".json") for p in got)
    # enumerated from the directory, never from the scrubber's own walk
    assert not any(VALUE in p.read_text(encoding="utf-8")
                   for p in bucket.glob("*.json"))


def test_scrub_content_key_is_unreached_when_a_surface_cannot_be_written(
        tmp_checkpoint_dir, locked):
    bucket = _seed()
    locked(bucket)
    locked(config.checkpoint_dir())      # the flat pointers live here
    got = store.scrub_content_key(KEY, project_dir=PROJECT)
    assert got.reached is False
    assert list(got) == []
    assert got.detail == "unwritable"
    assert VALUE in (bucket / "latest.json").read_text(encoding="utf-8")


def test_scrub_content_key_is_unreached_for_a_surface_it_cannot_read(
        tmp_checkpoint_dir):
    bucket = _seed(("S1",))
    (bucket / "S9.json").write_bytes(b'{"project_slug": "x", "truncated": ')
    got = store.scrub_content_key(KEY, project_dir=PROJECT)
    assert got.reached is False
    assert got.detail == "unreadable"


def test_scrub_content_key_with_nothing_to_scrub_is_reached(tmp_checkpoint_dir):
    _seed()
    store.scrub_content_key(KEY, project_dir=PROJECT)
    again = store.scrub_content_key(KEY, project_dir=PROJECT)
    assert again.reached is True and list(again) == []
