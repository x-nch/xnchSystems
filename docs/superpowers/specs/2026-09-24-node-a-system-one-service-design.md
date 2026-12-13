# Node-A System One Decision Service — Design Spec

**Date:** 2026-09-24  
**Status:** Approved in chat; implementation not started  
**Scope:** Standalone Jev-style routing and classification service on node-a

## 1. Summary

Node-a will host a small, local System One decision service that accepts structured state and returns typed decisions without generating free-form text. The first workload is routing and classification. The service will use a Jev-compatible request/response shape, direct option-logit readout, calibrated probabilities, and explicit abstention.

The exact 27B `openjev/openjev` checkpoint is not a viable node-a target: its published FP8 size is approximately 29 GB, while node-a has a GTX 1650 Mobile with 4 GB VRAM. The first implementation will use a small GGUF model and a custom readout shim. The larger model remains a node-b or hosted escalation option.

## 2. Current Constraints

Node-a hardware and operating state:

- Ubuntu 24.04, Intel i7-9750H, 6 cores / 12 threads.
- 15 GiB RAM, 4 GiB swap, approximately 757 GiB free space under `/home`.
- NVIDIA GeForce GTX 1650 Mobile, 4 GB VRAM.
- The NVIDIA driver is currently unavailable; `nvidia-smi` cannot communicate with it.
- XNCH services are intentionally stopped and remain stopped during the feasibility and evaluation phases.
- Node-b continues to host the existing GPU vLLM service and is not modified by this project.

## 3. Goals

1. Run all first-pass routing and classification inference locally on node-a.
2. Expose a typed `choice` and `noul` API compatible with the System One shape.
3. Read only the first output-position logits for the supplied option letters.
4. Return probabilities, confidence-like concentration, and an explicit abstention signal.
5. Fit the 4 GB GPU with at least 2 GB of usable VRAM headroom.
6. Keep the service loopback-only by default and prevent raw state from entering logs.
7. Make model quality, calibration, latency, and option-order stability measurable.
8. Preserve a clean path to node-b escalation without coupling the local service to XNCH startup.

## 4. Non-goals

1. Running the exact 27B OpenJev model on node-a.
2. Replacing node-b's general-purpose Ornith vLLM service.
3. General chat, code generation, tool calling, or streaming responses in the first release.
4. Replacing the XNCH policy engine or HITL gates.
5. Re-enabling the stopped node-a XNCH stack.
6. Treating confidence concentration as proof that a decision is correct.
7. Public exposure of the decision API.

## 5. Model and Runtime Strategy

### 5.1 Primary model

The first candidate is MiniCPM5 2B in a verified Q4 GGUF build. The model is small enough to leave meaningful GPU headroom and is a documented direct-readout baseline in the local OpenJEV research.

Before download, the implementation must record:

- exact model repository and revision;
- GGUF filename and SHA-256 checksum;
- model license and attribution requirements;
- tokenizer compatibility;
- measured VRAM use at the selected context length.

### 5.2 Quality comparison model

Qwen3.5 4B Q4 is a stretch candidate. It may provide better routing quality but will use most of the 4 GB budget. It is accepted only if it leaves the required headroom without unstable CPU offload or unacceptable p95 latency.

The 4B candidate is not the default and does not block the 2B implementation.

### 5.3 Runtime

Use `llama-server` from a pinned `llama.cpp` build rather than vLLM. The runtime is a local, single-process, single-slot decision engine with:

- loopback binding;
- 2,048-token context initially;
- one worker;
- explicit GPU-layer count;
- bounded prompt and option counts;
- no generation beyond the single decision position;
- structured logs without request state.

The exact port assignment is configurable. The default plan reserves `127.0.0.1:8095` for the model runtime and `127.0.0.1:8096` for the System One API shim.

Phase 1 must prove that the selected runtime exposes the candidate option logits at the first output position. If `llama-server` cannot provide the required first-position readout through a stable API, the implementation must switch to a pinned `llama-cpp-python` adapter or an equivalent local runtime. Generated JSON or prose is not an acceptable substitute for direct readout.

## 6. System Architecture

```text
Client
  │
  ▼
System One API shim :8096
  ├─ request validation
  ├─ deterministic option-letter mapping
  ├─ runtime client and timeout
  ├─ first-position logit extraction
  ├─ probability calibration
  ├─ abstention and error mapping
  └─ metrics
  │
  ▼
llama-server :8095
  │
  ▼
GGUF model on GTX 1650
```

The shim is the only public-facing process. It owns API semantics, validation, calibration, and response shaping. The model runtime has no network exposure and no knowledge of XNCH policy.

## 7. API Contract

### 7.1 Request

`POST /v1/systemone`

```json
{
  "model": "systemone-local",
  "state": "Customer message: I was charged twice...",
  "questions": {
    "route": {
      "type": "choice",
      "instructions": "Which team should handle this?",
      "criteria": {
        "billing": "Charges and refunds",
        "technical": "Product faults",
        "support": "General questions"
      }
    },
    "urgent": {
      "type": "noul",
      "instructions": "Is the customer request urgent?"
    }
  }
}
```

The first release supports:

- `choice`: 2–32 options per request;
- `noul`: one yes/no decision;
- maximum serialized state size of 16 KiB initially;
- maximum question count of 8 per request.

`score` is reserved for a later phase after calibration data exists.

### 7.2 Response

```json
{
  "model": "systemone-local",
  "answers": {
    "route": {
      "type": "choice",
      "choice": "billing",
      "probabilities": {
        "billing": 0.91,
        "technical": 0.06,
        "support": 0.03
      },
      "confidence": 0.82,
      "abstained": false
    },
    "urgent": {
      "type": "noul",
      "noul": 0.78,
      "abstained": false
    }
  },
  "usage": {
    "input_tokens": 84,
    "output_tokens": 1
  },
  "latency_ms": 74
}
```

The response must preserve caller-provided question IDs. Probabilities must sum to one within a documented floating-point tolerance. `confidence` is a distribution concentration measure, not a correctness guarantee.

### 7.3 Errors

- `400`: malformed JSON or invalid request shape.
- `422`: unsupported question type, invalid option count, or invalid criteria.
- `503`: model runtime unavailable or timed out.
- `429`: local concurrency limit reached.

Errors must not expose prompt contents, model paths, tokens, or filesystem details.

## 8. Decision Readout

For each question:

1. Validate and normalize the options.
2. Assign deterministic letters from the supported option alphabet.
3. Build a bounded prompt containing shared state, question instructions, and option letters.
4. Run exactly one first-position inference request.
5. Read the logits for only the supplied option letters.
6. Apply the model-specific temperature and bias calibration.
7. Compute a normalized probability distribution.
8. Apply a minimum-confidence and minimum-margin threshold.
9. Return the selected option or an abstention.

The shim must never accept generated prose as a decision. It must reject missing or ambiguous option mappings rather than guessing.

The first implementation supports at most 32 options. Multi-pass option grouping from the 27B model is intentionally out of scope for the 4 GB local service.

## 9. Calibration and Abstention

Calibration constants are configuration, not hard-coded behavior. Each model has a calibration profile containing:

- readout temperature;
- optional `noul` temperature and bias;
- minimum top-1 probability;
- minimum top-1 margin over the second option;
- minimum sample count before enabling a threshold.

The service returns `abstained: true` when:

- the top probability is below the configured threshold;
- the top-two margin is below the configured threshold;
- the model/runtime returns an unexpected logit shape;
- the input exceeds the configured token or state limit.

A routing caller may escalate an abstention to node-b or a general LLM. The local service does not silently make that escalation itself.

## 10. Deployment

### 10.1 Services

Two systemd units are planned:

- `systemone-runtime.service`: starts `llama-server` on loopback.
- `systemone-api.service`: starts the FastAPI shim on loopback.

Both units run as the existing `x-nch` user, use a dedicated model directory, and declare explicit CPU and memory limits. The API unit depends on the runtime and starts only after the runtime health check succeeds.

The units are independent of `xnch.service`, `xnch-memory.service`, Docker Compose, and node-b vLLM.

### 10.2 Files and directories

Planned repository additions:

```text
infra/no-k3s/node-a/systemone/
  README.md
  api.py
  runtime.py
  calibration.py
  config.example.toml
  systemd/
    systemone-runtime.service
    systemone-api.service
  tests/
    test_contract.py
    test_calibration.py
    test_option_mapping.py
```

Model files are deployment artifacts under a dedicated home directory, not committed to git.

### 10.3 Security

- Bind both services to `127.0.0.1`.
- Do not enable Docker port publishing.
- Require a local bearer token if a non-loopback bind is ever considered.
- Use a dedicated unprivileged service user or the existing `x-nch` account with restricted filesystem permissions.
- Disable core dumps and avoid logging state, prompts, or generated text.
- Set systemd `NoNewPrivileges`, `PrivateTmp`, and resource limits where compatible with the runtime.

## 11. Evaluation and Acceptance Gates

Create a fixed routing evaluation set of at least 200 labeled examples across:

- billing, technical, support, sales, and abuse routes;
- urgent versus non-urgent requests;
- ambiguous and low-information states;
- option-order permutations;
- malformed and boundary inputs.

Measure:

- top-1 accuracy;
- macro-F1 by route;
- abstention precision and recall;
- Brier score and expected calibration error;
- p50 and p95 latency;
- GPU memory high-water mark;
- CPU fallback percentage;
- option-shuffle flip rate;
- timeout and error rate.

A candidate is accepted only when:

1. NVIDIA driver and CUDA runtime are healthy.
2. The 2B candidate leaves at least 2 GB VRAM headroom at the target context.
3. No OOM or service restart occurs during the evaluation run.
4. p95 short-route latency is below 250 ms.
5. Option-shuffle top-1 flip rate is below 5%.
6. Calibration is measured; thresholds are not copied from another model.
7. Invalid requests fail closed.
8. The API passes contract, timeout, concurrency, and error tests.

The 4B candidate is promoted only if it improves route quality without violating the latency and headroom gates.

## 12. Phased Rollout

### Phase 0 — Hardware gate

- Install or repair the NVIDIA driver.
- Verify `nvidia-smi`, CUDA runtime, and GPU memory reporting.
- Record baseline CPU, RAM, disk, and idle VRAM.
- Do not start XNCH services.

### Phase 1 — Runtime spike

- Download and verify the 2B GGUF artifact.
- Start `llama-server` manually on loopback.
- Verify first-position logit access with fixed option-token prompts.
- Measure VRAM and latency at 512, 1,024, and 2,048 context lengths.

### Phase 2 — API shim

- Implement request validation and option mapping.
- Implement runtime client and first-position readout.
- Implement calibration, abstention, and structured errors.
- Add contract and unit tests.

### Phase 3 — Comparative evaluation

- Run the full evaluation set against the 2B model.
- Run the 4B candidate if the 2B quality gate is insufficient.
- Select one model and record its immutable revision, checksum, and calibration profile.

### Phase 4 — Standalone operation

- Install and enable the two systemd units.
- Keep XNCH services stopped.
- Expose only loopback access and verify health, metrics, and rollback.

### Phase 5 — Controlled integration

- Integrate the local decision API into one routing consumer only.
- Add node-b escalation for abstentions.
- Compare local decisions with the existing control-plane route before enabling automatic use.
- Keep policy and HITL decisions outside the System One model.

## 13. Rollback

Rollback is intentionally local:

1. Stop and disable `systemone-api.service` and `systemone-runtime.service`.
2. Leave the model files in place for diagnosis.
3. Remove the routing integration only if Phase 5 has been reached.
4. Do not restart the node-a XNCH stack as part of rollback.
5. Preserve evaluation results and calibration profiles for the next attempt.

## 14. Implementation Prerequisites

The implementation plan must resolve and record these details before downloading or starting services:

- exact MiniCPM5 2B GGUF repository, revision, license, and checksum;
- exact Qwen3.5 4B candidate, if used;
- pinned `llama.cpp` release and CUDA build method;
- exact systemd resource limits after the hardware gate;
- final local ports and token-management policy;
- whether `score` is included after routing calibration is proven.

No runtime change is authorized by this document alone.
