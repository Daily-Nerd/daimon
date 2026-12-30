"""#1587 stage 5: the checkpoint format stamp and the item walk live in
`schema`, so the store (and the field table) never reach the LLM pipeline.

Importing the store used to drag in `serializer` (transcript, ledger, llm,
fence, config) only to read `iter_items` and `PROMPT_VERSION`.
"""
import subprocess
import sys
import textwrap

from daimon_briefing import schema, serializer, store
from daimon_briefing.serialize import field_table
from daimon_briefing.surfaces import Writer


def _loaded_after(module: str) -> bool:
    """Import `module` under a bare `daimon_briefing` package (its __init__
    pulls the hooks, which import the serializer for their own reasons) and
    report whether the serializer got loaded."""
    code = textwrap.dedent(f"""
        import importlib, importlib.util, sys, types
        spec = importlib.util.find_spec("daimon_briefing")
        pkg = types.ModuleType("daimon_briefing")
        pkg.__path__ = list(spec.submodule_search_locations)
        sys.modules["daimon_briefing"] = pkg
        importlib.import_module("{module}")
        print("daimon_briefing.serializer" in sys.modules)
    """)
    out = subprocess.run([sys.executable, "-I", "-c", code], check=True,
                         capture_output=True, text=True)
    return out.stdout.strip() == "True"


def test_importing_the_store_does_not_import_the_serializer():
    assert _loaded_after("daimon_briefing.store") is False


def test_importing_the_field_table_does_not_import_the_serializer():
    assert _loaded_after("daimon_briefing.serialize.field_table") is False


def test_the_serializer_stamp_is_the_schema_stamp():
    # one definition: the old name is a same-value alias, never a second stamp
    assert schema.CHECKPOINT_FORMAT == "D-019"
    assert serializer.PROMPT_VERSION == schema.CHECKPOINT_FORMAT


def test_the_serializer_item_walk_is_the_schema_walk_items_only():
    cp = {
        "active_topic": {"text": "t"},
        "decisions": {"items": ["x", {"text": "d"}]},
        "contradictions_flagged": {"items": ["bare", {"text": "c"}]},
        "open_loops": "torn",
    }
    assert list(serializer.iter_items(cp)) == [
        item for _f, item in schema.iter_items(cp)]
    assert list(serializer.iter_items("not a dict")) == []


def test_store_stamps_the_schema_format_at_call_time(
        tmp_checkpoint_dir, sample_checkpoint, monkeypatch):
    monkeypatch.setattr(schema, "CHECKPOINT_FORMAT", "D-998")
    ck = {k: v for k, v in sample_checkpoint.items() if k != "format_version"}
    store.write_checkpoint("S-fmt", ck, writer=Writer.HUMAN)
    assert store.read_checkpoint("S-fmt")["format_version"] == "D-998"


def test_store_staleness_guard_reads_the_schema_format_at_call_time(
        tmp_checkpoint_dir, sample_checkpoint, monkeypatch):
    ck = {**sample_checkpoint, "transcript_hash": "h"}
    store.write_checkpoint("S-fmt2", ck, writer=Writer.HUMAN)
    assert store.transcript_unchanged("S-fmt2", "h") is True
    monkeypatch.setattr(schema, "CHECKPOINT_FORMAT", "D-998")
    assert store.transcript_unchanged("S-fmt2", "h") is False


def test_the_field_table_document_is_versioned_by_the_schema_format():
    assert field_table.render_document(schema.CHECKPOINT_FORMAT).count(
        f'"format_version": "{schema.CHECKPOINT_FORMAT}"') == 1
