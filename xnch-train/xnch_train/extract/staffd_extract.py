"""Ingest staffd trace JSONL exports into TrainingRecords."""

from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field

from ..models.records import OutcomeKind, RecordSource, TrainingRecord


class StaffdTurn(BaseModel):
    seq: int
    job_id: str
    turn: int
    role: str | None = None
    model: str | None = None
    provider: str | None = None
    messages: list[dict] = Field(default_factory=list)
    completion: str = ""
    tool_calls: list[dict] | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    latency_ms: int | None = None
    created_at: datetime
    job: dict | None = None


def load_turns(path: Path) -> list[StaffdTurn]:
    turns: list[StaffdTurn] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            turns.append(StaffdTurn.model_validate_json(line))
    return turns


def _outcome(job: dict | None) -> OutcomeKind | None:
    if not job:
        return None
    status = job.get("status")
    if status == "failed":
        return OutcomeKind.FAILURE
    if status == "awaiting_approval":
        return OutcomeKind.PARTIAL
    if status == "done":
        return OutcomeKind.SUCCESS
    return None


def _delivered(turn: StaffdTurn) -> bool:
    job = turn.job or {}
    return job.get("status") == "done" and bool(job.get("delivered"))


def turn_to_record(turn: StaffdTurn) -> TrainingRecord:
    prompt = "\n".join(
        f"{m.get('role', 'user')}: {m.get('content', '')}" for m in turn.messages
    )
    return TrainingRecord(
        trace_id=f"{turn.job_id}:{turn.turn}",
        ts=turn.created_at,
        source=RecordSource.TRACE,
        input_context=prompt,
        output=turn.completion,
        outcome=_outcome(turn.job),
    )


def extract_staffd_traces(path: Path, *, delivered_only: bool = False) -> list[TrainingRecord]:
    turns = load_turns(path)
    if delivered_only:
        turns = [t for t in turns if _delivered(t)]
    return [turn_to_record(t) for t in turns]
