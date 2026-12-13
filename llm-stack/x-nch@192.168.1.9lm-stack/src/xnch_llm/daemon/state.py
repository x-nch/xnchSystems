import json
import sqlite3
import time
import uuid
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any


class ModelState(StrEnum):
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    FAILED = "failed"
    UNKNOWN = "unknown"


@dataclass
class ModelStatus:
    name: str
    state: ModelState
    pid: int | None = None
    port: int | None = None
    ctx: int | None = None
    started_at: float | None = None
    last_used: float | None = None


@dataclass(frozen=True)
class Event:
    id: int
    ts: float
    kind: str
    model: str | None
    detail: dict[str, Any]


@dataclass(frozen=True)
class Message:
    id: int
    role: str
    content: str
    created_at: float


@dataclass
class Session:
    id: str
    title: str
    created_at: float
    last_activity: float
    messages: list[Message] = field(default_factory=list)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS model_status (
    name TEXT PRIMARY KEY, state TEXT NOT NULL, pid INTEGER, port INTEGER,
    ctx INTEGER, started_at REAL, last_used REAL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, kind TEXT NOT NULL,
    model TEXT, detail TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at REAL NOT NULL, last_activity REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL REFERENCES sessions(id),
    role TEXT NOT NULL, content TEXT NOT NULL, created_at REAL NOT NULL
);
"""


class StateStore:
    def __init__(self, db_path: Path) -> None:
        self._path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row

    def init_schema(self) -> None:
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def set_model_status(self, status: ModelStatus) -> None:
        self._conn.execute(
            """INSERT INTO model_status (name, state, pid, port, ctx, started_at, last_used)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(name) DO UPDATE SET state=excluded.state, pid=excluded.pid,
                 port=excluded.port, ctx=excluded.ctx, started_at=excluded.started_at,
                 last_used=excluded.last_used""",
            (
                status.name,
                status.state,
                status.pid,
                status.port,
                status.ctx,
                status.started_at,
                status.last_used,
            ),
        )
        self._conn.commit()

    def get_model_status(self) -> dict[str, ModelStatus]:
        rows = self._conn.execute("SELECT * FROM model_status").fetchall()
        return {
            row["name"]: ModelStatus(
                name=row["name"],
                state=ModelState(row["state"]),
                pid=row["pid"],
                port=row["port"],
                ctx=row["ctx"],
                started_at=row["started_at"],
                last_used=row["last_used"],
            )
            for row in rows
        }

    def set_active_stack(self, stack_id: int | None) -> None:
        self._conn.execute(
            "INSERT INTO meta (key, value) VALUES ('active_stack', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            ("" if stack_id is None else str(stack_id),),
        )
        self._conn.commit()

    def get_active_stack(self) -> int | None:
        row = self._conn.execute("SELECT value FROM meta WHERE key='active_stack'").fetchone()
        return int(row["value"]) if row and row["value"] else None

    def add_event(
        self, kind: str, model: str | None = None, detail: dict[str, Any] | None = None
    ) -> int:
        cur = self._conn.execute(
            "INSERT INTO events (ts, kind, model, detail) VALUES (?, ?, ?, ?)",
            (time.time(), kind, model, json.dumps(detail or {})),
        )
        self._conn.commit()
        assert cur.lastrowid is not None
        return int(cur.lastrowid)

    def events(self, since: int = 0, limit: int = 100) -> list[Event]:
        rows = self._conn.execute(
            "SELECT * FROM events WHERE id > ? ORDER BY id LIMIT ?", (since, limit)
        ).fetchall()
        return [
            Event(
                id=r["id"],
                ts=r["ts"],
                kind=r["kind"],
                model=r["model"],
                detail=json.loads(r["detail"]),
            )
            for r in rows
        ]

    def create_session(self, title: str) -> str:
        sid = str(uuid.uuid4())
        now = time.time()
        self._conn.execute(
            "INSERT INTO sessions (id, title, created_at, last_activity) VALUES (?, ?, ?, ?)",
            (sid, title, now, now),
        )
        self._conn.commit()
        return sid

    def add_message(self, session_id: str, role: str, content: str) -> None:
        now = time.time()
        self._conn.execute(
            "INSERT INTO messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
            (session_id, role, content, now),
        )
        self._conn.execute("UPDATE sessions SET last_activity=? WHERE id=?", (now, session_id))
        self._conn.commit()

    def get_session(self, session_id: str) -> Session | None:
        row = self._conn.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        if row is None:
            return None
        messages = [
            Message(id=m["id"], role=m["role"], content=m["content"], created_at=m["created_at"])
            for m in self._conn.execute(
                "SELECT * FROM messages WHERE session_id=? ORDER BY id", (session_id,)
            ).fetchall()
        ]
        return Session(
            id=row["id"],
            title=row["title"],
            created_at=row["created_at"],
            last_activity=row["last_activity"],
            messages=messages,
        )

    def reconcile(self, live_pids: set[int]) -> None:
        for status in self.get_model_status().values():
            if status.state == ModelState.RUNNING and status.pid not in live_pids:
                status.state = ModelState.UNKNOWN
                self.set_model_status(status)
