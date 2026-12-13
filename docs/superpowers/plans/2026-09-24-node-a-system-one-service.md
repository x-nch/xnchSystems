# Node-A System One Decision Service Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a loopback-only, local Jev-style routing and classification service on node-a's GTX 1650 Mobile GPU, using a 2B GGUF model and direct first-position option-logit readout.

**Architecture:** `llama-server` runs a pinned GGUF model on `127.0.0.1:8095`; a dedicated Python shim runs on `127.0.0.1:8096`, validates the System One contract, maps options to letters, reads candidate logprobs, calibrates probabilities, and abstains on uncertainty. The service is independent of the stopped XNCH stack; node-b remains an escalation path.

**Tech Stack:** Python 3.13, FastAPI, Uvicorn, Pydantic Settings, HTTPX, pytest/pytest-asyncio, pinned `llama.cpp` CUDA build, `openbmb/MiniCPM5-2B-GGUF` Q4_K_M, systemd.

**Spec:** `docs/superpowers/specs/2026-09-24-node-a-system-one-service-design.md`

## Global Constraints

- Node-a hardware is an Intel i7-9750H with 15 GiB RAM and a GTX 1650 Mobile with 4 GB VRAM.
- The NVIDIA driver must pass `nvidia-smi` before model download or runtime installation continues.
- The primary model artifact is `openbmb/MiniCPM5-2B-GGUF/MiniCPM5-2B-Q4_K_M.gguf`, expected size 1.56 GB, expected SHA-256 `ec2d5801640099e97d8d7e8003ad4d81f336e757811f03a26173dddf386602fd`.
- The exact 27B `openjev/openjev` checkpoint is not a node-a deployment target.
- XNCH services on node-a remain stopped throughout Phases 0–4.
- Inference and API services bind to loopback only; no Docker port publishing is allowed.
- The shim must use direct first-position candidate logits and must never accept generated prose as a decision.
- The first API supports `choice` and `noul`; `score` is deferred.
- Keep at least 2 GB VRAM headroom, no OOM, no service restart during evaluation, p95 short-route latency below 250 ms, and option-shuffle flip rate below 5% before integration.
- Use `/home/x-nch/venvs/systemone` and `/home/x-nch/models/systemone`; do not put model weights in git.
- Do not commit changes unless the user explicitly requests a commit. Each task ends with tests and a review checkpoint instead.

---

## File Map

Create the following focused files:

```text
infra/no-k3s/node-a/systemone/
  README.md
  pyproject.toml
  requirements.in
  requirements.lock
  config.example.toml
  src/systemone/
    __init__.py
    api.py
    calibration.py
    config.py
    errors.py
    metrics.py
    options.py
    prompt.py
    runtime.py
    schemas.py
    service.py
  scripts/
    fetch_model.sh
    evaluate.py
    preflight.sh
  systemd/
    systemone-runtime.service
    systemone-api.service
  tests/
    conftest.py
    test_api.py
    test_artifacts.py
    test_calibration.py
    test_options.py
    test_prompt.py
    test_runtime.py
    test_service.py
  eval/
    routing.jsonl
```

Do not modify XNCH application files in the initial implementation. A later integration task may modify one routing consumer only after the standalone service passes all gates.

---

### Task 1: Establish the hardware, driver, model, and llama.cpp baseline

**Files:**
- Create: `infra/no-k3s/node-a/systemone/README.md`
- Create: `infra/no-k3s/node-a/systemone/scripts/preflight.sh`
- Create: `infra/no-k3s/node-a/systemone/scripts/fetch_model.sh`
- Create: `infra/no-k3s/node-a/systemone/artifacts/minicpm5-2b.toml`
- Create: `infra/no-k3s/node-a/systemone/artifacts/llama.cpp.lock`
- Test: `infra/no-k3s/node-a/systemone/tests/test_artifacts.py`

**Interfaces:**
- `preflight.sh` exits nonzero unless the NVIDIA driver, CUDA runtime, disk, and loopback ports are usable.
- `fetch_model.sh` installs the verified model at `/home/x-nch/models/systemone/minicpm5-2b/MiniCPM5-2B-Q4_K_M.gguf`.
- `artifacts/minicpm5-2b.toml` records repository, filename, byte size, SHA-256, license, and download date.
- `artifacts/llama.cpp.lock` records the exact upstream tag and commit used for the CUDA build.

- [ ] **Step 1: Run the hardware gate before changing packages**

Run on node-a:

```bash
hostname
lspci -nn | python3 -c 'import sys; [print(line, end="") for line in sys.stdin if "3D controller" in line]'
nvidia-smi
df -h /home
ss -ltn "sport = :8095 or sport = :8096"
```

Expected: the GTX 1650 Mobile is visible, `nvidia-smi` reports the driver and CUDA version, `/home` has at least 20 GiB free, and ports 8095/8096 are unused. If `nvidia-smi` fails, stop this task and repair the driver before downloading anything.

- [ ] **Step 2: Write the preflight script test**

Create `tests/test_artifacts.py` with a test that reads the artifact manifest and requires the exact model filename and SHA-256:

```python
from pathlib import Path


def test_primary_artifact_is_pinned() -> None:
    text = Path(__file__).parents[1].joinpath("artifacts/minicpm5-2b.toml").read_text()
    assert 'filename = "MiniCPM5-2B-Q4_K_M.gguf"' in text
    assert 'sha256 = "ec2d5801640099e97d8d7e8003ad4d81f336e757811f03a26173dddf386602fd"' in text
```

Run: `pytest infra/no-k3s/node-a/systemone/tests/test_artifacts.py -q`
Expected: FAIL because the manifest does not exist yet.

- [ ] **Step 3: Create the manifest and preflight script**

Use this manifest content:

```toml
repository = "openbmb/MiniCPM5-2B-GGUF"
filename = "MiniCPM5-2B-Q4_K_M.gguf"
size_class = "1.56 GB"
byte_size_source = "record stat -c %s after download"
sha256 = "ec2d5801640099e97d8d7e8003ad4d81f336e757811f03a26173dddf386602fd"
license = "verify repository LICENSE and NOTICE before deployment"
```

`preflight.sh` must run `nvidia-smi`, verify `/home` free space, verify the model path is writable, and verify ports 8095 and 8096 are free. It must not start a service.

- [ ] **Step 4: Download and verify the model**

Use the dedicated Python 3.13 environment:

```bash
/home/x-nch/xnchSystems/xnch/.venv/bin/python -m venv /home/x-nch/venvs/systemone
/home/x-nch/venvs/systemone/bin/python -m pip install --upgrade pip
/home/x-nch/venvs/systemone/bin/python -m pip install huggingface-hub
/home/x-nch/venvs/systemone/bin/python -c 'from huggingface_hub import hf_hub_download; print(hf_hub_download(repo_id="openbmb/MiniCPM5-2B-GGUF", filename="MiniCPM5-2B-Q4_K_M.gguf", local_dir="/home/x-nch/models/systemone/minicpm5-2b"))'
sha256sum /home/x-nch/models/systemone/minicpm5-2b/MiniCPM5-2B-Q4_K_M.gguf
```

Expected checksum: `ec2d5801640099e97d8d7e8003ad4d81f336e757811f03a26173dddf386602fd`. Run `stat -c '%s' /home/x-nch/models/systemone/minicpm5-2b/MiniCPM5-2B-Q4_K_M.gguf` and record that exact value in the manifest's `byte_size` field. Abort on checksum mismatch and delete the partial file.

- [ ] **Step 5: Pin and build llama.cpp with CUDA**

Clone the upstream repository under `/home/x-nch/opt/llama.cpp`, select the highest stable `b*` release tag with `git tag --list 'b*' --sort=-v:refname`, record its commit in `artifacts/llama.cpp.lock`, and build:

```bash
git clone https://github.com/ggml-org/llama.cpp /home/x-nch/opt/llama.cpp
tag=$(git -C /home/x-nch/opt/llama.cpp tag --list 'b*' --sort=-v:refname | python3 -c 'import sys; print(next((line.strip() for line in sys.stdin if line.strip()), ""))')
test -n "$tag"
git -C /home/x-nch/opt/llama.cpp checkout "$tag"
commit=$(git -C /home/x-nch/opt/llama.cpp rev-parse HEAD)
printf 'tag = "%s"\ncommit = "%s"\n' "$tag" "$commit" > /home/x-nch/xnchSystems/infra/no-k3s/node-a/systemone/artifacts/llama.cpp.lock
cmake -S /home/x-nch/opt/llama.cpp -B /home/x-nch/opt/llama.cpp/build -DGGML_CUDA=ON -DCMAKE_BUILD_TYPE=Release
cmake --build /home/x-nch/opt/llama.cpp/build --config Release -j2
/home/x-nch/opt/llama.cpp/build/bin/llama-server --version
```

The lock file must contain the actual tag and full commit returned by `git rev-parse HEAD`; no unpinned branch is allowed.

- [ ] **Step 6: Run the first model smoke test**

Start the runtime manually on loopback with one worker and 2,048 context tokens:

```bash
/home/x-nch/opt/llama.cpp/build/bin/llama-server \
  --model /home/x-nch/models/systemone/minicpm5-2b/MiniCPM5-2B-Q4_K_M.gguf \
  --host 127.0.0.1 --port 8095 --ctx-size 2048 --parallel 1 --n-gpu-layers 99 --metrics
```

Verify `/health`, `/props`, GPU memory, and a one-token `/completion` request with `n_probs` covering the option letters. If the server cannot return candidate token logprobs, stop and use the `llama-cpp-python` adapter path from Task 5 rather than switching to generated JSON.

- [ ] **Step 7: Run the artifact tests and checkpoint**

Run: `pytest infra/no-k3s/node-a/systemone/tests/test_artifacts.py -q && git diff --check`

Expected: tests pass. Leave the changes uncommitted and review the recorded driver, model checksum, and llama.cpp commit before Task 2.

---

### Task 2: Create the isolated Python package and typed API models

**Files:**
- Create: `infra/no-k3s/node-a/systemone/pyproject.toml`
- Create: `infra/no-k3s/node-a/systemone/requirements.in`
- Create: `infra/no-k3s/node-a/systemone/requirements.lock`
- Create: `infra/no-k3s/node-a/systemone/config.example.toml`
- Create: `infra/no-k3s/node-a/systemone/src/systemone/__init__.py`
- Create: `infra/no-k3s/node-a/systemone/src/systemone/config.py`
- Create: `infra/no-k3s/node-a/systemone/src/systemone/schemas.py`
- Create: `infra/no-k3s/node-a/systemone/src/systemone/errors.py`
- Create: `infra/no-k3s/node-a/systemone/tests/test_schemas.py`

**Interfaces:**
- `Settings` is a `pydantic_settings.BaseSettings` instance.
- `SystemOneRequest` validates `state`, `questions`, and the `model` alias.
- `SystemOneResponse` preserves question IDs and typed answer payloads.
- `DecisionInputError`, `RuntimeUnavailable`, and `DecisionLimitError` are the only domain exceptions used by the API layer.

- [ ] **Step 1: Write failing schema tests**

```python
import pytest
from pydantic import ValidationError

from systemone.schemas import SystemOneRequest


def test_rejects_empty_questions() -> None:
    with pytest.raises(ValidationError):
        SystemOneRequest(state="hello", questions={})


def test_preserves_question_ids() -> None:
    request = SystemOneRequest.model_validate(
        {
            "state": "hello",
            "questions": {
                "route": {
                    "type": "choice",
                    "instructions": "Choose a route",
                    "criteria": {"billing": "Charges", "support": "General"},
                }
            },
        }
    )
    assert tuple(request.questions) == ("route",)
```

Run: `pytest infra/no-k3s/node-a/systemone/tests/test_schemas.py -q`
Expected: FAIL because the package and models do not exist.

- [ ] **Step 2: Add package and dependency configuration**

`pyproject.toml` must configure `pythonpath = ["src"]`, `asyncio_mode = "auto"`, and `testpaths = ["tests"]`. `requirements.in` must contain only FastAPI, Uvicorn, HTTPX, Pydantic, Pydantic Settings, Prometheus client, pytest, and pytest-asyncio. Generate `requirements.lock` from the Python 3.13 environment and write the exact resolved versions as the deployment lock.

- [ ] **Step 3: Implement the settings model**

`Settings` must expose these fields with these defaults:

```python
runtime_url: str = "http://127.0.0.1:8095"
model_name: str = "systemone-local"
host: str = "127.0.0.1"
port: int = 8096
max_options: int = 32
max_questions: int = 8
max_state_bytes: int = 16 * 1024
request_timeout_s: float = 5.0
max_concurrency: int = 2
readout_temperature: float = 1.0
noul_temperature: float = 1.0
noul_bias: float = 0.0
min_top_probability: float = 0.55
min_top_margin: float = 0.15
```

Read configuration from `SYSTEMONE_*` environment variables and an optional TOML file.

- [ ] **Step 4: Implement Pydantic request and response models**

Use string literal types for `choice` and `noul`, `dict[str, object]` for state, and explicit answer models. Reject unknown question types and missing `criteria` during validation. Do not allow arbitrary model names from the request to select a runtime path.

- [ ] **Step 5: Run the schema tests and checkpoint**

Run: `pytest infra/no-k3s/node-a/systemone/tests/test_schemas.py -q && git diff --check`

Expected: all schema tests pass. Review the generated lock before adding runtime logic.

---

### Task 3: Implement deterministic option mapping and prompt construction

**Files:**
- Create: `infra/no-k3s/node-a/systemone/src/systemone/options.py`
- Create: `infra/no-k3s/node-a/systemone/src/systemone/prompt.py`
- Create: `infra/no-k3s/node-a/systemone/tests/test_options.py`
- Create: `infra/no-k3s/node-a/systemone/tests/test_prompt.py`

**Interfaces:**
- `map_options(criteria: dict[str, object]) -> tuple[MappedOption, ...]` preserves insertion order and assigns letters from `A-Z` followed by `a-f`.
- `MappedOption` contains `key`, `letter`, and `description`.
- `build_decision_prompt(state: str, question: Question, options: tuple[MappedOption, ...]) -> str` returns a single bounded prompt.
- `option_token_ids(tokenizer: object, options: tuple[MappedOption, ...]) -> tuple[int, ...]` returns the first-token IDs used by the runtime adapter.

- [ ] **Step 1: Write failing mapping tests**

```python
from systemone.options import map_options


def test_maps_options_in_request_order() -> None:
    options = map_options({"billing": "Charges", "support": "General", "technical": "Faults"})
    assert [option.key for option in options] == ["billing", "support", "technical"]
    assert [option.letter for option in options] == ["A", "B", "C"]


def test_rejects_more_than_32_options() -> None:
    with pytest.raises(ValueError):
        map_options({f"option_{index}": index for index in range(33)})
```

- [ ] **Step 2: Run the mapping tests and verify failure**

Run: `pytest infra/no-k3s/node-a/systemone/tests/test_options.py -q`
Expected: FAIL because `map_options` is not defined.

- [ ] **Step 3: Implement the option mapper**

Use a fixed alphabet and reject empty keys, duplicate normalized keys, more than 32 options, and descriptions that are not JSON-compatible values. Do not sort keys; preserving request order makes the option-shuffle evaluation explicit.

- [ ] **Step 4: Write the prompt test**

```python
from systemone.options import map_options
from systemone.prompt import build_decision_prompt
from systemone.schemas import Question


def test_prompt_contains_state_question_and_letters() -> None:
    question = Question.model_validate(
        {
            "type": "choice",
            "instructions": "Choose the team",
            "criteria": {"billing": "Charges", "support": "General"},
        }
    )
    options = map_options(question.criteria)
    prompt = build_decision_prompt("Customer was charged twice", question, options)
    assert "Customer was charged twice" in prompt
    assert "A: billing" in prompt
    assert "B: support" in prompt
    assert "Return one option letter" in prompt
```

- [ ] **Step 5: Implement the fixed prompt protocol**

The prompt must contain four labeled sections: `STATE`, `QUESTION`, `OPTIONS`, and `OUTPUT`. It must instruct the model to emit exactly one option letter and nothing else. It must never include calibration values, filesystem paths, or API credentials.

- [ ] **Step 6: Implement token-ID lookup and run tests**

Use the model tokenizer loaded once per process. Reject a letter that does not map to exactly one first token. Run: `pytest infra/no-k3s/node-a/systemone/tests/test_options.py infra/no-k3s/node-a/systemone/tests/test_prompt.py -q`

Expected: all option and prompt tests pass.

---

### Task 4: Implement calibration, confidence concentration, and abstention

**Files:**
- Create: `infra/no-k3s/node-a/systemone/src/systemone/calibration.py`
- Create: `infra/no-k3s/node-a/systemone/tests/test_calibration.py`

**Interfaces:**
- `softmax(values: Sequence[float], temperature: float) -> tuple[float, ...]`.
- `concentration(probabilities: Sequence[float]) -> float` returns normalized entropy concentration in `[0, 1]`.
- `calibrate_choice(logprobs: Sequence[float], temperature: float, top_probability: float, top_margin: float) -> CalibratedChoice`.
- `calibrate_noul(yes_logprob: float, no_logprob: float, temperature: float, bias: float) -> float`.
- `should_abstain(probabilities: Sequence[float], top_probability: float, top_margin: float) -> bool`.

- [ ] **Step 1: Write failing calibration tests**

```python
from systemone.calibration import calibrate_choice, concentration, softmax


def test_softmax_is_normalized() -> None:
    values = softmax([1.0, 2.0, 3.0], temperature=1.0)
    assert abs(sum(values) - 1.0) < 1e-9
    assert values[2] > values[1] > values[0]


def test_low_margin_abstains() -> None:
    result = calibrate_choice([1.0, 1.01, 0.0], 1.0, 0.40, 0.20)
    assert result.abstained is True


def test_uniform_distribution_has_zero_concentration() -> None:
    assert concentration([0.25, 0.25, 0.25, 0.25]) == 0.0
```

- [ ] **Step 2: Run the tests and verify failure**

Run: `pytest infra/no-k3s/node-a/systemone/tests/test_calibration.py -q`
Expected: FAIL because calibration functions do not exist.

- [ ] **Step 3: Implement numerically stable softmax and concentration**

Subtract the maximum value before exponentiation. Reject non-positive temperatures, empty inputs, non-finite values, and probability vectors that do not sum to one within `1e-6`. Calculate concentration as `1 - H(p) / log(n)` and clamp numerical drift to `[0, 1]`.

- [ ] **Step 4: Implement choice and noul calibration**

For choice, apply temperature to only the selected option logprobs, normalize them, sort by probability, and apply the configured top-probability and top-margin thresholds. For noul, apply the configured bias to the yes logit before the two-way softmax. Return abstention without selecting a fallback label.

- [ ] **Step 5: Run calibration tests and checkpoint**

Run: `pytest infra/no-k3s/node-a/systemone/tests/test_calibration.py -q && git diff --check`

Expected: all calibration tests pass, including malformed logits and threshold-boundary cases.

---

### Task 5: Implement the direct-logit runtime adapter

**Files:**
- Create: `infra/no-k3s/node-a/systemone/src/systemone/runtime.py`
- Create: `infra/no-k3s/node-a/systemone/tests/test_runtime.py`

**Interfaces:**
- `DecisionRuntime` is an async protocol with `read_first_position(prompt: str, candidate_token_ids: Sequence[int]) -> Sequence[float]`, `health() -> bool`, and `close() -> None`.
- `LlamaServerRuntime` calls `POST /completion` with `n_predict=1`, `temperature=0`, `return_tokens=true`, and `n_probs` large enough to include every candidate token.
- `LlamaCppRuntime` is the fallback adapter using a pinned `llama-cpp-python` build with `logits_all=True`.

- [ ] **Step 1: Write a failing HTTP adapter test**

Use an `httpx.MockTransport` response shaped like llama.cpp's `/completion` response:

```python
import httpx


async def test_extracts_requested_candidate_logprobs() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(
        200,
        json={
            "completion_probabilities": [
                {
                    "top_logprobs": [
                        {"id": 10, "logprob": -0.1},
                        {"id": 11, "logprob": -0.5},
                        {"id": 99, "logprob": -4.0},
                    ]
                }
            ]
        },
    ))
    runtime = LlamaServerRuntime(
        base_url="http://127.0.0.1:8095",
        client=httpx.AsyncClient(transport=transport),
    )
    values = await runtime.read_first_position("prompt", [10, 11])
    assert values == (-0.1, -0.5)
```

- [ ] **Step 2: Run the runtime test and verify failure**

Run: `pytest infra/no-k3s/node-a/systemone/tests/test_runtime.py -q`
Expected: FAIL because the runtime adapter does not exist.

- [ ] **Step 3: Implement strict response parsing**

Require an HTTP 200 response, exactly one completion probability record, a token ID for every requested candidate, and finite logprob values. Reject post-sampling probabilities, missing candidates, duplicate candidates, and responses containing generated text. Set a request timeout from `Settings.request_timeout_s`.

- [ ] **Step 4: Implement the llama-cpp fallback adapter**

Construct `Llama` with `n_gpu_layers` from settings, `n_ctx=2048`, `logits_all=True`, and a pinned model path. Use `llama.tokenize` for option letters and `llama.eval` plus the returned logits for the first position. Keep this adapter behind the same `DecisionRuntime` protocol.

- [ ] **Step 5: Add health and close tests**

Test that `health()` calls `/health`, that a non-200 response returns `False`, and that `close()` closes the HTTP client. Run: `pytest infra/no-k3s/node-a/systemone/tests/test_runtime.py -q`

Expected: all runtime tests pass without a real model.

---

### Task 6: Implement the decision service and FastAPI endpoint

**Files:**
- Create: `infra/no-k3s/node-a/systemone/src/systemone/service.py`
- Create: `infra/no-k3s/node-a/systemone/src/systemone/metrics.py`
- Create: `infra/no-k3s/node-a/systemone/src/systemone/api.py`
- Create: `infra/no-k3s/node-a/systemone/tests/conftest.py`
- Create: `infra/no-k3s/node-a/systemone/tests/test_service.py`
- Create: `infra/no-k3s/node-a/systemone/tests/test_api.py`

**Interfaces:**
- `DecisionService.decide(request: SystemOneRequest) -> SystemOneResponse`.
- `create_app(settings: Settings | None = None, runtime: DecisionRuntime | None = None) -> FastAPI`.
- `GET /health` returns runtime readiness without exposing model paths or prompts.
- `POST /v1/systemone` returns the response contract from the spec.
- `tests/conftest.py` defines `FakeRuntime`, `FailingRuntime`, `FakeTokenizer`, `valid_request() -> SystemOneRequest`, `request_with_two_options() -> SystemOneRequest`, and the `client` fixture. `FakeRuntime.read_first_position()` returns one finite logprob per candidate ID; `FakeTokenizer.first_token_id()` maps `A`, `B`, and `C` to `10`, `11`, and `12`.

Create the shared test helpers before writing service tests:

```python
from collections.abc import Mapping, Sequence

import pytest
from fastapi.testclient import TestClient

from systemone.api import create_app
from systemone.config import Settings
from systemone.errors import RuntimeUnavailable
from systemone.schemas import SystemOneRequest


class FakeRuntime:
    def __init__(self, values: Mapping[int, float]) -> None:
        self.values = values

    async def read_first_position(self, prompt: str, candidate_token_ids: Sequence[int]) -> Sequence[float]:
        return tuple(self.values[token_id] for token_id in candidate_token_ids)

    async def health(self) -> bool:
        return True

    async def close(self) -> None:
        return None


class FailingRuntime(FakeRuntime):
    async def read_first_position(self, prompt: str, candidate_token_ids: Sequence[int]) -> Sequence[float]:
        raise RuntimeUnavailable("runtime unavailable")


class FakeTokenizer:
    async def first_token_id(self, letter: str) -> int:
        return {"A": 10, "B": 11, "C": 12}[letter]


def request_with_two_options() -> SystemOneRequest:
    return SystemOneRequest.model_validate({
        "state": "I was charged twice",
        "questions": {"route": {"type": "choice", "instructions": "Choose a team", "criteria": {"billing": "Charges", "support": "General"}}},
    })


def valid_request() -> dict[str, object]:
    return request_with_two_options().model_dump(mode="json")


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(settings=Settings(), runtime=FakeRuntime({10: -0.1, 11: -0.5})))
```


- [ ] **Step 1: Write a failing service test with a fake runtime**

```python
async def test_choice_returns_typed_probabilities() -> None:
    runtime = FakeRuntime({10: -0.1, 11: -0.5})
    service = DecisionService(settings=Settings(), runtime=runtime, tokenizer=FakeTokenizer())
    response = await service.decide(request_with_two_options())
    answer = response.answers["route"]
    assert answer.choice == "billing"
    assert answer.probabilities["billing"] > answer.probabilities["support"]
    assert answer.abstained is False
```

The fake runtime must return candidate IDs in the same order as the option mapper.

- [ ] **Step 2: Implement one-question orchestration**

For each question, build the prompt, obtain candidate token IDs, call the runtime once, and calibrate the returned values. Use an `asyncio.Semaphore(settings.max_concurrency)` around runtime calls. Preserve input question order in the response even when questions are evaluated concurrently.

- [ ] **Step 3: Write failing API error tests**

```python
def test_rejects_unsupported_question_type(client) -> None:
    response = client.post("/v1/systemone", json={
        "state": "hello",
        "questions": {"bad": {"type": "score", "instructions": "Rate"}},
    })
    assert response.status_code == 422


def test_runtime_failure_is_503(client) -> None:
    client.app.state.runtime = FailingRuntime()
    response = client.post("/v1/systemone", json=valid_request())
    assert response.status_code == 503
```

- [ ] **Step 4: Implement the FastAPI app and exception mapping**

Map malformed JSON and invalid request shape to 400, semantic validation to 422, concurrency pressure to 429, and runtime timeout/unavailability to 503. Return only stable error codes and generic messages. Do not include request state in logs or responses.

- [ ] **Step 5: Add Prometheus metrics**

Expose counters for requests, decisions, abstentions, runtime failures, and timeouts, plus histograms for API latency and runtime latency. Do not label metrics with raw question IDs or state content.

- [ ] **Step 6: Run service and API tests**

Run: `pytest infra/no-k3s/node-a/systemone/tests/test_service.py infra/no-k3s/node-a/systemone/tests/test_api.py -q`

Expected: all tests pass with the fake runtime; no GPU or network access is required.

---

### Task 7: Build the routing evaluation harness and dataset

**Files:**
- Create: `infra/no-k3s/node-a/systemone/eval/routing.jsonl`
- Create: `infra/no-k3s/node-a/systemone/scripts/evaluate.py`
- Create: `infra/no-k3s/node-a/systemone/tests/test_evaluate.py`

**Interfaces:**
- `evaluate_dataset(api_url: str, dataset_path: Path, output_path: Path) -> EvaluationReport`.
- `EvaluationReport` contains accuracy, macro-F1, Brier score, ECE, abstention precision/recall, p50/p95 latency, option-shuffle flip rate, and error count.
- Each JSONL record has `id`, `state`, `expected_route`, and `option_order`.

- [ ] **Step 1: Write the evaluation schema test**

```python
import json
from pathlib import Path


def test_dataset_has_required_fields() -> None:
    dataset = Path(__file__).parents[1] / "eval" / "routing.jsonl"
    records = [json.loads(line) for line in dataset.read_text().splitlines()]
    assert len(records) >= 200
    assert all({"id", "state", "expected_route", "option_order"} <= record.keys() for record in records)
```

- [ ] **Step 2: Create the initial labeled dataset**

Create at least 200 records across billing, technical, support, sales, and abuse routes. Include at least 20 urgent/non-urgent cases, 20 ambiguous cases, and 20 cases with permuted option order. Store no real customer data; use synthetic text only.

- [ ] **Step 3: Write metric calculation tests**

Test accuracy, macro-F1, Brier score, ECE, abstention handling, and option-shuffle flip rate against hand-computed fixtures. A correct answer with `abstained=true` counts as an abstention, not a correct decision.

- [ ] **Step 4: Implement the evaluator**

The evaluator must call the loopback API, enforce a per-request timeout, record only metadata and predictions, and write a JSON report. It must never write raw state to the report. It must fail the command if the API returns an unhandled schema or if more than 1% of requests error.

- [ ] **Step 5: Run unit tests and a fake-server smoke**

Run: `pytest infra/no-k3s/node-a/systemone/tests/test_evaluate.py -q`

Then run the evaluator against the FastAPI test client or a local fake server before using the real model.

---

### Task 8: Add systemd deployment and operational verification

**Files:**
- Create: `infra/no-k3s/node-a/systemone/systemd/systemone-runtime.service`
- Create: `infra/no-k3s/node-a/systemone/systemd/systemone-api.service`
- Modify: `infra/no-k3s/node-a/systemone/README.md`
- Create: `infra/no-k3s/node-a/systemone/config.example.toml`

**Interfaces:**
- `systemone-runtime.service` owns only `llama-server` on `127.0.0.1:8095`.
- `systemone-api.service` owns only the FastAPI shim on `127.0.0.1:8096`.
- Both units are independent of `xnch.service`, `xnch-memory.service`, Docker Compose, and node-b.

- [ ] **Step 1: Write unit files with explicit resource and security limits**

The runtime unit must include `ConditionPathExists=/dev/nvidiactl`, `After=network-online.target`, `ExecStartPre=/usr/bin/nvidia-smi`, `Restart=on-failure`, `RestartSec=5`, `MemoryMax=10G`, `CPUQuota=800%`, `NoNewPrivileges=true`, and `PrivateTmp=true`.

The API unit must include `After=systemone-runtime.service`, `Requires=systemone-runtime.service`, an `ExecStartPre` health check against `http://127.0.0.1:8095/health`, `Restart=on-failure`, `RestartSec=5`, `MemoryMax=1G`, `CPUQuota=200%`, `NoNewPrivileges=true`, and `PrivateTmp=true`.

Both units must set `EnvironmentFile=-/home/x-nch/.xnch/systemone.env` and bind explicitly to `127.0.0.1`.

- [ ] **Step 2: Validate units before installation**

Run locally or on node-a:

```bash
systemd-analyze verify infra/no-k3s/node-a/systemone/systemd/systemone-runtime.service
systemd-analyze verify infra/no-k3s/node-a/systemone/systemd/systemone-api.service
```

Expected: both commands exit 0 with no unit errors.

- [ ] **Step 3: Install the runtime and API without enabling XNCH**

Copy only the two System One units to `/etc/systemd/system`, run `systemctl daemon-reload`, and start the runtime. Wait for `/health`, then start the API and wait for `/health`. Do not run `start-node-a.sh` and do not enable any XNCH unit.

- [ ] **Step 4: Run the standalone smoke suite**

```bash
curl -fsS http://127.0.0.1:8095/health
curl -fsS http://127.0.0.1:8096/health
curl -fsS -X POST http://127.0.0.1:8096/v1/systemone \
  -H 'Content-Type: application/json' \
  -d '{"state":"I was charged twice","questions":{"route":{"type":"choice","instructions":"Choose the team","criteria":{"billing":"Charges","support":"General"}}}}'
```

Verify a typed response, no generated prose, no raw prompt in journal output, zero service restarts, and at least 2 GB VRAM headroom.

- [ ] **Step 5: Run the real evaluation and record the report**

Run: `/home/x-nch/venvs/systemone/bin/python infra/no-k3s/node-a/systemone/scripts/evaluate.py --api-url http://127.0.0.1:8096 --dataset infra/no-k3s/node-a/systemone/eval/routing.jsonl --output /var/lib/systemone/eval/minicpm5-2b.json`

Expected: 0 errors, no OOM, p95 below 250 ms for short routes, option-shuffle flip rate below 5%, and a complete calibration report.

- [ ] **Step 6: Verify rollback**

Run:

```bash
sudo systemctl disable --now systemone-api.service systemone-runtime.service
systemctl is-active systemone-api.service systemone-runtime.service
```

Expected: both units are inactive. Model files and evaluation reports remain available for diagnosis, and all XNCH units remain stopped.

---

### Task 9: Optional controlled routing integration

**Files:**
- Create only after standalone acceptance: `infra/no-k3s/node-a/systemone/integration/README.md`
- Modify only after approval: the selected routing consumer and its tests
- Create: `infra/no-k3s/node-a/systemone/tests/test_routing_integration.py`

**Interfaces:**
- The routing consumer calls `POST http://127.0.0.1:8096/v1/systemone` with a bounded timeout.
- An abstention or runtime failure routes to the existing node-b escalation path.
- Policy and HITL decisions remain outside the System One service.

- [ ] **Step 1: Write a failing integration contract test**

Use a fake local System One response and assert that a valid decision is consumed, while `abstained=true`, HTTP 503, and malformed responses all follow the existing fallback path.

- [ ] **Step 2: Implement one consumer only**

Do not wire every XNCH route at once. Start with one low-risk routing decision, preserve the existing fallback, and add metrics for local decisions, abstentions, and escalations.

- [ ] **Step 3: Run an offline comparison**

Replay at least 200 recorded synthetic routing states through the existing route and the new service. Require no regression in policy enforcement, no new external network dependency, and a documented escalation rate.

- [ ] **Step 4: Obtain a separate approval before enabling**

Keep the integration disabled by default. Re-enable it only after the user reviews accuracy, latency, and escalation results.

---

## Validation Commands

Run from the repository root:

```bash
pytest infra/no-k3s/node-a/systemone/tests -q
git diff --check
```

Run on node-a after deployment:

```bash
systemctl status systemone-runtime.service systemone-api.service --no-pager
nvidia-smi
curl -fsS http://127.0.0.1:8095/health
curl -fsS http://127.0.0.1:8096/health
```

Do not run the XNCH Node A start script as part of this plan.

## Definition of Done

- The driver gate passes and the exact model checksum is recorded.
- The 2B model runs locally on the GTX 1650 with at least 2 GB VRAM headroom.
- The API returns typed choice/noul decisions from direct first-position logits.
- Contract, calibration, abstention, timeout, concurrency, and error tests pass.
- The routing evaluation meets the latency, accuracy, shuffle, and error gates.
- System One services are loopback-only and independently reversible.
- XNCH services remain stopped until a separate integration decision is approved.
- All changes remain uncommitted unless the user explicitly requests a commit.
