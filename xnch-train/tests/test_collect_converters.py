"""collect converters: text -> TrainingRecord mapping."""

from datetime import datetime, timezone

from xnch_train.collect.converters import code_text, text_record, transcript_text
from xnch_train.models.records import RecordSource

TS = datetime(2026, 12, 23, tzinfo=timezone.utc)


def test_text_record_shape() -> None:
    rec = text_record("hello world", source=RecordSource.DOC, detail="docs/a.md", ts=TS)
    assert rec.output == "hello world"
    assert rec.input_context == ""
    assert rec.source is RecordSource.DOC
    assert rec.source_detail == "docs/a.md"
    assert rec.trace_id.startswith("docs/a.md:")
    assert len(rec.trace_id.split(":")[-1]) == 12
    assert rec.ts == TS


def test_text_record_dedup_key_is_content_addressed() -> None:
    a = text_record("same text", source=RecordSource.DOC, detail="x", ts=TS)
    b = text_record("same text", source=RecordSource.CODE, detail="y", ts=TS)
    assert a.trace_id.split(":")[-1] == b.trace_id.split(":")[-1]


def test_code_text_adds_path_header() -> None:
    assert code_text("src/a.py", "print(1)\n") == "# path: src/a.py\nprint(1)\n"


def test_transcript_text_joins_turns() -> None:
    assert transcript_text([("user", "hi"), ("assistant", "hello")]) == "user: hi\nassistant: hello"
