# Executive Summary

**Project:** xnch-llm — LLM stack orchestrator for the RTX 3090 box (Node B)
**Location:** `~/xnchSystems/llm-stack/` (developed on the Mac, deployed to Node B)
**Status:** Deployed and verified on Node B · 50 tests passing · ruff + mypy strict clean
**Date:** 2026-12-08

## What was built

A single daemon (`xnch-llmd`) that owns every llama.cpp model-server process on the RTX 3090 and
enforces a strict VRAM budget across six predefined stack profiles. Three thin clients sit on
top: a REST API, the `xnch-llm` CLI, and a Gradio UI. All state lives in the daemon (SQLite), so
the UI can restart without dropping models.

| Layer | Delivered |
|---|---|
| Orchestrator | Stack activate/deactivate, diff-based switching, VRAM guard (3 GB reserve), mutex + generative-model limits, idle reaper, rollback on failed switches |
| Process manager | llama-server lifecycle (start/health/stop, SIGTERM → SIGKILL), log capture, port-collision protection, only daemon-owned PIDs are ever signalled |
| Interfaces | REST (chat/security/webui/media/status/stacks/models/events/sessions), `xnch-llm` CLI, Gradio 5-tab UI |
| State | SQLite: model status, active stack, event log, chat sessions |
| Integrations | RAG via the `ragd` service (`POST /search`, verified live); diffusers media worker (code complete, auto-enabled when torch/diffusers are present) |
| Config | 10-model registry, 6 stack profiles, constraints, settings as YAML |

## Key decisions

- **Daemon + thin clients** over a monolith or Docker Compose: one owner of VRAM, headless-capable,
  UI restarts don't drop models.
- **Six stacks** (all-in-one, max-security, reasoning, media, webui-dev, agentic) per the final
  planning docs, reconciled from a set of conflicting drafts.
- **UI-TARS removed** at the user's request; freed headroom went to Security 32K (Stack 1) and
  Ornith 32K (Stack 2). The mutex mechanism remains configurable.
- **Fixed per-model ports** (8080–8084) instead of the drafts' port reuse.
- **RAG and media generation stay external seams** (ragd HTTP, diffusers worker) rather than
  being baked into the orchestrator.
- **Real llama.cpp flags only** (`--cache-type-k/v`, `-b`, `--parallel`, YaRN options); the drafts'
  shorthand (`-kvq`, `-cram`) was normalized.

## Verified on Node B (RTX 3090, 48 GB RAM)

- llama.cpp built with CUDA inside the project (CUDA 12.0); inference proven on the GPU.
- 39 GB of GGUFs downloaded: Ornith-1.5-9B, Qwen2.5-7B-abliterated, Qwen3-14B, Qwen2.5-Coder-14B.
- End-to-end: daemon → llama-server → Ornith on GPU → correct chat answer → clean unload.
- RAG: `use_rag` returned real sources with citations from ragd; a down ragd degrades to a
  warning instead of failing the request.
- Daemon runs under systemd on `127.0.0.1:8765`; the Mac reaches it via SSH tunnel, and the
  Gradio UI was verified from the Mac (HTTP 200).

## Not yet in place

- **STT/TTS**: Kokoro and Whisper-tiny are registry entries only; no audio endpoints or UI yet.
- **Media generation weights**: torch/diffusers are installing on Node B; Flux/Wan weights are
  not downloaded, so `/media/*` still returns 501 until they are.
- **RAG ingestion UI**: ingestion stays in the separate ragd project.

## Next steps

1. Finish torch/diffusers install on Node B and download Flux/Wan weights; restart the daemon.
2. Implement the audio pipeline (Kokoro TTS + Whisper STT) if wanted.
3. Add Gradio auth for LAN exposure if the daemon is ever bound beyond localhost.
