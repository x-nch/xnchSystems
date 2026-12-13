# Context Architecture v2 Migration and Cutover Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build and rehearse a reproducible migration from Redis, PostgreSQL, SQLite, Kuzu, browser local history, and agentmemory into scoped v2 storage, then perform a validated clean cutover with explicit rollback behavior.

**Architecture:** Migration is a separate package with source readers, deterministic record transforms, idempotent target writers, a manifest, and hard validation gates. A preparation release stages browser imports without serving v2 traffic. The maintenance window quiesces writers, runs the final delta, validates, switches configuration atomically, and activates v2.

**Tech Stack:** Python 3.13, asyncpg, Redis, SQLite/aiosqlite, Kuzu migration reader, Memgraph Bolt, FastAPI, Next.js/React, MCP `am_memory_export`, pytest, Docker Compose.

**Spec:** `docs/superpowers/specs/2026-09-23-context-architecture-v2-design.md`

## Global Constraints

- Complete Plans 1–3 before starting this plan.
- Do not delete or mutate a legacy source during a rehearsal.
- Production migration writes only to v2 target tables and `context_legacy_links`.
- Browser import is explicit, acknowledged, and reversible before local data is cleared.
- Expired Redis data is archived but not reactivated.
- Agentmemory is exported through its supported `am_memory_export` MCP tool.
- Every validation mismatch aborts cutover.
- Before v2 writes are enabled, rollback may restore v1 snapshots.
- After v2 writes are enabled, incident recovery is forward-fix/reconciliation; stale v1 writers must not return.
- Commit only when the user explicitly authorizes commits.

---

### Task 1: Define migration records, manifests, and source protocols

**Files:**
- Create: `xnch/context/migration/__init__.py`
- Create: `xnch/context/migration/models.py`
- Create: `xnch/context/migration/sources.py`
- Create: `xnch/tests/context/migration/__init__.py`
- Create: `xnch/tests/context/migration/test_models.py`

**Interfaces:**
- Produces: `MigrationScope`, `MigrationRecord`, `MigrationManifest`, `SourceCounts`, `ValidationResult`, and `LegacySourceReader`.
- Consumes: canonical scope and target IDs from the v2 models/schema.

- [ ] **Step 1: Write failing model and checksum tests**

```python
from uuid import uuid4

from xnch.context.migration.models import MigrationRecord, MigrationScope


def test_migration_record_checksum_is_stable() -> None:
    record = MigrationRecord(
        run_id=uuid4(),
        source_system="POSTGRES",
        source_record_id="episode-1",
        kind="EPISODE",
        scope=MigrationScope.default(),
        payload={"summary": "deploy succeeded"},
    )
    assert record.content_checksum == record.calculate_checksum()
    assert record.calculate_checksum() == record.model_copy(deep=True).calculate_checksum()
```

Add tests for required scope, canonical JSON ordering, expiry, duplicate source IDs, and manifest count reconciliation.

- [ ] **Step 2: Run tests and verify failure**

Run: `pytest xnch/tests/context/migration/test_models.py -v`

Expected: FAIL because the migration package is missing.

- [ ] **Step 3: Implement migration models**

```python
class MigrationScope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    subject_id: str
    workspace_id: str
    session_id: str
    source: str
    actor_id: str
    actor_role: str

    @classmethod
    def default(cls) -> "MigrationScope":
        return cls(
            subject_id="legacy",
            workspace_id="default",
            session_id="legacy",
            source="MIGRATION",
            actor_id="migration",
            actor_role="SYSTEM",
        )


class MigrationRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: UUID
    source_system: str
    source_record_id: str
    kind: str
    scope: MigrationScope
    payload: dict[str, Any]
    source_timestamp: datetime | None = None
    expires_at: datetime | None = None
    embedding: list[float] | None = None

    def calculate_checksum(self) -> str:
        encoded = json.dumps(self.payload, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(encoded.encode()).hexdigest()

    @property
    def content_checksum(self) -> str:
        return self.calculate_checksum()
```

- [ ] **Step 4: Define source and target protocols**

```python
class LegacySourceReader(Protocol):
    source_system: str

    async def count(self) -> int: ...
    async def read(self) -> AsyncIterator[MigrationRecord]: ...


class MigrationTarget(Protocol):
    async def write(self, record: MigrationRecord) -> str: ...
    async def link_existing(self, record: MigrationRecord) -> bool: ...
    async def counts(self) -> dict[str, int]: ...
```

- [ ] **Step 5: Run model tests**

Run: `pytest xnch/tests/context/migration/test_models.py -v`

Expected: PASS.

- [ ] **Step 6: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 2: Implement Redis, PostgreSQL, SQLite, and Kuzu readers

**Files:**
- Create: `xnch/context/migration/redis_source.py`
- Create: `xnch/context/migration/postgres_source.py`
- Create: `xnch/context/migration/sqlite_source.py`
- Create: `xnch/context/migration/kuzu_source.py`
- Create: `xnch/tests/context/migration/test_redis_source.py`
- Create: `xnch/tests/context/migration/test_postgres_source.py`
- Create: `xnch/tests/context/migration/test_sqlite_source.py`
- Create: `xnch/tests/context/migration/test_kuzu_source.py`

**Interfaces:**
- Produces: `RedisLegacySource`, `PostgresLegacySource`, `SqliteLegacySource`, and `KuzuLegacySource`.
- Consumes: old key/table/collection layouts and v2 `MigrationRecord`.

- [ ] **Step 1: Write fixture-based reader tests**

Create one fixture per source with two scopes and stable IDs. Assert record counts, canonical payload fields, source timestamps, expiry, embedding preservation, and deterministic checksums. Assert readers never call delete/update methods.

- [ ] **Step 2: Run tests and verify failure**

Run: `pytest xnch/tests/context/migration/test_redis_source.py xnch/tests/context/migration/test_postgres_source.py xnch/tests/context/migration/test_sqlite_source.py xnch/tests/context/migration/test_kuzu_source.py -v`

Expected: FAIL because readers are missing.

- [ ] **Step 3: Implement Redis export**

Scan `session:*` without deleting keys. Distinguish string idempotency contexts from `*:turns` lists. Assign the explicit default migration scope when legacy records have no subject/workspace. Include TTL metadata; classify already expired records as archive-only with `expires_at` in the past. The runner writes archive-only payloads to the encrypted migration archive path from the manifest and never inserts them into v2 retrieval tables.

- [ ] **Step 4: Implement PostgreSQL export**

Read legacy `episodes`, `decision_episodes`, `patterns`, and `relationship_memory`. Preserve embeddings when their dimension is 384; otherwise set `embedding=None` and mark the record for re-embedding. Do not read LangGraph checkpoint rows as conversational history.

- [ ] **Step 5: Implement SQLite export**

Read `episodes`, `patterns`, and `experiences` through read-only SQLite connections. Map the SQLite experience tuple into v2 `context_experiences`; map decision episodes into `context_decisions`; do not migrate unrelated SQLite governance tables.

- [ ] **Step 6: Implement Kuzu export**

Open the source Kuzu database read-only, fetch entity and relation properties, convert timestamps to UTC, and assign source IDs `kuzu-entity:<id>` and `kuzu-relation:<id>`. Close the Kuzu connection without deleting the source database.

- [ ] **Step 7: Run reader tests**

Run: `pytest xnch/tests/context/migration/test_*_source.py -v`

Expected: PASS.

- [ ] **Step 8: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 3: Implement agentmemory export into approved knowledge

**Files:**
- Create: `xnch/context/migration/agentmemory_source.py`
- Create: `xnch/tests/context/migration/test_agentmemory_source.py`
- Modify: `infra/no-k3s/shared/mcp-servers.example.yaml`

**Interfaces:**
- Produces: `AgentMemoryLegacySource.read_export(path)` and a normalized approved-knowledge record stream.
- Consumes: the JSON returned by the supported `am_memory_export` MCP tool.

- [ ] **Step 1: Write failing export parser tests**

Use representative export JSON with memories, lessons, sessions, and unsupported operational records. Assert approved facts/lessons become `context_knowledge` payloads with stable agentmemory IDs and checksums; sessions are archived but not injected as approved knowledge.

- [ ] **Step 2: Run tests and verify failure**

Run: `pytest xnch/tests/context/migration/test_agentmemory_source.py -v`

Expected: FAIL because the source is missing.

- [ ] **Step 3: Implement export parsing**

```python
class AgentMemoryLegacySource:
    source_system = "AGENTMEMORY"

    async def read_export(self, path: Path) -> AsyncIterator[MigrationRecord]:
        payload = json.loads(path.read_text())
        for group in ("memories", "lessons"):
            for item in payload.get(group, []):
                yield _knowledge_record(item, group)
```

Preserve source IDs, concepts, files, timestamps, and confidence when present. Redact secrets before target insertion.

- [ ] **Step 4: Update the migration MCP example**

Add `memory_export` to the agentmemory migration allowlist while v1 is being decommissioned. Do not expose write tools in the migration reader.

- [ ] **Step 5: Run tests**

Run: `pytest xnch/tests/context/migration/test_agentmemory_source.py -v`

Expected: PASS.

- [ ] **Step 6: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 4: Add staged browser history import

**Files:**
- Create: `xnch/context/migration/browser.py`
- Create: `xnch/context/migration/routes.py`
- Modify: `xnch/context/bootstrap.py`
- Modify: `xnch/config.py`
- Modify: `xnch/main.py`
- Modify: `web/src/lib/stores/chat-store.ts`
- Modify: `web/src/app/(operator)/context/page.tsx`
- Modify: `web/src/lib/api/endpoints.ts`
- Modify: `web/src/lib/api/types.ts`
- Create: `web/src/lib/stores/chat-export.test.ts`
- Create: `xnch/tests/context/migration/test_browser_import.py`

**Interfaces:**
- Produces: `POST /context-migration/v1/browser-import`, migration-token authentication, staged browser conversations, and an explicit operator import action.
- Consumes: browser Zustand conversations and canonical v2 message/session writers.

- [ ] **Step 1: Write failing browser import tests**

Cover:

- migration route rejects missing/incorrect migration token;
- browser payload cannot override authenticated subject/actor;
- conversation/message IDs remain stable;
- duplicate import is idempotent;
- staged sessions are not resolvable through normal v2 routes;
- malformed local messages produce per-record errors without discarding valid conversations;
- local transcripts clear only after v2 activation and reconstruction acknowledgement.

- [ ] **Step 2: Run tests and verify failure**

Run: `pytest xnch/tests/context/migration/test_browser_import.py -v`

Expected: FAIL because staging routes and browser exporter are missing.

- [ ] **Step 3: Add migration-only settings and router**

```python
context_migration_enabled: bool = False
context_migration_token: str = Field(default="", validation_alias="XNCH_CONTEXT_MIGRATION_TOKEN")
```

Mount the migration router only when both migration mode and a non-empty token are enabled. It is separate from `/context/v2` and cannot serve runtime traffic.

- [ ] **Step 4: Implement deterministic browser transforms**

Export each conversation as session metadata plus ordered user/assistant messages. Exclude incomplete streaming messages, local abort controllers, and tool traces that are not canonical messages. Generate `legacy-browser:<conversation-id>:<message-id>` source IDs.

- [ ] **Step 5: Add the operator import action**

The context page displays conversation count, imported count, skipped count, and errors. Import is manual, resumable, and idempotent. It does not clear localStorage during the preparation release.

- [ ] **Step 6: Run backend and web tests**

Run:

```bash
pytest xnch/tests/context/migration/test_browser_import.py -v
npm --prefix web test -- --run src/lib/stores/chat-export.test.ts
npm --prefix web run lint
npm --prefix web run build
```

Expected: all commands PASS.

- [ ] **Step 7: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 5: Implement idempotent target writers and manifest tracking

**Files:**
- Create: `xnch/context/migration/target.py`
- Create: `xnch/context/migration/runner.py`
- Create: `xnch/context/migration/validator.py`
- Create: `xnch/tests/context/migration/test_target.py`
- Create: `xnch/tests/context/migration/test_runner.py`

**Interfaces:**
- Produces: `V2MigrationTarget`, `MigrationRunner.run_source()`, `MigrationRunner.finalize_indexes()`, and `MigrationManifest` persistence.
- Consumes: source readers, canonical repository, and `context_legacy_links`.

- [ ] **Step 1: Write failing target idempotency tests**

Assert that:

- the same `(source_system, source_record_id)` returns the existing target ID;
- a changed checksum fails with a conflict;
- target and link commit in one transaction;
- a failed target insert leaves no link;
- rerun produces no duplicate session, message, episode, knowledge, decision, pattern, experience, entity, or relation.

- [ ] **Step 2: Write failing runner tests**

Cover resumable batches, per-source counts, deterministic order, re-embedding for invalid dimensions, archive-only expired Redis records, and manifest updates after each committed batch.

- [ ] **Step 3: Run tests and verify failure**

Run: `pytest xnch/tests/context/migration/test_target.py xnch/tests/context/migration/test_runner.py -v`

Expected: FAIL because target/runner modules are missing.

- [ ] **Step 4: Implement transactional target writes**

For each record:

1. check `context_legacy_links` by source system and source ID;
2. return the existing target on matching checksum;
3. write the target row;
4. write the link row;
5. commit both.

Use explicit target mappers for each record kind. Do not concatenate untrusted identifiers into SQL.

- [ ] **Step 5: Implement batched migration**

Order records by source system, kind, source timestamp, and source ID. Commit every configured batch. Record expected count, imported count, linked count, skipped count, and error count in `context_migration_runs`. After every source is imported and all retained vectors have dimension 384, call `finalize_indexes()` to apply migration 002; never create production HNSW/GIN indexes before backfill completes.

- [ ] **Step 6: Run target and runner tests**

Run: `pytest xnch/tests/context/migration/test_target.py xnch/tests/context/migration/test_runner.py -v`

Expected: PASS.

- [ ] **Step 7: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 6: Implement hard validation gates

**Files:**
- Modify: `xnch/context/migration/validator.py`
- Create: `xnch/context/migration/baseline.py`
- Create: `xnch/tests/context/migration/test_validator.py`
- Create: `xnch/tests/context/migration/test_baseline.py`
- Create: `xnch/tests/context/migration/fixtures.py`
- Create: `tests/fixtures/context_v2_queries.json`

**Interfaces:**
- Produces: `MigrationValidator.validate()` and one `ValidationResult` per mandatory gate.
- Consumes: source counts, manifest, target counts, RLS scope checks, indexes, graph, and representative query fixtures.

- [ ] **Step 1: Write failing validation tests**

Create deliberate failures for every gate:

- count mismatch;
- checksum mismatch;
- missing subject/workspace/session scope;
- invalid embedding dimension;
- missing HNSW/GIN index;
- orphan foreign key;
- incorrect Memgraph scope/node/relation count;
- wrong retention classification;
- failed session reconstruction;
- failed decision manifest resolution;
- failed representative retrieval query;
- failed deletion dry run;
- failed application contract fixture.

- [ ] **Step 2: Run tests and verify failure**

Run: `pytest xnch/tests/context/migration/test_validator.py -v`

Expected: FAIL because validation gates are incomplete.

- [ ] **Step 3: Implement validation gates**

Each gate returns:

```python
class ValidationResult(BaseModel):
    name: str
    passed: bool
    expected: float | int | str | list | dict | None
    actual: float | int | str | list | dict | None
    failures: list[str]
    blocking: bool = True
```

`MigrationValidator.validate()` returns immediately on the first blocking failure and writes a content-free manifest result.

- [ ] **Step 4: Add representative query fixtures**

Create at least 200 labeled context queries spanning conversation, decision, identity, approved knowledge, graph relationships, negative scope, expired records, and conflicts. Store expected source types and acceptable record IDs.

- [ ] **Step 5: Record the v1 retrieval baseline**

Run the labeled fixtures against the current retrieval implementation before cutover. `baseline.py` writes only aggregate Recall@5, nDCG@5, latency percentiles, fixture version, and dataset counts to the migration manifest. A baseline is mandatory before browser finalization.

- [ ] **Step 6: Add deletion rehearsal**

Run deletion against an isolated target copy or transaction that is rolled back. Verify PostgreSQL, Redis, and Memgraph dependencies all acknowledge and no cross-scope graph nodes disappear.

- [ ] **Step 7: Run validator and baseline tests**

Run: `pytest xnch/tests/context/migration/test_validator.py xnch/tests/context/migration/test_baseline.py -v`

Expected: PASS.

- [ ] **Step 8: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 7: Add the migration CLI and cutover runbook

**Files:**
- Create: `xnch/context/migration/cli.py`
- Modify: `xnch/pyproject.toml`
- Create: `docs/runbooks/context-v2-cutover.md`
- Create: `tests/test_context_migration_cli.py`

**Interfaces:**
- Produces: `xnch-context-migrate export`, `import`, `baseline`, `validate`, `finalize-browser`, and `status` commands.
- Consumes: source connections, migration manifest, operator acknowledgements, and validation results.

- [ ] **Step 1: Write failing CLI tests**

Assert exit codes and machine-readable output for export, import, baseline capture, validation failure, successful validation, browser finalization, and resume. `finalize-browser` must fail when the v1 baseline is absent. Secrets must not appear in output.

- [ ] **Step 2: Run tests and verify failure**

Run: `pytest tests/test_context_migration_cli.py -v`

Expected: FAIL because the CLI is missing.

- [ ] **Step 3: Implement the CLI**

Add root script:

```toml
[project.scripts]
xnch-context-migrate = "xnch.context.migration.cli:main"
```

Commands accept explicit paths/DSNs and a manifest path. `validate` returns non-zero on any blocking failure. `finalize-browser` requires an active-v2 health check and successful reconstruction for every acknowledged browser import.

- [ ] **Step 4: Write the operator runbook**

Document exact preflight, backup, maintenance, export, import, validation, configuration switch, browser finalization, health verification, pre-write rollback, post-write forward-fix, and archive commands. Include the point after which v1 writers cannot be re-enabled.

- [ ] **Step 5: Run CLI tests**

Run: `pytest tests/test_context_migration_cli.py -v`

Expected: PASS.

- [ ] **Step 6: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 8: Rehearse the complete migration

**Files:**
- Modify: `tests/test_context_migration_e2e.py`
- Create: `infra/no-k3s/node-a/systemd/xnch-context-migration.service`

**Interfaces:**
- Consumes: all migration components.
- Produces: repeatable rehearsal evidence without touching production sources.

- [ ] **Step 1: Add an isolated end-to-end test**

Start disposable PostgreSQL, Redis, and Memgraph services. Seed all legacy source fixtures, run export/import/validation, restart the target repository, and reconstruct representative sessions and decision manifests.

- [ ] **Step 2: Add the one-shot migration service**

The systemd unit runs `xnch-context-migrate` with an environment file, writes only content-free status, and is manually started rather than timer-driven.

- [ ] **Step 3: Run the rehearsal**

Run:

```bash
pytest tests/test_context_migration_e2e.py -v
pytest xnch/tests/context/migration -v
```

Expected: PASS.

- [ ] **Step 4: Run full repository verification**

Run:

```bash
pytest -x --no-header
npm --prefix web run lint
npm --prefix web run build
```

Expected: all commands PASS.

- [ ] **Step 5: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

## Production Cutover Gate

Do not execute production migration without explicit user authorization. At the maintenance window:

```bash
systemctl stop xnch.service
systemctl stop xnch-memory.service
systemctl stop nexi.service
```

Then follow `docs/runbooks/context-v2-cutover.md` exactly. The run is complete only when all validation gates pass, v2 health is green, representative web/CLI/Nexi/MCP requests work, browser imports are finalized, and the manifest plus backups are stored in the approved archive location.
