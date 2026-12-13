# LLM Stack Orchestrator — Design Spec

**Date:** 2026-12-08
**Status:** Approved (user: "start")
**Hardware target:** Linux box with NVIDIA RTX 3090 (24 GB VRAM, ~22 GB usable), 48 GB CPU RAM
**Developed on:** macOS (no GPU) → deployed to Node B
**Project location:** `~/xnchSystems/llm-stack/`

---

## 1. Goal

One daemon (`xnch-llmd`) that owns every model-server process on the RTX 3090 and enforces the
VRAM budget across six predefined "stacks" (profiles). Three thin clients sit on top: a REST API,
the `xnch-llm` CLI, and a Gradio 6-tab UI. All state lives in the daemon so the UI can restart
without dropping models.

## 2. Non-goals (pass 1)

| Excluded | Reason / seam |
|---|---|
| RAG (pgvector, embeddings, ingestion) | Being built in a different session. Chat endpoint stays plain; no `/rag/*` routes. |
| Media generation (Flux / Wan2.1 via diffusers) | `media_worker.py` is an interface stub; `/media/*` returns 501. |
| Audio (Kokoro TTS / Whisper STT) | Deferred with the media worker; CPU models stay in the registry as `kind: cpu`. |
| Agentic runtime for Stack 6 | Stack 6 only defines the server config (main 64K + 4 agent slots); agents run externally against it. |
| Model downloads from the orchestrator | Weights are downloaded directly on Node B (deploy script, `huggingface-cli`). Config holds paths only. |
| Multi-host scheduling | Single host, single GPU. |

## 3. Constraints

- Usable VRAM 22 GB; 3 GB headroom reserve → 19 GB budget for weights + KV + overhead.
- **UI-TARS and Wan2.1-T2V-14B must never be resident simultaneously** (enforced as a mutex rule).
- Only one generative model loaded at a time.
- The daemon is the single owner of model processes; clients never spawn models.
- Development happens on a Mac with no GPU: VRAM must come from a provider abstraction with a
  fake implementation, and `llama-server` must be fakable for tests.

## 4. Model registry

Each model gets a **fixed port** (deliberate change from the source docs, which reused 8080 per
stack — fixed ports are unambiguous and stacks are mutually exclusive anyway).

| Name | Model | Kind | Port | Weight file |
|---|---|---|---|---|
| `ornith` | Ornith-1.5-9B Q4_K_M | llama | 8080 | `Ornith-1.5-9B-Q4_K_M.gguf` |
| `uitars` | UI-TARS-1.5-7B Q4_K_M + mmproj | llama (VLM) | 8081 | `UI-TARS-1.5-7B-Q4_K_M.gguf` |
| `security` | Qwen2.5-7B-Instruct-abliterated Q4_K_M | llama | 8082 | `Qwen2.5-7B-Instruct-abliterated-Q4_K_M.gguf` |
| `qwen3-14b` | Qwen3-14B Q4_K_M | llama | 8083 | `Qwen3-14B-Q4_K_M.gguf` |
| `coder-14b` | Qwen2.5-Coder-14B-Instruct Q4_K_M | llama | 8084 | `Qwen2.5-Coder-14B-Instruct-Q4_K_M.gguf` |
| `kokoro` | Kokoro-82M (TTS) | cpu | — | — |
| `whisper-tiny` | Whisper-tiny (STT) | cpu | — | — |
| `flux-schnell` | Flux.1-schnell NF4 | diffusers | — | HF id |
| `wan21-14b` | Wan2.1-T2V-14B NF4 | diffusers | — | HF id |
| `wan21-1.3b` | Wan2.1-T2V-1.3B NF4 | diffusers | — | HF id |

Paths are placeholders in `config/models.yaml`, filled in on Node B at deploy time.

llama.cpp flags are built from explicit fields plus `extra_args`; only real llama-server flags are
used (`-m`, `--mmproj`, `-c`, `-ngl`, `--cache-type-k/v`, `-b`, `--port`, `--parallel`,
`--rope-scaling`, `--rope-scale`, `--yarn-orig-ctx`). The docs' shorthand (`-kvq`, `-cram`) is
normalized to the real flags.

## 5. Stack definitions (6 stacks, final)

| Stack | Users | Models (ctx) |
|---|---|---|
| 1 all-in-one | 2 | ornith 64K · uitars 8K · security 8K |
| 2 max-security | 1 | security 128K · uitars 8K · ornith 16K |
| 3 reasoning | 1 | qwen3-14b 128K |
| 4 media | 1 | ornith 16K resident; uitars / flux-schnell / wan21-14b / wan21-1.3b load-unload one at a time |
| 5 webui-dev | 1 | coder-14b 128K |
| 6 agentic | 1 | coder-14b: main 64K + 4 agents × 8K |

**Stack 6 server math:** llama.cpp allocates equal slots when `--parallel N` is set. The server is
launched with `-c 98304 --parallel 5` (96K total KV ≈ 64K + 4×8K); the main session ≤64K and each
agent ≤8K are enforced client-side. The spec's intent (one model, five logical contexts) is
preserved without pretending llama.cpp supports unequal slots.

## 6. Architecture

```
┌────────────┐  ┌────────────┐  ┌────────────┐
│ xnch-llm   │  │ Gradio UI  │  │ REST users │
│ (CLI)      │  │ (7860)     │  │            │
└─────┬──────┘  └─────┬──────┘  └─────┬──────┘
      └───────────────┼───────────────┘
                      ▼
              ┌───────────────┐
              │ xnch-llmd     │  FastAPI daemon (127.0.0.1:8765)
              │               │  orchestrator · constraints · vram
              │               │  process manager · SQLite state
              └───────┬───────┘
        ┌─────────────┼─────────────┬──────────────┐
        ▼             ▼             ▼              ▼
  llama-server   llama-server  llama-server   media worker
  (8080 ornith)  (8081 uitars) (8082 security) (stub, diffusers)
        …
```

All clients talk to the daemon over HTTP; nothing else is shared.

## 7. Package layout

```
llm-stack/
  pyproject.toml                # name: xnch-llm, script: xnch-llm; requires-python >=3.11
  config/
    models.yaml                 # model registry
    constraints.yaml            # mutex rules, max concurrent gen models
    settings.yaml               # daemon host/port, data dir, auth, reserve GB, timeouts
    stacks/stack1.yaml … stack6.yaml
  src/xnch_llm/
    config.py                   # Pydantic models + YAML loading/validation
    errors.py                   # error taxonomy (StrEnum codes + exceptions)
    daemon/
      app.py                    # FastAPI routes, auth middleware
      orchestrator.py           # stack state machine (activate/deactivate/load/unload)
      process_manager.py        # llama-server subprocess lifecycle + flag builder
      media_worker.py           # MediaWorker protocol + StubMediaWorker
      vram.py                   # VramProvider protocol, NvidiaSmiProvider, FakeProvider
      constraints.py            # mutex evaluation
      state.py                  # SQLite: model_status, sessions, events
    clients/rest.py             # httpx client shared by CLI and UI
    cli/main.py                 # typer app
    ui/app.py                   # Gradio Blocks client
  tests/
    fakes/llama-server          # fake executable (Python) for tests
    conftest.py test_config.py test_process_manager.py test_constraints.py
    test_vram.py test_orchestrator.py test_api.py test_cli.py test_state.py
  scripts/
    install.sh                  # venv + deps on Node B
    download_models.sh          # GGUF downloads on Node B
    xnch-llmd.service           # systemd unit
```

Conventions follow the xnchSystems monorepo: relative imports inside the package, Pydantic
models, `StrEnum` for enums, lowercase generic annotations, pytest with `asyncio_mode=auto`.

## 8. Configuration schema

`models.yaml`:
```yaml
models:
  ornith:
    kind: llama
    path: /opt/llm-stack/models/Ornith-1.5-9B-Q4_K_M.gguf
    port: 8080
    max_ctx: 131072
    default_ctx: 65536
    ngl: 99
    kv_mb_per_token: 0.036       # for VRAM estimates (q4_0)
    extra_args: ["--cache-type-k", "q4_0", "--cache-type-v", "q4_0", "-b", "512"]
  uitars:
    kind: llama
    path: /opt/llm-stack/models/UI-TARS-1.5-7B-Q4_K_M.gguf
    mmproj: /opt/llm-stack/models/UI-TARS-1.5-7B-mmproj.gguf
    port: 8081
    max_ctx: 32768
    default_ctx: 8192
    ngl: 99
    kv_mb_per_token: 0.014
```

`stacks/stack4.yaml`:
```yaml
id: 4
name: media
users: 1
models:
  - {name: ornith, ctx: 16384, resident: true}
  - {name: uitars, ctx: 8192, idle_timeout_s: 600}
  - {name: flux-schnell}
  - {name: wan21-14b}
```

`constraints.yaml`:
```yaml
mutex:
  - [uitars, wan21-14b]
max_concurrent_gen: 1
```

`settings.yaml`:
```yaml
daemon: {host: 127.0.0.1, port: 8765}
data_dir: ~/.xnch/data/llm-stack
auth: {enabled: false, username: xnch, password: ""}
vram_reserve_gb: 3
health_timeout_s: 180
stop_timeout_s: 10
```

**Validation rules:** model names unique; ports unique and 1024–65535; stack references exist;
stack ctx ≤ model `max_ctx`; mutex members exist; diffusers models have no port; `resident: true`
models are in every stack that references them consistently.

## 9. Daemon core

### 9.1 Orchestrator state machine

States: `INACTIVE → SWITCHING(stack_id) → ACTIVE(stack_id) → SWITCHING …`

`activate(stack_id, force=False)` under a single `asyncio.Lock`:

1. Build the plan: `stop = running − target`, `start = target − running`, `keep = running ∩ target`.
2. Constraint check on `keep ∪ start`; a mutex violation is resolved by adding the conflicting
   running model to `stop` (logged), or rejected if both are in `start`.
3. Stop models in reverse dependency order (gen models first), wait for exit.
4. Poll the VRAM provider until freed memory covers the next start, or timeout.
5. Start each target model with flags derived from spec + stack override; health-check each.
6. Persist `active_stack`, per-model status, and events at every transition.
7. On failure: stop whatever started, attempt to restore the previous running set, record a
   `switch_failed` event, return an error describing what was rolled back.

`deactivate()` stops everything (except `kind: cpu`). `load_model(name)` / `unload_model(name)`
perform the same VRAM guard and constraint check for a single model (used by the Settings tab and
Stack 4 media switching). The idle reaper unloads non-resident models after `idle_timeout_s`.

### 9.2 Process manager

- Pure function `build_flags(spec, ctx, parallel=1) -> list[str]` (unit-tested exactly).
- Spawn with `start_new_session=True`; record PID, port, start time.
- Health: `GET http://127.0.0.1:{port}/health` until 200 or `health_timeout_s`.
- Stop: SIGTERM to the process group → wait `stop_timeout_s` → SIGKILL. Only PIDs this daemon
  spawned are ever signalled.
- stdout/stderr → `{data_dir}/logs/{model}.log`; the last 50 lines are kept for error reporting.
- Port already bound → `PortInUse` error (never kills the foreign process).

### 9.3 VRAM

```python
class VramProvider(Protocol):
    def snapshot(self) -> VramSnapshot:  # total_mb, used_mb, free_mb, processes
```
- `NvidiaSmiProvider`: parses `nvidia-smi --query-gpu=…` and `--query-compute-apps=…`.
- `FakeProvider`: programmable snapshots for the Mac and tests.
- Estimated VRAM per model = weights (from config `weight_mb`) + `kv_mb_per_token × ctx`.
- Start guard: `free_mb ≥ estimate_mb + reserve_mb`, else `VramInsufficient` unless `force`.

### 9.4 Constraints

```python
def violations(running: set[str], starting: set[str], rules: list[set[str]]) -> list[...]
```
Symmetric pairs (`uitars` × `wan21-14b`), plus `max_concurrent_gen` for `kind: diffusers`.

### 9.5 State (SQLite)

`{data_dir}/state.db`:

| Table | Columns |
|---|---|
| `model_status` | name PK, state, pid, port, ctx, started_at, last_used |
| `sessions` | id PK, title, created_at, last_activity; `messages(id, session_id, role, content, created_at)` |
| `events` | id PK autoincrement, ts, kind, model, detail (JSON) |

The process table is reconciled with reality at daemon startup (stale PIDs → `unknown`).

## 10. REST API

| Method & path | Request | Response |
|---|---|---|
| `GET /health` | — | `{"status": "ok"}` |
| `GET /status` | — | active stack, reserve, VRAM actual + per-model estimate, model states |
| `GET /stacks` | — | stack definitions + active id |
| `POST /stacks/{id}/activate?force=` | — | plan executed, final status |
| `POST /stacks/deactivate` | — | status |
| `POST /models/{name}/load` · `/unload` | — | model status |
| `GET /models` | — | registry + states |
| `POST /chat` | `{messages, model?, ctx?, session_id?, stream?}` | SSE passthrough (`stream=true`) or `{content, model, usage}` |
| `POST /computer-use` | `{image_b64, task, auto_load?}` | `{action, reasoning, raw}` from uitars |
| `POST /security` | `{query, code?, auto_load?}` | `{content, model}` |
| `POST /webui` | `{prompt, framework, component, auto_load?}` | `{code, language, model}` |
| `POST /media/image` · `/media/video` | prompt, steps | **501** `{"error": "media worker not installed"}` |
| `GET /sessions/{id}` | — | session + messages |
| `GET /events?since=` | — | event list |

Error mapping: `ConfigError` 400 · `ModelNotLoaded` 409 · `ConstraintViolation` 409 ·
`ModelNotFound` 404 · `VramInsufficient` 507 · `ModelLoadFailed` 500 · `PortInUse` 409.
Optional HTTP basic auth (all routes except `/health`) when `auth.enabled`.

`auto_load: true` lets the orchestrator load the required model (constraints + VRAM guard apply)
before proxying; otherwise an unloaded model yields 409 with the stack that provides it.

## 11. CLI (`xnch-llm`)

```
xnch-llm serve [--host H] [--port P]        # run the daemon
xnch-llm ui [--daemon-url URL]              # launch Gradio
xnch-llm stack list | status | activate N [--force] | off
xnch-llm model list | load NAME | unload NAME
xnch-llm vram
xnch-llm chat "msg" [--stack N] [--model M] [--ctx N] [--stream]
xnch-llm computer-use IMAGE "task"
xnch-llm security "query" [--file F]
xnch-llm webui "desc" --framework F --component C
xnch-llm events [--follow]
```
All commands except `serve`/`ui` are REST clients of `XNCH_LLM_URL`
(default `http://127.0.0.1:8765`). Exit codes: 0 ok, 1 error, 2 usage.

## 12. Gradio UI

Six tabs, all thin REST calls: **Chat** (stack/model selector, ctx slider, streamed chatbot) ·
**Computer Use** (screenshot upload, task, JSON action) · **Security** (query + file upload) ·
**Media Gen** (load/unload buttons, status shows "worker not installed" in pass 1) ·
**WebUI Dev** (framework/component dropdowns, `gr.Code` output) ·
**Settings** (stack cards with Activate/Deactivate, model table, VRAM panel, event log).
Served on 7860, optional basic auth mirroring the daemon setting.

## 13. Testing strategy

Everything runs on the Mac without a GPU:

- `tests/fakes/llama-server`: Python executable that parses `--port`, serves `/health` and a
  canned SSE `/v1/chat/completions`, and exits cleanly on SIGTERM.
- Unit tests: config validation (duplicate ports, unknown stack refs, ctx over max), exact flag
  building, constraint evaluation, nvidia-smi output parsing, state round-trips.
- Integration tests: real subprocesses of the fake server through the process manager and
  orchestrator (activate stack, switch stacks, idempotent re-activate, rollback on health
  failure, stop-timeout → SIGKILL).
- API tests via FastAPI `TestClient` against a daemon wired with fakes.
- CLI tests via typer's runner against a test daemon or `httpx.MockTransport`.
- Quality gates: `ruff check`, `ruff format --check`, `mypy src/`, `pytest`.

## 14. Deployment to Node B (later)

1. `rsync` the repo to Node B.
2. Build llama.cpp with CUDA; install the binary as `llama-server` on `PATH`.
3. `scripts/install.sh`: venv + `pip install -e .[ui]`.
4. `scripts/download_models.sh`: fetch the GGUFs from Hugging Face into `/opt/llm-stack/models/`
   (paths then updated in `config/models.yaml`).
5. `systemctl enable --now xnch-llmd`; UI reachable from the Mac over LAN.

## 15. Resolved decisions

| Question | Decision |
|---|---|
| Implementation location | `~/xnchSystems/llm-stack/`, built on the Mac, deployed later |
| First-pass scope | Core orchestration: 6 stacks, process manager, VRAM, Gradio, CLI, REST |
| Stack set | 6-stack final version |
| Model weights | Configurable paths; downloads happen on Node B |
| Interfaces | CLI + Gradio + REST |
| Architecture | Daemon (`xnch-llmd`) + thin clients |
| RAG | Out of scope (separate session) |
