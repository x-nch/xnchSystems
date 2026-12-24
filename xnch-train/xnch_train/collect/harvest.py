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

_SKIP_DIRS = frozenset({"node_modules", "dist", "build", "target", "__pycache__", ".next"})


def _mtime(path: Path) -> datetime:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)


def _parse_ts(raw: object, result_path: Path) -> datetime:
    """Parse a DB timestamp; fall back to the result file's mtime, then now."""
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        if result_path.exists():
            return _mtime(result_path)
        return datetime.now(tz=timezone.utc)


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
                try:
                    role = json.loads(msg["data"]).get("role", "user")
                except (TypeError, ValueError) as exc:
                    logger.warning("skipping corrupt message %s in %s: %s", msg["id"], db, exc)
                    continue
                parts = conn.execute(
                    "SELECT data FROM part WHERE message_id = ? ORDER BY time_created",
                    (msg["id"],),
                ).fetchall()
                texts: list[str] = []
                for p in parts:
                    try:
                        part = json.loads(p["data"])
                    except (TypeError, ValueError) as exc:
                        logger.warning("skipping corrupt part for message %s in %s: %s", msg["id"], db, exc)
                        continue
                    if part.get("type") == "text":
                        texts.append(part.get("text", ""))
                text = "\n".join(texts).strip()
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
            try:
                output = path.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                logger.warning("skipping unreadable result file %s: %s", path, exc)
                continue
            ts = _parse_ts(row["created_at"], path)
            out.append(
                TrainingRecord(
                    trace_id=f"staffd:{row['id']}",
                    ts=ts,
                    source=RecordSource.TRACE,
                    input_context=row["prompt"] or "",
                    output=output,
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
        if any(part.startswith(".") or part in _SKIP_DIRS for part in rel.parts):
            continue
        if not path.is_file():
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
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        logger.warning("node-a harvest failed for %s: %s", remote_dir, exc)
        return []
    out: list[TrainingRecord] = []
    chunk: list[str] = []
    current: str | None = None
    for line in blob.splitlines():
        if line.startswith("### /"):
            if current is not None and chunk:
                out.append(text_record(code_text(current, "\n".join(chunk)), source=RecordSource.CODE, detail=current, ts=datetime.now(tz=timezone.utc)))
            current = line[4:]
            chunk = []
        elif current is not None:
            chunk.append(line)
    if current is not None and chunk:
        out.append(text_record(code_text(current, "\n".join(chunk)), source=RecordSource.CODE, detail=current, ts=datetime.now(tz=timezone.utc)))
    return out
