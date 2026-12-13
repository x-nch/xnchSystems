# xnch-llm

LLM stack orchestrator for the RTX 3090 box (Node B). A daemon (`xnch-llmd`) owns every
llama.cpp model-server process and enforces a VRAM budget across six stack profiles; the
`xnch-llm` CLI, a REST API, and a Gradio UI are thin clients.

| Stack | Users | Models | Use case |
|-------|-------|--------|----------|
| 1 | 2 | Ornith 64K + UI-TARS 8K + Security 8K | All-in-one chat + GUI + security |
| 2 | 1 | Security 128K + UI-TARS 8K + Ornith 16K | Max security context |
| 3 | 1 | Qwen3-14B 128K | Dedicated reasoning |
| 4 | 1 | Ornith 16K + one of UI-TARS/Flux/Wan at a time | Chat + media generation |
| 5 | 1 | Qwen2.5-Coder-14B 128K | WebUI development |
| 6 | 1 | Qwen2.5-Coder-14B 96K, 5 slots | Agentic (main 64K + 4 agents x 8K) |

Design spec: `docs/superpowers/specs/2026-12-08-llm-stack-orchestrator-design.md`
Implementation plan: `docs/superpowers/plans/2026-12-08-llm-stack-orchestrator.md`

## Development (macOS, no GPU)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e '.[dev,ui]'
pytest
```

Tests use a fake `llama-server` (`tests/fakes/llama-server`) and a fake VRAM provider, so the
whole daemon is exercisable without a GPU.

## Run locally

```bash
xnch-llm serve          # daemon on 127.0.0.1:8765
xnch-llm ui             # Gradio on 127.0.0.1:7860
xnch-llm stack activate 1
xnch-llm vram
```

## Deploy to Node B

1. `rsync` this directory to Node B (e.g. `/opt/llm-stack`).
2. Build llama.cpp with CUDA and put `llama-server` on `PATH`.
3. `scripts/install.sh` (venv + editable install).
4. `scripts/download_models.sh` (downloads GGUFs into `/opt/llm-stack/models`), then update
   `config/models.yaml` paths.
5. Install `scripts/xnch-llmd.service`, `systemctl enable --now xnch-llmd`.
6. Access the UI from the Mac over the LAN.

RAG is out of scope for this project (built in a separate session), and media generation is a
stub until the diffusers worker lands.
