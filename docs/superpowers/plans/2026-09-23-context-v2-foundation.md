# Context Architecture v2 Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the scoped v2 domain contracts, canonical PostgreSQL schema, Redis working cache, durable outbox, deletion lifecycle, and write-side `ContextService` without switching runtime traffic.

**Architecture:** New code lives under `xnch/context/` and owns all v2 context persistence. PostgreSQL is canonical and RLS-scoped; Redis is rebuildable; protocols isolate retrieval and graph implementations so later plans can supply them without changing the service contract.

**Tech Stack:** Python 3.13, Pydantic v2, FastAPI, asyncpg, PostgreSQL 16, pgvector, Redis 7, fakeredis, pytest.

**Spec:** `docs/superpowers/specs/2026-09-23-context-architecture-v2-design.md`

## Global Constraints

- Use Python 3.13 and modern typed Python.
- Do not route production traffic to v2 in this plan.
- Do not import legacy Kuzu, SQLite experience, or agentmemory stores from `xnch/context/`.
- Every repository query must establish subject and workspace scope; session scope is mandatory for message operations.
- PostgreSQL is canonical; Redis refresh failure cannot roll back a canonical write.
- Every task ends with tests and a review checkpoint.
- Commit only when the user explicitly authorizes commits.

---

### Task 1: Define v2 domain contracts and ports

**Files:**
- Create: `xnch/context/__init__.py`
- Create: `xnch/context/models.py`
- Create: `xnch/context/ports.py`
- Create: `xnch/context/errors.py`
- Create: `xnch/tests/context/__init__.py`
- Create: `xnch/tests/context/test_models.py`

**Interfaces:**
- Produces: `ContextPrincipal`, `ContextScope`, `ContextRequest`, `OperatorSearchRequest`, `AppendMessageRequest`, `AppendKnowledgeRequest`, `AppendProactivityRequest`, `SurfaceRequest`, `ContextItem`, `ContextSection`, `ContextResult`, `MessagePage`, `OutboxEvent`, `DeletionState`.
- Produces: protocols `ContextRepository`, `ContextCache`, `GraphContextStore`, `ContextResolver`, `PromptAssembler`, `Clock`, and `TokenCounter`.
- Consumes: no earlier v2 interfaces.

- [ ] **Step 1: Write failing contract tests**

```python
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from xnch.context.models import (
    AppendMessageRequest,
    ContextItem,
    ContextMode,
    ContextPrincipal,
    ContextRequest,
    ContextResult,
    MessagePage,
)


def test_context_request_rejects_actor_override() -> None:
    principal = ContextPrincipal(subject_id="owner", actor_id="operator", actor_role="OPERATOR")
    with pytest.raises(ValidationError):
        ContextRequest(
            principal=principal.model_dump(),
            workspace_id="default",
            session_id="session-1",
            source="CHAT",
            mode=ContextMode.CONVERSATION,
            query="hello",
            token_budget=4096,
            actor_id="attacker",
        )


def test_context_result_to_messages_preserves_order() -> None:
    item = ContextItem(
        source="MESSAGE",
        record_id=str(uuid4()),
        content="previous answer",
        score=1.0,
        trust="OWNER",
    )
    result = ContextResult(
        manifest_id=str(uuid4()),
        session_id="session-1",
        mode=ContextMode.CONVERSATION,
        system_state_version="v2",
        policy_version="v1.0",
        system_prompt="stable",
        dynamic_prompt="memory",
        recent_messages=[],
        selected_items=[item],
        current_input="next question",
    )
    assert result.to_messages() == [
        {"role": "system", "content": "stable\n\nmemory"},
        {"role": "user", "content": "next question"},
    ]


def test_message_page_is_cursor_ordered() -> None:
    page = MessagePage(
        session_id="session-1",
        messages=[],
        next_before_sequence=None,
    )
    assert page.next_before_sequence is None
```

- [ ] **Step 2: Run the tests and verify the missing module failure**

Run: `pytest xnch/tests/context/test_models.py -v`

Expected: FAIL because `xnch.context.models` does not exist.

- [ ] **Step 3: Implement immutable models and enums**

```python
from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field


class ContextMode(StrEnum):
    CONVERSATION = "CONVERSATION"
    DECISION = "DECISION"


class ContextSource(StrEnum):
    CHAT = "CHAT"
    CLI = "CLI"
    VOICE = "VOICE"
    GOVERNED_SESSION = "GOVERNED_SESSION"
    OPENCODE_IMPORT = "OPENCODE_IMPORT"
    MIGRATION = "MIGRATION"


class DeletionState(StrEnum):
    ACCEPTED = "ACCEPTED"
    RUNNING = "RUNNING"
    COMPLETE = "COMPLETE"
    FAILED = "FAILED"


class OutboxEvent(StrEnum):
    EPISODE_DERIVE = "EPISODE_DERIVE"
    GRAPH_PROJECT = "GRAPH_PROJECT"
    CACHE_REFRESH = "CACHE_REFRESH"
    SESSION_DELETE = "SESSION_DELETE"


class ContextPrincipal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    subject_id: str = Field(min_length=1)
    actor_id: str = Field(min_length=1)
    actor_role: str = Field(min_length=1)


class ContextScope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    subject_id: str = Field(min_length=1)
    actor_id: str = Field(min_length=1)
    workspace_id: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    source: ContextSource


class AppendMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: ContextScope
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(min_length=1)
    idempotency_key: str = Field(min_length=8, max_length=200)
    provenance: dict[str, str] = Field(default_factory=dict)


class AppendKnowledgeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: ContextScope
    content: str = Field(min_length=1)
    knowledge_type: str = Field(pattern="^(identity|lesson|fact)$")
    approved: bool = True
    idempotency_key: str = Field(min_length=8, max_length=200)
    provenance: dict[str, str] = Field(default_factory=dict)


class AppendProactivityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: ContextScope
    trigger: str = Field(min_length=1)
    message: str = Field(min_length=1)
    priority: int = Field(default=1, ge=0, le=100)
    expires_at: datetime
    idempotency_key: str = Field(min_length=8, max_length=200)


class SurfaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: ContextScope
    limit: int = Field(default=20, ge=1, le=100)


class OperatorSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    principal: ContextPrincipal
    target_subject_id: str = Field(min_length=1)
    workspace_id: str = Field(min_length=1)
    query: str = Field(min_length=1)
    source_types: list[str] = Field(default_factory=list)
    limit: int = Field(default=20, ge=1, le=100)
    token_budget: int = Field(default=4096, ge=256, le=32768)


class ContextRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    principal: ContextPrincipal
    workspace_id: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    source: ContextSource
    mode: ContextMode
    query: str = Field(min_length=1)
    token_budget: int = Field(default=4096, ge=256, le=32768)
    intent_class: str | None = None
    target_entity_id: str | None = None
    target_entity_class: str | None = None
    policy_version: str | None = None
    trace_id: str = Field(default_factory=lambda: str(uuid4()))
    include_messages: bool = True
    voice_mode: bool = False


class ContextItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str
    record_id: str
    content: str
    score: float = Field(ge=0.0)
    trust: str
    created_at: datetime | None = None
    expires_at: datetime | None = None
    reason: str
    score_components: dict[str, float] = Field(default_factory=dict)


class ContextSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    content: str
    token_count: int = Field(ge=0)
    item_ids: list[str] = Field(default_factory=list)


class ContextResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    manifest_id: UUID
    session_id: str
    mode: ContextMode
    system_state_version: str
    policy_version: str
    system_prompt: str
    dynamic_prompt: str
    recent_messages: list[dict[str, str]]
    selected_items: list[ContextItem]
    current_input: str
    sections: list[ContextSection] = Field(default_factory=list)
    fallbacks: list[str] = Field(default_factory=list)
    truncated: bool = False

    def to_messages(self) -> list[dict[str, str]]:
        system = "\n\n".join(part for part in (self.system_prompt, self.dynamic_prompt) if part)
        return [{"role": "system", "content": system}, *self.recent_messages, {"role": "user", "content": self.current_input}]


class ContextMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    scope: ContextScope
    role: str
    content: str
    sequence: int = Field(ge=1)
    created_at: datetime
    expires_at: datetime


class MessagePage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str
    messages: list[ContextMessage]
    next_before_sequence: int | None
```

- [ ] **Step 4: Define protocols and stable domain errors**

```python
from typing import Protocol

from .models import (
    AppendMessageRequest,
    ContextItem,
    ContextMessage,
    ContextRequest,
    ContextResult,
    MessagePage,
    OperatorSearchRequest,
)


class ContextRepository(Protocol):
    async def create_session(self, scope, session_id: str) -> None: ...
    async def append_message(self, request: AppendMessageRequest) -> ContextMessage: ...
    async def get_messages(self, scope, *, before_sequence: int | None, limit: int) -> MessagePage: ...
    async def truncate_after(self, scope, *, sequence: int) -> int: ...
    async def accept_deletion(self, scope) -> str: ...
    async def delete_session_content(self, scope, deletion_id: str) -> None: ...
    async def link_thread(self, scope, *, thread_id: str) -> None: ...
    async def get_thread_scope(self, scope, *, thread_id: str) -> ContextScope: ...


class ContextCache(Protocol):
    async def append_turn(self, scope, *, role: str, content: str) -> None: ...
    async def get_turns(self, scope, *, limit: int) -> list[dict[str, str]]: ...
    async def write_perception(self, scope, *, source: str, content: str, ttl_s: int = 60) -> str: ...
    async def get_perceptions(self, scope, *, source: str, limit: int) -> list[dict[str, str]]: ...
    async def clear_session(self, scope) -> None: ...


class GraphContextStore(Protocol):
    async def delete_session(self, scope) -> int: ...


class ContextResolver(Protocol):
    async def resolve(self, request: ContextRequest) -> ContextResult: ...
    async def search(self, request: OperatorSearchRequest) -> ContextResult: ...


class PromptAssembler(Protocol):
    async def assemble(self, request: ContextRequest, candidates: list[ContextItem]) -> ContextResult: ...


class Clock(Protocol):
    def now(self): ...


class TokenCounter(Protocol):
    def count(self, text: str) -> int: ...
```

Define `ContextNotFound`, `ContextScopeDenied`, `ContextConflict`, `ContextDependencyUnavailable`, and `ContextValidationError` as specific `Exception` subclasses in `errors.py`.

- [ ] **Step 5: Export only the stable v2 interface**

`xnch/context/__init__.py` must explicitly export models, errors, `ContextService`, and protocol names through `__all__`.

- [ ] **Step 6: Run contract tests**

Run: `pytest xnch/tests/context/test_models.py -v`

Expected: PASS.

- [ ] **Step 7: Review checkpoint**

Run: `git diff --check` and inspect only the task files. Commit only if the user has explicitly authorized commits.

---

### Task 2: Add the canonical PostgreSQL schema and RLS

**Files:**
- Create: `xnch/context/migrations/001_context_v2.sql`
- Create: `xnch/context/migrations/002_context_indexes.sql`
- Create: `xnch/tests/context/test_postgres_migrations.py`

**Interfaces:**
- Consumes: scope field names and retention values from `xnch/context/models.py`.
- Produces: canonical tables, constraints, RLS policies, migration tracking, and indexes expected by Task 3 and Plan 2.

- [ ] **Step 1: Write a migration-content test**

```python
from pathlib import Path


MIGRATIONS = Path("xnch/context/migrations")


def test_context_migration_defines_scope_and_rls() -> None:
    sql = (MIGRATIONS / "001_context_v2.sql").read_text()
    for table in (
        "context_sessions",
        "context_messages",
        "context_episodes",
        "context_decisions",
        "context_patterns",
        "context_experiences",
        "context_knowledge",
        "context_outbox",
        "context_deletions",
        "context_legacy_links",
        "context_thread_links",
    ):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in sql
    assert "ENABLE ROW LEVEL SECURITY" in sql
    assert "app.subject_id" in sql
    assert "app.workspace_id" in sql


def test_context_indexes_are_separate_for_post_backfill() -> None:
    sql = (MIGRATIONS / "002_context_indexes.sql").read_text()
    assert "hnsw" in sql.lower()
    assert "tsvector" in sql.lower()
```

- [ ] **Step 2: Run the migration test**

Run: `pytest xnch/tests/context/test_postgres_migrations.py -v`

Expected: FAIL because the migration files do not exist.

- [ ] **Step 3: Write `001_context_v2.sql`**

The migration must create:

```sql
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS context_schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS context_sessions (
    session_id TEXT PRIMARY KEY,
    subject_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    source TEXT NOT NULL,
    created_by_actor_id TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    lifecycle_state TEXT NOT NULL DEFAULT 'ACTIVE',
    retention_class TEXT NOT NULL DEFAULT 'CONVERSATION_30D',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_activity_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    deleted_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS context_messages (
    id UUID PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES context_sessions(session_id) ON DELETE CASCADE,
    subject_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    source TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    sequence BIGINT NOT NULL CHECK (sequence > 0),
    provenance JSONB NOT NULL DEFAULT '{}'::jsonb,
    idempotency_key TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL,
    UNIQUE (session_id, sequence),
    UNIQUE (subject_id, workspace_id, session_id, idempotency_key)
);

CREATE TABLE IF NOT EXISTS context_episodes (
    id UUID PRIMARY KEY,
    session_id TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    source TEXT NOT NULL,
    episode_type TEXT NOT NULL,
    raw_text TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    embedding vector(384),
    importance DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    confidence DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    approved BOOLEAN NOT NULL DEFAULT FALSE,
    provenance JSONB NOT NULL DEFAULT '{}'::jsonb,
    recall_count INTEGER NOT NULL DEFAULT 0,
    last_recalled_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ,
    archived BOOLEAN NOT NULL DEFAULT FALSE,
    graph_extracted BOOLEAN NOT NULL DEFAULT FALSE,
    supersedes UUID,
    contradicted_by UUID
);
```

Add equivalent scoped tables for decisions, patterns, experiences, approved knowledge, outbox events, deletion tombstones, and migration runs. Add the idempotent source mapping table:

```sql
CREATE TABLE IF NOT EXISTS context_legacy_links (
    migration_run_id UUID NOT NULL,
    subject_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    source_system TEXT NOT NULL,
    source_record_id TEXT NOT NULL,
    target_table TEXT NOT NULL,
    target_record_id UUID NOT NULL,
    content_checksum TEXT NOT NULL,
    migrated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (source_system, source_record_id)
);

CREATE TABLE IF NOT EXISTS context_thread_links (
    thread_id TEXT PRIMARY KEY,
    subject_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    session_id TEXT NOT NULL REFERENCES context_sessions(session_id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

Add scope/expiry indexes, retention constraints, JSON validity checks, and RLS policies using transaction-local settings:

```sql
ALTER TABLE context_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE context_sessions FORCE ROW LEVEL SECURITY;

CREATE POLICY context_sessions_scope ON context_sessions
USING (
    subject_id = current_setting('app.subject_id', true)
    AND workspace_id = current_setting('app.workspace_id', true)
);

ALTER TABLE context_messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE context_messages FORCE ROW LEVEL SECURITY;

CREATE POLICY context_messages_scope ON context_messages
USING (
    subject_id = current_setting('app.subject_id', true)
    AND workspace_id = current_setting('app.workspace_id', true)
    AND session_id = current_setting('app.session_id', true)
);
```

Apply the RLS policy matrix exactly:

- `context_sessions`, `context_messages`, `context_outbox`, `context_deletions`, `context_legacy_links`, and `context_thread_links` require the current session setting and never allow cross-session reads.
- `context_episodes`, `context_decisions`, `context_patterns`, `context_experiences`, and `context_knowledge` require subject/workspace and permit a different session only when transaction-local `app.allow_cross_session=true`.
- The repository sets `app.allow_cross_session` only after `ContextService` authorizes conversation, decision, or operator-search mode. A caller cannot set PostgreSQL session variables directly.
- Expired and archived rows remain protected by the same scope predicates and are filtered in repository queries.

- [ ] **Step 4: Write `002_context_indexes.sql`**

```sql
CREATE INDEX IF NOT EXISTS idx_context_episodes_scope_expiry
    ON context_episodes (subject_id, workspace_id, expires_at)
    WHERE archived = FALSE;

CREATE INDEX IF NOT EXISTS idx_context_episodes_search
    ON context_episodes
    USING GIN (to_tsvector('english', coalesce(summary, '') || ' ' || coalesce(raw_text, '')));

CREATE INDEX IF NOT EXISTS idx_context_episodes_embedding_hnsw
    ON context_episodes
    USING hnsw (embedding vector_cosine_ops)
    WHERE archived = FALSE AND embedding IS NOT NULL;
```

The migration runner must apply `002` only when explicitly requested with `include_performance_indexes=True` so production migration can backfill first.

- [ ] **Step 5: Run the migration-content test**

Run: `pytest xnch/tests/context/test_postgres_migrations.py -v`

Expected: PASS.

- [ ] **Step 6: Review checkpoint**

Run: `git diff --check`. Commit only with explicit user authorization.

---

### Task 3: Implement the PostgreSQL repository

**Files:**
- Create: `xnch/context/postgres.py`
- Create: `xnch/tests/context/test_postgres_store.py`
- Create: `xnch/tests/context/test_postgres_store_integration.py`

**Interfaces:**
- Consumes: `ContextRepository` and models from Task 1; SQL from Task 2.
- Produces: `PostgresContextRepository.connect()`, `close()`, migration application, scoped message/session methods, and deletion state methods.

- [ ] **Step 1: Write unit tests around transaction scope and idempotency**

Use a recording fake connection to assert that `append_message()` calls, in order:

```python
assert executed[0][0].startswith("SELECT set_config('app.subject_id'")
assert "SELECT 1 FROM context_sessions" in executed[2][0]
assert "ORDER BY sequence DESC" not in executed[3][0]
assert "ON CONFLICT" in executed[-1][0]
```

Add behavior tests for:

- creating a session;
- returning an existing message for a repeated idempotency key;
- rejecting a mismatched session scope;
- paging newest messages before a cursor;
- truncating after an authorized sequence;
- accepting a deletion and marking per-store progress;
- thread links enforce the owning session and reject a mismatched resume/read;
- message/session queries never enable `app.allow_cross_session`;
- authorized conversation/decision/search repository methods explicitly enable it only inside scoped transactions.

- [ ] **Step 2: Run unit tests and verify failure**

Run: `pytest xnch/tests/context/test_postgres_store.py -v`

Expected: FAIL because `PostgresContextRepository` is missing.

- [ ] **Step 3: Implement connection setup and migration tracking**

```python
class PostgresContextRepository:
    def __init__(self, dsn: str, *, min_size: int = 1, max_size: int = 10) -> None:
        self._dsn = dsn
        self._min_size = min_size
        self._max_size = max_size
        self._pool: asyncpg.Pool | None = None

    async def connect(self, *, include_performance_indexes: bool = True) -> None:
        self._pool = await asyncpg.create_pool(
            self._dsn,
            min_size=self._min_size,
            max_size=self._max_size,
            command_timeout=60,
        )
        await self._apply_migrations(include_performance_indexes)

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None
```

Read migration files from `Path(__file__).parent / "migrations"`, apply files in lexical order, and record each version in one transaction.

- [ ] **Step 4: Implement scoped transaction setup**

```python
async def _scoped_connection(self, scope: ContextScope):
    if self._pool is None:
        raise ContextDependencyUnavailable("postgres unavailable")
    return self._pool.acquire()

async def _set_scope(
    self,
    conn: asyncpg.Connection,
    scope: ContextScope,
    *,
    allow_cross_session: bool = False,
) -> None:
    await conn.execute(
        "SELECT set_config('app.subject_id', $1, true), "
        "set_config('app.workspace_id', $2, true), "
        "set_config('app.session_id', $3, true), "
        "set_config('app.actor_id', $4, true), "
        "set_config('app.allow_cross_session', $5, true)",
        scope.subject_id,
        scope.workspace_id,
        scope.session_id,
        scope.actor_id,
        "true" if allow_cross_session else "false",
    )
```

- [ ] **Step 5: Implement idempotent message append**

Inside one transaction:

1. set scope settings;
2. lock the session row with `FOR UPDATE`;
3. return an existing row when the idempotency key matches;
4. allocate `max(sequence) + 1`;
5. insert a message expiring 30 days after creation;
6. enqueue `EPISODE_DERIVE` only for assistant messages;
7. update `last_activity_at`.

```python
existing = await conn.fetchrow(
    "SELECT * FROM context_messages "
    "WHERE subject_id = $1 AND workspace_id = $2 AND session_id = $3 "
    "AND idempotency_key = $4",
    scope.subject_id,
    scope.workspace_id,
    scope.session_id,
    request.idempotency_key,
)
if existing is not None:
    return _message_from_row(existing)
```

- [ ] **Step 6: Implement history, truncate, and deletion methods**

Use `ORDER BY sequence DESC` with a cursor, then reverse results for presentation. Truncation must verify the target sequence belongs to the scoped session, delete rows after it in one transaction, enqueue cache/graph invalidation, and return the new last page.

Deletion acceptance inserts into `context_deletions`, changes session lifecycle to `DELETING`, and enqueues one `SESSION_DELETE` outbox event. Content deletion removes messages/episodes/graph projections for the exact scope while preserving tombstone/audit rows.

- [ ] **Step 7: Add opt-in integration tests**

```python
@pytest.mark.integration
async def test_postgres_context_repository_round_trip(postgres_dsn: str) -> None:
    repo = PostgresContextRepository(postgres_dsn)
    await repo.connect(include_performance_indexes=True)
    try:
        scope = _scope()
        await repo.create_session(scope, scope.session_id)
        message = await repo.append_message(
            AppendMessageRequest(
                scope=scope,
                role="user",
                content="hello",
                idempotency_key="message-0001",
            )
        )
        assert message.sequence == 1
    finally:
        await repo.close()
```

Skip with a clear reason when `XNCH_TEST_POSTGRES_DSN` is absent.

- [ ] **Step 8: Run repository tests**

Run: `pytest xnch/tests/context/test_postgres_store.py -v`

Expected: PASS.

Run with infrastructure: `XNCH_TEST_POSTGRES_DSN="$XNCH_TEST_POSTGRES_DSN" pytest xnch/tests/context/test_postgres_store_integration.py -v`

Expected: PASS.

- [ ] **Step 9: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 4: Implement scoped Redis working memory

**Files:**
- Create: `xnch/context/cache.py`
- Create: `xnch/tests/context/test_cache.py`

**Interfaces:**
- Consumes: `ContextScope`, `ContextCache`.
- Produces: `RedisContextCache.append_turn()`, `get_turns()`, `write_perception()`, `get_perceptions()`, `clear_session()`, `set_dedup()`, `get_dedup()`, and `delete_dedup()`.

- [ ] **Step 1: Write fakeredis tests**

```python
@pytest.mark.asyncio
async def test_cache_keys_are_scope_isolated(cache: RedisContextCache) -> None:
    a = _scope(subject_id="a", session_id="one")
    b = _scope(subject_id="b", session_id="one")
    await cache.append_turn(a, role="user", content="private")
    assert await cache.get_turns(b, limit=20) == []
    assert await cache.get_turns(a, limit=20) == [
        {"role": "user", "content": "private"}
    ]
```

Add tests for 24-hour TTL, last-N ordering, 60-second perception TTL, source/session-scoped perceptions, dedup TTL, and idempotent clear.

- [ ] **Step 2: Run tests and verify failure**

Run: `pytest xnch/tests/context/test_cache.py -v`

Expected: FAIL because `RedisContextCache` is missing.

- [ ] **Step 3: Implement deterministic key derivation**

```python
import hashlib


def _scope_hash(scope: ContextScope) -> str:
    value = "\x1f".join((scope.subject_id, scope.workspace_id, scope.session_id))
    return hashlib.sha256(value.encode()).hexdigest()[:32]


def _turns_key(scope: ContextScope) -> str:
    return f"xnch:context:v2:{{{_scope_hash(scope)}}}:turns"


def _perceptions_key(scope: ContextScope, source: str) -> str:
    source_hash = hashlib.sha256(source.encode()).hexdigest()[:16]
    return f"xnch:context:v2:{{{_scope_hash(scope)}}}}:perceptions:{source_hash}"


def _dedup_key(scope: ContextScope, idempotency_key: str) -> str:
    digest = hashlib.sha256(idempotency_key.encode()).hexdigest()
    return f"xnch:context:v2:{{{_scope_hash(scope)}}}:dedup:{digest}"
```

Use list operations for turns, string JSON for dedup, and `UNLINK` for deletion. `append_turn()` must refresh the 24-hour TTL; dedup defaults to 120 seconds.

- [ ] **Step 4: Run cache tests**

Run: `pytest xnch/tests/context/test_cache.py -v`

Expected: PASS.

- [ ] **Step 5: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 5: Implement outbox processing and deletion lifecycle

**Files:**
- Create: `xnch/context/outbox.py`
- Create: `xnch/context/lifecycle.py`
- Create: `xnch/tests/context/test_outbox.py`
- Create: `xnch/tests/context/test_lifecycle.py`

**Interfaces:**
- Consumes: `ContextRepository`, `ContextCache`, `GraphContextStore`.
- Produces: `OutboxProcessor.start()`, `stop()`, `run_once()` and `DeletionCoordinator.delete_session()`.

- [ ] **Step 1: Write failing outbox tests**

Cover:

- claim uses `FOR UPDATE SKIP LOCKED`;
- successful handlers mark `COMPLETED`;
- retryable failures increment attempts and set `next_attempt_at`;
- terminal deletion failure marks `FAILED` and emits a content-free event;
- handlers receive decoded scope and payload;
- `run_once()` processes a bounded batch and stops cleanly.

- [ ] **Step 2: Write failing lifecycle tests**

```python
@pytest.mark.asyncio
async def test_delete_session_clears_every_dependency(coordinator, scope) -> None:
    result = await coordinator.delete_session(scope)
    assert result["state"] == "RUNNING"
    coordinator.repository.assert_session_deleting(scope)
    coordinator.cache.clear_session.assert_awaited_once_with(scope)
    coordinator.graph.delete_session.assert_awaited_once_with(scope)
    coordinator.repository.mark_deletion_step.assert_awaited()
```

Add retry tests that rerun only incomplete dependency steps.

- [ ] **Step 3: Run tests and verify failures**

Run: `pytest xnch/tests/context/test_outbox.py xnch/tests/context/test_lifecycle.py -v`

Expected: FAIL because the modules are missing.

- [ ] **Step 4: Implement bounded outbox claiming**

```python
rows = await conn.fetch(
    "SELECT id, event_type, scope, payload, attempts "
    "FROM context_outbox "
    "WHERE status = 'PENDING' AND next_attempt_at <= now() "
    "ORDER BY created_at "
    "FOR UPDATE SKIP LOCKED "
    "LIMIT $1",
    batch_size,
)
```

Handlers are keyed by `OutboxEvent`. Process each event in its own transaction so unrelated work is not lost. Exponential retry delay is capped at 300 seconds.

- [ ] **Step 5: Implement deletion dependency state**

Track `POSTGRES`, `REDIS`, and `MEMGRAPH` independently. PostgreSQL content deletion runs first, Redis and Memgraph may run concurrently, and completion is recorded only after all three acknowledge. Tombstones remain after completion.

- [ ] **Step 6: Run outbox and lifecycle tests**

Run: `pytest xnch/tests/context/test_outbox.py xnch/tests/context/test_lifecycle.py -v`

Expected: PASS.

- [ ] **Step 7: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 6: Implement the write-side ContextService

**Files:**
- Create: `xnch/context/service.py`
- Create: `xnch/security/redaction.py`
- Modify: `xnch/memory/session_ingest/redactor.py`
- Create: `xnch/tests/context/test_service.py`
- Create: `xnch/tests/security/test_redaction.py`
- Modify: `xnch/context/__init__.py`

**Interfaces:**
- Consumes: repository, cache, resolver, assembler, and lifecycle protocols.
- Produces: `ContextService.start_session()`, `append_message()`, `append_knowledge()`, `append_proactivity_event()`, `write_perception()`, `resolve()`, `search()`, `surface_proactivity()`, `get_history()`, `truncate_after()`, `delete_session()`, `health()`, and `close()`.

- [ ] **Step 1: Write service behavior tests**

Test that:

- session creation is idempotent;
- append writes PostgreSQL before Redis;
- Redis failure leaves the canonical message and marks cache refresh work;
- bearer tokens, JWTs, private keys, cloud keys, and credentialed connection strings are redacted before canonical writes;
- repeated idempotency keys return one message;
- history delegates with the requested cursor and limit;
- truncation requires the target sequence in the same session;
- deletion accepts a durable tombstone before dependency work;
- `resolve()` delegates exactly once to the resolver;
- operator search cannot target a different subject without an authorized elevated principal;
- approved knowledge and proactivity writes are idempotent and scoped;
- proactivity reads exclude expired events;
- perceptions are scope-isolated and default to a 60-second TTL;
- `close()` closes owned resources once.

- [ ] **Step 2: Run service tests and verify failure**

Run: `pytest xnch/tests/context/test_service.py -v`

Expected: FAIL because `ContextService` is missing.

- [ ] **Step 3: Implement the service with explicit dependencies**

```python
class ContextService:
    def __init__(
        self,
        *,
        repository: ContextRepository,
        cache: ContextCache,
        resolver: ContextResolver,
        lifecycle: DeletionCoordinator,
        state_version: Callable[[], Awaitable[str]],
        policy_version: Callable[[], Awaitable[str]],
    ) -> None:
        self._repository = repository
        self._cache = cache
        self._resolver = resolver
        self._lifecycle = lifecycle
        self._state_version = state_version
        self._policy_version = policy_version
```

Move the existing session-ingest redaction patterns into `xnch/security/redaction.py` and keep the old module as a compatibility re-export. `ContextService.append_message()`, `append_knowledge()`, and `append_proactivity_event()` call `redact_text()` before repository writes; findings increment content-free redaction metrics and are never logged with values.

`append_message()` performs the canonical write, attempts cache refresh, and returns a minimal `ContextResult` containing pinned versions. `resolve()` delegates to the resolver; the resolver in Plan 2 returns the complete result.

- [ ] **Step 4: Run service and redaction tests**

Run: `pytest xnch/tests/context/test_service.py xnch/tests/security/test_redaction.py -v`

Expected: PASS.

- [ ] **Step 5: Run the complete foundation suite**

Run: `pytest xnch/tests/context -v`

Expected: PASS, with infrastructure tests skipped when test DSNs are absent.

- [ ] **Step 6: Verify no legacy imports entered the package**

Run: `python -c "from pathlib import Path; text='\\n'.join(p.read_text() for p in Path('xnch/context').rglob('*.py')); assert 'graph_store import' not in text; assert 'ExperienceStore' not in text; assert 'agentmemory' not in text"`

Expected: exit code 0.

- [ ] **Step 7: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

## Foundation Completion

Run:

```bash
pytest xnch/tests/context -v
pytest xnch/tests/test_working_memory.py xnch/tests/test_memory.py -v
```

Expected: all foundation and unaffected legacy tests PASS. Do not proceed to Plan 2 until this block is green.
