# Context Architecture v2 Integrations Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Expose the versioned context API and move XNCH chat/voice/governed sessions, Nexi decisions, LangGraph, web, CLI, and MCP onto the unified service while keeping v2 inactive until migration approval.

**Architecture:** A bootstrapper constructs one `ContextService` on app state. Routes resolve authenticated principals and translate v2 domain models to wire contracts. Consumers call the service through HTTP or injected interfaces and never access context stores directly.

**Tech Stack:** FastAPI, Pydantic v2, httpx, Next.js 16, React 19, Zustand, TanStack Query, Vitest, pytest, MCP Python SDK.

**Spec:** `docs/superpowers/specs/2026-09-23-context-architecture-v2-design.md`

## Global Constraints

- Complete Plans 1 and 2 before starting this plan.
- Keep `XNCH_CONTEXT_V2_ENABLED=false` until Plan 4 cutover approval.
- Public body models must not accept `subject_id`, `actor_id`, or `actor_role` as authoritative values.
- Bearer callers derive the current single-owner subject from authenticated actor identity.
- Service-key callers bind to the subject stored on the canonical session.
- The web proxy must gate every `/context/*` request with `X-Gateway-Token`.
- Web and CLI display state is a cache; PostgreSQL history is authoritative.
- Nexi has no direct Redis, PostgreSQL, or Memgraph dependency.
- Tool-loop messages remain ephemeral; only user/assistant messages are canonical history.
- Commit only when the user explicitly authorizes commits.

---

### Task 1: Add authenticated v2 routes and service bootstrap

**Files:**
- Create: `xnch/context/auth.py`
- Create: `xnch/context/bootstrap.py`
- Create: `xnch/context/routes.py`
- Modify: `scraper/pipeline/store.py`
- Modify: `xnch/context/models.py`
- Modify: `xnch/config.py`
- Modify: `xnch/routes/__init__.py`
- Modify: `xnch/main.py`
- Create: `xnch/tests/context/test_routes.py`
- Create: `xnch/tests/context/test_auth.py`
- Modify: `tests/test_scraper.py`

**Interfaces:**
- Produces: `POST /context/v2/sessions`, `POST /context/v2/resolve`, `POST /context/v2/messages`, `GET /context/v2/sessions/{session_id}/messages`, `DELETE /context/v2/sessions/{session_id}/messages`, `DELETE /context/v2/sessions/{session_id}`, `POST /context/v2/search`, and `GET /context/v2/health`.
- Produces: `build_context_service(settings, app_state)` and `resolve_authenticated_actor(request)`.

- [ ] **Step 1: Write failing authentication tests**

Cover:

- bearer token resolves actor ID and role;
- body actor fields are rejected or ignored as non-authoritative;
- service key resolves to configured `nexi` service actor;
- operator callers can request only `CONVERSATION`; `DECISION` requires the Nexi service principal;
- source is accepted only from an allowlisted authenticated channel and cannot elevate authority;
- a service-key resolve binds subject from the stored session;
- missing/invalid gateway token fails closed when `allow_open_gateway=False`;
- v2 routes return 404 while `context_v2_enabled=False`.

- [ ] **Step 2: Write failing route contract tests**

```python
@pytest.mark.asyncio
async def test_create_session_route_returns_manifest(client, context_service) -> None:
    response = await client.post(
        "/context/v2/sessions",
        json={"session_id": "session-1", "workspace_id": "default", "source": "CHAT"},
    )
    assert response.status_code == 200
    assert response.json()["session_id"] == "session-1"
```

Add tests for append idempotency, history paging, truncation validation, delete acceptance, operator search requiring a target subject, and health degradation.

- [ ] **Step 3: Run tests and verify failure**

Run: `pytest xnch/tests/context/test_auth.py xnch/tests/context/test_routes.py -v`

Expected: FAIL because auth, bootstrap, and routes are missing.

- [ ] **Step 4: Add authentication models**

```python
class AuthenticatedActor(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    actor_id: str
    actor_role: str
    subject_id: str | None
    auth_kind: str
```

`resolve_authenticated_actor()` uses the existing `TokenVerifier` and `GovernanceStore` for bearer callers. For `X-Service-Key`, it uses settings `context_service_actor_id="nexi"` and `context_service_actor_role="AGENT"`; subject remains unresolved until the service loads the session. Route-level policy allows `DECISION` only for the Nexi service principal and binds source to the authenticated channel (`CHAT`, `CLI`, `VOICE`, or `GOVERNED_SESSION`).

- [ ] **Step 5: Add public route body models**

```python
class CreateSessionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1)
    workspace_id: str = Field(min_length=1)
    source: ContextSource


class ResolveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspace_id: str
    session_id: str
    source: ContextSource
    mode: ContextMode
    query: str
    token_budget: int = Field(default=4096, ge=256, le=32768)
    intent_class: str | None = None
    target_entity_id: str | None = None
    target_entity_class: str | None = None
    trace_id: str | None = None
    include_messages: bool = True
    voice_mode: bool = False


class AppendMessageBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspace_id: str
    session_id: str
    source: ContextSource
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(min_length=1)
    provenance: dict[str, str] = Field(default_factory=dict)
```

Read `Idempotency-Key` from the header; never accept it only in the body.

- [ ] **Step 6: Implement service bootstrap**

`build_context_service()` creates `PostgresContextRepository`, `RedisContextCache`, `MemgraphContextStore`, `HybridContextResolver`, `DefaultPromptAssembler`, `DeletionCoordinator`, and `OutboxProcessor`. It applies schema with performance indexes according to settings and returns a small `ContextBackends` owner with `service`, `repository`, `cache`, `graph`, and `outbox`.

Refactor `ScraperDocumentStore` to own a dedicated asyncpg pool created from `XNCH_POSTGRES_URL`; do not borrow the context repository's private pool. `main.py` starts and closes that store independently so removing the legacy memory bootstrap cannot break scraper health.

- [ ] **Step 7: Mount routes behind the cutover flag**

Add:

```python
context_v2_enabled: bool = False
context_resolve_deadline_ms: int = 250
context_service_actor_id: str = "nexi"
context_service_actor_role: str = "AGENT"
memgraph_uri: str = "bolt://127.0.0.1:7687"
memgraph_user: str = ""
memgraph_password: str = ""
memgraph_database: str = "memgraph"
```

In `main.py`, build/start v2 only when enabled. Include `context_router` when enabled; shutdown closes graph, cache, repository, and outbox.

- [ ] **Step 8: Run route, auth, and scraper tests**

Run: `pytest xnch/tests/context/test_auth.py xnch/tests/context/test_routes.py tests/test_scraper.py -v`

Expected: PASS.

- [ ] **Step 9: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 2: Move XNCH chat, voice, and governed sessions to v2

**Files:**
- Modify: `xnch/routes/session.py`
- Modify: `xnch/routes/nexi_gateway.py`
- Modify: `xnch/routes/voice.py`
- Modify: `xnch/voice/pipeline.py`
- Modify: `xnch/routes/chat.py`
- Modify: `tests/test_nexi_gateway.py`
- Modify: `tests/test_nexi_chat_e2e.py`
- Modify: `tests/test_voice_api.py`
- Modify: `xnch/tests/test_memory_experience_routes.py`

**Interfaces:**
- Consumes: `request.app.state.context_service` and v2 models.
- Produces: chat/voice/governed session behavior using one service; removes direct writes to legacy working memory and episodic stores.

- [ ] **Step 1: Update tests to require v2 calls**

Replace assertions on `working_memory.append_turn` and `pg_episodic.store_episode` with `context_service.start_session()`, `context_service.resolve()`, and `context_service.append_message()` assertions.

Add a test proving the current user message is not present in the context resolved for its own model call but is present in the next turn.

- [ ] **Step 2: Run gateway and voice tests to verify failure**

Run: `pytest tests/test_nexi_gateway.py tests/test_nexi_chat_e2e.py tests/test_voice_api.py -v`

Expected: FAIL because consumers still call legacy stores.

- [ ] **Step 3: Update governed session initialization**

In `/session/init`:

1. authenticate actor;
2. create canonical session with source `GOVERNED_SESSION`;
3. build the existing Nexi request;
4. forward to Nexi;
5. append canonical user and assistant messages through v2;
6. return the Nexi result.

Keep the durable idempotency record in `context_sessions`; Redis dedup is no longer the only deduplication mechanism.

- [ ] **Step 4: Update non-streaming and streaming chat**

Both paths must follow this order:

```python
await context_service.start_session(...)
resolved = await context_service.resolve(...)
await context_service.append_message(user_message)
response_text = await chat_with_tools(..., messages=resolved.to_messages(), ...)
await context_service.append_message(assistant_message)
```

Episode derivation is emitted by the v2 outbox, not written synchronously by the route. Preserve injection scanning, model routing, SSE shape, and tool-loop behavior.

- [ ] **Step 5: Update voice chat**

`run_nexi_chat()` calls the same context service and sets `voice_mode=True` on the resolve request. `run_voice_chat()` writes the transcript through `context_service.write_perception()` with the 60-second default TTL, so voice context uses the same subject/workspace/session scope and cannot leak across sessions.

- [ ] **Step 6: Update OpenAI-compatible chat**

Create/resume a v2 session from the authenticated bearer actor, resolve governed decision context when appropriate, forward the existing `/session/start` request, and append both canonical messages. Do not generate a second unrelated context path.

- [ ] **Step 7: Run updated tests**

Run:

```bash
pytest tests/test_nexi_gateway.py tests/test_nexi_chat_e2e.py tests/test_voice_api.py xnch/tests/test_memory_experience_routes.py -v
```

Expected: PASS.

- [ ] **Step 8: Verify consumers no longer write legacy context stores**

Run: `python -c "from pathlib import Path; paths=[Path('xnch/routes/nexi_gateway.py'),Path('xnch/voice/pipeline.py'),Path('xnch/routes/session.py')]; text='\\n'.join(p.read_text() for p in paths); assert 'working_memory.append_turn' not in text; assert 'pg_episodic.store_episode' not in text"`

Expected: exit code 0.

- [ ] **Step 9: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 3: Move Nexi decisions and LangGraph to the v2 decision mode

**Files:**
- Create: `nexi/models/context.py`
- Modify: `nexi/models/__init__.py`
- Create: `nexi/adapters/context_client.py`
- Modify: `nexi/adapters/xnch_client.py`
- Modify: `nexi/pipeline/context_loader.py`
- Modify: `nexi/pipeline/run.py`
- Modify: `xnch/agents/pipeline_graph.py`
- Modify: `xnch/agents/pipeline_runtime.py`
- Modify: `xnch/agents/decision_state.py`
- Modify: `nexi/tests/test_context_assembler.py`
- Create: `nexi/tests/test_context_client.py`
- Modify: `nexi/tests/test_pipeline_pass.py`
- Create: `xnch/tests/test_pipeline_context_v2.py`

**Interfaces:**
- Consumes: `POST /context/v2/resolve` with `mode=DECISION`.
- Produces: `ContextClient.resolve_decision()` and a `ContextManifest` compatible with current option generation/evaluation until that model is later simplified.

- [ ] **Step 1: Write failing Nexi wire-contract tests**

Mock `POST /context/v2/resolve`, return a v2 `ContextResult`, and assert `ContextClient` maps selected decision items into `ContextManifest` without direct store access.

- [ ] **Step 2: Write failing LangGraph tests**

Inject a fake `ContextService` and assert the graph context node calls it once in decision mode and stores the returned manifest in graph state. Assert every `thread_id` is linked to the request's canonical subject/workspace/session before invocation, and resume/read rejects a mismatched scope. Remove store bindings from `create_pipeline()`.

- [ ] **Step 3: Run tests and verify failure**

Run: `pytest nexi/tests/test_context_client.py xnch/tests/test_pipeline_context_v2.py -v`

Expected: FAIL because the v2 client and graph integration are missing.

- [ ] **Step 4: Implement Nexi wire models**

Create Pydantic models matching the v2 envelope. Keep actor/subject out of request bodies. `ContextClient` sends the existing `SessionContext` IDs, workspace, source, mode, intent/entity fields, and policy version with the configured service key.

- [ ] **Step 5: Update the context loader**

`load_context()` calls `ContextClient.resolve_decision()` and converts approved knowledge, decision episodes, patterns, experiences, and policy references into the current `ContextManifest`. Emit one audit event with manifest ID, mode, and counts only.

- [ ] **Step 6: Update the standard decision pipeline**

Replace `XnchClient.read_context()` in `run_pipeline_pass()` with `ContextClient.resolve_decision()`. Preserve stale-version retry by resolving once more after `STALE_SESSION`.

- [ ] **Step 7: Update the LangGraph context node**

Bind one `context_service` in `PipelineRuntime` and call it from `assemble_context`. Before `graph.ainvoke()`, persist `context_thread_links` for the thread/session/scope. `resume()` and `get_pending()` load the link first and reject a scope mismatch before reading checkpoint state. `DecisionState.context` stores the v2 manifest model dump. Remove `working_memory`, `pg_episodic`, `graph_store`, `relationship_store`, and `sensory_buffer` arguments from the node.

- [ ] **Step 8: Run tests**

Run: `pytest nexi/tests/test_context_client.py nexi/tests/test_pipeline_pass.py xnch/tests/test_pipeline_context_v2.py -v`

Expected: PASS.

- [ ] **Step 9: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 4: Make web history server-authoritative

**Files:**
- Modify: `web/src/lib/api/types.ts`
- Modify: `web/src/lib/api/endpoints.ts`
- Modify: `web/src/lib/api/hooks.ts`
- Modify: `web/src/lib/stores/chat-store.ts`
- Modify: `web/src/lib/stores/settings-store.ts`
- Modify: `web/src/app/api/gateway/[...path]/route.ts`
- Modify: `web/src/app/api/gateway/[...path]/route.test.ts`
- Modify: `web/package.json`
- Create: `web/src/lib/stores/chat-store.test.ts`
- Create: `web/src/lib/api/endpoints.test.ts`

**Interfaces:**
- Consumes: v2 session/history/append/delete/truncate APIs.
- Produces: server-loaded web history, explicit destructive operations, and no authoritative transcript in localStorage.

Before writing web code, read the relevant App Router, route-handler, Zustand, and test guides under `web/node_modules/next/dist/docs/` and confirm the current Next.js 16 APIs.

- [ ] **Step 1: Write failing endpoint and store tests**

Assert:

- conversation selection calls the history endpoint;
- page reload does not restore messages from localStorage;
- delete calls the server before removing local state;
- regenerate truncates after the selected user sequence, reloads history, then sends the user message again;
- failed server mutation preserves the visible conversation and exposes an error;
- `/context` reads and writes are gateway-gated.

- [ ] **Step 2: Run web tests and verify failure**

Run: `npm --prefix web test -- --run src/lib/stores/chat-store.test.ts src/lib/api/endpoints.test.ts src/app/api/gateway/[...path]/route.test.ts`

Expected: FAIL because server-history behavior and endpoints are missing.

- [ ] **Step 3: Add the test script and v2 TypeScript contracts**

Add `"test": "vitest run"` to `web/package.json`. Define `ContextV2Session`, `ContextV2Message`, `ContextV2Result`, `ContextV2Provenance`, `ContextV2Health`, and paged history types. Keep field names identical to Pydantic JSON output.

- [ ] **Step 4: Add endpoints and hooks**

Add:

```typescript
createContextSession: (body: CreateContextSessionRequest) =>
  apiRequest<ContextV2Result>("/context/v2/sessions", { method: "POST", body }),
resolveContext: (body: ResolveContextRequest) =>
  apiRequest<ContextV2Result>("/context/v2/resolve", { method: "POST", body }),
contextHistory: (sessionId: string, beforeSequence?: number) =>
  apiRequest<ContextMessagePage>(`/context/v2/sessions/${sessionId}/messages`, {
    query: { before_sequence: beforeSequence, limit: 100 },
  }),
truncateContextHistory: (sessionId: string, afterSequence: number) =>
  apiRequest<ContextMessagePage>(
    `/context/v2/sessions/${sessionId}/messages`,
    { method: "DELETE", query: { after_sequence: afterSequence } },
  ),
deleteContextSession: (sessionId: string) =>
  apiRequest<DeletionAccepted>(`/context/v2/sessions/${sessionId}`, { method: "DELETE" }),
```

Use React Query keys `["context", "history", sessionId, cursor]`.

- [ ] **Step 5: Refactor the chat store**

Persist only the active session ID, conversation titles, and timestamps under `xnch-ui-chat`. Load messages from the server when creating/selecting a conversation. Keep optimistic user/assistant entries for the active request, then replace them with canonical server history on completion.

- [ ] **Step 6: Implement server-first delete and regenerate**

`deleteConversation()` awaits `deleteContextSession()` before local removal. `regenerateLast()` identifies the canonical last user sequence, calls `truncateContextHistory()`, reloads, and starts a new user turn. A server error must not silently update local state.

- [ ] **Step 7: Gate context traffic**

Add `context` to `GATED_PREFIXES`; preserve exemptions only for `HEAD` and `OPTIONS`. Update the route test to assert GET, POST, and DELETE are gated.

- [ ] **Step 8: Run web verification**

Run:

```bash
npm --prefix web test -- --run src/lib/stores/chat-store.test.ts src/lib/api/endpoints.test.ts src/app/api/gateway/[...path]/route.test.ts
npm run lint
npm run build
```

Expected: all commands PASS.

- [ ] **Step 9: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 5: Make CLI history and destructive operations server-authoritative

**Files:**
- Modify: `clients/cli/client.py`
- Modify: `clients/cli/main.py`
- Modify: `tests/test_cli.py`
- Modify: `clients/cli/mcp_tests.py`

**Interfaces:**
- Produces: `create_context_session()`, `get_context_history()`, `truncate_context_history()`, and `delete_context_session()` on `XnchCliClient`.
- Changes: `session clear` deletes server history before rotating the local session pointer.

- [ ] **Step 1: Write failing CLI tests**

Assert the exact endpoint/body/header behavior for create, history, truncate, delete, and MCP session headers. Update session-clear tests to require server deletion.

- [ ] **Step 2: Run tests and verify failure**

Run: `pytest tests/test_cli.py -v`

Expected: FAIL because server lifecycle methods are missing.

- [ ] **Step 3: Add client methods**

Use `Idempotency-Key` headers for append/delete/truncate. `delete_context_session()` sends the persisted session ID and the normal bearer authorization. A non-2xx response raises before the local pointer changes.

- [ ] **Step 4: Add CLI commands**

Add `session history` and change `session clear` to:

1. load current server session;
2. request deletion;
3. generate and persist a new local session ID;
4. print the deletion state and new ID.

- [ ] **Step 5: Run CLI tests**

Run: `pytest tests/test_cli.py tests/test_cli_util.py -v`

Expected: PASS.

- [ ] **Step 6: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 6: Move native MCP context tools to ContextService

**Files:**
- Modify: `xnch_mcp/context.py`
- Modify: `xnch_mcp/handlers/memory.py`
- Modify: `xnch_mcp/handlers/workstream.py`
- Modify: `xnch_mcp/registry.py`
- Modify: `xnch_mcp/http_router.py`
- Modify: `xnch_mcp/stdio_server.py`
- Modify: `clients/cli/client.py`
- Modify: `xnch_mcp/tests/test_memory_routing.py`
- Modify: `xnch_mcp/tests/test_workstream_handlers.py`
- Modify: `xnch_mcp/tests/test_http_router.py`
- Modify: `xnch_mcp/tests/test_stdio_server.py`
- Modify: `tests/test_nexi_mcp_tools.py`

**Interfaces:**
- Consumes: `ActorContext` plus `ContextService`.
- Produces: scoped `xnch_memory_recall`, `xnch_memory_surface`, and approved-knowledge write tools with consistent HTTP, stdio, CLI, and chat propagation.

- [ ] **Step 1: Write failing propagation tests**

Assert that `X-Subject-Id`, `X-Workspace-Id`, and `X-Session-Id` are forwarded by HTTP and stdio, or derived from authenticated service configuration where a header is not appropriate. Reject body identity overrides.

- [ ] **Step 2: Write failing handler tests**

Mock `app.context_service` and assert every memory tool invokes a v2 method with a scoped `ContextRequest`; no handler may access `pg_episodic` or relationship stores.

- [ ] **Step 3: Run tests and verify failure**

Run: `pytest xnch_mcp/tests/test_memory_routing.py xnch_mcp/tests/test_http_router.py xnch_mcp/tests/test_stdio_server.py -v`

Expected: FAIL because propagation and handlers still use legacy stores.

- [ ] **Step 4: Extend ActorContext**

```python
@dataclass
class ActorContext:
    actor_role: str
    actor_id: str
    subject_id: str
    workspace_id: str
    trace_id: str = field(default_factory=lambda: str(uuid4()))
    session_id: str | None = None
```

Populate it from authenticated request context, not free-form tool arguments.

- [ ] **Step 5: Replace memory handlers**

`xnch_memory_recall` calls `context_service.search()` with the actor scope. Store-note becomes an approved-knowledge write that validates content, requires the existing memory guard, and calls the v2 knowledge append method. Surface reads use the scoped proactivity query. Workstream status and terminal callbacks append scoped proactivity episodes through the same service; they never write `pg_episodic` directly.

- [ ] **Step 6: Remove agentmemory routing metadata**

Delete `am_memory_*` classification from `registry.py`. Keep the general MCP bridge for approved non-memory integrations. Do not expose agentmemory tools after its server entry is removed in Plan 5.

- [ ] **Step 7: Propagate session and workspace headers**

HTTP reads `X-Subject-Id`, `X-Workspace-Id`, and `X-Session-Id` only after authentication. Stdio derives subject/workspace from environment or authenticated XNCH status and includes session ID from the MCP request context. CLI `mcp_headers()` accepts and sends the current session/workspace.

- [ ] **Step 8: Run MCP tests**

Run: `pytest xnch_mcp/tests/test_memory_routing.py xnch_mcp/tests/test_workstream_handlers.py xnch_mcp/tests/test_http_router.py xnch_mcp/tests/test_stdio_server.py tests/test_nexi_mcp_tools.py -v`

Expected: PASS.

- [ ] **Step 9: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 7: Add cross-consumer v2 contract tests

**Files:**
- Create: `tests/test_context_v2_contract.py`
- Create: `tests/test_context_v2_security.py`
- Modify: `tests/test_nexi_chat_e2e.py`
- Modify: `tests/test_nexi_gateway.py`

**Interfaces:**
- Consumes: all v2 integration points.
- Produces: one contract suite proving consistent envelopes, scopes, history, deletion, and fallback behavior.

- [ ] **Step 1: Add conversation/decision envelope tests**

Call v2 resolve in both modes and assert the same top-level keys, valid provenance, and pinned versions. Assert decision mode excludes arbitrary raw conversation items.

- [ ] **Step 2: Add isolation tests**

Attempt cross-subject, cross-workspace, and cross-session history, resolve, append, truncate, search, MCP recall, and delete requests. Expect 403/404 without content leakage.

- [ ] **Step 3: Add server-history tests**

Verify web/CLI history reconstructs after cache loss, regeneration truncates canonical history, and deletion removes Redis/PostgreSQL/Memgraph state through the lifecycle worker.

- [ ] **Step 4: Add actor-spoofing tests**

Send body/header actor and subject values that conflict with bearer identity. Expect rejection or authenticated-value replacement, never trust in caller values.

- [ ] **Step 5: Run integration and security tests**

Run:

```bash
pytest tests/test_context_v2_contract.py tests/test_context_v2_security.py tests/test_nexi_chat_e2e.py tests/test_nexi_gateway.py -v
```

Expected: PASS.

- [ ] **Step 6: Run full backend verification**

Run: `pytest -x --no-header`

Expected: PASS.

- [ ] **Step 7: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

## Integration Completion

Run:

```bash
pytest -x --no-header
npm --prefix web run lint
npm --prefix web run build
```

Expected: all commands PASS, while production still has `XNCH_CONTEXT_V2_ENABLED=false`. Do not begin Plan 4 until this block is green.
