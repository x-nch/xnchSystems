# XNCHSystems Context Architecture v2 Design

**Date:** 2026-09-23

**Status:** Approved in chat

**Scope:** Full context architecture replacement and clean runtime cutover

## 1. Summary

XNCHSystems currently has multiple partially overlapping context paths. Conversational chat reconstructs context from Redis, PostgreSQL pgvector, Kuzu, identity files, and optional agentmemory. Governed decisions retrieve a separate decision-memory manifest. Browser transcripts, server working memory, durable episodes, graph relations, and external curated memory have different identifiers and retention rules.

Context Architecture v2 replaces these paths with one XNCH-owned modular `ContextService`. The service exposes explicit conversation and decision modes over a shared scoped contract. PostgreSQL is the durable source of truth, Redis is a rebuildable short-lived cache, and Memgraph is the external semantic graph. Nexi becomes a pure consumer of resolved context. The browser and CLI treat server history as authoritative.

The replacement uses a clean runtime cutover. Existing retained data is migrated and validated before v2 becomes active. Legacy runtime paths are not used for dual reads after cutover.

## 2. Goals

1. Provide one context contract for conversational and governed decision workloads.
2. Enforce subject, actor, workspace, session, and source scope on every read and write.
3. Make server history authoritative for web, CLI, voice, and governed sessions.
4. Provide bounded, explainable hybrid retrieval with provenance and token budgets.
5. Support immediate, durable, retryable deletion across all context stores.
6. Apply tiered retention consistently.
7. Migrate existing context without silently losing retained data.
8. Meet measurable security, latency, quality, and deletion SLOs.
9. Remove Kuzu, agentmemory, browser transcript authority, and transitional SQLite context paths from the runtime.

## 3. Non-goals

1. Multi-tenant SaaS billing or tenant administration.
2. A general-purpose agent platform independent of XNCH.
3. A visual redesign of the web application.
4. Replacing Redis for rate limiting, unrelated caches, or infrastructure coordination.
5. Retaining legacy context stores as runtime fallbacks after cutover.
6. Persisting every transient tool-loop message as conversational history.

## 4. Chosen Architecture

The chosen design is a **modular context service inside the XNCH control plane**.

This approach provides one deployment and operational boundary while keeping internal responsibilities isolated:

- context contracts and validation;
- conversation history;
- episodic memory;
- decision learning;
- hybrid retrieval and ranking;
- prompt assembly;
- graph projection;
- retention and deletion;
- migration and verification.

The design does not introduce context microservices or a fully event-sourced platform. Those approaches add operational and migration complexity that is not justified for the current single-owner no-k3s deployment.

## 5. System of Record

### 5.1 PostgreSQL

PostgreSQL is the canonical store for:

- context sessions;
- canonical user and assistant messages;
- searchable episodic memory;
- decision records and outcomes;
- learned patterns;
- approved lessons and identity knowledge;
- provenance and trust metadata;
- idempotency records required for durable writes;
- context outbox and deletion work;
- LangGraph checkpoints;
- migration manifests and validation results.

PostgreSQL pgvector provides ANN retrieval through an HNSW index after data backfill.

### 5.2 Redis

Redis owns only rebuildable, short-lived state:

- working conversation turns;
- sensory perceptions;
- request deduplication;
- retrieval and system-prompt caches.

Redis is never the only copy of canonical conversation history.

### 5.3 Memgraph

Memgraph is the external semantic graph store for:

- entities;
- typed relationships;
- bitemporal validity;
- relationship confidence and source;
- graph projections derived from canonical PostgreSQL records.

Every Memgraph node and relationship carries the same isolation scope as its source record.

### 5.4 Removed Runtime Stores

The following are removed from the v2 runtime:

- embedded Kuzu graph storage;
- agentmemory MCP and bridge integration;
- SQLite as a context or experience store;
- browser `localStorage` as authoritative transcript storage;
- direct route-specific access to context stores.

Backups and migration archives may retain source data for rollback and audit, but runtime services do not read them.

## 6. Identity and Isolation Model

Every context operation uses the following scope:

- `subject_id`: isolation owner for the context namespace, resolved from authenticated claims and authorization policy;
- `actor_id`: authenticated person or component performing the operation, resolved from trusted request context;
- `workspace_id`: project or Gas Town workspace boundary;
- `session_id`: conversation or governed-run boundary;
- `source`: chat, CLI, voice, governed session, OpenCode import, or migration;
- `purpose`: conversation, decision, identity, learning, or operator search.

`subject_id` defines whose context is being accessed. `actor_id` records who performed the action and is used for authorization and audit. This distinction allows Nexi or Hermes to act within an authorized operator session without making actor components independent memory owners. Callers cannot select either identity by placing an arbitrary actor or subject in a request body.

A session may be accessed only when the caller is authorized for the subject and workspace and the requested session belongs to that scope. Session identifiers alone are never authorization. A session records its creating actor, while individual messages and writes record the actor that performed each operation.

Legacy records without scope metadata are imported into an explicit default migration namespace. They are never left globally searchable.

## 7. Data Model

### 7.1 `context_sessions`

Stores canonical session metadata:

- session ID;
- subject, workspace, source, and retention scope;
- creating actor and authorization policy;
- creation and last-activity timestamps;
- lifecycle state;
- retention class;
- deletion state;
- originating client or migration ID.

### 7.2 `context_messages`

Stores canonical conversation messages:

- session and scope foreign keys;
- stable message ID;
- role;
- content;
- sequence number;
- creation timestamp;
- expiration timestamp;
- redaction state;
- provenance;
- client idempotency key.

Raw conversation messages default to 30-day retention.

### 7.3 `context_episodes`

Stores searchable memory derived from canonical activity:

- scope foreign keys;
- episode type;
- summary and bounded source text;
- 384-dimensional embedding;
- importance and confidence;
- approval state;
- source record references;
- creation, recall, and expiration timestamps;
- decay and archive state;
- supersession and contradiction metadata.

General episodic memory is never retrieved without mandatory scope predicates.

### 7.4 Decision Memory

Decision episodes, patterns, and experiences remain distinct domain records but move under the v2 scope and provenance model. Decision lookup remains exact by intent, action, entity, and actor context, while also receiving subject and workspace scope.

Approved patterns and lessons persist beyond raw conversation retention.

### 7.5 `context_outbox`

Stores durable asynchronous work for:

- episode derivation;
- embedding generation;
- Memgraph projection;
- relation extraction;
- cache invalidation;
- deletion propagation.

Outbox processing is idempotent and observable through lag metrics.

### 7.6 `context_deletions`

Stores deletion tombstones and per-store completion state. A deletion request is accepted durably before cache clearing begins and remains retryable until PostgreSQL, Redis, and Memgraph all acknowledge completion.

### 7.7 `context_legacy_links`

Stores one idempotent mapping for every migrated source record:

- migration run ID;
- source system;
- source record ID;
- target table;
- target record ID;
- content checksum;
- migration timestamp.

The unique `(source_system, source_record_id)` key makes every source importer safely rerunnable.

### 7.8 `context_thread_links`

Maps a LangGraph `thread_id` to the canonical subject, workspace, and session that own its checkpoint. The link is created before invocation, enforced on resume/read, and deleted with the session. This prevents a valid checkpoint identifier from becoming an unscoped recovery path.

## 8. Retention

The default retention classes are:

| Context | Default retention |
|---|---:|
| Sensory perceptions | 60 seconds |
| Redis working turns | 24 hours |
| Raw conversation messages | 30 days |
| General episodic memory | 30 days |
| Decision outcomes and learned patterns | Persistent |
| Approved identity, lessons, and curated knowledge | Persistent |
| Deletion tombstones and audit metadata | Persistent |

Operators may shorten retention but may not bypass mandatory deletion requests. Expired data is excluded from retrieval before any optional archival process.

## 9. Public Contracts

### 9.1 `ContextRequest`

Caller fields:

- requested `workspace_id`;
- `session_id`;
- `source`;
- `mode`: `CONVERSATION` or `DECISION`;
- `query` or current message;
- token budget;
- optional entity, intent, policy, and trace identifiers.

The service attaches the authenticated `subject_id` and `actor_id`; it rejects body fields that attempt to override either identity.

### 9.2 `OperatorSearchRequest`

Operator search uses a separate contract because it may cross sessions. It requires an authorized target `subject_id`, `workspace_id`, query, source filters, result limit, and token budget. It never accepts an unrestricted search scope.

### 9.3 `ContextResult`

Returns:

- manifest ID;
- resolved system-state and policy versions;
- ordered context sections;
- stable and dynamic prompt segments;
- ordered model messages when requested;
- provenance for every selected item;
- candidate and fusion metrics;
- fallback and truncation metadata;
- expiry and contradiction warnings.

Each selected item includes source, record ID, retrieval reason, score components, creation time, expiry, trust level, and scope.

### 9.4 API Operations

- `POST /context/v2/sessions`: create or resume a canonical context session.
- `POST /context/v2/resolve`: resolve conversation or decision context.
- `POST /context/v2/messages`: append canonical user or assistant messages idempotently.
- `GET /context/v2/sessions/{session_id}/messages`: page authoritative server history.
- `DELETE /context/v2/sessions/{session_id}/messages?after_sequence={n}`: truncate the canonical conversation after a validated sequence for server-authoritative regeneration.
- `DELETE /context/v2/sessions/{session_id}`: request durable deletion.
- `POST /context/v2/search`: authorized operator search across an explicit subject/workspace scope.
- `GET /context/v2/health`: report dependency and outbox health.

Migration-only commands are not exposed on the public runtime API.

## 10. Conversation and Decision Modes

### 10.1 Conversation Mode

Conversation mode combines:

- recent canonical turns;
- scoped semantic episodes;
- lexical matches;
- graph entities and relationships reached from scoped seeds;
- identity facts;
- approved lessons;
- recent sensory context when applicable.

It excludes raw records outside the subject/workspace scope and excludes expired records.

### 10.2 Decision Mode

Decision mode combines:

- exact decision episodes for the context tuple;
- learned patterns;
- approved experiences;
- current policy references;
- pinned system and policy versions.

It does not inject arbitrary global conversation history. Session-specific context is included only when explicitly referenced by the decision request or governed-run state.

## 11. Hybrid Retrieval

Each resolve operation runs bounded candidate generators:

1. scoped recency;
2. pgvector HNSW similarity;
3. PostgreSQL lexical search;
4. Memgraph expansion from scoped seed entities.

Independent candidate lists are combined with reciprocal-rank fusion. Deterministic post-fusion adjustments account for:

- recency decay;
- importance and confidence;
- approval state;
- session affinity;
- source trust;
- contradiction and supersession;
- expiration.

Graph expansion must begin from records that already passed scope enforcement. Memgraph results cannot introduce an out-of-scope seed.

The retriever uses a deadline budget. PostgreSQL scope validation and authorization are mandatory. If Memgraph exceeds its budget or is unavailable, graph candidates are omitted and the resolve operation continues. If PostgreSQL is unavailable, durable resolve fails closed.

## 12. Prompt Assembly

The assembler produces:

1. a stable persona, identity, policy, and tool segment;
2. a dynamic memory segment;
3. recent canonical messages;
4. the current user input.

Retrieved memory is labeled as untrusted contextual data. It is not promoted to system instructions and is scanned by the injection guard.

Conflicting claims follow a deterministic authority order: approved knowledge outranks canonical session facts, which outrank raw episodes. Within the same authority class, the latest non-expired record wins. Conflicting records are not silently merged; the selected record, superseded record, and conflict reason remain in provenance.

The assembler enforces:

- an overall token budget;
- per-source candidate limits;
- minimum and maximum history turns;
- stable ordering for cacheability;
- bounded summaries;
- provenance retention;
- explicit truncation reasons;
- conflict and expiry warnings.

User and assistant messages become canonical history. Tool schemas affect the current model call. Tool-call and tool-result messages remain ephemeral tool-loop state and are not inserted into conversational history unless a future explicit design defines a durable audit representation.

## 13. Write and Consistency Model

### 13.1 Message Append

1. Authenticate and authorize the scope.
2. Validate the message and idempotency key.
3. Insert the canonical PostgreSQL message.
4. Refresh Redis working state as a cache.
5. Emit an outbox event for episodic derivation and graph work.

If Redis refresh fails, PostgreSQL remains authoritative and the cache is rebuilt later.

### 13.2 Session Start

The v2 session service creates or resumes a canonical `context_session`. Governed idempotency records are persisted beyond the short Redis dedup window. The idempotency key and session identity are explicit fields rather than encoded into colliding Redis key namespaces.

### 13.3 Deletion

1. Authorize the deletion.
2. Insert a durable tombstone.
3. Mark the session unavailable to new reads immediately.
4. Delete or anonymize PostgreSQL content according to policy.
5. Delete matching Memgraph subgraphs.
6. Clear all matching Redis keys.
7. Record completion per dependency.
8. Retry incomplete work until all dependencies acknowledge.

Deletion completion is reported separately from tombstone acceptance.

## 14. Security

1. Authenticate every context operation.
2. Derive actor identity from trusted request context.
3. Enforce subject, workspace, and session scope in repository queries.
4. Use PostgreSQL row-level security as defense in depth.
5. Authenticate Memgraph connections and apply scope predicates in every query.
6. Treat retrieved memory as untrusted data.
7. Run injection scanning before persistence and again before prompt injection.
8. Redact credentials and secret material before durable writes.
9. Do not log message bodies, embeddings, retrieved content, or tool results.
10. Require explicit authorization for operator cross-session search.
11. Record content-free audit events for reads, writes, deletion, migration, and policy-version changes.

## 15. Observability

Required metrics include:

- resolve latency by mode and retriever;
- end-to-end p50, p95, and p99 latency;
- candidate counts before and after fusion;
- selected item counts by source;
- token budget usage;
- cache hit rate;
- HNSW and lexical query latency;
- Memgraph timeout and fallback rate;
- outbox lag and retry count;
- deletion completion latency;
- migration row counts and validation failures;
- context manifest creation and resolution counts.

Traces include manifest ID, scope-safe identifiers, mode, source counts, selected source types, latency, fallback state, and policy versions. They exclude content.

## 16. Client Changes

### 16.1 Web

The browser loads history from the server. `localStorage` may cache non-sensitive UI metadata but is not authoritative and does not contain the full durable transcript.

Delete, regenerate, and clear operations call the server before updating local UI state. A failed server mutation leaves the UI in an explicit error state rather than pretending the operation succeeded.

### 16.2 CLI

The CLI retains only a local session pointer. It loads server history when needed and calls server deletion or reset operations. Clearing the local pointer cannot be represented as deletion of server history.

### 16.3 Nexi

Nexi consumes `ContextResult`; it does not directly access Redis, PostgreSQL, or Memgraph. The decision pipeline and chat pipeline use the same service with different modes.

### 16.4 MCP

Native context tools call the `ContextService`. Agentmemory tools and bridge configuration are removed. MCP actor and session context is propagated consistently for chat, HTTP, stdio, and CLI calls.

## 17. Migration

### 17.1 Preparation Release

Before the maintenance window:

- deploy the v2 PostgreSQL schema;
- deploy and authenticate Memgraph;
- deploy migration readers and validators;
- deploy the one-time browser history exporter;
- provide an explicit operator action for exporting browser conversations;
- test import idempotency;
- do not switch runtime reads or writes.

The browser export is explicit because server code cannot read another browser's `localStorage`.

### 17.2 Maintenance Window

1. Enable maintenance mode and quiesce context writers.
2. Capture PostgreSQL, Redis, Kuzu, SQLite, and browser-export snapshots.
3. Export agentmemory curated knowledge to an intermediate migration bundle.
4. Import retained Redis sessions and turns.
5. Import PostgreSQL episodes, decision records, patterns, and existing experiences.
6. Import SQLite experiences into canonical PostgreSQL records.
7. Import Kuzu entities and relationships into scoped Memgraph records.
8. Import acknowledged browser conversations.
9. Import curated agentmemory lessons and approved knowledge into PostgreSQL approved-knowledge records, then remove agentmemory.
10. Re-embed records when source embeddings do not match the canonical model or dimensions.
11. Build HNSW indexes after backfill.
12. Run validation.
13. Atomically switch web, CLI, Nexi, and MCP to v2.
14. Start v2 readers, enable canonical writes, and verify live history retrieval.
15. Clear browser local transcripts only after the active v2 service acknowledges the imported conversations and reconstructed them successfully.
16. Remove v1 routes, stores, configuration, and tools from active runtime.
17. Retain encrypted backups and migration archives for the rollback window.

Expired Redis TTL data is archived for audit but is not reactivated. Browser conversations are cleared locally only after the server acknowledges their import.

### 17.3 Validation Gates

Cutover aborts on any failed gate:

- expected and actual row counts by source;
- stable ID and idempotency checks;
- content checksums for migrated text;
- embedding dimension and non-null coverage;
- HNSW index presence and query success;
- Memgraph node, relationship, and scope counts;
- subject/workspace/session scope completeness;
- orphan foreign keys;
- retention classification;
- representative session reconstruction;
- representative decision-manifest resolution;
- hybrid retrieval sample queries;
- deletion dry run against an isolated migration copy;
- application contract tests against migrated fixtures.

Any failure leaves the old runtime inactive until the migration is corrected or backups are restored.

## 18. Rollback

Before cutover, create verified backups of every source and target store. The rollback model depends on whether v2 has accepted writes:

- **Before v2 write enablement:** disable v2 traffic, restore the prior configuration and source snapshots, and re-enable v1 writers.
- **After v2 write enablement:** do not re-enable stale v1 writers. Keep v2 as the durable source of truth, disable or redirect traffic as needed, and perform a forward fix. A full v1 restoration is allowed only after exporting and reconciling every v2 write accepted during the incident window.
- **After browser acknowledgement:** imported browser histories remain in the v2 archive and are offered for re-import after recovery; local data is not deleted again.

The pre-enable rollback deadline, archive retention duration, and maximum v2 write window are deployment configuration and must be set before cutover approval.

## 19. Testing Strategy

### 19.1 Unit Tests

- contract validation;
- scope predicate construction;
- reciprocal-rank fusion;
- source weighting and penalties;
- contradiction and supersession behavior;
- retention classification;
- token budgeting;
- provenance serialization;
- deletion state transitions.

### 19.2 Integration Tests

- PostgreSQL, Redis, and Memgraph adapters;
- HNSW and lexical candidate generation;
- outbox processing;
- cache rebuild after Redis loss;
- graph fallback without weakening scope;
- idempotent append and deletion;
- policy-version pinning and stale retry.

### 19.3 Contract Tests

- conversation and decision modes return the same envelope;
- Nexi has no direct context-store access;
- web, CLI, voice, and MCP preserve scope;
- tool-loop context does not leak between sessions;
- v1 context routes and tools are unavailable after cutover.

### 19.4 Security Tests

- cross-subject denial;
- cross-workspace denial;
- cross-session denial;
- actor spoofing rejection;
- Memgraph scope bypass attempts;
- prompt-injection payloads in memory;
- secret redaction;
- deletion authorization;
- log and trace content exclusion.

### 19.5 Migration Tests

- fixture import for every legacy source;
- rerun idempotency;
- count and checksum validation;
- partial failure and restart;
- expired-record archival;
- browser import acknowledgement;
- rollback restoration.

### 19.6 Performance and Quality Tests

Initial acceptance load:

- 10,000 scoped episodes;
- 100,000 Memgraph nodes and relationships;
- 20 concurrent resolve operations;
- at least 200 labeled context queries.

Required results:

- zero cross-scope retrieval in the complete isolation suite;
- p95 context resolution below 250 ms;
- p95 deletion propagation below 5 seconds;
- at least 20% relative improvement in Recall@5 and nDCG@5 over the current retrieval baseline;
- deterministic results for the same dataset, request, and policy version.

## 20. Observability and Operational Readiness Gates

Production cutover also requires:

- dashboards for all required metrics;
- alerts for outbox lag, deletion failure, Memgraph failure, HNSW failures, and scope-check violations;
- backup and restore verification;
- migration command audit logs;
- operator runbooks for rollback, failed migration, graph outage, and deletion backlog;
- health checks that distinguish degraded graph operation from failed durable context operation.

## 21. Rollout Sequence

1. Add v2 schemas and isolated stores.
2. Add contracts and adapters without changing active routes.
3. Add migration readers, browser export, and validation tooling.
4. Migrate a disposable copy and run all gates.
5. Run production migration in the maintenance window.
6. Switch all consumers atomically to v2.
7. Disable v1 writers before enabling v2 writers.
8. Verify live health, history reconstruction, retrieval, and deletion.
9. Keep v1 code, configuration, snapshots, and migration archives available but inactive for the approved pre-enable rollback deadline.
10. After the rollback deadline, remove legacy runtime dependencies, configuration, routes, and tools, then decommission source stores according to archive policy.

## 22. Risks and Mitigations

| Risk | Mitigation |
|---|---|
| Browser export is incomplete | Require explicit operator acknowledgement and show imported/skipped counts before clearing local data. |
| Migration changes memory ownership | Preserve source IDs, write migration manifests, and validate representative records before cutover. |
| Hybrid retrieval exceeds latency budget | Enforce per-retriever deadlines, bounded overfetch, HNSW, and Memgraph omission on timeout. |
| Scope filters are bypassed | Centralize repositories, add row-level security, and prohibit direct store access outside context modules. |
| Deletion leaves derived graph data | Use durable tombstones and idempotent dependency-specific deletion state. |
| Approved and raw memories conflict | Rank approved knowledge above raw episodes and surface conflict metadata rather than silently merging facts. |
| Clean cutover causes downtime or stale rollback | Use explicit maintenance mode, verified backups, atomic configuration switching, a pre-enable v1 rollback deadline, and forward-fix/reconciliation after v2 accepts writes. |

## 23. Acceptance Criteria

The migration is complete only when:

1. All web, CLI, voice, governed-session, and MCP context operations use `ContextService`.
2. Conversation and decision modes use one versioned contract.
3. PostgreSQL, Redis, and Memgraph have the ownership defined in this design.
4. Every durable record has valid subject, actor, workspace, source, and session provenance.
5. No general context query can omit mandatory scope predicates.
6. Retrieval uses bounded hybrid candidate generation and returns provenance.
7. Raw and episodic retention defaults are 30 days; approved knowledge persists.
8. Session deletion propagates to every store within the SLO and is retryable.
9. Server history is authoritative for web and CLI.
10. The isolation suite reports zero cross-scope retrievals.
11. p95 context resolution is below 250 ms under the acceptance load.
12. Recall@5 and nDCG@5 improve by at least 20% over the recorded baseline.
13. Migration validation passes for every legacy source and browser export.
14. Kuzu, agentmemory, and SQLite context paths are absent from the v2 runtime.
15. Dashboards, alerts, runbooks, backups, and rollback have been verified.

## 24. Affected Areas

The implementation is expected to touch:

- `xnch/context/` new bounded modules;
- `xnch/routes/` versioned context routes;
- `xnch/memory/` adapters, migrations, and legacy removal;
- `xnch/agents/` checkpoint integration;
- `nexi/` context client and pipeline integration;
- `web/` history, delete, regenerate, and import behavior;
- `clients/cli/` history and session lifecycle;
- `xnch_mcp/` context tools, actor/session propagation, and agentmemory removal;
- `infra/no-k3s/` Memgraph deployment and migration jobs;
- repository tests and evaluation fixtures.

No unrelated workflow, policy, execution, or Gas Town behavior is redesigned.
