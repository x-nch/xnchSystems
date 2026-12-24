# xtrain QLoRA hardening + gated cycle Implementation Plan (Milestone C, C2-C3)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Harden xnch-train's real QLoRA path and make the training cycle eval-gated: a GPU-headroom guard, a promotion-gate step that writes a report and only proposes eligible checkpoints.

**Architecture:** All changes stay inside `xnch_train/train/`. `qlora.py` gains pure, GPU-free helpers (`_clean_texts`, `_split_records`, `_training_kwargs`) that the real SFT branch consumes, plus k-bit preparation and bf16 compute. `cycle.py` gains a VRAM headroom guard (injectable command runner) and an optional gate step that loads two `BaselineReport` JSONs, calls the existing pure `evaluate_candidate`, writes `report.json`, and suppresses the promotion proposal when ineligible. `fake=True` remains the default path for both train and merge; the real run is Milestone C4 (Needs a real dataset + GPU window).

**Tech Stack:** Python 3.13, pytest (asyncio auto), httpx.MockTransport, stdlib subprocess. No new dependencies.

**Spec:** `~/xnchSystems/docs/superpowers/specs/2026-12-23-staffd-finetune-pipeline-design.md` (Section C)

## Global Constraints

- No new dependencies.
- Do not commit or push unless explicitly asked.
- Existing xnch-train tests stay green (baseline 126 after Milestone B).
- `import xnch_train.train.qlora` / `.cycle` / `.merge` must never import torch (module-level); heavy imports stay inside the real branch.
- The gate stays a pure function; the cycle writes at most `report.json` + the registry row.
- The cycle must fail safe: GPU guard refusal returns None without claiming a Goal or touching the GPU.
- Follow repo style: annotated signatures, lowercase generics, `logging.getLogger(__name__)`.

---

### Task 1: Dataset prep helpers in qlora.py

**Files:**
- Modify: `xnch-train/xnch_train/train/qlora.py`
- Test: `xnch-train/tests/test_qlora.py`

**Interfaces:**
- Consumes: existing `_record_text(line: str) -> str`.
- Produces: `_clean_texts(lines: list[str]) -> list[str]` (mapped texts, empties dropped); `_split_records(texts: list[str], eval_fraction: float = 0.1) -> tuple[list[str], list[str]]` (deterministic tail slice to eval; eval empty when `len(texts) < 10` or `eval_fraction <= 0`).

- [ ] **Step 1: Write the failing tests**

```python
# append to xnch-train/tests/test_qlora.py
from xnch_train.train.qlora import _clean_texts, _split_records


def test_clean_texts_drops_empty_and_malformed() -> None:
    lines = ['{"text": "a"}', "not json", '{"output": "b"}', '{"text": ""}']
    assert _clean_texts(lines) == ["a", "b"]


def test_split_records_small_dataset_keeps_all_in_train() -> None:
    texts = [f"t{i}" for i in range(9)]
    assert _split_records(texts) == (texts, [])


def test_split_records_tail_slice_is_eval() -> None:
    texts = [f"t{i}" for i in range(10)]
    train, ev = _split_records(texts, eval_fraction=0.2)
    assert train == texts[:8]
    assert ev == texts[8:]


def test_split_records_zero_fraction_disables_eval() -> None:
    texts = [f"t{i}" for i in range(20)]
    assert _split_records(texts, eval_fraction=0) == (texts, [])
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd ~/xnchSystems/.worktrees/xtrain-qlora && PYTHONPATH=$PWD/xnch-train ~/xnchSystems/.venv/bin/python -m pytest xnch-train/tests/test_qlora.py -v -k "clean_texts or split_records"`
Expected: FAIL - `ImportError: cannot import name '_clean_texts' from 'xnch_train.train.qlora'`

- [ ] **Step 3: Implement**

```python
# qlora.py - after _record_text
_EVAL_MIN_RECORDS = 10


def _clean_texts(lines: list[str]) -> list[str]:
    """Record lines -> non-empty training texts."""
    return [text for line in lines if (text := _record_text(line))]


def _split_records(
    texts: list[str], eval_fraction: float = 0.1
) -> tuple[list[str], list[str]]:
    """Deterministic train/eval split: the tail slice goes to eval.

    Eval stays empty below ``_EVAL_MIN_RECORDS`` so tiny datasets never
    lose their train set.
    """
    if len(texts) < _EVAL_MIN_RECORDS or eval_fraction <= 0:
        return texts, []
    n_eval = max(1, int(len(texts) * eval_fraction))
    return texts[:-n_eval], texts[-n_eval:]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `PYTHONPATH=$PWD/xnch-train ~/xnchSystems/.venv/bin/python -m pytest xnch-train/tests/test_qlora.py -v`
Expected: PASS (all, including the 4 new)

---

### Task 2: Training-args helper + real-branch hardening

**Files:**
- Modify: `xnch-train/xnch_train/train/qlora.py:60-125` (`run_sft`)
- Test: `xnch-train/tests/test_qlora.py`

**Interfaces:**
- Consumes: `_clean_texts`, `_split_records` (Task 1).
- Produces: `_DEFAULT_LR = 2e-4`; `_training_kwargs(out_dir: Path, epochs: int, has_eval: bool) -> dict` returning `{"output_dir": str(out_dir), "num_train_epochs": epochs, "per_device_train_batch_size": 1, "gradient_checkpointing": True, "optim": "paged_adamw_8bit", "logging_steps": 10, "learning_rate": _DEFAULT_LR, "bf16": True, "evaluation_strategy": "epoch" if has_eval else "no"}`. `run_sft`'s real branch calls `prepare_model_for_kbit_training(model)`, sets `bnb_4bit_compute_dtype=torch.bfloat16`, falls back `tokenizer.pad_token = tokenizer.eos_token` when unset, trains on `_clean_texts(records)` split by `_split_records`, passes `eval_dataset` when non-empty, and includes `eval_loss` in `SftResult.metrics` when the trainer logged one.

- [ ] **Step 1: Write the failing test**

```python
# append to xnch-train/tests/test_qlora.py
from pathlib import Path

from xnch_train.train.qlora import _DEFAULT_LR, _training_kwargs


def test_training_kwargs_without_eval() -> None:
    kw = _training_kwargs(Path("/tmp/out"), epochs=2, has_eval=False)
    assert kw["num_train_epochs"] == 2
    assert kw["learning_rate"] == _DEFAULT_LR
    assert kw["bf16"] is True
    assert kw["evaluation_strategy"] == "no"


def test_training_kwargs_with_eval() -> None:
    assert _training_kwargs(Path("/tmp/out"), epochs=1, has_eval=True)["evaluation_strategy"] == "epoch"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH=$PWD/xnch-train ~/xnchSystems/.venv/bin/python -m pytest xnch-train/tests/test_qlora.py -v -k training_kwargs`
Expected: FAIL - `ImportError: cannot import name '_DEFAULT_LR'`

- [ ] **Step 3: Implement**

```python
# qlora.py - constants
_DEFAULT_LR = 2e-4

# qlora.py - after _split_records
def _training_kwargs(out_dir: Path, epochs: int, has_eval: bool) -> dict:
    """TrainingArguments kwargs, kept pure so they are testable without a GPU."""
    return {
        "output_dir": str(out_dir),
        "num_train_epochs": epochs,
        "per_device_train_batch_size": 1,
        "gradient_checkpointing": True,
        "optim": "paged_adamw_8bit",
        "logging_steps": 10,
        "learning_rate": _DEFAULT_LR,
        "bf16": True,
        "evaluation_strategy": "epoch" if has_eval else "no",
    }

# qlora.py - run_sft real branch: imports gain
    import torch  # type: ignore
    from peft import LoraConfig, prepare_model_for_kbit_training  # type: ignore

# run_sft real branch: quant config gains the compute dtype
    quant_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype=torch.bfloat16,
    )

# run_sft real branch: after tokenizer load
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    model = prepare_model_for_kbit_training(model)

# run_sft real branch: dataset construction
    texts = _clean_texts(records)
    train_texts, eval_texts = _split_records(texts)
    train_dataset = [{"text": text} for text in train_texts]
    eval_dataset = [{"text": text} for text in eval_texts] or None

# run_sft real branch: trainer args and dataset
        args=TrainingArguments(**_training_kwargs(out_dir, epochs, eval_dataset is not None)),
        train_dataset=train_dataset,
        eval_dataset=eval_dataset,

# run_sft real branch: metrics
    metrics = {"train_loss": final_loss}
    eval_losses = [
        entry["eval_loss"]
        for entry in getattr(getattr(trainer, "state", None), "log_history", [])
        if "eval_loss" in entry
    ]
    if eval_losses:
        metrics["eval_loss"] = float(eval_losses[-1])
    trainer.save_model(out_dir / "adapter")
    return SftResult(adapter_dir=out_dir / "adapter", metrics=metrics)
```

Note: `evaluation_strategy` is the transformers 4.46 TrainingArguments field name (`eval_strategy` only exists in newer versions).

- [ ] **Step 4: Run tests to verify they pass**

Run: `PYTHONPATH=$PWD/xnch-train ~/xnchSystems/.venv/bin/python -m pytest xnch-train/tests/test_qlora.py -v`
Expected: PASS (all, including the 2 new and the existing no-torch-at-import test)

---

### Task 3: GPU headroom guard in cycle.py

**Files:**
- Modify: `xnch-train/xnch_train/train/cycle.py:39-110` (`run_cycle`), plus helpers after `_release_lock`
- Test: `xnch-train/tests/test_cycle.py`

**Interfaces:**
- Consumes: `subprocess`, `os` (already imported).
- Produces: `_gpu_free_mib(runner: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> int | None` (parses `nvidia-smi --query-gpu=memory.total,memory.used --format=csv,noheader,nounits`; None when nvidia-smi is missing or fails); `_check_gpu_headroom(min_free_mib: int | None = None) -> bool` (True when no GPU is detectable; reads `XTRAIN_GPU_MIN_FREE_MIB`, default 2048). `run_cycle` returns None before claiming a Goal when headroom is insufficient.

- [ ] **Step 1: Write the failing tests**

```python
# append to xnch-train/tests/test_cycle.py
import subprocess


def test_gpu_free_mib_parses_nvidia_smi(monkeypatch) -> None:
    from xnch_train.train import cycle

    def runner(*args, **kwargs) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(args, 0, stdout="24576, 9051\n", stderr="")

    assert cycle._gpu_free_mib(runner) == 15525


def test_gpu_free_mib_none_without_gpu() -> None:
    from xnch_train.train import cycle

    def runner(*args, **kwargs) -> subprocess.CompletedProcess:
        raise FileNotFoundError("nvidia-smi")

    assert cycle._gpu_free_mib(runner) is None


def test_check_gpu_headroom_refuses_when_low(monkeypatch) -> None:
    from xnch_train.train import cycle

    monkeypatch.setattr(cycle, "_gpu_free_mib", lambda: 1024)
    assert cycle._check_gpu_headroom(2048) is False


def test_check_gpu_headroom_allows_without_gpu(monkeypatch) -> None:
    from xnch_train.train import cycle

    monkeypatch.setattr(cycle, "_gpu_free_mib", lambda: None)
    assert cycle._check_gpu_headroom() is True


def test_run_cycle_aborts_on_low_headroom(tmp_path, monkeypatch) -> None:
    from xnch_train.train import cycle
    from xnch_train.train.goal import GoalClient
    import httpx

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "g-1"})

    monkeypatch.setattr(cycle, "_gpu_free_mib", lambda: 512)
    result = cycle.run_cycle(
        GoalClient(base_url="http://test", transport=httpx.MockTransport(handler)),
        base_model="m", dataset_dir=_dataset(tmp_path), out_dir=tmp_path / "run",
    )
    assert result is None
    assert seen == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `PYTHONPATH=$PWD/xnch-train ~/xnchSystems/.venv/bin/python -m pytest xnch-train/tests/test_cycle.py -v -k "gpu or headroom"`
Expected: FAIL - `AttributeError: module 'xnch_train.train.cycle' has no attribute '_gpu_free_mib'`

- [ ] **Step 3: Implement**

```python
# cycle.py - imports
import subprocess
from collections.abc import Callable

# cycle.py - constants
_GPU_MIN_FREE_ENV = "XTRAIN_GPU_MIN_FREE_MIB"
_DEFAULT_GPU_MIN_FREE_MIB = 2048

# cycle.py - helpers after _release_lock
def _gpu_free_mib(
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> int | None:
    """Free VRAM in MiB, or None when no GPU/nvidia-smi is available."""
    try:
        proc = runner(
            ["nvidia-smi", "--query-gpu=memory.total,memory.used",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, check=True,
        )
    except (FileNotFoundError, subprocess.CalledProcessError):
        return None
    first = (proc.stdout or "").strip().splitlines()
    if not first:
        return None
    total, used = (int(part) for part in first[0].split(",")[:2])
    return total - used


def _check_gpu_headroom(min_free_mib: int | None = None) -> bool:
    """True when no GPU is detectable (dev) or free VRAM meets the floor."""
    want = (
        min_free_mib
        if min_free_mib is not None
        else int(os.environ.get(_GPU_MIN_FREE_ENV, _DEFAULT_GPU_MIN_FREE_MIB))
    )
    free = _gpu_free_mib()
    if free is None:
        return True
    if free < want:
        logger.warning(
            "GPU headroom %d MiB below required %d MiB; refusing cycle", free, want
        )
        return False
    return True

# cycle.py - inside run_cycle, after `lock = _acquire_lock(out_dir)` and inside try
        if not _check_gpu_headroom():
            return None
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `PYTHONPATH=$PWD/xnch-train ~/xnchSystems/.venv/bin/python -m pytest xnch-train/tests/test_cycle.py -v`
Expected: PASS (all, including the 5 new)

---

### Task 4: Gate step - report.json + proposal suppression

**Files:**
- Modify: `xnch-train/xnch_train/train/cycle.py` (`run_cycle` signature and body, `main` CLI)
- Test: `xnch-train/tests/test_cycle.py`

**Interfaces:**
- Consumes: `xnch_train.gate.promotion_gate.evaluate_candidate`, `xnch_train.evalharness.runner.BaselineReport`, `GateDecision`.
- Produces: `run_cycle(..., baseline_report: Path | None = None, candidate_report: Path | None = None) -> str | None`; when both report paths are given it writes `<out_dir>/report.json` (the `GateDecision` JSON) and emits the promotion proposal only when `eligible` is true; it returns the checkpoint id either way. CLI gains `--baseline-report` / `--candidate-report`. Epsilon and serving bound come from `XTRAIN_GATE_EPSILON` (default 0.02) and `XTRAIN_SERVING_REGRESSION_BOUND_PCT` (default 10.0) - the same env names the XtrainSettings uses.

- [ ] **Step 1: Write the failing tests**

```python
# append to xnch-train/tests/test_cycle.py
import json
import httpx

from xnch_train.evalharness.runner import BaselineReport
from xnch_train.train.goal import GoalClient


def _make_report(**overrides) -> BaselineReport:
    base = dict(
        checkpoint_id="inc", suite_version="v1", generated_at="2026-12-23T00:00:00Z",
        action_fidelity=0.9, rejection_avoidance=0.9, persona_consistency=0.9,
        tool_call_validity=0.9, latency_p50_ms=100.0, latency_p95_ms=110.0,
    )
    base.update(overrides)
    return BaselineReport(**base)


def _reports(tmp_path, **candidate_overrides) -> tuple[Path, Path]:
    baseline = tmp_path / "baseline.json"
    candidate = tmp_path / "candidate.json"
    baseline.write_text(_make_report().model_dump_json())
    candidate.write_text(_make_report(**candidate_overrides).model_dump_json())
    return baseline, candidate


def _dataset(tmp_path) -> Path:
    ds = tmp_path / "ds"
    ds.mkdir()
    (ds / "records.jsonl").write_text('{"text": "hello"}\n')
    (ds / "scrub_manifest.json").write_text('{"version": "1"}')
    return ds


def _goal_client(seen: list[httpx.Request]) -> GoalClient:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    return GoalClient(base_url="http://test", transport=httpx.MockTransport(handler))


def _proposals(seen: list[httpx.Request]) -> int:
    return sum(1 for r in seen if "/policy/verdict" in str(r.url))


def test_cycle_gate_eligible_emits_proposal(tmp_path) -> None:
    from xnch_train.train.cycle import run_cycle

    seen: list[httpx.Request] = []
    baseline, candidate = _reports(tmp_path, action_fidelity=0.95)
    ckpt = run_cycle(
        _goal_client(seen), base_model="m", dataset_dir=_dataset(tmp_path), out_dir=tmp_path / "run",
        autonomous=True, baseline_report=baseline, candidate_report=candidate,
    )
    assert ckpt is not None
    assert _proposals(seen) == 1
    report = json.loads((tmp_path / "run" / "report.json").read_text())
    assert report["eligible"] is True


def test_cycle_gate_ineligible_suppresses_proposal(tmp_path) -> None:
    from xnch_train.train.cycle import run_cycle

    seen: list[httpx.Request] = []
    baseline, candidate = _reports(tmp_path, action_fidelity=0.5)
    ckpt = run_cycle(
        _goal_client(seen), base_model="m", dataset_dir=_dataset(tmp_path), out_dir=tmp_path / "run",
        autonomous=True, baseline_report=baseline, candidate_report=candidate,
    )
    assert ckpt is not None
    assert _proposals(seen) == 0
    report = json.loads((tmp_path / "run" / "report.json").read_text())
    assert report["eligible"] is False
    assert report["reasons"]


def test_cycle_without_reports_skips_gate(tmp_path) -> None:
    from xnch_train.train.cycle import run_cycle

    seen: list[httpx.Request] = []
    ckpt = run_cycle(
        _goal_client(seen), base_model="m", dataset_dir=_dataset(tmp_path), out_dir=tmp_path / "run",
        autonomous=True,
    )
    assert ckpt is not None
    assert not (tmp_path / "run" / "report.json").exists()
    assert _proposals(seen) == 1
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `PYTHONPATH=$PWD/xnch-train ~/xnchSystems/.venv/bin/python -m pytest xnch-train/tests/test_cycle.py -v -k gate`
Expected: FAIL - `TypeError: run_cycle() got an unexpected keyword argument 'baseline_report'`

- [ ] **Step 3: Implement**

```python
# cycle.py - imports
import json
from ..evalharness.runner import BaselineReport
from ..gate.promotion_gate import GateDecision, evaluate_candidate

# cycle.py - constants
_GATE_EPSILON_ENV = "XTRAIN_GATE_EPSILON"
_SERVING_BOUND_ENV = "XTRAIN_SERVING_REGRESSION_BOUND_PCT"
_DEFAULT_GATE_EPSILON = 0.02
_DEFAULT_SERVING_BOUND_PCT = 10.0

# cycle.py - helper before run_cycle
def _load_report(path: Path) -> BaselineReport:
    return BaselineReport.model_validate_json(path.read_text(encoding="utf-8"))

# cycle.py - run_cycle signature gains
    baseline_report: Path | None = None,
    candidate_report: Path | None = None,

# cycle.py - after reg.register(...)
            gate: GateDecision | None = None
            if baseline_report is not None and candidate_report is not None:
                gate = evaluate_candidate(
                    _load_report(baseline_report),
                    _load_report(candidate_report),
                    epsilon=float(os.environ.get(_GATE_EPSILON_ENV, _DEFAULT_GATE_EPSILON)),
                    serving_bound_pct=float(
                        os.environ.get(_SERVING_BOUND_ENV, _DEFAULT_SERVING_BOUND_PCT)
                    ),
                    checkpoint_id=ckpt_id,
                )
                (out_dir / "report.json").write_text(
                    gate.model_dump_json(indent=2) + "\n", encoding="utf-8"
                )
            if gate is not None and not gate.eligible:
                logger.warning("gate rejected promotion: %s", gate.reasons)
                return ckpt_id

            emit_promotion_proposal(...)  # unchanged

# cycle.py - main() parser gains and passes through
    parser.add_argument("--baseline-report", type=Path, default=None, help="Incumbent BaselineReport JSON.")
    parser.add_argument("--candidate-report", type=Path, default=None, help="Candidate BaselineReport JSON.")
```

The proposal payload also gains `"gate": gate.model_dump(mode="json") if gate is not None else None` so an approver sees the gate numbers next to the proposal.

- [ ] **Step 4: Run tests to verify they pass**

Run: `PYTHONPATH=$PWD/xnch-train ~/xnchSystems/.venv/bin/python -m pytest xnch-train/tests/test_cycle.py -v`
Expected: PASS (all)

---

### Task 5: Full suite

**Files:** none (verification only)

- [ ] **Step 1: Run the full xnch-train suite**

Run: `cd ~/xnchSystems/.worktrees/xtrain-qlora && PYTHONPATH=$PWD/xnch-train ~/xnchSystems/.venv/bin/python -m pytest xnch-train/tests -q`
Expected: all tests pass (126 baseline + 13 new).
