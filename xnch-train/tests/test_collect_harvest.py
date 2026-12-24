"""collect harvesters run against temp trees and temp sqlite DBs only."""

import sqlite3
import subprocess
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


def test_harvest_opencode_skips_corrupt_rows(tmp_path: Path) -> None:
    db = _opencode_db(tmp_path / "oc.db")
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO message VALUES ('m3', 'ses-1', 3, 'not json')")
        conn.execute("INSERT INTO part VALUES ('p4', 'm1', 'ses-1', 4, 'not json')")
        conn.execute(
            "INSERT INTO part VALUES ('p5', 'm1', 'ses-1', 5, '{\"type\": \"text\", \"text\": \"more\"}')"
        )
    records = harvest_opencode(db)
    assert len(records) == 1
    assert records[0].output == "user: hi there\nmore\nassistant: hello back"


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


def test_harvest_code_skips_dependency_and_build_trees(tmp_path: Path) -> None:
    for skipped in ("node_modules", "dist", "build", "target", "__pycache__", ".next"):
        (tmp_path / skipped).mkdir()
        (tmp_path / skipped / "dep.py").write_text("dep")
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "keep.py").write_text("k")
    records = harvest_code(tmp_path, extensions=frozenset({".py"}))
    assert [r.source_detail for r in records] == ["pkg/keep.py"]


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


def test_harvest_staffd_bad_created_at_falls_back_to_mtime(tmp_path: Path) -> None:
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
            "INSERT INTO jobs VALUES ('j1', 't1', 'researcher', 'find x', 'a2a:x', 'done', ?, NULL, 1, NULL, NULL, NULL)",
            (str(result),),
        )
    records = harvest_staffd(db, workspace=tmp_path)
    assert len(records) == 1
    assert records[0].ts == datetime.fromtimestamp(result.stat().st_mtime, tz=timezone.utc)


def test_harvest_nodea_parses_blob() -> None:
    blob = "### /home/x-nch/dev/a.py\nprint(1)\n### /home/x-nch/dev/b.md\n# doc\n"
    records = harvest_nodea(lambda cmd: blob, host="192.168.1.10", remote_dir="/home/x-nch/dev")
    assert [r.source_detail for r in records] == ["/home/x-nch/dev/a.py", "/home/x-nch/dev/b.md"]
    assert records[0].output.startswith("# path: ")


def test_harvest_nodea_failure_is_graceful() -> None:
    def runner(cmd: list[str]) -> str:
        raise OSError("no route")

    assert harvest_nodea(runner, host="h", remote_dir="/d") == []


def test_harvest_nodea_subprocess_error_is_graceful() -> None:
    def runner(cmd: list[str]) -> str:
        raise subprocess.CalledProcessError(1, ["ssh"])

    assert harvest_nodea(runner, host="h", remote_dir="/d") == []


def test_harvest_nodea_markdown_heading_not_a_header() -> None:
    blob = "### /home/x-nch/dev/a.md\n# doc\n### Heading\nmore\n"
    records = harvest_nodea(lambda cmd: blob, host="h", remote_dir="/home/x-nch/dev")
    assert len(records) == 1
    assert records[0].source_detail == "/home/x-nch/dev/a.md"
    assert "### Heading" in records[0].output
