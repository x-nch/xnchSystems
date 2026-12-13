# xnch-llm

LLM stack orchestrator for the RTX 3090 box (Node B). A daemon (`xnch-llmd`) owns every
llama.cpp model-server process and enforces a VRAM budget across six stack profiles; the
`xnch-llm` CLI, a REST API, and a Gradio UI are thin clients.

| Stack | Users | Models | Use case |
|-------|-------|--------|----------|
| 1 | 2 | Ornith 64K + Security 32K | All-in-one chat + security |
| 2 | 1 | Security 128K + Ornith 32K | Max security context |
| 3 | 1 | Qwen3-14B 128K | Dedicated reasoning |
| 4 | 1 | Ornith 16K + one gen model (Flux/Wan) at a time | Chat + media generation |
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

Deployed at `/home/x-nch/llm-stack` on Node B (RTX 3090, CUDA 12.0):

1. `rsync` this directory to Node B (excluding `.venv`, caches).
2. llama.cpp is built from upstream inside the project (never touches other checkouts):
   `vendor/llama.cpp` with `-DGGML_CUDA=ON`; binary at
   `vendor/llama.cpp/build/bin/llama-server`.
3. `.venv` via `scripts/install.sh` (editable install with the `ui` extra).
4. Models live in `/home/x-nch/llm-stack/models` (downloaded by `scripts/download_models.sh`
   directly on Node B); `config/models.yaml` paths point there.
5. `xnch-llmd.service` installed as a systemd unit (`systemctl enable --now xnch-llmd`),
   daemon on `127.0.0.1:8765`.

The daemon binds localhost only. From the Mac, open a tunnel and run the UI locally:

```bash
ssh -f -N -L 8765:127.0.0.1:8765 <node-b>
xnch-llm ui --daemon-url http://127.0.0.1:8765     # Gradio at http://127.0.0.1:7860
```

RAG is provided by the separate `ragd` service on Node B (`POST /search`); the daemon reaches
it via `settings.rag.base_url` and `/chat` accepts `use_rag`. Media generation (Flux/Wan) runs
through the diffusers media worker when `torch`/`diffusers` are installed on the GPU box.
