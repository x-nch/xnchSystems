# Context Architecture v2 Decommission and Verification Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move remaining background writers to v2, remove Kuzu/agentmemory/legacy context routes and dependencies, prove the security/quality/performance/deletion SLOs, and complete operational decommission after the rollback deadline.

**Architecture:** Only after the migration plan has enabled v2 and the approved pre-write rollback deadline has passed, this plan deletes legacy context code and dependencies. Background learning and ingestion emit v2 outbox work; v2 services become the only context runtime.

**Tech Stack:** Python 3.13, PostgreSQL/pgvector, Memgraph, Redis, FastAPI, Prometheus, Alertmanager, pytest, Vitest, ESLint, Next.js build.

**Spec:** `docs/superpowers/specs/2026-09-23-context-architecture-v2-design.md`

## Global Constraints

- Complete Plans 1–4 and confirm the pre-write rollback deadline has passed.
- Do not remove `aiosqlite`; unrelated governance, goals, workflows, and approvals still use SQLite.
- Remove SQLite only as a context, episodic, pattern, or experience store.
- Do not remove the general MCP bridge solely because agentmemory is removed.
- Do not decommission source backups or migration archives before the approved archive policy expires.
- No runtime code may import Kuzu, legacy `PgEpisodicStore`, legacy `WorkingMemory`, agentmemory prefetch, or the old context assembler.
- Metrics and traces must not contain content.
- Commit only when the user explicitly authorizes commits.

---

### Task 1: Move background context writers to v2 outbox work

**Files:**
- Modify: `xnch/jobs/session_ingest.py`
- Modify: `xnch/jobs/run_session_ingest.py`
- Modify: `xnch/jobs/consolidation.py`
- Modify: `xnch/jobs/run_consolidation.py`
- Modify: `xnch/learning/pattern_extractor.py`
- Modify: `xnch/learning/policy_candidates.py`
- Modify: `nexi/character/cold_start_seeder.py`
- Modify: `nexi/eval/store.py`
- Modify: `xnch/main.py`
- Create: `xnch/tests/context/test_background_writers.py`
- Modify: `xnch/tests/test_run_session_ingest_cli.py`

**Interfaces:**
- Consumes: `ContextService`, `PostgresContextRepository`, `MemgraphContextStore`, and outbox event contracts.
- Produces: v2-native session ingestion, consolidation, pattern extraction, identity seeding, and eval persistence.

- [ ] **Step 1: Write failing background-writer tests**

Assert that:

- OpenCode session ingest writes a canonical session/messages and enqueues episode/graph work;
- summary and fact records include subject/workspace/session provenance;
- consolidation reads only unprocessed scoped episodes and projects to Memgraph;
- decay updates v2 episodes and respects expiry;
- pattern extraction writes `context_patterns` in PostgreSQL;
- policy candidates still read approved v2 patterns while unrelated policy-candidate state remains SQLite;
- identity seeding upserts approved knowledge;
- eval persistence writes scoped v2 episodes.

- [ ] **Step 2: Run tests and verify failure**

Run: `pytest xnch/tests/context/test_background_writers.py xnch/tests/test_run_session_ingest_cli.py -v`

Expected: FAIL because background jobs still use legacy stores.

- [ ] **Step 3: Port session ingestion**

Use the existing OpenCode parser and redaction. Replace direct `PgEpisodicStore`/`GraphStore` calls with `ContextService` or v2 repository methods. Assign source `OPENCODE_IMPORT`, preserve the OpenCode session ID through `context_legacy_links`, and enqueue graph projection rather than synchronously writing Kuzu.

- [ ] **Step 4: Port consolidation**

Replace `extract_and_store()` Kuzu integration with a v2 outbox consumer. It reads unprocessed `context_episodes`, invokes the existing graph extractor, writes scoped entities/relations to Memgraph, marks `graph_extracted`, updates decay, and archives only within approved retention rules.

- [ ] **Step 5: Port learning and approved knowledge**

`PatternExtractor` reads v2 decisions and upserts `context_patterns`. `PolicyCandidateGenerator` consumes that repository. `cold_start_seeder` writes `context_knowledge`; `nexi/eval/store.py` calls the context repository rather than importing `PgEpisodicStore`.

- [ ] **Step 6: Run background tests**

Run: `pytest xnch/tests/context/test_background_writers.py xnch/tests/test_run_session_ingest_cli.py -v`

Expected: PASS.

- [ ] **Step 7: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 2: Remove legacy context routes and runtime wiring

**Files:**
- Delete: `xnch/memory/bootstrap.py`
- Delete: `xnch/memory/client.py`
- Delete: `xnch/memory/server.py`
- Delete: `xnch/memory/graph_store.py`
- Delete: `xnch/memory/relationship_store.py`
- Delete: `xnch/memory/graph_broadcaster.py`
- Delete: `xnch/memory/episodic_store.py`
- Delete: `xnch/memory/pattern_store.py`
- Delete: `xnch/memory/experience_store.py`
- Delete: `xnch/memory/pg_episodic_store.py`
- Delete: `xnch/memory/working_memory.py`
- Delete: `xnch/memory/sensory_buffer.py`
- Delete: `xnch/memory/routing_policy.py`
- Delete: `xnch/memory/agentmemory_prefetch.py`
- Delete: `xnch/memory/tier_graph.py`
- Delete: `xnch/routes/memory.py`
- Delete: `xnch/memory/migrations/001_fix_decay_score.sql`
- Delete: `xnch/memory/migrations/002_relationship_memory.sql`
- Delete: `xnch/memory/migrations/003_quarantine.sql`
- Modify: `xnch/main.py`
- Modify: `xnch/memory/__init__.py`
- Modify: `xnch/routes/__init__.py`
- Modify: `xnch/routes/nexi_gateway.py`
- Modify: `xnch/routes/session.py`
- Modify: `xnch/voice/pipeline.py`
- Modify: `xnch/config.py`
- Modify: `xnch/observability/deep_health.py`

**Interfaces:**
- Consumes: active v2 `ContextService` only.
- Produces: one context runtime with no legacy route/store wiring.

- [ ] **Step 1: Write an import-boundary test**

Create `xnch/tests/context/test_legacy_boundaries.py` that walks runtime Python files and fails on imports or references to the removed modules, old Kuzu terminology, `pg_episodic`, `working_memory`, or `am_prefetch_enabled`.

- [ ] **Step 2: Run the boundary test and verify failure**

Run: `pytest xnch/tests/context/test_legacy_boundaries.py -v`

Expected: FAIL while legacy modules remain referenced.

- [ ] **Step 3: Remove old app-state wiring**

Delete `episodic`, `pattern_store`, `experience_store`, `pg_episodic`, `graph_store`, `relationship_store`, `working_memory`, `sensory_buffer`, and `memory` from app state. Deep health probes v2 PostgreSQL, Redis, Memgraph, and outbox health.

- [ ] **Step 4: Remove old settings and routes**

Delete old memory service, Kuzu, agentmemory prefetch, routing-policy, and memory-tier settings. Remove `/memory/read`, `/memory/write`, and `/memory/graph/*`. Keep system, policy, verdict, execution, goals, workflows, approvals, and context v2 routes.

- [ ] **Step 5: Update package exports and tests**

Delete tests dedicated to removed stores and replace them with v2 repository, Memgraph, and lifecycle tests. Preserve unrelated SQLite governance tests.

- [ ] **Step 6: Run boundary and backend tests**

Run:

```bash
pytest xnch/tests/context/test_legacy_boundaries.py -v
pytest -x --no-header
```

Expected: PASS.

- [ ] **Step 7: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 3: Remove Kuzu and agentmemory dependencies/configuration

**Files:**
- Modify: `xnch/pyproject.toml`
- Modify: `nexi/pyproject.toml`
- Modify: `pyproject.toml`
- Modify: `opencode.jsonc`
- Modify: `infra/no-k3s/shared/mcp-servers.example.yaml`
- Delete: `infra/no-k3s/shared/memory-routing.example.yaml`
- Delete: `infra/no-k3s/node-a/systemd/xnch-memory.service`
- Modify: `xnch_mcp/bridge/pool.py`
- Modify: `nexi/character/capabilities.yaml`
- Modify: `nexi/character/persona.yaml`
- Modify: `nexi/character/capability_builder.py`
- Modify: `AGENTS.md`
- Modify: `xnch/README.md`
- Modify: `docs/architecture/data-model.md`
- Modify: `docs/architecture/memory.md`
- Modify: `docs/architecture/overview.md`
- Modify: `docs/architecture/mcp-bridge.md`
- Modify: `docs/guides/memory-routing.md`
- Modify: `docs/guides/chat-and-tools.md`
- Modify: `docs/guides/mcp-cli.md`
- Modify: `docs/reference/mcp-tools.md`
- Modify: `docs/reference/mcp-http-api.md`
- Modify: `docs/reference/mcp-config.md`
- Modify: `docs/reference/config-files.md`
- Modify: `docs/observability/README.md`
- Modify: `docs/observability/prometheus-vs-langfuse.md`
- Delete: `docs/runbooks/memory-routing-deploy.md`
- Delete: `docs/runbooks/memory-service-deploy.md`
- Delete: `scripts/audit-memory-overlap.py`
- Create: `xnch/tests/context/test_agentmemory_removed.py`
- Modify: `tests/test_nexi_mcp_tools.py`
- Modify: `clients/cli/mcp_tests.py`

**Interfaces:**
- Consumes: v2 approved knowledge and general non-memory MCP bridges.
- Produces: no agentmemory tools, prompts, settings, packages, or audit scripts in the runtime.

- [ ] **Step 1: Write failing removal tests**

Assert that no packaged config, generated prompt, MCP registry entry, CLI integration case, or Python dependency contains Kuzu or agentmemory memory routing. Assert unrelated bridge servers remain supported.

- [ ] **Step 2: Run tests and verify failure**

Run: `pytest xnch/tests/context/test_agentmemory_removed.py -v`

Expected: FAIL while legacy configuration remains.

- [ ] **Step 3: Remove packages and configuration**

Remove `kuzu` from root/XNCH dependencies. Remove agentmemory server blocks and routing examples. Keep `neo4j>=5.28,<6`, Memgraph settings, and the general MCP bridge.

- [ ] **Step 4: Remove prompts and tool metadata**

Delete `am_*` capability text, routing instructions, and bridge description special cases. Update identity/preference prompts to use native approved-knowledge tools.

- [ ] **Step 5: Remove obsolete scripts and tests**

Delete the agentmemory overlap audit from active scripts. Remove `am_memory_recall` from CLI MCP integration requirements.

- [ ] **Step 6: Update current architecture and operator documentation**

Rewrite the current memory, MCP, config, observability, CLI, and architecture guides to describe PostgreSQL approved knowledge, Memgraph, native `xnch_*` tools, and v2 APIs. Preserve historical audit/review records as historical evidence rather than rewriting them.

- [ ] **Step 7: Run removal tests and package checks**

Run:

```bash
pytest xnch/tests/context/test_agentmemory_removed.py tests/test_nexi_mcp_tools.py -v
python -c "from pathlib import Path; text='\\n'.join(p.read_text() for p in Path('.').rglob('*.py')); assert 'import kuzu' not in text"
```

Expected: PASS.

- [ ] **Step 8: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 4: Remove the old Nexi context assembler and web Kuzu surfaces

**Files:**
- Delete: `nexi/pipeline/context_assembler.py`
- Delete: `nexi/tests/test_context_assembler.py`
- Modify: `web/src/lib/api/client.ts`
- Modify: `web/src/lib/api/types.ts`
- Modify: `web/src/lib/api/endpoints.ts`
- Modify: `web/src/lib/api/hooks.ts`
- Modify: `web/src/components/graph/graph-explorer.tsx`
- Modify: `web/src/lib/workflows/graph.test.ts`
- Create: `web/src/components/graph/graph-explorer.test.tsx`
- Create: `xnch/tests/context/test_no_direct_store_access.py`

**Interfaces:**
- Consumes: v2 context API and v2 Memgraph-backed search/health.
- Produces: no direct graph SSE, no Kuzu labels, and no Nexi store assembly.

- [ ] **Step 1: Write failing UI and import tests**

Assert that graph explorer copy references Memgraph, reads v2 APIs, and has no Kuzu or legacy SSE assumptions. Assert Nexi and XNCH runtime files do not import the old assembler or stores.

- [ ] **Step 2: Run tests and verify failure**

Run: `pytest xnch/tests/context/test_no_direct_store_access.py -v`

Run: `npm --prefix web test -- --run src/components/graph/graph-explorer.test.tsx src/lib/workflows/graph.test.ts`

Expected: FAIL while old surfaces remain.

- [ ] **Step 3: Remove the old assembler**

Delete `context_assembler.py` and its tests after all callers use v2. Keep prompt-segment builders in `nexi/character/` because the XNCH prompt assembler still uses them.

- [ ] **Step 4: Replace web graph streaming**

Remove `/memory/graph/stream`. Use v2 operator search and health endpoints with React Query polling for graph explorer updates. Do not claim real-time mutation events unless a v2 event source is explicitly added later.

- [ ] **Step 5: Update graph copy and tests**

Replace Kuzu-specific labels with Memgraph and update workflow tool fixtures away from `am_memory_*`.

- [ ] **Step 6: Run web and import tests**

Run:

```bash
pytest xnch/tests/context/test_no_direct_store_access.py -v
npm --prefix web test -- --run src/components/graph/graph-explorer.test.tsx src/lib/workflows/graph.test.ts
npm --prefix web run lint
npm --prefix web run build
```

Expected: all commands PASS.

- [ ] **Step 7: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 5: Add the acceptance load and retrieval-quality harness

**Files:**
- Create: `scripts/context_v2_load.py`
- Create: `scripts/context_v2_evaluate.py`
- Create: `tests/context_v2/__init__.py`
- Create: `tests/context_v2/test_acceptance_thresholds.py`
- Create: `tests/fixtures/context_v2_acceptance.json`

**Interfaces:**
- Consumes: labeled migration query fixtures and disposable PostgreSQL/Redis/Memgraph.
- Produces: machine-readable Recall@5, nDCG@5, p50/p95/p99, deletion latency, and scope-violation evidence.

- [ ] **Step 1: Write failing threshold tests**

Tests must fail when:

- any scope violation is present;
- p95 resolve latency reaches 250 ms;
- p95 deletion reaches 5 seconds;
- Recall@5 or nDCG@5 improves by less than 20% over the recorded v1 baseline;
- the dataset is smaller than 10,000 episodes/100,000 graph records or has fewer than 200 labeled queries.

- [ ] **Step 2: Run tests and verify failure**

Run: `pytest tests/context_v2/test_acceptance_thresholds.py -v`

Expected: FAIL because the harness does not exist.

- [ ] **Step 3: Implement deterministic dataset generation**

Generate 10,000 scoped episodes, 100,000 scoped graph nodes/relationships, 20 concurrent resolvers, and at least 200 labeled queries. Seed identical decoy text in other scopes to make isolation violations observable.

- [ ] **Step 4: Implement retrieval metrics**

Calculate Recall@5 and nDCG@5 against expected record IDs/source types. Save baseline and v2 metrics in the machine-readable report without storing query text or content.

- [ ] **Step 5: Implement latency and deletion measurement**

Measure context resolution only, excluding LLM time. Measure deletion from accepted tombstone through all dependency acknowledgements. Emit p50/p95/p99 and failure counts.

- [ ] **Step 6: Add repeatable commands**

Run the harnesses directly:

```bash
python scripts/context_v2_load.py --output "$HOME/.xnch/context-v2-load.json"
python scripts/context_v2_evaluate.py \
  --baseline "$HOME/.xnch/context-v2-migration-manifest.json" \
  --output "$HOME/.xnch/context-v2-quality.json"
```

- [ ] **Step 7: Run acceptance thresholds**

Run:

```bash
pytest tests/context_v2/test_acceptance_thresholds.py -v
```

Expected: PASS with all approved thresholds.

- [ ] **Step 8: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 6: Complete dashboards, alerts, and operational runbooks

**Files:**
- Modify: `infra/no-k3s/node-a/prometheus/prometheus.yml`
- Modify: `infra/no-k3s/node-a/alertmanager/alertmanager.yml`
- Create: `infra/no-k3s/node-a/prometheus/context-v2.rules.yml`
- Create: `docs/runbooks/context-v2-operations.md`
- Modify: `docs/runbooks/context-v2-cutover.md`
- Create: `tests/context_v2/test_observability_config.py`

**Interfaces:**
- Consumes: context metrics from Plans 1–2 and migration metrics from Plan 4.
- Produces: alerts and runbooks for outbox lag, deletion failure, graph fallback, HNSW failure, scope violation, migration failure, and SLO breach.

- [ ] **Step 1: Write failing observability-config tests**

Assert every required metric has a scrape/rule reference and every blocking alert has a runbook section.

- [ ] **Step 2: Run tests and verify failure**

Run: `pytest tests/context_v2/test_observability_config.py -v`

Expected: FAIL because rules/runbooks are incomplete.

- [ ] **Step 3: Add Prometheus rules**

Create alerts for:

- p95 resolve latency over 250 ms;
- p95 deletion latency over 5 seconds;
- any scope-check violation;
- oldest pending outbox event over threshold;
- repeated Memgraph fallback;
- HNSW/lexical query errors;
- migration validation failure;
- deletion tombstone older than five seconds without completion.

- [ ] **Step 4: Write operations runbook**

Document graph degradation, outbox backlog, deletion backlog, migration correction, cache rebuild, RLS violation diagnosis, HNSW rebuild, Memgraph restore, and emergency forward-fix. Do not include content or secret examples.

- [ ] **Step 5: Run configuration tests**

Run: `pytest tests/context_v2/test_observability_config.py -v`

Expected: PASS.

- [ ] **Step 6: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 7: Run final security, quality, and repository verification

**Files:**
- Create: `tests/context_v2/test_final_acceptance.py`
- Modify: `docs/superpowers/specs/2026-09-23-context-architecture-v2-design.md` only to record final evidence locations after verification.

**Interfaces:**
- Consumes: all implementation and operational plans.
- Produces: final pass/fail evidence for every approved acceptance criterion.

- [ ] **Step 1: Add final acceptance assertions**

Assert:

- every runtime context path uses `ContextService`;
- no v1 context route/tool is mounted;
- Kuzu, agentmemory, old context assembler, and legacy context stores are absent;
- approved knowledge persists after raw-message expiry simulation;
- every scope attack returns no foreign content;
- deletion propagates within SLO;
- v2 retrieval meets quality and latency thresholds;
- migration manifest has zero blocking validation failures;
- rollback deadline and archive status are recorded as configuration values.

- [ ] **Step 2: Run final acceptance tests**

Run: `pytest tests/context_v2/test_final_acceptance.py -v`

Expected: PASS.

- [ ] **Step 3: Run full backend suite**

Run: `pytest -x --no-header`

Expected: PASS.

- [ ] **Step 4: Run web verification**

Run:

```bash
npm --prefix web run lint
npm --prefix web run build
npm --prefix web test -- --run
```

Expected: all commands PASS.

- [ ] **Step 5: Run infrastructure-backed SLO suite**

Run:

```bash
pytest tests/context_v2 -v
```

Expected: PASS with all approved load, quality, deletion, and isolation thresholds.

- [ ] **Step 6: Verify no legacy context references remain**

Run:

```bash
python -c "from pathlib import Path; roots=[Path('xnch'),Path('nexi'),Path('xnch_mcp'),Path('web/src'),Path('clients')]; excluded={'tests','test','migration'}; needles=('Kuzu','agentmemory','pg_episodic','working_memory','context_assembler','am_memory_'); files=[p for r in roots for p in r.rglob('*') if p.is_file() and p.suffix in {'.py','.ts','.tsx','.yaml','.yml','.json','.jsonc'} and not excluded.intersection(p.parts)]; hits=[(str(p),n) for p in files for n in needles if n in p.read_text(errors='ignore')]; assert not hits, hits"
```

Expected: exit code 0. Migration readers and removal tests are verified separately and excluded from the runtime scan.

- [ ] **Step 7: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

## Decommission Completion

The target architecture is complete only when the final acceptance test, full pytest, web lint/build/tests, infrastructure-backed SLO suite, and legacy-reference scan all pass. Source backups and migration archives remain governed by the separately approved retention policy.
