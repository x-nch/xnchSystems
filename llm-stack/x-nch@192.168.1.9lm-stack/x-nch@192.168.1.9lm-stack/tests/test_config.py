from pathlib import Path

import pytest

from xnch_llm.config import ModelKind, load_config
from xnch_llm.errors import ConfigError

CONFIG_DIR = Path(__file__).parent.parent / "config"

MIN_MODELS = """
models:
  ornith: {kind: llama, path: /m/o.gguf, port: 8080, max_ctx: 131072, default_ctx: 8192}
  uitars: {kind: llama, path: /m/u.gguf, port: 8081, max_ctx: 32768, default_ctx: 8192}
"""
MIN_STACK = """
id: 1
name: test
models:
  - {name: ornith, ctx: 8192}
"""


def _write_minimal(base: Path, models_yaml: str = MIN_MODELS, stack1_yaml: str = MIN_STACK) -> None:
    (base / "stacks").mkdir(parents=True, exist_ok=True)
    (base / "models.yaml").write_text(models_yaml)
    (base / "constraints.yaml").write_text("mutex: []\nmax_concurrent_gen: 1\n")
    (base / "settings.yaml").write_text(
        "daemon: {host: 127.0.0.1, port: 8765}\ndata_dir: /tmp/x\n"
        "auth: {enabled: false, username: u, password: ''}\n"
    )
    (base / "stacks" / "stack1.yaml").write_text(stack1_yaml)


def test_loads_full_config():
    cfg = load_config(CONFIG_DIR)
    assert set(cfg.models) >= {"ornith", "uitars", "security", "qwen3-14b", "coder-14b"}
    assert cfg.models["ornith"].port == 8080
    assert cfg.models["flux-schnell"].kind == ModelKind.DIFFUSERS
    assert cfg.models["flux-schnell"].port is None
    assert cfg.stacks[6].parallel == 5
    assert cfg.stacks[6].main_ctx == 65536
    assert cfg.constraints.mutex == [["uitars", "wan21-14b"]]
    assert cfg.settings.vram_reserve_gb == 3


def test_rejects_duplicate_ports(tmp_path):
    _write_minimal(tmp_path, models_yaml=MIN_MODELS.replace("port: 8081", "port: 8080"))
    with pytest.raises(ConfigError, match="duplicate port"):
        load_config(tmp_path)


def test_rejects_unknown_stack_model(tmp_path):
    _write_minimal(tmp_path, stack1_yaml=MIN_STACK.replace("name: ornith", "name: nope"))
    with pytest.raises(ConfigError, match="unknown model"):
        load_config(tmp_path)


def test_rejects_ctx_over_max(tmp_path):
    _write_minimal(tmp_path, stack1_yaml=MIN_STACK.replace("ctx: 8192", "ctx: 999999"))
    with pytest.raises(ConfigError, match="exceeds max_ctx"):
        load_config(tmp_path)
