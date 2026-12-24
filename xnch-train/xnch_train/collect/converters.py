"""Pure text -> TrainingRecord converters."""

import hashlib
from datetime import datetime

from ..models.records import RecordSource, TrainingRecord


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def text_record(
    text: str, *, source: RecordSource, detail: str, ts: datetime
) -> TrainingRecord:
    return TrainingRecord(
        trace_id=f"{detail}:{_digest(text)}",
        ts=ts,
        source=source,
        output=text,
        source_detail=detail,
    )


def code_text(path: str, content: str) -> str:
    return f"# path: {path}\n{content}"


def transcript_text(turns: list[tuple[str, str]]) -> str:
    return "\n".join(f"{role}: {content}" for role, content in turns)
