"""QLoRA SFT trainer: fake (unit-test) path, manifest guard, and lazy-import contract."""
import pytest

from xnch_train.train import SftResult, run_sft
from xnch_train.train.qlora import _record_text


def test_run_sft_writes_adapter_and_metrics(tmp_path: pytest.TempPathFactory) -> None:
    base = tmp_path / "base"  # tiny fake dir; fake=True avoids model load
    base.mkdir(parents=True, exist_ok=True)
    ds = tmp_path / "ds"
    ds.mkdir(parents=True, exist_ok=True)
    (ds / "records.jsonl").write_text('{"text":"hi"}\n')
    (ds / "scrub_manifest.json").write_text('{"version":"1"}')
    res = run_sft(base_model=str(base), dataset_dir=ds, out_dir=tmp_path / "out", fake=True)
    assert (tmp_path / "out" / "adapter").is_dir()
    assert "train_loss" in res.metrics
    assert isinstance(res, SftResult)


def test_run_sft_adapter_contains_config_and_weights(tmp_path: pytest.TempPathFactory) -> None:
    ds = tmp_path / "ds"
    ds.mkdir(parents=True, exist_ok=True)
    (ds / "records.jsonl").write_text('{"text":"hi"}\n')
    (ds / "scrub_manifest.json").write_text('{"version":"1"}')
    adapter = tmp_path / "out" / "adapter"
    run_sft(base_model="b", dataset_dir=ds, out_dir=tmp_path / "out", fake=True)
    assert (adapter / "adapter_config.json").is_file()
    assert (adapter / "adapter_model.safetensors").is_file()


def test_run_sft_refuses_dataset_without_manifest(tmp_path: pytest.TempPathFactory) -> None:
    ds = tmp_path / "ds"
    ds.mkdir(parents=True, exist_ok=True)
    (ds / "records.jsonl").write_text('{"text":"hi"}\n')
    with pytest.raises(ValueError, match="no scrub_manifest.json"):
        run_sft(base_model="b", dataset_dir=ds, out_dir=tmp_path / "out", fake=True)


def test_qlora_imports_without_torch() -> None:
    """Importing the trainer must not execute `import torch` at module scope."""
    import sys

    assert "torch" not in sys.modules
    import importlib

    import xnch_train.train.qlora as qlora  # noqa: F401
    importlib.reload(qlora)
    assert "torch" not in sys.modules, "torch was imported during trainer import"


def test_record_text_reads_text_field() -> None:
    assert _record_text('{"text":"hi"}') == "hi"


def test_record_text_falls_back_to_output() -> None:
    assert _record_text('{"output":"the answer"}') == "the answer"


def test_record_text_tolerates_malformed_line() -> None:
    assert _record_text("not json at all") == ""
    assert _record_text('{"no":"text key here"}') == ""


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
