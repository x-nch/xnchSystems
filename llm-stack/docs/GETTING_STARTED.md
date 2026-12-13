# Getting Started

This guide gets you from zero to a running stack, either for development on the Mac or daily use
against Node B.

## 1. Requirements

| Where | Needs |
|---|---|
| Mac (dev) | Python ≥ 3.11, no GPU required |
| Node B (runtime) | RTX 3090, 48 GB RAM, CUDA toolkit, cmake/g++ (llama.cpp build), systemd |

## 2. Local development (Mac)

```bash
cd ~/xnchSystems/llm-stack
python3 -m venv .venv && source .venv/bin/activate
pip install -e '.[dev,ui]'
pytest                    # 50 tests, no GPU needed
ruff check . && mypy src/
```

Tests use a fake `llama-server` (`tests/fakes/llama-server`) and a fake VRAM provider, so the
whole daemon is exercisable without a GPU.

## 3. Using the deployed daemon (Node B)

The daemon runs under systemd on Node B at `127.0.0.1:8765`. From the Mac, open a tunnel:

```bash
ssh -f -N -L 8765:127.0.0.1:8765 node-b
```

Then use the CLI (`XNCH_LLM_URL` defaults to `http://127.0.0.1:8765`):

```bash
xnch-llm stack list                # all stack profiles
xnch-llm stack status              # active stack, models, VRAM
xnch-llm stack activate 1          # start Stack 1 (all-in-one)
xnch-llm vram                     # VRAM actual + estimates
xnch-llm chat "hello" --model ornith --rag
xnch-llm security "check this for SQL injection" --file app.py
xnch-llm webui "dark dashboard with a data table" --framework react --component dashboard
xnch-llm events                   # daemon event log
xnch-llm stack off                # stop every model
```

The Gradio UI:

```bash
xnch-llm ui --daemon-url http://127.0.0.1:8765   # http://127.0.0.1:7860
```

## 4. Stack profiles

| Stack | Users | Models |
|---|---|---|
| 1 all-in-one | 2 | Ornith 64K + Security 32K |
| 2 max-security | 1 | Security 128K + Ornith 32K |
| 3 reasoning | 1 | Qwen3-14B 128K |
| 4 media | 1 | Ornith 16K + Flux/Wan load-unload |
| 5 webui-dev | 1 | Coder-14B 128K |
| 6 agentic | 1 | Coder-14B 96K, 5 slots (main 64K + 4 agents × 8K) |

Only one stack is active at a time; switching is transactional and idempotent. A start is
refused when `free VRAM < estimate + 3 GB reserve` unless forced (`--force` / `?force=true`).

## 5. REST API quick reference

```bash
curl http://127.0.0.1:8765/status
curl -X POST http://127.0.0.1:8765/stacks/1/activate
curl -X POST http://127.0.0.1:8765/chat -H 'content-type: application/json' \
  -d '{"messages":[{"role":"user","content":"hi"}],"model":"ornith","use_rag":true}'
```

Full endpoint list: `docs/superpowers/specs/2026-12-08-llm-stack-orchestrator-design.md` §10.

## 6. Configuration

| File | Purpose |
|---|---|
| `config/models.yaml` | Model registry: GGUF paths, ports, context limits, KV math |
| `config/stacks/stack1.yaml … stack6.yaml` | Stack profiles (models, contexts, residency, idle timeouts) |
| `config/constraints.yaml` | Mutex pairs, max concurrent generative models |
| `config/settings.yaml` | Daemon host/port, data dir, llama-server path, auth, reserve, timeouts, ragd URL |

The deployed Node B config already points at the real GGUF paths under
`/home/x-nch/llm-stack/models` and the CUDA `llama-server` binary under
`vendor/llama.cpp/build/bin/`.

State and logs live in `~/.xnch/data/llm-stack/` (`state.db`, `logs/`, `media/`).

## 7. Redeploying

```bash
rsync -a --exclude .venv --exclude vendor --exclude models ./ node-b:/home/x-nch/llm-stack/
ssh node-b 'sudo systemctl restart xnch-llmd'
```

Model weights stay on Node B (never synced from the Mac). Download new GGUFs with
`scripts/download_models.sh` on Node B, then update `config/models.yaml`.

## 8. Troubleshooting

| Symptom | Fix |
|---|---|
| `port already in use` | Another process owns the port; the daemon refuses to kill it. Check `ss -ltnp` on Node B. |
| `vram insufficient` | Unload other models/stacks, lower context, or force after checking `xnch-llm vram`. |
| `model failed health check` | Read the model log tail in the error, or `~/.xnch/data/llm-stack/logs/<model>.log`. |
| `/media/*` returns 501 | The diffusers worker isn't active (torch/diffusers missing or weights not downloaded). |
| RAG warning | ragd is down or unreachable; the chat still answers without context. |
| UI can't reach daemon | The SSH tunnel isn't up, or `--daemon-url` points at the wrong port. |
