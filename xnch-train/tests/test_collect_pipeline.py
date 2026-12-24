"""collect pipeline: filtering, dedup, caps, dataset write, transfer/prune."""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from xnch_train.collect.pipeline import (
    build_dataset,
    cap_records,
    dedup_records,
    filter_records,
    transfer_and_prune,
)
from xnch_train.models.manifest import validate_dataset
from xnch_train.models.records import RecordSource, TrainingRecord

TS = datetime(2026, 12, 23, tzinfo=timezone.utc)


def _rec(text: str, source: RecordSource = RecordSource.DOC, detail: str = "d") -> TrainingRecord:
    return TrainingRecord(trace_id=f"{detail}:1", ts=TS, source=source, output=text, source_detail=detail)


def test_filter_records_bounds() -> None:
    records = [_rec("x" * 99), _rec("x" * 100), _rec("x" * 100_001)]
    assert [len(r.output) for r in filter_records(records)] == [100]


def test_dedup_keeps_first() -> None:
    records = [_rec("same", detail="a"), _rec("same", detail="b"), _rec("other", detail="c")]
    assert [r.source_detail for r in dedup_records(records)] == ["a", "c"]


def test_cap_total_and_code(monkeypatch) -> None:
    big = "x" * (1024 * 1024)
    records = [_rec(big, source=RecordSource.CODE)] * 3 + [_rec(big, source=RecordSource.DOC)] * 3
    capped = cap_records(records, max_total_mb=3, code_max_mb=1)
    code = [r for r in capped if r.source is RecordSource.CODE]
    docs = [r for r in capped if r.source is RecordSource.DOC]
    assert len(code) == 1
    assert len(docs) == 2


def test_build_dataset_roundtrip(tmp_path: Path) -> None:
    out = build_dataset(
        [_rec("plenty of text " * 20)], tmp_path / "ds",
        signoff_secret="s3cret", scrub_key=b"k",
    )
    assert (out / "records.jsonl").exists()
    assert validate_dataset(out, signoff_secret="s3cret").valid


def test_build_dataset_refuses_empty(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        build_dataset([], tmp_path / "ds", signoff_secret="s", scrub_key=b"k")


def test_build_dataset_pseudonymizes_source_detail(tmp_path: Path) -> None:
    record = _rec("plenty of text " * 20, detail="docs/alice@example.com.md")
    out = build_dataset(
        [record], tmp_path / "ds", signoff_secret="s3cret", scrub_key=b"k",
    )
    written = (out / "records.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(written) == 1
    row = json.loads(written[0])
    assert "<id:" in row["source_detail"]
    assert "alice@example.com" not in row["source_detail"]
    assert "<id:" in row["trace_id"]
    assert "alice@example.com" not in row["trace_id"]
    assert row["trace_id"].endswith(":1")


def test_transfer_and_prune(tmp_path: Path) -> None:
    dataset = tmp_path / "ds"
    dataset.mkdir()
    (dataset / "records.jsonl").write_text("{}\n")
    staging = tmp_path / "staging"
    staging.mkdir()
    calls: list[list[str]] = []

    def runner(cmd: list[str]) -> int:
        calls.append(cmd)
        return 0

    transfer_and_prune(dataset, remote="node-b:~/xtrain-data", staging=staging, runner=runner)
    assert calls[0][0] == "rsync"
    assert not staging.exists()


def test_transfer_failure_keeps_staging(tmp_path: Path) -> None:
    dataset = tmp_path / "ds"
    dataset.mkdir()
    staging = tmp_path / "staging"
    staging.mkdir()

    def runner(cmd: list[str]) -> int:
        return 12

    with pytest.raises(RuntimeError):
        transfer_and_prune(dataset, remote="r", staging=staging, runner=runner)
    assert staging.exists()
