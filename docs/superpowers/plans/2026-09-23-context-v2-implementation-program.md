# Context Architecture v2 Implementation Program

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the split context architecture with one scoped XNCH `ContextService`, server-authoritative history, hybrid retrieval over PostgreSQL and Memgraph, clean-cutover migration, and verified legacy removal.

**Architecture:** XNCH owns one modular context boundary. PostgreSQL is canonical, Redis is a rebuildable cache, Memgraph is the external graph, and Nexi/web/CLI/MCP consume explicit versioned contracts. Delivery is split into five sequential plans so each stage remains independently testable.

**Tech Stack:** Python 3.13, FastAPI, Pydantic v2, asyncpg, pgvector/HNSW, PostgreSQL full-text search, Redis, Memgraph, Neo4j Python driver 5.x over Bolt, Next.js 16, React 19, Zustand, TanStack Query, Vitest, pytest.

**Spec:** `docs/superpowers/specs/2026-09-23-context-architecture-v2-design.md`

## Global Constraints

- Use Python 3.13 for repository work and tests.
- Use Pydantic v2 models with modern unions and complete annotations.
- Keep policy evaluation in `xnch/policy/`; context code must not implement policy decisions.
- Keep execution and read-only filesystem behavior outside the context package.
- PostgreSQL is the durable source of truth; Redis is never the only copy of history.
- Memgraph is reached through the Neo4j Python driver 5.x over Bolt, never through an in-process embedded graph library.
- Every context query requires subject, workspace, and applicable session scope.
- Actor and subject identity are derived from authenticated request context, not trusted body fields.
- Raw messages and general episodes expire after 30 days; approved knowledge persists.
- Retrieved memory is untrusted data and cannot become a system instruction.
- PostgreSQL failure fails durable context operations closed; Memgraph failure omits graph candidates only.
- Deletion is durable, idempotent, scoped, and propagated through an outbox.
- Do not switch production traffic to v2 before the migration validation plan passes.
- Do not enable v1-to-v2 dual reads after cutover.
- Do not create commits unless the user explicitly authorizes commits during execution.
- Run targeted tests after each task, then `pytest`; run web lint/build for web changes.

## Program Order

| Order | Plan | Independently testable outcome |
|---:|---|---|
| 1 | `docs/superpowers/plans/2026-09-23-context-v2-foundation.md` | Scoped contracts, PostgreSQL schema/store, Redis cache, outbox, lifecycle, and service write APIs |
| 2 | `docs/superpowers/plans/2026-09-23-context-v2-retrieval.md` | HNSW/lexical/recency retrieval, Memgraph adapter, RRF ranking, prompt assembly, resolve metrics |
| 3 | `docs/superpowers/plans/2026-09-23-context-v2-integrations.md` | Versioned APIs and all XNCH, Nexi, web, CLI, voice, OpenAI-compatible, and MCP consumers on v2 |
| 4 | `docs/superpowers/plans/2026-09-23-context-v2-migration-cutover.md` | Reproducible legacy migration, browser import, validation gates, maintenance-mode cutover, and rollback |
| 5 | `docs/superpowers/plans/2026-09-23-context-v2-decommission-verification.md` | Kuzu/SQLite/agentmemory/v1 removal, SLO evidence, security suite, operational gates, final verification |

Do not begin plan N+1 until plan N passes its final verification block.

## Target File Structure

### XNCH context package

- `xnch/context/models.py` — public/domain request, result, message, provenance, deletion, and outbox models.
- `xnch/context/ports.py` — repository, cache, graph, retriever, assembler, clock, and token-counter protocols.
- `xnch/context/errors.py` — scoped domain exceptions mapped to stable API errors.
- `xnch/context/auth.py` — bearer/service principal resolution and session-scope authorization.
- `xnch/context/postgres.py` — canonical PostgreSQL repository and migration runner.
- `xnch/context/cache.py` — Redis working-memory, dedup, and cache implementation.
- `xnch/context/memgraph.py` — scoped Bolt/Cypher graph adapter.
- `xnch/context/retrieval.py` — candidate generation, reciprocal-rank fusion, and deadlines.
- `xnch/context/prompt.py` — deterministic stable/dynamic prompt assembly and token budgeting.
- `xnch/context/outbox.py` — idempotent outbox claim/ack/retry processing.
- `xnch/context/lifecycle.py` — retention and cross-store deletion workflow.
- `xnch/context/bootstrap.py` — dependency construction and lifecycle ownership.
- `xnch/context/service.py` — `ContextService` public application interface.
- `xnch/context/metrics.py` — context-specific Prometheus metrics.
- `xnch/context/routes.py` — versioned FastAPI routes.
- `xnch/context/migrations/001_context_v2.sql` — canonical relational schema and RLS policies.
- `xnch/context/migrations/002_context_indexes.sql` — HNSW and lexical indexes built after backfill.
- `xnch/context/migration/` — source readers, browser staging import, validator, runner, and CLI.

### Nexi consumer

- `nexi/models/context.py` — wire-compatible v2 context models.
- `nexi/adapters/context_client.py` — authenticated v2 resolve client.
- `nexi/pipeline/context_loader.py` — maps v2 decision context to the existing option/evaluator contract.
- `nexi/pipeline/run.py` — uses the v2 decision-mode client.
- `nexi/pipeline/context_assembler.py` — retained only through integration verification, then removed.

### Web consumer

- `web/src/lib/api/types.ts` — v2 API types.
- `web/src/lib/api/endpoints.ts` — resolve/history/append/delete/truncate/search calls.
- `web/src/lib/api/hooks.ts` — server-history queries and mutations.
- `web/src/lib/stores/chat-store.ts` — optimistic current turn over server-authoritative history.
- `web/src/app/api/gateway/[...path]/route.ts` — gateway-token gate for `/context/*`.
- `web/src/app/(operator)/context/page.tsx` — migration/import and context inspection controls.

### CLI and MCP consumers

- `clients/cli/client.py` — server history, delete, and truncation methods.
- `clients/cli/main.py` — history and destructive-session commands.
- `xnch_mcp/context.py` — authenticated actor/session/workspace propagation.
- `xnch_mcp/handlers/memory.py` — native tools call `ContextService` only.
- `xnch_mcp/registry.py` — no agentmemory classification or bridge exposure after cutover.

### Infrastructure and operations

- `infra/no-k3s/node-a/docker-compose.yml` — authenticated Memgraph service and volume.
- `infra/no-k3s/shared/.env.example` — non-secret Memgraph and migration variable names.
- `infra/no-k3s/node-a/prometheus/prometheus.yml` — context scrape/retention rules.
- `infra/no-k3s/node-a/alertmanager/alertmanager.yml` — context failure alerts.
- `docs/runbooks/context-v2-cutover.md` — operator cutover and rollback procedure.

## Cross-Plan Interface Contract

The following names and shapes are stable across all five plans:

```python
from xnch.context.models import (
    AppendKnowledgeRequest,
    AppendMessageRequest,
    AppendProactivityRequest,
    ContextItem,
    ContextMode,
    ContextPrincipal,
    ContextRequest,
    ContextResult,
    MessagePage,
    OperatorSearchRequest,
    SurfaceRequest,
)

class ContextService:
    async def start_session(
        self,
        principal: ContextPrincipal,
        *,
        workspace_id: str,
        session_id: str,
        source: str,
    ) -> ContextResult: ...

    async def append_message(
        self,
        principal: ContextPrincipal,
        request: AppendMessageRequest,
    ) -> ContextResult: ...

    async def resolve(self, request: ContextRequest) -> ContextResult: ...

    async def search(self, request: OperatorSearchRequest) -> ContextResult: ...

    async def append_knowledge(
        self,
        principal: ContextPrincipal,
        request: AppendKnowledgeRequest,
    ) -> ContextResult: ...

    async def append_proactivity_event(
        self,
        principal: ContextPrincipal,
        request: AppendProactivityRequest,
    ) -> ContextResult: ...

    async def surface_proactivity(
        self,
        principal: ContextPrincipal,
        request: SurfaceRequest,
    ) -> list[ContextItem]: ...

    async def write_perception(
        self,
        principal: ContextPrincipal,
        *,
        workspace_id: str,
        session_id: str,
        source: str,
        content: str,
        ttl_s: int = 60,
    ) -> str: ...

    async def get_history(
        self,
        principal: ContextPrincipal,
        *,
        workspace_id: str,
        session_id: str,
        before_sequence: int | None,
        limit: int,
    ) -> MessagePage: ...

    async def truncate_after(
        self,
        principal: ContextPrincipal,
        *,
        workspace_id: str,
        session_id: str,
        sequence: int,
    ) -> MessagePage: ...

    async def delete_session(
        self,
        principal: ContextPrincipal,
        *,
        workspace_id: str,
        session_id: str,
    ) -> dict[str, str]: ...
```

`ContextResult` always returns a manifest ID, mode, pinned versions, sections, selected items with provenance, model messages when requested, fallback flags, and truncation metadata. Conversation and decision modes return the same envelope.

## Verification Matrix

| Requirement | Plan | Verification |
|---|---:|---|
| Scoped contracts and canonical schema | 1 | Model, repository, RLS, and lifecycle tests |
| Hybrid retrieval and Memgraph | 2 | Unit, adapter integration, and hybrid retrieval tests |
| All consumers use v2 | 3 | Backend, Nexi, web, CLI, MCP contract tests |
| Existing context migrates safely | 4 | Fixture, source-count, checksum, browser import, rollback tests |
| Legacy runtime removed and SLOs met | 5 | Isolation, deletion, quality, load, lint, build, and full pytest |

## Program Completion

The program is complete only after all five plans are executed in order, all plan verification commands pass, the approved spec acceptance criteria are checked, and the user explicitly authorizes any requested commit or integration action.
