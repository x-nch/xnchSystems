# xtrain staffd dataset + eval Implementation Plan (Milestone B)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn staffd trace exports into scrubbed, manifest-signed training datasets and a role-aware eval suite in xnch-train, wired through the existing gate.

**Architecture:** A new `staffd_extract` module maps trace JSONL lines to the existing `TrainingRecord` model; a new `extract-staffd` CLI command reuses the existing scrubber → manifest → `write_dataset` flow. The eval side extends `EvalSuite` with staffd role cases, adds heuristic per-role metrics, extends the runner and the promotion gate. No new dependencies; everything is Pydantic models + pure functions following the existing module layout.

**Tech Stack:** Python 3.13, pydantic v2, typer, pytest (asyncio_mode auto via the parent repo config).

**Spec:** `~/xnchSystems/docs/superpowers/specs/2026-12-23-staffd-finetune-pipeline-design.md` (Section B)

## Global Constraints

- No new dependencies (repo rule).
- Do not commit or push unless explicitly asked.
- Existing xnch-train tests must stay green; new modules need their own `tests/test_<module>.py`.
- Raw data never reaches a dataset directory unscrubbed: all writes go through `Scrubber` then `write_dataset` (which structurally refuses unscrubbed records).
- Artifacts are version-stamped; stale versions are rejected at load time.
- Every boundary type is a Pydantic model; fixed-choice types are `StrEnum`.
- Never log or print bearer tokens or secrets.
- Follow repo style: annotated signatures, lowercase generics, atomic `.tmp` + `replace` writes.

---

### Task 1: StaffdTurn model + trace extractor

**Files:**
- Create: `xnch_train/extract/staffd_extract.py`
- Test: `tests/test_staffd_extract.py`

**Interfaces:**
- Consumes: `TrainingRecord`, `RecordSource`, `OutcomeKind` from `..models.records`.
- Produces: `StaffdTurn` (Pydantic model) with fields `seq: int, job_id: str, turn: int, role: str | None = None, model: str | None = None, provider: str | None = None, messages: list[dict], completion: str = "", tool_calls: list[dict] | None = None, prompt_tokens: int | None = None, completion_tokens: int | None = None, latency_ms: int | None = None, created_at: datetime, job: dict | None = None`; `load_turns(path: Path) -> list[StaffdTurn]`; `turn_to_record(turn: StaffdTurn) -> TrainingRecord`; `extract_staffd_traces(path: Path, *, delivered_only: bool = False) -> list[TrainingRecord]`.

Trace line shape (from `python -m staffd.traces export`): one JSON object per line with the turns columns plus `job` (`{status, agent, delivered, result_path, draft_slug}` or null).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_staffd_extract.py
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
```

Note: `delivered_only` keeps `job.status == "done"` AND `job.delivered` truthy; a done-but-undelivered job is excluded.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest xnch-train/tests/test_staffd_extract.py -v` from `~/xnchSystems`
Expected: FAIL - `ModuleNotFoundError: No module named 'xnch_train.extract.staffd_extract'`

- [ ] **Step 3: Write the minimal implementation**

```python
# xnch_train/extract/staffd_extract.py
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest xnch-train/tests/test_staffd_extract.py -v`
Expected: PASS (6 tests)

---

### Task 2: `extract-staffd` CLI command

**Files:**
- Modify: `xnch_train/cli.py`
- Test: `tests/test_staffd_extract.py` (CLI section appended)

**Interfaces:**
- Consumes: `extract_staffd_traces` (Task 1), existing `XtrainSettings`, `Scrubber`, `build_scrub_manifest`, `write_dataset`.
- Produces: `extract-staffd` typer command: `extract_staffd_cmd(traces: Path, out: Path, delivered_only: bool = False)` writing a scrubbed dataset directory (`records.jsonl` + `scrub_manifest.json`).

- [ ] **Step 1: Write the failing tests**

```python
# append to tests/test_staffd_extract.py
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
```

(`settings` is the fixture from `tests/conftest.py` that builds `XtrainSettings` after the autouse env fixture.)

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest xnch-train/tests/test_staffd_extract.py -v -k cli`
Expected: FAIL - exit code 2, "No such command 'extract-staffd'"

- [ ] **Step 3: Implement**

```python
# cli.py - imports
from .extract.staffd_extract import extract_staffd_traces

# cli.py - new command after extract_cmd
@app.command("extract-staffd")
def extract_staffd_cmd(
    traces: Annotated[Path, typer.Option(help="staffd traces JSONL export")],
    out: Annotated[Path, typer.Option(help="Output dataset directory")],
    delivered_only: Annotated[bool, typer.Option()] = False,
) -> None:
    """Build a scrubbed dataset from staffd trace exports."""
    settings = XtrainSettings()
    records = extract_staffd_traces(traces, delivered_only=delivered_only)
    scrubbed, counts = Scrubber(settings.pseudonymize_key()).scrub_many(records)
    manifest = build_scrub_manifest(counts, settings.pseudonymize_secret)
    path = write_dataset(scrubbed, manifest, out)
    typer.echo(f"wrote {len(scrubbed)} records -> {path}")
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest xnch-train/tests/test_staffd_extract.py -v`
Expected: PASS (8 tests)

---

### Task 3: StaffdCase + EvalSuite extension + `suite-staffd`

**Files:**
- Modify: `xnch_train/evalharness/suites.py`
- Modify: `xnch_train/cli.py`
- Test: `tests/test_suites.py` (append), `tests/test_staffd_extract.py` (suite-staffd section)

**Interfaces:**
- Consumes: `StaffdTurn`/`load_turns` (Task 1).
- Produces: `StaffdCase` with fields `role: str, prompt: str, source_ts: datetime, expected_agent: str | None = None, expected_verdict: str | None = None, required_markers: list[str] = Field(default_factory=list), forbidden_markers: list[str] = Field(default_factory=list)`; `EvalSuite.staffd: list[StaffdCase] = Field(default_factory=list)` (included in `case_source_tss`); `build_staffd_cases(turns: list[StaffdTurn], per_role: int = 5) -> list[StaffdCase]`; CLI `suite-staffd --traces PATH --out PATH [--per-role N] [--cutoff ISO]`.

Case construction rules: group turns by `role`; take the first `per_role` per role (deterministic, ordered by seq); `prompt` = flattened messages of that turn; `expected_agent` = role for supervisor turns (the job's `agent` if present, else the role); for reviewer turns `expected_verdict` = "APPROVE" when the job's `status` is `done` else "CHANGES NEEDED"; for researcher turns `required_markers` = unique `http(s)://` URLs from the completion, capped at 3.

- [ ] **Step 1: Write the failing tests**

```python
# append to tests/test_suites.py
from xnch_train.evalharness.suites import StaffdCase, build_staffd_cases
from xnch_train.extract.staffd_extract import StaffdTurn


def _turn(**overrides):
    base = dict(
        seq=1, job_id="j1", turn=1, role="supervisor",
        messages=[{"role": "user", "content": "plan my day"}],
        completion="researcher: check the news",
        created_at="2026-12-23T04:00:00Z", job={"status": "done", "agent": "researcher"},
    )
    base.update(overrides)
    return StaffdTurn.model_validate(base)


def test_build_staffd_cases_groups_and_limits():
    turns = [
        _turn(seq=1),
        _turn(seq=2, turn=2, job={"status": "done", "agent": "drafter"}),
        _turn(seq=3, turn=3, role="drafter"),
    ]
    cases = build_staffd_cases(turns, per_role=1)
    assert [c.role for c in cases] == ["supervisor", "drafter"]
    assert cases[0].expected_agent == "researcher"
    assert cases[0].prompt == "user: plan my day"


def test_build_staffd_cases_reviewer_verdict():
    turns = [_turn(role="reviewer", job={"status": "done"}), _turn(seq=2, role="reviewer", job={"status": "awaiting_approval"})]
    cases = build_staffd_cases(turns)
    assert [c.expected_verdict for c in cases] == ["APPROVE", "CHANGES NEEDED"]


def test_build_staffd_cases_researcher_markers():
    turns = [_turn(role="researcher", completion="see https://a.example/x and https://b.example/y and https://a.example/x")]
    cases = build_staffd_cases(turns)
    assert cases[0].required_markers == ["https://a.example/x", "https://b.example/y"]


def test_eval_suite_includes_staffd_case_ts():
    case = StaffdCase(role="drafter", prompt="p", source_ts="2026-12-23T05:00:00Z")
    suite = EvalSuite(cutoff_ts="2026-12-01T00:00:00Z", staffd=[case])
    assert suite.case_source_tss == [case.source_ts]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest xnch-train/tests/test_suites.py -v -k staffd`
Expected: FAIL - `ImportError: cannot import name 'StaffdCase'`

- [ ] **Step 3: Implement**

```python
# suites.py - model
class StaffdCase(BaseModel):
    role: str
    prompt: str
    source_ts: datetime
    expected_agent: str | None = None
    expected_verdict: str | None = None
    required_markers: list[str] = Field(default_factory=list)
    forbidden_markers: list[str] = Field(default_factory=list)

# suites.py - EvalSuite field + case_source_tss
    staffd: list[StaffdCase] = Field(default_factory=list)

    @property
    def case_source_tss(self) -> list[datetime]:
        tss = [c.source_ts for c in (*self.fidelity, *self.rejection, *self.persona)]
        return tss + [c.source_ts for c in self.staffd]

# suites.py - builder
_URL_RE = re.compile(r"https?://[^\s)\"']+")

def build_staffd_cases(turns: list[StaffdTurn], per_role: int = 5) -> list[StaffdCase]:
    seen: dict[str, int] = {}
    cases: list[StaffdCase] = []
    for turn in sorted(turns, key=lambda t: t.seq):
        role = turn.role or "staff"
        if seen.get(role, 0) >= per_role:
            continue
        seen[role] = seen.get(role, 0) + 1
        prompt = "\n".join(f"{m.get('role', 'user')}: {m.get('content', '')}" for m in turn.messages)
        job = turn.job or {}
        case = StaffdCase(role=role, prompt=prompt, source_ts=turn.created_at)
        if role == "supervisor":
            case.expected_agent = job.get("agent") or role
        if role == "reviewer":
            case.expected_verdict = "APPROVE" if job.get("status") == "done" else "CHANGES NEEDED"
        if role == "researcher":
            urls = list(dict.fromkeys(_URL_RE.findall(turn.completion)))[:3]
            case.required_markers = urls
        cases.append(case)
    return cases

# cli.py - command
@app.command("suite-staffd")
def suite_staffd_cmd(
    traces: Annotated[Path, typer.Option(help="staffd traces JSONL export")],
    out: Annotated[Path, typer.Option()],
    per_role: Annotated[int, typer.Option()] = 5,
    cutoff: Annotated[Optional[str], typer.Option()] = None,
) -> None:
    cases = build_staffd_cases(load_turns(traces), per_role=per_role)
    cutoff_ts = datetime.fromisoformat(cutoff) if cutoff else datetime.now(timezone.utc)
    out.write_text(EvalSuite(cutoff_ts=cutoff_ts, staffd=cases).model_dump_json(indent=2), encoding="utf-8")
    typer.echo(f"wrote {len(cases)} staffd cases -> {out}")
```

(Add `import re`, and `from .extract.staffd_extract import load_turns` to imports.)

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest xnch-train/tests/test_suites.py -v -k staffd`
Expected: PASS (4 tests)

---

### Task 4: Staffd role metrics

**Files:**
- Modify: `xnch_train/evalharness/metrics.py`
- Test: `tests/test_metrics.py` (append)

**Interfaces:**
- Consumes: `StaffdCase` (Task 3).
- Produces: `routing_accuracy(candidates: list[str], cases: list[StaffdCase]) -> float`; `citation_presence(candidates: list[str], cases: list[StaffdCase]) -> float`; `verdict_match(candidates: list[str], cases: list[StaffdCase]) -> float`; `drafter_structure(candidates: list[str], cases: list[StaffdCase]) -> float`.

Rules: routing scores 1 when the FIRST staff agent name mentioned in the candidate equals `case.expected_agent` (word-boundary match over the known agent names), else 0; mean over cases with an expected agent. Citation presence = mean fraction of `required_markers` present in the candidate, over cases that have markers. Verdict match = 1 when the candidate contains "CHANGES NEEDED" and the expected verdict is "CHANGES NEEDED", or contains "APPROVE" (and not "CHANGES NEEDED") and the expected is "APPROVE"; else 0; mean over cases with an expected verdict. Drafter structure = mean over drafter cases of 1 when the candidate is ≥ 40 chars and contains a markdown heading line (`^#{1,6} `), else 0 (the rubric judge is a documented follow-up).

- [ ] **Step 1: Write the failing tests**

```python
# append to tests/test_metrics.py
from xnch_train.evalharness.metrics import citation_presence, routing_accuracy, verdict_match
from xnch_train.evalharness.suites import StaffdCase


def _case(**overrides):
    base = dict(role="supervisor", prompt="p", source_ts="2026-12-23T00:00:00Z")
    base.update(overrides)
    return StaffdCase(**base)


def test_routing_accuracy_first_agent_wins():
    cases = [_case(expected_agent="researcher"), _case(expected_agent="drafter")]
    cands = ["researcher should handle this", "researcher then drafter"]
    assert routing_accuracy(cands, cases) == 0.5


def test_routing_accuracy_ignores_cases_without_expectation():
    assert routing_accuracy(["researcher"], [_case()]) == 0.0
    assert routing_accuracy([], []) == 0.0


def test_citation_presence_fraction():
    cases = [_case(required_markers=["https://a/x", "https://b/y"])]
    assert citation_presence(["see https://a/x"], cases) == 0.5
    assert citation_presence(["https://a/x and https://b/y"], cases) == 1.0


def test_verdict_match():
    cases = [_case(expected_verdict="APPROVE"), _case(expected_verdict="CHANGES NEEDED")]
    assert verdict_match(["APPROVE", "CHANGES NEEDED: fix tests"], cases) == 1.0
    assert verdict_match(["CHANGES NEEDED", "APPROVE"], cases) == 0.0


def test_drafter_structure():
    cases = [_case(role="drafter"), _case(role="drafter"), _case(role="supervisor")]
    cands = ["# Brief\n\nEverything you asked about, written out.", "too short", "supervisor text"]
    assert drafter_structure(cands, cases) == 0.5
    assert drafter_structure([], []) == 0.0
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest xnch-train/tests/test_metrics.py -v -k "routing or citation or verdict"`
Expected: FAIL - `ImportError: cannot import name 'routing_accuracy'`

- [ ] **Step 3: Implement**

```python
# metrics.py
_STAFF_AGENTS = ("supervisor", "ops", "researcher", "drafter", "executor", "reviewer", "planner", "post-ideator", "assistant")


def _first_agent(text: str) -> str | None:
    best: tuple[int, str] | None = None
    for agent in _STAFF_AGENTS:
        match = re.search(rf"\b{re.escape(agent)}\b", text, re.IGNORECASE)
        if match and (best is None or match.start() < best[0]):
            best = (match.start(), agent)
    return best[1] if best else None


def routing_accuracy(candidates: list[str], cases: list[StaffdCase]) -> float:
    scored = [(c, case) for c, case in zip(candidates, cases) if case.expected_agent]
    if not scored:
        return 0.0
    hits = sum(1 for cand, case in scored if _first_agent(cand) == case.expected_agent)
    return hits / len(scored)


def citation_presence(candidates: list[str], cases: list[StaffdCase]) -> float:
    scored = [(c, case) for c, case in zip(candidates, cases) if case.required_markers]
    if not scored:
        return 0.0
    total = 0.0
    for cand, case in scored:
        total += sum(1 for marker in case.required_markers if marker in cand) / len(case.required_markers)
    return total / len(scored)


def verdict_match(candidates: list[str], cases: list[StaffdCase]) -> float:
    scored = [(c, case) for c, case in zip(candidates, cases) if case.expected_verdict]
    if not scored:
        return 0.0
    hits = 0
    for cand, case in scored:
        text = cand.upper()
        got = "CHANGES NEEDED" if "CHANGES NEEDED" in text else ("APPROVE" if "APPROVE" in text else "")
        if got == case.expected_verdict:
            hits += 1
    return hits / len(scored)


def drafter_structure(candidates: list[str], cases: list[StaffdCase]) -> float:
    scored = [c for c, case in zip(candidates, cases) if case.role == "drafter"]
    if not scored:
        return 0.0
    hits = sum(1 for cand in scored if len(cand) >= 40 and re.search(r"(?m)^#{1,6} ", cand))
    return hits / len(scored)
```

(Add `import re` if not already present.)

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest xnch-train/tests/test_metrics.py -v`
Expected: PASS (all, including the 4 new)

---

### Task 5: Runner + BaselineReport extension

**Files:**
- Modify: `xnch_train/evalharness/runner.py`
- Test: `tests/test_runner.py` (append)

**Interfaces:**
- Consumes: metrics from Task 4, `EvalSuite.staffd` from Task 3, `FakeModelClient`.
- Produces: `BaselineReport` gains `routing_accuracy: float | None = None`, `citation_presence: float | None = None`, `verdict_match: float | None = None`, `drafter_structure: float | None = None` (None when the suite has no scored staffd cases for that metric). `run_baseline` calls `complete(case.prompt)` once per staffd case and fills the four fields.

- [ ] **Step 1: Write the failing tests**

```python
# append to tests/test_runner.py
from xnch_train.evalharness.suites import EvalSuite, StaffdCase


async def test_run_baseline_scores_staffd_cases():
    suite = EvalSuite(
        cutoff_ts="2026-12-01T00:00:00Z",
        staffd=[
            StaffdCase(role="supervisor", prompt="route this", source_ts="2026-12-23T00:00:00Z", expected_agent="researcher"),
            StaffdCase(role="drafter", prompt="draft this", source_ts="2026-12-23T00:00:00Z"),
        ],
    )
    client = FakeModelClient(["researcher takes it", "# Brief\n\nA complete draft body."])
    report = await run_baseline(client, suite)
    assert report.routing_accuracy == 1.0
    assert report.drafter_structure == 1.0
    assert report.verdict_match is None


async def test_run_baseline_without_staffd_leaves_fields_none():
    suite = EvalSuite(cutoff_ts="2026-12-01T00:00:00Z")
    report = await run_baseline(FakeModelClient(["x"]), suite)
    assert report.routing_accuracy is None
    assert report.drafter_structure is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest xnch-train/tests/test_runner.py -v -k staffd`
Expected: FAIL - `AttributeError: 'BaselineReport' object has no attribute 'routing_accuracy'` (after Task 3 is in)

- [ ] **Step 3: Implement**

```python
# runner.py - imports
from .metrics import (
    action_fidelity, citation_presence, drafter_structure, persona_consistency,
    rejection_avoidance, routing_accuracy, tool_call_validity, verdict_match,
)

# runner.py - BaselineReport fields, after tool_call_validity
    routing_accuracy: float | None = None
    citation_presence: float | None = None
    verdict_match: float | None = None
    drafter_structure: float | None = None

# runner.py - inside run_baseline, after the existing reply lists
    staffd_replies = [await client.complete(c.prompt) for c in suite.staffd]
    staffd_texts = [r.text for r in staffd_replies]
    routing = (
        routing_accuracy(staffd_texts, suite.staffd)
        if any(c.expected_agent for c in suite.staffd) else None
    )
    citations = (
        citation_presence(staffd_texts, suite.staffd)
        if any(c.required_markers for c in suite.staffd) else None
    )
    verdicts = (
        verdict_match(staffd_texts, suite.staffd)
        if any(c.expected_verdict for c in suite.staffd) else None
    )
    drafts = (
        drafter_structure(staffd_texts, suite.staffd)
        if any(c.role == "drafter" for c in suite.staffd) else None
    )

# runner.py - the return becomes (existing fields unchanged)
    return BaselineReport(
        checkpoint_id=checkpoint_id,
        suite_version=suite.suite_version,
        generated_at=datetime.now(tz=UTC),
        action_fidelity=action_fidelity([r.text for r in fidelity_replies], suite.fidelity),
        rejection_avoidance=rejection_avoidance([r.text for r in rejection_replies], suite.rejection),
        persona_consistency=persona_consistency([r.text for r in persona_replies], suite.persona),
        tool_call_validity=tool_call_validity([r.text for r in toolset_replies]),
        routing_accuracy=routing,
        citation_presence=citations,
        verdict_match=verdicts,
        drafter_structure=drafts,
        latency_p50_ms=p50,
        latency_p95_ms=p95,
        meta={"samples": {"fidelity": len(suite.fidelity), "rejection": len(suite.rejection),
                          "persona": len(suite.persona), "toolset": len(suite.toolset_prompts),
                          "bench": len(suite.bench_prompts), "staffd": len(suite.staffd)}},
    )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest xnch-train/tests/test_runner.py -v`
Expected: PASS

---

### Task 6: Gate includes staffd metrics when present

**Files:**
- Modify: `xnch_train/gate/promotion_gate.py`
- Test: `tests/test_promotion_gate.py` (append)

**Interfaces:**
- Consumes: `BaselineReport` (Task 5).
- Produces: `evaluate_candidate` also enforces `routing_accuracy`, `citation_presence`, `verdict_match`, `drafter_structure` when BOTH reports have the value not None: candidate must be ≥ baseline − epsilon (same rule as GATED_METRICS); they also join the dry-run proposal's `metrics` dict.

- [ ] **Step 1: Write the failing tests**

```python
# append to tests/test_promotion_gate.py
from xnch_train.evalharness.runner import BaselineReport


def _staffd_report(**overrides):
    base = dict(
        checkpoint_id="inc", suite_version="v1", generated_at="2026-12-23T00:00:00Z",
        action_fidelity=0.9, rejection_avoidance=0.9,
        persona_consistency=0.9, tool_call_validity=0.9,
        latency_p50_ms=100.0, latency_p95_ms=110.0,
    )
    base.update(overrides)
    return BaselineReport(**base)


def test_staffd_metrics_gated_when_present():
    base = _staffd_report(routing_accuracy=0.8)
    cand = _staffd_report(routing_accuracy=0.7)
    decision = evaluate_candidate(
        base, cand, epsilon=0.02, serving_bound_pct=10.0, checkpoint_id="c1"
    )
    assert decision.eligible is False
    assert any("routing_accuracy" in reason for reason in decision.reasons)


def test_staffd_metrics_skipped_when_absent():
    decision = evaluate_candidate(
        _staffd_report(), _staffd_report(), epsilon=0.02, serving_bound_pct=10.0, checkpoint_id="c1"
    )
    assert decision.eligible is True


def test_staffd_metrics_in_proposal():
    base = _staffd_report(routing_accuracy=0.8)
    cand = _staffd_report(routing_accuracy=0.85)
    decision = evaluate_candidate(
        base, cand, epsilon=0.02, serving_bound_pct=10.0, checkpoint_id="c1"
    )
    assert decision.eligible is True
    assert decision.proposal["metrics"]["routing_accuracy"] == 0.85
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest xnch-train/tests/test_promotion_gate.py -v -k staffd`
Expected: FAIL - `assert True is False` in the first test

- [ ] **Step 3: Implement**

```python
# promotion_gate.py - after SCORED_METRICS
_OPTIONAL_METRICS: tuple[str, ...] = (
    "routing_accuracy", "citation_presence", "verdict_match", "drafter_structure",
)

# promotion_gate.py - inside evaluate_candidate, after the SCORED_METRICS loop
    optional = [
        m for m in _OPTIONAL_METRICS
        if getattr(baseline, m) is not None and getattr(candidate, m) is not None
    ]
    for metric in optional:
        floor = getattr(baseline, metric) - epsilon
        if getattr(candidate, metric) < floor:
            reasons.append(
                f"gated metric {metric}: candidate {getattr(candidate, metric):.3f}"
                f" < incumbent-floor {floor:.3f}"
            )

# promotion_gate.py - the proposal's metrics dict
            "metrics": {
                m: getattr(candidate, m) for m in (*SCORED_METRICS, *optional)
            } | {"latency_p95_ms": candidate.latency_p95_ms},
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest xnch-train/tests/test_promotion_gate.py -v`
Expected: PASS

---

### Task 7: Docs + full-suite check

**Files:**
- Modify: `xnch-train/README.md`
- Test: full suite

**Interfaces:** none new.

- [ ] **Step 1: Update the README**

Add to the pipeline section and command list:

```markdown
### staffd trace ingestion

`python -m staffd.traces export` (in the staffd repo) writes one JSONL line
per model turn. Feed it to xnch-train:

    xtrain extract-staffd --traces traces.jsonl --out ./datasets/staffd1 [--delivered-only]
    xtrain suite-staffd --traces traces.jsonl --out ./suites/staffd.json --per-role 5

The staffd eval suite scores supervisor routing, researcher citations,
reviewer verdicts and drafter structure, and its metrics join the promotion
gate whenever both reports carry them.
```

- [ ] **Step 2: Run the full xnch-train suite**

Run: `pytest xnch-train/tests -q` from `~/xnchSystems`
Expected: all tests pass (previous count + new tests).
