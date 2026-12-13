# OpenJev — Technical Research Findings

Research only. Primary source: the Hugging Face model card at
<https://huggingface.co/openjev/openjev> (fetched in full). Secondary: hosted-API
docs at <https://openjev.sh/docs>. Web searches (3) were used to cross-check
ecosystem projects; most of those are third-party reimplementations and are
flagged as such below.

**Scope note:** `openjev.sh/docs` documents the *hosted* OpenJEV API (an API-key
service with a `$JEV` token footer, "not affiliated with TypeSafe; Jev is their
product"). The Hugging Face repo is the *open-weights model* itself. Both expose
the same `/v1/systemone` request/response shape, so they are documented together
here, but claims are attributed to the source they came from.

---

## 1. Decision readout mechanism

OpenJev is a **decision model**, not a chat model. It answers three typed
question primitives, mixed freely in one request over a shared `state`:

| Type | What it does | Returns | Limits (per docs) |
|---|---|---|---|
| `choice` | Pick one option from a caller-defined set | `choice`, `probabilities` (sum to 1), `confidence` | Up to **255** named options overall (HF card: **52 per forward pass**) |
| `score` | Evaluate against an ordered scale | `score` (probability-weighted mean of level index), `probabilities` keyed `"0".."n-1"`, `legend`, `confidence` | Up to **10 ordered levels** |
| `noul` | Yes/no probability ("yes-or-unknown") | `noul` in [0, 1]; optional `{"true":…,"false":…}` descriptions | No separate confidence field; ~0.5 = uncertainty |

### How probabilities are extracted

From the model card's "How it works, in one paragraph":

> "A language model computes a score for every possible next token before it
> writes anything. OpenJev gives each of your options a letter, asks the
> question, and reads the scores of exactly those letters at the first output
> position (the server is asked for a single token, never a free-form answer).
> For questions with up to 52 options, one forward pass produces one number per
> option, then a calibration step turns the numbers into probabilities you can
> threshold. The model is tuned so that this single position carries the
> decision: trained to select the correct option and stay consistent when the
> options are reordered."

Key points:

- **Non-autoregressive readout.** Options are assigned letters; the model is
  prompted with the question; the helper reads the logits **at the first output
  position only**, for exactly those letter tokens. vLLM is asked for a single
  token — there is no generation, no decoding loop, no text to parse, and
  nothing that can be hallucinated off-schema.
- One score per option → fixed calibration settings → probabilities.
- Also stated under "Why it is different": *"The answer is read from the scores
  at the first output position: one score per option, converted to probabilities
  using fixed calibration settings. There is no free-form answer to parse and no
  long generation to wait for."*
- Request/response shapes follow the hosted **Jev API**, "so a client written
  for it can be pointed at your own server."

---

## 2. One forward pass per question; option limits

- Headline claim (model card title block): **"One forward pass per question with
  up to 52 options."**
- Request limits section:
  - **Up to 52 options per question in a single pass.**
  - More options are handled in **several passes: groups of 52, then a final
    pass over the winners** (tournament/heap style). This is how the API-level
    cap of **255 options per question** is achieved.
  - **Prompts up to 16,384 tokens.**
  - **One image per request** (`--limit-mm-per-prompt '{"image":1}'`).
- Multiple questions share one request/one `state`, each still costing its own
  forward pass. Example request in the card sends `route` (choice), `angry`
  (noul), `urgency` (score) together.

---

## 3. Calibration settings

Set as environment variables on the helper shim (`openjev/helper/shim.py`), from
the card's quick start:

```
READOUT_T=0.85
READOUT_NOUL_T=1.829074
READOUT_NOUL_BIAS=0
READOUT_TARGETED=1
READOUT_INSTR_STYLE=pyrepr
SHIM_STAGGER=1
```

- The card's request-limits section: *"Probabilities are calibrated by the
  helper with the fixed settings shown in the quick start; keep them as they are
  to reproduce the numbers on this page."*
- Interpretation (from the names + readout description):
  - `READOUT_T=0.85` — softmax temperature applied to the first-position
    letter-logits for **choice/score** readout.
  - `READOUT_NOUL_T=1.829074` — separate temperature for **noul** (yes/no)
    readout.
  - `READOUT_NOUL_BIAS=0` — additive bias on the noul logit (prior tweak for
    yes-rate calibration); currently zero.
  - `READOUT_TARGETED=1` — targeted (per-question/option) readout mode rather
    than a global scan of the vocab.
  - `READOUT_INSTR_STYLE=pyrepr` — how instructions/criteria are serialized
    into the prompt (Python-repr style).
  - `SHIM_STAGGER=1` — request-staggering in the helper for concurrency
    smoothing.

---

## 4. Performance numbers

All measured on **one H100, FP8** serving recipe (`vllm serve … --quantization
fp8`, `--max-model-len 16384`, `--max-num-seqs 256`, `--max-logprobs 64`,
`--enable-prefix-caching`).

| Workload | Latency |
|---|---|
| Short text decision | **~80 ms** (3,347 sequential questions in ~4.5 min) |
| Desktop step with screenshot | **176 ms** median |
| Web decision (~1,460 prompt tokens, ~23 options) | **~210 ms** median |
| First read of a page, 1.1k → 15.1k tokens | 227 / 477 / 923 / 1,433 / 1,758 ms |
| Same page, new question (**cached** prefix), 1.1k → 15.1k | 118 / 162 / 213 / 246 / 257 ms |

Throughput / batching:

- **100 questions about one 4,100-token page: 3.9 s total** with helper queue
  concurrency 16 → **~39 ms/question** averaged across the batch (not
  sequential latency).
- **7 requests/second** on distinct 1,200-token pages, concurrency 8, single GPU.

Prompt/image limits: **16,384 prompt tokens; 1 image per request** (see §2).

---

## 5. Base model, size, quantization

- **License of weights:** **CC BY-NC 4.0** (research/non-commercial, attribution
  required; commercial use requires contacting the authors). `helper/` and
  `serve/` are **Apache 2.0**.
- **Base model:** the card says *"OpenJev is built on an **Apache 2.0 open base
  model**; the required attribution is in `NOTICE` and the Apache text is in
  `LICENSE-APACHE-2.0`."* It does not name the base in prose, but:
  - HF tags include **`qwen3_5`**; the quick-start serves the model under
    `--served-model-name qwen`.
  - Params: **27B**, tensor type **BF16**, pipeline tag
    `zero-shot-classification`.
  - **Conclusion: base is a Qwen 3.5-family 27B model under Apache 2.0**
    (the Qwen3.5 line is Apache-licensed; exact checkpoint named only in
    `NOTICE`, not in the card body — confirm there if exactness matters).
- **Formats:**

  | Format | Size | Repo | Notes |
  |---|---|---|---|
  | 16-bit bfloat16 | **~54 GB** | `openjev/openjev` (this repo) | Primary; serve with `--quantization fp8` on one 80 GB GPU — "OpenJev's primary measured serving recipe" |
  | FP8 checkpoint | **~29 GB** | `openjev/openjev-FP8` | 84.2% vs 84.0% on 10k questions (+0.17 pts, CI −0.13..+0.45); 88.0% vs 88.0% desktop; **~2% of individual answers change** |
  | MLX 8-bit (Apple) | ~27 GB | `openjev/openjev-MLX` | Text only (no screenshots); identical correct count (8,403) on 10k; **1.5% of answers change** |
  | MLX 4-bit (Apple) | ~15 GB | `openjev/openjev-MLX-4bit` | Smallest; text only; 84.3% on first 4,692 of 10k |

---

## 6. Stability: option-order shuffle

- **Shuffle the option order → answer changes in 2.3% of cases** (2,000
  held-out steps), **vs 18.5% for the same base model before tuning.**
- Training explicitly includes consistency under option reordering: *"trained to
  select the correct option and stay consistent when the options are reordered."*

---

## 7. Accuracy / results headline numbers

- **Text decisions, 10,000 questions, 34 public sources** (held out from
  fine-tuning, checked by id and content; 6,922 fresh for this run):
  - Hosted Jev API: **85.4%** (8,540/10,000)
  - **OpenJev: 84.0%** (8,403/10,000)
  - Same base model before tuning (same readout, own calibration): **80.4%**
  - Nimble 9B (open): **75.7%**
  - One attempt per question, no retries; ≤26 options/question so every model
    fit the same state/options/order.
- Agent decisions (before → after tuning):
  - Desktop next-action from screenshot (2,000): 76.5% → **88.0%**
  - Web next-action, unseen websites (975): 68.5% → **87.4%**
  - Web next-action, unseen domains (1,000): 65.7% → **84.5%**
  - Option-shuffle answer flips (2,000): 18.5% → **2.3%**
- **Whole browser tasks:** 100 MiniWoB task types, one attempt, same open
  text-only client: **OpenJev 39, hosted Jev 39, base model 38** (tie).
- Languages/long docs: XNLI 72.5% → **82.5%**; MASSIVE 80.4% → **85.8%**;
  QuALITY (2.6k–8.5k-token articles) 91.7% → 91.7% (no gain).

---

## 8. Use cases (from the card)

| Domain | Example decisions |
|---|---|
| Routing and triage | intent, topic, team, priority, language |
| Moderation and safety | toxicity, spam, hate, policy violation, legal threat |
| Judging other models | grounded or hallucinated, which answer is better, rubric adherence |
| Documents and ops | invoice approve/hold/reject, alert severity, contract clause type |
| Browser and desktop agents | which element, which operation, is the task done, is it blocked |
| Scoring | ordered levels with an expected value and a confidence |

Design notes: labels live in the request (no labelled data, no per-task
training, no fixed label set — "change the JSON, not the model"); it reads DOM,
JSON and screenshots; tip: *"treat `DONE` as the model's opinion and confirm
completion in your own loop."*

---

## 9. Quick-start serving stack (for reference)

```bash
pip install "vllm==0.29.0" "openai==3.16.2" "httpx==0.28.1"
hf download openjev/openjev --local-dir openjev

vllm serve ./openjev --host 127.0.0.1 --served-model-name qwen --port 8000 \
  --enable-prefix-caching --max-model-len 16384 --gpu-memory-utilization 0.90 \
  --limit-mm-per-prompt '{"image":1}' --trust-remote-code --max-num-seqs 256 \
  --max-logprobs 64 --gdn-prefill-backend triton --quantization fp8

VLLM=http://localhost:8000/v1 TOKENIZER=./openjev \
READOUT_T=0.85 READOUT_NOUL_T=1.829074 READOUT_NOUL_BIAS=0 \
READOUT_TARGETED=1 READOUT_INSTR_STYLE=pyrepr SHIM_STAGGER=1 \
python openjev/helper/shim.py --host 127.0.0.1 --port 3000
# then: POST http://localhost:3000/v1/systemone
```

Architecture: **vLLM (single-token forward) → helper shim (letter-logit readout
+ calibration + multi-pass option grouping) → `/v1/systemone` Jev-compatible API.**

---

## 10. Caveats / things not confirmed

- **Exact base checkpoint name** is not in the card body — only "Apache 2.0
  open base model" + `qwen3_5` tag + `--served-model-name qwen` + 27B BF16.
  Read `NOTICE` in the repo for the precise attribution.
- `openjev.sh/docs` is a hosted-API/commercial surface (API keys, `$JEV` token)
  and separately states it is "not affiliated with TypeSafe; Jev is their
  product." Its 255-option / choice-score-noul docs match the HF card's API
  shape but it is a different operator from the HF weights repo.
- Web searches surfaced several **unrelated third-party "OpenJev" projects**
  (Gemma/MLX, ModernBERT, Go+llama.cpp, DiffusionGemma 26B, etc.). None are the
  `huggingface.co/openjev/openjev` model; do not conflate their numbers
  (e.g. "90 ms", "35 ms", "128 options") with OpenJev's.

---

## Sources

- Model card (primary, full fetch):
  <https://huggingface.co/openjev/openjev>
- Hosted API docs (secondary, full fetch): <https://openjev.sh/docs>
- Web searches (cross-check / ecosystem disambiguation): queries on
  "OpenJEV readout choice score noul", "READOUT_T READOUT_NOUL_T calibration",
  "openjev huggingface Qwen Apache 2.0" — results mostly pointed to the HF card
  and third-party reimplementations.
