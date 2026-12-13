# Advanced RAG for the xnch Local Stack

**Date:** 2026-12-08
**Status:** Approved design
**Service name:** `ragd`
**Supersedes:** `llm-stack-complete-plan.md` §9 (pgvector + BGE + CLIP)

## 1. Context and Goals

The xnch stack has no unified retrieval layer. Knowledge is scattered across a 9.3G
monorepo (`xnchSystems`), public sites (`xnch-sites`), consolidation notes
(`xnch_consolidated`), learning material (`learn-xnch`), documents, and media. Coding
agents, Open WebUI chats, nexi/gastown workflows, and the human all need to query it.

**Goal:** one advanced, multi-modal RAG service on node B that indexes everything
unified and serves all four consumer types.

## 2. Decisions

| Decision | Choice |
|---|---|
| Corpus | Everything unified: code, docs, notes, media |
| Consumers | All: MCP (agents), CLI (human), HTTP API (nexi/gastown), Open WebUI |
| Runtime | node B (xnch-core, RTX 3090 24GB, 46G RAM, 1.2T free on /home) |
| Architecture | A: hybrid retrieval + cross-encoder rerank + graph-lite |
| GPU sharing | Time-share with vLLM: lazy load / idle unload of RAG models |
| Index freshness | Nightly incremental + on-demand `rag ingest` |
| Storage | Data and models under `/home` (root fs has only 13G free) |

## 3. Architecture

```
Sources (~/) ──> Discover (exclude secrets/build) ──> Hash registry (SQLite)
     ──> Parse (docling | tree-sitter | ffmpeg) ──> Structure-aware chunk
     ──> Enrich (contextual header) ──> Embed (bge-m3 dense+sparse, CLIP, whisper)
     ──> Qdrant (vectors + payload) ──> Kuzu (entities/relations)

Query ──> Understand (intent, filters, optional rewrite/HyDE)
     ──> Hybrid search (dense + sparse, RRF) ──> Rerank (cross-encoder)
     ──> Expand (parent doc + 1-hop graph) ──> Assemble (budget, dedupe, citations)
     ──> Consumer (MCP | CLI | HTTP | Open WebUI | nexi)
```

### Components

- **`ragd` service** - FastAPI (Python), served on node B, LAN-bound only.
- **Qdrant** - vector store: named vectors `text_dense` (bge-m3, 1024-d),
  `text_sparse` (bge-m3 lexical weights), `image` (CLIP/SigLIP). Payload filters:
  source path, doc type, language, repo, mtime. Alternative considered: pgvector
  (rejected: weak sparse/multi-vector support).
- **Kuzu** - entity/relation graph (already used in `~/.xnch/data/graph.kuzu`).
- **SQLite** - document registry (path, hash, size, mtime, status), ingestion queue,
  feedback log.
- **Model manager** - owns GPU: loads bge-m3, bge-reranker-v2-m3, CLIP/SigLIP,
  faster-whisper on demand, unloads after idle timeout (default 120s) so vLLM can
  reclaim VRAM. Monitors free VRAM before loading; queues when insufficient.

### Layout (developed in the monorepo, deployed to node B)

```
xnchSystems/ragd/
  pyproject.toml
  ragd/
    api/        # FastAPI routes: /search /ingest /stats /health /feedback
    mcp/        # MCP server: rag_search, rag_ingest, rag_stats
    cli/        # rag search|ingest|stats|eval
    ingest/     # discover, registry, parsers, chunkers, enricher
    embed/      # model manager, embedders, reranker, transcriber
    store/      # qdrant, kuzu, sqlite clients
    retrieve/   # query understanding, hybrid, rerank, expand, assemble
    eval/       # golden set, metrics
  tests/
xnchSystems/infra/ragd/   # docker-compose: qdrant + ragd
```

## 4. Ingestion

1. **Discover** configured roots: `xnchSystems`, `xnch-sites`, `xnch_consolidated`,
   `learn-xnch`, `Projects`, `Documents`, `graph`, plus configured media dirs.
   Exclude: `node_modules`, `.git`, `.venv/venv`, `__pycache__`, `build`, `dist`,
   `Library`, `.cache`, `archive` unless opted in.
2. **Hard-exclude secrets** (never parsed, never indexed): `.ssh`, `.aws`, `.env*`,
   `secrets.env`, `*.pem`, `*.key`, credential stores. A redaction pass strips
   token-like strings from indexed content. A test asserts the exclusion list.
3. **Hash registry** - sha256 per file; unchanged files skipped. Deleted files are
   purged from Qdrant/Kuzu by `source_path`.
4. **Parse** - docling (PDF/HTML/DOCX), tree-sitter (code), ffmpeg (video frames +
   audio split), faster-whisper (transcripts), plain reader (md/txt/json/yaml).
5. **Chunk** - code: AST units (function/class) with imports + docstring context,
   ~200-500 tokens; docs: heading-aware parent/child (child embedded, parent
   returned); media: transcript windows (512 chars, 100 overlap), CLIP frame captions.
6. **Enrich** - prepend contextual header (repo, path, symbol, section path) before
   embedding (contextual retrieval).
7. **Embed + upsert** - batched; Qdrant points carry full metadata payload.
8. **Graph extraction** - symbols, imports, people, projects, document links into
   Kuzu (cheap rules + NER first; LLM-assisted enrichment later).

Jobs run through a SQLite queue with per-root priorities; bulk runs are throttled
and resumable.

## 5. Retrieval

1. **Query understanding** - classify intent (code / doc / media / general);
   infer filters (path globs, language, recency) from phrasing; optional
   multi-query / HyDE rewrite when the query is vague (configurable, off by default
   to save GPU).
2. **Hybrid search** - dense + sparse in Qdrant, merged with Reciprocal Rank
   Fusion, payload filters applied.
3. **Rerank** - cross-encoder over top-50 -> top-8.
4. **Expand** - parent document/section retrieval; optional 1-hop Kuzu neighbors
   (budgeted, off by default).
5. **Assemble** - dedupe, token-budget packing, citations as `path:line`, page, or
   timestamp.
6. **Feedback** - log query, results, optional rating to SQLite for tuning.

## 6. Interfaces

- **HTTP API** (LAN): `POST /search`, `POST /ingest`, `GET /stats`, `GET /health`,
  `POST /feedback`.
- **MCP server**: tools `rag_search(query, k?, filters?)`,
  `rag_ingest(paths?, mode?)`, `rag_stats()`. Compatible with OpenCode, Claude
  Code, Codex.
- **CLI**: `rag search "..." --path xnchSystems --k 8`,
  `rag ingest --root xnchSystems --dry-run`, `rag stats`, `rag eval`.
- **Open WebUI**: external RAG endpoint hook pointing at `ragd`.
- **nexi/gastown**: thin HTTP client (`ragd_client`).

## 7. Evaluation

Golden set of ~50 queries spanning code lookup, doc Q&A, media recall, and
multi-hop. Metrics: recall@k, MRR, nDCG@10, latency p50/p95, index size, GPU
seconds per ingest. Eval runs in CI-style before accepting retrieval changes.

## 8. Deployment and Operations

- `ragd` and Qdrant run on node B; Qdrant data under `/home/ragd/data`.
- Models cached under `/home/ragd/models`.
- Nightly cron runs `rag ingest` (incremental).
- Logs and metrics: `/stats` endpoint, structured JSON logs, GPU occupancy log.
- Idle-unload default 120s; batch size tuned to keep peak VRAM under
  (free VRAM - vLLM reserve).

## 9. Security

- LAN-only binding; no public exposure.
- Secrets excluded at discovery and redacted in content; exclusion list tested.
- No content leaves the local network; no external API calls in the pipeline.

## 10. Phases

0. **Verify node B** - access, GPU, Docker, disk, network. *(done 2026-12-08)*
1. **Ingest skeleton** - app, registry, discovery+exclusions, parsers, chunkers,
   enricher, model manager, Qdrant upsert. Unit tests.
2. **Retrieval + core interfaces** - hybrid+RRF, rerank, parent expansion,
   assembly, HTTP API, CLI.
3. **Consumers** - MCP server, Open WebUI hook, nexi client.
4. **Graph layer** - Kuzu extraction, optional expansion.
5. **Eval + operations** - golden set, metrics, nightly cron, stats.
6. **GraphRAG add-on** (later, only if global questions underperform) - community
   summaries, possibly using free models.

## 11. Risks and Mitigations

| Risk | Mitigation |
|---|---|
| VRAM contention with vLLM | Idle unload, VRAM-aware load queue, CPU fallback for bulk embed |
| 9.3G corpus ingest time | Hash-incremental, priority queue, overnight throttled batches |
| Secret leakage | Hard exclusion + redaction + tests |
| Quality regressions | Eval harness gates retrieval changes |
| Disk on root fs | All data/models under /home |
| Node B flakiness | Resumable queue; service restartable via docker compose |

## 12. Testing

- Unit: chunkers, parsers, discovery exclusions, redaction, RRF fusion, registry.
- Integration: fixture corpus end-to-end (ingest -> search -> cited results).
- Eval: golden-set metrics.
- MCP: tool-call smoke test against `ragd`.
