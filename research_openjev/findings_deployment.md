# OpenJEV Research: Deployment & Usage Findings

Research date: 2026-09-23. Sources: official docs (openjev.sh), Hugging Face model card, browser demo (openjev.com) and third-party writeups. **Note: there are three distinct things named "OpenJEV/OpenJev" — the hosted API at openjev.sh, the open-weights model at huggingface.co/openjev/openjev, and an independent browser-only demo at openjev.com (also called SemIf). They are covered separately below.**

---

## 1. Hosted API contract (openjev.sh)

### Endpoint & auth
- `POST https://api.openjev.sh/v1/systemone`
- Headers: `Content-Type: application/json`, `Authorization: Bearer <OPENJEV_API_KEY>`
- Key creation: sign in to the dashboard at openjev.sh → create an API key; store as `OPENJEV_API_KEY` server-side. The docs explicitly say: "Use the key in server-side code. The playground lets you explore requests without putting a key in your frontend."

### Request shape
| Field | Type | Required | Notes |
|---|---|---|---|
| `state` | string, object, or array | yes | The content to evaluate — text, JSON, chat transcript, records/policy. |
| `questions` | object | yes | Non-empty map of your own question IDs → question definitions. IDs are echoed back as `answers[questionId]`. |
| `model` | string | no | Defaults to `openjev`. |

Each question: `type` (`choice` | `score` | `noul`), `instructions` (the judgment prompt), and `criteria` (shape depends on type). All three types can be mixed in one request; questions are evaluated independently/in parallel.

### Answer types & criteria shapes
- **choice** — `criteria` is an object of named options → descriptions (description may be a string, object, array, or `null`). **Up to 255 options** per question (official docs); at least 2 options for a meaningful choice. Response: `choice` (winning key), `probabilities` (per option, sum to 1), `confidence` (0–1).
- **score** — `criteria` is an ordered array of up to **10 levels**; score is a probability-weighted zero-based index (3 levels → 0–2, fractional values legal). Response: `score`, `legend` (index→description), `probabilities`, `confidence`.
- **noul** — yes/no probability. Optional `criteria` `{ "true": ..., "false": ... }`. Response: `noul` value 0–1 (≈1 yes, ≈0 no, ≈0.5 uncertainty). **No separate confidence field.**

### Response shape
```json
{
  "model": "openjev",
  "answers": {
    "team": {
      "type": "choice",
      "choice": "billing",
      "probabilities": { "billing": 0.94, "technical": 0.04, "sales": 0.02 },
      "confidence": 0.85
    }
  },
  "usage": { "input_tokens": 120, "output_tokens": 8 }
}
```
- Results are keyed under `answers[questionId]` (your IDs preserved).
- `confidence` for choice/score is concentration of the distribution (docs elsewhere define it as `1 − H(probabilities) / log(option_count)`), **not a guarantee of correctness** — validate thresholds on your own examples.
- `usage.input_tokens`/`output_tokens` are token counts, not currency/quota.

### Error codes
| Status | Meaning | Action |
|---|---|---|
| 401 | Authentication failed | Check Bearer header and API key. |
| 422 | Invalid request | Check JSON syntax, required fields, question definitions, model alias. |
| 429 | Rate limited | Honor `Retry-After` (seconds); reduce concurrency. |
| 503 | Temporarily unavailable | Bounded backoff + fallback. |

### Limits
- Max **255 options** per choice question (hosted contract); score ≤ 10 levels.
- "Unlimited access does not mean unlimited simultaneous requests" — rate limits apply per key; check dashboard for assigned rate. Playground guest allowance is separate.

### Getting a key / waitlist / cost
- Dashboard at **openjev.sh** — create account → create key. No waitlist mentioned for OpenJEV itself ("Create an account, get a key, and call the API").
- **Free access uses shared capacity**, rate-limited. Funding model (from openjev.sh/thesis): "OpenJEV's funding plan uses creator fees from $JEV trading on Pons to help pay for inference… No $JEV required to use the API." Treasury page cites reference cost ≈ **$0.000081 per request ($81 per million calls)** — a reference launch-demo figure, not a measured average.
- Important framing (openjev.sh/thesis): "OpenJEV is an independent project providing access to TypeSafe's Jev through OpenRouter" — the hosted service may front TypeSafe's Jev via OpenRouter rather than the open weights. (Related: TypeSafe's own Jev is $0.042/M input tokens, output free; TypeSafe direct API *does* have a waitlist, but gateways like OpenRouter do not. TypeSafe's native contract also uses 255-option Choice ceiling — OpenJEV's docs mirror that contract.)

---

## 2. Self-hosting the open-weights model (huggingface.co/openjev/openjev)

### Model facts
- Open-weights **decision model**: you describe the decision at request time with your own labels; answers are choice / yes-no probability / score.
- One forward pass per question, up to **52 options** in a single pass (more handled in groups of 52, then a final pass over winners). Prompts up to **16,384 tokens**; one image per request.
- Speed (one H100, FP8): ~**80 ms** short text decision; ~**210 ms** web decision (~1,460 prompt tokens, 23 options); desktop step with screenshot 176 ms median.
- How it works: gives each option a letter, asks the question, reads token scores at the **first output position** (server asked for a single token, never free-form); calibration step turns scores into probabilities.
- Formats: 16-bit bf16 ≈ **54 GB** (primary repo); FP8 checkpoint ≈ 29 GB (`openjev/openjev-FP8`, 84.2% vs 84.0% on 10k questions); FP4 ≈ 20 GB (being measured); MLX 8-bit Apple silicon ≈ 27 GB, text-only (8,403/10k, same count as 16-bit).
- Request/response shapes **follow the hosted Jev API**, so a client written for it can be pointed at your own server.

### GPU requirement
- Primary measured recipe: serve the 16-bit model with `--quantization fp8` on **one 80 GB GPU (H100)**.

### pip dependencies (pinned)
```bash
pip install "vllm==0.29.0" "openai==3.16.2" "httpx==0.28.1"
```

### vLLM serve command (verbatim from model card)
```bash
hf download openjev/openjev --local-dir openjev

vllm serve ./openjev --host 127.0.0.1 --served-model-name qwen --port 8000 \
  --enable-prefix-caching --max-model-len 16384 --gpu-memory-utilization 0.90 \
  --limit-mm-per-prompt '{"image":1}' --trust-remote-code --max-num-seqs 256 \
  --max-logprobs 64 --gdn-prefill-backend triton --quantization fp8
```
Key flags: `--max-logprobs 64` (needed to read option-token scores), `--gdn-prefill-backend triton`, `--quantization fp8`.

### Helper shim (`openjev/helper/shim.py`)
The shim is a decision-API layer in front of vLLM; it exposes `POST /v1/systemone` on port 3000 and does the letter-readout + probability calibration.

```bash
VLLM=http://localhost:8000/v1 TOKENIZER=./openjev \
READOUT_T=0.85 READOUT_NOUL_T=1.829074 READOUT_NOUL_BIAS=0 \
READOUT_TARGETED=1 READOUT_INSTR_STYLE=pyrepr SHIM_STAGGER=1 \
python openjev/helper/shim.py --host 127.0.0.1 --port 3000
```

Env vars:
| Var | Role |
|---|---|
| `VLLM` | vLLM OpenAI-compatible base URL (`http://localhost:8000/v1`) |
| `TOKENIZER` | Path to model/tokenizer dir (`./openjev`) |
| `READOUT_T` | Readout temperature (0.85) |
| `READOUT_NOUL_T` | Noul temperature (1.829074) |
| `READOUT_NOUL_BIAS` | Noul bias (0) |
| `READOUT_TARGETED` | Targeted readout mode (1) |
| `READOUT_INSTR_STYLE` | Instruction style (`pyrepr`) |
| `SHIM_STAGGER` | Stagger requests (1) |

**Critical:** "Probabilities are calibrated by the helper with the fixed settings shown in the quick start; keep them as they are to reproduce the numbers on this page."

Then: `POST http://localhost:3000/v1/systemone` (same contract as hosted). Full serving guide + security notes for exposing the port: `serve/SERVE.md` in the repo.

### Quick example (model card, against shim on :3000)
```bash
curl -s http://localhost:3000/v1/systemone -H 'Content-Type: application/json' -d '{
  "model": "openjev",
  "state": "Customer message: I was charged twice for my order last week and nobody has replied.",
  "questions": {
    "route":   {"type": "choice", "instructions": "Which team should handle this?",
                "criteria": {"billing": null, "shipping": null, "technical": null}},
    "angry":   {"type": "noul",   "instructions": "Is the customer angry?"},
    "urgency": {"type": "score",  "instructions": "How urgent is this?",
                "criteria": ["can wait", "this week", "today", "right now"]}
  }
}'
```

---

## 3. Browser demo at openjev.com (SemIf — independent project)

- **"OpenJev / SemIf — Semantic If On-Device"** at https://openjev.com. Independent research project, **not affiliated with or endorsed by TypeSafe** (nor the openjev.sh hosted service). GitHub: github.com/TheoLeeCJ/openjev.
- **How it works:** browser-only, no backend, no API calls, no telemetry. Weights downloaded from Hugging Face as **pinned GGUF builds**, run via **wllama** (WebGPU + Web Workers). "Weights come from Hugging Face and remain in your browser cache. **Inputs never leave this page.**" "There is no waitlist! Just try it out."
- **Models:** Desktop default **MiniCPM5 2B** (Q4_K_M, 1.56 GB); phone default **Qwen3 0.6B** (Q8_0, 639 MB); optional **Qwen3.5 4B** (Q4_K_M, 3.01 GB, high-memory desktops). First load can take minutes.
- **What it demos:** two paths to the same decision on the same local model — (A) **direct logit readout**: read choice logits and normalize only across supplied option tokens, no decoding; (B) **JSON generation**: model writes the distribution token by token. Timings measured with `performance.now()`, sequential runs so they don't contend for the GPU. Reported speedups for direct readout: 2.11–2.78× per decision, up to 5.21× in dense decision batches.
- **Accuracy (102-row public TypeSafe subset, balanced acc / agreement):** Qwen3 0.6B ≈ 44%, MiniCPM5 2B ≈ 68.6% (BF16 ~63.7–64%), Qwen3.5 4B ≈ 81.3% (BF16 84.5%) vs **hosted Jev 88.3%**. "None is claimed to match Jev."
- **Caveats stated on the page:** direct scores are conditional probabilities (softmax over displayed option tokens only), *not* calibrated confidence; quantization changes quality/speed; browser limits reported elsewhere: 2048-token context, max 20 option branches; order-perturbation fragility (reordering options flipped the top pick in ~10/36 cases per one third-party test).

---

## Key source URLs
- https://openjev.sh/docs — hosted API docs (endpoint, types, errors, key)
- https://openjev.sh/docs/advanced — advanced contract, error table, criteria shapes
- https://openjev.sh/use-cases — example requests (routing, QA, injection detection)
- https://openjev.sh/thesis — funding/waitlist/free-tier framing ("access to TypeSafe's Jev through OpenRouter")
- https://openjev.sh/smart-treasury — reference cost $0.000081/call
- https://huggingface.co/openjev/openjev — model card: vLLM recipe, shim, env vars, formats, benchmarks
- https://huggingface.co/openjev/openjev/blob/385158b40d7bdcb245297399aab65e13fc7dec9b/README.md — raw README with verbatim commands
- https://openjev.com/ — browser demo (SemIf)
- https://github.com/TheoLeeCJ/openjev — browser demo repo
- https://pithwire.com/en/articles/openjev-avqv8z/ — third-party summary of browser demo
- https://clauday.com/article/fc60d0c3-79bf-4d24-b4b5-67066e6ee42a — accuracy ladder writeup
- https://openrouter.ai/docs/guides/community/jev — TypeSafe Jev via OpenRouter (contract sibling)

## Notable discrepancies / cautions
1. **255 vs 52 options:** hosted docs advertise ≤255 options per choice; the open-weights self-host does 52 per single forward pass (multi-pass beyond that). Don't assume identical semantics for >52 options when self-hosting.
2. **Hosted `openjev.sh` may not serve the open weights** — its thesis page describes itself as providing TypeSafe Jev access via OpenRouter; model alias is `openjev`. Verify before treating hosted output as the HF model's output.
3. Three same-named projects: openjev.sh (hosted API) ≠ huggingface.co/openjev/openjev (weights) ≠ openjev.com (browser SemIf demo).
4. Confidence is distribution concentration, not correctness — calibrate thresholds on your own data.
5. Keep READOUT_* calibration env vars exactly as published to reproduce published probabilities.
