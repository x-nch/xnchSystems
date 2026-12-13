# xnch-core Local LLM Inference Setup
> Local AI inference stack for OpenCode on RTX 3090 (24GB VRAM)

---

## System Overview

```
OpenCode (TUI) → vLLM inference server → Qwen2.5-Coder model → RTX 3090
```

**Host:** xnch-core  
**GPU:** NVIDIA RTX 3090 (24GB VRAM)  
**Backend:** vLLM 0.19.0  
**Models:** Qwen2.5-Coder series (AWQ quantized)  
**Interface:** OpenCode (terminal AI coding assistant)

---

## Models

| Role | Model | VRAM | Port | Status |
|---|---|---|---|---|
| Fast | Qwen2.5-Coder-7B-Instruct-AWQ | ~6GB | 8000 | ✅ Running |
| Quality | Qwen2.5-Coder-32B-Instruct-AWQ | ~20GB | 8001 | ⚠️ Tokenizer fix needed |

> **Note:** Both models cannot run simultaneously on a single 24GB card. Stop one before starting the other.

Model paths:
```
~/models/Qwen2.5-Coder-7B-Instruct-AWQ/
~/models/Qwen2.5-Coder-32B-Instruct-AWQ/
```

---

## Serve Commands

### Fast Model (7B) — Port 8000
```bash
vllm serve ~/models/Qwen2.5-Coder-7B-Instruct-AWQ \
  --served-model-name qwen-fast \
  --host 0.0.0.0 --port 8000 \
  --max-model-len 32768 \
  --gpu-memory-utilization 0.4 \
  --quantization awq \
  --enable-auto-tool-choice \
  --tool-call-parser qwen3_xml
```

### Quality Model (32B) — Port 8001
```bash
vllm serve ~/models/Qwen2.5-Coder-32B-Instruct-AWQ \
  --served-model-name qwen-quality \
  --host 0.0.0.0 --port 8001 \
  --max-model-len 32768 \
  --gpu-memory-utilization 0.85 \
  --quantization awq \
  --enable-auto-tool-choice \
  --tool-call-parser qwen3_xml
```

> **Tip:** Use `awq_marlin` instead of `awq` for faster inference (vLLM recommends this for Marlin-compatible GPUs):
> ```bash
> --quantization awq_marlin
> ```

---

## OpenCode Configuration

**File:** `~/.config/opencode/opencode.json`

```json
{
  "$schema": "https://opencode.ai/config.json",
  "provider": {
    "vllm-fast": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "vLLM Fast (7B)",
      "options": { "baseURL": "http://localhost:8000/v1" },
      "models": {
        "qwen-fast": {
          "name": "Qwen2.5-Coder-7B (Fast)",
          "limit": {
            "context": 32768,
            "output": 8192
          }
        }
      }
    },
    "vllm-quality": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "vLLM Quality (32B)",
      "options": { "baseURL": "http://localhost:8001/v1" },
      "models": {
        "qwen-quality": {
          "name": "Qwen2.5-Coder-32B (Quality)",
          "limit": {
            "context": 32768,
            "output": 8192
          }
        }
      }
    }
  },
  "model": "vllm-quality/qwen-quality",
  "small_model": "vllm-fast/qwen-fast"
}
```

Switch models inside OpenCode: `/models`

---

## Known Issues & Fixes

### 1. max_model_len override error
**Error:** `User-specified max_model_len (65536) is greater than derived max_model_len (32768)`  
**Fix:** Use `--max-model-len 32768` (model's actual max position embeddings)

### 2. KV cache OOM
**Error:** `No available memory for the cache blocks`  
**Fix:** Increase `--gpu-memory-utilization` (used 0.4 for 7B, 0.85 for 32B)

### 3. OpenCode hardcodes max_tokens=32000
**Error:** `max_tokens=32000 cannot be greater than max_total_tokens=16384`  
**Fix:** Set `limit.output: 8192` in OpenCode model config — known upstream bug in OpenCode for custom providers

### 4. Tool calls printed as raw JSON, not executed
**Symptom:** Model outputs `{"name": "write", "arguments": {...}}` as text  
**Cause:** Tool call parser mismatch — Qwen2.5-Coder uses XML-style tool calls  
**Fix:** `--tool-call-parser qwen3_xml`  
**Status:** ⚠️ Tool calling still unreliable on 7B model — 32B expected to improve this

### 5. 32B tokenizer missing
**Error:** `TypeError: expected str, bytes or os.PathLike object, not NoneType`  
**Cause:** `vocab.json` / tokenizer files not copied during rsync from Mac  
**Fix:**
```bash
huggingface-cli download Qwen/Qwen2.5-Coder-32B-Instruct-AWQ \
  --include "*.json" "*.txt" "tokenizer*" \
  --local-dir ~/models/Qwen2.5-Coder-32B-Instruct-AWQ
```

---

## GPU Monitoring

```bash
# Best for inference monitoring (shows per-process VRAM + bandwidth)
nvtop

# Quick VRAM check
watch -n 1 nvidia-smi

# Compact per-GPU stats
gpustat -i 1        # pip install gpustat

# Most detailed (VRAM per process + memory bandwidth)
nvitop               # pip install nvitop
```

---

## Verify vLLM Endpoint

```bash
# Check models loaded
curl http://localhost:8000/v1/models | jq '.data[].id'

# Test tool calling (should return tool_calls array, not raw content)
curl -s http://localhost:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "qwen-fast",
    "messages": [{"role": "user", "content": "Write hello world to /tmp/test.txt"}],
    "tools": [{
      "type": "function",
      "function": {
        "name": "write_file",
        "description": "Write content to a file",
        "parameters": {
          "type": "object",
          "properties": {
            "path": {"type": "string"},
            "content": {"type": "string"}
          },
          "required": ["path", "content"]
        }
      }
    }],
    "tool_choice": "auto"
  }' | jq '.choices[0].message'
```

**Pass:** `tool_calls: [{...}]` populated, `content: null`  
**Fail:** `tool_calls: []`, tool call appears in `content` as raw XML/JSON

---

## Current Progress

- [x] vLLM installed and running
- [x] Qwen2.5-Coder-7B-Instruct-AWQ downloaded and serving
- [x] OpenCode connected to local vLLM endpoint
- [x] Context window and output token limits configured
- [x] GPU monitoring tools installed
- [x] Qwen2.5-Coder-32B-Instruct-AWQ model weights copied from Mac
- [ ] Fix 32B tokenizer missing files
- [ ] Verify 32B model serves correctly on port 8001
- [ ] Validate tool calling works on 32B model
- [ ] Run full agentic test suite (code gen, multi-turn, file editing)
- [ ] Set up systemd services for auto-start on boot

---

## Future Scope

### Short Term
- Fix and validate 32B model serving
- Benchmark tool calling reliability: 7B vs 32B
- Create shell switcher script to swap between fast/quality models
- Systemd unit files for vLLM auto-start

### Medium Term
- Add **Qwen2.5-Coder-14B-Instruct-AWQ** as a mid-tier option if 7B tool calling remains unreliable
- Integrate with **Nexi** project — use local inference for Nexi's reasoning and memory pipeline
- Expose vLLM endpoints to the home lab cluster (k3s) via MetalLB for shared access by Raju and Rahul

### Long Term
- Route OpenCode → **XNCH gateway** → vLLM for model-agnostic control, logging, and prompt injection
- Add KubeRay-based inference on the 3-node home lab cluster for distributed serving
- Evaluate Qwen3-Coder-Next (80B MoE, 3B active params) when VRAM headroom allows via multi-GPU

---

## Architecture Context

This local inference stack feeds into two larger projects:

**Nexi** — Local offline AI system with persistent memory, reasoning, and identity. Local vLLM serves as the inference backend replacing cloud API calls.

**XNCH** (x-nch.com) — Model-agnostic control layer gateway. Local models will be registered as providers alongside Claude, GPT, and Gemini, enabling seamless switching and fallback.

---

## References

- [OpenCode Providers Docs](https://opencode.ai/docs/providers/)
- [OpenCode Config Docs](https://opencode.ai/docs/config/)
- [vLLM Docs](https://docs.vllm.ai)
- [Qwen2.5-Coder HuggingFace](https://huggingface.co/Qwen/Qwen2.5-Coder-32B-Instruct-AWQ)
- [OpenCode issue #1735 — max_tokens hardcoded to 32000](https://github.com/anomalyco/opencode/issues/1735)
