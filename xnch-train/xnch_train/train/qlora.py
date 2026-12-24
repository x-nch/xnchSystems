"""QLoRA SFT trainer for Ornith customization (Phase 1)."""
from __future__ import annotations

import argparse
import json
import logging
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

_DEFAULT_R = 16
_DEFAULT_EPOCHS = 1
_DEFAULT_LR = 2e-4
_ATTN_MODULES = ["q_proj", "k_proj", "v_proj", "o_proj"]


@dataclass
class SftResult:
    adapter_dir: Path
    metrics: dict[str, float] = field(default_factory=dict)


def _validate_manifest(dataset_dir: Path) -> None:
    manifest = dataset_dir / "scrub_manifest.json"
    if not manifest.exists():
        raise ValueError(f"dataset {dataset_dir} has no scrub_manifest.json (refusing unscrubbed data)")


def _load_records(dataset_dir: Path) -> list[str]:
    _validate_manifest(dataset_dir)
    out: list[str] = []
    with (dataset_dir / "records.jsonl").open() as fh:
        for line in fh:
            if line.strip():
                out.append(line.strip())
    return out


def _record_text(line: str) -> str:
    """Extract training text from a JSONL record line, tolerating malformed input."""
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return ""
    if not isinstance(obj, dict):
        return ""
    return str(obj.get("text") or obj.get("output") or "")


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


def _fake_sft(base_model: str, dataset_dir: Path, out_dir: Path, r: int) -> SftResult:
    adapter = out_dir / "adapter"
    adapter.mkdir(parents=True, exist_ok=True)
    (adapter / "adapter_config.json").write_text(json.dumps({"r": r, "base": base_model}))
    (adapter / "adapter_model.safetensors").write_bytes(b"FAKE")
    return SftResult(adapter_dir=adapter, metrics={"train_loss": 0.5})


def run_sft(
    *,
    base_model: str,
    dataset_dir: Path,
    out_dir: Path,
    r: int = _DEFAULT_R,
    lora_modules: str = "attention",
    epochs: int = _DEFAULT_EPOCHS,
    fake: bool = False,
) -> SftResult:
    """Run QLoRA SFT. When fake=True, skip model load (unit-test path)."""
    records = _load_records(dataset_dir)
    logger.info("SFT on %d records, base=%s r=%d epochs=%d", len(records), base_model, r, epochs)
    if fake:
        return _fake_sft(base_model, dataset_dir, out_dir, r)
    # NOTE: real path imports torch/peft/trl lazily so unit tests never import them.
    import torch  # type: ignore
    from peft import LoraConfig, prepare_model_for_kbit_training  # type: ignore
    from transformers import (  # type: ignore
        AutoModelForCausalLM,
        AutoTokenizer,
        BitsAndBytesConfig,
        TrainingArguments,
    )
    from trl import SFTTrainer  # type: ignore

    quant_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype=torch.bfloat16,
    )
    model = AutoModelForCausalLM.from_pretrained(
        base_model,
        quantization_config=quant_config,
        device_map="auto",
        trust_remote_code=True,
    )
    tokenizer = AutoTokenizer.from_pretrained(base_model, trust_remote_code=True)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    model = prepare_model_for_kbit_training(model)
    lora_config = LoraConfig(
        r=r,
        lora_alpha=r * 2,
        target_modules=_ATTN_MODULES if lora_modules == "attention" else None,
        lora_dropout=0.05,
        bias="none",
        task_type="CAUSAL_LM",
    )
    texts = _clean_texts(records)
    train_texts, eval_texts = _split_records(texts)
    train_dataset = [{"text": text} for text in train_texts]
    eval_dataset = [{"text": text} for text in eval_texts] or None
    trainer = SFTTrainer(
        model=model,
        tokenizer=tokenizer,
        args=TrainingArguments(**_training_kwargs(out_dir, epochs, eval_dataset is not None)),
        train_dataset=train_dataset,
        eval_dataset=eval_dataset,
        peft_config=lora_config,
        max_seq_length=2048,
        dataset_text_field="text",
    )
    result = trainer.train()
    final_loss = float(result.training_loss) if getattr(result, "training_loss", None) is not None else 0.0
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


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run QLoRA SFT on a scrubbed dataset.")
    parser.add_argument("--base", required=True, help="Base model name or path.")
    parser.add_argument("--dataset", type=Path, default=None, help="Dataset dir with scrub_manifest.json.")
    parser.add_argument("--out", type=Path, required=True, help="Output dir for the adapter.")
    parser.add_argument(
        "--fake-dataset",
        type=int,
        default=0,
        metavar="N",
        help="Generate a temporary fake dataset of N records and run with fake=True (no GPU).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint: `python -m xnch_train.train.qlora`. Returns process exit code."""
    args = _build_cli_parser().parse_args(argv)
    if args.fake_dataset:
        dataset_dir = _make_fake_dataset(args.fake_dataset)
        result = run_sft(base_model=args.base, dataset_dir=dataset_dir, out_dir=args.out, fake=True)
    else:
        if args.dataset is None:
            print("error: --dataset is required when --fake-dataset is not given", file=sys.stderr)
            return 2
        result = run_sft(base_model=args.base, dataset_dir=args.dataset, out_dir=args.out, fake=False)
    print(result.metrics)
    return 0


def _make_fake_dataset(n: int) -> Path:
    """Create a temp dataset dir with N fake records and a valid scrub_manifest.json."""
    ds = Path(tempfile.mkdtemp(prefix="xtrain-fake-ds-"))
    with (ds / "records.jsonl").open("w") as fh:
        for _ in range(n):
            fh.write('{"text":"hi"}\n')
    (ds / "scrub_manifest.json").write_text('{"version":"1"}')
    return ds


if __name__ == "__main__":
    raise SystemExit(main())

