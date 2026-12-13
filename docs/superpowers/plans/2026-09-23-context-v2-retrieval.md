# Context Architecture v2 Retrieval Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add scoped hybrid retrieval, HNSW and lexical candidate generation, Memgraph expansion, deterministic rank fusion, token-budgeted prompt assembly, and retrieval observability.

**Architecture:** Plan 1's repository and service remain the stable boundary. This plan adds internal candidate generators and a resolver that enforces deadlines, fuses independent rankings, applies deterministic authority/recency rules, and delegates final section construction to the prompt assembler.

**Tech Stack:** Python 3.13, asyncpg, pgvector HNSW, PostgreSQL full-text search, Memgraph 3.x, Neo4j Python driver 5.x, Prometheus client, pytest, fakeredis.

**Spec:** `docs/superpowers/specs/2026-09-23-context-architecture-v2-design.md`

## Global Constraints

- Complete Plan 1 before starting this plan.
- Use the official Neo4j Python driver 5.x over Bolt for Memgraph.
- Scope every PostgreSQL and Memgraph query before ranking.
- Memgraph timeout removes graph candidates and never broadens scope.
- Conversation and decision modes return the same `ContextResult` envelope.
- Retrieval p95 target is below 250 ms at the approved acceptance load.
- Never log query text, message content, embeddings, or selected memory content.
- Commit only when the user explicitly authorizes commits.

---

### Task 1: Define candidate bundles and generator protocols

**Files:**
- Modify: `xnch/context/models.py`
- Modify: `xnch/context/ports.py`
- Create: `xnch/tests/context/test_retrieval_contracts.py`

**Interfaces:**
- Produces: `CandidateSet`, `RetrievalBundle`, `CandidateGenerator`, and the revised `PromptAssembler.assemble()` signature.
- Consumes: Plan 1 `ContextRequest`, `ContextItem`, and `ContextResult`.

- [ ] **Step 1: Write failing contract tests**

```python
from uuid import uuid4

from xnch.context.models import CandidateSet, ContextItem, RetrievalBundle


def test_retrieval_bundle_tracks_generator_fallbacks() -> None:
    item = ContextItem(
        source="VECTOR",
        record_id=str(uuid4()),
        content="candidate",
        score=0.8,
        trust="OWNER",
        reason="vector_rank_1",
    )
    bundle = RetrievalBundle(
        candidate_sets=[CandidateSet(generator="VECTOR", items=[item])],
        recent_messages=[],
        fallbacks=["MEMGRAPH_TIMEOUT"],
    )
    assert bundle.candidate_sets[0].items[0].source == "VECTOR"
    assert bundle.fallbacks == ["MEMGRAPH_TIMEOUT"]
```

- [ ] **Step 2: Run the test and verify failure**

Run: `pytest xnch/tests/context/test_retrieval_contracts.py -v`

Expected: FAIL because the models are missing.

- [ ] **Step 3: Add retrieval models**

```python
class CandidateSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    generator: str
    items: list[ContextItem]


class RetrievalBundle(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_sets: list[CandidateSet]
    recent_messages: list[dict[str, str]] = Field(default_factory=list)
    fallbacks: list[str] = Field(default_factory=list)
    timings_ms: dict[str, float] = Field(default_factory=dict)
```

- [ ] **Step 4: Define generator protocols**

```python
class CandidateGenerator(Protocol):
    name: str

    async def generate(
        self,
        request: ContextRequest,
        *,
        limit: int,
        deadline_s: float,
    ) -> CandidateSet: ...
```

Change `PromptAssembler` to:

```python
class PromptAssembler(Protocol):
    async def assemble(
        self,
        request: ContextRequest,
        selected: list[ContextItem],
        *,
        recent_messages: list[dict[str, str]],
        fallbacks: list[str],
    ) -> ContextResult: ...
```

- [ ] **Step 5: Run contract tests**

Run: `pytest xnch/tests/context/test_retrieval_contracts.py -v`

Expected: PASS.

- [ ] **Step 6: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 2: Add PostgreSQL vector, lexical, recency, and decision candidates

**Files:**
- Modify: `xnch/context/postgres.py`
- Modify: `xnch/context/migrations/002_context_indexes.sql`
- Create: `xnch/tests/context/test_postgres_candidates.py`
- Modify: `xnch/tests/context/test_postgres_store_integration.py`

**Interfaces:**
- Produces: `recent_candidates()`, `vector_candidates()`, `lexical_candidates()`, `decision_candidates()`, `knowledge_candidates()`, and `bump_recall()`.
- Consumes: `ContextRequest`, `ContextScope`, and the indexes from Plan 1 Task 2.

- [ ] **Step 1: Write failing query and isolation tests**

Use a recording connection to assert every candidate query begins with transaction-local scope settings and contains `subject_id`, `workspace_id`, and `session_id` predicates. Add tests that two subjects with identical text never share a candidate result.

- [ ] **Step 2: Run tests and verify failure**

Run: `pytest xnch/tests/context/test_postgres_candidates.py -v`

Expected: FAIL because candidate methods are missing.

- [ ] **Step 3: Implement recent and lexical candidate methods**

Recent candidates query canonical messages in the current session, exclude expired rows, order by sequence descending, and return at most the requested limit.

Lexical candidates use:

```sql
SELECT id,
       episode_type,
       summary,
       raw_text,
       ts_rank(
           to_tsvector('english', coalesce(summary, '') || ' ' || coalesce(raw_text, '')),
           websearch_to_tsquery('english', $4)
       ) AS score
FROM context_episodes
WHERE subject_id = $1
  AND workspace_id = $2
  AND archived = FALSE
  AND (expires_at IS NULL OR expires_at > now())
  AND to_tsvector('english', coalesce(summary, '') || ' ' || coalesce(raw_text, ''))
      @@ websearch_to_tsquery('english', $4)
ORDER BY score DESC, created_at DESC
LIMIT $3
```

- [ ] **Step 4: Implement HNSW vector candidates**

```sql
SELECT id,
       episode_type,
       summary,
       raw_text,
       1 - (embedding <=> $4::vector) AS score
FROM context_episodes
WHERE subject_id = $1
  AND workspace_id = $2
  AND (session_id = $3 OR $6::boolean)
  AND archived = FALSE
  AND embedding IS NOT NULL
  AND (expires_at IS NULL OR expires_at > now())
ORDER BY embedding <=> $4::vector
LIMIT $5
```

The resolver embeds the query once with `xnch.memory.embeddings.embed_text(query[:512])` and passes the resulting vector to this method. Pass `allow_cross_session=true` only after service authorization for conversation, decision, or operator-search mode. Operator search uses a separate method whose contract requires an explicit subject and workspace and never permits an empty scope.

- [ ] **Step 5: Implement decision and approved-knowledge candidates**

Decision mode retrieves exact scoped records by intent, action, entity, and actor context, then approved experiences and `context_knowledge`. It must not call general vector or lexical candidate methods for raw conversation episodes.

- [ ] **Step 6: Add integration coverage**

Seed two isolated scopes in `XNCH_TEST_POSTGRES_DSN`, query the same embedding and lexical text, and assert only the requested scope is returned. Assert `pg_indexes` contains both HNSW and GIN indexes after `include_performance_indexes=True`.

- [ ] **Step 7: Run tests**

Run: `pytest xnch/tests/context/test_postgres_candidates.py -v`

Run: `XNCH_TEST_POSTGRES_DSN="$XNCH_TEST_POSTGRES_DSN" pytest xnch/tests/context/test_postgres_store_integration.py -v`

Expected: PASS.

- [ ] **Step 8: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 3: Implement the scoped Memgraph adapter

**Files:**
- Modify: `xnch/pyproject.toml`
- Modify: `pyproject.toml`
- Modify: `xnch/config.py`
- Create: `xnch/context/memgraph.py`
- Modify: `infra/no-k3s/node-a/docker-compose.yml`
- Modify: `infra/no-k3s/shared/.env.example`
- Create: `xnch/tests/context/test_memgraph.py`
- Create: `xnch/tests/context/test_memgraph_integration.py`

**Interfaces:**
- Consumes: `GraphContextStore` from Plan 1.
- Produces: `MemgraphContextStore.connect()`, `close()`, `health()`, `upsert_entity()`, `upsert_relation()`, `expand_entities()`, and `delete_session()`.

- [ ] **Step 1: Write failing adapter tests**

Test that:

- every Cypher query includes subject, workspace, and session parameters;
- entity/relation properties include `source_record_id`, `valid_from`, `invalidated_at`, confidence, and provenance;
- expansion starts only from authorized seed IDs;
- a graph exception maps to `ContextDependencyUnavailable` and never returns an unscoped result.

- [ ] **Step 2: Run unit tests and verify failure**

Run: `pytest xnch/tests/context/test_memgraph.py -v`

Expected: FAIL because `MemgraphContextStore` is missing.

- [ ] **Step 3: Add the pinned driver dependency**

Add to both `xnch/pyproject.toml` and root `pyproject.toml`:

```toml
"neo4j>=5.28,<6",
```

Do not add Kuzu to any v2 context module.

- [ ] **Step 4: Implement the async Bolt adapter**

```python
from neo4j import AsyncGraphDatabase


class MemgraphContextStore:
    def __init__(
        self,
        uri: str,
        *,
        user: str,
        password: str,
        database: str = "memgraph",
    ) -> None:
        self._uri = uri
        self._auth = (user, password)
        self._database = database
        self._driver: AsyncDriver | None = None

    async def connect(self) -> None:
        self._driver = AsyncGraphDatabase.driver(self._uri, auth=self._auth)
        await self._driver.verify_connectivity()
        await self._ensure_schema()

    async def close(self) -> None:
        if self._driver is not None:
            await self._driver.close()
            self._driver = None
```

Use parameterized Cypher and `database_=self._database` on every `execute_query()` call.

- [ ] **Step 5: Add schema and scoped graph operations**

Create `Entity` and `ContextRelation` labels. Require `entity_id` uniqueness. Upserts use `MERGE` on entity ID and include all scope properties. Expansion uses:

```cypher
MATCH (seed:Entity)
WHERE seed.entity_id IN $seed_ids
  AND seed.subject_id = $subject_id
  AND seed.workspace_id = $workspace_id
  AND (seed.session_id = $session_id OR $allow_cross_session)
MATCH (seed)-[rel:ContextRelation]-(neighbor:Entity)
WHERE neighbor.subject_id = $subject_id
  AND neighbor.workspace_id = $workspace_id
  AND (neighbor.session_id = $session_id OR $allow_cross_session)
RETURN seed, rel, neighbor
LIMIT $limit
```

Deletion matches the exact scope and removes relationships before nodes.

- [ ] **Step 6: Add the Memgraph service to Compose**

```yaml
  memgraph:
    image: memgraph/memgraph:3.13.1
    container_name: memgraph
    ports:
      - "127.0.0.1:7687:7687"
      - "127.0.0.1:3001:3001"
    environment:
      MEMGRAPH_USERNAME: ${MEMGRAPH_USERNAME}
      MEMGRAPH_PASSWORD: ${MEMGRAPH_PASSWORD}
    volumes:
      - memgraph-data:/var/lib/memgraph
    restart: unless-stopped
    networks:
      - xnch-net
    healthcheck:
      test: ["CMD-SHELL", "echo 'RETURN 1;' | mgconsole --username $$MEMGRAPH_USERNAME --password $$MEMGRAPH_PASSWORD | grep 1"]
      interval: 30s
      timeout: 10s
      retries: 5
```

Add `memgraph-data` to volumes and non-secret variable names to `.env.example`.

- [ ] **Step 7: Add opt-in Memgraph integration tests**

Use `XNCH_TEST_MEMGRAPH_URI`, `XNCH_TEST_MEMGRAPH_USER`, and `XNCH_TEST_MEMGRAPH_PASSWORD`. Verify two scopes with the same entity name remain separate, expansion cannot cross scope, and session deletion removes only matching nodes/relations.

- [ ] **Step 8: Run tests**

Run: `pytest xnch/tests/context/test_memgraph.py -v`

Run: `XNCH_TEST_MEMGRAPH_URI="$XNCH_TEST_MEMGRAPH_URI" XNCH_TEST_MEMGRAPH_USER="$XNCH_TEST_MEMGRAPH_USER" XNCH_TEST_MEMGRAPH_PASSWORD="$XNCH_TEST_MEMGRAPH_PASSWORD" pytest xnch/tests/context/test_memgraph_integration.py -v`

Expected: PASS.

- [ ] **Step 9: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 4: Implement deterministic reciprocal-rank fusion

**Files:**
- Create: `xnch/context/retrieval.py`
- Create: `xnch/tests/context/test_ranking.py`

**Interfaces:**
- Produces: `reciprocal_rank_fusion()`, `apply_adjustments()`, `resolve_conflicts()`, and `RankedCandidates`.
- Consumes: `CandidateSet` and `ContextItem` from Task 1.

- [ ] **Step 1: Write failing ranking tests**

```python
def test_rrf_rewards_items_found_by_multiple_generators() -> None:
    both = _item("episode-1", source="VECTOR")
    vector_only = _item("episode-2", source="VECTOR")
    ranked = reciprocal_rank_fusion(
        [
            CandidateSet(generator="VECTOR", items=[both, vector_only]),
            CandidateSet(generator="LEXICAL", items=[both]),
        ],
        rrf_k=60,
    )
    assert [item.record_id for item in ranked][:2] == ["episode-1", "episode-2"]
    assert ranked[0].score > ranked[1].score


def test_approved_knowledge_outranks_raw_episode_on_conflict() -> None:
    selected = resolve_conflicts([_approved_item(), _raw_item()])
    assert selected[0].source == "KNOWLEDGE"
```

Add deterministic tie-break tests, expiry exclusion, recency decay, session affinity, source trust, and per-source cap tests.

- [ ] **Step 2: Run tests and verify failure**

Run: `pytest xnch/tests/context/test_ranking.py -v`

Expected: FAIL because ranking functions are missing.

- [ ] **Step 3: Implement reciprocal-rank fusion**

```python
DEFAULT_WEIGHTS = {
    "RECENCY": 1.0,
    "VECTOR": 1.0,
    "LEXICAL": 0.8,
    "GRAPH": 0.6,
    "DECISION": 1.0,
    "KNOWLEDGE": 1.2,
}
RRF_K = 60
```

For each unique record, calculate:

```python
base_score = sum(
    weight / (RRF_K + rank)
    for candidate_set in candidate_sets
    for rank, item in enumerate(candidate_set.items, start=1)
    if (weight := DEFAULT_WEIGHTS[candidate_set.generator]) is not None
    and item.record_id == record_id
)
```

Sort by adjusted score descending, then `created_at` descending, then `record_id` ascending for deterministic output.

- [ ] **Step 4: Implement deterministic adjustments**

Clamp every adjustment to a documented range. Expired items are removed. Approved knowledge outranks canonical session facts, which outrank raw episodes. Same-authority conflicts use the latest non-expired record and retain the losing record ID in `score_components["superseded_ids"]`.

- [ ] **Step 5: Run ranking tests**

Run: `pytest xnch/tests/context/test_ranking.py -v`

Expected: PASS.

- [ ] **Step 6: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 5: Implement token-budgeted prompt assembly

**Files:**
- Create: `xnch/context/prompt.py`
- Create: `xnch/tests/context/test_prompt.py`

**Interfaces:**
- Produces: `ApproximateTokenCounter`, `DefaultPromptAssembler`, and `build_context_sections()`.
- Consumes: `ContextRequest`, `ContextItem`, ranked recent messages, and existing Nexi prompt segment builders.

- [ ] **Step 1: Write failing prompt tests**

Cover:

- stable prefix ordering;
- memory labeled as untrusted context;
- approved knowledge before episodes before graph;
- token budget never exceeded;
- explicit truncation metadata;
- conflict and expiry warnings;
- empty context still returns a valid system prompt;
- `include_messages=False` returns no historical messages.

- [ ] **Step 2: Run tests and verify failure**

Run: `pytest xnch/tests/context/test_prompt.py -v`

Expected: FAIL because `xnch.context.prompt` is missing.

- [ ] **Step 3: Implement the deterministic token counter**

```python
import math


class ApproximateTokenCounter:
    def count(self, text: str) -> int:
        if not text:
            return 0
        return max(1, math.ceil(len(text) / 4))
```

Keep the `TokenCounter` protocol so a provider-specific counter can replace it without changing the assembler.

- [ ] **Step 4: Implement stable and dynamic sections**

Use the existing persona/capability/identity loaders to construct the stable prefix. Dynamic sections are rendered in this order:

1. approved knowledge;
2. relevant episodes;
3. graph relationships;
4. sensory context;
5. conflict/expiry warnings.

Wrap retrieved content in an explicit untrusted-data label. Do not embed it as a new system message; assemble one system prompt with stable text followed by clearly delimited dynamic context.

- [ ] **Step 5: Enforce per-source and total budgets**

Reserve at least 25% of the budget for the current input and stable prompt. Drop the lowest-ranked item when the next item would exceed the remaining budget. Populate `truncated=True` and list dropped source names.

- [ ] **Step 6: Run prompt tests**

Run: `pytest xnch/tests/context/test_prompt.py -v`

Expected: PASS.

- [ ] **Step 7: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 6: Implement bounded hybrid resolution

**Files:**
- Modify: `xnch/context/retrieval.py`
- Create: `xnch/context/resolver.py`
- Create: `xnch/tests/context/test_resolver.py`
- Modify: `xnch/context/service.py`

**Interfaces:**
- Produces: `PostgresCandidateGenerator`, `MemgraphCandidateGenerator`, `HybridContextResolver`, and `ContextService.resolve()` behavior.
- Consumes: repository, graph, ranker, prompt assembler, and pinned version callables.

- [ ] **Step 1: Write failing resolver tests**

Test:

- candidate generators run concurrently;
- voice-mode conversation requests include a `SENSORY` candidate set from Redis;
- non-voice requests do not query sensory memory;
- total resolution has a 250 ms default budget;
- individual generator deadlines are recorded;
- Memgraph timeout adds `MEMGRAPH_TIMEOUT` and returns other candidates;
- PostgreSQL failure raises `ContextDependencyUnavailable`;
- no graph candidate is accepted without matching scope;
- decision mode calls only decision/knowledge generators;
- operator search requires an authorized target subject/workspace and never reuses a caller's empty scope;
- conversation mode calls recency/vector/lexical/graph generators;
- prompt assembly receives ranked items and recent messages.

- [ ] **Step 2: Run tests and verify failure**

Run: `pytest xnch/tests/context/test_resolver.py -v`

Expected: FAIL because the resolver is missing.

- [ ] **Step 3: Implement PostgreSQL candidate generation**

For conversation mode, fetch recent messages and run vector, lexical, approved knowledge, and graph candidates. When `ContextRequest` carries voice mode or source `VOICE`, also fetch up to three scoped 60-second perceptions from `RedisContextCache` as the `SENSORY` candidate set. For decision mode, call repository decision methods and approved knowledge only. Cap generator overfetch at four times the final item limit.

- [ ] **Step 4: Implement graph expansion**

Extract entity IDs only from already scoped PostgreSQL items, then call Memgraph with the same scope. A graph result with a missing or mismatched scope property is discarded and counted as a scope violation.

- [ ] **Step 5: Implement deadline handling**

Use `asyncio.timeout()` per generator and one outer timeout for the full resolve. Catch `TimeoutError` only for optional generators. Do not catch PostgreSQL authorization, validation, or scope failures.

- [ ] **Step 6: Connect the resolver to ContextService**

`ContextService.resolve()` calls `HybridContextResolver.resolve()` and adds current system/policy versions when the resolver did not already pin them. `ContextService.search()` calls `HybridContextResolver.search()` only after the route/service authorizes the target subject and workspace. Keep one public `ContextResult` return type.

- [ ] **Step 7: Run resolver and service tests**

Run: `pytest xnch/tests/context/test_resolver.py xnch/tests/context/test_service.py -v`

Expected: PASS.

- [ ] **Step 8: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 7: Add retrieval metrics and health reporting

**Files:**
- Create: `xnch/context/metrics.py`
- Create: `xnch/tests/context/test_metrics.py`
- Modify: `xnch/observability/metrics.py`

**Interfaces:**
- Produces: `record_context_resolve()`, `record_retrieval_generator()`, `record_context_item_count()`, and `context_health_snapshot()`.
- Consumes: resolver timings, fallback names, source counts, token usage, and dependency health.

- [ ] **Step 1: Write failing metrics tests**

Use a private Prometheus registry to assert:

- resolve latency labels contain mode and status only;
- generator latency labels contain generator and outcome;
- fallback counters contain dependency/reason;
- selected item count labels contain source;
- logs/traces contain no content fields.

- [ ] **Step 2: Run tests and verify failure**

Run: `pytest xnch/tests/context/test_metrics.py -v`

Expected: FAIL because metrics are missing.

- [ ] **Step 3: Implement bounded-cardinality metrics**

```python
CONTEXT_RESOLVE_SECONDS = Histogram(
    "xnch_context_resolve_seconds",
    "Context resolution latency.",
    ["mode", "status"],
)
CONTEXT_GENERATOR_SECONDS = Histogram(
    "xnch_context_generator_seconds",
    "Candidate generator latency.",
    ["generator", "outcome"],
)
CONTEXT_SELECTED_ITEMS = Counter(
    "xnch_context_selected_items_total",
    "Items selected by source.",
    ["source"],
)
CONTEXT_FALLBACKS = Counter(
    "xnch_context_fallbacks_total",
    "Dependency fallbacks.",
    ["dependency", "reason"],
)
CONTEXT_TOKEN_BUDGET = Histogram(
    "xnch_context_token_budget",
    "Prompt token usage.",
    ["mode"],
)
```

Do not label metrics with session, subject, query, or record IDs.

- [ ] **Step 4: Add health snapshot**

Return dependency states for PostgreSQL, Redis, Memgraph, and outbox. A graph timeout/failure is `degraded`; PostgreSQL failure is `unavailable`.

- [ ] **Step 5: Run metrics tests**

Run: `pytest xnch/tests/context/test_metrics.py xnch/tests/test_observability_metrics.py -v`

Expected: PASS.

- [ ] **Step 6: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

---

### Task 8: Verify retrieval end to end

**Files:**
- Create: `xnch/tests/context/test_retrieval_integration.py`
- Modify: `xnch/tests/context/fixtures.py`

**Interfaces:**
- Consumes: all Plan 2 components.
- Produces: evidence for scope isolation, fallback behavior, retrieval ordering, and prompt budget.

- [ ] **Step 1: Add a two-scope integration fixture**

Create two subjects, two workspaces, two sessions, and matching text in each scope. Seed vectors, lexical content, graph entities, approved knowledge, and one conflicting record.

- [ ] **Step 2: Add end-to-end tests**

Verify:

- only the requested subject/workspace/session appears in selected items;
- hybrid ranking places the item found by vector and lexical first;
- graph expansion cannot cross scope;
- approved knowledge resolves a conflict;
- Memgraph timeout still returns PostgreSQL candidates;
- prompt token usage stays within budget;
- repeated requests with the same dataset/version are deterministic.

- [ ] **Step 3: Run the retrieval suite**

Run:

```bash
pytest xnch/tests/context/test_models.py \
  xnch/tests/context/test_postgres_candidates.py \
  xnch/tests/context/test_memgraph.py \
  xnch/tests/context/test_ranking.py \
  xnch/tests/context/test_prompt.py \
  xnch/tests/context/test_resolver.py \
  xnch/tests/context/test_metrics.py -v
```

Expected: PASS.

- [ ] **Step 4: Run infrastructure-backed tests when configured**

Run:

```bash
XNCH_TEST_POSTGRES_DSN="$XNCH_TEST_POSTGRES_DSN" \
XNCH_TEST_MEMGRAPH_URI="$XNCH_TEST_MEMGRAPH_URI" \
XNCH_TEST_MEMGRAPH_USER="$XNCH_TEST_MEMGRAPH_USER" \
XNCH_TEST_MEMGRAPH_PASSWORD="$XNCH_TEST_MEMGRAPH_PASSWORD" \
pytest xnch/tests/context/test_retrieval_integration.py -v
```

Expected: PASS.

- [ ] **Step 5: Review checkpoint**

Run: `git diff --check`. Commit only with explicit authorization.

## Retrieval Completion

Run: `pytest xnch/tests/context -v`

Expected: PASS, with external integration tests skipped only when their explicit environment variables are absent. Do not begin Plan 3 until this block is green.
