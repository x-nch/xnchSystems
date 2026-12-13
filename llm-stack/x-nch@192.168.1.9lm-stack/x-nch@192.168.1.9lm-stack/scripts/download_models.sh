#!/usr/bin/env bash
set -euo pipefail
# Downloads the GGUF weights directly on Node B. Adjust HF repos to the final ones.
MODELS_DIR="${MODELS_DIR:-/opt/llm-stack/models}"
mkdir -p "$MODELS_DIR"
pip install --upgrade 'huggingface_hub[cli]'

hf download bartowski/Ornith-1.5-9B-GGUF \
  --include '*Q4_K_M.gguf' --local-dir "$MODELS_DIR"
hf download Mungert/UI-TARS-1.5-7B-GGUF \
  --include '*Q4_K_M.gguf' --include '*mmproj*.gguf' --local-dir "$MODELS_DIR"
hf download mradermacher/Qwen2.5-7B-Instruct-abliterated-i1-GGUF \
  --include '*Q4_K_M.gguf' --local-dir "$MODELS_DIR"
hf download bartowski/Qwen3-14B-GGUF \
  --include '*Q4_K_M.gguf' --local-dir "$MODELS_DIR"
hf download Qwen/Qwen2.5-Coder-14B-Instruct-GGUF \
  --include '*q4_k_m*.gguf' --local-dir "$MODELS_DIR"
echo "Done. Update config/models.yaml paths to match $MODELS_DIR."
