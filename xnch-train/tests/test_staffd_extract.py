"""staffd trace JSONL is mapped onto TrainingRecords."""

import json

from xnch_train.extract.staffd_extract import (
    StaffdTurn,
    extract_staffd_traces,
    load_turns,
    turn_to_record,
)
from xnch_train.models.records import OutcomeKind, RecordSource


def _line(**overrides):
    base = {
        "seq": 1,
        "job_id": "job-1",
        "turn": 1,
        "role": "researcher",
        "model": "ornith",
        "provider": "llm-stack",
        "messages": [{"role": "system", "content": "be brief"}, {"role": "user", "content": "find x"}],
        "completion": "x is here",
        "tool_calls": None,
        "prompt_tokens": None,
        "completion_tokens": None,
        "latency_ms": 120,
        "created_at": "2026-12-23T04:52:20Z",
        "job": {"status": "done", "agent": "researcher", "delivered": 1, "result_path": "/r.md", "draft_slug": None},
    }
    base.update(overrides)
    return json.dumps(base)


def _write(tmp_path, *lines):
    path = tmp_path / "traces.jsonl"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_load_turns_parses_lines(tmp_path):
    turns = load_turns(_write(tmp_path, _line(), _line(seq=2, turn=2, completion="more")))
    assert [t.turn for t in turns] == [1, 2]
    assert turns[0].job_id == "job-1"
    assert turns[1].completion == "more"


def test_load_turns_skips_blank_lines(tmp_path):
    path = tmp_path / "traces.jsonl"
    path.write_text(_line() + "\n\n" + _line(seq=2, turn=2), encoding="utf-8")
    assert len(load_turns(path)) == 2


def test_turn_to_record_flattens_messages():
    record = turn_to_record(StaffdTurn.model_validate_json(_line()))
    assert record.trace_id == "job-1:1"
    assert record.source is RecordSource.TRACE
    assert record.input_context == "system: be brief\nuser: find x"
    assert record.output == "x is here"
    assert record.outcome is OutcomeKind.SUCCESS


def test_outcome_mapping():
    assert turn_to_record(StaffdTurn.model_validate_json(_line(job={"status": "failed"}))).outcome is OutcomeKind.FAILURE
    assert turn_to_record(StaffdTurn.model_validate_json(_line(job={"status": "awaiting_approval"}))).outcome is OutcomeKind.PARTIAL
    assert turn_to_record(StaffdTurn.model_validate_json(_line(job=None))).outcome is None


def test_extract_delivered_only_filters(tmp_path):
    path = _write(
        tmp_path,
        _line(),
        _line(seq=2, turn=2, job={"status": "failed"}),
        _line(seq=3, turn=3, job={"status": "done", "delivered": 0}),
    )
    assert len(extract_staffd_traces(path)) == 3
    got = extract_staffd_traces(path, delivered_only=True)
    assert [r.trace_id for r in got] == ["job-1:1"]


from typer.testing import CliRunner

from xnch_train.cli import app
from xnch_train.models.manifest import validate_dataset


def test_extract_staffd_cli_writes_dataset(tmp_path, settings):
    traces = _write(tmp_path, _line())
    out = tmp_path / "ds"
    result = CliRunner().invoke(app, ["extract-staffd", "--traces", str(traces), "--out", str(out)])
    assert result.exit_code == 0, result.output
    assert (out / "records.jsonl").exists()
    assert (out / "scrub_manifest.json").exists()
    assert validate_dataset(out, signoff_secret=settings.pseudonymize_secret).valid


def test_extract_staffd_cli_delivered_only(tmp_path, settings):
    traces = _write(tmp_path, _line(), _line(seq=2, turn=2, job={"status": "failed"}))
    out = tmp_path / "ds"
    result = CliRunner().invoke(
        app, ["extract-staffd", "--traces", str(traces), "--out", str(out), "--delivered-only"]
    )
    assert result.exit_code == 0, result.output
    from xnch_train.models.records import read_jsonl

    assert [r.trace_id for r in read_jsonl(out / "records.jsonl")] == ["job-1:1"]


def test_suite_staffd_cli_writes_suite(tmp_path):
    traces = _write(
        tmp_path,
        _line(role="supervisor", job={"status": "done", "agent": "researcher"}),
        _line(seq=2, turn=2, role="researcher", completion="found https://a.example/x"),
    )
    out = tmp_path / "suite.json"
    result = CliRunner().invoke(
        app,
        [
            "suite-staffd", "--traces", str(traces), "--out", str(out),
            "--per-role", "1", "--cutoff", "2026-12-01T00:00:00+00:00",
        ],
    )
    assert result.exit_code == 0, result.output
    from xnch_train.evalharness.suites import load_suite

    suite = load_suite(out)
    assert [c.role for c in suite.staffd] == ["supervisor", "researcher"]
    assert suite.staffd[1].required_markers == ["https://a.example/x"]
    assert suite.cutoff_ts.isoformat() == "2026-12-01T00:00:00+00:00"


def test_suite_staffd_cli_normalizes_naive_cutoff(tmp_path):
    traces = _write(tmp_path, _line())
    out = tmp_path / "suite.json"
    result = CliRunner().invoke(
        app, ["suite-staffd", "--traces", str(traces), "--out", str(out), "--cutoff", "2026-12-01"]
    )
    assert result.exit_code == 0, result.output
    from xnch_train.evalharness.suites import load_suite

    suite = load_suite(out)
    assert suite.cutoff_ts.tzinfo is not None
    assert suite.cutoff_ts.isoformat() == "2026-12-01T00:00:00+00:00"


def test_suite_staffd_cli_warns_when_cutoff_after_earliest_case(tmp_path):
    traces = _write(tmp_path, _line(created_at="2026-12-23T04:52:20Z"))
    out = tmp_path / "suite.json"
    result = CliRunner().invoke(
        app,
        [
            "suite-staffd", "--traces", str(traces), "--out", str(out),
            "--cutoff", "2027-01-01T00:00:00+00:00",
        ],
    )
    assert result.exit_code == 0, result.output
    combined = result.output + (result.stderr or "")
    assert "warning" in combined.lower()
    assert "temporal-split" in combined
