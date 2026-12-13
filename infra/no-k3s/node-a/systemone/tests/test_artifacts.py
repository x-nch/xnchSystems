import re
import tomllib
from pathlib import Path


ARTIFACT_ROOT = Path(__file__).parents[1]
EXPECTED_MODEL_SHA256 = "ec2d5801640099e97d8d7e8003ad4d81f336e757811f03a26173dddf386602fd"
EXPECTED_LLAMA_COMMIT = "4c5957c2779c7806919e37b0c2a07b1fe6ee7945"


def _read_toml(path: Path) -> dict[str, object]:
    return tomllib.loads(path.read_text())


def test_primary_artifact_is_pinned() -> None:
    manifest = _read_toml(ARTIFACT_ROOT / "artifacts/minicpm5-2b.toml")
    assert manifest["repository"] == "openbmb/MiniCPM5-2B-GGUF"
    assert manifest["filename"] == "MiniCPM5-2B-Q4_K_M.gguf"
    assert manifest["byte_size"] == 1561318368
    assert manifest["sha256"] == EXPECTED_MODEL_SHA256
    assert manifest["huggingface_hub_version"] == "1.32.0"


def test_llama_cpp_lock_is_pinned() -> None:
    lock = _read_toml(ARTIFACT_ROOT / "artifacts/llama.cpp.lock")
    assert lock["tag"] == "b11154"
    assert re.fullmatch(r"[0-9a-f]{40}", str(lock["commit"]))
    assert lock["commit"] == EXPECTED_LLAMA_COMMIT
