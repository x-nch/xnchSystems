# staffd trace capture + QLoRA fine-tune pipeline - design

Status: approved design, spec under review
Date: 2026-12-23
Approach: 1 - staffd captures, xnch-train trains

## Goal

Improve staffd's staff behavior (supervisor routing, researcher answers, drafter
output, reviewer verdicts, ops/executor tool use) by capturing real model turns
from staffd, building a scrubbed dataset and role-aware eval suite in xnch-train,
and running a QLoRA adapter cycle for qwen3-14b on node-b, promotion-gated by
human approval.

## Grounding findings (verified 2026-12-23)

- staffd persists `jobs`, `job_events`, `a2a_messages` in SQLite - but no
  per-turn record of what the model saw/said, and no Langfuse instrumentation.
  xnch-train's current extraction sources would find nothing from staffd.
- xnch-train is Phase 0 only: extract (Langfuse/Postgres) -> scrub -> dataset +
  signed manifest -> eval harness -> dry-run promotion gate. QLoRA is a future
  phase per its ADR (isolated Node B venv, exclusive GPU windows, HITL-gated
  checkpoint promotion).
- node-b ("xnch-core"): RTX 3090, 24 GB VRAM, 46 GB RAM; GPU shared with live
  inference (llm-stack serves qwen3-14b + ornith via :8765).
- Base model for the first adapter: qwen3-14b (4-bit QLoRA fits the 3090
  comfortably; ornith 35B is too tight on 24 GB).

## Decisions

| Question | Decision |
|---|---|
| Target | Both: capture data in staffd, then QLoRA on node-b via xnch-train |
| Objectives | All staff roles: supervisor routing, researcher, drafter, reviewer, ops/executor |
| Base model | qwen3-14b |
| Where work lives | Trace capture in staffd; dataset/eval/training in xnch-train (single-home registry) |

## Section A - Trace capture in staffd

New module `src/staffd/traces.py` with a `TraceStore` writing to the existing
SQLite DB (same file as jobs):

```
turns(seq INTEGER PK AUTOINCREMENT,
      job_id TEXT, turn INTEGER,
      role TEXT, model TEXT, provider TEXT,
      messages TEXT,          -- JSON: full prompt as sent
      completion TEXT,        -- model output
      tool_calls TEXT,        -- JSON: parsed calls, if any
      prompt_tokens INTEGER, completion_tokens INTEGER,
      latency_ms INTEGER, created_at TEXT)
```

- Hook point: `ModelRouter` gains an optional `trace_sink` callback; the
  job/agent layer passes `job_id` + role. Calls outside a job get a synthetic
  job id. Tool executions stay in `job_events`; `turns` records model I/O.
- Labels come from existing tables: join `jobs.delivered`, `jobs.status`,
  approval receipts, `result_path`, `draft_slug` at export time.
- Export: `staffd traces export --since … --role … --out traces.jsonl` - one
  JSONL line per turn plus a job-outcome footer. No new dependencies.
- Retention: `service.trace_retention_days` config + `staffd traces prune`.
  Raw traces stay on local disk; privacy scrubbing happens in xnch-train at
  dataset build (same policy as today's raw `jobs.prompt`).
- Tests: TraceStore round-trip; router hook captures one turn per model call;
  export shape.

## Section B - Dataset + eval in xnch-train (Phase 0 extension)

- Ingest: `xtrain extract --source staffd /path/to/traces.jsonl`, reusing the
  existing scrubber -> dataset writer -> signed manifest. SFT samples = turns
  from delivered/approved jobs; preference pairs = approved vs rejected drafts
  for a later DPO pass.
- Eval: extend the suite with staffd role prompts drawn from real history, one
  metric family per role:
  - supervisor: routing accuracy (chosen agent vs the agent the job used)
  - researcher: citation presence/faithfulness
  - drafter: rubric score
  - reviewer: verdict vs human approval decisions
  - ops: tool-call validity (parseable + allowlisted)
  Temporal split preserved (train older, eval newer).
- Gate: the promotion gate becomes real for adapters - candidate must beat or
  match incumbent qwen3-14b within `XTRAIN_GATE_EPSILON`, serving regression
  under `XTRAIN_SERVING_REGRESSION_BOUND_PCT`.

## Section C - QLoRA on node-b (Phase 1)

- Isolated venv on node-b per the ADR: `/home/x-nch/xnch-train-qlora/.venv`
  (transformers, peft, trl, bitsandbytes, accelerate). Nothing installed into
  the staffd or llm-stack environments.
- Exclusive GPU window: a guard refuses to start when GPU memory used is above
  a threshold; llm-stack is paused for the run and restarted after.
- Config: qwen3-14b 4-bit NF4, LoRA r=16 alpha=32 on attention+MLP projections,
  seq len 2048, micro-batch 1-2 with grad accumulation, gradient checkpointing,
  paged AdamW.
- Flow: scrubbed dataset JSONL (Mac) -> node-b -> train -> adapter -> eval via
  llama-server `--lora` against the suite -> gate report -> HITL approval ->
  keep serving with the adapter (rollback = drop the flag).

## Cross-cutting

- Security: traces contain real email/calendar content; they never leave the
  Mac unscrubbed. Manifests stay HMAC-signed with `XTRAIN_PSEUDONYMIZE_SECRET`.
- Testing: staffd pytest for capture/export; xnch-train unit tests for the new
  extractor and metrics; a 1-step offline training smoke before the first real
  run.
- Milestones: A is useful alone (debuggable, exportable history); B makes
  changes measurable; C runs only when data volume justifies it.

## Open questions (resolve during implementation)

- How much historical job data exists to bootstrap the first dataset?
- Do draft revisions on disk give usable correction pairs?
- Where exactly in the agent loop the router hook captures tool-call turns.
