# OpenCode Handoff — Local LLM Inference Stack
> Agent context document. Read this before acting on any task.

---

## Who You Are Working For

**User:** Pavan (x-nch), Senior Platform Engineer, Rakuten India  
**Machine:** xnch-core — Ubuntu, NVIDIA RTX 3090 (24GB VRAM)  
**Goal:** Fully local AI inference stack replacing all cloud AI tools

---

## Current State (as of 2026-04-18)

### What Is Running
- **vLLM 0.19.0** installed at `/home/x-nch/.local/bin/vllm`
- **Fast model** — `Qwen2.5-Coder-7B-Instruct-AWQ` — serving on port 8000 ✅
- **OpenCode** — connected to fast model, responding correctly ✅

### What Is NOT Working
- **Quality model** — `Qwen2.5-Coder-32B-Instruct-AWQ` — VRAM insufficient ❌
  - 19GB weights + 4GB overhead = 0.3GB left for KV cache
  - Unusable for agentic tasks — context too small
  - **Decision: Replace with 14B model**

### What Is In Progress
- Downloading `Qwen2.5-Coder-14B-Instruct-AWQ` to replace 32B
  ```
  huggingface-cli download Qwen/Qwen2.5-Coder-14B-Instruct-AWQ \
    --local-dir ~/models/Qwen2.5-Coder-14B-Instruct-AWQ
  ```

---

## Model Inventory

| Path | Model | Size | Status |
|---|---|---|---|
| `~/models/Qwen2.5-Coder-7B-Instruct-AWQ` | Fast model | ~4GB | ✅ Serving |
| `~/models/Qwen2.5-Coder-32B-Instruct-AWQ` | Quality (abandoned) | 19GB | ❌ VRAM insufficient |
| `~/models/Qwen2.5-Coder-14B-Instruct-AWQ` | Quality (new) | ~9GB | ⏳ Downloading |

---

## vLLM Serve Commands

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

### Quality Model (14B) — Port 8001
```bash
vllm serve ~/models/Qwen2.5-Coder-14B-Instruct-AWQ \
  --served-model-name qwen-quality \
  --host 0.0.0.0 --port 8001 \
  --max-model-len 32768 \
  --gpu-memory-utilization 0.85 \
  --quantization awq_marlin \
  --enable-auto-tool-choice \
  --tool-call-parser qwen3_xml
```

> **Critical:** Both models cannot run simultaneously on 24GB VRAM. Stop one before starting the other.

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
      "name": "vLLM Quality (14B)",
      "options": { "baseURL": "http://localhost:8001/v1" },
      "models": {
        "qwen-quality": {
          "name": "Qwen2.5-Coder-14B (Quality)",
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

> **Known bug:** OpenCode hardcodes `max_tokens: 32000` for custom providers, ignoring `limit.output`.
> The `limit` block is the only workaround. Do not remove it.
> GitHub issue: https://github.com/anomalyco/opencode/issues/1735

---

## Known Issues

### Tool Calling Not Working on 7B
- **Symptom:** Model outputs raw JSON/XML tool calls as text. File not created on disk.
- **Root cause:** Qwen2.5-Coder-7B does not reliably emit structured tool calls
- **Parser used:** `qwen3_xml` (confirmed — other parsers also fail)
- **curl test result:** `tool_calls: []`, call appears in `content` as raw XML
- **Resolution:** 14B model expected to fix this. Retest after 14B is serving.

### Tool Call Parser Options Available
```
hermes, qwen3_coder, qwen3_xml, mistral, llama3_json, llama4_json,
openai, pythonic, internlm, granite, gemma4, glm47, deepseek_v3 ...
```
Current: `qwen3_xml` — do not change without testing via curl first.

### Compaction Loop
- **Symptom:** Model keeps summarizing itself instead of answering
- **Root cause:** OpenCode context window config too small, triggers auto-compact
- **Fix:** `limit.context: 32768` in opencode.json — already applied

---

## Immediate Next Tasks

### Task 1 — Verify 14B Download Complete
```bash
du -sh ~/models/Qwen2.5-Coder-14B-Instruct-AWQ/
ls ~/models/Qwen2.5-Coder-14B-Instruct-AWQ/*.safetensors | wc -l
ls ~/models/Qwen2.5-Coder-14B-Instruct-AWQ/tokenizer* 
```
Expected: ~9GB, tokenizer files present.

### Task 2 — Start 14B Model
```bash
# Stop 7B first if running
pkill -f "qwen-fast"

# Start 14B
vllm serve ~/models/Qwen2.5-Coder-14B-Instruct-AWQ \
  --served-model-name qwen-quality \
  --host 0.0.0.0 --port 8001 \
  --max-model-len 32768 \
  --gpu-memory-utilization 0.85 \
  --quantization awq_marlin \
  --enable-auto-tool-choice \
  --tool-call-parser qwen3_xml
```

### Task 3 — Verify Tool Calling Works
```bash
curl -s http://localhost:8001/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "qwen-quality",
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
**Fail:** `tool_calls: []`, tool call in content as raw text → try parser `qwen3_coder`

### Task 4 — Update OpenCode Config
Update `~/.config/opencode/opencode.json` — change `vllm-quality` baseURL to port 8001 and model name to `qwen-quality`. Config template above is ready to use.

### Task 5 — Run Agentic Test
In `/tmp/oc-test/`, ask OpenCode:
```
Create a file called server.py with a minimal FastAPI app:
- GET /health returns {"status": "ok"}
- GET /items returns a hardcoded list of 3 items  
- POST /items accepts JSON body with "name" field and appends to list
```
Verify file is created on disk:
```bash
ls /tmp/oc-test/server.py
python3 -m py_compile /tmp/oc-test/server.py && echo "syntax OK"
```

---

## Architecture Context

```
OpenCode (TUI)
     │
     ▼
vLLM inference server (localhost)
     │
     ├── Port 8000 → Qwen2.5-Coder-7B  (fast, chat)
     └── Port 8001 → Qwen2.5-Coder-14B (quality, agentic)
     │
     ▼
RTX 3090 — 24GB VRAM
```

### Future: XNCH Gateway Layer
```
OpenCode → XNCH (x-nch.com) → vLLM → Model
```
XNCH is a cognitive orchestration system (in design phase) that will sit between OpenCode and vLLM to handle:
- Intelligent routing (fast vs quality model)
- Health-aware fallback (local → cloud)
- Policy enforcement and agent governance
- Capability registry per model
- Session memory and intent tracking

Do not build any proxy layer now. Keep OpenCode → vLLM direct until XNCH is ready.

---

## Environment

| Item | Value |
|---|---|
| User | x-nch |
| Host | xnch-core |
| OS | Ubuntu (Python 3.12) |
| GPU | NVIDIA RTX 3090 24GB |
| vLLM | 0.19.0 |
| Models dir | `~/models/` |
| OpenCode config | `~/.config/opencode/opencode.json` |
| vLLM auth | `~/.local/share/opencode/auth.json` |

---

## Decision Log

| Decision | Reason |
|---|---|
| AWQ over fp16 | VRAM constraint on 24GB card |
| `awq_marlin` for 14B/32B | vLLM recommends it for Marlin-compatible GPUs, faster inference |
| `awq` for 7B | Already working, no need to change |
| `qwen3_xml` parser | Only parser that partially handles Qwen2.5 tool call format |
| Dropped 32B model | 19GB weights leave insufficient KV cache headroom |
| No TurboQuant | Already AWQ quantized — re-quantizing degrades quality |
| No Python proxy layer | Direct connection until XNCH is built |
| `limit.output: 8192` | Workaround for OpenCode hardcoded max_tokens=32000 bug |

