# xtrain collect Implementation Plan (multi-node dataset collection)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `xtrain collect` builds one scrubbed, manifest-signed SFT dataset from fleet text sources (opencode sessions, staffd jobs, docs, code, node-a extras), then rsyncs it to node-b and prunes staging.

**Architecture:** New package `xnch_train/collect/` with `converters.py` (pure text→`TrainingRecord`), `harvest.py` (sqlite/filesystem/ssh readers with injectable dependencies), `pipeline.py` (filter → dedup → cap → scrub → sign → write → transfer/prune) and one typer command in `cli.py`. Reuses the existing `Scrubber`, `build_scrub_manifest`, `write_dataset`. No new dependencies.

**Tech Stack:** Python 3.13, pydantic v2, typer, sqlite3, stdlib subprocess. pytest with asyncio auto.

**Spec:** `~/xnchSystems/docs/superpowers/specs/2026-12-23-multinode-dataset-collection-design.md`

## Global Constraints

- No new dependencies.
- Do not commit or push unless explicitly asked.
- Existing xnch-train tests stay green (baseline 114 in this worktree).
- Raw personal data never leaves the Mac: every dataset write goes through `Scrubber` then `write_dataset` (which refuses unscrubbed records).
- Harvesters must never read secret-bearing files/tables: `auth.json*`, `mcp-auth.json`, opencode's `credential`/`account` tables. Only `session`/`message`/`part` are read from `opencode.db`.
- Tests never touch ssh, node-a, node-b, or the real home directory - all external effects go through injected runners/roots.
- Follow repo style: annotated signatures, lowercase generics, Pydantic boundary models.
- Per-source record counts are written to `<out>/collect_report.json`; the signed manifest's payload is a compatibility boundary and is not extended.

---

### Task 1: Record foundation - source kinds + source_detail

**Files:**
- Modify: `xnch-train/xnch_train/models/records.py`
- Test: `xnch-train/tests/test_records.py`

**Interfaces:**
- Consumes: existing `RecordSource(StrEnum)`, `TrainingRecord(BaseModel)`.
- Produces: `RecordSource` gains `SESSION = "session"`, `DOC = "doc"`, `CODE = "code"`; `TrainingRecord` gains `source_detail: str = ""` (backward compatible - old JSONL lines still validate).

- [ ] **Step 1: Write the failing tests**

```python
# append to xnch-train/tests/test_records.py
from xnch_train.models.records import RecordSource, TrainingRecord


def test_new_record_sources_exist() -> None:
    assert RecordSource.SESSION == "session"
    assert RecordSource.DOC == "doc"
    assert RecordSource.CODE == "code"


def test_source_detail_defaults_empty_and_roundtrips() -> None:
    rec = TrainingRecord(trace_id="t1", ts="2026-12-23T00:00:00Z", source=RecordSource.DOC, output="hi")
    assert rec.source_detail == ""
    again = TrainingRecord.model_validate_json(rec.model_dump_json())
    assert again.source_detail == ""
    detailed = rec.model_copy(update={"source_detail": "docs/brief.md"})
    assert TrainingRecord.model_validate_json(detailed.model_dump_json()).source_detail == "docs/brief.md"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd ~/xnchSystems/.worktrees/xtrain-collect && PYTHONPATH=$PWD/xnch-train ~/xnchSystems/.venv/bin/python -m pytest xnch-train/tests/test_records.py -v -k "record_sources or source_detail"`
Expected: FAIL - `AttributeError: SESSION` (enum member missing)

- [ ] **Step 3: Implement**

```python
# records.py - RecordSource gains three members
class RecordSource(StrEnum):
    TRACE = "trace"
    VERDICT = "verdict"
    CORRECTION = "correction"
    OUTCOME = "outcome"
    SESSION = "session"
    DOC = "doc"
    CODE = "code"

# records.py - TrainingRecord gains one defaulted field after corrects_decision_id
    source_detail: str = ""
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `PYTHONPATH=$PWD/xnch-train ~/xnchSystems/.venv/bin/python -m pytest xnch-train/tests/test_records.py -v`
Expected: PASS (all)

---

### Task 2: Converters

**Files:**
- Create: `xnch-train/xnch_train/collect/__init__.py`
- Create: `xnch-train/xnch_train/collect/converters.py`
- Test: `xnch-train/tests/test_collect_converters.py`

**Interfaces:**
- Consumes: `TrainingRecord`, `RecordSource` (Task 1).
- Produces: `text_record(text: str, *, source: RecordSource, detail: str, ts: datetime) -> TrainingRecord` (output=text, input_context="", trace_id=f"{detail}:{sha256(text)[:12]}"); `code_text(path: str, content: str) -> str` (`# path: <path>\n` + content); `transcript_text(turns: list[tuple[str, str]]) -> str` (`role: content` joined by "\n").

- [ ] **Step 1: Write the failing tests**

```python
# xnch-train/tests/test_collect_converters.py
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `PYTHONPATH=$PWD/xnch-train ~/xnchSystems/.venv/bin/python -m pytest xnch-train/tests/test_collect_converters.py -v`
Expected: FAIL - `ModuleNotFoundError: No module named 'xnch_train.collect'`

- [ ] **Step 3: Implement**

```python
# xnch_train/collect/__init__.py
"""Fleet text collection for SFT datasets."""
```

```python
# xnch_train/collect/converters.py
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `PYTHONPATH=$PWD/xnch-train ~/xnchSystems/.venv/bin/python -m pytest xnch-train/tests/test_collect_converters.py -v`
Expected: PASS (4 tests)

---

### Task 3: Harvesters

**Files:**
- Create: `xnch-train/xnch_train/collect/harvest.py`
- Test: `xnch-train/tests/test_collect_harvest.py`

**Interfaces:**
- Consumes: converters (Task 2), `RecordSource`, stdlib `sqlite3`, `subprocess`, `datetime`.
- Produces (all read-only):
  - `harvest_opencode(db: Path, *, limit_sessions: int | None = None) -> list[TrainingRecord]` - reads ONLY `session`/`message`/`part`; per session, ordered messages, text parts only; detail `opencode:<session_id>`.
  - `harvest_staffd(db: Path, *, workspace: Path, limit_jobs: int | None = None) -> list[TrainingRecord]` - `jobs` rows with a readable `result_path`: input_context=prompt, output=result text; detail `staffd:<job_id>`.
  - `harvest_docs(root: Path) -> list[TrainingRecord]` - every `*.md` under root; detail relative path; ts = file mtime (UTC).
  - `harvest_code(root: Path, *, extensions: frozenset[str], max_file_bytes: int = 200_000) -> list[TrainingRecord]` - text files with allowed extensions under size cap, skipping `.git` and hidden dirs; detail relative path.
  - `harvest_nodea(runner: Callable[[list[str]], str], *, host: str, remote_dir: str, max_files: int = 200) -> list[TrainingRecord]` - one ssh command printing `### <path>` headers before each file; parse the blob into records; on runner failure log a warning and return [].

- [ ] **Step 1: Write the failing tests**

```python
# xnch-train/tests/test_collect_harvest.py
"""collect harvesters run against temp trees and temp sqlite DBs only."""

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from xnch_train.collect.harvest import (
    harvest_code,
    harvest_docs,
    harvest_nodea,
    harvest_opencode,
    harvest_staffd,
)
from xnch_train.models.records import RecordSource


def _opencode_db(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE session (id TEXT PRIMARY KEY)")
        conn.execute("CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, time_created INTEGER, data TEXT)")
        conn.execute("CREATE TABLE part (id TEXT PRIMARY KEY, message_id TEXT, session_id TEXT, time_created INTEGER, data TEXT)")
        conn.execute("CREATE TABLE credential (id TEXT PRIMARY KEY, secret TEXT)")
        conn.execute("INSERT INTO session VALUES ('ses-1')")
        conn.execute("INSERT INTO credential VALUES ('c1', 'SUPER-SECRET')")
        conn.execute(
            "INSERT INTO message VALUES ('m1', 'ses-1', 1, '{\"role\": \"user\"}')"
        )
        conn.execute(
            "INSERT INTO message VALUES ('m2', 'ses-1', 2, '{\"role\": \"assistant\"}')"
        )
        conn.execute(
            "INSERT INTO part VALUES ('p1', 'm1', 'ses-1', 1, '{\"type\": \"text\", \"text\": \"hi there\"}')"
        )
        conn.execute(
            "INSERT INTO part VALUES ('p2', 'm2', 'ses-1', 2, '{\"type\": \"tool\", \"tool\": \"bash\"}')"
        )
        conn.execute(
            "INSERT INTO part VALUES ('p3', 'm2', 'ses-1', 3, '{\"type\": \"text\", \"text\": \"hello back\"}')"
        )
    return path


def test_harvest_opencode_text_parts_only(tmp_path: Path) -> None:
    records = harvest_opencode(_opencode_db(tmp_path / "oc.db"))
    assert len(records) == 1
    rec = records[0]
    assert rec.source is RecordSource.SESSION
    assert rec.source_detail == "opencode:ses-1"
    assert rec.output == "user: hi there\nassistant: hello back"
    assert "SUPER-SECRET" not in rec.output


def test_harvest_opencode_limit(tmp_path: Path) -> None:
    assert harvest_opencode(_opencode_db(tmp_path / "oc.db"), limit_sessions=0) == []


def test_harvest_docs_walks_markdown(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text("# A\n")
    (tmp_path / "skip.txt").write_text("nope")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "b.md").write_text("# B\n")
    records = harvest_docs(tmp_path)
    assert sorted(r.source_detail for r in records) == ["a.md", "sub/b.md"]
    assert all(r.source is RecordSource.DOC for r in records)


def test_harvest_code_respects_extensions_and_size(tmp_path: Path) -> None:
    (tmp_path / "ok.py").write_text("print(1)\n")
    (tmp_path / "big.py").write_text("x" * 300)
    (tmp_path / "notes.md").write_text("md")
    records = harvest_code(tmp_path, extensions=frozenset({".py"}), max_file_bytes=200)
    assert [r.source_detail for r in records] == ["ok.py"]
    assert records[0].output == "# path: ok.py\nprint(1)\n"


def test_harvest_code_skips_git_and_hidden(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "x.py").write_text("secret")
    (tmp_path / ".hidden.py").write_text("h")
    (tmp_path / "keep.py").write_text("k")
    records = harvest_code(tmp_path, extensions=frozenset({".py"}))
    assert [r.source_detail for r in records] == ["keep.py"]
```


For `harvest_staffd`, build a temp DB with the real columns:

```python
def test_harvest_staffd_reads_jobs_and_results(tmp_path: Path) -> None:
    db = tmp_path / "jobs.db"
    result = tmp_path / "r.md"
    result.write_text("the answer")
    with sqlite3.connect(db) as conn:
        conn.execute(
            "CREATE TABLE jobs (id TEXT PRIMARY KEY, thread_id TEXT, agent TEXT, prompt TEXT, "
            "origin TEXT, status TEXT, result_path TEXT, draft_slug TEXT, delivered INTEGER, "
            "error TEXT, created_at TEXT, updated_at TEXT)"
        )
        conn.execute(
            "INSERT INTO jobs VALUES ('j1', 't1', 'researcher', 'find x', 'a2a:x', 'done', ?, NULL, 1, NULL, '2026-12-23T00:00:00Z', '2026-12-23T00:00:00Z')",
            (str(result),),
        )
        conn.execute(
            "INSERT INTO jobs VALUES ('j2', 't2', 'drafter', 'draft y', 'a2a:x', 'done', ?, NULL, 1, NULL, '2026-12-23T00:00:00Z', '2026-12-23T00:00:00Z')",
            (str(tmp_path / "missing.md"),),
        )
    records = harvest_staffd(db, workspace=tmp_path)
    assert len(records) == 1
    assert records[0].input_context == "find x"
    assert records[0].output == "the answer"
    assert records[0].source_detail == "staffd:j1"


def test_harvest_nodea_parses_blob() -> None:
    blob = "### /home/x-nch/dev/a.py\nprint(1)\n### /home/x-nch/dev/b.md\n# doc\n"
    records = harvest_nodea(lambda cmd: blob, host="192.168.1.10", remote_dir="/home/x-nch/dev")
    assert [r.source_detail for r in records] == ["/home/x-nch/dev/a.py", "/home/x-nch/dev/b.md"]
    assert records[0].output.startswith("# path: ")


def test_harvest_nodea_failure_is_graceful() -> None:
    def runner(cmd: list[str]) -> str:
        raise OSError("no route")

    assert harvest_nodea(runner, host="h", remote_dir="/d") == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `PYTHONPATH=$PWD/xnch-train ~/xnchSystems/.venv/bin/python -m pytest xnch-train/tests/test_collect_harvest.py -v`
Expected: FAIL - `ModuleNotFoundError: No module named 'xnch_train.collect.harvest'`

- [ ] **Step 3: Implement**

```python
# xnch_train/collect/harvest.py
"""Read-only harvesters for fleet text sources.

Secrets stay untouched: opencode is read through session/message/part only,
never its credential/account tables or auth.json files.
"""

import json
import logging
import sqlite3
import subprocess
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from ..models.records import RecordSource, TrainingRecord
from .converters import code_text, text_record, transcript_text

logger = logging.getLogger(__name__)


def _mtime(path: Path) -> datetime:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)


def harvest_opencode(db: Path, *, limit_sessions: int | None = None) -> list[TrainingRecord]:
    out: list[TrainingRecord] = []
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        conn.row_factory = sqlite3.Row
        sessions = conn.execute("SELECT id FROM session ORDER BY id").fetchall()
        if limit_sessions is not None:
            sessions = sessions[:limit_sessions]
        for session in sessions:
            sid = session["id"]
            turns: list[tuple[str, str]] = []
            messages = conn.execute(
                "SELECT id, data FROM message WHERE session_id = ? ORDER BY time_created", (sid,)
            ).fetchall()
            for msg in messages:
                role = json.loads(msg["data"]).get("role", "user")
                parts = conn.execute(
                    "SELECT data FROM part WHERE message_id = ? AND json_extract(data, '$.type') = 'text' ORDER BY time_created",
                    (msg["id"],),
                ).fetchall()
                text = "\n".join(json.loads(p["data"]).get("text", "") for p in parts).strip()
                if text:
                    turns.append((role, text))
            if turns:
                body = transcript_text(turns)
                out.append(
                    text_record(body, source=RecordSource.SESSION, detail=f"opencode:{sid}", ts=datetime.now(tz=timezone.utc))
                )
    finally:
        conn.close()
    return out


def harvest_staffd(db: Path, *, workspace: Path, limit_jobs: int | None = None) -> list[TrainingRecord]:
    out: list[TrainingRecord] = []
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT id, prompt, result_path, created_at FROM jobs WHERE result_path IS NOT NULL ORDER BY created_at"
        ).fetchall()
        if limit_jobs is not None:
            rows = rows[:limit_jobs]
        for row in rows:
            path = Path(row["result_path"])
            if not path.is_absolute():
                path = workspace / path
            if not path.is_file():
                continue
            ts = datetime.fromisoformat(str(row["created_at"]).replace("Z", "+00:00"))
            out.append(
                TrainingRecord(
                    trace_id=f"staffd:{row['id']}",
                    ts=ts,
                    source=RecordSource.TRACE,
                    input_context=row["prompt"] or "",
                    output=path.read_text(encoding="utf-8", errors="replace"),
                    source_detail=f"staffd:{row['id']}",
                )
            )
    finally:
        conn.close()
    return out


def harvest_docs(root: Path) -> list[TrainingRecord]:
    return [
        text_record(p.read_text(encoding="utf-8", errors="replace"), source=RecordSource.DOC, detail=str(p.relative_to(root)), ts=_mtime(p))
        for p in sorted(root.rglob("*.md"))
        if p.is_file()
    ]


def harvest_code(root: Path, *, extensions: frozenset[str], max_file_bytes: int = 200_000) -> list[TrainingRecord]:
    out: list[TrainingRecord] = []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if any(part.startswith(".") for part in rel.parts) or not path.is_file():
            continue
        if path.suffix not in extensions or path.stat().st_size > max_file_bytes:
            continue
        content = path.read_text(encoding="utf-8", errors="replace")
        out.append(
            text_record(code_text(str(rel), content), source=RecordSource.CODE, detail=str(rel), ts=_mtime(path))
        )
    return out


def _nodea_command(host: str, remote_dir: str, max_files: int) -> list[str]:
    inner = (
        f"find {remote_dir} -maxdepth 3 -type f \\( -name '*.md' -o -name '*.py' -o -name '*.txt' \\) "
        f"| head -n {max_files} | while read -r f; do echo \"### $f\"; cat \"$f\"; done"
    )
    return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", host, inner]


def harvest_nodea(
    runner: Callable[[list[str]], str], *, host: str, remote_dir: str, max_files: int = 200
) -> list[TrainingRecord]:
    try:
        blob = runner(_nodea_command(host, remote_dir, max_files))
    except (OSError, RuntimeError) as exc:
        logger.warning("node-a harvest failed for %s: %s", remote_dir, exc)
        return []
    out: list[TrainingRecord] = []
    chunk: list[str] = []
    current: str | None = None
    for line in blob.splitlines():
        if line.startswith("### "):
            if current is not None and chunk:
                out.append(text_record(code_text(current, "\n".join(chunk)), source=RecordSource.CODE, detail=current, ts=datetime.now(tz=timezone.utc)))
            current = line[4:]
            chunk = []
        elif current is not None:
            chunk.append(line)
    if current is not None and chunk:
        out.append(text_record(code_text(current, "\n".join(chunk)), source=RecordSource.CODE, detail=current, ts=datetime.now(tz=timezone.utc)))
    return out
```

(The test file's `harvest_staffd` section uses the schema shown; the duplicated `test_harvest_staffd...` snippet in the test step is one test - keep the second, complete version.)

Also note: the real runner is `lambda cmd: subprocess.run(cmd, capture_output=True, text=True, check=True).stdout`; the CLI builds it.

- [ ] **Step 4: Run tests to verify they pass**

Run: `PYTHONPATH=$PWD/xnch-train ~/xnchSystems/.venv/bin/python -m pytest xnch-train/tests/test_collect_harvest.py -v`
Expected: PASS (9 tests)

---

### Task 4: Pipeline - filter, dedup, cap, scrub, write, transfer

**Files:**
- Create: `xnch-train/xnch_train/collect/pipeline.py`
- Test: `xnch-train/tests/test_collect_pipeline.py`

**Interfaces:**
- Consumes: Tasks 1-2, existing `Scrubber`, `build_scrub_manifest`, `write_dataset`.
- Produces:
  - `filter_records(records: list[TrainingRecord], *, min_chars: int = 100, max_chars: int = 100_000) -> list[TrainingRecord]` (drops by `len(output)`, keeps order)
  - `dedup_records(records: list[TrainingRecord]) -> list[TrainingRecord]` (first occurrence per sha256 of output)
  - `cap_records(records: list[TrainingRecord], *, max_total_mb: int = 250, code_max_mb: int = 120) -> list[TrainingRecord]` (greedy in order; code source capped separately)
  - `build_dataset(records: list[TrainingRecord], out_dir: Path, *, signoff_secret: str, scrub_key: bytes) -> Path` (raises ValueError when nothing survives; returns out_dir after scrub+manifest+write)
  - `transfer_and_prune(dataset_dir: Path, *, remote: str, staging: Path, runner: Callable[[list[str]], int], keep_staging: bool = False) -> None` (runner returns exit code; `rsync -a <dataset_dir>/ <remote>/<name>/` then rm -rf staging unless kept; raises RuntimeError on non-zero rsync)

- [ ] **Step 1: Write the failing tests**

```python
# xnch-train/tests/test_collect_pipeline.py
"""collect pipeline: filtering, dedup, caps, dataset write, transfer/prune."""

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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `PYTHONPATH=$PWD/xnch-train ~/xnchSystems/.venv/bin/python -m pytest xnch-train/tests/test_collect_pipeline.py -v`
Expected: FAIL - `ModuleNotFoundError: No module named 'xnch_train.collect.pipeline'`

- [ ] **Step 3: Implement**

```python
# xnch_train/collect/pipeline.py
"""Dataset assembly: filter, dedup, cap, scrub, sign, write, transfer."""

import hashlib
import shutil
from collections.abc import Callable
from pathlib import Path

from ..models.records import RecordSource, TrainingRecord
from ..scrub.scrubber import Scrubber
from ..models.manifest import build_scrub_manifest
from ..extract.dataset_writer import write_dataset


def filter_records(
    records: list[TrainingRecord], *, min_chars: int = 100, max_chars: int = 100_000
) -> list[TrainingRecord]:
    return [r for r in records if min_chars <= len(r.output) <= max_chars]


def dedup_records(records: list[TrainingRecord]) -> list[TrainingRecord]:
    seen: set[str] = set()
    out: list[TrainingRecord] = []
    for record in records:
        digest = hashlib.sha256(record.output.encode("utf-8")).hexdigest()
        if digest not in seen:
            seen.add(digest)
            out.append(record)
    return out


def cap_records(
    records: list[TrainingRecord], *, max_total_mb: int = 250, code_max_mb: int = 120
) -> list[TrainingRecord]:
    total = 0
    code = 0
    total_cap = max_total_mb * 1024 * 1024
    code_cap = code_max_mb * 1024 * 1024
    out: list[TrainingRecord] = []
    for record in records:
        size = len(record.output.encode("utf-8"))
        if total + size > total_cap:
            break
        if record.source is RecordSource.CODE:
            if code + size > code_cap:
                continue
            code += size
        total += size
        out.append(record)
    return out


def build_dataset(
    records: list[TrainingRecord],
    out_dir: Path,
    *,
    signoff_secret: str,
    scrub_key: bytes,
) -> Path:
    if not records:
        raise ValueError("refusing to write an empty dataset")
    scrubbed, counts = Scrubber(scrub_key).scrub_many(records)
    manifest = build_scrub_manifest(counts, signoff_secret)
    write_dataset(scrubbed, manifest, out_dir)
    return out_dir


def transfer_and_prune(
    dataset_dir: Path,
    *,
    remote: str,
    staging: Path,
    runner: Callable[[list[str]], int],
    keep_staging: bool = False,
) -> None:
    target = f"{remote.rstrip('/')}/{dataset_dir.name}/"
    code = runner(["rsync", "-a", f"{dataset_dir}/", target])
    if code != 0:
        raise RuntimeError(f"rsync to {target} failed with exit {code}; staging kept")
    if not keep_staging:
        shutil.rmtree(staging, ignore_errors=True)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `PYTHONPATH=$PWD/xnch-train ~/xnchSystems/.venv/bin/python -m pytest xnch-train/tests/test_collect_pipeline.py -v`
Expected: PASS (7 tests)

---

### Task 5: `collect` CLI command

**Files:**
- Modify: `xnch-train/xnch_train/cli.py`
- Test: `xnch-train/tests/test_collect_cli.py`

**Interfaces:**
- Consumes: all of Tasks 1-4, `XtrainSettings`.
- Produces: `collect_cmd(out: Path, sources: str = "all", max_total_mb: int = 250, keep_staging: bool = False, keep_local: bool = True, remote: str = "", no_transfer: bool = False) -> None`. Sources are a comma list of `mac_opencode,mac_staffd,mac_docs,mono_code,nodea_extra`; `all` expands to every source. Local roots come from env overrides with real-home defaults: `XTRAIN_COLLECT_OPENCODE_DB` (`~/.local/share/opencode/opencode.db`), `XTRAIN_COLLECT_STAFFD_DB` (`~/.xnch/chief-of-staff/state/jobs.db`), `XTRAIN_COLLECT_DOCS_ROOT` (`~/.xnch/chief-of-staff`), `XTRAIN_COLLECT_CODE_ROOT` (`~/xnchSystems`), `XTRAIN_COLLECT_NODEA_HOST` (`192.168.1.10`), `XTRAIN_COLLECT_NODEA_DIR` (`/home/x-nch/dev`), `XTRAIN_COLLECT_STAGING` (default under the CoS state dir). Transfer only runs when `--remote` is given and `--no-transfer` is not.

- [ ] **Step 1: Write the failing test**

```python
# xnch-train/tests/test_collect_cli.py
"""collect CLI end to end with fake local roots."""

from pathlib import Path

from typer.testing import CliRunner

from xnch_train.cli import app


def test_collect_cli_builds_dataset(tmp_path: Path, monkeypatch) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.md").write_text("# Note\n\n" + "useful text " * 20)
    code = tmp_path / "code"
    code.mkdir()
    (code / "a.py").write_text("print(1)  # " + "x" * 120)
    monkeypatch.setenv("XTRAIN_COLLECT_DOCS_ROOT", str(docs))
    monkeypatch.setenv("XTRAIN_COLLECT_CODE_ROOT", str(code))
    monkeypatch.setenv("XTRAIN_COLLECT_STAGING", str(tmp_path / "staging"))
    out = tmp_path / "ds"
    result = CliRunner().invoke(
        app,
        ["collect", "--out", str(out), "--sources", "mac_docs,mono_code", "--no-transfer"],
    )
    assert result.exit_code == 0, result.output
    assert (out / "records.jsonl").exists()
    assert (out / "scrub_manifest.json").exists()


def test_collect_cli_rejects_unknown_source(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        app, ["collect", "--out", str(tmp_path / "ds"), "--sources", "bogus", "--no-transfer"]
    )
    assert result.exit_code == 2
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH=$PWD/xnch-train ~/xnchSystems/.venv/bin/python -m pytest xnch-train/tests/test_collect_cli.py -v`
Expected: FAIL - exit code 2 "No such command 'collect'"

- [ ] **Step 3: Implement**

```python
# cli.py - imports
import json
import os
import subprocess
import time
from .collect.harvest import harvest_code, harvest_docs, harvest_nodea, harvest_opencode, harvest_staffd
from .collect.pipeline import build_dataset, cap_records, dedup_records, filter_records, transfer_and_prune

# cli.py - constants
_SOURCE_NAMES = ("mac_opencode", "mac_staffd", "mac_docs", "mono_code", "nodea_extra")
_CODE_EXTENSIONS = frozenset({".py", ".ts", ".tsx", ".js", ".md", ".sh", ".yaml", ".yml", ".json", ".toml"})


def _env_path(name: str, default: str) -> Path:
    return Path(os.environ.get(name, default)).expanduser()


def _ssh_runner(cmd: list[str]) -> str:
    return subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=120).stdout


# cli.py - command
@app.command("collect")
def collect_cmd(
    out: Annotated[Path, typer.Option(help="Output dataset directory")],
    sources: Annotated[str, typer.Option(help="Comma list or 'all'")] = "all",
    max_total_mb: Annotated[int, typer.Option()] = 250,
    keep_staging: Annotated[bool, typer.Option()] = False,
    keep_local: Annotated[bool, typer.Option()] = True,
    remote: Annotated[str, typer.Option(help="rsync target, e.g. node-b:~/xtrain-data")] = "",
    no_transfer: Annotated[bool, typer.Option()] = False,
) -> None:
    """Harvest fleet text sources into a scrubbed dataset, then transfer it."""
    settings = XtrainSettings()
    wanted = set(_SOURCE_NAMES) if sources == "all" else {s.strip() for s in sources.split(",")}
    unknown = wanted - set(_SOURCE_NAMES)
    if unknown:
        typer.echo(f"unknown source(s): {', '.join(sorted(unknown))}", err=True)
        raise typer.Exit(code=2)
    staging = _env_path("XTRAIN_COLLECT_STAGING", str(Path.home() / ".xnch/chief-of-staff/state/dataset-staging")) / str(int(time.time()))
    staging.mkdir(parents=True, exist_ok=True)
    records = []
    if "mac_opencode" in wanted:
        records += harvest_opencode(_env_path("XTRAIN_COLLECT_OPENCODE_DB", "~/.local/share/opencode/opencode.db"))
    if "mac_staffd" in wanted:
        db = _env_path("XTRAIN_COLLECT_STAFFD_DB", "~/.xnch/chief-of-staff/state/jobs.db")
        records += harvest_staffd(db, workspace=db.parent.parent)
    if "mac_docs" in wanted:
        records += harvest_docs(_env_path("XTRAIN_COLLECT_DOCS_ROOT", "~/.xnch/chief-of-staff"))
    if "mono_code" in wanted:
        records += harvest_code(_env_path("XTRAIN_COLLECT_CODE_ROOT", "~/xnchSystems"), extensions=_CODE_EXTENSIONS)
    if "nodea_extra" in wanted:
        records += harvest_nodea(
            _ssh_runner,
            host=os.environ.get("XTRAIN_COLLECT_NODEA_HOST", "192.168.1.10"),
            remote_dir=os.environ.get("XTRAIN_COLLECT_NODEA_DIR", "/home/x-nch/dev"),
        )
    records = cap_records(dedup_records(filter_records(records)), max_total_mb=max_total_mb)
    dataset = build_dataset(
        records, out, signoff_secret=settings.pseudonymize_secret, scrub_key=settings.pseudonymize_key()
    )
    by_source: dict[str, int] = {}
    for record in records:
        by_source[record.source.value] = by_source.get(record.source.value, 0) + 1
    (out / "collect_report.json").write_text(json.dumps({"by_source": by_source, "total": len(records)}, indent=2) + "\n")
    typer.echo(f"wrote {len(records)} records -> {dataset}")
    if remote and not no_transfer:
        transfer_and_prune(
            dataset, remote=remote, staging=staging,
            runner=lambda cmd: subprocess.run(cmd, check=False).returncode,
            keep_staging=keep_staging,
        )
        typer.echo(f"transferred to {remote}")
        if not keep_local:
            import shutil

            shutil.rmtree(dataset, ignore_errors=True)
```

Note: `build_dataset` raises `ValueError` for empty input - the CLI lets that propagate as a non-zero exit with the message (typer prints it); that is the "refuse to write if zero records" rule.

- [ ] **Step 4: Run tests to verify they pass**

Run: `PYTHONPATH=$PWD/xnch-train ~/xnchSystems/.venv/bin/python -m pytest xnch-train/tests/test_collect_cli.py -v`
Expected: PASS (2 tests)

---

### Task 6: Docs + full suite

**Files:**
- Modify: `xnch-train/README.md`

- [ ] **Step 1: Document the command** - after the staffd trace ingestion section:

```markdown
### Fleet text collection

    xtrain collect --out ./datasets/collected-1 --sources all \
        --remote node-b:~/xtrain-data [--keep-staging] [--keep-local]

Harvests opencode sessions, staffd jobs, CoS docs, monorepo code and node-a
extras; scrubs everything locally, writes a signed dataset, rsyncs it to the
remote and prunes staging. Local roots are overridable with
`XTRAIN_COLLECT_*` env vars (see `collect` command help). Secrets are never
read: opencode is read through its session/message/part tables only.
```

- [ ] **Step 2: Run the full suite**

Run: `cd ~/xnchSystems/.worktrees/xtrain-collect && PYTHONPATH=$PWD/xnch-train ~/xnchSystems/.venv/bin/python -m pytest xnch-train/tests -q`
Expected: all tests pass (114 baseline + the new ones).
